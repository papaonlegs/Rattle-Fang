"""Fixed paired JsonBuffer and JsonQuoted profile. Run on the approved Linux runner."""
import ast
import importlib.util
import itertools
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
BINARY = ROOT / "bazel-bin/json_quoted_profile"
ARMS = ("buffer", "reuse", "prepare")
CELLS = (("page-plain", 1), ("page-escaped", 1), ("page-plain", 100), ("page-escaped", 100))
HARNESS = (".bazelversion", "MODULE.bazel", "BUILD.bazel", "main.rt", "run.py", "quoted.rt",
           "quoted.py", "test_quoted.py", "replay_quoted.py", "QUOTED.md")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


page = load("page_run", ROOT / "run.py")
sync = load("sync_measure", page.HELPER)


def schedule():
    for pair, order in enumerate(itertools.permutations(ARMS)):
        for kind, size in (CELLS if pair % 2 == 0 else CELLS[::-1]):
            for position, arm in enumerate(order):
                yield kind, size, pair, position, arm


def git(*args):
    return subprocess.check_output(["git", "-C", page.REPO, *args], timeout=15)


def source_identity(revision, *, working_tree):
    # This profile measures a new writer API. Its markers must describe the
    # actual candidate, independently of the earlier timing run's source base.
    helper = "benchmarks/sync/measure.py"
    paths = {f"benchmarks/json-page/{name}" for name in HARNESS} | {helper, "src/lib.rt"}
    paths.update(path for path in git("ls-tree", "-r", "--name-only", revision, "src").decode().splitlines()
                 if path.startswith("src/json") and path.endswith(".rt"))
    markers = {}
    for path in sorted(paths):
        source = git("show", f"{revision}:{path}")
        if working_tree and source != (page.REPO / path).read_bytes():
            raise ValueError(f"uncommitted source difference in {path}")
        markers[path] = {"git_blob": page.git_blob(source), "sha256": page.sha256(source)}
    pins = page.SOURCE_PINS
    if not working_tree:
        # A recorded run must satisfy the pins from its own driver. Read the
        # literal without importing or executing code from the old checkout.
        driver = ast.parse(git("show", f"{revision}:benchmarks/json-page/run.py"))
        assignment, = [node for node in driver.body if isinstance(node, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == "SOURCE_PINS" for t in node.targets)]
        pins = ast.literal_eval(assignment.value)
        if pins.keys() != page.SOURCE_PINS.keys():
            raise ValueError("unexpected set of reviewed source markers")
    for path, pin in pins.items():
        if markers[path]["git_blob"] != pin:
            raise ValueError(f"unexpected reviewed source marker for {path}")
    return markers


def main():
    if len(sys.argv) != 1 or not __debug__ or sys.platform != "linux" or os.uname().machine != "x86_64":
        raise ValueError("expected the fixed Linux x86-64 quoted profile")
    if page.OPERATIONS != 512 or page.MAX_DOCUMENT_BYTES != 1048576 or tuple(page.CELLS[1:]) != CELLS:
        raise ValueError("ordinary fixture differs from the quoted profile")
    started = time.monotonic_ns()
    revision = git("rev-parse", "HEAD").decode().strip()
    markers = source_identity(revision, working_tree=True)
    binary = BINARY.resolve(strict=True)
    digest = page.binary_hash(binary)
    mask = page.affinity()
    jobs = list(schedule())
    if not mask or len(jobs) != 72:
        raise ValueError("missing CPU affinity or unexpected schedule")
    signal.signal(signal.SIGALRM, sync.timeout)
    page.record({"type": "manifest", "phase": "quoted", "commit": revision, "markers": markers,
                 "binary_sha256": digest, "platform": os.uname().machine, "kernel": os.uname().release,
                 "affinity": mask, "operations_per_sample": page.OPERATIONS, "warmups_per_sample": 16,
                 "planned_samples": len(jobs), "cells": CELLS, "arms": ARMS, "pairs": 6,
                 "limit_bytes": page.MAX_DOCUMENT_BYTES, "rattle": os.environ.get("RATTLE_COMMIT"),
                 "runner_image": os.environ.get("ImageVersion"), "workflow_run": os.environ.get("GITHUB_RUN_ID"),
                 "attempt": os.environ.get("GITHUB_RUN_ATTEMPT")})
    if page.emit(binary, "verify") != b"VERIFIED\n":
        raise ValueError("quoted page bounds failed")
    for kind, size in CELLS:
        expected = page.expected_page(kind, size)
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
        page.record({"type": "sample", "phase": "quoted", "kind": kind, "rows": size,
                     "pair": pair, "position": position, "arm": arm, "operations": page.OPERATIONS,
                     "parent_envelope_ns": after - before, "elapsed_ns_reconstructed_from_rate": elapsed,
                     "metrics": metrics})
    if (source_identity(revision, working_tree=True) != markers or git("rev-parse", "HEAD").decode().strip() != revision
            or BINARY.resolve(strict=True) != binary or page.binary_hash(binary) != digest or page.affinity() != mask):
        raise ValueError("changed source, binary or CPU affinity")
    page.record({"type": "complete", "samples": len(jobs), "binary_sha256": digest})


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        page.record({"type": "refused", "category": type(error).__name__})
        raise
