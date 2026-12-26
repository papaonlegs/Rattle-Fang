"""Hosted-only semantic rejection controls for the optional HS256 scalar profile.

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


PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
BOUNDS = Path("src/policy.rt")
CASES = (
    ("token_size", "n < 1 || n > 8192", "n > 8192", "accept zero compact input"),
    ("token_size", "n < 1", "n < 2", "reject exact lower bound"),
    ("token_size", "n > 8192", "n >= 8192", "reject exact upper bound"),
    ("skew_size", "n > 300", "n >= 300", "reject exact permitted skew"),
    ("expired_grace", "{ delta < skew }", "{ delta <= skew }", "accept expired equality"),
    ("future_grace", "{ delta <= skew }", "{ delta < skew }", "reject allowed future equality"),
)
EQUIVALENTS = (
    ("n < 1 || n > 8192", "n > 8192 || n < 1"),
    ("{ delta < skew }", "{ skew > delta }"),
)




def build(directory, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "--@fang_openssl_backend//:mode=isolated",
        "//:fang_jose",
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


def positive_native(directory):
    command = [
        "bazel", "test",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "--@fang_openssl_backend//:mode=isolated",
        "--strip=never", "--nocache_test_results", "--test_output=all", "//:jose_test",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    expected = {"fang_jose::tests::" + name for name in (
        "standard_mac_external_vector_and_original_bytes",
        "profile_times_limits_and_encoding", "strict_header_and_claims", "boundary_round_trips",
    )}
    observed = re.findall(r"^ok\s+(fang_jose::\S+)$", completed.stdout, re.MULTILINE)
    summaries = re.findall(r"^(\d+) passed, (\d+) failed$", completed.stdout, re.MULTILINE)
    if (completed.returncode != 0 or set(observed) != expected
            or len(observed) != len(expected) or summaries != [(str(len(expected)), "0")]
            or re.search(r"^FAILED\s", completed.stdout, re.MULTILINE)):
        raise AssertionError("positive native HS256 profile did not execute all four tests")
    print("All four actual native profile tests passed", flush=True)


def diagnostic_pattern(name):
    return (r"^error: `policy-" + re.escape(name) + r"`"
            + r" has goals that its tactic doesn't prove\n[ ]+--> src/policy\.rt:([1-9]\d*):([1-9]\d*)$")


FOOTER = r"^[ \t]*found\b[^\n]*\berrors?\b[^\n]*$"
TERMINAL = "ERROR: Build did NOT complete successfully"


def require_rejection(run, name):
    diagnostic = diagnostic_pattern(name)
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(diagnostic, text, re.MULTILINE))
    if (run.returncode != 1 or not matches
            or [item.start() for item in matches] != [item.start() for item in errors]):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    actions = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    terminals = [item for item in actions if item.group() == TERMINAL]
    canonical = list(re.finditer(r"^[ \t]*error\b[^\n]*", text, re.MULTILINE | re.IGNORECASE))
    recognized = {item.start() for item in (*errors, *actions)}
    crash = re.search(
        r"\bfatal\b|^[ \t]*(?:panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
        r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
        r"|\bcompiler panicked\b", text, re.IGNORECASE | re.MULTILINE)
    if (len(actions) != 3 or len(terminals) != 1 or terminals[0] is not actions[-1]
            or text[terminals[0].end():].strip() or crash
            or {item.start() for item in canonical} != recognized):
        raise AssertionError(f"incomplete or unrelated proof rejection for {name}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang_jose(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    owners, attributed, attributed_footers = set(), [], []
    for index, action in enumerate(actions[:-1]):
        owner = owner_pattern.fullmatch(action.group())
        if not owner or owner.group(1) in owners:
            raise AssertionError(f"unattributed, repeated or non-exact theorem action for {name}")
        segment = text[action.end():actions[index + 1].start()]
        found = list(re.finditer(diagnostic, segment, re.MULTILINE))
        footers = list(re.finditer(FOOTER, segment, re.MULTILINE | re.IGNORECASE))
        if len(found) != 1:
            raise AssertionError(f"missing or repeated exact owner diagnostic for {name}")
        expected_footer = "found 1 error"
        if (len(footers) != 1 or footers[0].group() != expected_footer
                or footers[0].start() < found[-1].end()):
            raise AssertionError(f"missing, miscounted or misplaced diagnostic footer for {name}")
        owners.add(owner.group(1))
        attributed.extend(action.end() + item.start() for item in found)
        attributed_footers.append(action.end() + footers[0].start())
    if (owners != {"//:fang_jose", "//:fang_jose.tests"} or len(matches) != 2
            or attributed != [item.start() for item in matches]
            or attributed_footers != [item.start() for item in
                re.finditer(FOOTER, text, re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError(f"diagnostics or count-like footers escaped exact owner attribution for {name}")


def rejection_controls(run, name):
    """Corrupt copies of the first real rejected build, not a mock witness."""
    original = run.stdout
    diagnostic = re.search(diagnostic_pattern(name), original, re.MULTILINE)
    counts = list(re.finditer(FOOTER, original, re.MULTILINE | re.IGNORECASE))
    terminal = original.rindex(TERMINAL)
    if diagnostic is None or len(counts) != 2 or counts[0].start() < diagnostic.end():
        raise AssertionError("missing actual diagnostic/count for finite controls")
    count, second = counts
    def drop(item):
        return original[:item.start()] + original[item.end():]
    def before_terminal(line):
        return original[:terminal] + line + "\n" + original[terminal:]
    wrong_count = "found 0 errors"
    bad = (
        ("duplicate diagnostic", original[:diagnostic.end()] + "\n" + diagnostic.group()
         + original[diagnostic.end():], 1),
        ("missing diagnostic", drop(diagnostic), 1),
        ("wrong actual action exit", original.replace("failed: (Exit 1): rattle failed:",
                                                     "failed: (Exit 2): rattle failed:", 1), 1),
        ("repeated theorem owner", original.replace("//:fang_jose.tests", "//:fang_jose"), 1),
        ("fatal", before_terminal("fatal error: synthetic rejection-control crash"), 1),
        ("panic", before_terminal("thread 'main' panicked at synthetic checker control"), 1),
        ("unrelated error", before_terminal("error: synthetic unrelated error"), 1),
        ("unattributed exact diagnostic", diagnostic.group() + "\n" + original, 1),
        ("missing first counted footer", drop(count), 1),
        ("missing second counted footer", drop(second), 1),
        ("wrong counted footer", original[:count.start()] + wrong_count + original[count.end():], 1),
        ("duplicate counted footer", original[:count.end()] + "\n" + count.group() + original[count.end():], 1),
        ("count before owner diagnostic", original[:diagnostic.start()] + count.group() + "\n"
         + original[diagnostic.start():count.start()] + original[count.end():], 1),
        ("count moved to other owner", original[:count.start()] + original[count.end():second.end()]
         + "\n" + count.group() + original[second.end():], 1),
        ("count outside any owner", count.group() + "\n" + original, 1),
        ("noncanonical extra count", original[:count.end()] + "\nFound 1 error" + original[count.end():], 1),
        ("missing terminal", original[:terminal] + original[terminal + len(TERMINAL):], 1),
        ("repeated terminal", before_terminal(TERMINAL), 1),
        ("post-terminal output", original[:terminal + len(TERMINAL)] + "\nextra output", 1),
        ("wrong build status", original, 0),
    )
    for description, output, status in bad:
        if output == original and status == run.returncode:
            raise AssertionError("non-mutating rejection control: " + description)
        try:
            require_rejection(subprocess.CompletedProcess(run.args, status, output), name)
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted corrupt rejection control: " + description)
    print(f"Rejected all {len(bad)} finite copies of actual policy rejection", flush=True)


def main():
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD"], cwd=ROOT, timeout=60,
    )
    with tempfile.TemporaryDirectory(prefix="fang-jose-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        work = work / "packages" / "fang-jose"
        bounds = work / BOUNDS
        original = bounds.read_bytes().decode("utf-8")
        try:
            equivalent = original
            for old, new in EQUIVALENTS:
                equivalent = replace_one(equivalent, old, new)
            bounds.write_bytes(equivalent.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("equivalent guard did not prove")
            positive_native(work)
            print("equivalent HS256 admission guard accepted", flush=True)
            for index, (name, old, new, description) in enumerate(CASES):
                bounds.write_bytes(replace_one(original, old, new).encode("utf-8"))
                print(f"{name} ({description}): {old!r} -> {new!r}", flush=True)
                run = build(work, negative=True)
                require_rejection(run, name)
                if index == 0:
                    rejection_controls(run, name)
                print(f"both production and test theorem reject {name}: {description}", flush=True)
                bounds.write_bytes(original.encode("utf-8"))
            if build(work).returncode != 0:
                raise AssertionError("restored original HS256 admission guards did not prove")
            if bounds.read_bytes() != original.encode("utf-8"):
                raise AssertionError("restored source bytes differ")
            positive_native(work)
            print("restored original HS256 admission guards accepted", flush=True)
        finally:
            bounds.write_bytes(original.encode("utf-8"))
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)


if __name__ == "__main__":
    main()
