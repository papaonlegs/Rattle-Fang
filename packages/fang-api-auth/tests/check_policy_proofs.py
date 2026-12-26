"""Hosted-only semantic rejection controls for the optional opaque token scalar profile.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
BOUNDS = Path("src/policy.rt")
CASES = (
    ("legacy_size", "n < LEGACY_TOKEN_BYTES", "n <= LEGACY_TOKEN_BYTES", "reject exact legacy width"),
    ("legacy_size", "n > LEGACY_TOKEN_BYTES", "n >= LEGACY_TOKEN_BYTES", "reject exact upper bound"),
    ("api_size", "n < API_TOKEN_BYTES", "n <= API_TOKEN_BYTES", "reject exact API width"),
    ("api_size", "n > API_TOKEN_BYTES", "n >= API_TOKEN_BYTES", "reject exact upper bound"),
    ("encode_symbol", "value <= 25", "value <= 24", "omit last uppercase symbol"),
    ("encode_symbol", "value == 63", "value == 64", "move terminal base64 symbol"),
    ("decode_symbol", "byte <= 90", "byte <= 89", "omit last uppercase symbol"),
    ("decode_symbol", "byte == 95", "byte == 47", "accept noncanonical alias"),
    ("legacy_mac_wire_offset", "i >= LEGACY_TOKEN_BYTES", "i > LEGACY_TOKEN_BYTES", "admit first out-of-range byte"),
    ("legacy_mac_wire_offset", "Some(LEGACY_MAC_DOMAIN_BYTES + i)", "Some(LEGACY_MAC_DOMAIN_BYTES - 1 + i)", "overlap domain terminator"),
)
EQUIVALENTS = (
    ("n < LEGACY_TOKEN_BYTES || n > LEGACY_TOKEN_BYTES",
     "n > LEGACY_TOKEN_BYTES || n < LEGACY_TOKEN_BYTES"),
    ("i >= LEGACY_TOKEN_BYTES", "LEGACY_TOKEN_BYTES <= i"),
)
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
NATIVE = {
    "fang_api_auth::tests::" + name for name in (
        "complete_urlsafe_encoding_and_scalar_alphabet",
        "fixed_profiles_reject_aliases",
        "keyed_storage_uses_full_tag_and_distinct_profile",
        "provider_generation_and_ephemeral_key",
        "legacy_digest_profile_has_exact_domain_offsets_and_full_tags",
        "generated_legacy_digest_uses_the_same_existing_provider",
    )
}
PROGRESS = r"(?:\[[ \t]*\d+[ \t]*/[ \t]*\d+[ \t]*\][ \t]*)*"
BAD_POSITIVE = re.compile(
    r"^[ \t]*" + PROGRESS + r"(?:error\b|fatal\b|FAILED\b|found\b[^\n]*\berrors?\b"
    r"|panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
    r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)",
    re.MULTILINE | re.IGNORECASE,
)


def provider_flags(mode):
    if mode not in ("isolated", "system"):
        raise AssertionError("invalid exact provider mode")
    return ["--@fang_openssl_backend//:mode=" + mode,
            "--strip=never",
            "--remote_download_regex=^bazel-out/[^/]+/bin/token_test_harness([.]verdict([.]axioms)?)?$"]


def build(directory, mode, negative=False):
    # The default root build checks the shared library and the independent
    # crate-with-tests. For each planted defect, let both actions finish even
    # if one rejects it first. Positive controls keep the ordinary build.
    flags = ["--keep_going"] if negative else []
    command = [
        "bazel", "build", *flags,
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        *provider_flags(mode), "//:fang_api_auth",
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


def positive_native(directory, mode):
    command = [
        "bazel", "test",
        "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
        "--sandbox_default_allow_network=false", "--color=no", "--curses=no",
        *provider_flags(mode), "--nocache_test_results", "--test_output=all", "//:token_test",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    observed = re.findall(r"^ok\s+(\S+)$", completed.stdout, re.MULTILINE)
    summaries = re.findall(r"^(\d+) passed, (\d+) failed$", completed.stdout, re.MULTILINE)
    candidates = re.findall(r"^[ \t]*" + PROGRESS + r"ok\s+(\S+)$", completed.stdout, re.MULTILINE | re.IGNORECASE)
    summary_candidates = re.findall(r"^[ \t]*" + PROGRESS + r"(\d+)[ \t]+passed,[ \t]+(\d+)[ \t]+failed\b[^\n]*$",
                                    completed.stdout, re.MULTILINE | re.IGNORECASE)
    if (completed.returncode != 0 or set(observed) != NATIVE
            or len(observed) != len(NATIVE) or summaries != [(str(len(NATIVE)), "0")]
            or candidates != observed or summary_candidates != summaries or BAD_POSITIVE.search(completed.stdout)):
        raise AssertionError("positive native token profile omitted or changed the exact six tests")
    print("All six actual native token profile tests passed", flush=True)
    return {"tests": sorted(observed), "passed": len(observed), "failed": 0,
            "log_sha256": hashlib.sha256(completed.stdout.encode()).hexdigest()}


def diagnostic_pattern(name):
    return (r"^error: `policy-" + re.escape(name) + r"`"
            + r" has goals that its tactic doesn't prove\n[ ]+--> src/policy\.rt:([1-9]\d*):([1-9]\d*)$")


FOOTER = r"^[ \t]*" + PROGRESS + r"found\b[^\n]*\berrors?\b[^\n]*$"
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
    canonical = list(re.finditer(r"^[ \t]*" + PROGRESS + r"error\b[^\n]*", text, re.MULTILINE | re.IGNORECASE))
    recognized = {item.start() for item in (*errors, *actions)}
    crash = re.search(
        r"\bfatal\b|^[ \t]*" + PROGRESS + r"(?:panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
        r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
        r"|\bcompiler panicked\b", text, re.IGNORECASE | re.MULTILINE)
    if (len(actions) != 3 or len(terminals) != 1 or terminals[0] is not actions[-1]
            or text[terminals[0].end():].strip() or crash
            or {item.start() for item in canonical} != recognized):
        raise AssertionError(f"incomplete or unrelated proof rejection for {name}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang_api_auth(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    owners, attributed, attributed_footers, locations = set(), [], [], {}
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
        locations[owner.group(1)] = [int(found[0].group(1)), int(found[0].group(2))]
        attributed.extend(action.end() + item.start() for item in found)
        attributed_footers.append(action.end() + footers[0].start())
    if (owners != {"//:fang_api_auth", "//:fang_api_auth.tests"} or len(matches) != 2
            or attributed != [item.start() for item in matches]
            or attributed_footers != [item.start() for item in
                re.finditer(FOOTER, text, re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError(f"diagnostics or count-like footers escaped exact owner attribution for {name}")
    return locations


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
        ("repeated theorem owner", original.replace("//:fang_api_auth.tests", "//:fang_api_auth"), 1),
        ("fatal", before_terminal("fatal error: synthetic rejection-control crash"), 1),
        ("panic", before_terminal("thread 'main' panicked at synthetic checker control"), 1),
        ("unrelated error", before_terminal("error: synthetic unrelated error"), 1),
        ("progress-prefixed error", before_terminal("[8 / 9] error: synthetic unrelated error"), 1),
        ("progress-prefixed count", before_terminal("[8 / 9] found 2 errors"), 1),
        ("progress-prefixed fatal", before_terminal("[8 / 9] thread main panicked at synthetic control"), 1),
        ("progress-prefixed upper error", before_terminal("[8 / 9] ERROR: synthetic unrelated action"), 1),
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
    return [description for description, _, _ in bad]


def association(mode):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    base = os.environ.get("PR_BASE", "")
    if (head != os.environ["EXPECTED_HEAD"] or not re.fullmatch(r"[0-9a-f]{40}", head)
            or (base and not re.fullmatch(r"[0-9a-f]{40}", base))
            or os.environ["RATTLE_COMMIT"] != PIN
            or subprocess.check_output(["bazel", "--version"], text=True).strip() != "bazel 9.3.1"):
        raise AssertionError("wrong exact proof/mutation association")
    provider_flags(mode)
    return {"head": head, "base": base, "rattle": PIN, "bazel": "9.3.1", "provider": mode}


def main():
    if len(sys.argv) != 4 or sys.argv[1] not in ("native", "mutations"):
        raise SystemExit("usage: check_policy_proofs.py native|mutations PROVIDER REPORT.json")
    action, mode, report_path = sys.argv[1:]
    report = association(mode)
    def write_report():
        Path(report_path).write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    if action == "native":
        report["native"] = positive_native(PACKAGE, mode)
        write_report()
        return
    snapshot = subprocess.check_output(
        ["git", "archive", report["head"]], cwd=ROOT, timeout=60,
    )
    report.update(archive_sha256=hashlib.sha256(snapshot).hexdigest(),
                  positive=[], negative=[])
    with tempfile.TemporaryDirectory(prefix="fang-api-auth-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        work = work / "packages" / "fang-api-auth"
        bounds = work / BOUNDS
        original = bounds.read_bytes().decode("utf-8")
        report["original_policy_sha256"] = hashlib.sha256(original.encode()).hexdigest()
        def rewrite(value):
            blob = value.encode("utf-8")
            bounds.write_bytes(blob)
            if bounds.read_bytes() != blob:
                raise AssertionError("written exact mutation source differs from intended bytes")
            return hashlib.sha256(blob).hexdigest()
        def positive(label, value):
            digest = rewrite(value)
            run = build(work, mode)
            if run.returncode != 0 or BAD_POSITIVE.search(run.stdout):
                raise AssertionError("positive guard did not prove: " + label)
            native = positive_native(work, mode)
            report["positive"].append({"case": label, "source_sha256": digest,
                "proof_log_sha256": hashlib.sha256(run.stdout.encode()).hexdigest(), "native": native})
        try:
            positive("baseline", original)
            for index, (old, new) in enumerate(EQUIVALENTS):
                positive("equivalent-" + str(index+1), replace_one(original, old, new))
            for index, (name, old, new, description) in enumerate(CASES):
                digest = rewrite(replace_one(original, old, new))
                print(f"{name} ({description}): {old!r} -> {new!r}", flush=True)
                run = build(work, mode, negative=True)
                owners = require_rejection(run, name)
                if index == 0:
                    report["actual_log_controls"] = rejection_controls(run, name)
                report["negative"].append({"case": name, "description": description,
                    "source_sha256": digest, "exit": run.returncode, "owners": owners,
                    "proof_log_sha256": hashlib.sha256(run.stdout.encode()).hexdigest()})
                print(f"both production and test theorem reject {name}: {description}", flush=True)
                rewrite(original)
            positive("restored", original)
            if bounds.read_bytes() != original.encode("utf-8"):
                raise AssertionError("restored source bytes differ")
        finally:
            rewrite(original)
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)
    write_report()


if __name__ == "__main__":
    main()
