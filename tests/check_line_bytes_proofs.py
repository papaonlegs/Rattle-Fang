"""Hosted-only rejection controls for the request-line and field bytes.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
# Each checked module with its source, its specification and its proof file.
MODULES = {
    "edges": ("src/protocol/edges.rt", "specs/Edges.antt", "proofs/Edges.antt"),
    "line_bytes": ("src/protocol/line_bytes.rt", "specs/LineBytes.antt", "proofs/LineBytes.antt"),
}
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    ("edges", "ows", "byte == b'\\t'", "byte == b'\\r'", "carriage return is padding and tab is not"),
    ("edges", "trim_start", "while start < len &&", "while start + 1 < len &&",
     "last byte never trimmed from the start"),
    ("edges", "trim_end", "while end > 0 &&", "while end > 1 &&", "first byte never trimmed from the end"),
    ("edges", "trim_ows", "trim_end(trim_start(bytes))", "trim_start(bytes)", "padding stays at the end"),
    ("edges", "split_once", "bytes.split_at(index + 1).1", "bytes.split_at(index).1",
     "delimiter stays in the second part"),
    ("edges", "split_once", "while index < len {", "while index + 1 < len {", "delimiter in the last byte not found"),
    ("line_bytes", "token", "b'|' | b'~'", "b'|' | b'~' | b':'", "colon in a token"),
    ("line_bytes", "method_token", "if method.is_empty() { return false; }", "if method.is_empty() { return true; }",
     "empty method or field name"),
    ("line_bytes", "method_token", "if !token(byte)", "if byte != b' ' && !token(byte)",
     "space in a method or field name"),
    ("line_bytes", "routed_method", 'b"CONNECT"', 'b"Connect"', "CONNECT is routed"),
    ("line_bytes", "field_value", "byte > b'~'", "byte > 127", "delete character in a field value"),
    ("line_bytes", "literal", "b'/' | b'?'", "b'/' | b'?' | b'#'", "fragment in a target"),
    ("line_bytes", "target", "digits = 2;", "digits = 1;", "escape with one digit"),
    ("line_bytes", "target", "    digits == 0\n", "    digits <= 1\n", "target ends inside an escape"),
    ("line_bytes", "words", "if !target(raw)", "if raw.is_empty()", "target not checked"),
    ("line_bytes", "words", "return Some((method, raw, false));", "return None;", "valid HTTP/1.0 line refused"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only lemmas can reject it, and the named one must be among them
# in each theorem action.
PAIRS = (
    ("edges", "cut_rejoins",
     ("bytes.split_at(index + 1).1", "bytes.split_at(index).1"),
     ("(back ≡ drop (i + 1) bytes)", "(back ≡ drop i bytes)"),
     "delimiter stays in the second part"),
    ("edges", "trim_rejoins",
     ("trim_end(trim_start(bytes))", "trim_end(trim_end(bytes))"),
     ("× Leading bytes middle × Trailing middle kept", "× Trailing bytes middle × Trailing middle kept"),
     "end trimmed twice and the start never"),
    ("line_bytes", "scan_consumes_units",
     ("digits = 2;", "digits = 1;"),
     ("(scan 2 rest)", "(scan 1 rest)"),
     "escape with one digit"),
    ("line_bytes", "accepted_target",
     ("if first != b'/'", "if first != b'?'"),
     ("target (b ∷ rest) = cond (eqb b 47)", "target (b ∷ rest) = cond (eqb b 63)"),
     "target starts with a question mark"),
    ("line_bytes", "exact_version",
     ("return Some((method, raw, true));", "return Some((method, raw, false));"),
     ("(version_word true)) (Some true)", "(version_word true)) (Some false)"),
     "HTTP/1.1 reported as HTTP/1.0"),
)

# No constant of these modules stands as a number in a theorem, so there is
# no control for a changed limit.

# One rewrite of each module that changes nothing observable.
EQUIVALENT = {
    "edges": ("byte == b' ' || byte == b'\\t'", "byte == b'\\t' || byte == b' '"),
    "line_bytes": ("(byte < b' ' || byte > b'~')", "(byte > b'~' || byte < b' ')"),
}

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


def function_body(source, name):
    """The text of one free function, so that an anchor can't match in another."""
    parts = re.split(rf"(?m)^((?:pub\((?:super|crate)\) )?fn {name}\b.*\n)", source)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {name}")
    body, rest = parts[2].split("\n}\n", 1)
    return parts[0] + parts[1], body + "\n", "}\n" + rest


def enclosing(text, line):
    """The public lemma that holds a line of a proof file."""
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


def contract_of(module, function):
    """The contract of one function rejects. No answer is written for one, so no proof file may."""
    message = f"`protocol-{module}-{function}` has goals that its tactic doesn't prove"
    source = MODULES[module][0]

    def accepted(found, path, line):
        return found == message and path == source
    return accepted


def require_lemma(run, lemma, theorems, proofs):
    """Only lemmas of the proof file reject, and `lemma` is one of them in each theorem action."""
    def in_theorems(found, path, line):
        return path == theorems

    rejecting = set()
    for owner, errors in require_rejection(run, lemma, in_theorems).items():
        lemmas = {str(enclosing(proofs, int(line))) for _, _, line in errors}
        if lemma not in lemmas:
            raise AssertionError(f"{lemma} did not reject in {owner}: {sorted(lemmas)}")
        rejecting |= lemmas
    return ", ".join(sorted(rejecting))


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-line-bytes-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_bytes().decode("utf-8")
                     for source, spec, _ in MODULES.values() for name in (source, spec)}

        def write(name, text):
            (work / name).write_bytes(text.encode("utf-8"))

        def restore():
            for name, text in originals.items():
                write(name, text)

        try:
            for module, change in EQUIVALENT.items():
                source = MODULES[module][0]
                write(source, replace_one(originals[source], *change, source))
            if build(work).returncode != 0:
                raise AssertionError("equivalent modules did not prove")
            print(f"equivalent {' and '.join(EQUIVALENT)} accepted", flush=True)
            restore()

            for module, function, old, new, description in CONTRACTS:
                source = MODULES[module][0]
                before, body, after = function_body(originals[source], function)
                write(source, before + replace_one(body, old, new, function) + after)
                print(f"{module} {function} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), function, contract_of(module, function))
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for module, lemma, code, specified, description in PAIRS:
                source, spec, theorems = MODULES[module]
                write(source, replace_one(originals[source], *code, source))
                write(spec, replace_one(originals[spec], *specified, spec))
                print(f"{lemma} ({description}): {code[0]!r} -> {code[1]!r}, and the specification alike",
                      flush=True)
                proofs = (work / theorems).read_bytes().decode("utf-8")
                rejecting = require_lemma(build(work, negative=True), lemma, theorems, proofs)
                print(f"the contracts accept it; both production and test theorem reject it in {rejecting}: "
                      f"{description}", flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original modules did not prove")
            print(f"restored original modules accepted; rejected {len(CONTRACTS)} contract "
                  f"and {len(PAIRS)} paired defects", flush=True)
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
