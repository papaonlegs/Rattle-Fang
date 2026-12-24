"""Hosted-only rejection controls for the Host and transfer-coding values.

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
# Each checked module has a source file, a specification and a proof file.
SOURCES = {"host": "src/protocol/host.rt", "transfer": "src/protocol/transfer.rt"}
SPECS = {"host": "specs/Host.antt", "transfer": "specs/Transfer.antt"}
THEOREMS = {"host": "proofs/Host.antt", "transfer": "proofs/Transfer.antt"}
SHARED_SPEC = "specs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# A wrong decision in one function, with the specification unchanged. The
# contract of that function must reject it, and nothing else may fail.
CONTRACTS = (
    ("host", "name", "bytes.len() > 253", "bytes.len() > 254", "a name of 254 bytes"),
    ("host", "name", "count == 63", "count == 62", "a label of 63 bytes refused"),
    ("host", "name", "(byte != b'-' || count == 0)", "byte != b'-'", "a label starts with a hyphen"),
    ("host", "port", "    if bytes.is_empty() { return false; }\n", "", "an empty port"),
    ("host", "port", "value <= 65535", "value <= 65536", "port 65536"),
    ("host", "valid_host", "let text = trim_ows(value);", "let text = value;", "value not trimmed"),
    ("host", "valid_host", "name(domain) && port(number)", "name(domain) || port(number)",
     "a valid name excuses a bad port"),
    ("transfer", "advance", "if matched >= 7 { return 8; }", "if matched >= 7 { return 7; }",
     "a longer word counts as chunked"),
    ("transfer", "advance", "word[matched as usize] { return 8; }", "word[matched as usize] { return 0; }",
     "a suffix counts as chunked"),
    ("transfer", "separator", "return Some(Position::BeforeCoding);", "return Some(Position::AfterCoding);",
     "no coding needed after a comma"),
    ("transfer", "separator", "byte == b';'", "byte == b':'", "a colon starts a parameter"),
    ("transfer", "quoted", "if escaped { return Some(Position::Quoted); }",
     "if escaped { return Some(Position::AfterCoding); }", "an escaped byte closes the value"),
    ("transfer", "quoted", "byte == 127", "byte >= 127", "high bytes refused in a quoted value"),
    ("transfer", "step", "if matched != 7 {", "if matched != 6 {", "a separator after chunked"),
    ("transfer", "step", "Position::Escaped => return quoted(byte, true)",
     "Position::Escaped => return quoted(byte, false)", "backslash does not escape"),
    ("transfer", "ends_in_chunked", "else { return false; }", "else { return true; }", "a malformed list accepted"),
    ("transfer", "ends_in_chunked", "Position::CodingName(7) |", "Position::CodingName(6) |",
     "the word ends one letter early"),
    ("transfer", "transfer_coding", 'eq_ignore_ascii_case(b"chunked")', 'eq_ignore_ascii_case(b"chunk")',
     "another word selects chunked framing"),
    ("transfer", "transfer_coding", "Some(Coding::Unsupported)", "Some(Coding::Chunked)",
     "a coding list selects chunked framing"),
)

# The same mistake in the code and in the specification. The contracts agree
# with it, so only lemmas can reject it, and the named one must be among them
# in each theorem action. The specification of a port is in the shared file.
PAIRS = (
    ("host", "split_at_dot",
     ("            if !complete { return false; }\n", ""),
     (SPECS["host"], "(cond complete (labels 0 false rest) false)", "(labels 0 false rest)"),
     "empty labels and labels that end in a hyphen"),
    ("host", "label_bound",
     ("            count += 1;\n", "            if complete { count += 1; } else { count = 0; }\n"),
     (SPECS["host"], "(labels (count + 1) false rest) false)", "(labels 0 false rest) false)"),
     "a hyphen restarts the label length"),
    ("host", "exact_port",
     ("value <= 65535", "value <= 65536"),
     (SHARED_SPEC, "(leb (decimal 0 (b ∷ rest)) 65535)", "(leb (decimal 0 (b ∷ rest)) 65536)"),
     "port 65536"),
    ("transfer", "no_separator_after_chunked",
     ("if matched != 7 {", "if matched != 6 {"),
     (SPECS["transfer"], "(cond (eqb n 7) (after_chunked b)", "(cond (eqb n 6) (after_chunked b)"),
     "a separator after chunked"),
    ("transfer", "list_ends_in_chunked",
     ("Position::CodingName(7) | Position::AfterChunked)",
      "Position::CodingName(7) | Position::AfterChunked | Position::AfterCoding)"),
     (SPECS["transfer"], "finish Position.AfterChunked = true\n",
      "finish Position.AfterChunked = true\nfinish Position.AfterCoding = true\n"),
     "a list that ends in another coding"),
    ("transfer", "supported",
     ("Some(Coding::Unsupported)", "Some(Coding::Chunked)"),
     (SPECS["transfer"], "(Some Coding.Unsupported)", "(Some Coding.Chunked)"),
     "a coding list selects chunked framing"),
)

# One rewrite in each module that changes no result.
EQUIVALENT = (
    ("host", "bytes.len() > 253", "253 < bytes.len()"),
    ("transfer", "matched >= 7", "7 <= matched"),
)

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
    heads = list(re.finditer(r"^(abbrev pub |abbrev |pub )?([^\s:{]+) :", text, re.MULTILINE))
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


def contract_of(module, function):
    """The contract of one function of a module rejects."""
    message = f"`protocol-{module}-{function}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        return found == message and path == SOURCES[module]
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


def function_body(source, name):
    """The text of one function, so that an anchor can't match in another."""
    parts = re.split(rf"(?m)^((?:pub(?:\((?:crate|super)\))? )?fn {name}\b.*\n)", source)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {name}")
    body, rest = parts[2].split("\n}\n", 1)
    return parts[0] + parts[1], body + "\n", "}\n" + rest


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-host-transfer-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_bytes().decode("utf-8")
                     for name in (*SOURCES.values(), *SPECS.values(), SHARED_SPEC)}
        proofs = {module: (work / name).read_bytes().decode("utf-8") for module, name in THEOREMS.items()}

        def write(name, text):
            (work / name).write_bytes(text.encode("utf-8"))

        def restore():
            for name, text in originals.items():
                write(name, text)

        try:
            for module, old, new in EQUIVALENT:
                source = SOURCES[module]
                write(source, replace_one(originals[source], old, new, source))
                print(f"{module} (equivalent): {old!r} -> {new!r}", flush=True)
            if build(work).returncode != 0:
                raise AssertionError("equivalent modules did not prove")
            print("equivalent modules accepted", flush=True)
            restore()

            for module, function, old, new, description in CONTRACTS:
                source = SOURCES[module]
                before, body, after = function_body(originals[source], function)
                write(source, before + replace_one(body, old, new, function) + after)
                print(f"{module} {function} ({description}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), function, contract_of(module, function))
                print(f"both production and test theorem reject {module} {function} at its contract: {description}",
                      flush=True)
                restore()

            for module, lemma, code, (spec, *specified), description in PAIRS:
                source = SOURCES[module]
                write(source, replace_one(originals[source], *code, source))
                write(spec, replace_one(originals[spec], *specified, spec))
                print(f"{lemma} ({description}): {code[0]!r} -> {code[1]!r}, and the specification alike",
                      flush=True)
                rejecting = require_lemma(build(work, negative=True), lemma, THEOREMS[module], proofs[module])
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
