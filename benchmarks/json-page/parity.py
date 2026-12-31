"""Paired fresh borrowed-page measurements on the approved Linux runner."""
import importlib.util
import itertools
import json
import os
from pathlib import Path
import signal
import sys
import time

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "bazel-bin/json_parity_profile"
ARMS = ("buffer", "fixed", "nested")
CELLS = tuple(itertools.product(("page-plain", "page-escaped"), (0, 1, 100)))
ATUIN_REFERENCE = "ca23ff34422712debc7572da6b75ee57f863b2ef"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


page = load("page_run", ROOT / "run.py")
sync = load("sync_measure", page.HELPER)


def source_identity():
    identity = page.source_identity()
    for name in ("parity.rt", "parity.py", "test_parity.py"):
        identity["harness_sha256"][name] = page.sha256((ROOT / name).read_bytes())
    return identity


def expected_page(kind, size):
    if (kind, size) not in CELLS:
        raise ValueError("unexpected page cell")
    rows = page.oracle_value(kind, size) if size else []
    for index, row in enumerate(rows):
        row["id"] = f"01234567-89ab-4cde-8123-456789abcd{index:02d}"
        row["host"]["id"] = "abcdef01-2345-4678-9012-3456789abcde"
        row["idx"] = index
        row["timestamp"] = 1_700_000_000_000_000_000 + index
    encoded = page.canonical(rows).encode("utf-8")
    if len(encoded) > page.MAX_DOCUMENT_BYTES or json.loads(encoded) != rows:
        raise ValueError("invalid borrowed page oracle")
    return encoded


def schedule():
    for pair, order in enumerate(itertools.permutations(ARMS)):
        for kind, size in (CELLS if pair % 2 == 0 else CELLS[::-1]):
            for position, arm in enumerate(order):
                yield kind, size, pair, position, arm


def main():
    if len(sys.argv) != 1 or not __debug__ or sys.platform != "linux" or os.uname().machine != "x86_64":
        raise ValueError("expected the fixed Linux x86-64 parity profile")
    if page.OPERATIONS != 512 or page.MAX_DOCUMENT_BYTES != 1048576:
        raise ValueError("inconsistent fixture")
    started = time.monotonic_ns()
    identity = source_identity()
    binary = BINARY.resolve(strict=True)
    digest = page.binary_hash(binary)
    mask = page.affinity()
    jobs = list(schedule())
    if not mask or len(jobs) != 108:
        raise ValueError("missing CPU affinity or unexpected schedule")
    signal.signal(signal.SIGALRM, sync.timeout)
    page.record({"type": "manifest", "phase": "parity", **identity, "atuin_reference": ATUIN_REFERENCE,
                 "binary_sha256": digest, "platform": os.uname().machine, "kernel": os.uname().release,
                 "affinity": mask, "operations_per_sample": page.OPERATIONS, "warmups_per_sample": 16,
                 "planned_samples": len(jobs), "cells": CELLS, "arms": ARMS, "pairs": 6,
                 "limit_bytes": page.MAX_DOCUMENT_BYTES, "rattle": os.environ.get("RATTLE_COMMIT"),
                 "workflow_run": os.environ.get("GITHUB_RUN_ID"), "attempt": os.environ.get("GITHUB_RUN_ATTEMPT")})
    if page.emit(binary, "verify") != b"VERIFIED 256 16\n":
        raise ValueError("borrowed page bounds failed")
    for kind, size in CELLS:
        expected = expected_page(kind, size)
        for arm in ARMS:
            outcome = page.parse_emit(page.emit(binary, "emit", kind, arm, str(size)), expected)
            page.record({"type": "oracle", "kind": kind, "rows": size, "mode": arm, **outcome})

    for kind, size, pair, position, arm in jobs:
        if page.affinity() != mask or time.monotonic_ns() - started > page.MAX_RUN_SECONDS * 10**9:
            raise ValueError("run envelope or CPU affinity changed")
        before = time.monotonic_ns()
        metrics = sync.sample(str(binary), kind, size, arm, page.OPERATIONS, profile=False)
        after = time.monotonic_ns()
        if page.affinity() != mask or after - started > page.MAX_RUN_SECONDS * 10**9:
            raise ValueError("run envelope or CPU affinity changed")
        elapsed = page.validate_sample(metrics, after - before, mask)
        page.record({"type": "sample", "phase": "parity", "kind": kind, "rows": size,
                     "pair": pair, "position": position, "arm": arm, "operations": page.OPERATIONS,
                     "documents_per_operation": {0: 256, 1: 16, 100: 1}[size],
                     "parent_envelope_ns": after - before, "elapsed_ns_reconstructed_from_rate": elapsed,
                     "metrics": metrics})
    if (source_identity() != identity or page.affinity() != mask or BINARY.resolve(strict=True) != binary
            or page.binary_hash(binary) != digest):
        raise ValueError("changed source, binary or CPU affinity")
    page.record({"type": "complete", "samples": len(jobs), "binary_sha256": digest})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        page.record({"type": "refused", "category": type(error).__name__})
        raise
