"""Hosted-only semantic rejection controls for production HPACK context contracts.

Each mutation is isolated in a temporary snapshot of the exact candidate.
Only acceptance/rejection by the pinned named Rattle theorem actions counts.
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
CONTEXT = Path("src/hpack_context.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("field_cost", "Some(name + value + FIELD_OVERHEAD)", "Some(name + value)", "missing entry charge"),
    ("impl-Table-dynamic", "self.entries.len() - 1 - offset]", "offset]", "wrong index order"),
    ("impl-Table-pop_oldest", "let oldest = self.entries.remove(0);", "let newest = self.entries.len() - 1;\n        let oldest = self.entries.remove(newest);", "evict newest instead of oldest"),
    ("impl-Table-insert", "if cost > max {\n            self.clear();", "if cost > max {", "retain old table on oversize insertion"),
    ("update_prefix", "fields == 0 && count < 2", "fields == 0 && count <= 2", "admit third size update"),
    ("update_size", "size <= allowed && (count == 0 || previous <= size)", "size <= allowed", "accept decreasing second update"),
    ("impl-Decoder-prepare", "self.block.extend_from_bytes(part);", "", "missing buffered fragment"),
    ("impl-Decoder-push", "                self.poison();\n                Err(error)", "                Err(error)", "missing poison on final error"),
    ("never_index", ' || name.eq_ignore_ascii_case(b"set-cookie")', "", "missed sensitive name"),
    ("append_literal_prefix", "output.push((index - 15) as u8)", "output.push((index - 14) as u8)", "incorrect saturated literal prefix"),
)
EQUIVALENT = ("if index > 61", "if 61 < index")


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
        r"^error: `hpack_context-" + re.escape(name) + "`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/hpack_context\.rt:\d+:\d+$"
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
    """Check three actual actions and their exact path-linked theorem chain."""
    graph = json.loads(path.read_text(encoding="utf-8"))
    actions = graph["actions"]
    expected = {
        ("//:fang.tests", "RattleTheorem"): "fang.tests.linked-theorem",
        ("//:protocol_test_harness", "RattleTheorem"): "protocol_test_harness.theorem",
        ("//:protocol_test_harness", "RattleVerdict"): "protocol_test_harness.verdict",
    }
    if len(actions) != len(expected):
        raise AssertionError("expected the two named theorem actions and one protocol verdict")

    def index(rows, value):
        result = {int(row["id"]): value(row) for row in rows}
        if len(result) != len(rows):
            raise AssertionError("duplicate action graph id")
        return result

    targets = index(graph["targets"], lambda row: row["label"])
    fragments = index(graph["pathFragments"], lambda row: row)
    artifacts = index(graph["artifacts"], lambda row: int(row["pathFragmentId"]))
    dep_sets = index(graph["depSetOfFiles"], lambda row: row)

    def artifact_path(identifier):
        parts, seen = [], set()
        fragment = artifacts[int(identifier)]
        while fragment:
            if fragment in seen:
                raise AssertionError("cyclic action artifact path")
            seen.add(fragment)
            item = fragments[fragment]
            parts.append(item["label"])
            fragment = int(item.get("parentId", 0))
        return "/".join(reversed(parts))

    def input_paths(action):
        found, seen = set(), set()
        pending = list(action["inputDepSetIds"])
        while pending:
            identifier = int(pending.pop())
            if identifier in seen:
                continue
            seen.add(identifier)
            item = dep_sets[identifier]
            found.update(artifact_path(value) for value in item.get("directArtifactIds", []))
            pending.extend(item.get("transitiveDepSetIds", []))
        return found

    def expanded_arguments(action):
        params = {}
        for item in action.get("paramFiles", []):
            name = item["execPath"]
            if name in params:
                raise AssertionError("duplicate action parameter file")
            params[name] = item["arguments"]

        def expand(arguments, seen):
            for arg in arguments:
                if arg.startswith("@"):
                    name = arg[1:]
                    if name not in params or name in seen:
                        raise AssertionError("unresolved or cyclic action parameter file")
                    yield from expand(params[name], seen | {name})
                else:
                    yield arg
        return list(expand(action["arguments"], set()))

    def flag_value(arguments, flag):
        if arguments.count(flag) != 1:
            raise AssertionError(f"missing or repeated action flag {flag}")
        position = arguments.index(flag) + 1
        if position >= len(arguments) or arguments[position].startswith("--"):
            raise AssertionError(f"missing action flag value {flag}")
        return arguments[position]

    checked = {}
    for action in actions:
        key = (targets[int(action["targetId"])], action["mnemonic"])
        if key not in expected or key in checked:
            raise AssertionError(f"unexpected or repeated action owner/mnemonic: {key}")
        outputs = [artifact_path(value) for value in action["outputIds"]]
        matching = [value for value in outputs if Path(value).name == expected[key]]
        if len(matching) != 1 or any(value.endswith(".verdict.axioms") for value in outputs):
            raise AssertionError(f"unexpected native action outputs or declared axiom ledger: {outputs}")
        arguments = expanded_arguments(action)
        command = "verdict" if key[1] == "RattleVerdict" else "theorem"
        if (len(arguments) < 3 or Path(arguments[0]).name != "rattle"
                or arguments[1] != command or flag_value(arguments, "--output") != matching[0]
                or any(arg == "--axiom" or arg.startswith("--axiom=") for arg in arguments)):
            raise AssertionError(f"wrong command, output or declared axioms: {key}")
        flag_value(arguments, "--checked-logic")
        flag_value(arguments, "--logic-hashes")
        checked[key] = (action, matching[0], arguments)

    verdict_action, verdict, arguments = checked[("//:protocol_test_harness", "RattleVerdict")]
    if (arguments.count("--no-fallback") != 1
            or any(arg == "--fallback" or arg.startswith("--fallback=")
                   or arg.startswith("--no-fallback=") for arg in arguments)):
        raise AssertionError("protocol verdict must use exactly one --no-fallback")
    actual_inputs = input_paths(verdict_action)
    for key in (("//:fang.tests", "RattleTheorem"), ("//:protocol_test_harness", "RattleTheorem")):
        _, theorem, _ = checked[key]
        if theorem not in actual_inputs or arguments.count(theorem) != 1:
            raise AssertionError(f"verdict does not consume the exact theorem from {key}: {theorem}")
    print(f"//:protocol_test_harness: {verdict}; both actual theorem owners checked, "
          "exact path-linked inputs, one --no-fallback, no --fallback, no declared axioms", flush=True)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-hpack-context-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        context = work / CONTEXT
        original = context.read_bytes().decode("utf-8")
        try:
            if build(work).returncode != 0:
                raise AssertionError("clean HPACK context did not prove")
            print("clean HPACK context accepted", flush=True)
            context.write_bytes(replace_one(original, *EQUIVALENT).encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("equivalent context guard did not prove")
            print("equivalent HPACK context guard accepted", flush=True)
            for name, old, new, description in CASES:
                context.write_bytes(replace_one(original, old, new).encode("utf-8"))
                print(f"{name} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), name)
                print(f"both production and test theorem reject {name}: {description}", flush=True)
                context.write_bytes(original.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("restored original context did not prove")
            print("restored original HPACK context accepted", flush=True)
        finally:
            context.write_bytes(original.encode("utf-8"))
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verdict-action", type=Path)
    args = parser.parse_args()
    if args.verdict_action is not None:
        check_verdict(args.verdict_action)
    else:
        main()
