"""Calibrated Rattle allocation requests for the separate JSON page diagnostic."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "bazel-bin/sync_allocations"
COUNTER = ROOT.parent / "sync/allocations.py"
COUNTER_PIN = "acb93bc4e293dafc842d4e5a41bab8734cd609e2"
PROFILES = {"page-plain": "p", "page-escaped": "e"}
ARMS = {"borrow": "r", "copy": "c", "nested": "n", "buffer": "b", "fixed": "f",
        "buffer-grow": "B", "fixed-grow": "F"}
SYMBOLS = ("allocate", "allocate_zeroed", "reallocate")
CALIBRATION = [1, 257, 1, 4096, 1, 513]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


page = load("page_run", ROOT / "run.py")
sync = load("sync_measure", page.HELPER)


def arguments(kind, rows, mode):
    if (kind, rows) not in page.CELLS or mode not in ARMS:
        raise ValueError("unexpected allocation cell")
    return ("alloc", PROFILES[kind], ARMS[mode], f"{rows:03d}")


def parse_result(args, expected, output):
    # GDB itself prints startup, breakpoint and exit notifications on stdout.
    # Require exactly one client receipt followed immediately by the full page.
    receipt = ("ALLOC " + " ".join(args[1:])).encode("ascii")
    lines = output.split(b"\n")
    receipts = [i for i, line in enumerate(lines) if line.startswith(b"ALLOC ")]
    if len(receipts) != 1 or lines[receipts[0]:receipts[0] + 2] != [receipt, expected]:
        raise ValueError("allocation receipt or page bytes differ")
    requests = sync.counts(output)
    if any((calls == 0) != (size == 0) for calls, size in zip(requests[::2], requests[1::2])):
        raise ValueError("inconsistent Rattle counters")
    return {"requests": requests, "allocation_calls": sum(requests[::2]),
            "requested_bytes": sum(requests[1::2])}


def validate(mode, result, size):
    if mode == "borrow":
        if result["requests"] != [0] * 6:
            raise ValueError("borrowed control allocated")
    elif mode == "copy":
        if result["requests"] != [1, size, 0, 0, 0, 0]:
            raise ValueError("copy calibration missing")
    elif mode not in page.ALL_ARMS or not result["allocation_calls"] or result["requested_bytes"] < size:
        raise ValueError("unresolved owned output")


def identity(binary):
    sources = page.source_identity()
    script = COUNTER.read_bytes()
    if page.git_blob(script) != COUNTER_PIN:
        raise ValueError("unreviewed GDB counter script")
    sources["harness_sha256"]["../sync/allocations.py"] = page.sha256(script)
    for name in ("counted.rt", "allocations.py", "test_allocations.py", "ALLOCATIONS.md"):
        sources["harness_sha256"][name] = page.sha256((ROOT / name).read_bytes())
    commit = subprocess.check_output(["git", "-C", ROOT, "rev-parse", "HEAD"],
                                     text=True, timeout=10).strip()
    version = subprocess.check_output(["gdb", "-nx", "--version"], text=True, timeout=10).splitlines()[0]
    return {**sources, "commit": commit, "binary_sha256": page.binary_hash(binary),
            "gdb": version, "platform": os.uname().machine, "kernel": os.uname().release,
            "runner_image": os.environ.get("ImageVersion"), "workflow_run": os.environ.get("GITHUB_RUN_ID"),
            "attempt": os.environ.get("GITHUB_RUN_ATTEMPT"), "rattle": os.environ.get("RATTLE_COMMIT")}


def observe(binary, args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("allocation envelope expired")
    # Keep GDB diagnostics on stderr so a missing symbol or failed assertion
    # remains diagnosable. The shared helper also checks the inferior exit.
    return subprocess.check_output(sync.debugger([str(binary), *args]), cwd=ROOT,
                                   stdin=subprocess.DEVNULL, timeout=min(remaining, 180))


def calibrate(binary, phase, deadline):
    output = observe(binary, ("calibrate",), deadline)
    requests = sync.counts(output)
    page.record({"type": "allocation_calibration", "phase": phase, "requests": requests})
    if output.splitlines().count(b"CALIBRATED") != 1 or requests != CALIBRATION:
        raise ValueError("unexpected allocate, allocate_zeroed or reallocate calibration")


def main():
    if len(sys.argv) != 1 or not __debug__ or sys.platform != "linux" or os.uname().machine != "x86_64":
        raise ValueError("expected the fixed Linux x86-64 allocation job")
    if tuple(ARMS)[2:] != page.ALL_ARMS or len(page.CELLS) != 5:
        raise ValueError("unexpected page plan")
    deadline = time.monotonic() + 1500
    binary = BINARY.resolve(strict=True)
    inputs = identity(binary)
    planned = len(page.CELLS) * len(ARMS)
    page.record({"type": "allocation_manifest", **inputs, "cells": page.CELLS, "arms": ARMS,
                 "symbols": SYMBOLS, "fuel": 0, "operations_per_sample": 1, "planned_samples": planned})
    if page.emit(binary, "verify") != b"VERIFIED\n":
        raise ValueError("bounded page verifier failed")
    calibrate(binary, "before", deadline)
    observed = 0
    for kind, rows in page.CELLS:
        expected = page.expected_page(kind, rows)
        fields = {"kind": kind, "rows": rows, "encoded_bytes": len(expected),
                  "encoded_sha256": page.sha256(expected)}
        for mode in ARMS:
            args = arguments(kind, rows, mode)
            output = observe(binary, args, deadline)
            result = parse_result(args, expected, output)
            page.record({"type": "allocation_raw", **fields, "mode": mode, "arguments": args,
                         "operations": 1, **result})
            validate(mode, result, len(expected))
            observed += 1
    calibrate(binary, "after", deadline)
    if observed != planned or BINARY.resolve(strict=True) != binary or identity(binary) != inputs:
        raise ValueError("incomplete observations or changed measurement inputs")
    if time.monotonic() > deadline:
        raise TimeoutError("allocation envelope expired")
    page.record({"type": "allocation_complete", "samples": observed, "calibrations": 2,
                 "binary_sha256": inputs["binary_sha256"]})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        page.record({"type": "allocation_refused", "category": type(error).__name__})
        raise
