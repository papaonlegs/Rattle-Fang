"""Hosted-only rejection controls for the production HTTP/2 numeric helpers.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import argparse
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BOUNDS = Path("src/http2_frame/bounds.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("length24", "65536 * (high as u64)", "65535 * (high as u64)"),
    ("stream31", "let first = high % 128;", "let first = high;"),
    ("frame_end", "if payload > 16777215 { return None; }",
     "if payload >= 16777215 { return None; }"),
    ("frame_end", "if end > available { return None; }",
     "if end - 1 > available { return None; }"),
)
EQUIVALENT = ("if end > available { return None; }",
              "if available < end { return None; }")


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run, name):
    diagnostic = (
        r"^error: `http2_frame-bounds-" + re.escape(name) + "`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/http2_frame/bounds\.rt:\d+:\d+$"
    )
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    if run.returncode != 1 or not matches or len(matches) != len(errors):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    # Attribute a matching semantic diagnostic to each actual theorem action.
    # An unrelated Bazel error, compiler crash or failure confined to the
    # generated test crate cannot stand in for the shared library rejection.
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = set()
    for index, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = re.search(
            r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
            r"error executing RattleTheorem command \(from _library rule target \1\)",
            error.group(),
        )
        end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(run.stdout)
        if not owner or not re.search(diagnostic, run.stdout[error.end():end], re.MULTILINE):
            raise AssertionError(f"unattributed theorem/action rejection for {name}")
        owners.add(owner.group(1))
    if owners != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")


def check_verdict(path):
    # Bazel's pinned analysis_v2 JSON graph exposes the action owner, every
    # declared output and its full command including any parameter files.
    graph = json.loads(path.read_text(encoding="utf-8"))
    actions = graph["actions"]
    if len(actions) != 1:
        raise AssertionError("expected exactly one native protocol verdict action")
    action = actions[0]
    targets = {int(item["id"]): item["label"] for item in graph["targets"]}
    owner = targets[int(action["targetId"])]
    if owner != "//:protocol_test_harness" or action["mnemonic"] != "RattleVerdict":
        raise AssertionError("unexpected protocol verdict action owner or mnemonic")

    fragments = {int(item["id"]): item for item in graph["pathFragments"]}
    artifacts = {int(item["id"]): int(item["pathFragmentId"])
                 for item in graph["artifacts"]}

    def artifact_path(identifier):
        parts, seen = [], set()
        fragment = artifacts[int(identifier)]
        while fragment:
            if fragment in seen:
                raise AssertionError("cyclic action output path")
            seen.add(fragment)
            item = fragments[fragment]
            parts.append(item["label"])
            fragment = int(item.get("parentId", 0))
        return "/".join(reversed(parts))

    outputs = [artifact_path(identifier) for identifier in action["outputIds"]]
    verdicts = [output for output in outputs
                if Path(output).name == "protocol_test_harness.verdict"]
    if len(verdicts) != 1 or any(output.endswith(".verdict.axioms") for output in outputs):
        raise AssertionError(f"unexpected native verdict outputs: {outputs}")

    params = {item["execPath"]: item["arguments"] for item in action.get("paramFiles", [])}

    def expand(arguments, seen):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                if name not in params or name in seen:
                    raise AssertionError(f"unresolved action parameter file: {name}")
                yield from expand(params[name], seen | {name})
            else:
                yield arg

    arguments = list(expand(action["arguments"], set()))
    if (len(arguments) < 3 or Path(arguments[0]).name != "rattle"
            or arguments[1] != "verdict" or arguments.count("--output") != 1
            or arguments.index("--output") + 1 >= len(arguments)
            or arguments[arguments.index("--output") + 1] != verdicts[0]
            or "--checked-logic" not in arguments or "--logic-hashes" not in arguments
            or any(arg == "--axiom" or arg.startswith("--axiom=") for arg in arguments)):
        raise AssertionError("native verdict did not use the checked, zero-axiom command")
    print(f"{owner}: {action['mnemonic']} -> {verdicts[0]}; "
          f"checked {len(arguments)} command arguments, no --axiom and no declared axiom ledger",
          flush=True)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-http2-frame-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        bounds = work / BOUNDS
        original = bounds.read_bytes().decode("utf-8")
        try:
            bounds.write_bytes(replace_one(original, *EQUIVALENT).encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("equivalent guard did not prove")
            print("equivalent frame_end guard accepted", flush=True)
            for name, old, new in CASES:
                bounds.write_bytes(replace_one(original, old, new).encode("utf-8"))
                print(f"{name}: {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), name)
                print(f"both production and test theorem reject {name}: {old!r}", flush=True)
                bounds.write_bytes(original.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("restored original bounds did not prove")
            print("restored original bounds accepted", flush=True)
        finally:
            bounds.write_bytes(original.encode("utf-8"))
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verdict-action", type=Path)
    args = parser.parse_args()
    if args.verdict_action is not None:
        check_verdict(args.verdict_action)
    else:
        main()
