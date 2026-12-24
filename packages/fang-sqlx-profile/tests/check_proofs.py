"""Hosted rejection probe for the exact production SQLx-profile contracts.

Every edit is isolated in a temporary package copy; the checked-out source,
specification and proof tactics remain unchanged. No local invocation.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
POLICY = Path("src/policy.rt")
CASES = (
    ("database_bytes", "if n == 0 { false } else { n <= 63 }",
     "if n == 0 { false } else { n <= 62 }"),
    ("digest_bytes", "{ n == 48 }", "{ n == 47 }"),
    ("migration_count",
     "{ if n == 0 { false } else { n <= 64 } }\n\n#[total]\npub(super) fn span_count",
     "{ if n == 0 { false } else { n <= 63 } }\n\n#[total]\npub(super) fn span_count"),
    ("span_count",
     "{ if n == 0 { false } else { n <= 64 } }\n\n#[total]\npub(super) fn source_bytes",
     "{ if n == 0 { false } else { n <= 65 } }\n\n#[total]\npub(super) fn source_bytes"),
    ("span_extent", "start == cursor && start < end && end <= total",
     "start == cursor && start <= end && end <= total"),
    ("scaled_lock", "(checksum as u64) * 1026731422",
     "(checksum as u64) * 1026731421"),
)

def build(directory):
    run = subprocess.run(
        ["bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
         "//:fang_sqlx_profile"], cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=600,
    )
    print(run.stdout, flush=True)
    return run

def replace_one(source, old, new):
    old, new = old.encode(), new.encode()
    if source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)

def targeted(name, run):
    diagnostic = (
        r"^error: \x60policy-" + re.escape(name)
        + r"\x60 has goals that its tactic doesn't prove\n[ ]+--> src/policy\.rt:\d+:\d+$"
    )
    errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
    matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
    failures = [line for line in run.stdout.splitlines()
                if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
    if (run.returncode != 1 or not matches or len(matches) != len(errors)
            or not failures
            or not all("error executing RattleTheorem command" in line for line in failures)):
        raise AssertionError(f"no targeted proof rejection for {name}")

def main():
    with tempfile.TemporaryDirectory(prefix="fang-sqlx-proof-") as directory:
        root = Path(directory)
        for name in (".bazelversion", "MODULE.bazel", "BUILD.bazel"):
            shutil.copyfile(PACKAGE / name, root / name)
        for name in ("src", "proofs", "tests"):
            shutil.copytree(PACKAGE / name, root / name)
        source = root / POLICY
        original = source.read_bytes()
        try:
            # Positive equivalent predicate, not a weakening of the theorem.
            source.write_bytes(replace_one(
                original, "start == cursor && start < end && end <= total",
                "end <= total && start < end && start == cursor"))
            if build(root).returncode != 0:
                raise AssertionError("equivalent extent predicate did not prove")
            for name, old, new in CASES:
                source.write_bytes(replace_one(original, old, new))
                targeted(name, build(root))
                print(f"targeted production proof rejects {name}", flush=True)
            source.write_bytes(original)
            if build(root).returncode != 0:
                raise AssertionError("restored original profile did not prove")
            assert source.read_bytes() == original
        finally:
            source.write_bytes(original)
            subprocess.run(["bazel", "shutdown"], cwd=root, check=False, timeout=60)
    assert (PACKAGE / POLICY).read_bytes() == original

if __name__ == "__main__":
    main()
