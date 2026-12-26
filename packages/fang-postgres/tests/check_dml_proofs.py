"""Hosted exact semantic DML proof failures and uncached native positives."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

PACKAGE = Path(__file__).resolve().parents[1]
ROOT = PACKAGE.parents[1]
PIN = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
CASES = (
    ("dml", "ordered_range", "minimum <= maximum\n}", "minimum < maximum\n}"),
    ("dml", "affected_range", "minimum <= rows && rows <= maximum", "minimum < rows && rows <= maximum"),
    ("dml", "affected_range", "minimum <= rows && rows <= maximum", "minimum <= rows && rows < maximum"),
    ("dml", "decimal_width", "size >= 1 && size <= 20", "size <= 20"),
    ("dml", "decimal_width", "size >= 1 && size <= 20", "size >= 1 && size < 20"),
    ("dml", "canonical_lead", "first != b'0' || size == 1", "first != b'0'"),
    ("dml", "canonical_lead", "first != b'0' || size == 1", "true"),
    ("dml", "decimal_digit", "if byte < b'0' || byte > b'9'", "if byte <= b'0' || byte > b'9'"),
    ("dml", "decimal_digit", "if byte < b'0' || byte > b'9'", "if byte < b'0' || byte >= b'9'"),
    ("dml", "decimal_step", "if digit > 9 { return None; }", "if digit >= 9 { return None; }"),
    ("dml", "decimal_step", "value as u128 * 10 + digit as u128", "value as u128 * 9 + digit as u128"),
    ("dml", "decimal_step", "if next > u64::MAX as u128", "if next >= u64::MAX as u128"),
    ("dml", "insert_rows", "if tag == b\"INSERT 0 0\".as_slice() { return Some(0); }", "if tag == b\"INSERT 1 0\".as_slice() { return Some(0); }"),
    ("dml", "insert_rows", "if tag == b\"INSERT 0 1\".as_slice() { return Some(1); }", "if tag == b\"INSERT 0 1\".as_slice() { return Some(0); }"),
    ("dml", "delete_prefix", "tag.starts_with(b\"DELETE \")", "tag.starts_with(b\"DELETE\")"),
    ("dml", "decimal_count", "if !canonical_lead(first, digits.len()) { return None; }", "if first == b'0' { return None; }"),
    ("dml", "decimal_count", "value = decimal_step(value, decimal_digit(*byte)?)?;", "value = decimal_step(0, decimal_digit(*byte)?)?;"),
    ("dml", "valid", "DmlPolicy::Delete { minimum, maximum } => ordered_range(minimum, maximum)", "DmlPolicy::Delete { minimum, maximum } => ordered_range(maximum, minimum)"),
    ("dml", "accepts", "DmlPolicy::InsertOne => rows <= 1", "DmlPolicy::InsertOne => rows <= 2"),
    ("dml", "parse", "decimal_count(&tag[7..])?", "decimal_count(&tag[6..])?"),
    ("dml", "parse", "if !accepts(policy, rows) { return None; }", "if !accepts(policy, rows) { return Some(rows); }"),
    ("connection", "impl-Session-T-query_dml_with_timeout", "if !dml::valid(policy) || !crate::protocol::command_success_status(expected_status)", "if !crate::protocol::command_success_status(expected_status)"),
    ("connection", "impl-Session-T-query_dml_with_timeout", "if !dml::valid(policy) || !crate::protocol::command_success_status(expected_status)", "if !dml::valid(policy)"),
    ("connection", "impl-Session-T-require_dml", "if crate::protocol::command_ack(described_rows, actual, expected_status)", "if crate::protocol::command_ack(false, actual, expected_status)"),
    ("connection", "impl-Session-T-require_dml", "if crate::protocol::command_ack(described_rows, actual, expected_status)", "if crate::protocol::command_ack(described_rows, actual, actual)"),
    ("connection", "impl-Session-T-require_dml", "&& answer.rows.is_empty() && answer.columns.is_empty()", "&& answer.rows.is_empty()"),
    ("connection", "impl-Session-T-require_dml", "if dml::accepts(policy, rows) { return Ok(rows); }\n                }\n            }\n        }\n        self.stream = None;", "if dml::accepts(policy, rows) { return Ok(rows); }\n                }\n            }\n        }"),
    ("connection", "impl-Session-T-query_dml_with_timeout", "Ok(DmlResult { affected_rows: rows, status: self.status })", "Ok(DmlResult { affected_rows: rows, status: TransactionStatus::Failed })"),
)
EQUIVALENTS = (
    ("dml", "minimum <= rows && rows <= maximum", "rows <= maximum && minimum <= rows"),
    ("dml", "size >= 1 && size <= 20", "size <= 20 && size >= 1"),
)

TERMINAL = "ERROR: Build did NOT complete successfully"
FOOTER = r"^[ \t]*found\b[^\n]*\berrors?\b[^\n]*$"

def replace_one(source, old, new):
    if old == new or source.count(old) != 1:
        raise AssertionError("missing or repeated mutation anchor")
    return source.replace(old, new, 1)


def run(directory, command, target, negative=False):
    opts = ["--keep_going"] if negative else []
    if command == "test":
        opts += ["--nocache_test_results", "--test_output=all"]
    return subprocess.run(
        ["bazel", command, *opts, "--color=no", "--curses=no",
         "--sandbox_default_allow_network=false", "--override_module=rattle=" + os.environ["RATTLE_WORKSPACE"],
         target], cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=1200)


def successful(directory, case):
    build = run(directory, "build", "//:fang_postgres")
    if build.returncode != 0:
        print(build.stdout, flush=True)
        raise AssertionError(case + ": clean production/theorem build failed")
    native = run(directory, "test", "//:protocol_test")
    print(native.stdout, flush=True)
    names = re.findall(r"^ok\s+(fang_postgres::\S+)$", native.stdout, re.MULTILINE)
    summaries = re.findall(r"^(\d+) passed, (\d+) failed$", native.stdout, re.MULTILINE)
    required = {"fang_postgres::dml::dml_scalar_edges", "fang_postgres::dml::strict_dml_tag_grammar"}
    if (native.returncode or not required.issubset(names) or len(names) != len(set(names))
            or summaries != [(str(len(names)), "0")] or re.search(r"^FAILED\s", native.stdout, re.MULTILINE)):
        raise AssertionError(case + ": uncached native DML controls did not execute")
    print(case + ": accepted; actual uncached native DML tests passed", flush=True)
    return {"case": case, "native_count": len(names), "log_sha256": hashlib.sha256(native.stdout.encode()).hexdigest()}


def diagnostic(module, name):
    return (r"^error: `" + re.escape(module + "-" + name) +
            r"` has goals that its tactic doesn't prove\n[ ]+--> src/" + re.escape(module) + r"\.rt:([1-9]\d*):([1-9]\d*)$")


def require_rejection(run, module, name):
    pattern = diagnostic(module, name)
    text = run.stdout
    errors = list(re.finditer(r"^error: .*", text, re.MULTILINE))
    matches = list(re.finditer(pattern, text, re.MULTILINE))
    actions = list(re.finditer(r"^ERROR: .*", text, re.MULTILINE))
    terminals = [item for item in actions if item.group() == TERMINAL]
    canonical = list(re.finditer(r"^[ \t]*error\b[^\n]*", text, re.MULTILINE | re.IGNORECASE))
    recognized = {item.start() for item in (*errors, *actions)}
    crash = re.search(r"\bfatal\b|^[ \t]*(?:panic(?:ked)?\b|thread .+ panicked\b|internal (?:compiler )?error\b"
                      r"|segmentation fault\b|killed\b|traceback \(most recent call last\):|exception in thread\b)"
                      r"|\bcompiler panicked\b", text, re.IGNORECASE | re.MULTILINE)
    if (run.returncode != 1 or len(matches) != 2 or [m.start() for m in matches] != [m.start() for m in errors]
            or len(actions) != 3 or len(terminals) != 1 or terminals[0] is not actions[-1]
            or text[terminals[0].end():].strip() or crash
            or {m.start() for m in canonical} != recognized):
        raise AssertionError("incomplete or unrelated proof rejection")
    owner_pattern = re.compile(
        r"^ERROR: .*Checking the theorem of (//:fang_postgres(?:\.tests)?) failed: "
        r"\(Exit 1\): rattle failed: error executing RattleTheorem command"
        r" \(from _library rule target \1\)(?: .*)?$")
    owners, positions, count_positions = {}, [], []
    for index, action in enumerate(actions[:-1]):
        owner = owner_pattern.fullmatch(action.group())
        if not owner or owner.group(1) in owners:
            raise AssertionError("unattributed, repeated or non-exact theorem action")
        segment = text[action.end():actions[index + 1].start()]
        found = list(re.finditer(pattern, segment, re.MULTILINE))
        footers = list(re.finditer(FOOTER, segment, re.MULTILINE | re.IGNORECASE))
        if (len(found) != 1 or len(footers) != 1 or footers[0].group() != "found 1 error"
                or footers[0].start() < found[0].end()):
            raise AssertionError("missing or repeated attributed semantic diagnostic/footer")
        owners[owner.group(1)] = [int(found[0].group(1)), int(found[0].group(2))]
        positions.append(action.end() + found[0].start())
        count_positions.append(action.end() + footers[0].start())
    if (set(owners) != {"//:fang_postgres", "//:fang_postgres.tests"}
            or positions != [m.start() for m in matches]
            or count_positions != [m.start() for m in re.finditer(FOOTER, text, re.MULTILINE | re.IGNORECASE)]):
        raise AssertionError("incomplete exact dual-owner diagnostic attribution")
    return owners


def rejection_controls(run, module, name):
    original = run.stdout
    diag = re.search(diagnostic(module, name), original, re.MULTILINE)
    counts = list(re.finditer(FOOTER, original, re.MULTILINE | re.IGNORECASE))
    if diag is None or len(counts) != 2:
        raise AssertionError("no actual diagnostic/control fixture")
    a, b = counts
    terminal = original.rindex(TERMINAL)
    def drop(item):
        return original[:item.start()] + original[item.end():]
    def before_terminal(line):
        return original[:terminal] + line + "\n" + original[terminal:]
    variants = [
        (drop(diag), 1),
        (original[:diag.end()] + "\n" + diag.group() + original[diag.end():], 1),
        (original.replace("failed: (Exit 1): rattle failed:", "failed: (Exit 2): rattle failed:", 1), 1),
        (original.replace("//:fang_postgres.tests", "//:fang_postgres"), 1),
        (before_terminal("fatal error: planted control"), 1),
        (before_terminal("thread 'main' panicked at planted control"), 1),
        (before_terminal("error: unrelated planted control"), 1),
        (diag.group() + "\n" + original, 1),
        (drop(a), 1),
        (drop(b), 1),
        (original[:a.start()] + "found 0 errors" + original[a.end():], 1),
        (original[:a.end()] + "\n" + a.group() + original[a.end():], 1),
        (original[:diag.start()] + a.group() + "\n" + original[diag.start():a.start()] + original[a.end():], 1),
        (original[:a.start()] + original[a.end():b.end()] + "\n" + a.group() + original[b.end():], 1),
        (a.group() + "\n" + original, 1),
        (original[:a.end()] + "\nFound 1 error" + original[a.end():], 1),
        (original[:terminal] + original[terminal + len(TERMINAL):], 1),
        (before_terminal(TERMINAL), 1),
        (original[:terminal + len(TERMINAL)] + "\nextra output", 1),
        (original, 0),
    ]
    for text, code in variants:
        if text == original and code == 1:
            raise AssertionError("non-mutating actual-log control")
        try:
            require_rejection(subprocess.CompletedProcess(run.args, code, text), module, name)
        except AssertionError:
            continue
        raise AssertionError("accepted corrupt proof rejection envelope")
    return len(variants)


def main():
    if os.environ.get("RATTLE_COMMIT") != PIN:
        raise AssertionError("wrong pinned compiler")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    if head != os.environ["DML_HEAD"] or not re.fullmatch(r"[0-9a-f]{40}", head):
        raise AssertionError("wrong exact checkout")
    archive = subprocess.check_output(["git", "archive", head, "--", "packages/fang-postgres"], cwd=ROOT, timeout=60)
    report = {"head": head, "base": os.environ.get("DML_BASE", ""), "compiler": PIN,
              "archive_sha256": hashlib.sha256(archive).hexdigest(), "positive": [], "negative": []}
    with tempfile.TemporaryDirectory(prefix="fang-pg-dml-proof-") as directory:
        work = Path(directory)
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            tar.extractall(work, filter="data")
        work /= "packages/fang-postgres"
        originals = {module: (work / "src" / (module + ".rt")).read_bytes() for module in ("dml", "connection")}
        def rewrite(module, source):
            path = work / "src" / (module + ".rt")
            path.write_bytes(source)
            if path.read_bytes() != source:
                raise AssertionError("actual source bytes differ")
        try:
            equivalent = {module: source.decode() for module, source in originals.items()}
            for module, old, new in EQUIVALENTS:
                equivalent[module] = replace_one(equivalent[module], old, new)
            for module, source in equivalent.items():
                rewrite(module, source.encode())
            for module, old, new in EQUIVALENTS:
                actual = (work / "src" / (module + ".rt")).read_text()
                if actual.count(old) != 0 or actual.count(new) != 1:
                    raise AssertionError("combined equivalent source anchor mismatch")
            report["equivalent_controls"] = len(EQUIVALENTS)
            report["equivalent_source_sha256"] = {
                module: hashlib.sha256(source.encode()).hexdigest()
                for module, source in equivalent.items()
            }
            report["positive"].append(successful(work, "equivalent"))
            for module, original in originals.items():
                rewrite(module, original)
            for index, (module, name, old, new) in enumerate(CASES):
                changed = replace_one(originals[module].decode(), old, new).encode()
                rewrite(module, changed)
                failure = run(work, "build", "//:fang_postgres", negative=True)
                print(failure.stdout, flush=True)
                owners = require_rejection(failure, module, name)
                if index == 0:
                    report["finite_actual_log_controls"] = rejection_controls(failure, module, name)
                report["negative"].append({"case": index + 1, "theorem": module + "-" + name,
                    "owners": owners, "source_sha256": hashlib.sha256(changed).hexdigest(),
                    "log_sha256": hashlib.sha256(failure.stdout.encode()).hexdigest()})
                print("Both exact theorem owners reject " + module + "-" + name, flush=True)
                rewrite(module, originals[module])
            report["positive"].append(successful(work, "restored"))
            for module, original in originals.items():
                if (work / "src" / (module + ".rt")).read_bytes() != original:
                    raise AssertionError("restored source mismatch")
        finally:
            subprocess.run(["bazel", "shutdown"], cwd=work, check=False, timeout=60)
    report["restored_source_sha256"] = {m: hashlib.sha256(b).hexdigest() for m, b in originals.items()}
    path = Path(os.environ["DML_EVIDENCE_DIR"])
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    (path / "mutations.json").write_text(json.dumps(report, sort_keys=True, indent=2) + "\n")


if __name__ == "__main__":
    main()
