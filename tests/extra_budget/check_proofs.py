"""Hosted-only rejection controls for the production HTTP/1 extra budget scalars.

Do not infer a semantics failure from a failed build alone. All edits are
isolated in one temporary source snapshot of the exact checked-out commit.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parents[2]
BOUNDS = Path("src/pool/extra_budget/extra_policy.rt")
INPUTS = (".bazelversion", "BUILD.bazel", "MODULE.bazel", "src", "proofs", "specs")
CASES = (
    ("reserve", "if !allow || limit > MAX_EXTRA { return None; }",
     "if limit > MAX_EXTRA { return None; }"),
    ("reserve", "if !allow || limit > MAX_EXTRA { return None; }",
     "if !allow || limit > MAX_EXTRA + 1 { return None; }"),
    ("reserve", "if sum >= limit as u128 { return None; }",
     "if sum > limit as u128 { return None; }"),
    ("reserve", "let sum = selected as u128 + other as u128;\n    if sum >= limit",
     "let sum = selected as u128;\n    if sum >= limit"),
    ("reserve", "Some(selected + 1)\n}", "Some(selected)\n}"),
    ("refund", "if sum > MAX_EXTRA as u128 || selected == 0",
     "if sum > (MAX_EXTRA as u128) + 1 || selected == 0"),
    ("refund", "if sum > MAX_EXTRA as u128 || selected == 0",
     "if sum > MAX_EXTRA as u128 || selected <= 1"),
    ("refund", "let sum = selected as u128 + other as u128;\n    if sum > MAX_EXTRA",
     "let sum = selected as u128;\n    if sum > MAX_EXTRA"),
    ("refund", "Some(selected - 1)\n}", "Some(selected)\n}"),
    ("combine", "if total > MAX_EXTRA as u128 { return None; }",
     "if total >= MAX_EXTRA as u128 { return None; }"),
    ("completion_charge", "if server_body_limit > 67108864 || body > server_body_limit { return None; }",
     "if server_body_limit >= 67108864 || body > server_body_limit { return None; }"),
    ("completion_charge", "if server_body_limit > 67108864 || body > server_body_limit { return None; }",
     "if server_body_limit > 67108864 || body >= server_body_limit { return None; }"),
    ("completion_charge", "Some(body + body + 16512)", "Some(body + 16512)"),
    ("completion_charge", "Some(body + body + 16512)", "Some(body + body + 16511)"),
    ("reserve_bytes", "if aggregate > limit as u128 { return None; }",
     "if aggregate >= limit as u128 { return None; }"),
    ("reserve_bytes", "let aggregate = charged as u128 + amount as u128;",
     "let aggregate = charged as u128;"),
    ("refund_bytes", "if amount > charged { return None; }",
     "if amount >= charged { return None; }"),
    ("refund_bytes", "Some(charged - amount)", "Some(charged)"),
    ("next_nonce", "if last == u64::MAX { return None; }",
     "if last >= u64::MAX - 1 { return None; }"),
    ("next_nonce", "Some(last + 1)", "Some(last)"),
    ("append_within", "total <= cap as u128", "total < cap as u128"),
    ("append_within", "let total = used as u128 + addition as u128;",
     "let total = used as u128;"),
    ("may_advance", "if cancelled { return false; }", "if cancelled { return true; }"),
    ("may_advance", "if publishing { pending && !ready }", "if publishing { !ready }"),
    ("may_advance", "else { ready && !pending }", "else { !pending }"),
)
EQUIVALENT = ("if !allow || limit > MAX_EXTRA { return None; }",
              "if limit > MAX_EXTRA || !allow { return None; }")
COMPLETION_EQUIVALENT = (
    "if server_body_limit > 67108864 || body > server_body_limit { return None; }",
    "if body > server_body_limit || server_body_limit > 67108864 { return None; }",
)
STATE_EQUIVALENT = (
    "if publishing { pending && !ready } else { ready && !pending }",
    "if !publishing { ready && !pending } else { pending && !ready }",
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
        "//:fang",
    ]
    completed = subprocess.run(
        command, cwd=directory, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, timeout=1200,
    )
    print(completed.stdout, flush=True)
    return completed


def test(directory, evidence=None):
    # Use the same explicit cached-output materialization, uncached native
    # test, configured graph association and exact byte comparison as the
    # readiness identity positives. -I does not import from this directory.
    checker = runpy.run_path(str(ROOT / "tests/readiness_identity/check_proofs.py"))
    return checker["test"](directory, evidence=evidence)


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError(f"mutation anchor {old!r} is not unique")
    return source.replace(old, new, 1)


def require_rejection(run, name):
    diagnostic = (
        r"^error: `pool-extra_budget-extra_policy-" + re.escape(name) + r"`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/pool/extra_budget/extra_policy\.rt:([1-9]\d*):([1-9]\d*)$"
    )
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(diagnostic, text, re.MULTILINE))
    if (run.returncode != 1 or not matches
            or [item.start() for item in matches] != [item.start() for item in errors]):
        raise AssertionError(f"no targeted production proof rejection for {name}")

    # The exact pinned Bazel/compiler output has two failing RattleTheorem
    # actions, each followed by its own diagnostic block and counted footer,
    # then one terminal build failure. Neither undelimited compiler output
    # nor a crash/other action can stand in for the genuine same-target error.
    action_errors = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    recognized = {item.start() for item in [*errors, *action_errors]}
    if (any(item.start() not in recognized for item in
            re.finditer(r"^[ \t]*error:", text, re.MULTILINE | re.IGNORECASE))
            or re.search(r"^[ \t]*(?:fatal(?:\s+error\b|:)|panic(?:ked)?\b|internal (?:compiler )?error\b"
                         r"|segmentation fault\b|killed\b|traceback \(most recent call last\):"
                         r"|thread .+ panicked at\b|exception in thread\b)",
                         text, re.MULTILINE | re.IGNORECASE)):
        raise AssertionError(f"unrelated compiler or fatal error for {name}")

    terminal = "ERROR: Build did NOT complete successfully"
    terminals = [item for item in action_errors if item.group() == terminal]
    if (len(terminals) != 1 or not action_errors or action_errors[-1] is not terminals[0]
            or text[terminals[0].end():].strip()):
        raise AssertionError(f"missing, repeated or nonfinal terminal build summary for {name}")

    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$"
    )
    footer_pattern = r"^found\b.*\berrors?$"
    owners = {}
    attributed = []
    attributed_footers = []
    for index, error in enumerate(action_errors[:-1]):
        owner = owner_pattern.fullmatch(error.group())
        if not owner:
            raise AssertionError(f"unrelated theorem/action rejection for {name}")
        tag = owner.group(1)
        if tag in owners:
            raise AssertionError(f"repeated theorem/action owner for {name}")
        segment = text[error.end():action_errors[index + 1].start()]
        found = list(re.finditer(diagnostic, segment, re.MULTILINE))
        footers = list(re.finditer(footer_pattern, segment, re.MULTILINE))
        if len(found) != 1:
            raise AssertionError(f"missing or repeated exact owner diagnostic for {name}: {tag}")
        expected_footer = f"found {len(found)} " + ("error" if len(found) == 1 else "errors")
        if (len(footers) != 1 or footers[0].group() != expected_footer
                or footers[0].start() < found[-1].end()):
            raise AssertionError(f"missing, miscounted or misplaced diagnostic footer for {name}: {tag}")
        owners[tag] = len(found)
        attributed.extend(error.end() + item.start() for item in found)
        attributed_footers.append(error.end() + footers[0].start())

    if set(owners) != {"//:fang", "//:fang.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    if (attributed != [item.start() for item in matches] or sum(owners.values()) != 2 or len(matches) != 2
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, text, re.MULTILINE)]):
        raise AssertionError(f"compiler diagnostics or footers escaped recognized action attribution for {name}")
    return dict(sorted(owners.items()))


def diagnostic_controls():
    # Finite checker controls only. They never substitute for the actual
    # mutated compiler actions. Accept both owner orderings and independently
    # single-diagnostic owner blocks, not a global count or a build failure alone.
    method = "reserve"
    error = ("error: `pool-extra_budget-extra_policy-reserve` has goals that its tactic doesn't prove\n"
             "  --> src/pool/extra_budget/extra_policy.rt:10:1\n")
    other_locus = error.replace(":10:1", ":11:1")
    summary = "ERROR: Build did NOT complete successfully\n"

    def action(owner, body=error, footer="found 1 error\n"):
        return (f"ERROR: /tmp/fixture/BUILD.bazel:3:15: Checking the theorem of {owner} failed: "
                f"(Exit 1): rattle failed: error executing RattleTheorem command "
                f"(from _library rule target {owner}) fixture-executable\n" + body + footer)

    production = action("//:fang")
    tested = action("//:fang.tests")
    valid = production + tested + summary
    alternate = tested + production + summary
    counted = action("//:fang", error + other_locus, "found 2 errors\n") + tested + summary

    def completed(log, code=1):
        return subprocess.CompletedProcess(args=[], returncode=code, stdout=log)

    for good in (valid, alternate):
        require_rejection(completed(good), method)
    bad = (
        ("wrong exit", valid, 0, "targeted production proof"),
        ("wrong exit 2", valid, 2, "targeted production proof"),
        ("killed exit", valid, 137, "targeted production proof"),
        ("two locations one owner", counted, 1, "repeated exact owner diagnostic"),
        ("two locations test owner", production + action("//:fang.tests", error + other_locus, "found 2 errors\n") + summary, 1,
         "repeated exact owner diagnostic"),
        ("wrong source", valid.replace("src/pool/extra_budget/extra_policy.rt", "src/unrelated.rt", 1), 1,
         "targeted production proof"),
        ("outside action", error + valid, 1, "escaped recognized"),
        ("unattributed footer", "found 1 error\n" + valid, 1, "escaped recognized"),
        ("after terminal", valid + error, 1, "terminal build summary"),
        ("action after terminal", production + summary + tested, 1, "terminal build summary"),
        ("missing terminal", production + tested, 1, "terminal build summary"),
        ("duplicate terminal", valid + summary, 1, "terminal build summary"),
        ("nonblank after terminal", valid + "INFO: unrelated trailing output\n", 1, "terminal build summary"),
        ("missing test owner", production + summary, 1, "both production and test"),
        ("missing production owner", tested + summary, 1, "both production and test"),
        ("duplicate owner", production + production + tested + summary, 1, "repeated theorem/action owner"),
        ("unrelated action", action("//:unrelated") + valid, 1, "unrelated theorem/action"),
        ("unrelated compiler diagnostic", valid.replace(error, "error: unexpected compiler diagnostic\n"
                                                         "  --> src/pool/extra_budget/extra_policy.rt:10:1\n", 1),
         1, "targeted production proof"),
        ("unrelated capitalized diagnostic", "Error: unexpected compiler failure\n" + valid, 1,
         "unrelated compiler or fatal"),
        ("fatal inside action", production + "fatal: compiler crashed\n" + tested + summary,
         1, "unrelated compiler or fatal"),
        ("missing footer", action("//:fang", footer="") + tested + summary, 1, "diagnostic footer"),
        ("wrong footer", action("//:fang", footer="found 2 errors\n") + tested + summary, 1,
         "diagnostic footer"),
        ("duplicate footer", action("//:fang", footer="found 1 error\nfound 1 error\n") + tested + summary,
         1, "diagnostic footer"),
        ("diagnostic after footer", production + other_locus + tested + summary, 1, "repeated exact owner diagnostic"),
        ("repeated diagnostic location", action("//:fang", error + error, "found 2 errors\n") + tested + summary,
         1, "repeated exact owner diagnostic"),
    )
    for label, log, code, reason in bad:
        try:
            require_rejection(completed(log, code), method)
        except AssertionError as rejected:
            if reason not in str(rejected):
                raise AssertionError("diagnostic fixture rejected for the wrong reason: " + label) from rejected
        else:
            raise AssertionError("diagnostic fixture accepted: " + label)
    require_rejection(completed(valid), method)
    print(f"{len(bad)} exact diagnostic-attribution defects refused; clean, reordered and restored "
          "fixtures accepted (no compiler action run)", flush=True)

def main(report_path=None):
    diagnostic_controls()
    snapshot = subprocess.check_output(
        ["git", "archive", "HEAD", "--", *INPUTS], cwd=ROOT, timeout=60,
    )
    receipt = {"schema": 1, "role": "extra-budget", "policy": BOUNDS.as_posix(),
               "snapshot_sha256": hashlib.sha256(snapshot).hexdigest(),
               "diagnostic_controls": True, "mutations": []}
    with tempfile.TemporaryDirectory(prefix="fang-extra-budget-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(snapshot), mode="r:") as archive:
            archive.extractall(work, filter="data")
        bounds = work / BOUNDS
        original_bytes = bounds.read_bytes()
        original = original_bytes.decode("utf-8")
        receipt["original_policy_sha256"] = hashlib.sha256(original_bytes).hexdigest()

        def require_snapshot(expected):
            if bounds.read_bytes() != expected:
                raise AssertionError("extra budget fixture bytes differ from the expected snapshot")

        def install(expected):
            bounds.write_bytes(expected)
            require_snapshot(expected)

        def positive(slot, expected):
            require_snapshot(expected)
            built = build(work)
            if built.returncode != 0:
                raise AssertionError("extra budget positive guard did not prove")
            require_snapshot(expected)
            passed = {"policy_sha256": hashlib.sha256(expected).hexdigest(),
                      "build_exit": built.returncode,
                      "build_decoded_log_sha256": hashlib.sha256(built.stdout.encode("utf-8")).hexdigest()}
            if test(work, evidence=passed).returncode != 0:
                raise AssertionError("extra budget positive guard did not pass actual native tests")
            require_snapshot(expected)
            receipt[slot] = passed

        try:
            equivalent_bytes = replace_one(original, *EQUIVALENT).encode("utf-8")
            install(equivalent_bytes)
            positive("equivalent", equivalent_bytes)
            print("equivalent extra budget guard accepted by native tests", flush=True)
            admission = replace_one(original, *COMPLETION_EQUIVALENT)
            completion_equivalent_bytes = replace_one(admission, *STATE_EQUIVALENT).encode("utf-8")
            install(completion_equivalent_bytes)
            positive("completion_equivalent", completion_equivalent_bytes)
            print("equivalent completion admission accepted by native tests", flush=True)
            install(original_bytes)
            for index, (name, old, new) in enumerate(CASES):
                mutated = replace_one(original, old, new).encode("utf-8")
                install(mutated)
                print(f"{name}: {old!r} -> {new!r}", flush=True)
                rejected = build(work, negative=True)
                owner_diagnostics = require_rejection(rejected, name)
                require_snapshot(mutated)
                receipt["mutations"].append({
                    "index": index, "name": name, "policy_sha256": hashlib.sha256(mutated).hexdigest(),
                    "compiler_exit": rejected.returncode, "owners": sorted(owner_diagnostics),
                    "owner_diagnostics": owner_diagnostics, "diagnostic_count": sum(owner_diagnostics.values()),
                    "decoded_log_sha256": hashlib.sha256(rejected.stdout.encode("utf-8")).hexdigest(),
                })
                print(f"both production and test theorem reject {name}: {old!r}", flush=True)
                install(original_bytes)
            positive("restored", original_bytes)
            print("restored original extra budget accepted by native tests", flush=True)
        finally:
            try:
                install(original_bytes)
            finally:
                subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)
    if report_path is not None:
        with report_path.open("x", encoding="utf-8") as file:
            file.write(json.dumps(receipt, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard-report", type=Path)
    main(parser.parse_args().shard_report)
