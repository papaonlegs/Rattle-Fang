"""Time three read paths in a shared Rattle process on each Git fixture."""

import argparse
import csv
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare


ROUNDS = 3
SAMPLES = 100
METHODS = ("tree", "log", "refs", "blob", "diff")
ARMS = ("forge", "open", "reuse")
ORDERS = tuple(itertools.permutations(ARMS))


def build(root, forge, head):
    # Freeze the build files at the same revision as the cold before/after
    # comparison. The measured adapter and warm reader come from one commit.
    fang = compare.PACKAGE.parents[1]
    pinned = compare.BASE_REVISION + ":packages/rattle-git"
    current = head + ":packages/rattle-git"
    for path in ("/BUILD.bazel", "/MODULE.bazel"):
        if compare.git(fang, "rev-parse", pinned + path) != compare.git(fang, "rev-parse", current + path):
            raise ValueError(f"package build inputs differ at {path}")
    compare.extract(root, fang, pinned, "consumer", "BUILD.bazel", "MODULE.bazel")
    compare.extract(root, fang, current, "src", "bench/warm.rt")
    compare.configure(root, forge.resolve(), root / "bench/warm.rt")
    return compare.build(root / "consumer", None)


def schedule():
    for run in range(ROUNDS):
        for offset in range(len(METHODS)):
            index = (run + offset) % len(METHODS)
            for sample in range(SAMPLES):
                order = ORDERS[(run * SAMPLES + sample + index) % len(ORDERS)]
                for position, arm in enumerate(order):
                    yield run, METHODS[index], sample, position, arm


def decode(output):
    lines = iter(output.splitlines())
    header = next(lines, "").split()
    if len(header) != 2 or header[0] != "OPEN" or int(header[1]) <= 0:
        raise ValueError("missing repository opening measurement")
    rows = []
    for line, (run, method, sample, position, arm) in zip(lines, schedule(), strict=True):
        fields = line.split()
        if len(fields) != 5 or fields[:4] != [str(run), method, str(sample), arm]:
            raise ValueError(f"unexpected warm sample {line!r}")
        ns = int(fields[-1])
        if ns <= 0:
            raise ValueError("nonpositive elapsed time")
        rows.append(dict(operation=method, round=run, triple=sample, position=position,
                         implementation=arm, wall_ns=ns))
    return int(header[1]), rows


def summarize(rows):
    grouped = {}
    for row in rows:
        key = (row["operation"], row["round"], row["implementation"])
        grouped.setdefault(key, []).append(row["wall_ns"])
    results = []
    for (method, run, arm), times in grouped.items():
        results.append(dict(operation=method, round=run, implementation=arm, n=len(times),
                            median_ms=statistics.median(times) / 1e6,
                            p99_ms=sorted(times)[math.ceil(len(times) * .99) - 1] / 1e6,
                            sd_ms=statistics.pstdev(times) / 1e6))
    return results


def measure(root, binary, algorithm):
    repo = compare.repository(root, algorithm)
    base, tip, _, oracle = compare.fixture(repo, algorithm, extended=True)
    # The cold reader verifies every zero byte internally and prints a size.
    # Supply the actual bytes here, so all arms can compare complete values.
    oracle["blob"] = bytes(1 << 20)
    directory = root / ("expected-" + algorithm)
    directory.mkdir()
    digests = {}
    for method in METHODS:
        (directory / method).write_bytes(oracle[method])
        digests[method] = hashlib.sha256(oracle[method]).hexdigest()
    output = subprocess.check_output([binary, repo, base, tip, directory], env=compare.ENV,
                                     text=True, encoding="ascii", timeout=300)
    open_ns, rows = decode(output)
    return dict(format=algorithm, base=base, tip=tip, open_once_ns=open_ns,
                expected_sha256=digests, samples=rows, summary=summarize(rows))


def write_csv(output, fixtures, field):
    columns = ["format", "base", "tip", *fixtures[0][field][0]]
    writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    for fixture in fixtures:
        for row in fixture[field]:
            writer.writerow(dict(format=fixture["format"], base=fixture["base"], tip=fixture["tip"], **row))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forge", type=Path, help=f"RattleForge checkout containing {compare.REV}")
    parser.add_argument("--raw", type=Path, required=True, help="new sample CSV file")
    parser.add_argument("--raw-json", type=Path, required=True, help="new complete JSON report")
    args = parser.parse_args()
    if (args.raw.exists() or args.raw_json.exists() or args.raw.resolve() == args.raw_json.resolve()):
        parser.error("choose two distinct new output files")
    if os.environ.get("RATTLE_COMMIT") != compare.RATTLE or not os.environ.get("RATTLE_WORKSPACE"):
        parser.error("use the pinned setup-rattle checkout")
    head = compare.revision(compare.PACKAGE)
    metadata = dict(schema_version=1, cell="shared_consumer_reads", fang=head,
                    consumer_revision=compare.BASE_REVISION, forge_revision=compare.REV,
                    rattle=compare.RATTLE, process=compare.FORK, runner=platform.platform(),
                    runner_image=os.environ.get("ImageVersion"), workflow_run=os.environ.get("GITHUB_RUN_ID"),
                    workflow_attempt=os.environ.get("GITHUB_RUN_ATTEMPT"),
                    git=subprocess.check_output(["git", "--version"], env=compare.ENV, text=True).strip(),
                    rounds=ROUNDS, triples_per_round=SAMPLES)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        binary = build(root, args.forge, head)
        with binary.open("rb") as image:
            metadata["executable_sha256"] = hashlib.file_digest(image, "sha256").hexdigest()
        print(json.dumps(metadata), file=sys.stderr)
        fixtures = [measure(root, binary, algorithm) for algorithm in ("sha1", "sha256")]
    with args.raw.open("x", newline="") as output:
        write_csv(output, fixtures, "samples")
    with args.raw_json.open("x", encoding="utf-8") as output:
        json.dump(dict(**metadata, fixtures=fixtures), output, allow_nan=False)
        output.write("\n")
    write_csv(sys.stdout, fixtures, "summary")


if __name__ == "__main__":
    main()
