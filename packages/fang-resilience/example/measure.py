"""Compare inbound admission guards on one Linux x86-64 runner."""
import argparse
import hashlib
import importlib.util
import itertools
import json
from pathlib import Path
import platform
import signal
import statistics
import subprocess

ARMS = ("mcp", "files", "git", "shared")
# Every implementation occupies each position once per four rounds.
ORDERS = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
COUNT = 65536
METRICS = ("ops_per_s", "cpu_ns_per_op", "p99_ns")


def emit(kind, **row):
    print(json.dumps(dict(kind=kind, **row), allow_nan=False), flush=True)


def meter_module():
    path = Path(__file__).resolve().parents[3] / "benchmarks/sync/measure.py"
    spec = importlib.util.spec_from_file_location("sync_measure", path)
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    return meter


def allocations(meter, binary):
    meter.calibrate(binary)
    for arm, admitted in itertools.product(ARMS, (True, False)):
        for count in (8, 16):
            raw = subprocess.check_output(
                meter.debugger([binary, arm, str(int(admitted)), str(count)]), timeout=90)
            requests = meter.counts(raw)
            emit("allocation", arm=arm, admitted=admitted, clients=1, offers=count,
                 requests=requests, calls_per_op=sum(requests[::2]) / count,
                 bytes_per_op=sum(requests[1::2]) / count)


def timing(meter, binary):
    signal.signal(signal.SIGALRM, meter.timeout)
    cases = list(itertools.product((1, 4, 16), (True, False)))
    samples = {}
    rounds = ORDERS * 2
    for pair, order in enumerate(rounds):
        for clients, admitted in cases if pair % 2 == 0 else cases[::-1]:
            for position, index in enumerate(order):
                arm = ARMS[index]
                row = meter.sample(binary, arm, int(admitted), str(clients), COUNT)
                if (row["cpu_ns"] <= 0 or row["p99_ns"] <= 0
                        or min(row["latencies_ns"]) < 0):
                    raise ValueError(f"invalid timer for {arm} round {pair}")
                emit("sample", arm=arm, clients=clients, admitted=admitted,
                     pair=pair, position=position, offers=COUNT,
                     accepted=COUNT if admitted else 0, refused=0 if admitted else COUNT, **row)
                samples[pair, clients, admitted, arm] = {key: row[key] for key in METRICS}

    for clients, admitted in cases:
        for arm in ARMS:
            rows = [samples[pair, clients, admitted, arm] for pair in range(len(rounds))]
            medians = {k: statistics.median(row[k] for row in rows) for k in METRICS}
            emit("median", arm=arm, clients=clients, admitted=admitted, **medians)
            if arm == "shared":
                continue
            changes = {}
            for key in METRICS:
                changes[key] = statistics.median(
                    100 * (samples[pair, clients, admitted, "shared"][key] / row[key] - 1)
                    for pair, row in enumerate(rows))
            emit("paired_percent", baseline=arm, clients=clients, admitted=admitted, **changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("timing", "allocations"))
    parser.add_argument("binary", type=Path)
    parser.add_argument("--revision", required=True, help="exact source revision")
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    meter = meter_module()
    emit("run", mode=args.mode, revision=args.revision, platform=platform.platform(),
         executable_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
    if args.mode == "timing":
        timing(meter, str(binary))
    else:
        allocations(meter, str(binary))
    emit("complete", mode=args.mode)


if __name__ == "__main__":
    main()
