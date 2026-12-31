"""Cold annotated-tag, recursive listing, prepared edit and failed precondition pairs."""

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare import (ENV, FORK, PACKAGE, RATTLE, REV, UPSTREAM, build, configure,
                     git, git_bytes, invoke, repository, revision, workspace)
from repositories import populate


SIDES = ("forge", "package")


def cases(root, algorithm, reuse):
    repo = repository(root, algorithm)
    base, tip, tag, _ = populate(repo)
    git(repo, "update-ref", "refs/heads/bench", base)
    git(repo, "update-ref", "refs/heads/source", tip)
    assert git(repo, "rev-parse", "refs/tags/main^{}") == base
    expected = {
        "tag": f"{tag} {base}\n".encode("ascii"),
        "files": git_bytes(repo, "ls-tree", "--name-only", "-r", "-z", tip),
        "edit": b"1\n",
        "stale": b"stale\n",
    }
    for operation, output in expected.items():
        yield repo, algorithm, operation, base, tip, output
    if reuse:
        for operation in ("tag", "files", "stale"):
            yield repo, algorithm, operation + "-x8", base, tip, expected[operation] * 8


def sample(binary, case, side, trace):
    repo, _, operation, base, tip, output = case
    if operation not in ("stale", "stale-x8"):
        return invoke(binary, repo, side, operation, base, tip, output, trace)
    # Even rejected writes get private copies. Verify all refs afterwards.
    with tempfile.TemporaryDirectory(dir=repo.parent) as temp:
        work = Path(temp) / "copy.git"
        shutil.copytree(repo, work)
        result = invoke(binary, work, side, operation, base, tip, output, trace)
        if git_bytes(work, "show-ref") != git_bytes(repo, "show-ref"):
            raise RuntimeError("stale edit moved a ref")
        return result


def collect(binary, root, samples, raw, reuse):
    jobs = []
    for algorithm in ("sha1", "sha256"):
        for case in cases(root, algorithm, reuse):
            traces = {side: sample(binary, case, side, True) for side in SIDES}
            if traces["forge"][1] != traces["package"][1]:
                raise RuntimeError("prepared edit trees differ")
            jobs.append((case, traces))
    print("format,operation,implementation,n,git_execs,cpu_ms_op,median_ms,p99_ms,peak_rss_kib")
    for case, traces in jobs:
        _, algorithm, operation, base, tip, _ = case
        rows = {side: [] for side in SIDES}
        for pair in range(samples):
            order = SIDES if pair % 2 == 0 else SIDES[::-1]
            for position, side in enumerate(order):
                metrics, tree = sample(binary, case, side, False)
                count, expected_tree = traces[side]
                if tree != expected_tree:
                    raise RuntimeError("edit tree changed during timing")
                rows[side].append(metrics)
                raw.writerow([algorithm, base, tip, operation, pair, position, side, count, *metrics])
        for side in SIDES:
            wall, cpu, rss = zip(*rows[side])
            p99 = sorted(wall)[math.ceil(samples * 0.99) - 1]
            print(algorithm, operation, side, samples, traces[side][0], statistics.mean(cpu),
                  statistics.median(wall), p99, max(rss), sep=",", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forge", type=Path, help=f"local RattleForge checkout containing {REV}")
    parser.add_argument("--process", type=Path, help="local checkout at a supported process pin")
    parser.add_argument("--samples", type=int, default=100)
    parser.add_argument("--reuse", action="store_true", help="also measure eight-call batches including setup")
    parser.add_argument("--raw", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or not 1 <= args.samples <= 200:
        parser.error("keep assertions enabled and choose 1–200 paired samples")
    pin = FORK
    if args.process:
        args.process = args.process.resolve()
        pin = revision(args.process)
        if pin not in (FORK, UPSTREAM):
            parser.error("unsupported process revision")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        consumer = workspace(root)
        configure(root, args.forge.resolve(), PACKAGE / "bench/review.rt")
        binary = build(consumer, args.process)
        print(json.dumps({
            "fang_head": revision(PACKAGE), "forge": REV, "process": pin, "rattle": RATTLE,
            "git": subprocess.check_output(["git", "--version"], env=ENV, text=True).strip(),
            "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
            "platform": platform.platform(), "samples": args.samples, "reuse": args.reuse,
        }, sort_keys=True), file=sys.stderr)
        with args.raw.open("x", newline="") as output:
            raw = csv.writer(output)
            raw.writerow(["format", "base", "tip", "operation", "pair", "position",
                          "implementation", "git_execs", "wall_ms", "cpu_ms", "peak_rss_kib"])
            collect(binary, root, args.samples, raw, args.reuse)


if __name__ == "__main__":
    main()
