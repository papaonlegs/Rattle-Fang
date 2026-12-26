#!/usr/bin/env python3
"""Compare two exact reviewed revisions on one Linux runner, without pairing old reports."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import re
import statistics
import subprocess

BASELINE = "1534c59145b6251f4abbcb624c5f3944f329cf42"
CANDIDATE = "027a74e9559a50409b234f2b99e65097f95f676d"
TOOLCHAIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
SCHEMA = 1
SHAS = ("baseline", "candidate")
ARMS = ("baseline_ordinary", "candidate_ordinary", "baseline_isolated", "candidate_isolated")
CLIENTS = 4
PER_CLIENT = 1024
REPS = 4
WORKLOAD = "buffer"
MIN_CPU_TICKS = 20
COMMON_PATHS = ("tools/fang-prof", ".bazelversion", ".bazelrc", "MODULE.bazel",
                "MODULE.bazel.lock", "BUILD.bazel", "bazel", "proofs", "specs",
                "tests/BUILD.bazel", "tests/exchange.rt")
UNITS = {"rps": "completed validated HTTP responses/s",
         "p99_ns": "per-response round-trip ns",
         "server_cpu_ns_per_request": "process CPU ns/completed response",
         "client_cpu_ns_per_request": "load process CPU ns/completed response",
         "rss_bytes": "endpoint process RSS bytes",
         "pss_bytes": "endpoint process PSS bytes"}
WORKLOAD_SPEC = {"name": WORKLOAD, "clients": CLIENTS, "requests_per_client": PER_CLIENT,
                 "method": "POST", "request_bytes": 16384, "response_bytes": 65536,
                 "connection_close_every": 16, "repetitions": REPS}


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def require_shas(baseline, candidate):
    for sha in (baseline, candidate):
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("two explicit full lowercase commit SHAs are required")
    if baseline == candidate:
        raise ValueError("comparison requires distinct revisions")


def reviewed_revision(repo, sha):
    # Ref names and user-supplied shell fragments are not accepted. Only full,
    # already-reviewed ancestors of the separately fetched master are eligible.
    if git(repo, "rev-parse", sha + "^{commit}") != sha:
        raise ValueError("revision is not the exact commit object")
    subprocess.run(["git", "-C", str(repo), "merge-base", "--is-ancestor", sha,
                    "refs/remotes/origin/master"], check=True)


def common_inputs(repo, sha):
    result = {}
    for path in COMMON_PATHS:
        proc = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", sha + ":" + path],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        result[path] = proc.stdout.strip() if proc.returncode == 0 else None
    required = ("tools/fang-prof", ".bazelversion", "MODULE.bazel", "BUILD.bazel",
                "proofs", "specs", "tests/BUILD.bazel", "tests/exchange.rt")
    if any(not result[path] for path in required):
        raise ValueError("compatible fixture, root build/proof/spec and exchange test inputs are required")
    return result


def require_common(base, candidate):
    if base != candidate:
        raise ValueError("incompatible fixture, transform, observer, vocabulary or build inputs")


def digest_file(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def archive_digest(source):
    with subprocess.Popen(["git", "-C", str(source), "archive", "--format=tar", "HEAD"],
                          stdout=subprocess.PIPE) as archive:
        digest = hashlib.file_digest(archive.stdout, "sha256").hexdigest()
        if archive.wait():
            raise RuntimeError("git archive failed")
    return digest


def tracked_paths(source):
    return sorted(subprocess.check_output(["git", "-C", str(source), "ls-files", "-z"]).decode().split("\0")[:-1])


def input_digest(root, paths):
    # Canonical paths and content digests; ignores untracked build outputs.
    # Record symlink targets, not contents reachable outside the archive.
    digest = hashlib.sha256()
    for name in sorted(paths):
        path = root / name
        if path.is_symlink():
            entry = ["symlink", name, os.readlink(path)]
        elif path.is_file():
            entry = ["file", name, digest_file(path), bool(path.stat().st_mode & 0o111)]
        else:
            raise ValueError("expected tracked input is unavailable: " + name)
        digest.update((json.dumps(entry, ensure_ascii=True) + "\n").encode())
    return digest.hexdigest()


def isolated_input_paths(source, isolated, paths):
    meter = "src/profile_meter.rt"
    directory = "src/profile_meter"
    canonical = "tools/fang-prof/src/accumulator.rt"
    generated = directory + "/accumulator.rt"
    if any(name == meter or name == directory or name.startswith(directory + "/") for name in paths):
        raise ValueError("ordinary source unexpectedly contains generated profiler source")
    for name in (meter, directory):
        path = source / name
        if path.exists() or path.is_symlink():
            raise ValueError("ordinary source unexpectedly contains generated profiler source")
    src = isolated / "src"
    if src.is_symlink() or not src.is_dir():
        raise ValueError("isolated source directory is not a real directory")
    root = isolated / meter
    if root.is_symlink() or not root.is_file():
        raise ValueError("generated meter is not a regular file")

    # Older, compatible revisions contain only the generated meter. The
    # native module is an exact tracked input when present in these revisions.
    # Require the known copy and never omit an unexpected generated module.
    module = isolated / directory
    if canonical not in paths:
        if module.exists() or module.is_symlink():
            raise ValueError("unexpected generated profiler module")
        return paths + [meter]

    original = source / canonical
    copied = isolated / generated
    if (original.is_symlink() or not original.is_file()
            or module.is_symlink() or not module.is_dir()
            or copied.is_symlink() or not copied.is_file()):
        raise ValueError("expected regular native accumulator and generated copy")
    if set(entry.name for entry in module.iterdir()) != {"accumulator.rt"}:
        raise ValueError("unexpected generated profiler module")
    if copied.read_bytes() != original.read_bytes():
        raise ValueError("generated accumulator differs from canonical source")
    return paths + [meter, generated]


def source_identity(source, isolated, sha):
    if git(source, "rev-parse", "HEAD") != sha or git(source, "status", "--porcelain", "--untracked-files=no"):
        raise ValueError("ordinary source is not the exact clean checked-out revision")
    paths = tracked_paths(source)
    isolated_paths = isolated_input_paths(source, isolated, paths)
    return {"revision": sha, "tree": git(source, "rev-parse", "HEAD^{tree}"),
            "source_archive_sha256": archive_digest(source),
            "ordinary_input_sha256": input_digest(source, paths),
            "isolated_input_sha256": input_digest(isolated, isolated_paths)}


def check_toolchain(source):
    if os.environ.get("RATTLE_COMMIT") != TOOLCHAIN:
        raise ValueError("expected pinned Rattle toolchain")
    version = (source / ".bazelversion").read_text().strip()
    if (source / "tools/fang-prof/.bazelversion").read_text().strip() != version:
        raise ValueError("fixture Bazel version differs from root")
    if subprocess.check_output(["bazel", "--version"], text=True).strip() != "bazel " + version:
        raise ValueError("installed Bazel differs from pinned version")
    return version


def prepare(repo, workspace, baseline, candidate):
    require_shas(baseline, candidate)
    for sha in (baseline, candidate):
        reviewed_revision(repo, sha)
    common = common_inputs(repo, baseline)
    require_common(common, common_inputs(repo, candidate))
    workspace.mkdir()
    manifest = {"schema_version": SCHEMA, "common_git_objects": common, "toolchain": TOOLCHAIN, "sources": {}}
    for name, sha in zip(SHAS, (baseline, candidate), strict=True):
        source, isolated = workspace / name, workspace / (name + "-isolated")
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "--detach", str(source), sha], check=True)
        manifest["bazel_version"] = check_toolchain(source)
        subprocess.run(["python3", "-I",
                        str(source / "tools/fang-prof/prepare_core.py"),
                        "--source", str(source), "--destination", str(isolated)], check=True)
        manifest["sources"][name] = source_identity(source, isolated, sha)
    (workspace / "sources.json").write_text(json.dumps(manifest, indent=2) + "\n")


def load_exercise(source):
    spec = importlib.util.spec_from_file_location("exact_revision_exercise", source / "tools/fang-prof/exercise.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("exact fixture driver unavailable")
    exercise = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(exercise)
    if exercise.CLIENTS != CLIENTS or WORKLOAD not in exercise.WORKLOADS:
        raise ValueError("fixture client count or workload incompatible")
    # Same exact driver for every arm; only extend each client's fixed count.
    exercise.PER_CLIENT = PER_CLIENT
    original = exercise.process_metrics

    def raw_process_metrics(before, after, schedstats, requests):
        result = original(before, after, schedstats, requests)
        result["raw_cpu_ticks"] = None
        if before is not None and after is not None and result.get("cpu", {}).get("status") == "measured":
            first, last = before[0], after[0]
            result["raw_cpu_ticks"] = {"ticks_per_second": os.sysconf("SC_CLK_TCK"),
                                       "user": last["user_ticks"] - first["user_ticks"],
                                       "system": last["system_ticks"] - first["system_ticks"],
                                       "snapshot_elapsed_ns": last["monotonic_ns"] - first["monotonic_ns"]}
        return result

    exercise.process_metrics = raw_process_metrics
    return exercise


def rotate(items, repetition):
    offset = repetition % len(items)
    return items[offset:] + items[:offset]


def schedule(masks):
    for rep in range(REPS):
        for placement in rotate(tuple(masks), rep):
            for position, arm in enumerate(rotate(ARMS, rep)):
                yield rep, placement, position, arm


def row_identity(row, masks, revisions):
    arm, place, rep = row.get("comparison_arm"), row.get("placement"), row.get("repetition")
    if arm not in ARMS or place not in masks or type(rep) is not int or rep not in range(REPS):
        raise ValueError("unexpected comparison arm, placement or repetition")
    side, mode = arm.split("_")
    if (row.get("revision") != revisions[side] or row.get("cpu_sets") != masks[place]
            or row.get("workload") != WORKLOAD or row.get("requests") != CLIENTS * PER_CLIENT
            or row.get("external_mode") is not None
            or row.get("arm") != ("core_instrumented" if mode == "isolated" else "baseline")):
        raise ValueError("revision, workload, request count, placement or instrumentation mismatch")
    if bool(row.get("timeline")) != (mode == "isolated"):
        raise ValueError("instrumentation observations do not match arm")
    if mode == "isolated":
        trace = row["timeline"]["metadata"]
        if trace.get("sample_rate") != 16 or trace.get("capacity") != 16384:
            raise ValueError("isolated timeline configuration mismatch")
    return rep, place, arm


def validate_rows(rows, masks, revisions, metadata):
    if (metadata.get("schema_version") != SCHEMA or metadata.get("toolchain") != TOOLCHAIN
            or metadata.get("workload") != WORKLOAD_SPEC or metadata.get("units") != UNITS
            or metadata.get("placements") != masks or metadata.get("revisions") != revisions):
        raise ValueError("incompatible report metadata")
    expected = [(rep, place, arm) for rep, place, _, arm in schedule(masks)]
    actual = [row_identity(row, masks, revisions) for row in rows]
    if actual != expected:
        raise ValueError("missing, duplicate or reordered matched arms")
    for row, (_, _, position, _) in zip(rows, schedule(masks), strict=True):
        if row.get("position_in_block") != position:
            raise ValueError("arm rotation mismatch")
    if not all(row.get("binary_sha256") == metadata["binary_sha256"][row["comparison_arm"]] for row in rows):
        raise ValueError("binary identity mismatch")
    for row in rows:
        process = row.get("server_metrics", {})
        if process.get("status") != "measured" or process.get("cpu", {}).get("status") != "measured":
            raise ValueError("required process endpoint/CPU snapshot unavailable; comparison did not complete")
    ticks = {row["server_metrics"]["raw_cpu_ticks"]["ticks_per_second"] for row in rows
             if row.get("server_metrics", {}).get("raw_cpu_ticks") is not None}
    if type(metadata["ticks_per_second"]) is not int or metadata["ticks_per_second"] <= 0 or ticks - {metadata["ticks_per_second"]}:
        raise ValueError("CPU timebase mismatch")
    return {(row["repetition"], row["placement"], row["comparison_arm"]): row for row in rows}


def cpu_ticks(row):
    raw = row.get("server_metrics", {}).get("raw_cpu_ticks")
    if not raw:
        return None
    user, system, hz, elapsed = (raw[k] for k in ("user", "system", "ticks_per_second", "snapshot_elapsed_ns"))
    if any(type(n) is not int for n in (user, system, hz, elapsed)) or min(user, system) < 0 or hz <= 0 or elapsed <= 0:
        raise ValueError("invalid raw process CPU counters")
    return user + system


def paired_metric(metric, old, new, metrics):
    before, after = metrics(old).get(metric), metrics(new).get(metric)
    for value in (before, after):
        if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
            raise ValueError("invalid metric observation")
    reason = None
    if before is None or after is None:
        reason = "metric unavailable"
    elif metric == "server_cpu_ns_per_request":
        a, b = cpu_ticks(old), cpu_ticks(new)
        if a is None or b is None:
            reason = "raw process ticks unavailable"
        elif min(a, b) < MIN_CPU_TICKS:
            reason = "resolution-limited: fewer than 20 process CPU ticks in at least one arm"
    if reason is None and before <= 0:
        reason = "nonpositive baseline; relative ratio undefined"
    return {"before": before, "after": after,
            "delta_percent": None if reason else 100 * (after - before) / before,
            "unavailable_reason": reason}


def comparison(groups, masks, metrics):
    pairs = {"ordinary_revision_delta": ("baseline_ordinary", "candidate_ordinary"),
             "baseline_instrumentation_overhead": ("baseline_ordinary", "baseline_isolated"),
             "candidate_instrumentation_overhead": ("candidate_ordinary", "candidate_isolated")}
    output = {}
    for place in masks:
        output[place] = {}
        for label, (old, new) in pairs.items():
            output[place][label] = {}
            for metric in UNITS:
                values = [dict(repetition=rep, **paired_metric(metric, groups[(rep, place, old)],
                                                              groups[(rep, place, new)], metrics))
                          for rep in range(REPS)]
                valid = [item["delta_percent"] for item in values if item["delta_percent"] is not None]
                output[place][label][metric] = {"pairs": len(valid), "expected_pairs": REPS,
                    "median_percent": statistics.median(valid) if valid else None,
                    "min_percent": min(valid) if valid else None, "max_percent": max(valid) if valid else None,
                    "repetitions": values}
    return output


def markdown(report):
    lines = ["# Exact-revision comparison", "",
             "One runner; four rotated arms in each repetition and placement. Validated buffer HTTP/1 fixture.",
             "", "Baseline: `" + report["revisions"]["baseline"] + "`",
             "Candidate: `" + report["revisions"]["candidate"] + "`", "",
             "| Placement | Comparison | Metric | Median paired change | Range | Valid pairs |",
             "| --- | --- | --- | ---: | ---: | ---: |"]
    for place, comps in report["paired"].items():
        for label, values in comps.items():
            for metric, value in values.items():
                med = value["median_percent"]
                change = "Unavailable" if med is None else f"{med:+.2f}%"
                span = "Unavailable" if med is None else f"{value['min_percent']:+.2f}% to {value['max_percent']:+.2f}%"
                lines.append(f"| {place} | {label} | {metric} | {change} | {span} | {value['pairs']}/{REPS} |")
    lines += ["", "Positive deltas mean the candidate of that pair is numerically higher. "
              "Higher throughput is not equivalent to higher latency/CPU/memory.",
              "", "Ordinary revision deltas and each revision's instrumentation overhead are separate comparisons. "
              "Do not subtract overhead as a causal correction. This buffer workload is not the JSON new-TCP benchmark.",
              "", "Server CPU ratios require at least 20 raw ticks per arm (a resolution warning threshold, "
              "not an accuracy guarantee). Required endpoint/CPU snapshot failure aborts the comparison; optional "
              "unavailable fields are not zero. RSS/PSS are endpoint observations; "
              "instrumented logical copy/reservation lengths are not allocator totals or exclusive CPU.",
              "", "See the JSON for exact source/build identities, raw ticks/timebase, per-repeat metrics, "
              "observed affinity, aggregate stage observations and retention/loss."]
    return "\n".join(lines) + "\n"


def run(workspace, output):
    manifest = json.loads((workspace / "sources.json").read_text())
    revisions = {name: manifest["sources"][name]["revision"] for name in SHAS}
    require_shas(*revisions.values())
    if manifest.get("schema_version") != SCHEMA or manifest.get("toolchain") != TOOLCHAIN:
        raise ValueError("invalid prepared manifest")
    binaries = {}
    for name in SHAS:
        source, isolated = workspace / name, workspace / (name + "-isolated")
        if source_identity(source, isolated, revisions[name]) != manifest["sources"][name]:
            raise ValueError("source/build inputs changed after preparation")
        require_common(manifest["common_git_objects"], common_inputs(source, revisions[name]))
        if check_toolchain(source) != manifest["bazel_version"]:
            raise ValueError("Bazel version mismatch")
        for mode, root in (("ordinary", source), ("isolated", isolated)):
            binaries[name + "_" + mode] = (root / "tools/fang-prof/bazel-bin/profile_fixture").resolve(strict=True)
    hashes = {arm: digest_file(path) for arm, path in binaries.items()}
    exercise = load_exercise(workspace / "baseline")
    available = sorted(os.sched_getaffinity(0))
    masks = exercise.placements(available, "both")
    report = {"schema_version": SCHEMA, "driver_sha256": digest_file(Path(__file__)),
              "sources": manifest["sources"], "common_git_objects": manifest["common_git_objects"],
              "toolchain": TOOLCHAIN, "bazel_version": manifest["bazel_version"], "revisions": revisions,
              "binary_sha256": hashes, "workload": WORKLOAD_SPEC, "units": UNITS,
              "cpu_model": exercise.cpu_model(), "architecture": platform.machine(),
              "kernel": platform.release(), "available_cpus": available, "placements": masks,
              "ticks_per_second": os.sysconf("SC_CLK_TCK"), "minimum_ratio_ticks": MIN_CPU_TICKS,
              "trace_schema": "exact shared historical profiler vocabulary; no cross-process identity pairing",
              "scope": "same runner paired diagnostic fixture; not independent historical runs or production benchmark"}
    samples_dir = workspace / "samples"
    samples_dir.mkdir()
    rows = []
    for rep, place, position, arm in schedule(masks):
        side, mode = arm.split("_")
        if digest_file(binaries[arm]) != hashes[arm]:
            raise ValueError("fixture binary changed during comparison")
        row = exercise.one(binaries[arm], WORKLOAD, False, None,
                           samples_dir / f"{rep}-{place}-{arm}", place, masks[place], core=mode == "isolated")
        row.update(repetition=rep, position_in_block=position, comparison_arm=arm,
                   revision=revisions[side], binary_sha256=hashes[arm])
        if row["timeline"]:
            # The exact fixture driver verified retained events. Preserve the
            # aggregates and loss metadata, not the event-level identifiers.
            row["timeline"].pop("events")
        rows.append(row)
    groups = validate_rows(rows, masks, revisions, report)
    report["samples"] = rows
    report["paired"] = comparison(groups, masks, exercise.metrics)
    output.mkdir()
    (output / "revisions.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    (output / "revisions.md").write_text(markdown(report))
    print(markdown(report))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("prepare")
    p.add_argument("--repository", type=Path, required=True)
    p.add_argument("--workspace", type=Path, required=True)
    p.add_argument("--baseline", default=BASELINE)
    p.add_argument("--candidate", default=CANDIDATE)
    r = commands.add_parser("run")
    r.add_argument("--workspace", type=Path, required=True)
    r.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.repository.resolve(), args.workspace.resolve(), args.baseline, args.candidate)
    else:
        run(args.workspace.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
