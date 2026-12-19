"""Black-box local compaction tests with a loopback-only Responses fixture.
All inputs, replies and token counts in this file are synthetic.
"""

import argparse, collections, csv, http.server, io, json, os, queue, re, subprocess
import sys, tempfile, threading, time, sqlite3
from pathlib import Path
from compaction_log import events as audit_events

if not __debug__:
    raise RuntimeError("Run without -O to preserve the checks")
parser = argparse.ArgumentParser()
parser.add_argument("case")
args = parser.parse_args()
scenario = args.case
phase, _, case = scenario.partition(":")
if not case:
    case, phase = phase, "manual"
assert phase in ("manual", "pre", "mid", "post")
causes = {
    "normal": None,
    "empty": "empty_output",
    "reasoning": "reasoning_only",
    "blank": "empty_text",
    "commentary": "commentary",
    "partial": "partial_answer",
    "tool": "tool_call",
    "tool_text": "tool_call",
    "unsupported": "tool_parameter",
    "unsupported422": "tool_parameter",
    "missing_done": "empty_output",
    "both_bad": "reasoning_only",
    "retry_http": "empty_output",
    "incomplete": None,
    "bad_request": None,
    "overload": None,
    "limit": None,
    "trim": None,
    "interrupted": "reasoning_only",
    "untagged": None,
    "no_message": "missing_message",
    "unfinished": "unfinished_message",
    "disconnected": None,
}
reason = causes[case]
fail = case in (
    "both_bad",
    "retry_http",
    "incomplete",
    "bad_request",
    "overload",
    "limit",
    "disconnected",
)
app = Path(os.environ["COMPACT_BIN"]).resolve()
model = "compact-fixture"
effort = "low"
prov = "bench"
wire = []
compacts = []
server_errors = []


def report(**kw):
    print(json.dumps(kw, ensure_ascii=False), flush=True)


def clean(s):
    return str(s).splitlines()[0][:240] if s else ""


class Mock(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        try:
            self.fixture()
        except Exception as exc:
            server_errors.append(str(exc)[:150])
            self.send_error(500)

    def fixture(self):
        assert self.path == "/v1/responses" and len(wire) < 8, "Unexpected request"
        q = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        n = len(wire)
        items = q["input"]
        texts = [
            c.get("text", "")
            for i in items
            for c in i.get("content", [])
            if isinstance(c, dict)
        ]
        b = any("CONTEXT CHECKPOINT COMPACTION" in x for x in texts)
        reminder = any("Return the complete handoff summary now" in x for x in texts)
        label = "primary" if b and not reminder else "fallback" if b else "user"
        snap = dict(
            kind=label,
            tools=len(q.get("tools", [])),
            choice=q.get("tool_choice"),
            parallel=q.get("parallel_tool_calls"),
            old="A_PRIOR" in texts,
            valid=any(t.endswith("B_VALID_HANDOFF") for t in texts),
            stale=any(t.endswith("A_PRIOR") and t != "A_PRIOR" for t in texts),
            leaked="BAD_SENTINEL" in json.dumps(items),
            user2="USER_TWO" in texts,
            items=len(items),
        )
        wire.append(snap)
        if b:
            compacts.append(snap)
        which = case if b else "reply"
        if reminder:
            which = {"both_bad": "commentary", "retry_http": "bad_request"}.get(
                case, "normal"
            )
        if case == "trim" and b and len(compacts) > 1:
            which = "normal"
        if which in (
            "unsupported",
            "unsupported422",
            "bad_request",
            "limit",
            "overload",
            "trim",
        ):
            code = {"unsupported422": 422, "overload": 503, "limit": 429}.get(
                which, 400
            )
            detail = {
                "type": "invalid_request_error",
                "code": "invalid_value",
                "param": "input",
                "message": "Invalid input BAD_SENTINEL",
            }
            if which.startswith("unsupported"):
                detail.update(
                    param="tool_choice",
                    code="unsupported_value",
                    message="Unsupported value for tool_choice BAD_SENTINEL",
                )
            if which == "overload":
                detail.update(
                    code="server_is_overloaded", message="Temporary capacity issue"
                )
            if which == "limit":
                detail.update(code="rate_limit_exceeded", message="Rate limit")
            if which == "trim":
                detail.update(
                    code="context_length_exceeded",
                    message="Your input exceeds the context window of this model.",
                )
            return self.send_data(
                code, "application/json", json.dumps({"error": detail}).encode()
            )
        rid = f"resp_local_{n}"
        answer = ("A_PRIOR" if n == 0 else "OTHER") if not b else "B_VALID_HANDOFF"
        if which in ("commentary", "partial", "unfinished"):
            answer = "BAD_SENTINEL"
        if which == "blank":
            answer = "   "
        msg = {
            "type": "message",
            "role": "assistant",
            "id": f"msg_{n}",
            "status": "completed",
            "phase": "final_answer",
            "content": [{"type": "output_text", "text": answer, "annotations": []}],
        }
        if which == "untagged":
            del msg["phase"], msg["status"]
        if which == "commentary":
            msg["phase"] = "commentary"
        if which == "partial":
            msg["phase"] = "partial_answer"
        if which == "unfinished":
            msg["status"] = "incomplete"
        if which == "no_message":
            msg["role"] = "developer"
        output = [msg]
        if which in ("empty", "retry_http"):
            output = []
        if which in ("reasoning", "both_bad", "incomplete", "interrupted"):
            output = [
                {
                    "type": "reasoning",
                    "id": f"rs_{n}",
                    "summary": [{"type": "summary_text", "text": "BAD_SENTINEL"}],
                }
            ]
        if which in ("tool", "tool_text"):
            output = [
                {
                    "type": "function_call",
                    "id": "fc_bad",
                    "name": "fixture_unregistered",
                    "call_id": "call_BAD_SENTINEL",
                    "arguments": "{}",
                    "status": "completed",
                }
            ]
            if which == "tool_text":
                output.append(msg)
        token_count = 65000 if n == 0 and phase != "manual" else 3200 + n
        usage = {
            "input_tokens": token_count,
            "output_tokens": 6,
            "total_tokens": token_count + 6,
            "input_tokens_details": {
                "cached_tokens": 0 if reminder else 2000,
                "cache_write_tokens": 30,
            },
        }
        resp = {
            "id": rid,
            "model": model,
            "status": "completed",
            "output": output,
            "usage": usage,
        }
        if n == 0 and phase == "mid":
            resp["end_turn"] = False
        if which in ("incomplete", "interrupted"):
            resp.update(
                status="incomplete",
                incomplete_details={
                    "reason": (
                        "interrupted" if which == "interrupted" else "max_output_tokens"
                    )
                },
            )
        chunks = [
            {
                "type": "response.created",
                "response": {"id": rid, "status": "in_progress"},
            }
        ]
        if which not in ("missing_done", "disconnected"):
            chunks.extend(
                {"type": "response.output_item.done", "item": i, "output_index": k}
                for k, i in enumerate(output)
            )
        if which != "disconnected":
            chunks.append({"type": "response." + resp["status"], "response": resp})
        data = "".join(
            "event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n" for e in chunks
        ).encode()
        self.send_data(200, "text/event-stream", data)

    def send_data(self, status, typ, body):
        self.send_response(status)
        self.send_header("Content-Type", typ)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


with tempfile.TemporaryDirectory(
    prefix="codex-compaction-ab-",
) as tmp:
    cwd = str(Path(tmp) / "work")
    Path(cwd).mkdir()
    cat = Path(tmp) / "catalog.json"
    cat.write_text(
        json.dumps(
            {
                "models": [
                    {
                        "slug": model,
                        "display_name": "Local fixture",
                        "shell_type": "unified_exec",
                        "supported_reasoning_levels": [
                            {"effort": "low", "description": "Fixture"}
                        ],
                        "default_reasoning_level": "low",
                        "visibility": "list",
                        "supported_in_api": True,
                        "priority": 1,
                        "base_instructions": "Local test assistant.",
                        "support_verbosity": False,
                        "truncation_policy": {"mode": "tokens", "limit": 10000},
                        "experimental_supported_tools": [],
                        "context_window": 120000,
                        "use_responses_lite": False,
                    }
                ]
            }
        )
    )
    env = dict(
        PATH=os.environ["PATH"],
        HOME=tmp,
        NO_PROXY="127.0.0.1,localhost",
        CODEX_HOME=tmp,
        CODEX_SQLITE_HOME=tmp,
        TMPDIR=tmp,
        RUST_MIN_STACK="33554432",
    )
    cmd = [
        str(app),
        "app-server",
        "--listen",
        "stdio://",
        "--strict-config",
        "--log-dir",
        tmp,
        "--disable",
        "multi_agent",
        "--disable",
        "multi_agent_v2",
        "--disable",
        "plugins",
    ]
    overrides = [
        "check_for_update_on_startup=false",
        "agents.max_threads=1",
        "model_reasoning_effort=" + json.dumps(effort),
        "sqlite_home=" + json.dumps(tmp),
        f"model_providers.{prov}.request_max_retries=0",
        f"model_providers.{prov}.stream_max_retries=0",
    ]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Mock)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    overrides += [
        'model_provider="bench"',
        'model_providers.bench.name="bench"',
        f'model_providers.bench.base_url="http://127.0.0.1:{srv.server_port}/v1"',
        'model_providers.bench.wire_api="responses"',
        "model_catalog_json=" + json.dumps(str(cat)),
    ]

    overrides.extend(
        [
            "model_context_window=120000",
            "model_auto_compact_token_limit="
            + ("60000" if phase in ("pre", "mid") else "90000"),
            "model_post_turn_compact_threshold_percent="
            + ("40" if phase == "post" else "0"),
        ]
    )
    for arg in overrides:
        cmd.extend(["-c", arg])
    proc = subprocess.Popen(
        cmd,
        env=env,
        cwd=cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    events = queue.Queue()
    errors = []
    stats = collections.Counter()
    stage = "init"
    by = collections.defaultdict(list)
    answers = collections.defaultdict(list)
    replay_items = set()
    ended = {}
    replies = {}
    tid = None
    deadline = time.monotonic() + 35
    success = False

    def read():
        for line in proc.stdout:
            try:
                events.put(json.loads(line))
            except ValueError:
                pass
        events.put(None)

    def readerr():
        for line in proc.stderr:
            if any(
                i in line.lower()
                for i in [
                    "error",
                    "failed",
                    "permitted",
                    "unsupported",
                    "denied",
                    "timeout",
                    "overflow",
                    "invalid",
                ]
            ):
                errors.append(clean(line.strip()))

    for fn in (read, readerr):
        threading.Thread(target=fn, daemon=True).start()

    def send(**data):
        proc.stdin.write(json.dumps(data) + "\n")
        proc.stdin.flush()

    def event():
        wait = deadline - time.monotonic()
        if wait < 0:
            raise TimeoutError("timeout")
        try:
            e = events.get(timeout=wait)
        except queue.Empty:
            raise TimeoutError("no events")
        if e is None:
            raise RuntimeError("runtime exited")
        k = e.get("method")
        a = e.get("params") or {}
        if "id" in e:
            if k:
                raise RuntimeError("unexpected client request: " + k)
            replies[e["id"]] = e
            return
        if tid and a.get("threadId") and a["threadId"] != tid:
            raise RuntimeError("unexpected thread")
        if k in ("item/started", "item/completed", "rawResponseItem/completed"):
            i = a.get("item") or {}
            t = i.get("type", "")
            stats[k + " " + t] += 1
            if k == "item/completed" and t == "agentMessage":
                answers[stage].append(i.get("text", "").strip())
            if k == "item/started" and t in (
                "collabAgentToolCall",
                "commandExecution",
                "mcpToolCall",
                "dynamicToolCall",
                "fileChange",
                "webSearch",
                "imageGeneration",
            ):
                raise RuntimeError("unexpected tool: " + t)
            if k == "rawResponseItem/completed" and t.endswith(
                ("_call", "_call_output")
            ):
                key = (t, i.get("call_id", i.get("callId")))
                if stage in ("init", "W") and key in replay_items:
                    replay_items.remove(key)
                else:
                    raise RuntimeError("unexpected raw tool: " + t)
        if k == "rawResponse/completed":
            u = a.get("usage") or {}
            ts = [
                u.get(q)
                for q in [
                    "inputTokens",
                    "cachedInputTokens",
                    "cacheWriteInputTokens",
                    "outputTokens",
                    "reasoningOutputTokens",
                ]
            ]
            by[stage].append(ts)
            amount = (a.get("usageMetadata") or {}).get("amount")
        if k == "turn/completed":
            turn = a["turn"]
            ended[stage] = turn.get("status")

    def rpc(n, k, params):
        send(id=n, method=k, params=params)
        while n not in replies:
            event()
        if "error" in replies[n]:
            raise RuntimeError("rpc " + k + " " + clean(replies[n]["error"]["message"]))
        return replies[n]["result"]

    def run(n, name, s=None):
        global stage
        stage = name
        if s is None:
            rpc(n, "thread/compact/start", {"threadId": tid})
        else:
            rpc(
                n,
                "turn/start",
                {
                    "threadId": tid,
                    "input": [{"type": "text", "text": s}],
                    "effort": effort,
                },
            )
        while stage not in ended:
            event()

    try:
        rpc(
            1,
            "initialize",
            {
                "clientInfo": {
                    "name": "compact_fixture",
                    "title": "Isolated compaction comparison",
                    "version": "1.0",
                },
                "capabilities": {"experimentalApi": True},
            },
        )
        send(method="initialized", params={})
        res = rpc(
            2,
            "thread/start",
            {
                "cwd": cwd,
                "ephemeral": True,
                "model": model,
                "modelProvider": prov,
                "sandbox": "read-only",
                "approvalPolicy": "never",
                "allowProviderModelFallback": False,
                "experimentalRawEvents": True,
            },
        )
        tid = res["thread"]["id"]
        if not (
            res["thread"]["ephemeral"]
            and res["modelProvider"] == prov
            and res["model"] == model
            and res["sandbox"]["type"] == "readOnly"
        ):
            raise RuntimeError("unexpected runtime")
        run(3, "one", "USER_ONE")
        if phase == "manual":
            run(4, "compact")
        if phase == "pre":
            run(5, "two", "USER_TWO")
        if not fail or phase in ("manual", "post"):
            run(6, "next", "USER_NEXT")
        assert not server_errors, server_errors
        expected = 2 if reason or case == "trim" else 1
        assert len(compacts) == expected, (scenario, wire)
        assert (
            compacts[0]["tools"]
            and compacts[0]["choice"] == "none"
            and compacts[0]["parallel"]
        )
        assert all(
            i["choice"] == "auto" and i["tools"] for i in wire if i["kind"] == "user"
        )
        if reason:
            fallback = compacts[1]
            assert (
                fallback["kind"] == "fallback"
                and not fallback["parallel"]
                and fallback["choice"] == "auto"
            )
            assert fallback["tools"] == 0 and fallback["old"]
        if case == "trim":
            assert (
                compacts[1]["kind"] == "primary"
                and compacts[1]["items"] < compacts[0]["items"]
            )
        assert not any(i["leaked"] or i["stale"] for i in wire)
        assert stats["item/completed contextCompaction"] == int(not fail)
        owner = {"manual": "compact", "pre": "two", "mid": "one", "post": "one"}[phase]
        assert ended[owner] == (
            "failed" if fail and phase != "post" else "completed"
        ), ended
        if not fail:
            assert wire[-1]["valid"] and not wire[-1]["old"]
        if fail and phase in ("manual", "post"):
            assert wire[-1]["old"] and not wire[-1]["valid"]
        if phase == "post":
            assert answers["one"] == ["A_PRIOR"]
        # This version batches diagnostic events for up to 10 seconds. Stopping
        # the stdio process immediately can lose the uncommitted log batch.
        db_path = Path(tmp) / "logs_2.sqlite"
        flush_deadline = time.monotonic() + 16
        while time.monotonic() < flush_deadline:
            if db_path.exists() and any(
                e["state"] in ("completed", "failed") for e in audit_events(db_path)
            ):
                break
            time.sleep(0.25)
        success = True
    except Exception as e:
        report(
            scenario=scenario,
            problem=clean(e),
            turns=ended,
            wire=wire,
            server_errors=server_errors,
        )
    finally:
        try:
            proc.stdin.close()
            proc.wait(timeout=4)
        except Exception:
            proc.terminate()
            proc.wait(timeout=4)
        srv.shutdown()
        srv.server_close()
    if not success:
        sys.exit(1)
    dbs = [db_path]
    audits = [e for p in dbs for e in audit_events(p)]
    assert len(audits) == (2 if reason else 1), (scenario, len(dbs), len(audits))
    if reason:
        assert (
            audits[0]["state"] == "fallback_started"
            and audits[0]["id"] == audits[1]["id"]
        )
    a = audits[-1]
    assert a["state"] == ("failed" if fail else "completed") and a["cause"] == reason, a
    assert a["thread"] == tid and a["fallback"] == bool(reason)
    assert (
        a["phase"]
        == {
            "manual": "standalone_turn",
            "pre": "pre_turn",
            "mid": "mid_turn",
            "post": "post_turn",
        }[phase]
    )
    if reason:
        if case.startswith("unsupported"):
            assert a["primary"] is None
        else:
            assert a["primary"]["cached_input_tokens"] == 2000
        if case != "retry_http":
            assert (
                a["retry"]["cached_input_tokens"] == 0
                and a["retry"]["input_tokens"] > 3200
            )
        if case == "both_bad":
            assert a["rejection"] == "commentary"
    exporter = [
        sys.executable,
        "-B",
        str(Path(__file__).with_name("compaction_log.py")),
        "--db",
        str(db_path),
    ]
    summary = json.loads(subprocess.check_output(exporter, text=True))
    assert summary["finished"] == 1 and summary["failed"] == int(fail)
    assert (
        summary["fallbacks"] == int(bool(reason))
        and summary["fallbacks_without_end"] == 0
    )
    assert summary["fallback_successes"] == int(bool(reason) and not fail)
    assert summary["fallback_failures"] == int(bool(reason) and fail)
    raw = subprocess.check_output(
        exporter + ["--format", "csv", "--fallback-only"], text=True
    )
    selected = list(csv.DictReader(io.StringIO(raw)))
    assert len(selected) == int(bool(reason))
    if reason:
        assert selected[0]["id"] == a["id"] and selected[0]["cause"] == reason
    raw = subprocess.check_output(
        exporter + ["--format", "jsonl", "--events"], text=True
    )
    assert [json.loads(line) for line in raw.splitlines()] == audits
    for path in dbs:
        with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True) as db:
            for (row,) in db.execute(
                "select feedback_log_body from logs where target='codex_core::local_compaction_v3'"
            ):
                assert not any(
                    marker in row
                    for marker in (
                        "BAD_SENTINEL",
                        "A_PRIOR",
                        "B_VALID_HANDOFF",
                        "USER_ONE",
                        "USER_TWO",
                    )
                )
    for e in audits:
        for k in ("thread", "turn", "id"):
            e.pop(k)
    report(
        scenario=scenario,
        passed=True,
        turns=ended,
        attempts=[(x["choice"], x["tools"]) for x in compacts],
        history=(
            "original"
            if fail and phase in ("manual", "post")
            else "not_replaced" if fail else "new_summary"
        ),
        log_path=str(dbs[0].relative_to(tmp)),
        audit=audits,
    )
