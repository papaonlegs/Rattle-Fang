"""Bounded paired storage comparisons. No network, server or production objects."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import tempfile


def emit(kind, **values):
    print(json.dumps({"kind": kind, **values}, sort_keys=True), flush=True)


def sample(binary, backend, mib, base):
    with tempfile.TemporaryDirectory(dir=base, prefix="file-pair-") as directory:
        root = Path(directory)
        store = root / "store"
        store.mkdir(mode=0o700)
        usage = root / "usage"
        command = ["timeout", "--kill-after=5s", "240s", f"./bazel-bin/{binary}",
                   "memory" if backend == "memory" else store, str(mib)]
        timer = shutil.which("time")
        if timer is not None:
            command = [timer, "-f", "%U %S %M", "-o", usage, *command]
        result = subprocess.run(command, capture_output=True, text=True, timeout=250,
                                env={**os.environ, "LC_ALL": "C"})
        if result.returncode:
            raise RuntimeError(f"exit {result.returncode} {result.stderr[-300:]}")
        metrics = {k: int(v) for k, v in (pair.split("=", 1) for pair in result.stdout.split())}
        if metrics["bytes"] != mib * 1048576:
            raise ValueError("unexpected workload")
        if backend == "file" and (store / "object-1").stat().st_size != metrics["bytes"]:
            raise ValueError("unexpected published length")
        for stage in ("write", "read"):
            metrics[stage + "_mib_s"] = mib * 1e9 / metrics[stage + "_ns"]
        metrics.update(cpu_us_per_mib=None, peak_rss_kib=None)
        if usage.exists():
            user, system, rss = usage.read_text().split()
            # One MiB written and one MiB verified per unit.
            metrics.update(cpu_us_per_mib=(float(user) + float(system)) * 1e6 / mib,
                           peak_rss_kib=int(rss) or None)
        return metrics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--revision", required=True, help="exact source SHA used to build both binaries")
    parser.add_argument("--pairs", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--size-mib", choices=(1, 100, 5120), type=int, default=100)
    parser.add_argument("--directory", type=Path, default=Path(tempfile.gettempdir()))
    args = parser.parse_args()
    base = args.directory.resolve(strict=True)
    filesystem = subprocess.check_output(["stat", "-f", "-c", "%T", base], text=True).strip()
    if args.size_mib == 5120 and filesystem in ("tmpfs", "ramfs"):
        raise SystemExit("select a file-backed directory for the 5 GiB workload")
    if shutil.disk_usage(base).free < (args.size_mib + 128) * 1048576:
        raise SystemExit("insufficient free space for the file-backed workload")
    emit("environment", revision=args.revision, rattle=os.getenv("RATTLE_COMMIT"),
         runner=os.getenv("ImageOS"), image_version=os.getenv("ImageVersion"), kernel=platform.platform(),
         filesystem=filesystem, cpu_count=os.cpu_count(), pairs=args.pairs,
         mib=args.size_mib, chunk_bytes=1048576, workers=1)
    errors = 0
    for backend in (["file"] if args.size_mib == 5120 else ["memory", "file"]):
        deltas = {}
        for number in range(1, args.pairs + 1):
            order = ("direct", "benchmark") if number % 2 else ("benchmark", "direct")
            pair = {}
            for binary in order:
                fields = dict(pair=number, backend=backend, binary=binary)
                try:
                    metrics = sample(binary, backend, args.size_mib, base)
                except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired,
                        KeyError, ZeroDivisionError) as error:
                    emit("error", **fields, message=str(error))
                    errors += 1
                    continue
                emit("sample", **fields, metrics=metrics)
                pair[binary] = metrics
            if len(pair) == 2:
                for key in ("write_mib_s", "read_mib_s", "peak_rss_kib", "cpu_us_per_mib"):
                    first, second = pair["direct"][key], pair["benchmark"][key]
                    if first is not None and second is not None:
                        deltas.setdefault(key, []).append(second - first)
        for key, values in deltas.items():
            emit("fang_minus_direct", backend=backend, metric=key, pairs=len(values),
                 low=min(values), median=statistics.median(values), high=max(values))
    emit("summary", errors=errors)
    return int(errors > 0)


if __name__ == "__main__":
    raise SystemExit(main())
