"""Only read Codex v3 compaction diagnostics, never export general log text."""

import argparse
import csv
import datetime as dt
import json
from pathlib import Path
import sqlite3
import sys
from collections import Counter

TARGET = "codex_core::local_compaction_v3"
MARKER = "local_compaction_v3 "
USAGE = (
    "input_tokens",
    "cached_input_tokens",
    "cache_write_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
)
KEYS = (
    "id",
    "thread",
    "turn",
    "model",
    "phase",
    "state",
    "fallback",
    "cause",
    "rejection",
    "error_kind",
    "elapsed_ms",
)


def events(path, since=0):
    db = sqlite3.connect(
        Path(path).resolve().as_uri() + "?mode=ro", uri=True, timeout=4
    )
    try:
        rows = db.execute(
            """SELECT ts,ts_nanos,feedback_log_body FROM logs
              WHERE target=? AND ts>=? ORDER BY ts,ts_nanos,id""",
            (TARGET, since),
        )
        for ts, ns, body in rows:
            data = (body or "").rpartition(MARKER)[2]
            if not data:
                raise ValueError("Missing v3 marker in a compaction event")
            obj, _ = json.JSONDecoder().raw_decode(data)
            row = {
                "utc": dt.datetime.fromtimestamp(
                    ts + ns / 1e9, dt.timezone.utc
                ).isoformat(timespec="milliseconds")
            }
            row.update({k: obj.get(k) for k in KEYS})
            for attempt in ("primary", "retry"):
                u = obj.get(attempt)
                row[attempt] = None if u is None else {k: u.get(k) for k in USAGE}
            yield row
    finally:
        db.close()


def flattened(row):
    result = {k: v for k, v in row.items() if k not in ("primary", "retry")}
    for name in ("primary", "retry"):
        u = row[name] or {}
        for k in USAGE:
            result[name + "_" + k] = u.get(k)
        i, r = u.get("input_tokens"), u.get("cached_input_tokens")
        result[name + "_hit_pct"] = (
            round(100 * r / i, 4) if i and r is not None else None
        )
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--db", type=Path, required=True, help="Path to the active logs_2.sqlite"
    )
    p.add_argument(
        "--hours",
        type=float,
        default=0,
        help="Last N hours, default all retained records",
    )
    p.add_argument("--fallback-only", action="store_true")
    p.add_argument("--format", choices=("summary", "jsonl", "csv"), default="summary")
    p.add_argument(
        "--events",
        action="store_true",
        help="Include start events in exports for diagnosing interruptions",
    )
    args = p.parse_args()
    if args.hours < 0:
        p.error("--hours must be nonnegative")
    since = int(dt.datetime.now().timestamp() - args.hours * 3600) if args.hours else 0
    selected = [
        e for e in events(args.db, since) if not args.fallback_only or e["fallback"]
    ]
    latest = {e["id"]: e for e in selected}
    rows = sorted(latest.values(), key=lambda x: x["utc"])
    if args.format == "summary":
        final = [e for e in rows if e["state"] != "fallback_started"]
        fallback = [e for e in final if e["fallback"]]
        print(
            json.dumps(
                {
                    "finished": len(final),
                    "failed": sum(e["state"] == "failed" for e in final),
                    "fallbacks": len(fallback),
                    "fallback_pct": (
                        round(100 * len(fallback) / len(final), 3)
                        if final and not args.fallback_only
                        else None
                    ),
                    "fallback_successes": sum(
                        e["state"] == "completed" for e in fallback
                    ),
                    "fallback_failures": sum(e["state"] == "failed" for e in fallback),
                    "fallbacks_without_end": len(rows) - len(final),
                    "causes": dict(Counter(e["cause"] for e in fallback)),
                },
                indent=2,
            )
        )
        return
    if args.events:
        rows = selected
    if args.format == "jsonl":
        for e in rows:
            print(json.dumps(e, ensure_ascii=False))
    else:
        fields = list(
            flattened(
                {"utc": None, **dict.fromkeys(KEYS), "primary": None, "retry": None}
            )
        )
        out = csv.DictWriter(sys.stdout, fields)
        out.writeheader()
        out.writerows(flattened(e) for e in rows)


if __name__ == "__main__":
    main()
