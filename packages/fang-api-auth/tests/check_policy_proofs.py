"""Hosted-only targeted mutation witnesses for the actual scalar admission helpers."""

import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
SOURCE = Path("src/policy.rt")
CASES = (
    ("legacy_size", "n < LEGACY_TOKEN_BYTES", "n <= LEGACY_TOKEN_BYTES"),
    ("legacy_size", "n > LEGACY_TOKEN_BYTES", "n >= LEGACY_TOKEN_BYTES"),
    ("api_size", "n < API_TOKEN_BYTES", "n <= API_TOKEN_BYTES"),
    ("api_size", "n > API_TOKEN_BYTES", "n >= API_TOKEN_BYTES"),
    ("encode_symbol", "value <= 25", "value <= 24"),
    ("encode_symbol", "value == 63", "value == 64"),
    ("decode_symbol", "byte <= 90", "byte <= 89"),
    ("decode_symbol", "byte == 95", "byte == 47"),
)


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise AssertionError("mutation anchor not unique")
    return source.replace(old, new, 1)


def build(root):
    run = subprocess.run(
        ["bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         "--sandbox_default_allow_network=false", "--color=no", "--curses=no", "//:fang_api_auth"],
        cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=900,
    )
    print(run.stdout, flush=True)
    return run


def main():
    # Keep the sibling canonical-provider module mapping exactly as in the
    # source tree; no edits to checked-out source, proof rules or ledgers.
    with tempfile.TemporaryDirectory(prefix="fang-api-auth-policy-") as directory:
        root = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=REPO, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        package = root / "packages" / "fang-api-auth"
        source = package / SOURCE
        original = source.read_text(encoding="utf-8")
        try:
            candidate = replace_one(original, "n < LEGACY_TOKEN_BYTES || n > LEGACY_TOKEN_BYTES",
                                    "n > LEGACY_TOKEN_BYTES || n < LEGACY_TOKEN_BYTES")
            source.write_text(candidate, encoding="utf-8")
            if build(package).returncode != 0:
                raise AssertionError("equivalent guard failed")
            for name, old, new in CASES:
                source.write_text(replace_one(original, old, new), encoding="utf-8")
                run = build(package)
                diagnostic = (r"^error: `policy-" + re.escape(name)
                              + r"` has goals that its tactic doesn't prove\n[ ]+--> src/policy\.rt:\d+:\d+$")
                errors = re.findall(r"^error: .*", run.stdout, re.MULTILINE)
                matches = re.findall(diagnostic, run.stdout, re.MULTILINE)
                failures = [line for line in run.stdout.splitlines()
                            if line.startswith("ERROR: ") and line != "ERROR: Build did NOT complete successfully"]
                if (run.returncode != 1 or not matches or len(matches) != len(errors)
                        or not failures
                        or not all("error executing RattleTheorem command" in line for line in failures)):
                    raise AssertionError("no named semantic proof rejection for " + name)
                print("targeted production proof rejects " + name, flush=True)
            source.write_text(original, encoding="utf-8")
            if build(package).returncode != 0:
                raise AssertionError("restored positive proof failed")
        finally:
            source.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False, timeout=60)


if __name__ == "__main__":
    main()
