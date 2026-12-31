"""Independently recompute timing summaries for a completed hosted JSON run."""
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import subprocess
import sys


def require(good, label):
    if not good:
        raise ValueError(label)


def digest(content):
    return hashlib.sha256(content).hexdigest()


def replay(folder, revision):
    require(len(revision) == 40 and all(c in "0123456789abcdef" for c in revision), "revision")
    spec = importlib.util.spec_from_file_location("page", Path(__file__).with_name("run.py"))
    page = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(page)
    require((folder / "inputs.txt").read_text().split()[0] == revision, "input commit")
    raw = (folder / "samples.jsonl").read_bytes()
    require(digest(raw) == (folder / "samples.sha256").read_text().split()[0], "artifact hash")
    records = [json.loads(t) for t in raw.splitlines()]
    require(len(records) == 261, "record count")
    manifest = records[0]
    binary = (folder / "binary.sha256").read_text().split()[0]
    require(manifest["type"] == "manifest" and manifest["binary_sha256"] == binary, "binary")
    require(manifest["planned_samples"] == 234 and manifest["operations_per_sample"] == 512
            and manifest["warmups_per_sample"] == 16 and manifest["affinity"], "workload")
    require(records[-1] == dict(type="complete", samples=234, binary_sha256=binary), "footer")
    require(set(manifest["markers"]) == set(page.SOURCE_PINS), "source files")
    require(set(manifest["harness_sha256"]) == set(page.HARNESS_FILES), "driver files")
    for path in page.SOURCE_PINS:
        content = subprocess.check_output(["git", "show", f"{revision}:{path}"])
        require(manifest["markers"][path] == dict(git_blob=page.git_blob(content),
                sha256=digest(content)), "source marker")
    for path in page.HARNESS_FILES:
        content = subprocess.check_output(["git", "show", f"{revision}:benchmarks/json-page/{path}"])
        require(manifest["harness_sha256"][path] == digest(content), "harness identity")
    receipts = ((kind, size, mode) for kind, size in page.CELLS for mode in page.ALL_ARMS)
    for row, (kind, size, mode) in zip(records[1:26], receipts, strict=True):
        expected = page.expected_page(kind, size)
        require((row["type"], row["kind"], row["rows"], row["mode"]) ==
                ("oracle", kind, size, mode), "oracle order")
        require(row["encoded_sha256"] == digest(expected) and row["encoded_bytes"] == len(expected)
                and row["output_capacity_bytes"] >= len(expected), "oracle output")
    for row, key in zip(records[26:-1], page.schedule(), strict=True):
        require(row["type"] == "sample" and row["operations"] == 512, "sample")
        require(tuple(row[k] for k in ("phase", "kind", "rows", "pair", "arm", "mode")) == key,
                "sample order")
        m = row["metrics"]
        times = sorted(m["latencies_ns"])
        require(len(times) == 512 and all(type(n) is int and n > 0 for n in times), "latencies")
        for p in (50, 55, 95, 99):
            require(m[f"p{p}_ns"] == times[(512*p - 1)//100], "percentile")
        elapsed = row["elapsed_ns_reconstructed_from_rate"]
        require(type(elapsed) is int and sum(times) <= elapsed + 1 and
                elapsed <= row["parent_envelope_ns"] + 1 and m["peak_rss_kib"] > 0, "window")
        require(m["cpu_ns"] > 0 and m["cpu_ns_per_op"] == m["cpu_ns"]/512, "CPU")
        require(math.isclose(m["ops_per_s"], 512e9/elapsed, rel_tol=1e-12), "rate")
    print("Replayed 25 byte receipts and 234 samples with 119808 operation timings")


if __name__ == "__main__":
    replay(Path(sys.argv[1]), sys.argv[2])
