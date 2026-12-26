"""Read the actual selected configured outputs; never manufacture a verdict.

The verifier rejects absent leaves, a stale alias or output root, wrong inode,
nonregular/symlink leaves and non-identical publication. The named IO pair
alone may be empty iff all exact generated tests execute on the plain ELF.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import stat
import subprocess
import tempfile

FIXED_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
MAX_ELF = 128 * 1024 * 1024
LIST_ROW = re.compile(rb"([0-9a-f]{16}) (fang_discovery::tests::[a-z0-9_]+)")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def leaf(root, alias, filename, cap, executable=False):
    require("/" not in filename and filename not in (".", ".."), "invalid exact output leaf")
    path, via = root / filename, alias / filename
    require(not path.is_symlink() and not via.is_symlink()
            and path.is_file() and via.is_file() and path.samefile(via),
            "missing or wrong configured output leaf")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        first = os.fstat(stream.fileno())
        require(stat.S_ISREG(first.st_mode) and first.st_size <= cap
                and (not executable or first.st_mode & stat.S_IXUSR),
                "wrong configured output type or size")
        data = stream.read(cap + 1)
        final = os.fstat(stream.fileno())
    now = path.stat(follow_symlinks=False)
    require(len(data) == first.st_size and
            (first.st_dev, first.st_ino, first.st_size, first.st_mtime_ns) ==
            (final.st_dev, final.st_ino, final.st_size, final.st_mtime_ns) ==
            (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns) and path.samefile(via),
            "configured output changed while reading")
    return data, (first.st_dev, first.st_ino)



def leaf_controls():
    # Finite harmless filesystem examples for the same selected-leaf gate.
    # No sample bytes are an executable or a production proof receipt.
    with tempfile.TemporaryDirectory(prefix="discovery-material-") as directory:
        home = Path(directory)
        root, other, alias, wrong = (home / x for x in ("root", "other", "alias", "wrong"))
        root.mkdir()
        other.mkdir()
        alias.symlink_to(root, target_is_directory=True)
        wrong.symlink_to(other, target_is_directory=True)
        sample = b"finite synthetic leaf"
        (root / "leaf").write_bytes(sample)
        (other / "leaf").write_bytes(sample)
        (root / "link").symlink_to(root / "leaf")
        (root / "leaf").chmod(0o644)
        require(leaf(root, alias, "leaf", 128)[0] == sample, "valid leaf control refused")
        controls = (
            (root, alias, "missing", 128, False, "missing or wrong configured output leaf"),
            (root, alias, "link", 128, False, "missing or wrong configured output leaf"),
            (root, wrong, "leaf", 128, False, "missing or wrong configured output leaf"),
            (root, alias, "leaf", 1, False, "wrong configured output type or size"),
            (root, alias, "leaf", 128, True, "wrong configured output type or size"),
            (root, alias, "../leaf", 128, False, "invalid exact output leaf"),
        )
        for base, via, filename, cap, executable, category in controls:
            try:
                leaf(base, via, filename, cap, executable)
            except AssertionError as error:
                require(str(error) == category, "wrong materialized leaf control rejection")
            else:
                raise AssertionError("corrupt materialized leaf control accepted")
        (root / "leaf").chmod(0o755)
        require(leaf(root, alias, "leaf", 128, True)[0] == sample, "valid executable-mode leaf control refused")
        return len(controls)


def list_rows(data, names):
    require(data.endswith(b"\n") and b"\r" not in data, "wrong canonical test list")
    result = []
    for line in data[:-1].split(b"\n"):
        m = LIST_ROW.fullmatch(line)
        require(m is not None, "wrong canonical plain test row")
        result.append(tuple(x.decode("ascii") for x in m.groups()))
    require(len(result) == len(names) == len(set(x[0] for x in result))
            and set(x[1] for x in result) == set(names), "wrong exact test-list inventory")
    return result


def list_controls(data, names):
    rows = data.splitlines(keepends=True)
    controls = [
        (b"".join(rows[:-1]), "wrong exact test-list inventory"),
        (data + rows[0], "wrong exact test-list inventory"),
        (data.replace(b" ", b"  ", 1), "wrong canonical plain test row"),
        (data[:-1], "wrong canonical test list"),
        (data.replace(b"\n", b" ignored\n", 1), "wrong canonical plain test row"),
        (b"".join([rows[0], rows[0][:16] + rows[1][16:], *rows[2:]]),
         "wrong exact test-list inventory"),
    ]
    for bad, reason in controls:
        require(bad != data, "unchanged list control")
        try:
            list_rows(bad, names)
        except AssertionError as error:
            require(str(error) == reason, "wrong list control rejection")
        else:
            raise AssertionError("corrupt test-list accepted")
    require(set(list_rows(b"".join(reversed(rows)), names)) == set(list_rows(data, names)),
            "equivalent test-list order rejected")
    return len(controls)


def direct_plain(path, identifier):
    def capped():
        resource.setrlimit(resource.RLIMIT_FSIZE, (8193, 8193))
    with tempfile.TemporaryDirectory(prefix="discovery-native-") as directory, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.run([str(path), identifier], cwd=directory, stdin=subprocess.DEVNULL,
            stdout=out, stderr=err, env=FIXED_ENV, timeout=60, preexec_fn=capped, check=False)
        out.seek(0)
        err.seek(0)
        require(proc.returncode == 50 and out.read(8193) == err.read(8193) == b"",
                "plain harness ID not independently successful")


def validate(work, report, controls=False):
    directory = report["directory"]
    require(re.fullmatch(r"bazel-out/[A-Za-z0-9._+-]+/bin", directory), "unexpected output scope")
    root, alias = work / directory, work / "bazel-bin"
    require(root.is_dir() and alias.is_symlink() and alias.resolve(strict=True) == root.resolve(strict=True),
            "wrong exact configured bazel-bin alias")
    mode = report["mode"]
    expected = ("discovery_test_harness", "discovery_test_io_harness") if mode == "native" else ("discovery_fixture",)
    require(report["verdicts"] == sorted(directory + "/" + x + ".verdict" for x in expected),
            "wrong selected verdict receipt")
    records, plain, empty_io = {}, None, False
    if controls:
        records["leaf_controls"] = leaf_controls()
    for name in expected:
        code, source_identity = leaf(root, alias, name + ".verdict", MAX_ELF)
        published, final_identity = leaf(root, alias, name, MAX_ELF)
        require(source_identity != final_identity and code == published, "verdict/publication byte or inode mismatch")
        if not code:
            require(mode == "native" and name == "discovery_test_io_harness", "unexpected empty native executable")
            empty_io = True
        else:
            require(len(code) >= 64 and code[:6] == b"\x7fELF\x02\x01"
                    and code[18:20] == b"\x3e\x00" and (root / name).stat().st_mode & stat.S_IXUSR,
                    "wrong x86-64 native executable format or mode")
        ledger = root / (name + ".verdict.axioms")
        require(not ledger.is_symlink(), "invalid axiom ledger")
        if ledger.exists():
            listed, _ = leaf(root, alias, ledger.name, 4096)
            require(not listed, "unexpected axiom ledger entries")
        records[name] = {"verdict_sha256": sha(code), "published_sha256": sha(published),
                         "bytes": len(code), "exact_distinct_inodes": True, "ledger_count": 0}
        if name == "discovery_test_harness":
            plain = root / name
    direct_count = list_count = 0
    if mode == "native":
        generated, _ = leaf(root, alias, "fang_discovery.tests.test-list", 4096)
        launcher, _ = leaf(root, alias, "discovery_test.sh", 4096, executable=True)
        require(launcher == b'#!/bin/sh\nexec ../rattle+/bazel/run_tests.sh discovery_test_harness discovery_test_io_harness fang_discovery.tests.test-list "$@"\n',
                "wrong exact native runner launcher")
        runfiles = root / "discovery_test.sh.runfiles"
        runner = runfiles / "rattle+" / "bazel" / "run_tests.sh"
        pinned_runner = Path(os.environ["RATTLE_WORKSPACE"]) / "bazel" / "run_tests.sh"
        require(runner.is_file() and pinned_runner.is_file() and runner.samefile(pinned_runner)
                and sha(runner.read_bytes()) == "cc9234934ca299099b11badacbebc1a77a7721613fcb1aeb4ab3246d301c4ec2",
                "wrong pinned actual runfiles runner")
        for filename in ("discovery_test_harness", "discovery_test_io_harness", "fang_discovery.tests.test-list"):
            selected = runfiles / "_main" / filename
            require(selected.is_file() and selected.samefile(root / filename), "wrong actual native runfiles output")
        rows = list_rows(generated, report["native_names"])
        require(plain is not None and records["discovery_test_harness"]["bytes"] > 0,
                "missing real plain ELF")
        for identifier, _ in rows:
            direct_plain(plain.resolve(strict=True), identifier)
            direct_count += 1
        if controls:
            list_count = list_controls(generated, report["native_names"])
        records["native"] = {"test_list_sha256": sha(generated), "runner_sha256": sha(launcher),
                             "direct_plain_ids": direct_count, "empty_io_pair": empty_io,
                             "pinned_runfiles_runner_sha256": sha(runner.read_bytes()),
                             "test_list_controls": list_count}
    return records
