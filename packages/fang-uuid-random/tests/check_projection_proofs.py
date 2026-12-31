"""Check the exact production UUIDv7 entropy projection with isolated source mutations."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
CODEC = Path("src/entropy_fields.rt")
NATIVE_TESTS = frozenset("fang_uuid_random::" + name for name in (
    "actual_provider_smoke", "explicit_rejection_and_failure_propagation",
    "exact_projection_without_high_bit_leakage",
    "projection_retains_each_of_the_74_bits_in_its_own_field",
    "batch_admission_before_provider", "batch_exact_projection_and_one_call",
    "batch_provider_failure_publishes_no_values", "batch_ceiling_and_real_provider",
    "v4_layout_preserves_every_other_bit", "v4_propagates_provider_error",
))
CASES = (
    ("(a % 16) as u16", "(a % 15) as u16"),
    ("(a % 16) as u16", "(a % 32) as u16"),
    ("(c % 64) as u64", "(c % 63) as u64"),
    ("(c % 64) as u64", "(c % 128) as u64"),
    ("* 256 + b as u16", "* 256 + a as u16"),
    ("+ d as u64) * 256 + e as u64", "+ e as u64) * 256 + d as u64"),
    ("+ g as u64) * 256 + h as u64", "+ g as u64) * 255 + h as u64"),
    ("* 256 + j as u64", "* 256 + i as u64"),
)


def build(directory, negative=False):
    command = [
        "bazel", "build", *(["--keep_going"] if negative else []),
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode=system",
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "//:fang_uuid_random",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=600,
    )
    print(completed.stdout, flush=True)
    return completed


def require_native(run):
    count = len(NATIVE_TESTS)
    summary = f"{count} passed, 0 failed"
    observed = []
    summaries = []
    for line in run.stdout.splitlines():
        if re.match(r"^\s*(?:ok|failed|skipped|ignored)\b", line, re.IGNORECASE):
            case = re.fullmatch(r"ok[ \t]+(fang_uuid_random::\S+)", line)
            if not case or summaries:
                raise AssertionError("unexpected native test result")
            observed.append(case[1])
        elif re.match(r"^\s*\d+\s+passed\b", line, re.IGNORECASE):
            summaries.append(line)
    if (run.returncode != 0 or len(observed) != count or set(observed) != NATIVE_TESTS
            or summaries != [summary]):
        raise AssertionError(f"expected exactly {count} named native tests and {summary!r}")


def native_controls(run):
    """Damage the real successful transcript without compiling another binary."""
    first = re.search(r"^ok[ \t]+fang_uuid_random::\S+$", run.stdout, re.MULTILINE)
    if first is None:
        raise AssertionError("missing native control anchor")
    line = first.group()
    count = len(NATIVE_TESTS)
    summary = f"{count} passed, 0 failed"
    bad = (
        ("missing", run.stdout.replace(line, "", 1), 0),
        ("duplicate", run.stdout.replace(line, line + "\n" + line, 1), 0),
        ("extra", run.stdout.replace(line, line + "\nok fang_uuid_random::extra", 1), 0),
        ("substitution", run.stdout.replace(line, "ok fang_uuid_random::extra", 1), 0),
        ("failed", run.stdout.replace(line, line.replace("ok", "failed", 1), 1), 0),
        ("extra failure", run.stdout + "\nfailed fang_uuid_random::extra\n", 0),
        ("stale total", run.stdout.replace(summary, f"{count - 1} passed, 0 failed", 1), 0),
        ("failure count", run.stdout.replace(summary, f"{count} passed, 1 failed", 1), 0),
        ("missing summary", run.stdout.replace(summary, "", 1), 0),
        ("duplicate summary", run.stdout + "\n" + summary + "\n", 0),
        ("failed command", run.stdout, 1),
    )
    for name, output, status in bad:
        try:
            require_native(subprocess.CompletedProcess(run.args, status, output))
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt native control: " + name)
    print(f"Rejected {len(bad)} corrupt copies of native results", flush=True)


def positive_native(directory, label):
    command = [
        "bazel", "test",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--@fang_openssl_backend//:mode=system",
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        "--strip=never", "--nocache_test_results", "--test_output=all", "//:uuid_random_test",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=600,
    )
    print(completed.stdout, flush=True)
    require_native(completed)
    native_controls(completed)
    print(f"{label} passed all {len(NATIVE_TESTS)} native tests", flush=True)


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run):
    diagnostic = (
        r"^error: `entropy_fields-unpack` has goals that its tactic doesn't prove\n"
        r"[ ]+--> src/entropy_fields\.rt:\d+:\d+$"
    )
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    if run.returncode != 1 or len(matches) != 2 or len(errors) != 2:
        raise AssertionError("not exactly two targeted projection diagnostics")
    failures = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    footer = "ERROR: Build did NOT complete successfully"
    footers = [f for f in failures if f.group() == footer]
    canonical = re.findall(r"^[ \t]*error\b[^\n]*", run.stdout,
                           re.MULTILINE | re.IGNORECASE)
    crash = re.search(
        r"\bfatal\b|^[ \t]*(?:panic\b|thread [^\n]* panicked\b|internal compiler error\b)"
        r"|\bcompiler panicked\b", run.stdout, re.IGNORECASE | re.MULTILINE)
    if (len(footers) != 1 or len(failures) != 3 or footers[0] != failures[-1]
            or run.stdout[footers[0].end():].strip() or crash
            or len(canonical) != len(failures) + len(errors)):
        raise AssertionError("incomplete or unrelated projection rejection")
    # The pinned compiler terminates each rejected theorem action with
    # a counted diagnostic footer, before the next owner or final summary.
    # Recognize broader count-like footer lines, but accept only the exact
    # singular count for each action; none may escape that attribution.
    footer_pattern = r"^[ \t]*found\b[^\n]*\berrors?\b[^\n]*$"
    owners = set()
    attributed_diagnostics = []
    attributed_footers = []
    for i, failure in enumerate(failures[:-1]):
        owner = re.search(
            r"Checking the theorem of (//:fang_uuid_random(?:\.tests)?) failed: "
            r"\(Exit 1\): rattle failed: error executing RattleTheorem command "
            r"\(from _library rule target \1\)", failure.group())
        end = failures[i + 1].start()
        segment = run.stdout[failure.end():end]
        attributed = list(re.finditer(diagnostic, segment, re.MULTILINE))
        counts = list(re.finditer(footer_pattern, segment, re.MULTILINE | re.IGNORECASE))
        if not owner or len(attributed) != 1 or owner.group(1) in owners:
            raise AssertionError("unattributed, repeated or non-exact theorem/action rejection")
        if (len(counts) != 1 or counts[0].group() != "found 1 error"
                or counts[0].start() < attributed[0].end()):
            raise AssertionError("missing, miscounted or misplaced diagnostic footer")
        owners.add(owner.group(1))
        attributed_diagnostics.append(failure.end() + attributed[0].start())
        attributed_footers.append(failure.end() + counts[0].start())
    if owners != {"//:fang_uuid_random", "//:fang_uuid_random.tests"}:
        raise AssertionError("both actual theorem owners must reject projection defect")
    if (attributed_diagnostics != [item.start() for item in
                                   re.finditer(diagnostic, run.stdout, re.MULTILINE)]
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, run.stdout,
                                                 re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError("compiler diagnostic or counted footer escaped owner attribution")


def rejection_controls(run):
    """Corrupt copies of the first real rejected build, not a mock witness."""
    original = run.stdout
    footer = "ERROR: Build did NOT complete successfully"
    terminal = original.rindex(footer)
    diagnostic = re.search(
        r"^error: `entropy_fields-unpack` has goals that its tactic doesn't prove\n"
        r"[ ]+--> src/entropy_fields\.rt:\d+:\d+$", original, re.MULTILINE)
    counts = list(re.finditer(r"^found 1 error$", original, re.MULTILINE))
    if diagnostic is None or len(counts) != 2 or counts[0].start() < diagnostic.end():
        raise AssertionError("missing actual diagnostic/count for finite controls")

    count = counts[0]
    second_count = counts[1]
    count_line = count.group() + "\n"

    def without_count(item):
        return original[:item.start()] + original[item.end():]

    def count_before_diagnostic():
        return (original[:diagnostic.start()] + count_line
                + original[diagnostic.start():count.start()] + original[count.end():])

    def count_in_other_owner():
        return (original[:count.start()] + original[count.end():second_count.end()]
                + "\n" + count.group() + original[second_count.end():])

    def before_footer(line):
        return original[:terminal] + line + "\n" + original[terminal:]

    bad = (
        ("duplicate diagnostic", original[:diagnostic.end()] + "\n" + diagnostic.group()
         + original[diagnostic.end():], 1),
        ("missing diagnostic", original[:diagnostic.start()] + original[diagnostic.end():], 1),
        ("wrong actual action exit", original.replace("failed: (Exit 1): rattle failed:",
                                                     "failed: (Exit 2): rattle failed:", 1), 1),
        ("repeated theorem owner", original.replace("//:fang_uuid_random.tests",
                                                     "//:fang_uuid_random"), 1),
        ("fatal", before_footer("fatal error: synthetic rejection-control crash"), 1),
        ("panic", before_footer("thread 'main' panicked at synthetic checker control"), 1),
        ("unrelated error", before_footer("error: synthetic unrelated error"), 1),
        ("missing first counted footer", without_count(count), 1),
        ("missing second counted footer", without_count(second_count), 1),
        ("wrong counted footer", original[:count.start()] + "found 2 errors"
                                 + original[count.end():], 1),
        ("duplicate counted footer", original[:count.end()] + "\n" + count.group()
                                     + original[count.end():], 1),
        ("count before owner diagnostic", count_before_diagnostic(), 1),
        ("count moved to other owner", count_in_other_owner(), 1),
        ("count outside any owner", count_line + original, 1),
        ("noncanonical extra count", original[:count.end()] + "\nFound 1 error"
                                      + original[count.end():], 1),
        ("missing terminal", original[:terminal] + original[terminal + len(footer):], 1),
        ("repeated terminal", before_footer(footer), 1),
        ("post-terminal output", original[:terminal + len(footer)] + "\nextra output", 1),
        ("wrong build status", original, 0),
    )
    for name, output, status in bad:
        if output == original and status == run.returncode:
            raise AssertionError("non-mutating rejection control: " + name)
        try:
            require_rejection(subprocess.CompletedProcess(run.args, status, output))
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted corrupt rejection control: " + name)
    print(f"Rejected all {len(bad)} finite copies of actual projection rejection", flush=True)


def main():
    # A disposable sibling retains the exact reviewed relative local-path
    # overrides for the real UUID and provider modules. They are never edited.
    with tempfile.TemporaryDirectory(prefix="fang-uuid-projection-", dir=PACKAGE.parent) as directory:
        root = Path(directory)
        for name in (".bazelrc", ".bazelversion", "MODULE.bazel", "BUILD.bazel"):
            shutil.copyfile(PACKAGE / name, root / name)
        for name in ("src", "specs", "proofs"):
            shutil.copytree(PACKAGE / name, root / name)
        codec = root / CODEC
        original = codec.read_text(encoding="utf-8")
        try:
            codec.write_text(replace_one(original, "((a % 16) as u16) * 256 + b as u16",
                                         "b as u16 + ((a % 16) as u16) * 256"),
                             encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("equivalent projection did not prove")
            positive_native(root, "Equivalent projection")
            for index, (old, new) in enumerate(CASES):
                codec.write_text(replace_one(original, old, new), encoding="utf-8")
                run = build(root, negative=True)
                require_rejection(run)
                if index == 0:
                    rejection_controls(run)
                print(f"both production and test theorem reject {old!r} -> {new!r}", flush=True)
            codec.write_text(original, encoding="utf-8")
            if build(root).returncode != 0:
                raise AssertionError("restored original entropy projection did not prove")
            positive_native(root, "Restored projection")
        finally:
            codec.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)


if __name__ == "__main__":
    main()
