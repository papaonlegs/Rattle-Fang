"""Hosted-only rejection controls for the request-head line discipline.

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
SCANNER = "src/protocol/head_lines.rt"
SPEC = "specs/HeadLines.antt"
THEOREMS = "proofs/HeadLines.antt"
ANSWERS = "proofs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    ("new", "Lines { head: HEAD_LIMIT,", "Lines { head: HEAD_LIMIT + 1,", "initial head budget"),
    ("stop", "        self.head = 0;\n", "        self.head = 1;\n", "a stopped head keeps one byte"),
    ("verdict", "        if self.head == 0 { return Step::Reject; }\n", "", "no head limit"),
    ("verdict", "        if !self.carriage { return Step::Reject; }\n", "", "bare line feed ends a line"),
    ("step", "        self.head -= 1;\n", "", "taken byte not counted"),
    ("step", "                self.fields -= 1;\n", "", "field line not counted"),
    ("run", "        if self.head < most { most = self.head; }\n", "", "run past the head limit"),
    ("run", " && bytes[count] != b'\\n' {", " {", "run takes a line feed"),
)

# A limit changed in the code alone. The contracts follow the constant, so
# only a theorem that states the limit as a number can reject it.
LIMITS = (
    ("head_is_within_its_limits", "const HEAD_LIMIT: usize = 8192;", "const HEAD_LIMIT: usize = 8193;",
     "a larger head"),
    ("head_is_within_its_limits", "const LINE_LIMIT: usize = 2048;", "const LINE_LIMIT: usize = 2049;",
     "a longer request line"),
    ("well_formed_head_is_taken", "const HEADER_LIMIT: usize = 32;", "const HEADER_LIMIT: usize = 31;",
     "fewer field lines"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only lemmas can reject it, and the named one must be among them
# in each theorem action.
PAIRS = (
    ("head_takes_its_bytes",
     ("        self.head -= 1;\n", ""),
     ("lines (s.head - 1) (cond s.started s.line (s.line - 1)) fields started blank carriage",
      "lines s.head (cond s.started s.line (s.line - 1)) fields started blank carriage"),
     "head bytes not counted"),
    ("lines_are_filled",
     ("            if self.started { return Step::End; }\n            return Step::Reject;",
      "            return Step::End;"),
     ("(cond s.blank (cond s.started Step.End Step.Reject)", "(cond s.blank Step.End"),
     "empty request line ends the head"),
    ("buffers_are_the_lines",
     ("                if self.blank { line.clear(); }\n", ""),
     ("buffered Step.Keep s line byte = (cond s.blank [] line) ++ (byte ∷ [])",
      "buffered Step.Keep s line byte = line ++ (byte ∷ [])"),
     "earlier line stays in the buffer"),
)

EQUIVALENT = ("            if byte == b'\\r' { return Step::Hold; }\n            return Step::Keep;",
              "            if byte != b'\\r' { return Step::Keep; }\n            return Step::Hold;")

ERROR = re.compile(r"^error: (.*)\n[ ]+--> (\S+?):(\d+):\d+$", re.MULTILINE)
ACTION = re.compile(
    r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
    r"error executing RattleTheorem command \(from _library rule target \1\)")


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
        stderr=subprocess.STDOUT, text=True, timeout=1800,
    )
    print(completed.stdout, flush=True)
    return completed


def replace_one(source, old, new, where):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {where}")
    return source.replace(old, new, 1)


def enclosing(text, line):
    """The public lemma or answer that holds a line of a proof file."""
    heads = re.findall(r"^pub (?!from |ruleset )([^\s:{]+)", "\n".join(text.splitlines()[:line]), re.MULTILINE)
    return heads[-1] if heads else None


def require_rejection(run, name, accepted):
    """Both theorem actions reject, and every diagnostic is one that `accepted` takes.

    `accepted` gets the message, path and line of a diagnostic and says
    whether it is the targeted rejection. The diagnostics of each action are
    returned under its owner.
    """
    errors = ERROR.findall(run.stdout)
    if (run.returncode != 1 or not errors or len(errors) != len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            or not all(accepted(message, path, int(line)) for message, path, line in errors)):
        raise AssertionError(f"no targeted proof rejection for {name}")

    # Attribute a matching diagnostic to each actual theorem action. An
    # unrelated Bazel error, a compiler crash or a failure confined to the
    # generated test crate cannot stand in for the shared library rejection.
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = {}
    for index, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = ACTION.search(error.group())
        end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(run.stdout)
        found = ERROR.findall(run.stdout[error.end():end])
        if not owner or not found or not all(accepted(message, path, int(line)) for message, path, line in found):
            raise AssertionError(f"unattributed theorem/action rejection for {name}")
        owners.setdefault(owner.group(1), []).extend(found)
    if set(owners) != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    return owners


def contract_of(function, answers):
    """The contract of one method of `Lines` rejects, or a step of the answer written for that contract."""
    name = f"protocol-head_lines-impl-Lines-{function}"
    message = f"`{name}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return (enclosing(answers, line) or "").startswith(name + "-")
        return found == message and path == SCANNER
    return accepted


def in_theorems(found, path, line):
    return path == THEOREMS


def require_lemma(run, lemma, proofs):
    """Only lemmas of the proof file reject, and `lemma` is one of them in each theorem action."""
    rejecting = set()
    for owner, errors in require_rejection(run, lemma, in_theorems).items():
        lemmas = {str(enclosing(proofs, int(line))) for _, _, line in errors}
        if lemma not in lemmas:
            raise AssertionError(f"{lemma} did not reject in {owner}: {sorted(lemmas)}")
        rejecting |= lemmas
    return ", ".join(sorted(rejecting))


# The verdict of the root test harness, and the verdict of the exchange
# program that serves real connections with the production library. Each has
# its owner, its output, and the two files that tie it to Fang's checked
# library and to its own program.
HARNESS = ("//:protocol_test_harness", "protocol_test_harness.verdict",
           ("fang.tests.linked-theorem", "protocol_test_harness.theorem"))
PRODUCTION = ("//tests:exchange_loopback", "exchange_loopback.verdict",
              ("fang.typing", "exchange_loopback.theorem"))


def check_verdict(path, expected_owner, expected_output, expected_inputs):
    # Bazel's pinned analysis_v2 JSON graph exposes the action owner, every
    # declared output and its full command including any parameter files.
    graph = json.loads(path.read_text(encoding="utf-8"))
    actions = graph["actions"]
    if len(actions) != 1:
        raise AssertionError(f"expected exactly one native verdict action of {expected_owner}")
    action = actions[0]
    targets = {int(item["id"]): item["label"] for item in graph["targets"]}
    owner = targets[int(action["targetId"])]
    if owner != expected_owner or action["mnemonic"] != "RattleVerdict":
        raise AssertionError(f"unexpected verdict action owner or mnemonic: {owner}")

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
                if Path(output).name == expected_output]
    if len(verdicts) != 1 or any(output.endswith(".verdict.axioms") for output in outputs):
        raise AssertionError(f"unexpected native verdict outputs or declared axiom ledger: {outputs}")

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
                    raise AssertionError(f"unresolved or cyclic action parameter file: {name}")
                yield from expand(params[name], seen | {name})
            else:
                yield arg

    arguments = list(expand(action["arguments"], set()))

    def flag_value(flag):
        if arguments.count(flag) != 1:
            raise AssertionError(f"missing or repeated verdict flag {flag}")
        index = arguments.index(flag) + 1
        if index >= len(arguments) or arguments[index].startswith("--"):
            raise AssertionError(f"missing value for verdict flag {flag}")
        return arguments[index]

    if (len(arguments) < 3 or Path(arguments[0]).name != "rattle"
            or arguments[1] != "verdict" or flag_value("--output") != verdicts[0]
            or arguments.count("--no-fallback") != 1
            or any(arg == "--axiom" or arg.startswith("--axiom=") for arg in arguments)):
        raise AssertionError("native verdict did not use the checked, no-fallback, zero-axiom command")
    flag_value("--checked-logic")
    flag_value("--logic-hashes")
    # The aquery already selects an action that reads Fang's checked
    # library. Confirm the exact filenames in the expanded command: a
    # different or detached theorem is insufficient.
    for expected in expected_inputs:
        if sum(Path(arg).name == expected for arg in arguments) != 1:
            raise AssertionError(f"missing or repeated exact verdict input {expected}")
    print(f"{owner}: {action['mnemonic']} -> {verdicts[0]}; "
          f"checked {len(arguments)} command arguments, exact inputs {', '.join(expected_inputs)}, "
          "no fallback, no --axiom and no declared axiom ledger", flush=True)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-head-lines-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_bytes().decode("utf-8") for name in (SCANNER, SPEC)}
        proofs = (work / THEOREMS).read_bytes().decode("utf-8")
        answers = (work / ANSWERS).read_bytes().decode("utf-8")

        def write(name, text):
            (work / name).write_bytes(text.encode("utf-8"))

        def restore():
            for name, text in originals.items():
                write(name, text)

        def function_body(name):
            """The text of one method of `Lines`, so that an anchor can't match in another."""
            parts = re.split(rf"(?m)^(    (?:pub\(super\) )?fn {name}\b.*\n)", originals[SCANNER])
            if len(parts) != 3:
                raise AssertionError(f"expected one function {name}")
            body, rest = parts[2].split("\n    }\n", 1)
            return parts[0] + parts[1], body + "\n", "    }\n" + rest

        try:
            write(SCANNER, replace_one(originals[SCANNER], *EQUIVALENT, SCANNER))
            if build(work).returncode != 0:
                raise AssertionError("equivalent scanner did not prove")
            print("equivalent scanner accepted", flush=True)
            restore()

            for function, old, new, description in CONTRACTS:
                before, body, after = function_body(function)
                write(SCANNER, before + replace_one(body, old, new, function) + after)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), function, contract_of(function, answers))
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for lemma, old, new, description in LIMITS:
                write(SCANNER, replace_one(originals[SCANNER], old, new, SCANNER))
                print(f"{lemma} ({description}): {old!r} -> {new!r}", flush=True)
                rejecting = require_lemma(build(work, negative=True), lemma, proofs)
                print(f"both production and test theorem reject it in {rejecting}: {description}", flush=True)
                restore()

            for lemma, code, specified, description in PAIRS:
                write(SCANNER, replace_one(originals[SCANNER], *code, SCANNER))
                write(SPEC, replace_one(originals[SPEC], *specified, SPEC))
                print(f"{lemma} ({description}): {code[0]!r} -> {code[1]!r}, and the specification alike",
                      flush=True)
                rejecting = require_lemma(build(work, negative=True), lemma, proofs)
                print(f"the contracts accept it; both production and test theorem reject it in {rejecting}: "
                      f"{description}", flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original scanner did not prove")
            print(f"restored original scanner accepted; rejected {len(CONTRACTS)} contract, {len(LIMITS)} limit "
                  f"and {len(PAIRS)} paired defects", flush=True)
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verdict-action", type=Path)
    parser.add_argument("--production-verdict-action", type=Path)
    args = parser.parse_args()
    if args.verdict_action is not None:
        check_verdict(args.verdict_action, *HARNESS)
    if args.production_verdict_action is not None:
        check_verdict(args.production_verdict_action, *PRODUCTION)
    if args.verdict_action is None and args.production_verdict_action is None:
        main()
