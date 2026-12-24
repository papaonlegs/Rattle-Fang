"""Hosted-only rejection controls for the request-head reader.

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
READER = "src/protocol/head.rt"
SPEC = "specs/Head.antt"
# The first file follows the calls of a whole head, the second shows that each
# call has one result. A wrong specification can fail in both.
THEOREMS = ("proofs/Head.antt", "proofs/Determined.antt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    ("is_get", 'b"GET"', 'b"get"', "GET in lower case"),
    ("is_head", 'b"HEAD"', 'b"head"', "HEAD in lower case"),
    ("impl-Head-new", "allow_upgrade: false", "allow_upgrade: true", "upgrades allowed from the start"),
    ("impl-Head-enable_upgrade", "self.allow_upgrade = true;", "self.allow_upgrade = false;",
     "upgrades stay refused"),
    ("impl-Head-head_only", "is_head(&start.method)", "is_get(&start.method)", "GET answered as HEAD"),
    ("impl-Head-head_only", "None => false", "None => true", "HEAD before the request line"),
    ("impl-Head-begin", "if !self.routed && !is_get(method)", "if self.routed && !is_get(method)",
     "the method rule applied to routed heads"),
    ("impl-Head-begin", "else {\n            self.lines.stop();\n", "else {\n",
     "a malformed request line leaves the head open"),
    ("impl-Head-begin", "target: target.to_vec(), http11 }", "target: target.to_vec(), http11: true }",
     "HTTP/1.0 stored as HTTP/1.1"),
    ("impl-Head-field", "self.routed, http11, self.allow_upgrade", "self.routed, !http11, self.allow_upgrade",
     "a field line read under the other version"),
    ("impl-Head-field", "        self.lines.stop();\n        Outcome::Reject(self.head_only())\n",
     "        Outcome::Reject(self.head_only())\n", "a refused field line leaves the head open"),
    ("impl-Head-finish", "        self.lines.stop();\n", "", "a decided head takes more bytes"),
    ("impl-Head-finish", "Verdict::Unsupported => Outcome::Unsupported(head)",
     "Verdict::Unsupported => Outcome::Complete(false)", "an unsupported coding list completes the head"),
    ("impl-Head-run", "        self.lines.run(&mut self.line, bytes)\n",
     "        self.lines.run(&mut self.line, bytes);\n        bytes.len()\n", "bytes not taken are counted"),
    ("impl-Head-advance", "Step::Field => self.field(),", "Step::Field => Outcome::More,",
     "a field line not read"),
    ("impl-Head-advance", "                self.lines.stop();\n", "", "a refused byte leaves the head open"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only lemmas can reject it, and the named one must be among them
# in each theorem action.
PAIRS = (
    ("fields_follow",
     ("finish(start.http11, is_get(&start.method))", "finish(start.http11, true)"),
     ("(finish s.http11 (is_get s.method) fields)", "(finish s.http11 true fields)"),
     "every method decided as GET"),
    ("valid_head_completes",
     ("method: method.to_vec(), target: target.to_vec()", "method: target.to_vec(), target: method.to_vec()"),
     ("method = method; target = target; http11 = http11 })", "method = target; target = method; http11 = http11 })"),
     "method and target stored in each other's place"),
    ("run_is_its_calls",
     ("        self.lines.run(&mut self.line, bytes)\n",
      "        let mut other = Vec::new();\n        self.lines.run(&mut other, bytes)\n"),
     ("line = buffer_after r.lines r.line run }", "line = r.line }"),
     "bytes taken at once are missing from the line"),
    ("push_is_determined",
     ("                self.lines.stop();\n                Outcome::Reject(self.head_only())",
      "                self.lines.stop();\n                Outcome::Reject(false)"),
     ("Act _ _ Line.Reject r after out = (after ≡ closed r) × (out ≡ Outcome.Reject (head_only r.start))",
      "Act _ _ Line.Reject r after out = (after ≡ closed r) × "
      "((out ≡ Outcome.Reject true) ⊎ (out ≡ Outcome.Reject false))"),
     "either answer to a refused byte"),
    ("push_is_determined",
     ("return Outcome::Reject(false);\n            }\n        };\n        if self.fields.accept",
      "return Outcome::Reject(true);\n            }\n        };\n        if self.fields.accept"),
     ("FieldAfter _ _ None r after out = (after ≡ closed r) × (out ≡ Outcome.Reject false)",
      "FieldAfter _ _ None r after out = (after ≡ closed r) × "
      "((out ≡ Outcome.Reject true) ⊎ (out ≡ Outcome.Reject false))"),
     "either answer to a field line without a request line"),
)

EQUIVALENT = ("!self.routed && !is_get(method)", "!is_get(method) && !self.routed")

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
    """The public theorem that holds a line of a proof file.

    A private lemma is a step of the public theorem that follows it, so a
    rejection there counts for that theorem. A definition counts for itself.
    """
    heads = list(re.finditer(r"^(abbrev pub |abbrev |pub )?([^\s:{]+)(?: \{[^}]*\})? :", text, re.MULTILINE))
    held = [index for index, head in enumerate(heads) if text.count("\n", 0, head.start()) < line]
    if not held:
        return None
    head = heads[held[-1]]
    if (head[1] or "").startswith("abbrev"):
        return head[2]
    return next((later[2] for later in heads[held[-1]:] if later[1] == "pub "), None)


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


def contract_of(function):
    """The contract of one function of the reader rejects."""
    message = f"`protocol-head-{function}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        return found == message and path == READER
    return accepted


def in_theorems(found, path, line):
    return path in THEOREMS


def require_lemma(run, lemma, proofs):
    """Only lemmas of the proof files reject, and `lemma` is one of them in each theorem action."""
    rejecting = set()
    for owner, errors in require_rejection(run, lemma, in_theorems).items():
        lemmas = {str(enclosing(proofs[path], int(line))) for _, path, line in errors}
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


def function_body(source, function):
    """The text of one function or method, so that an anchor can't match in another."""
    name = function.rsplit("-", 1)[-1]
    indent = "    " if function.startswith("impl-") else ""
    parts = re.split(rf"(?m)^({indent}(?:pub\((?:crate|super)\) )?fn {name}\b.*\n)", source)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {name}")
    body, rest = parts[2].split(f"\n{indent}}}\n", 1)
    return parts[0] + parts[1], body + "\n", f"{indent}}}\n" + rest


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-head-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_bytes().decode("utf-8") for name in (READER, SPEC)}
        proofs = {name: (work / name).read_bytes().decode("utf-8") for name in THEOREMS}

        def write(name, text):
            (work / name).write_bytes(text.encode("utf-8"))

        def restore():
            for name, text in originals.items():
                write(name, text)

        try:
            write(READER, replace_one(originals[READER], *EQUIVALENT, READER))
            if build(work).returncode != 0:
                raise AssertionError("equivalent reader did not prove")
            print("equivalent reader accepted", flush=True)
            restore()

            for function, old, new, description in CONTRACTS:
                before, body, after = function_body(originals[READER], function)
                write(READER, before + replace_one(body, old, new, function) + after)
                print(f"{function} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), function, contract_of(function))
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for lemma, code, specified, description in PAIRS:
                write(READER, replace_one(originals[READER], *code, READER))
                write(SPEC, replace_one(originals[SPEC], *specified, SPEC))
                print(f"{lemma} ({description}): {code[0]!r} -> {code[1]!r}, and the specification alike",
                      flush=True)
                rejecting = require_lemma(build(work, negative=True), lemma, proofs)
                print(f"the contracts accept it; both production and test theorem reject it in {rejecting}: "
                      f"{description}", flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original reader did not prove")
            print(f"restored original reader accepted; rejected {len(CONTRACTS)} contract "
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
