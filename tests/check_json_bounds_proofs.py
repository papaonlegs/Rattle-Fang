"""Hosted-only rejection controls for the production JSON byte bounds and string scan.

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


ROOT = Path(__file__).resolve().parents[1]
BOUNDS = "json_bounds"
SCAN = "json_scan"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    (BOUNDS, "valid_limit", "if bytes < 2", "if bytes < 1", "minimum ceiling"),
    (BOUNDS, "valid_limit", "else { bytes <= maximum }", "else { bytes < maximum }", "maximum ceiling"),
    (BOUNDS, "admits", "    bytes <= limit\n", "    bytes < limit\n", "exact input boundary"),
    (BOUNDS, "fits_append", " + (key as u128)", "", "missing key charge"),
    (BOUNDS, "fits_append", " + (value as u128)", "", "missing value charge"),
    (BOUNDS, "fits_append", " + (punctuation as u128)", "", "missing punctuation charge"),
    (BOUNDS, "fits_append", " + (punctuation as u128) + 1;", " + (punctuation as u128);", "missing final delimiter"),
    (BOUNDS, "nested_depth", "Some(inner + 1)", "Some(inner)", "missing nesting level"),
    (SCAN, "plain_end", "bytes[at] >= 32", "bytes[at] >= 31", "accepted control byte"),
    (SCAN, "plain_end", " && bytes[at] != b'\"'", "", "passed closing quote"),
    (SCAN, "plain_end", " && bytes[at] != b'\\\\'", "", "passed escape"),
    (SCAN, "plain_end", "    at\n}", "    from\n}", "lost position"),
)
EQUIVALENT = (
    (BOUNDS, "if bytes < 2", "if 2 > bytes"),
    (SCAN, "bytes[at] >= 32", "bytes[at] > 31"),
)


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


def require_rejection(run, module, name):
    diagnostic = (
        r"^error: `" + module + "-" + re.escape(name) + "`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/" + module + r"\.rt:\d+:\d+$"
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
    with tempfile.TemporaryDirectory(prefix="fang-json-bounds-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        paths = {module: work / f"src/{module}.rt" for module in (BOUNDS, SCAN)}
        original = {module: path.read_text(encoding="utf-8") for module, path in paths.items()}
        try:
            for module, old, new in EQUIVALENT:
                paths[module].write_text(replace_one(original[module], old, new), encoding="utf-8")
            if build(work).returncode != 0:
                raise AssertionError("equivalent guards did not prove")
            print("equivalent JSON guards accepted", flush=True)
            for module, _, _ in EQUIVALENT:
                paths[module].write_text(original[module], encoding="utf-8")
            for module, name, old, new, description in CASES:
                paths[module].write_text(replace_one(original[module], old, new), encoding="utf-8")
                print(f"{name} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), module, name)
                print(f"both production and test theorem reject {name}: {description}", flush=True)
                paths[module].write_text(original[module], encoding="utf-8")
            if build(work).returncode != 0:
                raise AssertionError("restored original sources did not prove")
            print("restored original sources accepted", flush=True)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verdict-action", type=Path)
    args = parser.parse_args()
    if args.verdict_action is not None:
        check_verdict(args.verdict_action)
    else:
        main()
