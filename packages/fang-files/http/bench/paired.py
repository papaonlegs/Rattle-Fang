"""Compare checked local HTTP exchanges with Linux process CPU and heap counters."""

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import subprocess


ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("measure", ROOT / "benchmarks/sync/measure.py")
meter = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(meter)
SELECTORS_PER_BATCH = 64
CASES = (
    ("stream", 64, 8192, ("mutex", "owned")),
    ("stream", 1 << 20, 128, ("mutex", "owned")),
    ("buffered", 64, 8192, ("control",)),
    ("selection", 0, 32768, ("legacy", "core")),
    ("selection", 1, 32768, ("legacy", "core")),
)


def emit(**values):
    print(json.dumps(values, separators=(",", ":"), allow_nan=False), flush=True)


def allocations(binary, kind, size, mode, count):
    scenario = "selection:1" if kind == "selection" else kind
    command = [str(binary), scenario, mode, str(size), str(count), "--counters"]
    raw = subprocess.check_output(meter.debugger(command), timeout=120)
    counters = meter.counts(raw)
    calls = sum(counters[::2])
    requested = sum(counters[1::2])
    if kind == "selection" and (mode == "core" or size == 0):
        if calls or requested:
            raise ValueError(f"unexpected selection allocation in {mode}")
    elif calls < count or requested == 0:
        raise ValueError(f"missing expected heap activity in {mode}")
    return dict(requests=counters, allocations_per_op=calls / count, allocated_bytes_per_op=requested / count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allocations", action="store_true")
    args = parser.parse_args()
    name = "sync_allocations" if args.allocations else "profiles"
    binary = Path("bazel-bin/bench", name).resolve(strict=True)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    # The benchmark is single-threaded. Keep both arms on the same allowed
    # CPU so a vCPU migration cannot straddle the interval.
    cpu = min(os.sched_getaffinity(0))
    os.sched_setaffinity(0, {cpu})
    emit(event="start", kernel=platform.platform(), revision=revision, binary=name, cpu=cpu,
         sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
    if args.allocations:
        meter.calibrate(str(binary))
    for kind, size, count, modes in CASES:
        for pair in range(2 if args.allocations else 6):
            repeats = (8, 16)[pair] if args.allocations else count
            order = reversed(modes) if pair % 2 else modes
            for position, mode in enumerate(order):
                if args.allocations:
                    result = allocations(binary, kind, size, mode, repeats)
                else:
                    batch = SELECTORS_PER_BATCH if kind == "selection" else 1
                    scenario = f"selection:{batch}" if kind == "selection" else kind
                    if repeats % batch:
                        raise ValueError("incomplete selector batch")
                    result = meter.sample(str(binary), scenario, size, mode, repeats // batch)
                    if result["cpu_ns"] <= 0 or min(result["latencies_ns"]) <= 0:
                        raise ValueError(f"{kind} {mode} {size} pair {pair}: "
                                         f"CPU ns {result['cpu_ns']}, min ns {min(result['latencies_ns'])}")
                    result["operations_per_interval"] = batch
                    if batch > 1:
                        result["cpu_ns_per_op"] = result["cpu_ns"] / repeats
                        result["ops_per_s"] *= batch
                        for metric in ("latencies_ns", "p50_ns", "p55_ns", "p95_ns", "p99_ns"):
                            result["batch_" + metric] = result.pop(metric)
                emit(event="sample", kind=kind, size=size, count=repeats, pair=pair,
                     position=position, mode=mode, **result)
    if args.allocations:
        meter.calibrate(str(binary))
    emit(event="complete")


if __name__ == "__main__":
    main()
