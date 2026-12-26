"""Hosted-only source snapshot, actual graph, theorem and native gates."""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PACKAGE = HERE.parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


graph = load("session_graph", HERE / "check_graph.py")
logs = load("session_logs", HERE / "check_logs.py")
material = load("session_material", HERE / "materialize.py")
oracle = load("session_oracle", PACKAGE / "tests" / "independent.py")
SOURCES = ("BUILD.bazel", "MODULE.bazel", ".bazelversion", "src", "proofs", "consumer")
POLICY = "src/policy.rt"
MUTANTS = (
    ("zero-account-cap", "valid_limits", "account_cap != 0 && ", ""),
    ("cap-order", "valid_limits", "account_cap <= total_cap", "true"),
    ("zero-lifetime-limit", "valid_limits", " && max_lifetime != 0", ""),
    ("inconsistent-observation", "reserve_counts", "if account > total { return None; }",
     "if account > total { return Some((account, total)); }"),
    ("account-cap-at-limit", "reserve_counts", "if account >= account_cap { return None; }",
     "if account >= account_cap { return Some((account, total)); }"),
    ("total-cap-at-limit", "reserve_counts", "if total >= total_cap { return None; }",
     "if total >= total_cap { return Some((account, total)); }"),
    ("missing-account-charge", "reserve_counts", "Some((account + 1, total + 1))",
     "Some((account, total + 1))"),
    ("missing-total-charge", "reserve_counts", "Some((account + 1, total + 1))",
     "Some((account + 1, total))"),
    ("zero-issue-lifetime", "issue_expiry", "lifetime == 0 || ", ""),
    ("excess-issue-lifetime", "issue_expiry", " || lifetime > max_lifetime", ""),
    ("accept-expiry-overflow", "issue_expiry", "if end > u64::MAX as u128 { None }",
     "if end > u64::MAX as u128 { Some(issued) }"),
    ("wrong-new-expiry", "issue_expiry", "Some(end as u64)", "Some(issued)"),
    ("nonpositive-window", "valid_window", "if issued >= expiry { return false; }",
     "if issued >= expiry { return true; }"),
    ("refuse-exact-window", "valid_window", "(expiry as u128) <= ", "(expiry as u128) < "),
    ("ignore-revocation", "eligible_at", "!revoked && ", ""),
    ("include-expiry", "eligible_at", "now < expiry", "now <= expiry"),
    ("refuse-issuance-instant", "eligible_at", "issued <= now", "issued < now"),
    ("accept-other-epoch", "eligible_at", "session_epoch == current_epoch",
     "session_epoch != current_epoch"),
    ("reuse-terminal-epoch", "next_epoch", "if current == u64::MAX { return None; }",
     "if current == u64::MAX { return Some(current); }"),
    ("do-not-advance-epoch", "next_epoch", "Some(current + 1)", "Some(current)"),
)
EQUIVALENT = ("valid_limits", "account_cap != 0 && account_cap <= total_cap && max_lifetime != 0",
              "max_lifetime != 0 && account_cap != 0 && account_cap <= total_cap")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_digest(work):
    rows = []
    for name in SOURCES:
        path = work / name
        leaves = [path] if path.is_file() else sorted(path.rglob("*"))
        for leaf in leaves:
            if any(x.startswith("bazel-") or x == "__pycache__" for x in leaf.relative_to(work).parts):
                continue
            require(not leaf.is_symlink(), "source snapshot contains symlink")
            if leaf.is_file() and leaf.name != "MODULE.bazel.lock":
                rows.append((leaf.relative_to(work).as_posix(), sha(leaf.read_bytes())))
    return sha(json.dumps(sorted(rows), separators=(",", ":")).encode())


def snapshot(work):
    for name in SOURCES:
        src, dst = PACKAGE / name, work / name
        require(not src.is_symlink(), "source snapshot root is symlink")
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("bazel-*", "MODULE.bazel.lock", "__pycache__"))
        else:
            shutil.copy2(src, dst)
    require(source_digest(work) == source_digest(PACKAGE), "wrong exact source snapshot")


def bazel(work, command, *args, timeout=3600, graph_file=None):
    cmd = ["bazel", command, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
           "--sandbox_default_allow_network=false", "--color=no", "--curses=no", *args]
    if graph_file is not None:
        with graph_file.open("wb") as out:
            run = subprocess.run(cmd, cwd=work, stdout=out, stderr=subprocess.PIPE, timeout=timeout)
        # Exact checker handles actual graph. Never emit raw graph argv.
        if run.returncode:
            print(run.stderr.decode("utf-8", errors="replace"), flush=True)
            raise AssertionError("aquery failed")
        return
    if command == "test":
        # Preserve the exact native LF byte stream; text mode would silently
        # normalize carriage returns and CRLF before the native parser.
        run = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             timeout=timeout)
        run.stdout = run.stdout.decode("utf-8", errors="strict")
    else:
        run = subprocess.run(cmd, cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, timeout=timeout, errors="strict")
    print(run.stdout, flush=True)
    return run


def prepare(work):
    require(os.environ.get("RATTLE_COMMIT") == "3237c1496bb7566637d2bacf51c67d8c984d4e56",
            "wrong exact setup Rattle commit")
    require((work / ".bazelversion").read_bytes() == b"9.3.1\n", "wrong pinned Bazel version file")
    release = subprocess.run(["bazel", "info", "release"], cwd=work, stdout=subprocess.PIPE,
                             text=True, check=True, timeout=600).stdout
    require(release == "release 9.3.1\n", "wrong exact Bazel release")


def collect_graph(work, mode, evidence, stage, controls):
    target = "deps(set(//:fang_session //:session_test))" if mode == "native" else "deps(//:session_fixture)"
    with tempfile.TemporaryDirectory(prefix="session-graph-") as directory:
        raw = Path(directory) / "actions.json"
        bazel(work, "aquery", target, "--include_artifacts", "--include_commandline", "--include_param_files",
              "--output=jsonproto", graph_file=raw)
        data = raw.read_bytes()
        require(0 < len(data) <= 128 * 1024 * 1024, "graph evidence size")
        actual = json.loads(data)
        report = graph.checked(actual, mode)
        report["controls"] = graph.run_controls(actual, mode, report) if controls else []
    report["raw_graph_sha256"] = sha(data)
    report["stage"] = stage
    for name in ("FANG_HEAD", "FANG_BASE"):
        token = os.environ.get(name, "")
        require(re.fullmatch(r"[a-f0-9]{40}", token), "missing exact source revision")
        report[name.lower()] = token
    report["source_sha256"] = source_digest(work.parent if mode == "consumer" else work)
    (evidence / (stage + "-" + mode + "-graph.json")).write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")
    print(f"{stage} {mode}: {len(report['records'])} exact graph roles; {len(report['controls'])} graph controls", flush=True)
    return report


def materialize(work, mode, report, stage, evidence, controls):
    directory = report["directory"]
    paths = [name for verdict in report["verdicts"] for name in (verdict, verdict.removesuffix(".verdict"))]
    if mode == "native":
        paths.extend(directory + "/" + x for x in ("session_test.sh", "fang_session.tests.test-list"))
    # Regex from the unique configured outputs established before building.
    download = "--remote_download_regex=^(?:" + "|".join(re.escape(x) for x in paths) + ")$"
    if mode == "native":
        build = bazel(work, "build", download, "//:fang_session", "//:session_test_harness",
                      "//:session_test_io_harness", "//:session_test")
        require(build.returncode == 0, "native proof/publication build failed")
        test = bazel(work, "test", download, "--nocache_test_results", "--test_output=all", "//:session_test")
        tested = logs.require_native(test, graph.TEST_NAMES)
        record = {"native_test_names": sorted(tested), "native_log_sha256": sha(test.stdout.encode()),
                  "native_log_controls": logs.native_controls(test, graph.TEST_NAMES) if controls else 0}
    else:
        build = bazel(work, "build", download, "//:session_fixture")
        require(build.returncode == 0, "consumer proof/publication build failed")
        record = {}
    record["materialized"] = material.validate(work, report, controls)
    if mode == "consumer":
        oracle.main(work / directory / "session_fixture")
        record["oracle_rows"] = 1852
        record["oracle_sha256"] = sha(("\n".join(oracle.expected()) + "\n").encode())
    record["build_log_sha256"] = sha(build.stdout.encode())
    record["raw_graph_sha256"] = report["raw_graph_sha256"]
    record["source_sha256"] = report["source_sha256"]
    record["head"] = report["fang_head"]
    record["base"] = report["fang_base"]
    (evidence / (stage + "-" + mode + "-materialized.json")).write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    return record


def positive(work, evidence, stage, controls=False):
    outputs = {}
    # Use the same exact isolated source snapshot and separately configured
    # consumer workspace. The external package is the snapshot's parent,
    # never the unrelated checkout or an unverified prebuilt executable.
    for mode, directory in (("native", work), ("consumer", work / "consumer")):
        report = collect_graph(directory, mode, evidence, stage, controls)
        outputs[mode] = materialize(directory, mode, report, stage, evidence, controls)
    return outputs


def change(pristine, function, old, new):
    # Limit replacement to exactly the body of the named production helper.
    pattern = r"(?m)^pub\(super\) fn " + function + r"\b"
    match = list(re.finditer(pattern, pristine))
    require(len(match) == 1, "wrong named mutation function")
    start = pristine.index("\n{\n", match[0].start()) + 3
    end = pristine.index("\n}\n", start)
    body = pristine[start:end]
    require(old != new and body.count(old) == 1, "wrong exact mutation anchor")
    return pristine[:start] + body.replace(old, new, 1) + pristine[end:]


def same_bytes(a, b):
    for mode in ("native", "consumer"):
        require(a[mode]["source_sha256"] == b[mode]["source_sha256"]
                and a[mode]["materialized"] == b[mode]["materialized"], "restored materialized evidence differs")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=("positive", "mutations"))
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    evidence.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="session-policy-") as location:
        work = Path(location)
        snapshot(work)
        pristine = (work / POLICY).read_text()
        prepare(work)
        prepare(work / "consumer")
        try:
            baseline = positive(work, evidence, "baseline", controls=args.part == "positive")
            if args.part == "positive":
                return
            receipts = []
            for name, function, old, new in MUTANTS:
                changed = change(pristine, function, old, new)
                (work / POLICY).write_text(changed)
                try:
                    run = bazel(work, "build", "--keep_going", "//:fang_session")
                    owners = logs.require_mutation(run, function, changed)
                    log_controls = logs.mutation_controls(run, function, changed)
                    receipts.append({"name": name, "function": function, "source_sha256": sha(changed.encode()),
                        "stdout_sha256": sha(run.stdout.encode()), "owners": owners, "corrupt_log_controls": log_controls})
                    print("dual theorem owner rejection: " + name, flush=True)
                finally:
                    (work / POLICY).write_text(pristine)
            equivalent = change(pristine, *EQUIVALENT)
            (work / POLICY).write_text(equivalent)
            try:
                positive(work, evidence, "equivalent")
            finally:
                (work / POLICY).write_text(pristine)
            restored = positive(work, evidence, "restored")
            same_bytes(baseline, restored)
            require(source_digest(work) == source_digest(PACKAGE), "restored source snapshot mismatch")
            require(len(receipts) == len(MUTANTS) == 20, "wrong mutation inventory")
            (evidence / "mutation-receipts.json").write_text(json.dumps(receipts, sort_keys=True, indent=2) + "\n")
            print("20 targeted mutations; both theorem owners; equivalent and restored proof/native/consumer", flush=True)
        finally:
            (work / POLICY).write_text(pristine)
            for directory in (work / "consumer", work):
                subprocess.run(["bazel", "shutdown"], cwd=directory, check=False, timeout=60)


if __name__ == "__main__":
    main()
