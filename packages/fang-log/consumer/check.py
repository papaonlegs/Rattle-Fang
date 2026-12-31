"""Verify the independently built application and its single-line JSON output."""

import json
import os
from pathlib import Path
import subprocess
import sys


def check_record(binary, detail, expected):
    env = os.environ.copy()
    env.pop("FANG_LOG_FIXTURE_DETAIL", None)
    if detail is not None:
        env["FANG_LOG_FIXTURE_DETAIL"] = detail
    result = subprocess.run(
        [binary], env=env, capture_output=True, timeout=10, check=True
    )
    if result.stderr:
        raise ValueError("the application produced unexpected diagnostic output")
    if detail is not None and detail.encode() in result.stdout:
        raise ValueError("the application emitted a private diagnostic")
    if json.loads(result.stdout) != expected:
        raise ValueError("unexpected application record")
    wire = json.dumps(expected, separators=(",", ":")).encode() + b"\n"
    if result.stdout != wire:
        raise ValueError("unexpected JSON field order, encoding or line boundary")


def source_location(module):
    source = (Path(__file__).parent / "src" / "main.rt").read_text().splitlines()
    line, = [
        number for number, text in enumerate(source, 1)
        if f'"{module}"' in text and "line!()" in text
    ]
    return {"module": module, "line": line}


def main(binary):
    timestamp = 1735689600123
    check_record(binary, None, {
        "level": "INFO", "timestamp_ms": timestamp, "code": "lookup.ready", "causes": []
    })
    failure = {
        "level": "ERROR",
        "timestamp_ms": timestamp,
        "code": "lookup.failed",
        "request_id": "9007199254740993",
        "trace_id": "000102030405060708090a0b0c0d0eff",
        "attempt": 2,
        "elapsed_ms": 35,
        "retryable": True,
        "source": source_location("inventory.lookup"),
        "causes": [{"code": "store.busy", "source": source_location("inventory.store")}],
    }
    for detail in ('fixture-private-value-647', 'synthetic "private"\nrecord'):
        check_record(binary, detail, failure)
    print("Independent consumer passed success, redaction and pinned backtrace checks.")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
