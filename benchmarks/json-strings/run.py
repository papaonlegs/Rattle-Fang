"""Compare JSON string work on one runner.

usage: run.py time REFERENCE CANDIDATE | run.py allocations SYNC_ALLOCATIONS

Print one JSON object per observation, then a completion record with the paired
changes. See README.md for the arms and for the decision rule.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import signal
import statistics
import subprocess
import sys

HELPER = Path(__file__).resolve().parents[1] / "sync/measure.py"
SHAPES = ("plain", "unicode", "escaped")
# Rows of a page, with the operations of one sample.
ROWS = {1: 8192, 10: 4096, 100: 1024}
MODES = ("parse", "index", "owned", "borrowed")
PAIRS = 6
METRICS = ("cpu_ns_per_op", "ops_per_s", "p50_ns", "p95_ns", "p99_ns", "peak_rss_kib")
# label, build, mode
ARMS = tuple(arm for mode in MODES[:3] for arm in (
    (f"{mode}-reference", "reference", mode), (f"{mode}-control", "reference", mode),
    (f"{mode}-candidate", "candidate", mode))) + (
    ("owned-again", "candidate", "owned"), ("borrowed", "candidate", "borrowed"))
# name, baseline, compared arm; the first of each two is a comparison of equal arms.
CHANGES = tuple(change for mode in MODES[:3] for change in (
    (f"{mode} noise", f"{mode}-reference", f"{mode}-control"),
    (f"{mode} scan", f"{mode}-reference", f"{mode}-candidate"))) + (
    ("accessor noise", "owned-candidate", "owned-again"), ("accessor borrow", "owned-candidate", "borrowed"))


def helper():
    spec = importlib.util.spec_from_file_location("sync_measure", HELPER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def oracle(shape, rows, output):
    """Check a printed page with an independent parser. Return its size."""
    document, size, end = output.split(b"\n")
    records = json.loads(document)
    if end or len(records) != rows:
        raise ValueError("incomplete page")
    if (b"\\" in document) != (shape == "escaped") or document.isascii() == (shape == "unicode"):
        raise ValueError("page has another shape")
    if sum(len(record[name].encode()) for record in records for name in ("id", "data")) != int(size):
        raise ValueError("strings differ from the independent parser")
    return len(document)


def schedule():
    """Rotate and reverse the arms, so that every arm takes every part of a round."""
    cells = [(shape, rows) for shape in SHAPES for rows in ROWS]
    for pair in range(PAIRS):
        shift = pair // 2 * 4
        order = ARMS[shift:] + ARMS[:shift]
        for cell in cells if pair % 2 == 0 else cells[::-1]:
            for arm in order if pair % 2 == 0 else order[::-1]:
                yield pair, cell, arm


def changes(rows):
    """Percent changes within each pair, with their median."""
    table = {}
    for (shape, count, label, pair), metrics in rows.items():
        for name, baseline, compared in CHANGES:
            if label == baseline:
                other = rows[shape, count, compared, pair]
                for metric in METRICS:
                    table.setdefault((shape, count, name, metric), []).append(
                        round(100 * (other[metric] / metrics[metric] - 1), 2))
    return [dict(shape=shape, rows=count, change=name, metric=metric, median=round(statistics.median(values), 2),
                 pairs=values) for (shape, count, name, metric), values in table.items()]


def emit(**row):
    print(json.dumps(row, allow_nan=False), flush=True)


def time_arms(reference, candidate):
    meter = helper()
    signal.signal(signal.SIGALRM, meter.timeout)
    builds = {"reference": reference, "candidate": candidate}
    hashes = {role: digest(path) for role, path in builds.items()}
    if hashes["reference"] == hashes["candidate"]:
        raise ValueError("both builds are the same")
    emit(type="inputs", binaries=hashes, driver=digest(__file__), helper=digest(HELPER))
    for shape in SHAPES:
        for rows in ROWS:
            pages = {subprocess.check_output([path, shape, "emit", str(rows), "1"], timeout=60)
                     for path in builds.values()}
            if len(pages) != 1:
                raise ValueError("the builds read different pages")
            emit(type="page", shape=shape, rows=rows, bytes=oracle(shape, rows, pages.pop()))
    observed = {}
    for pair, (shape, rows), (label, role, mode) in schedule():
        metrics = meter.sample(builds[role], shape, rows, mode, ROWS[rows])
        if not metrics["cpu_ns_per_op"]:
            raise ValueError("unresolved CPU time")
        emit(type="sample", shape=shape, rows=rows, arm=label, pair=pair, operations=ROWS[rows], **metrics)
        observed[shape, rows, label, pair] = metrics
    if {role: digest(path) for role, path in builds.items()} != hashes:
        raise ValueError("a build changed")
    emit(type="complete", samples=len(observed), changes=changes(observed))


def count_allocations(binary):
    meter = helper()
    meter.calibrate(binary)
    total = 0
    for shape in SHAPES:
        for rows in ROWS:
            seen = {}
            for mode in MODES:
                raw = subprocess.check_output(meter.debugger([binary, shape, mode, str(rows)]), timeout=180)
                requests = meter.counts(raw)
                seen[mode] = sum(requests[::2])
                emit(type="allocations", shape=shape, rows=rows, mode=mode, requests=requests,
                     calls=seen[mode], bytes=sum(requests[1::2]))
                total += 1
            # Validation allocates nothing, and borrowing plain text adds nothing to the index.
            if seen["parse"] or seen["owned"] < seen["index"] + 2 * rows:
                raise ValueError("unexpected allocation counts")
            if shape != "escaped" and seen["borrowed"] != seen["index"]:
                raise ValueError("a borrowed string allocated")
    meter.calibrate(binary)
    emit(type="complete", samples=total, binary=digest(binary))


if __name__ == "__main__":
    {"time": time_arms, "allocations": count_allocations}[sys.argv[1]](*sys.argv[2:])
