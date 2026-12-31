"""Hosted-only rejection controls for the HTTP/1 chunk decoder.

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
DECODER = "src/protocol/chunks.rt"
DIGITS = "src/chunk_size.rt"
PAYLOAD = "src/protocol/chunk_data.rt"
SPEC = "specs/Chunks.antt"
THEOREMS = ("proofs/Chunks.antt", "proofs/ChunkBodies.antt", "proofs/ChunkRuns.antt")
ANSWERS = "proofs/Lib.antt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# The broad check: wrong production decisions, with the specification unchanged. The contract of the named function
# must reject each one in the checker's quick trial.
CASES = [
    (DIGITS, "hex", "b'A'..=b'F'", "b'A'..=b'G'"),
    (DIGITS, "hex", "byte - b'A' + 10", "byte - b'A' + 11"),
    # A size that is exactly the payload still allowed is refused.
    (DIGITS, "step", "if next > left as u128", "if next >= left as u128"),
    (DIGITS, "step", "if digit > 15 { return None; }", "if digit > 16 { return None; }"),

    (DECODER, "quoted", " || byte == 127", ""),
    (DECODER, "quoted", r"byte != b'\t' && ", ""),
    (DECODER, "quoted", "if escaped { return Some(Place::Quoted); }", ""),
    (DECODER, "quoted", r"byte == b'\\'", "byte == b'/'"),
    (DECODER, "step", "matches!(place, Place::Escaped)", "false"),
    (DECODER, "step", "if matches!(place, Place::Start | Place::BeforeName | Place::BeforeValue) { return None; }", ""),
    # An extension without the value that its equals sign announces.
    (DECODER, "step", "Place::Start | Place::BeforeName | Place::BeforeValue", "Place::Start | Place::BeforeName"),
    (DECODER, "step", "Place::Name | Place::AfterName) { return Some(Place::BeforeValue); }",
        "Place::Name) { return Some(Place::BeforeValue); }"),
    (DECODER, "step", "if matches!(place, Place::Start) { return None; }", ""),
    (DECODER, "step", "if matches!(place, Place::Name | Place::AfterName) { return Some(Place::AfterName); }", ""),
    (DECODER, "step", "return Some(Place::Gap);", "return Some(Place::Digits);"),
    (DECODER, "step", "if hex(byte).is_some()", "if token(byte)"),
    (DECODER, "step", "matches!(place, Place::BeforeValue) { return", "matches!(place, Place::BeforeValue | Place::Value) { return"),
    (DECODER, "step", "if !token(byte) { return None; }", ""),
    (DECODER, "step", "Place::BeforeName | Place::Name)", "Place::BeforeName | Place::AfterName | Place::Name)"),
    (DECODER, "continues", "token(byte)", "true"),
    (DECODER, "continues", "byte != b'\"' && ", ""),
    (DECODER, "size_digit", "Place::Digits)", "Place::Digits | Place::Gap)"),
    (DECODER, "grown", "return None;", "return Some(0);"),
    (DECODER, "read_line", "continues(place, byte)", "matches!(place, Place::Name | Place::Value)"),
    (DECODER, "read_line", "size = grown(size, digit, left);", ""),
    # The size is refused before the rest of the line is checked.
    (DECODER, "read_line", "size = grown(size, digit, left);",
        "size = grown(size, digit, left); if size.is_none() { return Err(ChunkError::TooLarge); }"),
    (DECODER, "read_line", "Place::Digits | Place::Name", "Place::Digits | Place::Gap | Place::Name"),
    (DECODER, "read_line", "Place::Value | Place::Closed", "Place::Value | Place::Quoted | Place::Closed"),
    (DECODER, "read_line", "None => Err(ChunkError::TooLarge)", "None => Err(ChunkError::Malformed)"),

    (DECODER, "new", "body_limit / BYTES_PER_OVERHEAD", "body_limit / 8"),
    (DECODER, "new", "scaled > CHUNK_OVERHEAD_LIMIT", "scaled < CHUNK_OVERHEAD_LIMIT"),
    (DECODER, "push", "ChunkState::DataCr } else", "ChunkState::Size } else"),
    (DECODER, "push", "self.overhead >= self.overhead_limit", "self.overhead > self.overhead_limit"),
    (DECODER, "push", "self.overhead_limit { return Err(ChunkError::TooLarge); }",
        "self.overhead_limit { return Err(ChunkError::Malformed); }"),
    (DECODER, "push", "self.overhead += 1;", ""),
    (DECODER, "push", ">= CHUNK_LINE_LIMIT", "> CHUNK_LINE_LIMIT"),
    (DECODER, "push", "CHUNK_LINE_LIMIT { return Err(ChunkError::TooLarge); }",
        "CHUNK_LINE_LIMIT { return Err(ChunkError::Malformed); }"),
    (DECODER, "push", r"self.line[len - 1] == b'\r'", r"self.line[len - 1] == b'\n'"),
    (DECODER, "push", "if returned { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", "if !returned { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", "let _ = self.line.pop();", ""),
    (DECODER, "push", "let used = body.len();", "let used = 0;"),
    (DECODER, "push", "self.line.clear();", ""),
    (DECODER, "push", "if size == 0 { ChunkState::FinalCr } else { ChunkState::Data(size) }", "ChunkState::Data(size)"),
    (DECODER, "push", "{ Ok(false) } else { Err(ChunkError::Malformed) }", "{ Ok(false) } else { Ok(false) }"),
    (DECODER, "push", r"if byte != b'\r' { return Err(ChunkError::Malformed); }", ""),
    (DECODER, "push", r"if byte == b'\n' { Ok(true) }", "if byte != 0 { Ok(true) }"),
    (DECODER, "push", "Ok(true)", "Ok(false)"),

    # A run of payload: longer than what the caller allows, not counted, or without the line ending after it.
    (PAYLOAD, "take_payload", "left.min(available)", "left"),
    (PAYLOAD, "take_payload", "ChunkState::Data(left - count)", "ChunkState::Data(left)"),
    (PAYLOAD, "take_payload", "{ ChunkState::DataCr }", "{ ChunkState::DataLf }"),
]

# Some of the wrong decisions above, each in a full build of its own. Both theorem actions must reject it at the
# contract of the named function, and nothing else may fail.
NAMED = (
    ("size that exactly fits the payload still allowed is refused",
        (DIGITS, "step", "if next > left as u128", "if next >= left as u128")),
    ("one framing byte over the budget",
        (DECODER, "push", "self.overhead >= self.overhead_limit", "self.overhead > self.overhead_limit")),
    ("one byte over the chunk line limit", (DECODER, "push", ">= CHUNK_LINE_LIMIT", "> CHUNK_LINE_LIMIT")),
    ("size refused before the rest of its line is checked",
        (DECODER, "read_line", "size = grown(size, digit, left);",
            "size = grown(size, digit, left); if size.is_none() { return Err(ChunkError::TooLarge); }")),
    ("size over the limit called malformed",
        (DECODER, "read_line", "None => Err(ChunkError::TooLarge)", "None => Err(ChunkError::Malformed)")),
    ("zero-size chunk does not end the data",
        (DECODER, "push", "if size == 0 { ChunkState::FinalCr } else { ChunkState::Data(size) }",
            "ChunkState::Data(size)")),
    ("any byte taken as the final carriage return",
        (DECODER, "push", r"if byte != b'\r' { return Err(ChunkError::Malformed); }", "")),
    ("almost any byte taken as the final line feed",
        (DECODER, "push", r"if byte == b'\n' { Ok(true) }", "if byte != 0 { Ok(true) }")),
    ("body not complete at its final line feed", (DECODER, "push", "Ok(true)", "Ok(false)")),
    ("no line ending asked for after the data",
        (DECODER, "push", "ChunkState::DataCr } else", "ChunkState::Size } else")),
    ("wrong value of an upper-case digit", (DIGITS, "hex", "byte - b'A' + 10", "byte - b'A' + 11")),
    ("run of payload longer than the caller allows", (PAYLOAD, "take_payload", "left.min(available)", "left")),
)

# The same mistake in the code and in the specification. The contracts agree with it, so only the named lemma can
# reject it, and the named theorem needs that lemma. Each one is a full build of its own. A change of `take_payload`
# includes its older contract, which stands in the code.
SHARED_CASES = [
    ("only_a_correct_body_is_decoded", "line_taken",
        [(DECODER, "push", ">= CHUNK_LINE_LIMIT", "> CHUNK_LINE_LIMIT")],
        ("cond (leb line_limit (length c.line))", "cond (ltb line_limit (length c.line))")),
    ("framing_is_within_its_budget", "counted_at",
        [(DECODER, "push", "self.overhead += 1;", "")],
        ("record c { overhead = c.overhead + 1 }", "c")),
    ("only_a_correct_body_is_decoded", "final_return_told",
        [(DECODER, "push", r"if byte != b'\r' { return Err(ChunkError::Malformed); }", "")],
        ("cond (eqb b 13) (onward c State.FinalLf) (Err Error.Malformed)", "onward c State.FinalLf")),
    ("a_correct_body_is_decoded", "data_stored",
        [(DECODER, "push", "ChunkState::DataCr } else", "ChunkState::Size } else")],
        ("(cond (eqb n 1) State.DataCr", "(cond (eqb n 1) State.Size")),
    ("runs_give_what_bytes_give", "one_byte",
        [(PAYLOAD, "take_payload", "if count == left { ChunkState::DataCr } else { ChunkState::Data(left - count) }",
            "ChunkState::Data(left - count)"),
         (PAYLOAD, "take_payload", "(cond (eqb result left) types.DataCr (types.protocol-ChunkState.Data (left - result)))",
            "(types.protocol-ChunkState.Data (left - result))")],
        ("cond (eqb count n) State.DataCr (State.Data (n - count))", "State.Data (n - count)")),
]

EQUIVALENT = (DECODER, "read_line", "if continues(place, byte) { continue; }", "")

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


def trial(directory):
    """The checker's quick run over the decoder alone. An error there is also one in the full build, but only
    the full build accepts code."""
    return subprocess.run(
        ["bazel", "run", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
         "//:fang.dev", "--", "--only", "protocol-chunks", "--only", "protocol-chunk_data", "--only", "chunk_size-hex", "--only", "chunk_size-step"],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800,
    )


def replace_one(source, old, new, where):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {where}")
    return source.replace(old, new, 1)


def change(work, source, function, old, new):
    """Replace text within one function, so that an anchor can't match in another."""
    path = work / source
    text = path.read_bytes().decode("utf-8")
    parts = re.split(rf"(?m)^((?: {{4}})?(?:pub(?:\(\w+\))? )?fn {function}\b.*\n)", text)
    if len(parts) != 3:
        raise AssertionError(f"expected one function {function} in {source}")
    end = "\n    }\n" if parts[1].startswith(" ") else "\n}\n"
    body, rest = parts[2].split(end, 1)
    changed = parts[0] + parts[1] + replace_one(body, old, new, function) + end + rest
    path.write_bytes(changed.encode("utf-8"))
    print(f"{function}: {old!r} -> {new!r}", flush=True)


def rounds():
    """The cases, with at most one for each function in a round. A function is checked against the contracts of
    those that it calls and not against their code, so mistakes in different functions don't hide each other."""
    waiting = {}
    for case in CASES:
        waiting.setdefault(case[1], []).append(case)
    for number in range(max(map(len, waiting.values()))):
        yield [cases[number] for cases in waiting.values() if number < len(cases)]


def enclosing(text, line):
    """The lemma or answer that holds a line of a proof file."""
    heads = re.findall(r"^(?:abbrev )?(?:pub )?([^\s:{]+)(?: \{\w+\})? :(?=\s|$)",
                       "\n".join(text.splitlines()[:line]), re.MULTILINE)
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


def goal(source, function):
    """The checker's name for the contract of a function. `new`, `push` and `take_payload` are methods of `Chunks`."""
    if source == PAYLOAD:
        return f"protocol-chunk_data-impl-Chunks-{function}"
    if source == DIGITS:
        return f"chunk_size-{function}"
    return f"protocol-chunks-impl-Chunks-{function}" if function in ("new", "push") else f"protocol-chunks-{function}"


def contract_of(source, function, answers):
    """The contract of one function rejects, or a step of an answer written for that contract."""
    name = goal(source, function)
    message = f"`{name}` has goals that its tactic doesn't prove"

    def accepted(found, path, line):
        if path == ANSWERS:
            return (enclosing(answers, line) or "").startswith(name + "-")
        return found == message and path == source
    return accepted


def refused(run, contracts):
    """Whether each of these contracts refused the code in the quick trial, and nothing else did."""
    errors = [(message, path, int(line)) for message, path, line in ERROR.findall(run.stdout)]
    return (run.returncode != 0 and len(errors) == len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            and all(any(accepted(*error) for accepted in contracts) for error in errors)
            and all(any(accepted(*error) for error in errors) for accepted in contracts))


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


def main():
    missing = [description for description, case in NAMED if case not in CASES]
    if missing:
        raise AssertionError(f"named controls that the broad check does not have: {missing}")
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-chunks-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")

        def read(name):
            return (work / name).read_bytes().decode("utf-8")

        originals = {name: read(name) for name in (DECODER, DIGITS, PAYLOAD, SPEC)}
        proofs = {name: read(name) for name in THEOREMS}
        answers = read(ANSWERS)

        def restore():
            for name, text in originals.items():
                (work / name).write_bytes(text.encode("utf-8"))

        try:
            run = trial(work)
            if run.returncode != 0:
                print(run.stdout, flush=True)
                raise AssertionError("the quick trial rejects the unchanged decoder")
            for cases in rounds():
                for case in cases:
                    change(work, *case)
                functions = ", ".join(case[1] for case in cases)
                run = trial(work)
                if not refused(run, [contract_of(source, function, answers) for source, function, _, _ in cases]):
                    print(run.stdout, flush=True)
                    raise AssertionError(f"not rejected by exactly the contracts of {functions}")
                print(f"quick trial: each contract rejects its own mistake: {functions}", flush=True)
                restore()

            change(work, *EQUIVALENT)
            if build(work).returncode != 0:
                raise AssertionError("equivalent decoder did not prove")
            print("equivalent decoder accepted", flush=True)
            restore()

            for description, (source, function, old, new) in NAMED:
                print(f"full build: {description}", flush=True)
                change(work, source, function, old, new)
                require_rejection(build(work, negative=True), description, contract_of(source, function, answers))
                print(f"both production and test theorem reject {function} at its contract: {description}",
                      flush=True)
                restore()

            for theorem, lemma, code, specified in SHARED_CASES:
                print(f"full build: {lemma}, with the specification changed alike", flush=True)
                for edit in code:
                    change(work, *edit)
                (work / SPEC).write_bytes(replace_one(originals[SPEC], *specified, SPEC).encode("utf-8"))
                rejecting = require_lemma(build(work, negative=True), lemma, proofs)
                print(f"the contracts accept it; both production and test theorem reject it in {rejecting}: "
                      f"{theorem} needs {lemma}", flush=True)
                restore()

            if build(work).returncode != 0:
                raise AssertionError("restored original decoder did not prove")
            print(f"restored original decoder accepted; rejected {len(CASES)} defects in the quick trial, and "
                  f"{len(NAMED)} named and {len(SHARED_CASES)} shared defects in the full build", flush=True)
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
