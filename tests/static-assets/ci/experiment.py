"""Hosted-only build-time static asset evaluation on one pinned Ubuntu runner."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import time
import traceback

# Isolated mode does not put the script directory on sys.path.
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
SOURCE = HERE.parent
GENERATOR = REPO / "tools/fang-assets/generate.py"
OBSERVE = runpy.run_path(str(HERE / "observe.py"))["observe"]
ORACLE = runpy.run_path(str(HERE / "oracle.py"))["exercise"]
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
RATTLE_TREE = "9493ee9075eac51400db09d3dbdb5c37357a0a0f"
COMPILER_SHA256 = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
CACHE_KEY = "rattle-proofs-v1-" + PIN + "-2764a48a8f6bc0ce67835b50d431cd05b1907905109e9a381103a28e4f4cacd5"
CAP = 4096
MAX_RAW = 64 * 1024 * 1024


def require(condition):
    if not condition:
        raise AssertionError("invalid hosted embedded asset evaluation")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def git(cwd, *args):
    return subprocess.check_output(["git", "-C", str(cwd), *args], timeout=30, stderr=subprocess.PIPE).strip().decode("ascii")


def command(stage, args, cwd, timeout=3600, stdout=None):
    begin = time.monotonic_ns()
    run = subprocess.run(args, cwd=cwd, stdout=subprocess.PIPE if stdout is None else stdout,
                         stderr=subprocess.PIPE, timeout=timeout)
    elapsed = time.monotonic_ns() - begin
    raw = (run.stdout or b"") + b"\n" + run.stderr
    require(len(raw) <= MAX_RAW)
    # Never publish raw command/environment/log fields. The build fixture
    # is synthetic, but even a failed Bazel command could print its env.
    digest = sha(raw)
    require(stage in {"generate", "compiler", "prewarm", "empty-build", "populated-build",
                      "empty-graph", "populated-graph"})
    print(f"Hosted stage {stage}: exit={run.returncode}, wall_ns={elapsed}, log_sha256={digest}", flush=True)
    require(run.returncode == 0)
    return {"wall_ns": elapsed, "log_sha256": digest}


def manifest(path, rows):
    path.write_text(json.dumps({"response_body_limit": CAP, "assets": rows},
                               indent=2, ensure_ascii=True) + "\n", encoding="ascii")


def generate(root, name, output):
    command("generate", [sys.executable, "-I", str(GENERATOR), "--root", str(root),
             "--manifest", name, "--output", str(output)], REPO, timeout=15)


def main():
    require(os.environ.get("GITHUB_ACTIONS") == "true" and sys.platform == "linux"
            and os.environ.get("RUNNER_OS") == "Linux")
    head = git(REPO, "rev-parse", "HEAD")
    expected = os.environ["EXPECTED_COMMIT"]
    require(head == expected and not git(REPO, "status", "--porcelain", "--untracked-files=no"))
    rattle = Path(os.environ["RATTLE_WORKSPACE"]).resolve(strict=True)
    require(os.environ["RATTLE_COMMIT"] == PIN and git(rattle, "rev-parse", "HEAD") == PIN
            and git(rattle, "rev-parse", "HEAD^{tree}") == RATTLE_TREE
            and not git(rattle, "status", "--porcelain", "--untracked-files=no")
            and sha((rattle / "build/rattle").read_bytes()) == COMPILER_SHA256
            and subprocess.check_output(["bazel", "--version"], cwd=REPO, timeout=60, stderr=subprocess.PIPE).strip() == b"bazel 9.3.1")
    work = Path(os.environ["RUNNER_TEMP"]) / "fang-static-assets"
    work.mkdir(mode=0o700)
    artifacts = work / "evidence"
    artifacts.mkdir()
    cwd = work / "consumer"
    (cwd / "src").mkdir(parents=True)
    for name in (".bazelversion", "MODULE.bazel", "BUILD.bazel", "src/main.rt", "src/generated.rt"):
        original = SOURCE / name
        raw = original.read_bytes()
        tracked = subprocess.check_output(["git", "-C", str(REPO), "show",
                                          "HEAD:" + original.relative_to(REPO).as_posix()], timeout=30, stderr=subprocess.PIPE)
        require(not original.is_symlink() and raw == tracked)
        (cwd / name).write_bytes(raw)
    require((cwd / ".bazelversion").read_bytes() == b"9.3.1\n")
    committed_main_sha256 = sha((cwd / "src/main.rt").read_bytes())

    build_root = work / "explicit-assets"
    build_root.mkdir()
    index = (SOURCE / "fixtures/index.html").read_bytes()
    css = (SOURCE / "fixtures/site.css").read_bytes()
    empty = (SOURCE / "fixtures/empty.txt").read_bytes()
    require(empty == b"")
    expected_assets = {"/assets/index.HTML": index, "/assets/nested/site.CSS": css,
                       "/assets/empty.txt": empty, "/assets/boundary.dat": bytes(range(256)) * 16}
    names = {"index.HTML": "index.html", "nested/site.CSS": "site.css",
             "empty.txt": "empty.txt", "boundary.dat": "boundary.dat"}
    for path, body in expected_assets.items():
        name = path.removeprefix("/assets/")
        (build_root / names[name]).write_bytes(body)
    (build_root / "not-listed.txt").write_bytes(b"not published by the build manifest")
    manifest(build_root / "empty.json", [])
    manifest(build_root / "populated.json",
             [{"name": name, "file": filename} for name, filename in reversed(list(names.items()))])

    generated = {}
    for profile in ("empty", "populated"):
        first = work / (profile + ".rt")
        repeat = work / (profile + "-repeat.rt")
        generate(build_root, profile + ".json", first)
        generate(build_root, profile + ".json", repeat)
        require(first.read_bytes() == repeat.read_bytes())
        generated[profile] = first.read_bytes()
    require(generated["empty"] != generated["populated"])
    # The serving executable is never run with these build input files.
    shutil.rmtree(build_root)

    launcher = ["bazel", "--ignore_all_rc_files"]
    common = ["--override_module=fang=" + str(REPO),
              "--override_module=rattle=" + str(rattle),
              "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
              "--remote_cache=", "--incompatible_strict_action_env",
              "--action_env=PATH=/bin:/usr/bin:/usr/local/bin", "--define=checked=off"]
    disk = Path.home() / ".cache/rattle-proofs"
    # Only the existing standard-only cache is eligible for the shared
    # dependency prewarm. The measured app builds explicitly disable it.
    warm = (os.environ["GITHUB_EVENT_NAME"] == "pull_request"
            and os.environ.get("STANDARD_CACHE_HIT") == "true"
            and os.environ.get("STANDARD_CACHE_PRIMARY") == CACHE_KEY
            and os.environ.get("STANDARD_CACHE_MATCHED") == CACHE_KEY
            and disk.is_dir() and not disk.is_symlink())
    # Materialize the exact compiler with its own uncached execution
    # record before any standard proof-cache prewarm. Same configured
    # path is checked against both measured app graphs and their spawns.
    compiler_log = work / "compiler-execution.json"
    compiler_build = command("compiler", [*launcher, "build", *common, "--disk_cache=",
                              "--remote_download_outputs=all",
                              "--execution_log_json_file=" + str(compiler_log),
                              "@rattle//:bootstrapped"], cwd)

    def bazel_root(key):
        raw = subprocess.check_output([*launcher, "info", *common, "--disk_cache=", key],
                                      cwd=cwd, timeout=120, stderr=subprocess.PIPE)
        raw = raw.decode("utf-8", "strict").strip()
        require("\n" not in raw and raw.startswith("/"))
        path = Path(raw)
        require(path.is_dir() and path.resolve(strict=True) == path)
        return path

    execroot, output_base = bazel_root("execution_root"), bazel_root("output_base")
    require(execroot.is_relative_to(output_base))

    prime_options = ["--disk_cache=" + str(disk)] if warm else ["--disk_cache="]
    prewarm = command("prewarm", [*launcher, "build", *common, *prime_options,
                       "@fang//:fang", "@rattle//bazel:checked_linux_logic"], cwd)

    profiles = {}
    for profile in ("empty", "populated"):
        module = cwd / "src/generated.rt"
        module.write_bytes(generated[profile])
        require(module.read_bytes() == generated[profile])
        options = [*common, "--disk_cache=", "--remote_download_outputs=all",
                   "--remote_download_regex=^bazel-out/[^/]+/bin/(asset_consumer([.]verdict|[.]theorem|[.]rtb|[.]rtg)?|external/rattle[+]/rattle)$"]
        execution = work / (profile + "-execution.json")
        graph = work / (profile + "-graph.json")
        wall = command(profile + "-build", [*launcher, "build", *options, "--execution_log_json_file=" + str(execution),
                        "//:asset_consumer"], cwd)
        with graph.open("xb") as output:
            command(profile + "-graph", [*launcher, "aquery", *options, "--output=jsonproto", "--include_commandline=true",
                     "--include_artifacts=true", "--include_param_files=true",
                     "deps(//:asset_consumer)"], cwd, timeout=180, stdout=output)
        observation = OBSERVE(cwd, execroot, output_base, rattle, REPO, graph, execution, compiler_log,
                              controls=profile == "populated")
        require(observation["generated_sha256"] == sha(generated[profile])
                and observation["main_sha256"] == committed_main_sha256)
        runtime_binary = work / (profile + "-consumer")
        shutil.copyfile(cwd / "bazel-bin/asset_consumer", runtime_binary)
        runtime_binary.chmod(0o700)
        require(sha(runtime_binary.read_bytes()) == observation["native_sha256"])
        data = {} if profile == "empty" else expected_assets
        wire = ORACLE(runtime_binary, work / (profile + "-runtime"), data)
        profiles[profile] = {"asset_count": len(data), "asset_bytes": sum(map(len, data.values())),
                             "response_body_limit": CAP, "build": wall, "proof_and_native": observation,
                             "wire": wire}
    empty = profiles["empty"]["proof_and_native"]
    populated = profiles["populated"]["proof_and_native"]
    require(empty["main_sha256"] == populated["main_sha256"]
            and empty["generated_sha256"] != populated["generated_sha256"]
            and empty["compiler_execution_log_sha256"] == populated["compiler_execution_log_sha256"]
            and empty["logic_sources"] == populated["logic_sources"]
            and empty["actual_evidence_controls"] is None
            and populated["actual_evidence_controls"] ==
            {"graph": {"checked_refusals": 41, "equivalent_reordered_graph": True},
             "spawn": {"checked_refusals": 29, "equivalent_reordered_spawn_files": True}})
    report = {
        "schema": 2, "head": head, "tree": git(REPO, "rev-parse", "HEAD^{tree}"),
        "rattle": PIN, "bazel": "9.3.1", "compiler_sha256": COMPILER_SHA256,
        "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "pinned_compiler_cold_build": compiler_build,
        "shared_dependencies_prewarm": prewarm, "prewarm_standard_cache_used": warm,
        "measured_app_disk_and_remote_cache": "disabled", "profile_order": ["empty", "populated"],
        "profiles": profiles,
        "observed_deltas": {
            "native_executable_bytes": populated["native_bytes"] - empty["native_bytes"],
            "app_theorem_wall_ns": populated["theorem_execution_wall_ns"] - empty["theorem_execution_wall_ns"],
            "app_verdict_wall_ns": populated["verdict_execution_wall_ns"] - empty["verdict_execution_wall_ns"],
        },
        "scope": "One same-host ordered pair with prewarmed common dependencies; theorem and verdict spawn "
                 "times are not total proof cost or a controlled throughput benchmark. Verdict includes code generation. "
                 "No performance or scaling claim outside this fixture.",
    }
    encoded = (json.dumps(report, sort_keys=True, indent=2) + "\n").encode()
    (artifacts / "report.json").write_bytes(encoded)
    print(encoded.decode(), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Fixed source locations and exception class are sufficient to
        # identify failed checks for review; do not dump arbitrary raw
        # command, environment, filesystem or graph values.
        frame = traceback.extract_tb(error.__traceback__)[-1]
        print(f"Embedded assets evaluation failed: {Path(frame.filename).name}:{frame.lineno} "
              f"kind={type(error).__name__}", file=sys.stderr, flush=True)
        raise SystemExit(1) from None
