"""Hosted-only controls for how the HTTP/2 server ends a connection.

Planted mistakes in the checked decision must fail its proof. Planted mistakes
in the code around it still build, and one named unit test must fail.
Do not infer a semantics failure from a failed build or test run alone. All
edits are isolated in one temporary source snapshot of the exact checked-out
commit.
"""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[1]
RULE = "src/http2_server/closing.rt"
SERVER = "src/http2_server.rt"
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")

# The one goal that may reject a mistake in the checked decision.
GOAL = "http2_server-closing-rest"

# A wrong decision, with the contract unchanged.
CONTRACTS = (
    ("one millisecond too long", "elapsed_millis >= limit_millis", "elapsed_millis > limit_millis"),
    ("one byte too many", "received >= left", "received > left"),
    ("no deadline", "elapsed_millis >= limit_millis || ", ""),
    ("no byte limit",
     "    if elapsed_millis >= limit_millis || received >= left { return None; }\n    Some(left - received)\n",
     "    if elapsed_millis >= limit_millis { return None; }\n    Some(left.saturating_sub(received))\n"),
    ("bytes not counted", "Some(left - received)", "Some(left)"),
)

EQUIVALENT_RULE = (
    "    if elapsed_millis >= limit_millis || received >= left { return None; }\n    Some(left - received)\n",
    "    if elapsed_millis < limit_millis && received < left { Some(left - received) } else { None }\n")

CLOSING_TEST = "fang::http2_server::a_closing_connection_ends_at_the_deadline_at_the_byte_limit_or_with_its_peer"
SLOT_TEST = "fang::http2_server::a_new_connection_takes_a_free_slot_or_the_oldest_closing_one"

# A mistake in the server's own code, which no contract covers. It builds, and
# exactly the named unit test fails.
RUNTIME = (
    ("no takeover", SLOT_TEST, "    let (index, _) = oldest?;\n", "    let (index, _) = oldest.filter(|_| false)?;\n"),
    ("no deadline", CLOSING_TEST, "        let elapsed = time.saturating_sub(self.since);\n",
     "        let elapsed = time.saturating_sub(time);\n"),
    ("bytes not counted", CLOSING_TEST, "closing::rest(self.left, received, elapsed,",
     "closing::rest(self.left, received - received, elapsed,"),
)

# Both replace the oldest slot so far when there is none or this one is
# strictly older, so the first of two equally old slots still wins.
EQUIVALENT_SERVER = ("if !matches!(oldest, Some((_, since)) if since <= closing.since) {",
                     "if oldest.map_or(true, |(_, since)| closing.since < since) {")

ERROR = re.compile(r"^error: (.*)\n[ ]+--> (\S+?):(\d+):\d+$", re.MULTILINE)
ACTION = re.compile(
    r"Checking the theorem of (//:fang(?:\.tests)?) failed: .*"
    r"error executing RattleTheorem command \(from _library rule target \1\)")

# What the test runner prints for each failed test, and once at its end. The
# space after the colon ends the name, which has colons of its own.
FAILED_TEST = re.compile(r"^FAILED\s+(fang::\S+): (.*)$", re.MULTILINE)
SUMMARY = re.compile(r"^(\d+) passed, (\d+) failed$", re.MULTILINE)
BUILD_ERROR = re.compile(r"^(?:error(?:\[\w+\])?: |ERROR: ).*", re.MULTILINE)


def bazel(directory, command, *arguments):
    completed = subprocess.run(
        ["bazel", command, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", *arguments],
        cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1800,
    )
    print(completed.stdout, flush=True)
    return completed


def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    return bazel(directory, "build", *(["--keep_going"] if negative else []), "//:fang")


def run_tests(directory):
    return bazel(directory, "test", "--test_output=all", "//:protocol_test")


def replace_one(source, old, new, where):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique in {where}")
    return source.replace(old, new, 1)


def require_rejection(run, name, accepted):
    """Both theorem actions reject, and every diagnostic is one that `accepted` takes.

    `accepted` gets the message, path and line of a diagnostic and says
    whether it is the targeted rejection. The diagnostics are returned.
    """
    errors = ERROR.findall(run.stdout)
    if (run.returncode != 1 or not errors or len(errors) != len(re.findall(r"^error: ", run.stdout, re.MULTILINE))
            or not all(accepted(message, path, int(line)) for message, path, line in errors)):
        raise AssertionError(f"no targeted proof rejection for {name}")

    # Attribute a matching diagnostic to each actual theorem action. An
    # unrelated Bazel error, a compiler crash or a failure confined to the
    # generated test crate cannot stand in for the shared library rejection.
    action_errors = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    owners = set()
    for index, error in enumerate(action_errors):
        if error.group() == "ERROR: Build did NOT complete successfully":
            continue
        owner = ACTION.search(error.group())
        end = action_errors[index + 1].start() if index + 1 < len(action_errors) else len(run.stdout)
        found = ERROR.findall(run.stdout[error.end():end])
        if not owner or not found or not all(accepted(message, path, int(line)) for message, path, line in found):
            raise AssertionError(f"unattributed theorem/action rejection for {name}")
        owners.add(owner.group(1))
    if owners != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    return errors


def in_rule(message, path, line):
    return message == f"`{GOAL}` has goals that its tactic doesn't prove" and path == RULE


def test_counts(run, name):
    """How many tests passed and failed, once the build succeeded and the runner reached its end."""
    problem = BUILD_ERROR.search(run.stdout)
    if problem:
        raise AssertionError(f"{name} did not build, so no test judged it: {problem.group()}")
    counts = SUMMARY.findall(run.stdout)
    if len(counts) != 1:
        raise AssertionError(f"expected one complete test run for {name}")
    return tuple(map(int, counts[0]))


def require_failed_test(run, name, test):
    """The mistake builds, every test runs, and only `test` fails, by a panic."""
    passed, failed = test_counts(run, name)
    found = FAILED_TEST.findall(run.stdout)
    if (run.returncode != 3 or {failing for failing, _ in found} != {test} or len(found) != 1 or failed != 1
            or not passed or not found[0][1].startswith("panicked")):
        raise AssertionError(f"{name} must fail exactly {test}: exit code {run.returncode}, "
                             f"{failed} failed, {found}")


def require_passed_tests(run, name):
    """Every test passes, and the two tests that the planted mistakes need are among them."""
    passed, failed = test_counts(run, name)
    missing = [test for test in (CLOSING_TEST, SLOT_TEST)
               if len(re.findall(rf"^ok\s+{re.escape(test)}$", run.stdout, re.MULTILINE)) != 1]
    if run.returncode != 0 or failed or missing or FAILED_TEST.search(run.stdout):
        raise AssertionError(f"{name} must pass every test: exit code {run.returncode}, "
                             f"{failed} failed, not seen to pass: {missing}")
    return passed


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-http2-close-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        originals = {name: (work / name).read_bytes().decode("utf-8") for name in (RULE, SERVER)}

        def write(name, text):
            (work / name).write_bytes(text.encode("utf-8"))

        def restore():
            for name, text in originals.items():
                write(name, text)

        try:
            write(RULE, replace_one(originals[RULE], *EQUIVALENT_RULE, RULE))
            if build(work).returncode != 0:
                raise AssertionError("equivalent decision did not prove")
            # Proved, and the same named unit tests pass with it as with the original.
            passed = require_passed_tests(run_tests(work), "equivalent decision")
            print(f"equivalent decision accepted; it passes all {passed} tests", flush=True)
            restore()

            for name, old, new in CONTRACTS:
                write(RULE, replace_one(originals[RULE], old, new, RULE))
                print(f"{GOAL} ({name}): {old!r} -> {new!r}", flush=True)
                require_rejection(build(work, negative=True), name, in_rule)
                print(f"both production and test theorem reject {GOAL}: {name}", flush=True)
                restore()

            write(SERVER, replace_one(originals[SERVER], *EQUIVALENT_SERVER, SERVER))
            passed = require_passed_tests(run_tests(work), "equivalent slot choice")
            print(f"equivalent slot choice passes all {passed} tests", flush=True)
            restore()

            for name, test, old, new in RUNTIME:
                write(SERVER, replace_one(originals[SERVER], old, new, SERVER))
                print(f"{SERVER} ({name}): {old!r} -> {new!r}", flush=True)
                require_failed_test(run_tests(work), name, test)
                print(f"it builds, and only {test} fails: {name}", flush=True)
                restore()

            passed = require_passed_tests(run_tests(work), "restored original server")
            print(f"restored original server passes all {passed} tests", flush=True)
            if build(work).returncode != 0:
                raise AssertionError("restored original decision did not prove")
            print(f"restored original decision accepted; rejected {len(CONTRACTS)} defects by proof and "
                  f"{len(RUNTIME)} by unit test, accepted 2 equivalent sources", flush=True)
        finally:
            restore()
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
