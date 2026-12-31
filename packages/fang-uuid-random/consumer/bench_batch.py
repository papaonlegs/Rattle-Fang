#!/usr/bin/env python3
"""Compare the three UUID generation kernels, without recording UUID values."""
import argparse
import hashlib
import itertools
import json
import os
import platform
import resource
import statistics
import subprocess
import time
from pathlib import Path

ARMS = ("repeated", "atuin-reference", "batch")
COUNTS = (1, 100, 128)
MAX_IDS = 1_048_576


def sample(binary, arm, count):
    rounds = MAX_IDS // count
    ids = rounds * count
    expected = f"UUID_BATCH_BENCH count={count} rounds={rounds} ids={ids}\n".encode()
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    run = subprocess.run([str(binary), arm, str(count)], capture_output=True, timeout=60)
    wall_ns = time.perf_counter_ns() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    if run.returncode != 0 or run.stdout != expected or run.stderr:
        # Never copy a child's unexpected output into logs or artifacts.
        raise RuntimeError(f"benchmark failed for {arm}/{count}: exit={run.returncode}")
    user = after.ru_utime - before.ru_utime
    system = after.ru_stime - before.ru_stime
    if user + system <= 0 or wall_ns <= 0:
        raise RuntimeError("CPU or wall measurement unavailable")
    return {
        "arm": arm, "count": count, "rounds": rounds, "ids": ids,
        "user_seconds": user, "system_seconds": system,
        "cpu_ns_per_uuid": (user + system) * 1e9 / ids,
        "wall_ns_per_uuid": wall_ns / ids,
        "ids_per_s": ids * 1e9 / wall_ns,
        # Source-level counts, not instrumented production provider counters.
        "provider_calls_per_batch": count if arm == "repeated" else 1,
        # Logical random storage only; result vector of 16*count is common.
        "random_storage_bytes": 10 if arm == "repeated" else 10 * count if arm == "heap" else 1280,
        "projection_scratch_bytes": 10 if arm == "batch" else 8 if arm == "atuin-reference" else 0,
        "result_payload_bytes": 16 * count,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not binary.is_file():
        raise ValueError("benchmark binary is not a regular file")
    sha = hashlib.sha256(binary.read_bytes()).hexdigest()
    cpu_model = next((line.split(":", 1)[1].strip()
                      for line in Path("/proc/cpuinfo").read_text().splitlines()
                      if line.startswith("model name") and ":" in line), "unavailable")
    rows = []
    # Each complete sample is a fresh process. Warm the runner, not the
    # measured provider context, then balance all six process orders per size.
    for count in COUNTS:
        for arm in ARMS:
            sample(binary, arm, count)
        for block, order in enumerate(itertools.permutations(ARMS)):
            for position, arm in enumerate(order):
                row = sample(binary, arm, count)
                row.update(block=block, position=position)
                rows.append(row)
    summary = []
    for count in COUNTS:
        for arm in ARMS:
            chosen = [r for r in rows if r["count"] == count and r["arm"] == arm]
            if len(chosen) != 6:
                raise RuntimeError("missing measured sample")
            cpu = [r["cpu_ns_per_uuid"] for r in chosen]
            wall = [r["wall_ns_per_uuid"] for r in chosen]
            summary.append({
                "count": count, "arm": arm, "samples": len(chosen),
                "median_cpu_ns_per_uuid": statistics.median(cpu),
                "min_cpu_ns_per_uuid": min(cpu), "max_cpu_ns_per_uuid": max(cpu),
                "median_wall_ns_per_uuid": statistics.median(wall),
                "median_ids_per_s": statistics.median(r["ids_per_s"] for r in chosen),
                **{k: chosen[0][k] for k in ("provider_calls_per_batch", "random_storage_bytes",
                                               "projection_scratch_bytes", "result_payload_bytes")},
            })
    if hashlib.sha256(binary.read_bytes()).hexdigest() != sha:
        raise RuntimeError("benchmark executable changed during measurements")
    metadata = {
        "head": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "compiler_revision": os.environ.get("RATTLE_COMMIT", "unavailable"),
        "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
        "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "local"),
        "provider": "system", "binary_sha256": sha,
        "cpu_model": cpu_model, "platform": platform.platform(),
        "allowed_cpus": sorted(os.sched_getaffinity(0)),
        "provider_counts": "source-level and private seam; no provider instrumentation in timing",
        "memory": "logical random/projection/result bytes, not allocator or process peak RSS",
        "timestamp_policy": "identical caller timestamps prepared outside generation in each sample",
        "measurement": "process CPU includes startup, batching, common structural validation and cleanup",
        "reference": "Fang-Atuin ca23ff34422712debc7572da6b75ee57f863b2ef cmd/store.rt draw and projection only",
    }
    args.output.mkdir(parents=True, exist_ok=False)
    (args.output / "batch-samples.json").write_text(json.dumps({
        "metadata": metadata, "samples": rows, "summary": summary,
    }, indent=2) + "\n")
    lines = ["| Count | Arm | CPU ns/UUID median (min–max) | Wall ns/UUID median | IDs/s median | Provider calls/batch | Random bytes | Projection scratch bytes | Result bytes |",
             "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for s in summary:
        lines.append(f"| {s['count']} | {s['arm']} | {s['median_cpu_ns_per_uuid']:.1f} "
                     f"({s['min_cpu_ns_per_uuid']:.1f}–{s['max_cpu_ns_per_uuid']:.1f}) | "
                     f"{s['median_wall_ns_per_uuid']:.1f} | {s['median_ids_per_s']:.1f} | {s['provider_calls_per_batch']} | "
                     f"{s['random_storage_bytes']} | {s['projection_scratch_bytes']} | {s['result_payload_bytes']} |")
    (args.output / "batch-summary.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
