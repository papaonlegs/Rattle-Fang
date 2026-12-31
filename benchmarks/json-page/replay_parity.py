"""Verify a fresh-page JSONL run against its checkout, then emit paired CSV."""
import argparse
import csv
import hashlib
import importlib.util
import itertools
import json
import math
from pathlib import Path
import re
from statistics import median
import sys

spec = importlib.util.spec_from_file_location("parity", Path(__file__).with_name("parity.py"))
parity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parity)

ARMS = ("buffer", "fixed", "nested")
CELLS = tuple(itertools.product(("page-plain", "page-escaped"), (0, 1, 100)))
PAIRS = 6
SAMPLES = 108
OPERATIONS = 512
BATCHES = {0: 256, 1: 16, 100: 1}


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify_sample(row, affinity):
    metrics = row["metrics"]
    times = sorted(metrics["latencies_ns"])
    require(len(times) == OPERATIONS and all(type(n) is int and n > 0 for n in times), "latencies")
    for p in (50, 55, 95, 99):
        require(metrics[f"p{p}_ns"] == times[(OPERATIONS*p - 1)//100], "percentile")
    envelope = row["parent_envelope_ns"]
    elapsed = row["elapsed_ns_reconstructed_from_rate"]
    require(type(envelope) is int and type(elapsed) is int and
            sum(times) <= elapsed + 1 and elapsed <= envelope + 1, "window")
    require(math.isclose(metrics["ops_per_s"], OPERATIONS*1e9/elapsed, rel_tol=1e-12), "rate")
    cpu = metrics["cpu_ns"]
    require(type(cpu) is int and 0 < cpu <= envelope * len(affinity) + 1_000_000, "process CPU")
    require(metrics["cpu_ns_per_op"] == cpu/OPERATIONS, "CPU per document")
    require(type(metrics["peak_rss_kib"]) is int and metrics["peak_rss_kib"] > 0, "RSS")
    return metrics


def schedule():
    for pair, order in enumerate(itertools.permutations(ARMS)):
        for kind, size in (CELLS if pair % 2 == 0 else CELLS[::-1]):
            for position, arm in enumerate(order):
                yield kind, size, pair, position, arm


def replay(raw, binary_sha256=None, samples_sha256=None):
    if samples_sha256 is not None:
        require(hashlib.sha256(raw).hexdigest() == samples_sha256, "artifact hash")
    records = [json.loads(line) for line in raw.splitlines()]
    require(len(records) == 1 + 18 + SAMPLES + 1, "record count")
    manifest = records[0]
    digest = manifest["binary_sha256"]
    require(re.fullmatch("[0-9a-f]{64}", digest) and
            (binary_sha256 is None or binary_sha256 == digest), "binary hash")
    require(records[-1] == dict(type="complete", samples=SAMPLES, binary_sha256=digest), "footer")
    require(manifest["type"] == "manifest" and manifest["phase"] == "parity" and
            manifest["atuin_reference"] == parity.ATUIN_REFERENCE and manifest["platform"] == "x86_64", "identity")
    for key, value in parity.source_identity().items():
        require(manifest[key] == value, f"source identity {key}")
    require(manifest["planned_samples"] == SAMPLES and manifest["operations_per_sample"] == OPERATIONS and
            manifest["warmups_per_sample"] == 16 and manifest["limit_bytes"] == 1048576 and
            manifest["pairs"] == PAIRS and manifest["arms"] == list(ARMS) and
            manifest["cells"] == [list(cell) for cell in CELLS], "workload")
    affinity = manifest["affinity"]
    require(affinity and affinity == sorted(set(affinity)) and
            all(type(cpu) is int and cpu >= 0 for cpu in affinity), "affinity")
    receipts = ((kind, size, arm) for kind, size in CELLS for arm in ARMS)
    for row, (kind, size, arm) in zip(records[1:19], receipts, strict=True):
        expected = parity.expected_page(kind, size)
        require((row["type"], row["kind"], row["rows"], row["mode"]) ==
                ("oracle", kind, size, arm), "oracle order")
        require(row["encoded_sha256"] == hashlib.sha256(expected).hexdigest() and
                row["encoded_bytes"] == len(expected) and row["output_capacity_bytes"] >= len(expected), "oracle")
    samples = {}
    for row, key in zip(records[19:-1], schedule(), strict=True):
        require(row["type"] == "sample" and row["phase"] == "parity" and
                row["operations"] == OPERATIONS, "sample")
        require(tuple(row[k] for k in ("kind", "rows", "pair", "position", "arm")) == key, "sample order")
        kind, size, pair, _, arm = key
        require(row["documents_per_operation"] == BATCHES[size], "batch size")
        samples[kind, size, pair, arm] = verify_sample(row, affinity)
    return samples


def write_csv(samples, output):
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["kind", "rows", "arm", "documents_per_operation", "median_cpu_ns_per_doc", "median_docs_per_s",
                     "median_p99_ns_per_operation", "median_peak_rss_kib", "median_paired_cpu_ratio_vs_fixed",
                     "median_paired_rate_ratio_vs_fixed", "median_paired_p99_ratio_vs_fixed",
                     *[f"pair_{pair}_cpu_ratio_vs_fixed" for pair in range(PAIRS)]])
    for kind, size in CELLS:
        fixed = [samples[kind, size, pair, "fixed"] for pair in range(PAIRS)]
        for arm in ARMS:
            rows = [samples[kind, size, pair, arm] for pair in range(PAIRS)]
            keys = ("cpu_ns_per_op", "ops_per_s", "p99_ns", "peak_rss_kib")
            medians = [median(row[key] for row in rows) for key in keys]
            batch = BATCHES[size]
            medians[0] /= batch
            medians[1] *= batch
            ratios = [[row[key]/base[key] for row, base in zip(rows, fixed, strict=True)] for key in keys[:3]]
            writer.writerow([kind, size, arm, batch, *medians, *map(median, ratios), *ratios[0]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("samples", type=Path)
    parser.add_argument("--binary-sha256")
    parser.add_argument("--samples-sha256")
    args = parser.parse_args()
    write_csv(replay(args.samples.read_bytes(), args.binary_sha256, args.samples_sha256), sys.stdout)
