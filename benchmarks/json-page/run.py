"""Fixed, output-only JSON page comparison for an approved Linux CI job.

Reuse the ordinary sync timing protocol; do not invoke its HTTP, PostgreSQL,
allocation, or debugger paths. This script emits observations, never a verdict.
"""
import hashlib
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent
HELPER = REPO / "benchmarks/sync/measure.py"
BINARY = ROOT / "bazel-bin/json_page_profile"
OPERATIONS = 512
MAX_DOCUMENT_BYTES = 1048576
MAX_RUN_SECONDS = 1800
MAIN_ARMS = ("nested", "buffer", "fixed")
ALL_ARMS = (*MAIN_ARMS, "buffer-grow", "fixed-grow")
CELLS = (("page-plain", 0), ("page-plain", 1), ("page-escaped", 1),
         ("page-plain", 100), ("page-escaped", 100))
SOURCE_BASE = "d87acfe561049ff525caa088098cf7d82917fbb0"
# Ordinary source markers, not an independent proof or whole-tree receipt.
SOURCE_PINS = {
    "benchmarks/sync/measure.py": "61626acb6f7e479a68a636c1df73cbe11f8f0870",
    "src/json_record.rt": "2bb9a8a4d43e08ff26efe08ec3887875ba57cb6d",
    "src/json.rt": "73bf0f2b2750f7be7593ccd827b0bb2c5dbbeb7a",
}
HARNESS_FILES = (".bazelversion", "MODULE.bazel", "BUILD.bazel", "main.rt",
                 "run.py", "test_run.py", "README.md")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest()


def binary_hash(path):
    digest = hashlib.sha256()
    with path.open("rb") as binary:
        for chunk in iter(lambda: binary.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def source_identity():
    pins = {}
    for name, pin in SOURCE_PINS.items():
        content = (REPO / name).read_bytes()
        if git_blob(content) != pin:
            raise ValueError("ordinary source marker differs from reviewed source")
        pins[name] = {"git_blob": pin, "sha256": sha256(content)}
    harness = {name: sha256((ROOT / name).read_bytes()) for name in HARNESS_FILES}
    return {"source_base": SOURCE_BASE, "markers": pins, "harness_sha256": harness}


def oracle_value(profile, rows):
    if (profile, rows) not in CELLS:
        raise ValueError("unexpected page cell")
    escaped = profile == "page-escaped"
    pattern = 'ab"\\\n\t\x01éz'.encode("utf-8") if escaped else b"0123456789"
    assert len(pattern) == 10
    tag = 'edge"\\\n\t\x01\x7fé' if escaped else "history"
    output = []
    for row in range(rows):
        data = (f"{row:02d}".encode("ascii") + (pattern * 75)[2:]).decode("utf-8")
        assert len(data.encode("utf-8")) == 750
        output.append({
            "id": "synthetic-id",
            "idx": (0, 1, -1, -(1 << 63), (1 << 63) - 1)[row % 5],
            "host": {"id": "synthetic-host", "name": ""},
            "timestamp": (1 << 63) - 1,
            "version": "v1",
            "tag": tag,
            "data": {"data": data, "content_encryption_key": "synthetic-label"},
        })
    return output


def canonical(value):
    # Independent byte oracle for our closed fixture types. Fang emits all
    # C0 controls as lowercase \u00xx; Python's ordinary JSON short-escapes
    # differ, so use a code-point walk and independently parse the result.
    if isinstance(value, str):
        result = ['"']
        for char in value:
            if ord(char) < 32:
                result.append(f"\\u{ord(char):04x}")
            elif char in ('"', "\\"):
                result.append("\\" + char)
            else:
                result.append(char)
        return "".join(result) + '"'
    if type(value) is int:
        return str(value)
    if type(value) is list:
        return "[" + ",".join(canonical(item) for item in value) + "]"
    if type(value) is dict:
        return "{" + ",".join(canonical(key) + ":" + canonical(item)
                              for key, item in value.items()) + "}"
    raise TypeError("unexpected oracle value")


def expected_page(profile, rows):
    value = oracle_value(profile, rows)
    encoded = canonical(value).encode("utf-8")
    if len(encoded) > MAX_DOCUMENT_BYTES or json.loads(encoded) != value:
        raise ValueError("invalid synthetic output oracle")
    return encoded


def schedule():
    # Primary all six three-arm orders. A/A controls run among those groups,
    # with identical JsonBuffer code and alternating first label. Reverse cell
    # order on alternating repeats. Growth panels are separate paired samples.
    for pair, order in enumerate(itertools.permutations(MAIN_ARMS)):
        cells = CELLS if pair % 2 == 0 else CELLS[::-1]
        for kind, size in cells:
            aa = [("buffer-a", "buffer"), ("buffer-b", "buffer")]
            if pair % 2:
                aa.reverse()
            if pair < 4 and pair % 2 == 0:
                for label, mode in aa:
                    yield ("aa", kind, size, pair, label, mode)
            for mode in order:
                yield ("primary", kind, size, pair, mode, mode)
            if pair < 4 and pair % 2:
                for label, mode in aa:
                    yield ("aa", kind, size, pair, label, mode)
    nonempty = CELLS[1:]
    for pair in range(4):
        for kind, size in (nonempty if pair % 2 == 0 else nonempty[::-1]):
            for family in ("buffer", "fixed"):
                order = (family, family + "-grow")
                if pair % 2:
                    order = order[::-1]
                for mode in order:
                    yield ("growth-" + family, kind, size, pair, mode, mode)
    components = tuple(
        (name + "-" + flavor, rows)
        for name in ("classify", "quote")
        for flavor in ("plain", "escaped")
        for rows in (1, 100)
    ) + (("decimal", 1), ("decimal", 100))
    for repeat in range(4):
        for kind, size in (components if repeat % 2 == 0 else components[::-1]):
            yield ("component", kind, size, repeat, "component", "component")


def positive_number(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def validate_sample(metrics, envelope_ns, affinity):
    expected = {"ops_per_s", "p50_ns", "p55_ns", "p95_ns", "p99_ns",
                "cpu_ns_per_op", "cpu_ns", "peak_rss_kib", "latencies_ns"}
    if set(metrics) != expected or not affinity or not positive_number(envelope_ns):
        raise ValueError("unexpected sample shape")
    raw = metrics["latencies_ns"]
    if not isinstance(raw, list) or len(raw) != OPERATIONS:
        raise ValueError("incomplete raw sample")
    if any(type(ns) is not int or ns <= 0 for ns in raw):
        raise ValueError("invalid or unresolved raw latency")
    if any(not positive_number(metrics[key]) for key in expected - {"latencies_ns"}):
        raise ValueError("invalid or unresolved sample metric")
    for key in ("cpu_ns", "peak_rss_kib"):
        if type(metrics[key]) is not int:
            raise ValueError("invalid integral measurement")
    ordered = sorted(raw)
    for percentile in (50, 55, 95, 99):
        if metrics[f"p{percentile}_ns"] != ordered[math.ceil(OPERATIONS * percentile / 100) - 1]:
            raise ValueError("percentile does not match raw samples")
    # The existing helper retains rate rather than elapsed_ns; this is a
    # reconstructed interval, not an additional direct clock observation.
    elapsed_ns = round(OPERATIONS * 1e9 / metrics["ops_per_s"])
    if elapsed_ns < sum(raw) - 1 or elapsed_ns > envelope_ns + 1:
        raise ValueError("inconsistent elapsed window")
    if not math.isclose(metrics["cpu_ns_per_op"], metrics["cpu_ns"] / OPERATIONS,
                        rel_tol=1e-12, abs_tol=1e-6):
        raise ValueError("inconsistent CPU per operation")
    if metrics["cpu_ns"] > envelope_ns * len(affinity) + 1000000:
        raise ValueError("physically implausible child CPU accounting")
    return elapsed_ns


def parse_emit(stdout, expected):
    parts = stdout.split(b"\n")
    if len(parts) != 3 or parts[-1] != b"" or parts[0] != expected:
        raise ValueError("encoded bytes differ from independent oracle")
    counts = parts[1].split()
    if len(counts) != 2 or any(not count.isdigit() for count in counts):
        raise ValueError("missing output capacity observation")
    size, capacity = map(int, counts)
    if size != len(expected) or capacity < size or size > MAX_DOCUMENT_BYTES:
        raise ValueError("inconsistent output size/capacity")
    return {"encoded_bytes": size, "encoded_sha256": sha256(expected),
            "output_capacity_bytes": capacity}


def emit(binary, *arguments):
    # The fixed owned binary emits one bounded document or one status line.
    result = subprocess.run([str(binary), *arguments], capture_output=True,
                            timeout=30, check=True)
    if result.stderr or len(result.stdout) > MAX_DOCUMENT_BYTES + 128:
        raise ValueError("unexpected verifier output")
    return result.stdout


def record(value):
    print(json.dumps(value, allow_nan=False, sort_keys=True), flush=True)


def affinity():
    return sorted(os.sched_getaffinity(0))


def main():
    if len(sys.argv) != 1:
        raise ValueError("no selectable target or workload arguments")
    start = time.monotonic_ns()
    identity = source_identity()
    binary = BINARY.resolve(strict=True)
    if not binary.is_file():
        raise ValueError("missing owned benchmark binary")
    digest = binary_hash(binary)
    common_mask = affinity()
    if not common_mask:
        raise ValueError("missing Linux CPU affinity")
    spec = importlib.util.spec_from_file_location("sync_measure", HELPER)
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    signal.signal(signal.SIGALRM, helper.timeout)
    jobs = list(schedule())
    if len(jobs) != 234:
        raise ValueError("unexpected fixed plan")
    record({"type": "manifest", **identity, "binary_sha256": digest,
            "platform": os.uname().machine, "kernel": os.uname().release,
            "affinity": common_mask, "operations_per_sample": OPERATIONS,
            "warmups_per_sample": 16, "planned_samples": len(jobs),
            "allocation": {"available": False,
                           "reason": "no calibrated allocation marker for this isolated target"}})

    if emit(binary, "verify") != b"VERIFIED\n":
        raise ValueError("bounded output checks failed")
    for kind, size in CELLS:
        expected = expected_page(kind, size)
        for mode in ALL_ARMS:
            outcome = parse_emit(emit(binary, "emit", kind, mode, str(size)), expected)
            record({"type": "oracle", "kind": kind, "rows": size, "mode": mode, **outcome})

    count = 0
    for phase, kind, size, pair, label, mode in jobs:
        if affinity() != common_mask or time.monotonic_ns() - start > MAX_RUN_SECONDS * 10**9:
            raise ValueError("run envelope or affinity changed")
        before = time.monotonic_ns()
        metrics = helper.sample(str(binary), kind, size, mode, OPERATIONS, profile=False)
        after = time.monotonic_ns()
        if after - start > MAX_RUN_SECONDS * 10**9 or affinity() != common_mask:
            raise ValueError("run envelope or affinity changed")
        elapsed = validate_sample(metrics, after - before, common_mask)
        record({"type": "sample", "phase": phase, "kind": kind, "rows": size,
                "pair": pair, "arm": label, "mode": mode, "operations": OPERATIONS,
                "parent_envelope_ns": after - before,
                "elapsed_ns_reconstructed_from_rate": elapsed, "metrics": metrics})
        count += 1
    if count != len(jobs) or source_identity() != identity or binary_hash(binary) != digest:
        raise ValueError("incomplete or changing source/binary identity")
    if affinity() != common_mask:
        raise ValueError("final affinity changed")
    record({"type": "complete", "samples": count, "binary_sha256": digest})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Keep prior raw samples but never emit a completion record or ranking.
        record({"type": "refused", "category": type(error).__name__})
        sys.exit(1)
