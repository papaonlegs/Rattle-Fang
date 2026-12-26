"""Hosted exact scalar queue controls; no unrelated failure is a witness."""
import io
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
SOURCE = Path("src/queue_policy.rt")
LIBRARY = "fang_password"
CASES = (
    ("slot_limit", "workers > 8", "workers >= 8"),
    ("slot_limit", "queued < 1", "queued < 2"),
    ("slot_limit", "queued > MAX_QUEUED", "queued >= MAX_QUEUED"),
    ("slot_limit", "Some(workers as usize + queued)", "Some(queued)"),
    ("valid_budget", "1 <= bytes && bytes <= MAX_CREDENTIAL_BYTES", "0 <= bytes && bytes <= MAX_CREDENTIAL_BYTES"),
    ("valid_budget", "bytes <= MAX_CREDENTIAL_BYTES", "bytes < MAX_CREDENTIAL_BYTES"),
    ("queue_room", "queued < maximum", "queued <= maximum"),
    ("charge", "sum > limit as u128", "sum >= limit as u128"),
    ("charge", "let sum = used as u128 + offered as u128;", "let sum = used as u128;"),
    ("refund", "amount > used", "amount >= used"),
    ("refund", "Some(used - amount)", "Some(used)"),
    ("next_generation", "current == u64::MAX", "current >= u64::MAX - 1"),
    ("same_generation", "current == requested", "current <= requested"),
    ("pending_total", "let sum = queued as u128 + preparing as u128;", "let sum = queued as u128;"),
    ("pending_total", "let sum = queued as u128 + preparing as u128;", "let sum = preparing as u128;"),
    ("pending_total", "if sum > MAX_QUEUED as u128 { return None; }",
     "if sum >= MAX_QUEUED as u128 { return None; }"),
    ("pending_total", "if sum > MAX_QUEUED as u128 { return None; }",
     "if sum > (MAX_QUEUED as u128) + 1 { return None; }"),
    ("pending_total", "if sum > MAX_QUEUED as u128 { return None; }\n    Some(sum as usize)",
     "if sum > MAX_QUEUED as u128 { return None; }\n    Some(queued)"),
)
EQUIVALENTS = (
    ("sum > limit as u128", "(limit as u128) < sum"),
    ("if sum > MAX_QUEUED as u128 { return None; }",
     "if (MAX_QUEUED as u128) < sum { return None; }"),
)


def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError("ambiguous semantic queue mutation anchor")
    return source.replace(old, new, 1)


def build(root, negative=False):
    args = ["bazel", "build", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
            "--@fang_openssl_backend//:mode=isolated", "--sandbox_default_allow_network=false",
            "--color=no", "--curses=no"]
    if negative:
        args.append("--keep_going")
    args.extend(["//:" + LIBRARY, "//:" + LIBRARY + ".tests"])
    run = subprocess.run(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, timeout=900)
    print(run.stdout, flush=True)
    return run


def native(root):
    args = ["bazel", "test", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
            "--@fang_openssl_backend//:mode=isolated", "--sandbox_default_allow_network=false",
            "--color=no", "--curses=no", "--nocache_test_results",
            "--test_output=all", "//:password_test"]
    run = subprocess.run(args, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, timeout=1200)
    print(run.stdout, flush=True)
    return run


def require_rejection(run, name):
    diagnostic = (
        r"^error: `queue_policy-" + re.escape(name) + r"`"
        + r" has goals that its tactic doesn't prove\n[ ]+--> src/queue_policy\.rt:([1-9]\d*):([1-9]\d*)$"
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
        r"^ERROR: .*Checking the theorem of (//:fang_password(?:\.tests)?) failed: "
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

    if set(owners) != {"//:fang_password", "//:fang_password.tests"}:
        raise AssertionError(f"both production and test theorem must reject {name}: {sorted(owners)}")
    if (attributed != [item.start() for item in matches] or sum(owners.values()) != 2 or len(matches) != 2
            or attributed_footers != [item.start() for item in
                                     re.finditer(footer_pattern, text, re.MULTILINE)]):
        raise AssertionError(f"compiler diagnostics or footers escaped recognized action attribution for {name}")


def diagnostic_controls():
    # Finite checker controls only. They never substitute for the actual
    # mutated compiler actions. Accept both owner orderings and independently
    # single-diagnostic owner blocks, not a global count or a build failure alone.
    method = "pending_total"
    error = ("error: `queue_policy-pending_total` has goals that its tactic doesn't prove\n"
             "  --> src/queue_policy.rt:10:1\n")
    other_locus = error.replace(":10:1", ":11:1")
    summary = "ERROR: Build did NOT complete successfully\n"

    def action(owner, body=error, footer="found 1 error\n"):
        return (f"ERROR: /tmp/fixture/BUILD.bazel:3:15: Checking the theorem of {owner} failed: "
                f"(Exit 1): rattle failed: error executing RattleTheorem command "
                f"(from _library rule target {owner}) fixture-executable\n" + body + footer)

    production = action("//:fang_password")
    tested = action("//:fang_password.tests")
    valid = production + tested + summary
    alternate = tested + production + summary
    counted = action("//:fang_password", error + other_locus, "found 2 errors\n") + tested + summary

    def completed(log, code=1):
        return subprocess.CompletedProcess(args=[], returncode=code, stdout=log)

    for good in (valid, alternate):
        require_rejection(completed(good), method)
    bad = (
        ("wrong exit", valid, 0, "targeted production proof"),
        ("wrong exit 2", valid, 2, "targeted production proof"),
        ("killed exit", valid, 137, "targeted production proof"),
        ("two locations one owner", counted, 1, "repeated exact owner diagnostic"),
        ("two locations test owner", production + action("//:fang_password.tests", error + other_locus, "found 2 errors\n") + summary, 1,
         "repeated exact owner diagnostic"),
        ("wrong source", valid.replace("src/queue_policy.rt", "src/unrelated.rt", 1), 1,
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
                                                         "  --> src/queue_policy.rt:10:1\n", 1),
         1, "targeted production proof"),
        ("unrelated capitalized diagnostic", "Error: unexpected compiler failure\n" + valid, 1,
         "unrelated compiler or fatal"),
        ("fatal inside action", production + "fatal: compiler crashed\n" + tested + summary,
         1, "unrelated compiler or fatal"),
        ("missing footer", action("//:fang_password", footer="") + tested + summary, 1, "diagnostic footer"),
        ("wrong footer", action("//:fang_password", footer="found 2 errors\n") + tested + summary, 1,
         "diagnostic footer"),
        ("duplicate footer", action("//:fang_password", footer="found 1 error\nfound 1 error\n") + tested + summary,
         1, "diagnostic footer"),
        ("diagnostic after footer", production + other_locus + tested + summary, 1, "repeated exact owner diagnostic"),
        ("repeated diagnostic location", action("//:fang_password", error + error, "found 2 errors\n") + tested + summary,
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

def main():
    diagnostic_controls()
    with tempfile.TemporaryDirectory(prefix="fang-password-queue-policy-") as directory:
        root = Path(directory)
        archive = subprocess.run(["git", "archive", "HEAD"], cwd=REPO, check=True,
                                 stdout=subprocess.PIPE, timeout=60).stdout
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(root, filter="data")
        package = root / "packages" / "fang-password"
        source = package / SOURCE
        original = source.read_text(encoding="utf-8")
        try:
            for equivalent in EQUIVALENTS:
                source.write_text(replace_one(original, *equivalent), encoding="utf-8")
                if build(package).returncode != 0 or native(package).returncode != 0:
                    raise AssertionError("equivalent exact queue bound did not prove and pass native tests")
                print("Equivalent queue predicate and uncached native tests accepted", flush=True)
                source.write_text(original, encoding="utf-8")
            for name, old, new in CASES:
                source.write_text(replace_one(original, old, new), encoding="utf-8")
                require_rejection(build(package, negative=True), name)
                print("Both production and test theorem reject " + name + ": " + new, flush=True)
                source.write_text(original, encoding="utf-8")
            if (build(package).returncode != 0 or native(package).returncode != 0
                    or source.read_text(encoding="utf-8") != original):
                raise AssertionError("restored positive queue proof failed")
            print("Restored original queue predicates and uncached native tests accepted", flush=True)
        finally:
            source.write_text(original, encoding="utf-8")
            subprocess.run(["bazel", "shutdown"], cwd=package, check=False, timeout=60)


if __name__ == "__main__":
    main()
