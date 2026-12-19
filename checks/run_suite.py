"""Run local, synthetic scenarios. The model service runs on loopback."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys

CASES = """normal reasoning both_bad unsupported empty blank commentary tool tool_text partial
unsupported422 bad_request incomplete overload limit disconnected retry_http interrupted
missing_done untagged unfinished no_message trim
pre:reasoning mid:reasoning post:reasoning pre:both_bad mid:both_bad post:both_bad""".split()


def check(name):
    cmd = [
        sys.executable,
        "-B",
        str(Path(__file__).with_name("test_fallback.py")),
        name,
    ]
    response = subprocess.run(cmd, text=True, capture_output=True, timeout=55)
    if response.returncode:
        return dict(
            scenario=name,
            passed=False,
            problem=(response.stdout + response.stderr)[-1600:],
        )
    return json.loads(response.stdout)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=4) as pool:
        ok = True
        for result in pool.map(check, sys.argv[1:] or CASES):
            print(json.dumps(result, ensure_ascii=False), flush=True)
            ok = ok and result["passed"]
    sys.exit(0 if ok else 1)
