"""Replay a completed JSON quoted-page artifact against its exact checkout."""
import importlib.util
import itertools
import json
import math
from pathlib import Path
import sys

spec = importlib.util.spec_from_file_location("quoted_profile", Path(__file__).with_name("quoted.py"))
quoted = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quoted)
page = quoted.page


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify_samples(samples, affinity):
    expected = []
    for pair, order in enumerate(itertools.permutations(("buffer", "reuse", "prepare"))):
        cells = quoted.CELLS if pair % 2 == 0 else quoted.CELLS[::-1]
        for kind, size in cells:
            expected.extend((kind, size, pair, position, arm) for position, arm in enumerate(order))
    for row, key in zip(samples, expected, strict=True):
        require(row["type"] == "sample" and row["phase"] == "quoted" and row["operations"] == 512, "sample")
        require(tuple(row[k] for k in ("kind", "rows", "pair", "position", "arm")) == key, "pair order")
        metrics = row["metrics"]
        times = sorted(metrics["latencies_ns"])
        require(len(times) == 512 and all(type(n) is int and n > 0 for n in times), "latencies")
        for p in (50, 55, 95, 99):
            require(metrics[f"p{p}_ns"] == times[(512*p - 1)//100], "percentile")
        elapsed = row["elapsed_ns_reconstructed_from_rate"]
        require(type(elapsed) is int and elapsed == round(512e9 / metrics["ops_per_s"]) and
                sum(times) <= elapsed + 1 and
                elapsed <= row["parent_envelope_ns"] + 1 and metrics["peak_rss_kib"] > 0, "window")
        require(0 < metrics["cpu_ns"] <= row["parent_envelope_ns"] * len(affinity) + 1000000, "CPU")
        require(metrics["cpu_ns_per_op"] == metrics["cpu_ns"]/512, "CPU per operation")
        require(math.isclose(metrics["ops_per_s"], 512e9/elapsed, rel_tol=1e-12), "rate")


def replay(folder, revision):
    require(len(revision) == 40 and all(c in "0123456789abcdef" for c in revision), "revision")
    require((folder / "inputs.txt").read_text().split()[0] == revision, "input commit")
    raw = (folder / "samples.jsonl").read_bytes()
    require(page.sha256(raw) == (folder / "samples.sha256").read_text().split()[0], "artifact hash")
    records = [json.loads(line) for line in raw.splitlines()]
    require(len(records) == 86, "record count")
    manifest = records[0]
    binary = (folder / "binary.sha256").read_text().split()[0]
    require(manifest["type"] == "manifest" and manifest["phase"] == "quoted" and
            manifest["commit"] == revision and manifest["binary_sha256"] == binary, "identity")
    require(manifest["markers"] == quoted.source_identity(revision, working_tree=False), "source markers")
    require(manifest["planned_samples"] == 72 and manifest["operations_per_sample"] == 512 and
            manifest["warmups_per_sample"] == 16 and manifest["limit_bytes"] == 1048576 and
            manifest["pairs"] == 6 and manifest["affinity"] and manifest["arms"] == list(quoted.ARMS)
            and manifest["cells"] == [list(cell) for cell in quoted.CELLS], "workload")
    require(records[-1] == dict(type="complete", samples=72, binary_sha256=binary), "footer")
    receipts = ((kind, size, arm) for kind, size in quoted.CELLS for arm in quoted.ARMS)
    for row, (kind, size, arm) in zip(records[1:13], receipts, strict=True):
        expected = page.expected_page(kind, size)
        require((row["type"], row["kind"], row["rows"], row["mode"]) ==
                ("oracle", kind, size, arm), "oracle order")
        require(row["encoded_sha256"] == page.sha256(expected) and row["encoded_bytes"] == len(expected)
                and row["output_capacity_bytes"] >= len(expected), "oracle output")
    verify_samples(records[13:-1], manifest["affinity"])
    print("Replayed 12 byte receipts and 72 paired samples with 36864 operation timings")


if __name__ == "__main__":
    replay(Path(sys.argv[1]), sys.argv[2])
