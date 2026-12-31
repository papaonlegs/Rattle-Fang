"""Reject representative contract mutations in a disposable copy of the Fang crate.

Run only from the pinned hosted proof job. The control rewrite must compile;
a rejected mutation must be a theorem failure for its exact scalar helper,
not syntax, dependency, timeout or unrelated build failure.
"""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RELATIVE = Path("src/http2_state/admission.rt")
CASES = (
    (None, "id <= highest || seen >= limit", "seen >= limit || id <= highest"),
    ("advance_highest", "id <= highest || seen >= limit", "id < highest || seen >= limit"),
    ("advance_highest", "id <= highest || seen >= limit", "id <= highest || seen > limit"),
    ("advance_highest", " || id % 2 != 1", ""),
    ("advance_highest", " || id > 0x7fff_ffff", ""),
    ("can_open", "!draining && admit && active < limit", "!draining && admit && active <= limit"),
    ("reserve_position", "Some(used + 1)", "Some(used)"),
    ("release_position", "Some(used - 1)", "Some(used)"),
    ("refill", "tokens + elapsed * 256", "tokens + elapsed * 64"),
    ("spend_token", "if tokens < 1000", "if tokens <= 1000"),
    ("processed_high_water", "if current < id { id } else { current }", "if current < id { current } else { id }"),
    ("freeze_cutoff", "Some(previous) => previous, None => processed", "Some(_) => processed, None => processed"),
)


def checked_result(work, method):
    run = subprocess.run(
        ["bazel", "build", "--color=no", "--sandbox_default_allow_network=false",
         "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"], "//:fang"],
        cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=600, check=False,
    )
    if run.returncode == 0:
        if method is not None:
            raise SystemExit(f"Accepted scalar defect in {method}")
        print("Equivalent guard rewrite accepted", flush=True)
        return
    if method is not None and run.returncode == 1:
        expected = f"error: `http2_state-admission-{method}` has goals that its tactic doesn't prove"
        diagnostic = re.compile(r"^" + re.escape(expected) +
                                r"\n +--> " + re.escape(RELATIVE.as_posix()) +
                                r":\d+:\d+$", re.MULTILINE)
        matches = diagnostic.findall(run.stdout)
        errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
        failures = [line for line in run.stdout.splitlines()
                    if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
        if matches and len(matches) == len(errors) and failures and all(
                "error executing RattleTheorem command" in line for line in failures):
            print(matches[0], flush=True)
            return
    print(run.stdout, flush=True)
    raise SystemExit(f"Unexpected isolated build result for {method or 'control'}")


def main():
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        for name in (".bazelversion", "BUILD.bazel", "MODULE.bazel"):
            shutil.copyfile(ROOT / name, work / name)
        for name in ("src", "proofs", "specs"):
            shutil.copytree(ROOT / name, work / name)
        source = work / RELATIVE
        original = source.read_text()
        for method, before, after in CASES:
            if original.count(before) != 1:
                raise SystemExit(f"Nonunique mutation anchor: {before!r}")
            print(f"{method or 'control'}: {before} -> {after}", flush=True)
            source.write_text(original.replace(before, after))
            checked_result(work, method)
            source.write_text(original)
        checked_result(work, None)
        print("Restored candidate accepted; all eleven planted defects rejected", flush=True)


if __name__ == "__main__":
    main()
