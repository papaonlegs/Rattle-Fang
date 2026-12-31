"""Linux worker admission controls, sustained saturation and recovery."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import re
import signal
import statistics
import subprocess
import time

PHASES = ("steady", "burst", "sustained", "recovery")
ARMS = ("local", "executor")
CLIENTS = (1, 4, 16)
METRICS = ("offers", "accepted", "completed", "refused", "retries", "retries_per_offer",
           "active_completed", "active_jobs_per_s", "jobs_per_s_with_drain",
           "cpu_ns_per_completion", "p99_ns", "peak_kib", "drain_ns",
           "retried_completed", "refused_retries", "late_waves", "worst_lag_ns")

spec = importlib.util.spec_from_file_location(
    "meter", Path(__file__).resolve().parents[3] / "benchmarks/sync/measure.py")
meter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(meter)


def emit(kind, **row):
    print(json.dumps(dict(kind=kind, **row), allow_nan=False), flush=True)


def percentile(values):
    return sorted(values)[math.ceil(len(values) * 0.99) - 1] if values else None


def parse(lines, name, clients, cpu, peak):
    marker, *fields = next(lines).split()
    if marker != b"PHASE":
        raise RuntimeError("missing phase")
    offers, refused, retries, elapsed, late, lag = map(int, fields)
    expected = {"sustained": 65536, "recovery": 2048}.get(name, 256 * clients)
    if (offers != expected or not 0 <= refused < offers or min(retries, late, lag) < 0
            or min(cpu, peak, elapsed) <= 0):
        raise ValueError(f"inconsistent accounting in {name}")
    accepted = offers - refused
    if name == "steady" and refused:
        raise ValueError("steady state lost work")
    if name == "sustained" and (not refused or accepted < 32 * 100 or elapsed < 2048000000):
        raise ValueError("did not sustain saturation across 100 queue turnovers")
    if name == "recovery" and elapsed < 1024000000:
        raise ValueError("truncated recovery interval")
    jobs = [list(map(int, next(lines).split())) for _ in range(accepted)]
    ids, waits, finishes, attempts = zip(*jobs, strict=True)
    if (len(set(ids)) != accepted or min(ids) < 0 or max(ids) >= offers or min(waits) < 0
            or min(finishes) <= 0 or min(attempts) < 0 or sum(attempts) > retries
            or any(wait > finish for wait, finish in zip(waits, finishes))):
        raise ValueError("broken job identity, timing or retry count")
    active = sum(finish <= elapsed for finish in finishes)
    drain = max(0, max(finishes) - elapsed)
    if accepted - active > 32 + 8:
        raise ValueError("more outstanding jobs than queue plus workers")
    retried = [w for w, n in zip(waits, attempts) if n]
    return dict(phase=name, offers=offers, refused=refused, accepted=accepted,
                completed=len(jobs), active_completed=active, retries=retries,
                retries_per_offer=retries / offers, retried_completed=len(retried),
                refused_retries=retries - sum(attempts), p99_ns=percentile(waits),
                retried_p99_ns=percentile(retried),
                immediate_p99_ns=percentile([w for w, n in zip(waits, attempts) if not n]),
                active_jobs_per_s=active * 1e9 / elapsed, elapsed_ns=elapsed,
                drain_ns=drain, drained=len(jobs) - active,
                jobs_per_s_with_drain=len(jobs) * 1e9 / (elapsed + drain),
                cpu_ns=cpu, cpu_ns_per_completion=cpu / len(jobs), peak_kib=peak,
                late_waves=late, worst_lag_ns=lag, jobs=jobs)


def marker(proc, expected):
    if proc.stdout.readline() != (expected + "\n").encode():
        raise ValueError(f"expected {expected}")


def release(proc):
    proc.stdin.write(b"G")
    proc.stdin.flush()


def trial(binary, arm, clients):
    usage = []
    with subprocess.Popen([binary, arm, str(clients), "intervals"],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        signal.alarm(40)
        try:
            clock = meter.process_clock(proc.pid)
            for name in PHASES:
                marker(proc, "READY " + name)
                start = time.clock_gettime_ns(clock)
                release(proc)
                marker(proc, "DRAINED " + name)
                cpu = time.clock_gettime_ns(clock) - start
                usage.append((cpu, meter.peak_kib(proc.pid)))
                release(proc)
            raw, _ = proc.communicate(timeout=10)
            if proc.returncode:
                raise RuntimeError(f"worker benchmark exited {proc.returncode}")
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                proc.kill()
    lines = iter(raw.splitlines())
    rows = [parse(lines, name, clients, cpu, peak)
            for name, (cpu, peak) in zip(PHASES, usage, strict=True)]
    if next(lines, None) is not None:
        raise ValueError("trailing worker samples")
    return rows


def identity(specification):
    revision, binary = specification
    if not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("expected full SHA")
    return dict(sha=revision, binary_sha256=hashlib.sha256(Path(binary).read_bytes()).hexdigest())


def comparison(samples, clients, phase, left, right, rounds):
    changes = {}
    for key in METRICS:
        pairs = [(samples[clients, phase, left, i][key], samples[clients, phase, right, i][key])
                 for i in range(rounds)]
        diff = [b - a for a, b in pairs]
        values = [100 * (b / a - 1) for a, b in pairs if a]
        changes[key] = dict(median_difference=statistics.median(diff),
                            median_percent=statistics.median(values) if len(values) == rounds else None,
                            increases=sum(n > 0 for n in diff), decreases=sum(n < 0 for n in diff))
    emit("paired", clients=clients, phase=phase, baseline=left, compared=right, changes=changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", nargs=2, metavar=("SHA", "BINARY"), required=True)
    parser.add_argument("--candidate", nargs=2, metavar=("SHA", "BINARY"))
    parser.add_argument("--rounds", type=int, default=6)
    parser.add_argument("--waiting", action="store_true",
                        help="also run producers that wait for a busy lock inside the executor")
    args = parser.parse_args()
    if args.rounds < 6 or args.rounds % 2:
        parser.error("at least six balanced pairs required")
    arms = ARMS + ("waiting",) if args.waiting else ARMS
    sources = {"baseline": args.baseline}
    if args.candidate:
        if args.candidate[0] == args.baseline[0]:
            parser.error("expected different source revisions")
        sources["candidate"] = args.candidate
    identities = {label: identity(spec) for label, spec in sources.items()}
    emit("metadata", sources=identities, compiler=os.environ["RATTLE_COMMIT"],
         rounds=args.rounds, model=next((x.split(":", 1)[1].strip()
            for x in Path("/proc/cpuinfo").read_text().splitlines() if x.startswith("model name")), None),
         cpus=sorted(os.sched_getaffinity(0)), platform=platform.platform(),
         job_fields=["id", "wait_ns", "finish_ns", "retries"],
         workers=8, waiting=32, service_ms=1, job_cost=1, wave=16,
         sustained_period_us=500, recovery_period_us=8000)
    signal.signal(signal.SIGALRM, meter.timeout)
    samples = {}
    for i in range(args.rounds):
        for clients in CLIENTS[i % 3:] + CLIENTS[:i % 3]:
            # Reverse all positions for the second member of each pair.
            order = [(s, a) for s in sources for a in arms]
            for position, (label, arm) in enumerate(order[::-1] if i % 2 else order):
                for row in trial(sources[label][1], arm, clients):
                    emit("sample", source=label, arm=arm, clients=clients, pair=i,
                         position=position, **row)
                    samples[clients, row["phase"], (label, arm), i] = {k: row[k] for k in METRICS}
    for clients in CLIENTS:
        for phase in PHASES:
            for label in sources:
                for arm in arms:
                    medians = {k: statistics.median(samples[clients, phase, (label, arm), i][k]
                               for i in range(args.rounds)) for k in METRICS}
                    emit("median", clients=clients, phase=phase, source=label, arm=arm, **medians)
                    if label == "candidate":
                        comparison(samples, clients, phase, ("baseline", arm), (label, arm), args.rounds)
                comparison(samples, clients, phase, (label, "local"), (label, "executor"), args.rounds)
                if args.waiting:
                    comparison(samples, clients, phase, (label, "executor"), (label, "waiting"), args.rounds)
    if identities != {label: identity(spec) for label, spec in sources.items()}:
        raise ValueError("executable changed during measurement")
    emit("complete", sources=identities)


if __name__ == "__main__":
    main()
