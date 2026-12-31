"""Hosted-only exact production proof and external lease ownership negatives."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
PINNED = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
RATTLE = os.environ["RATTLE_WORKSPACE"]
OPTIONS = ["--color=no", "--curses=no", "--sandbox_default_allow_network=false",
           "--override_module=rattle=" + RATTLE]
THEOREM = "error: `connection-impl-Session-T-finish_leased_command` has goals that its tactic doesn't prove"
GUARD = "if commit && !succeeded {\n            self.stream = None;\n        }"

# Missing retirement, retirement of a successful COMMIT, and retirement of an
# unrelated command are distinct contract violations in the actual method.
PROOFS = [
    (False, "if !succeeded && commit {\n            self.stream = None;\n        }"),
    (True, "if commit && !succeeded {\n            return;\n        }"),
    (True, "if commit {\n            self.stream = None;\n        }"),
    (True, "if !succeeded {\n            self.stream = None;\n        }"),
]

MOVED = "this value may have been moved"
BORROWED_MOVE = "this is moved while it is borrowed"
MUTABLE_ALIAS = "this is mutably borrowed while it is already borrowed"
LIFETIME = "a borrowed value doesn't live long enough"
# This external named-field lookup takes the pinned NoSuchField path,
# not the type checker's separate PrivateField pattern diagnostic.
PRIVATE = "`SessionLease<LoopbackTransport>` has no visible field `connection`"

SETTLED = """    let mut lease = pool.checkout(TIMEOUT)?;
    let stop = std::sync::atomic::AtomicBool::new(false);
    let report = lease.settle_transaction(fang_postgres::TransactionMode::ReadCommittedReadOnly, TIMEOUT, &stop, |tx| {
        assert_eq!(tx.select("SELECT 8", &[])?.rows.len(), 1);
        Ok(fang_postgres::Settlement::<i32, ()>::Commit(8))
    });
"""

# Exact compiler diagnostic strings are taken from the pinned borrowck and
# typeck message implementations, and the actual external named-field
# witness. No syntax/parser/"some error" acceptance.
# The same external consumer and actual production package are built each time.
OWNERSHIP = [
    ("equivalent", None, """    let mut lease = pool.checkout(TIMEOUT)?;
    let result = {
        let scoped = &mut lease;
        read(scoped)?
    };
    lease.release()?;
    assert_eq!(result.rows, vec![vec![Field::I32(8)]]);"""),
    ("private-session", PRIVATE, """    let mut lease = pool.checkout(TIMEOUT)?;
    let _private = &mut lease.connection;"""),
    ("move-not-copy", MOVED, """    let lease = pool.checkout(TIMEOUT)?;
    let other = lease;
    lease.release()?;
    other.release()?;"""),
    ("double-release", MOVED, """    let lease = pool.checkout(TIMEOUT)?;
    lease.release()?;
    lease.release()?;"""),
    ("use-after-release", MOVED, """    let mut lease = pool.checkout(TIMEOUT)?;
    lease.release()?;
    let _result = read(&mut lease)?;"""),
    ("release-while-borrowed", BORROWED_MOVE, """    let mut lease = pool.checkout(TIMEOUT)?;
    let scoped = &mut lease;
    lease.release()?;
    let _result = read(scoped)?;"""),
    ("alias-two-operations", MUTABLE_ALIAS, """    let mut lease = pool.checkout(TIMEOUT)?;
    let first = &mut lease;
    let second = &mut lease;
    let _one = read(first)?;
    let _two = read(second)?;"""),
    ("escape-scope", LIFETIME, """    let scoped;
    {
        let mut lease = pool.checkout(TIMEOUT)?;
        scoped = &mut lease;
    }
    let _result = read(scoped)?;"""),
    ("escape-callback", LIFETIME, """    let mut callback;
    {
        let mut lease = pool.checkout(TIMEOUT)?;
        callback = || read(&mut lease);
    }
    let _result = callback()?;"""),
    ("settled-equivalent", None, SETTLED + """    assert_eq!(report.outcome, fang_postgres::TransactionOutcome::Committed(8));
    report.cleanup?;
    lease = pool.checkout(TIMEOUT)?;
    let _result = read(&mut lease)?;"""),
    # A settlement consumes the lease, whether it returned or retired the slot.
    ("use-after-settlement", MOVED, SETTLED + """    report.cleanup?;
    let _result = read(&mut lease)?;"""),
]


def run(work, target, negative=False):
    # Both real production and crate-with-tests actions must finish a
    # semantic negative. A first failure cannot hide the other owner.
    flags = ["--keep_going"] if negative else []
    return subprocess.run(["bazel", "build", *flags, *OPTIONS, target], cwd=work,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1200)


def errors(output):
    return re.findall(r"^error: (.+)$\n +--> (.+?):(\d+):(\d+)$",
                      output, re.MULTILINE)


def fail(text, output):
    print(output, flush=True)
    raise SystemExit(text)


def proof(work, must_reject):
    run_result = run(work, "//:fang_postgres", negative=must_reject)
    if not must_reject and run_result.returncode == 0:
        print("Equivalent or restored production contract accepted", flush=True)
        return {"result": "accepted"}
    if must_reject and run_result.returncode == 1:
        output = run_result.stdout
        diagnostic = "^" + re.escape(THEOREM) + r"\n[ ]+--> src/connection\.rt:\d+:\d+$"
        all_errors = re.findall(r"^error: .+$", output, re.MULTILINE)
        matches = re.findall(diagnostic, output, re.MULTILINE)
        action_errors = list(re.finditer(r"^ERROR: .*", output, re.MULTILINE))
        owners = {}
        for index, error in enumerate(action_errors):
            if error.group() == "ERROR: Build did NOT complete successfully":
                continue
            owner = re.search(
                r"Checking the theorem of (//:fang_postgres(?:\.tests)?) failed: .*"
                r"error executing RattleTheorem command \(from _library rule target \1\)",
                error.group(),
            )
            end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(output)
            attributed = re.findall(diagnostic, output[error.end():end], re.MULTILINE)
            if not owner or not attributed or owner.group(1) in owners:
                fail("Unattributed or repeated theorem/action rejection", output)
            owners[owner.group(1)] = len(attributed)
        if (matches and len(matches) == len(all_errors)
                and set(owners) == {"//:fang_postgres", "//:fang_postgres.tests"}
                and sum(owners.values()) == len(matches)):
            print(THEOREM, flush=True)
            print("Both production and test theorem owners rejected the actual guard", flush=True)
            return {"result": "rejected", "theorem": THEOREM, "owners": owners}
    fail("Unexpected production proof-control result", run_result.stdout)

BUILD_FAILURE = "ERROR: Build did NOT complete successfully"


def ownership_failure_headers(output):
    """Recognize the complete Bazel failure envelope, not arbitrary failure text."""
    action_errors = list(re.finditer(r"^ERROR: .*", output, re.MULTILINE))
    footers = [entry for entry in action_errors if entry.group() == BUILD_FAILURE]
    # The observed pinned Bazel failure footer terminates the build output.
    # Require exactly one, after all compiler/action diagnostics. Reject fatal
    # diagnostics anywhere, and noncanonical error lines (case or spacing).
    if (len(footers) != 1 or len(action_errors) < 2
            or footers[0] != action_errors[-1]
            or output[footers[0].end():].strip()
            or re.search(r"\bfatal\b", output, re.IGNORECASE)):
        return None
    ordinary = re.findall(r"^error: .+$", output, re.MULTILINE)
    error_lines = re.findall(r"^[ \t]*error\b[^\n]*", output, re.MULTILINE | re.IGNORECASE)
    if len(error_lines) != len(action_errors) + len(ordinary):
        return None
    return action_errors


def ownership_failure_envelope_controls():
    # Finite checker inputs only; these do not substitute for the real
    # compiler controls below. The actual build still must match its owner,
    # exact named diagnostic, source span and compiler summary.
    prefix = ("ERROR: /tmp/fixture/BUILD.bazel:3:14: Running the bodies step of "
              "//:lease_api_test failed: (Exit 1): rattle failed: error executing "
              "RattleBodies command (from _binary rule target //:lease_api_test)\n"
              "error: " + PRIVATE + "\n  --> lease_api.rt:15:31\nfound 1 error\n")
    good = prefix + BUILD_FAILURE + "\n"
    if ownership_failure_headers(good) is None:
        raise SystemExit("Ownership failure envelope rejected its positive control")
    bad = [
        prefix,                         # missing terminal footer
        good + BUILD_FAILURE + "\n",   # repeated footer
        BUILD_FAILURE + "\n" + prefix, # premature footer
        good + "error: unrelated\n",   # error after footer
        good + "ERROR: unrelated\n",   # action after footer
        "FATAL: unrelated\n" + good,   # fatal before selected action
        good + "fatal: unrelated\n",   # fatal after footer
        prefix + "Error: unrelated\n" + BUILD_FAILURE + "\n",
        prefix + "  error: unrelated\n" + BUILD_FAILURE + "\n",
        prefix + "found 2 errors\n" + BUILD_FAILURE + "\n" + "found 1 error\n",
    ]
    if any(ownership_failure_headers(value) is not None for value in bad):
        raise SystemExit("Ownership failure envelope accepted an unrelated failure")
    print("Ownership failure envelope: 1 positive and 10 negative controls", flush=True)


def ownership(work, name, required, earliest, latest):
    run_result = run(work, "//:lease_api_test")
    if required is None and run_result.returncode == 0:
        print(name + ": external ownership control accepted", flush=True)
        return {"result": "accepted"}
    if required is not None and run_result.returncode == 1:
        output = run_result.stdout
        diags = errors(output)
        all_errors = re.findall(r"^error: .+$", output, re.MULTILINE)
        # Borrowck may diagnose the same violation in two ways (an illegal
        # move, then its use); reject all unrelated errors and locations.
        allowed = {required}
        if required == BORROWED_MOVE:
            allowed.add(MOVED)
        if required == LIFETIME:
            allowed.add("a value is dropped while it is borrowed")
        # A compiler error in a dependency, the wrong target, an execution
        # failure or an extra unrelated action failure is not an ownership
        # witness. Both the bodies and theorem actions type/borrow-check
        # the same binary at this pin; either can report the primary
        # diagnostic first. Bind each compiler diagnostic to its action,
        # exact source file and the mutated statement/scope.
        action_errors = ownership_failure_headers(output)
        if action_errors is None:
            fail("Incomplete or unrelated external build failure: " + name, output)
        attributed = []
        steps = set()
        for index, error in enumerate(action_errors[:-1]):
            action = re.search(
                r"(Running the bodies step of|Checking the theorem of) //:lease_api_test failed: .*"
                r"error executing (RattleBodies|RattleTheorem) command "
                r"\(from _binary rule target //:lease_api_test\)", error.group())
            if not action or (action.group(1), action.group(2)) not in (
                    ("Running the bodies step of", "RattleBodies"),
                    ("Checking the theorem of", "RattleTheorem")):
                fail("Unrelated external ownership action rejection: " + name, output)
            if action.group(2) in steps:
                fail("Repeated external ownership action rejection: " + name, output)
            steps.add(action.group(2))
            end = action_errors[index + 1].start()
            segment = output[error.end():end]
            action_diags = errors(segment)
            summaries = re.findall(r"^found (\d+) errors?$", segment, re.MULTILINE)
            if not action_diags or summaries != [str(len(action_diags))]:
                fail("Incomplete external compiler diagnostics: " + name, output)
            attributed.extend(action_diags)
        essential = ({LIFETIME, "a value is dropped while it is borrowed"}
                     if required == LIFETIME else {required})
        private_location = (required != PRIVATE or
                            all(int(line) == earliest + 1 and int(column) == 31
                                for _, _, line, column in diags))
        if (steps and diags and attributed == diags and len(diags) == len(all_errors)
                and any(msg in essential for msg, _, _, _ in diags)
                and all(msg in allowed and path == "lease_api.rt"
                        and earliest <= int(line) <= latest for msg, path, line, _ in diags)
                and private_location):
            print(name + ": " + required, flush=True)
            return {"result": "rejected", "diagnostics": [msg for msg, _, _, _ in diags],
                    "compiler_actions": sorted(steps),
                    "locations": [{"file": path, "line": int(line), "column": int(column)}
                                  for _, path, line, column in diags]}
    fail("Unexpected external ownership-control result: " + name, run_result.stdout)


def verify_verdict(work, directory, evidence):
    # Select every exact output producer, not one verdict action selected
    # merely by a filename. Its transitive input dep sets must contain the
    # same IDs as the actual producing actions and its expanded arguments.
    query = ('outputs("(^|.*/)(lease_api_test[.](verdict|theorem)|'
             'fang_postgres[.](typing|theorem)|checked_linux_logic|linux_logic[.]hashes|'
             'checked_logic|logic[.]hashes)$", deps(//:lease_api_test))')
    graph = directory / "lease-verdict.json"
    with graph.open("w") as out:
        subprocess.run(["bazel", "aquery", *OPTIONS, "--output=jsonproto",
                        "--include_commandline=true", "--include_artifacts=true",
                        "--include_param_files=true", query],
                       cwd=work, stdout=out, check=True, timeout=120)
    subprocess.run([sys.executable, "-I", str(PACKAGE / "tests/check_lease_verdict.py"),
                    "native", str(graph), str(evidence)], check=True, timeout=120)
    ledger = work / "bazel-bin/lease_api_test.verdict.axioms"
    if ledger.exists() or ledger.is_symlink():
        if ledger.is_symlink() or not ledger.is_file() or ledger.stat().st_size:
            raise SystemExit("Unexpected external native axiom ledger")


def main():
    if os.environ.get("RATTLE_COMMIT") != PINNED:
        raise SystemExit("Wrong Rattle compiler")
    ownership_failure_envelope_controls()
    evidence = Path(os.environ["LEASE_EVIDENCE_DIR"])
    evidence.mkdir(parents=True, exist_ok=False)
    if evidence.is_symlink():
        raise SystemExit("Unexpected evidence path")
    repo = PACKAGE.parents[1]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True, timeout=60).strip()
    if revision != os.environ["LEASE_EXPECTED_HEAD"] or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise SystemExit("Wrong exact checkout")
    report = {"revision": revision, "compiler": PINNED,
              "run_id": os.environ["GITHUB_RUN_ID"], "run_attempt": os.environ["GITHUB_RUN_ATTEMPT"],
              "proof_controls": [], "ownership_controls": []}
    snapshot = subprocess.check_output(["git", "archive", revision, "--", "packages/fang-postgres"],
                                       cwd=repo, timeout=60)
    report["source_archive_sha256"] = hashlib.sha256(snapshot).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(directory, filter="data")
        work = directory / "packages/fang-postgres"
        source = work / "src/connection.rt"
        original = source.read_text()
        if original.count(GUARD) != 1:
            raise SystemExit("Missing or repeated production guard")
        report["proof_controls"].append({"case": "clean", **proof(work, False)})
        names = ["equivalent", "missing-retirement", "successful-commit-retired", "other-command-retired"]
        for name, (reject, replacement) in zip(names, PROOFS, strict=True):
            source.write_text(original.replace(GUARD, replacement))
            report["proof_controls"].append({"case": name, **proof(work, reject)})
        source.write_text(original)
        if source.read_text() != original:
            raise SystemExit("Failed to restore actual production source")
        report["proof_controls"].append({"case": "restored", **proof(work, False)})

        consumer = work / "tests/lease-consumer"
        fixture = consumer / "lease_api.rt"
        original = fixture.read_text()
        start = "    // BEGIN OWNERSHIP CONTROL\n"
        end = "\n    // END OWNERSHIP CONTROL"
        if original.count(start) != 1 or original.count(end) != 1:
            raise SystemExit("Missing or repeated ownership fixture anchors")
        before, tail = original.split(start)
        _, after = tail.split(end)
        earliest = before.count("\n") + 2
        report["ownership_controls"].append({"case": "clean", **ownership(consumer, "clean", None, 0, 0)})
        verify_verdict(consumer, directory, evidence / "clean-verdict.json")
        for name, required, replacement in OWNERSHIP:
            fixture.write_text(before + start + replacement + end + after)
            # Scope-exit diagnostics may point at the enclosing function
            # close, rather than the inner borrowed value's use. For move,
            # alias and private field controls require a statement inside
            # the replacement itself.
            latest = earliest + replacement.count("\n") + (3 if required == LIFETIME else 0)
            report["ownership_controls"].append({"case": name, **ownership(consumer, name, required, earliest, latest)})
        fixture.write_text(original)
        if fixture.read_text() != original:
            raise SystemExit("Failed to restore external ownership fixture")
        report["ownership_controls"].append({"case": "restored", **ownership(consumer, "restored", None, 0, 0)})
        verify_verdict(consumer, directory, evidence / "restored-verdict.json")
        report["production_source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
        report["external_fixture_sha256"] = hashlib.sha256(fixture.read_bytes()).hexdigest()
        (evidence / "controls.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
