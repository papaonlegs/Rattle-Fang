"""Hosted compile-only controls for the external move-only preparation API.

A positive code build and restored control must succeed on the same
independent consumer module. Each isolated bad source must fail with its
named semantic diagnostic, actual source line and actual consumer code
action; a failure from the build environment is not evidence.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FILES = (".bazelversion", ".bazelrc", "MODULE.bazel", "BUILD.bazel", "main.rt")
PREFIX = "\nuse fang_password::{PreparedPassword, PasswordWait, PasswordCancellation};\n"
MOVED = "this value may have been moved"
BORROWED = "this is moved while it is borrowed"
CASES = (
    ("double_commit", "fn ownership_fixture(grant: PreparedPassword) { let _a=grant.commit(); let _b=grant.commit(); }\n", MOVED),
    ("borrow_commit", "fn ownership_fixture(mut grant: PreparedPassword) { let bytes=grant.password_mut(); let _a=grant.commit(); bytes[0]=1; }\n", BORROWED),
    ("post_move", "fn ownership_fixture(mut grant: PreparedPassword) { grant.cancel(); grant.password_mut()[0]=1; }\n", MOVED),
    ("clone_bound", "struct OwnershipClone<T: Clone>(T);\nfn ownership_fixture(_grant: &OwnershipClone<PreparedPassword>) {}\n",
     "has a bound of " ),
    ("double_into_wait", "fn ownership_fixture(ticket: PasswordTicket) { let _a=ticket.into_wait(); let _b=ticket.into_wait(); }\n", MOVED),
    ("double_wait", "fn ownership_fixture(waiter: PasswordWait) { let _a=waiter.wait(); let _b=waiter.wait(); }\n", MOVED),
    ("double_cancel", "fn ownership_fixture(cancel: PasswordCancellation) { cancel.cancel(); cancel.cancel(); }\n", MOVED),
    ("wait_clone_bound", "struct OwnershipClone<T: Clone>(T);\nfn ownership_fixture(_waiter: &OwnershipClone<PasswordWait>) {}\n",
     "has a bound of "),
    ("cancel_clone_bound", "struct OwnershipClone<T: Clone>(T);\nfn ownership_fixture(_cancel: &OwnershipClone<PasswordCancellation>) {}\n",
     "has a bound of "),
)
GOOD = ("fn ownership_fixture(mut grant: PreparedPassword) { { let bytes=grant.password_mut(); bytes[0]=1; } let _a=grant.commit(); }\n"
        "struct OwnershipClone<T: Clone>(T);\nfn ownership_clone_positive(_value: &OwnershipClone<u8>) {}\n"
        "fn ownership_wait_positive(ticket: PasswordTicket) { let (waiter, cancel)=ticket.into_wait(); cancel.cancel(); let _result=waiter.wait(); }\n")

def build(directory):
    command = [
        "bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode=isolated", "--sandbox_default_allow_network=false",
        "--color=no", "--curses=no", "--output_groups=code", "//:consumer.crate",
    ]
    completed = subprocess.run(command, cwd=directory, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, text=True, timeout=1200)
    # Only public synthetic fixtures. On failure expose the exact diagnostic
    # for compiler-version triage, never PHCs or runtime credential fixtures.
    print(completed.stdout, flush=True)
    return completed

def require_rejection(run, name, first_line, source, expected):
    def assert_true(ok):
        if not ok:
            raise AssertionError("not a scoped external ownership rejection: " + name)
    assert_true(run.returncode == 1)
    output = run.stdout
    # The exact pinned compiler move/live-borrow and generic type-bound
    # messages come from compiler/borrowck/tests/moves.stderr and
    # compiler/traits/tests/errors/type_bounds.stderr. No method/typo,
    # syntax/proof, unrelated crate or build infrastructure error counts.
    error_text = (
        "\x60consumer::OwnershipClone\x60 has a bound of \x60core::clone::Clone\x60, which doesn't hold here"
        if name in ("clone_bound", "wait_clone_bound", "cancel_clone_bound") else expected)
    diagnostic = re.compile(r"^error: " + re.escape(error_text)
                            + r"\n[ ]+--> main\.rt:([1-9]\d*):([1-9]\d*)$", re.MULTILINE)
    errors = list(re.finditer(r"^error: .*", output, re.MULTILINE))
    matches = list(diagnostic.finditer(output))
    assert_true(matches and [m.start() for m in matches] == [e.start() for e in errors]
                and all(first_line <= int(m.group(1)) < first_line + len(source.splitlines())
                        for m in matches))

    actions = list(re.finditer(r"^ERROR: .*", output, re.MULTILINE))
    recognized = {item.start() for item in [*errors, *actions]}
    assert_true(not any(item.start() not in recognized for item in
                        re.finditer(r"^[ \t]*error:", output, re.MULTILINE | re.IGNORECASE))
                and not re.search(r"^[ \t]*(?:fatal(?:\s+error\b|:)|panic(?:ked)?\b|internal (?:compiler )?error\b"
                                  r"|segmentation fault\b|killed\b|traceback \(most recent call last\):"
                                  r"|thread .+ panicked at\b|exception in thread\b)",
                                  output, re.MULTILINE | re.IGNORECASE))
    terminal = "ERROR: Build did NOT complete successfully"
    terminals = [e for e in actions if e.group() == terminal]
    assert_true(len(actions) >= 2 and len(terminals) == 1 and actions[-1] is terminals[0]
                and not output[terminals[0].end():].strip())
    pattern = re.compile(
        r"^ERROR: .*Running the (bodies|object|interface) step of //:consumer\.crate failed: "
        r"\(Exit 1\): rattle failed: error executing (RattleBodies|RattleObject|RattleInterface) command"
        r" \(from _library rule target //:consumer\.crate\)(?: .*)?$")
    mnemonic = {"bodies": "RattleBodies", "object": "RattleObject", "interface": "RattleInterface"}
    footer_pattern = r"^found\b.*\berrors?$"
    steps, attributed, attributed_footers = set(), [], []
    for i, header in enumerate(actions[:-1]):
        match = pattern.fullmatch(header.group())
        assert_true(match is not None and mnemonic[match.group(1)] == match.group(2)
                    and match.group(1) not in steps)
        steps.add(match.group(1))
        block = output[header.end():actions[i+1].start()]
        found = list(diagnostic.finditer(block))
        footers = list(re.finditer(footer_pattern, block, re.MULTILINE))
        assert_true(len(found) == 1 and len(footers) == 1 and footers[0].group() == "found 1 error"
                    and footers[0].start() >= found[-1].end())
        attributed.extend(header.end() + item.start() for item in found)
        attributed_footers.append(header.end() + footers[0].start())
    assert_true(attributed == [m.start() for m in matches] and len(steps) == len(matches)
                and attributed_footers == [m.start() for m in re.finditer(footer_pattern, output, re.MULTILINE)])


def diagnostic_controls():
    # Finite checker controls only, not evidence that the actual external
    # compiler rejected a case. Each malformed log has one isolated defect.
    terminal = "ERROR: Build did NOT complete successfully\n"
    source = "fn ownership_fixture(grant: PreparedPassword) { let _a=grant.commit(); let _b=grant.commit(); }\n"
    diag = "error: " + MOVED + "\n  --> main.rt:10:1\n"
    footer = "found 1 error\n"

    def action(step, body=diag, end=footer):
        word = {"bodies": "RattleBodies", "object": "RattleObject", "interface": "RattleInterface"}[step]
        return ("ERROR: /tmp/fixture/BUILD.bazel:3:15: Running the " + step +
                " step of //:consumer.crate failed: (Exit 1): rattle failed: error executing " + word +
                " command (from _library rule target //:consumer.crate) fixture-executable\n" + body + end)

    def completed(log, code=1):
        return subprocess.CompletedProcess(args=[], returncode=code, stdout=log)

    one = action("bodies")
    two = action("object")
    valid = one + terminal
    for good in (valid, one + two + terminal, two + one + terminal):
        require_rejection(completed(good), "double_commit", 10, source, MOVED)
    invalid = (
        (valid, 0), (valid, 2), (valid, 137),
        (valid.replace("(Exit 1)", "(Exit 2)", 1), 1),
        (valid.replace("//:consumer.crate", "//:other.crate", 1), 1),
        (valid.replace("RattleBodies", "RattleObject", 1), 1),
        (valid.replace("main.rt:10:1", "main.rt:9:1", 1), 1),
        (valid.replace(MOVED, "syntax error", 1), 1),
        (valid.replace("error:", "  error:", 1), 1),
        (valid.replace("error:", "Error:", 1), 1),
        (valid.replace(footer, "found 2 errors\n", 1), 1),
        (action("bodies", diag + diag, "found 2 errors\n") + terminal, 1),
        (action("bodies", footer + diag, "") + terminal, 1),
        (one + one + terminal, 1),
        (diag + valid, 1),
        (footer + valid, 1),
        (valid + footer, 1),
        (valid + "INFO: trailing output\n", 1),
        (one + terminal + terminal, 1),
        (one + "FATAL: compiler signal\n" + terminal, 1),
        (one + "thread compiler panicked at bad state\n" + terminal, 1),
        (one + "internal compiler error\n" + terminal, 1),
    )
    for out, code in invalid:
        try:
            require_rejection(completed(out, code), "double_commit", 10, source, MOVED)
        except AssertionError:
            continue
        raise AssertionError("malformed external ownership diagnostic accepted")
    clone = "error: \x60consumer::OwnershipClone\x60 has a bound of \x60core::clone::Clone\x60, which doesn't hold here\n  --> main.rt:10:1\n"
    for clone_case in ("clone_bound", "wait_clone_bound", "cancel_clone_bound"):
        require_rejection(completed(action("interface", clone) + terminal),
                          clone_case, 10, source, "")
    bad_clone = clone.replace("core::clone::Clone", "other::Clone")
    try:
        require_rejection(completed(action("interface", bad_clone) + terminal),
                          "clone_bound", 10, source, "")
    except AssertionError:
        pass
    else:
        raise AssertionError("unrelated clone bound accepted")
    print("23 finite external ownership diagnostic controls rejected", flush=True)


def main():
    diagnostic_controls()
    source_dir = ROOT / "consumer"
    pristine = (source_dir / "main.rt").read_text(encoding="utf-8")
    # Keep identical relative local_path_override resolution. Only the
    # temporary consumer module is changed; real provider/core files and
    # the original source checkout remain untouched.
    with tempfile.TemporaryDirectory(prefix="ownership-ci-", dir=ROOT) as temp:
        directory = Path(temp)
        for name in FILES:
            path = source_dir / name
            if path.exists():
                shutil.copyfile(path, directory / name)
        target = directory / "main.rt"
        base = pristine.rstrip("\n") + "\n" + PREFIX
        target.write_text(base + GOOD, encoding="utf-8")
        assert build(directory).returncode == 0, "external ownership positive did not compile"
        for name, source, expected in CASES:
            target.write_text(base + source, encoding="utf-8")
            require_rejection(build(directory), name, len(base.splitlines()) + 1, source, expected)
        target.write_text(base + GOOD, encoding="utf-8")
        assert build(directory).returncode == 0, "restored external ownership control did not compile"
    assert (source_dir / "main.rt").read_text(encoding="utf-8") == pristine
    print("Nine external move-only compiler controls rejected, positive and restored code builds passed")

if __name__ == "__main__":
    main()
