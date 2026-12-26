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


graph = load("discovery_graph", HERE / "check_graph.py")
logs = load("discovery_logs", HERE / "check_logs.py")
material = load("discovery_material", HERE / "materialize.py")
oracle = load("discovery_oracle", PACKAGE / "tests" / "independent.py")
SOURCES = ("BUILD.bazel", "MODULE.bazel", ".bazelversion", "src", "proofs", "consumer")
POLICY = "src/policy.rt"
MUTANTS = (
    ("zero-capacity", "valid_capacity", "capacity != 0 && ", ""),
    ("over-capacity", "valid_capacity", "capacity <= 64", "capacity <= 65"),
    ("refuse-max-capacity", "valid_capacity", "capacity <= 64", "capacity < 64"),
    ("reserve-over-capacity", "reserve_slot", "capacity > 64 || ", ""),
    ("reserve-refused-slot", "reserve_slot", "if capacity > 64 || count >= capacity { return None; }",
     "if capacity > 64 || count >= capacity { return Some(count); }"),
    ("reserve-no-increment", "reserve_slot", "Some(count + 1)", "Some(count)"),
    ("step-over-length", "advance", "length > 64 || ", ""),
    ("step-refused-position", "advance", "if length > 64 || position >= length { return None; }",
     "if length > 64 || position >= length { return Some(0); }"),
    ("step-do-not-wrap", "advance", "if next == length { Some(0) }", "if next == length { Some(next) }"),
    ("step-wrap-early", "advance", "else { Some(next) }", "else { Some(0) }"),
    ("allow-zero-identifier", "valid_identity", "identifier != 0 && ", ""),
    ("allow-zero-port", "valid_identity", " && port != 0", ""),
    ("allow-ipv4-zero-network", "ipv4_first_octet", "first != 0 && ", ""),
    ("allow-ipv4-multicast-start", "ipv4_first_octet", "first < 224", "first <= 224"),
    ("refuse-ipv4-last-supported-first-octet", "ipv4_first_octet", "first < 224", "first < 223"),
    ("allow-ipv6-compatible", "ipv6_scope", "compatible || ", ""),
    ("allow-ipv6-mapped", "ipv6_scope", "mapped || ", ""),
    ("allow-ipv6-multicast", "ipv6_scope", "first == 255 || ", ""),
    ("allow-ipv6-link-local-first", "ipv6_scope", "second >= 128", "second >= 129"),
    ("allow-ipv6-link-local-last", "ipv6_scope", "second < 192", "second < 191"),
)
EQUIVALENT = ("valid_identity", "identifier != 0 && port != 0", "port != 0 && identifier != 0")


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
    target = "deps(set(//:fang_discovery //:discovery_test))" if mode == "native" else "deps(//:discovery_fixture)"
    with tempfile.TemporaryDirectory(prefix="discovery-graph-") as directory:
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
        paths.extend(directory + "/" + x for x in ("discovery_test.sh", "fang_discovery.tests.test-list"))
    # Regex from the unique configured outputs established before building.
    download = "--remote_download_regex=^(?:" + "|".join(re.escape(x) for x in paths) + ")$"
    if mode == "native":
        build = bazel(work, "build", download, "//:fang_discovery", "//:discovery_test_harness",
                      "//:discovery_test_io_harness", "//:discovery_test")
        require(build.returncode == 0, "native proof/publication build failed")
        test = bazel(work, "test", download, "--nocache_test_results", "--test_output=all", "//:discovery_test")
        tested = logs.require_native(test, graph.TEST_NAMES)
        record = {"native_test_names": sorted(tested), "native_log_sha256": sha(test.stdout.encode()),
                  "native_log_controls": logs.native_controls(test, graph.TEST_NAMES) if controls else 0}
    else:
        build = bazel(work, "build", download, "//:discovery_fixture")
        require(build.returncode == 0, "consumer proof/publication build failed")
        record = {}
    record["materialized"] = material.validate(work, report, controls)
    if mode == "consumer":
        oracle.main(work / directory / "discovery_fixture")
        record["oracle_rows"] = 4555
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
    with tempfile.TemporaryDirectory(prefix="discovery-policy-") as location:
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
                    run = bazel(work, "build", "--keep_going", "//:fang_discovery")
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
