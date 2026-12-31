"""Run an already-built SQLite coordinator on disposable Linux files."""

import argparse
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile


def emit(kind, **fields):
    print(json.dumps({"kind": kind, **fields}, sort_keys=True), flush=True)


def sample(binary, worker_count, queue, mode):
    with tempfile.TemporaryDirectory(prefix="fang-jobs-") as directory:
        root = Path(directory)
        usage = root / "usage"
        command = ["timeout", "--kill-after=5s", "110s", binary, root / "jobs.db", str(worker_count), mode, queue]
        timing = Path("/usr/bin/time")
        if timing.is_file():
            command = [timing, "-f", "%U %S %M", "-o", usage, *command]
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120,
            env={**os.environ, "LC_ALL": "C"},
        )
        if result.returncode:
            raise RuntimeError(f"exit {result.returncode} {result.stderr[-500:]}")
        fields = dict(token.split("=", 1) for token in result.stdout.split())
        if fields.pop("mode") != mode or fields.pop("queue") != queue:
            raise ValueError("unexpected workload")
        metrics = {name: int(number) for name, number in fields.items()}
        if (metrics["jobs"] != 1024 or metrics["workers"] != worker_count
                or metrics["claims"] != metrics["jobs"] or metrics["renewals"] != metrics["jobs"]):
            raise ValueError("unexpected operation count")
        if metrics["retry_us"] != 250:
            raise ValueError("unexpected contention policy")
        metrics["busy_total"] = sum(metrics[name] for name in ("busy_begin", "busy_operation", "busy_commit"))
        metrics["cpu_us_per_job"] = None
        metrics["peak_rss_kib"] = None
        if usage.exists():
            user, system, rss = usage.read_text().split()
            metrics["cpu_us_per_job"] = (float(user) + float(system)) * 1e6 / metrics["jobs"]
            metrics["peak_rss_kib"] = int(rss) or None
        return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=Path("bazel-bin/queue_benchmark"))
    parser.add_argument("--revision", required=True, help="exact source SHA used to build the binary")
    parser.add_argument("--pairs", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--workers", type=int, nargs="+", choices=(1, 4, 16), default=[1, 4, 16])
    args = parser.parse_args()
    emit("environment", revision=args.revision, rattle=os.getenv("RATTLE_COMMIT"),
         runner=os.getenv("ImageOS"), image_version=os.getenv("ImageVersion"),
         kernel=platform.platform(), cpu_count=os.cpu_count(), pairs=args.pairs,
         tempdir=tempfile.gettempdir(), workers=args.workers)
    errors = 0
    for workers in sorted(set(args.workers)):
        for queue in ("homogeneous", "mixed"):
            deltas = {}
            for number in range(1, args.pairs + 1):
                pair = {}
                order = ("fifo", "eligible") if number % 2 else ("eligible", "fifo")
                for mode in order:
                    key = dict(pair=number, workers=workers, queue=queue, mode=mode)
                    try:
                        metrics = sample(args.binary.resolve(), workers, queue, mode)
                    except (OSError, RuntimeError, subprocess.TimeoutExpired, KeyError, ValueError) as error:
                        errors += 1
                        emit("error", **key, message=str(error))
                        continue
                    emit("sample", **key, metrics=metrics)
                    pair[mode] = metrics
                if len(pair) == 2:
                    for name in ("claims_per_second", "claim_p99_ns", "renew_p99_ns",
                                 "busy_begin", "busy_operation", "busy_commit", "busy_total",
                                 "cpu_us_per_job", "peak_rss_kib"):
                        a, b = pair["fifo"][name], pair["eligible"][name]
                        if a is not None and b is not None:
                            deltas.setdefault(name, []).append(b - a)
            for name, values in deltas.items():
                emit("eligible_minus_fifo", workers=workers, queue=queue, metric=name,
                     pairs=len(values), median=statistics.median(values), low=min(values), high=max(values))
    emit("summary", errors=errors)
    return int(errors > 0)


if __name__ == "__main__":
    raise SystemExit(main())
