"""Paired CPU observations and separately calibrated Rattle allocation counts."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import signal
import subprocess


ROOT = Path(__file__).resolve().parent
TIMED = ROOT / "bazel-bin/request_input"
COUNTED = ROOT / "bazel-bin/sync_allocations"
spec = importlib.util.spec_from_file_location("sync_measure", ROOT.parent / "sync/measure.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
PAIRS = 4
ITERATIONS = 20000
COUNTERS = 8


def emit(event, **values):
    print(json.dumps(dict(event=event, **values), allow_nan=False), flush=True)


def identity(*images):
    digests = {}
    for image in images:
        with image.open("rb") as binary:
            digests[image.name] = hashlib.file_digest(binary, "sha256").hexdigest()
    emit("configuration", fang=subprocess.check_output(
        ["git", "-C", ROOT, "rev-parse", "HEAD"], text=True).strip(),
        runner=platform.platform(), rattle=os.environ.get("RATTLE_COMMIT"), sha256=digests)


def allocations(kind, arm, size):
    command = [COUNTED, kind, arm, str(size), str(COUNTERS), "--counters"]
    requests = sync.counts(subprocess.check_output(sync.debugger(command), timeout=90))
    calls = sum(requests[::2])
    total = sum(requests[1::2])
    if arm == "vector" and size > 0:
        if calls < COUNTERS or total == 0:
            raise ValueError("missing positive allocation control")
    elif calls or total:
        raise ValueError("unexpected allocation during borrowed lookup, miss or Basic extraction")
    emit("allocations", method=kind, arm=arm, fixture=size, n=COUNTERS,
         requests=requests, calls_per_op=calls / COUNTERS, requested_bytes_per_op=total / COUNTERS)


def main():
    signal.signal(signal.SIGALRM, sync.timeout)
    identity(TIMED, COUNTED)
    sync.calibrate(COUNTED)
    for kind in ("first", "unique", "has", "basic"):
        arms = ("application", "git") if kind == "basic" else ("vector", "borrowed")
        for size in range(4 if kind == "basic" else 3):
            for arm in arms:
                allocations(kind, arm, size)
            for pair in range(PAIRS):
                for position, arm in enumerate(arms if pair % 2 == 0 else arms[::-1]):
                    values = sync.sample(TIMED, kind, size, arm, ITERATIONS)
                    emit("timing", method=kind, fixture=size, pair=pair, position=position,
                         arm=arm, n=ITERATIONS, **values)
    emit("complete")


if __name__ == "__main__":
    main()
