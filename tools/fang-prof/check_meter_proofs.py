"""Hosted native meter proof controls; never modify the original checkout."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parent
CASES = (
    ("same_meter", "owner.addr() == receiver.addr()", "owner.addr() == owner.addr()"),
    ("admit", "totals.calls % 16 == 0", "totals.calls % 16 == 1"),
    ("capped_sum", "if delta > cap - value { return cap; }", "if delta > cap - value { return value; }"),
    ("missing", "capped_sum(totals.missing_clock, 1, cap)", "capped_sum(totals.missing_clock, 0, cap)"),
    ("measured", "capped_sum(totals.observed_bytes, bytes, cap)", "capped_sum(totals.observed_bytes, nanos, cap)"),
    ("measured", "if nanos > totals.max_ns", "if nanos < totals.max_ns"),
)


def bazel_build(root, target, negative=False):
    # Both library theorem actions must have the opportunity to report the
    # defect; an early failure in one must not cancel the other.
    flags = ["--keep_going"] if negative else []
    run = subprocess.run(
        ["bazel", "build", *flags, "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--override_module=fang=" + str(PACKAGE.parents[1]),
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", target],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=600,
    )
    print(run.stdout, flush=True)
    return run


def require_action_rejection(run, diagnostic, owner_of_header, required):
    # Bind every error to the actual Bazel action producing it, rather than
    # trusting matching text from another target or an unrelated build error.
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    hits = re.findall(diagnostic, run.stdout, re.MULTILINE)
    if run.returncode != 1 or not hits or len(hits) != len(errors):
        raise RuntimeError("Missing or unrelated compiler diagnostic")
    owners = set()
    attributed = 0
    actions = list(re.finditer(r"^ERROR: .*", run.stdout, re.MULTILINE))
    for index, header in enumerate(actions):
        end = actions[index + 1].start() if index + 1 < len(actions) else len(run.stdout)
        segment = run.stdout[header.end():end]
        if header.group() == "ERROR: Build did NOT complete successfully":
            if re.search(r"^error: .*", segment, re.MULTILINE):
                raise RuntimeError("Compiler error outside its owning action")
            continue
        owner = owner_of_header(header.group())
        count = len(re.findall(diagnostic, segment, re.MULTILINE))
        if not owner or not count:
            raise RuntimeError("Unattributed or unrelated Bazel action: " + header.group())
        attributed += count
        owners.add(owner)
    if attributed != len(hits) or not required.issubset(owners):
        raise RuntimeError("Missing action rejection: " + ", ".join(sorted(required - owners)))
    return owners


def theorem_owner(header):
    match = re.search(
        r"Checking the theorem of (//:fang_prof(?:\.tests)?) failed: .*"
        r"error executing RattleTheorem command \(from _library rule target \1\)",
        header,
    )
    return match.group(1) if match else None


def require_theorem_rejection(run, name):
    diagnostic = (rf"^error: `accumulator-{re.escape(name)}` has goals that its tactic doesn't prove"
                  r"\n +--> src/accumulator\.rt:\d+:\d+$")
    require_action_rejection(run, diagnostic, theorem_owner, {"//:fang_prof", "//:fang_prof.tests"})


def fixture_owner(header):
    # The pinned rules.bzl and proofs.bzl name these source/theorem actions.
    # A moved-value error from the test library alone is insufficient.
    match = re.search(
        r"(?:Running the (?P<step>bodies|mir|object|interface) step of"
        r"|Checking the (?P<proof>theorem|contracts) of) "
        r"(?P<owner>//:profile_fixture(?:\.tests)?) failed: .*"
        r"error executing Rattle(?P<mnemonic>Bodies|Mir|Object|Interface|Theorem|Contracts) command"
        r" \(from (?P<rule>_binary|_library) rule target (?P=owner)\)",
        header,
    )
    if not match:
        return None
    owner = match.group("owner")
    step = match.group("step") or match.group("proof")
    expected_rule = "_library" if owner.endswith(".tests") else "_binary"
    if match.group("mnemonic").lower() != step or match.group("rule") != expected_rule:
        return None
    return owner


def require_reuse_rejection(run, line):
    diagnostic = rf"^error: this value may have been moved\n +--> fixture\.rt:{line}:\d+$"
    require_action_rejection(run, diagnostic, fixture_owner, {"//:profile_fixture"})


def require_live_borrow_rejection(run, line):
    diagnostic = rf"^error: this is moved while it is borrowed\n +--> fixture\.rt:{line}:\d+$"
    require_action_rejection(run, diagnostic, fixture_owner, {"//:profile_fixture"})


def build(root, name):
    run = bazel_build(root, "//:fang_prof", negative=name is not None)
    if name is None:
        if run.returncode != 0:
            raise RuntimeError("Positive control did not build")
        return
    require_theorem_rejection(run, name)
    print(f"Production and test theorem reject accumulator-{name}", flush=True)


def reject_reuse(root):
    # Compile a real consumer calling the public API twice with the same sample.
    fixture = root / "fixture.rt"
    original = fixture.read_text()
    anchor = "let result = wait(req, values);\n            meter.finish(start, 0);"
    if original.count(anchor) != 1:
        raise RuntimeError("Expected one wait-handler consumer")
    if bazel_build(root, "//:profile_fixture").returncode != 0:
        raise RuntimeError("Pristine consumer did not build")
    repeated = anchor + "\n            meter.finish(start, 0);"
    second = original[:original.index(anchor)].count("\n") + 3
    fixture.write_text(original.replace(anchor, repeated))
    require_reuse_rejection(bazel_build(root, "//:profile_fixture", negative=True), second)
    print("Public fixture action rejects the moved sample at its second use", flush=True)
    fixture.write_text(original)
    if bazel_build(root, "//:profile_fixture").returncode != 0:
        raise RuntimeError("Restored consumer did not build")


def reject_live_meter_move_or_drop(root):
    # The same public consumer must compile when it consumes the sample before
    # moving or dropping its issuing meter. The invalid order alone must fail.
    fixture = root / "fixture.rt"
    original = fixture.read_text()
    anchor = "fn main() -> io::Result<()> {\n"
    if original.count(anchor) != 1:
        raise RuntimeError("Expected one real fixture entry point")
    prefix = ("    let issuing_meter = Meter::new();\n"
              "    let recipient_meter = Meter::new();\n"
              "    let live_sample = issuing_meter.begin();\n")
    finish = "    recipient_meter.finish(live_sample, 0);\n"
    cases = (
        ("move", "    let moved_meter = issuing_meter;\n", "    drop(moved_meter);\n"),
        ("drop", "    drop(issuing_meter);\n", ""),
    )
    try:
        for name, consume, cleanup in cases:
            valid = prefix + finish + consume + cleanup
            invalid = prefix + consume + finish + cleanup
            fixture.write_text(original.replace(anchor, anchor + valid, 1))
            if bazel_build(root, "//:profile_fixture").returncode != 0:
                raise RuntimeError(f"Equivalent consuming-before-{name} consumer did not build")
            line = (original[:original.index(anchor) + len(anchor)] + prefix).count("\n") + 1
            fixture.write_text(original.replace(anchor, anchor + invalid, 1))
            require_live_borrow_rejection(
                bazel_build(root, "//:profile_fixture", negative=True), line)
            print(f"Public fixture rejects {name} of the issuing meter while its sample is live", flush=True)
    finally:
        fixture.write_text(original)
    if bazel_build(root, "//:profile_fixture").returncode != 0:
        raise RuntimeError("Restored consumer after live meter controls did not build")


def main():
    with tempfile.TemporaryDirectory(prefix="fang-meter-proofs-") as directory:
        root = Path(directory)
        for file in (".bazelversion", "MODULE.bazel", "BUILD.bazel", "fixture.rt"):
            shutil.copyfile(PACKAGE / file, root / file)
        for tree in ("src", "proofs"):
            shutil.copytree(PACKAGE / tree, root / tree)
        source = root / "src/accumulator.rt"
        original = source.read_text()
        try:
            for name, old, new in ((None, "owner.addr() == receiver.addr()", "receiver.addr() == owner.addr()"), *CASES):
                if original.count(old) != 1:
                    raise RuntimeError(f"Expected one production anchor: {old}")
                source.write_text(original.replace(old, new))
                build(root, name)
            source.write_text(original)
            build(root, None)
            reject_reuse(root)
            reject_live_meter_move_or_drop(root)
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)


if __name__ == "__main__":
    main()
