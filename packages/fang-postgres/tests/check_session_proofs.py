"""Exercise the PostgreSQL session contracts in a temporary package."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]

# Each edit starts from pristine source. Only the first should build.
CASES = [
    ("protocol", None, "accepted && active && !stopped && timely", "timely && !stopped && active && accepted"),
    ("protocol", "commit_admitted", "accepted && active && !stopped && timely", "active && !stopped && timely"),
    ("protocol", "commit_admitted", "accepted && active && !stopped && timely", "accepted && !stopped && timely"),
    ("protocol", "commit_admitted", "accepted && active && !stopped && timely", "accepted && active && timely"),
    ("protocol", "commit_admitted", "accepted && active && !stopped && timely", "accepted && active && !stopped"),
    ("protocol", "needs_rollback", "matches!(status, TransactionStatus::InTransaction | TransactionStatus::Failed)",
        "matches!(status, TransactionStatus::InTransaction)"),
    ("accounting", None, "count > total - offset", "total - offset < count"),
    ("accounting", "validate", "timeout.is_zero() || ", ""),
    ("accounting", "remaining", "elapsed.as_nanos() >=", "elapsed.as_nanos() >"),
    ("accounting", "remaining", "Ok(timeout - elapsed)", "Ok(timeout)"),
    ("accounting", "advance", "return Err(Error::Io);", "return Ok(offset);"),
    ("accounting", "advance", "count > total - offset", "count > total"),
    ("accounting", "advance", "Ok(offset + count)", "Ok(count)"),
    ("accounting", "impl-Budget-startup", "bytes: MAX_FRAME_BYTES", "bytes: MAX_RESULT_BYTES"),
    ("accounting", "impl-Budget-query", "messages: QUERY_MESSAGES", "messages: QUERY_MESSAGES + 1"),
    ("accounting", "impl-Budget-begin", "self.messages -= 1;", "self.messages -= 0;"),
    ("accounting", "impl-Budget-body", "size > MAX_FRAME_BYTES - 4", "size > MAX_FRAME_BYTES - 3"),
    ("accounting", "impl-Budget-body", "self.bytes -= size + 5;", "self.bytes -= size + 4;"),
    ("accounting", "admit_row", "rows >= MAX_ROWS", "rows > MAX_ROWS"),
    ("connection", "impl-Deadline-frame", "budget.begin()?;", ""),
    ("connection", "impl-Session-T-query_until", "let request = request?;",
        "if request.is_err() { self.stream = None; }\n        let request = request?;"),
    ("protocol", "same_status", "(TransactionStatus::Failed, TransactionStatus::Failed)",
        "(TransactionStatus::Failed, TransactionStatus::Idle)"),
    ("protocol", "fatal", "if !message { return Err(Error::Protocol); }", ""),
    ("protocol", "fatal", "local.is_empty() || ", ""),
    ("protocol", "fatal", " || str::from_utf8(local).is_err()", ""),
    ("protocol", "fatal", "Some(v) => level(v),", "Some(_) => supplied,"),
    ("protocol", "fatal", "classify(supplied, effective)", "Err(Error::Protocol)"),
    ("protocol", "classify", "Severity::Ordinary | Severity::Other", "_"),
    ("protocol", "classify", "Severity::Ordinary | Severity::Other", "Severity::Ordinary"),
    ("protocol", "classify", "Severity::Panic) => Ok(true)", "Severity::Panic) => Ok(false)"),
    ("protocol", "level", 'b"NOTICE".as_slice()', 'b"NOTE".as_slice()'),
    ("protocol", "level", "return Severity::Fatal;", "return Severity::Ordinary;"),
    ("protocol", "ready", "!rest.is_empty()", "rest.len() > 1"),
    ("protocol", "ready", "Ok(TransactionStatus::Failed)", "Ok(TransactionStatus::Idle)"),
    ("protocol", "impl-Startup-receive", "b'Z' if self.authenticated", "b'Z'"),
    ("protocol", "impl-Startup-receive", "&& !self.key_seen &&", "&&"),
    ("protocol", "impl-Startup-accept", "AuthResponse::Complete if ok", "AuthResponse::Complete"),
    ("protocol", "authentication_ok", "if ok && body.len() != 4", "if ok && body.len() > 5"),
    ("protocol", "impl-Phase-next", "Self::Parse if tag == b'1'", "Self::Parse if tag == b'2'"),
    ("protocol", "impl-Phase-next", "Self::Rows if tag == b'D'", "Self::NoData if tag == b'D'"),
    ("protocol", "impl-Phase-next", "Ok(Self::Done(true))", "Ok(Self::Done(false))"),
    ("protocol", "impl-Phase-fail", "Self::Recover(_) => Err(Error::Protocol)", "Self::Recover(_) => Ok(Self::Recover(code))"),
    ("protocol", "impl-Phase-finish", "_ => return Err(Error::Protocol),", "_ => Ok(false),"),
    ("protocol", "impl-Phase-finish", "Self::Recover(code) => Err(code)", "Self::Recover(_) => Ok(false)"),
    ("protocol", "impl-Complete-restore", "*status = self.status;", "*status = TransactionStatus::Idle;"),
    # Strict command acknowledgement uses the existing checked phase and
    # restoration, with additional production guards at dispatch/publication.
    ("protocol", None, "size > 0 && size <= crate::MAX_COMMAND_TAG_BYTES",
        "size <= crate::MAX_COMMAND_TAG_BYTES && size > 0"),
    ("protocol", "command_response_tag", "tag != b'T' && tag != b'D' && tag != b'I'",
        "tag != b'D' && tag != b'I'"),
    ("protocol", "command_response_tag", "tag != b'T' && tag != b'D' && tag != b'I'",
        "tag != b'T' && tag != b'I'"),
    ("protocol", "command_response_tag", "tag != b'T' && tag != b'D' && tag != b'I'",
        "tag != b'T' && tag != b'D'"),
    ("protocol", "command_tag_size", "size > 0 && size <= crate::MAX_COMMAND_TAG_BYTES",
        "size <= crate::MAX_COMMAND_TAG_BYTES"),
    ("protocol", "command_tag_size", "size > 0 && size <= crate::MAX_COMMAND_TAG_BYTES",
        "size > 0 && size < crate::MAX_COMMAND_TAG_BYTES"),
    ("protocol", "same_command_tag", "actual == expected", "actual.len() == expected.len()"),
    ("protocol", "command_success_status", "!matches!(expected, TransactionStatus::Failed)", "true"),
    ("protocol", "command_ack", "!described_rows && same_status(actual, expected)", "same_status(actual, expected)"),
    ("protocol", "command_ack", "!described_rows && same_status(actual, expected)", "!described_rows"),
    ("connection", "impl-Session-T-require_command", "answer.columns.is_empty() && answer.rows.is_empty()",
        "answer.rows.is_empty()"),
    ("connection", "impl-Session-T-require_command",
        "&& crate::protocol::command_tag_size(answer.command.len())", ""),
    ("connection", "impl-Session-T-require_command",
        "&& crate::protocol::command_success_status(expected_status)\n                && crate::protocol::command_ack",
        "&& crate::protocol::command_ack"),
    ("connection", "impl-Session-T-require_command",
        "                return Ok(());\n            }\n        }\n        self.stream = None;\n        Err(Error::Protocol)\n    }",
        "                return Ok(());\n            }\n        }\n        Err(Error::Protocol)\n    }"),
    ("connection", "impl-Session-T-query_command_with_timeout",
        "Ok(CommandResult { command: answer.command, status: self.status })",
        "Ok(CommandResult { command: answer.command, status: TransactionStatus::Failed })"),
]


def check(work, module, method):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang_postgres"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if run.returncode == 0:
        if method is not None:
            raise SystemExit(f"Accepted the defect in {module}-{method}")
        print("Restored pristine session accepted" if module == "restored session" else "Equivalent guard accepted")
        return
    if method is not None and run.returncode == 1:
        # The library and its test build can report the same failed proof.
        # Every diagnostic must name the intended theorem and source file.
        expected = f"error: `{module}-{method}` has goals that its tactic doesn't prove"
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        matches = re.findall(
            "^" + re.escape(expected) + r"\n +--> src/" + re.escape(module) + r"\.rt:\d+:\d+$",
            run.stdout, re.MULTILINE,
        )
        failures = [line for line in run.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        if (matches and len(matches) == len(errors) and failures
                and all("error executing RattleTheorem command" in line for line in failures)):
            print(matches[0])
            return
    print(run.stdout)
    raise SystemExit("Unexpected build failure")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(PACKAGE / name, work / name)
        for name in ("src", "specs", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, work / name)
        for module, method, before, after in CASES:
            source = work / f"src/{module}.rt"
            original = source.read_text()
            if original.count(before) != 1:
                raise SystemExit(f"Expected one occurrence of {before!r} in {module}.rt")
            print(f"{module}-{method or 'control'}: {before!r} -> {after!r}", flush=True)
            source.write_text(original.replace(before, after))
            check(work, module, method)
            source.write_text(original)
        # Rebuild the pristine production source after all isolated edits.
        check(work, "restored session", None)


if __name__ == "__main__":
    main()
