"""Paired UUIDv7 timings and independent allocation counts on Linux x86-64."""
import argparse
import hashlib
import importlib.util
import itertools
import json
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess

HERE = Path(__file__).resolve().parent
CONTROLS = ("fixed", "heap", "copied")


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


batch = module("batch", HERE / "bench_batch.py")
meter = module("meter", HERE.parents[2] / "benchmarks/sync/measure.py")


def emit(kind, **row):
    print(json.dumps(dict(kind=kind, **row), allow_nan=False), flush=True)


def executable(directory, name):
    return str((Path(directory) / name).resolve(strict=True))


def identity(spec):
    sha, directory = spec
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("use the full source SHA")
    result = {"sha": sha}
    for name in ("sync_allocations", "batch_benchmark"):
        path = executable(directory, name)
        dynamic = subprocess.check_output(["readelf", "-dW", path], text=True,
                                          env={**os.environ, "LC_ALL": "C"})
        provider = re.findall(r"\(NEEDED\).*?\[(lib(?:ssl|crypto)\.so[^]]*)\]", dynamic)
        if "libcrypto.so.3" not in provider or set(provider) - {"libssl.so.3", "libcrypto.so.3"}:
            raise ValueError("the paired benchmark requires the system OpenSSL 3 provider")
        result[name] = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return result


def allocations(label, directory):
    path = executable(directory, "sync_allocations")
    meter.calibrate(path)
    for count, arm in itertools.product(batch.COUNTS, batch.ARMS):
        previous = None
        for rounds in (4, 8):
            output = subprocess.check_output(
                meter.debugger([path, arm, str(count), str(rounds)]), timeout=90,
                stderr=subprocess.DEVNULL)
            fields = meter.counts(output)
            calls, requested = sum(fields[::2]), sum(fields[1::2])
            if calls < rounds or requested < 16 * count * rounds:
                raise ValueError("missing UUID result allocation")
            if previous is not None and fields != [2 * n for n in previous]:
                raise ValueError("allocation counts are not proportional to batches")
            previous = fields
            emit("allocation", source=label, arm=arm, count=count, rounds=rounds,
                 requests=fields, calls_per_batch=calls / rounds,
                 bytes_per_batch=requested / rounds, bytes_per_id=requested / (rounds * count))


def measure(label, directory, arm, count, block, position, order):
    path = executable(directory, "batch_benchmark")
    row = batch.sample(path, arm, count)
    # The original script describes candidate-only logical storage, which
    # differs between revisions. Keep only actual timing and work counters.
    keys = ("rounds", "ids", "user_seconds", "system_seconds", "wall_ns_per_uuid",
            "cpu_ns_per_uuid", "provider_calls_per_batch")
    values = {key: row[key] for key in keys}
    values["ids_per_s"] = 1e9 / row["wall_ns_per_uuid"]
    emit("sample", source=label, arm=arm, count=count, block=block, position=position,
         source_position=order, **values)
    return values


def compare(count, left, right, samples):
    changes = {}
    for key in ("cpu_ns_per_uuid", "ids_per_s"):
        delta = [100 * (samples[right, i][key] / samples[left, i][key] - 1) for i in range(6)]
        changes[key] = {"median_percent": statistics.median(delta), "pairs_percent": delta}
    emit("paired", count=count, baseline=left, compared=right, **changes)


def timing(sources, arms):
    for count in batch.COUNTS:
        samples = {}
        for label, arm in itertools.product(sources, arms):
            batch.sample(executable(sources[label][1], "batch_benchmark"), arm, count)
        for block, order in enumerate(itertools.permutations(arms)):
            for position, arm in enumerate(order):
                for rank, label in enumerate(list(sources)[::1 if block % 2 == 0 else -1]):
                    samples[(label, arm), block] = measure(
                        label, sources[label][1], arm, count, block, position, rank)
        for label in sources:
            for arm in arms:
                values = {}
                for key in ("cpu_ns_per_uuid", "ids_per_s"):
                    values[key] = statistics.median(samples[(label, arm), i][key] for i in range(6))
                emit("median", count=count, source=label, arm=arm, **values)
                if label == "candidate":
                    compare(count, ("baseline", arm), (label, arm), samples)
            if arms == CONTROLS:
                for arm in ("heap", "copied"):
                    compare(count, (label, "fixed"), (label, arm), samples)
            else:
                for arm in ("atuin-reference", "repeated"):
                    compare(count, (label, arm), (label, "batch"), samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("diagnose", "compare"))
    parser.add_argument("--baseline", nargs=2, metavar=("SHA", "BIN_DIR"), required=True)
    parser.add_argument("--candidate", nargs=2, metavar=("SHA", "BIN_DIR"))
    args = parser.parse_args()
    sources = {"baseline": args.baseline}
    if args.mode == "compare":
        if not args.candidate or args.baseline[0] == args.candidate[0]:
            parser.error("comparison requires two different revisions")
        sources["candidate"] = args.candidate
    elif args.candidate:
        parser.error("diagnose takes the baseline only")
    ids = {key: identity(value) for key, value in sources.items()}
    emit("metadata", sources=ids, mode=args.mode, platform=platform.platform(),
         model=next((x.split(":", 1)[1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
                     if x.startswith("model name")), None),
         cpus=sorted(os.sched_getaffinity(0)), compiler=os.environ["RATTLE_COMMIT"],
         openssl=subprocess.check_output(["openssl", "version"], text=True).strip(),
         provider="system", rounds=6, max_ids=batch.MAX_IDS)
    for label, (_, directory) in sources.items():
        allocations(label, directory)
    if args.mode == "diagnose":
        timing(sources, CONTROLS)
    timing(sources, batch.ARMS)
    if ids != {key: identity(value) for key, value in sources.items()}:
        raise RuntimeError("benchmark binary changed")
    emit("complete", sources=ids)


if __name__ == "__main__":
    main()
