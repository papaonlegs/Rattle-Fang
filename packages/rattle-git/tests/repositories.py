"""Disposable Linux integration scenarios for both process revisions."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time


ENV = {
    "PATH": "/usr/bin:/bin",
    "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}
for identity in ("AUTHOR", "COMMITTER"):
    ENV[f"GIT_{identity}_DATE"] = "1700000000 +0000"
    ENV[f"GIT_{identity}_EMAIL"] = "archive@example.invalid"
    ENV[f"GIT_{identity}_NAME"] = "Archivist"


def git(repo, *args, data=b""):
    return subprocess.run(
        ["git", "-C", repo, *args], env=ENV, check=True, input=data,
        capture_output=True, timeout=30,
    ).stdout.strip().decode("ascii")


def repository(base, algorithm):
    repo = base / f"archive {algorithm}.git"
    git(base, "init", "--bare", "--template=", "--initial-branch=main",
        f"--object-format={algorithm}", repo)
    return repo


def populate(repo):
    def store(data):
        return git(repo, "hash-object", "-w", "--stdin", data=data)

    def commit(contents, message, *args):
        tree = git(repo, "mktree", "-z", data=contents.encode())
        return git(repo, "commit-tree", tree, "-m", message, *args)

    old = store(b"old")
    first = commit(f"100644 blob {old}\tpayload\0", "Initial")
    folder = git(repo, "mktree", "-z", data=f"100755 blob {old}\t-a\tb\nф\0".encode())
    binary = store(b"\0\xff\n")
    tip = commit(
        f"100644 blob {binary}\tpayload\0"
        f"040000 tree {folder}\tfolder\0"
        f"100644 blob {store(b'')}\tempty\0"
        f"100644 blob {store(bytes(1 << 20))}\tlimit\0"
        f"100644 blob {store(bytes((1 << 20) + 1))}\toverflow\0"
        f"120000 blob {store(b'../target')}\tlink\0",
        "Next", "-p", first,
    )
    git(repo, "update-ref", "refs/heads/main", tip)
    git(repo, "update-ref", "refs/heads/backup/source", first)
    git(repo, "tag", "-a", "main", "-m", "Release", first)
    tag = git(repo, "rev-parse", "refs/tags/main")
    return first, tip, tag, old


def direct_diff(repo, base, head, *options):
    return subprocess.check_output(
        ["git", "-C", repo, "diff", "--no-ext-diff", "--no-textconv",
         "--no-color", "--no-renames", "--ignore-submodules=none",
         *options, base, head, "--"],
        env=dict(ENV, GIT_NO_REPLACE_OBJECTS="1"), timeout=20,
    )


def compare_bytes(repo, fixture, base, head, patch, limit, summary=None):
    # Keep the replacement ref installed. The consumer must ignore it and
    # inherited Git environment variables, including a bogus object store.
    mode = "patch-at" if summary is None else "diff-at"
    output = subprocess.check_output(
        [fixture, mode, repo, base.upper(), head, str(limit)], timeout=20,
        env=dict(ENV, GIT_DIR="/unrelated", GIT_OBJECT_DIRECTORY="/unrelated"),
    )
    prefix = b"" if summary is None else summary + b"\0"
    tail = b"C" + patch if len(patch) <= limit else b"T"
    assert output == prefix + tail, (mode, base, head, limit)


def check_diff_at(repo, fixture, first, tip):
    for base, head in ((first, tip), (tip, first), (first, first)):
        summary = direct_diff(repo, base, head, "--numstat", "-z")
        patch = direct_diff(repo, base, head, "--patch")
        for limit in sorted({0, max(0, len(patch) - 1), len(patch)}):
            compare_bytes(repo, fixture, base, head, patch, limit, summary)
            compare_bytes(repo, fixture, base, head, patch, limit)


def check_patch_limit(repo, fixture, first):
    def patch_for(padding):
        # A single line of non-UTF-8 text. Determine Git's own header cost
        # with a short line before constructing the two boundary payloads.
        data = b"\xff" + b"x" * padding + b"\n"
        blob = git(repo, "hash-object", "-w", "--stdin", data=data)
        tree = git(repo, "mktree", "-z", data=f"100644 blob {blob}\tpayload\0".encode())
        head = git(repo, "commit-tree", tree, "-m", "Patch budget")
        return head, direct_diff(repo, first, head, "--patch")

    limit = 1 << 20
    _, sample = patch_for(0)
    assert b"+\xff\n" in sample
    for size in (limit, limit + 1):
        head, patch = patch_for(size - len(sample))
        assert len(patch) == size
        compare_bytes(repo, fixture, first, head, patch, limit)


def check_repo(base, algorithm, fixture, inventory):
    repo = repository(base, algorithm)

    def run(mode, *args):
        subprocess.run(
            [fixture, mode, repo, *args], check=True, timeout=20,
            env=dict(ENV, GIT_DIR="/unrelated", GIT_OBJECT_DIRECTORY="/unrelated"),
        )

    run("empty")
    first, tip, tag, old = populate(repo)
    git(repo, "replace", tip, first)
    run("snapshot", first, tip, tag)
    run("compare", first, tip, tag)
    check_diff_at(repo, fixture, first, tip)
    check_patch_limit(repo, fixture, first)
    large = git(repo, "hash-object", "-w", "--stdin", data=b"x" * (1 << 20))
    tree = git(repo, "mktree", "-z", data=f"100644 blob {large}\tpayload\0".encode())
    run("large-patch", git(repo, "commit-tree", tree, "-m", "Large patch"), first)
    line = subprocess.check_output([inventory, repo, "main"], timeout=20, text=True)
    assert line == f"{tip} entries=6 recent=2 more=false\n"
    git(repo, "update-ref", "refs/heads/main", first, tip)
    run("moved", tip, first)

    prefix = f"100644 blob {old}\t".encode()
    tree = git(repo, "mktree", "-z", data=prefix + b"\xff\0")
    invalid_name = git(repo, "commit-tree", tree, "-m", "Invalid name")
    run("encoding", invalid_name, first)
    patch = direct_diff(repo, first, invalid_name, "--patch")
    compare_bytes(repo, fixture, first, invalid_name, patch, len(patch))
    tree = git(repo, "mktree", "-z")
    empty = git(repo, "commit-tree", tree, "-m", "Empty")
    oversized = git(repo, "commit-tree", tree, data=b"x" * (1 << 20))
    git(repo, "tag", "-a", "oversized", "-m", "Oversized history", oversized)
    run("truncated", oversized, git(repo, "rev-parse", "refs/tags/oversized"))
    parents = []
    for number in range(103):
        commit = git(repo, "commit-tree", tree, "-m", f"Commit {number}", *parents)
        parents = ["-p", commit]
    run("history", commit)
    updates = "".join(f"create refs/heads/x{i} {first}\n" for i in range(1022))
    git(repo, "update-ref", "--stdin", data=updates.encode())
    for count, mode in ((4096, "exact"), (4097, "over")):
        if mode == "over":
            git(repo, "update-ref", "refs/heads/last", first)
        listing = b"".join(prefix + f"{i}\0".encode() for i in range(count))
        tree = git(repo, "mktree", "-z", data=listing)
        run(mode, git(repo, "commit-tree", tree, "-m", "Wide"), empty)
    # Keep within the row cap but exceed 1 MiB even for numstat alone.
    listing = b"".join(prefix + f"{i:0252d}\0".encode() for i in range(4096))
    tree = git(repo, "mktree", "-z", data=listing)
    run("wide", git(repo, "commit-tree", tree, "-m", "Byte overflow"), empty)
    # Both commits resolve, but creating the patch must report a Git error.
    missing = git(repo, "hash-object", "--stdin", data=b"never stored")
    tree = git(repo, "mktree", "--missing", "-z", data=f"100644 blob {missing}\tpayload\0".encode())
    run("missing-blob", git(repo, "commit-tree", tree, "-m", "Missing blob"), first)


def check_writes(base, algorithm, fixture):
    repo = base / f"writer {algorithm}.git"
    tip = subprocess.check_output(
        [fixture, "writes", repo, algorithm], env=ENV, text=True, timeout=90,
    ).strip()
    assert git(repo, "rev-parse", "--show-object-format") == algorithm
    assert git(repo, "symbolic-ref", "HEAD") == "refs/heads/main"
    assert git(repo, "rev-parse", "HEAD") == tip
    assert git(repo, "show", "HEAD:shared") == "left"
    assert git(repo, "show", "other:shared") == "right"
    assert git(repo, "show", "-s", "--format=%an,%ae,%at,%cn,%ce,%ct", tip) == (
        "Author,author@example.invalid,1700000000,Reviewer,reviewer@example.invalid,1700000001")
    parents = git(repo, "show", "-s", "--format=%P", "refs/tags/release").split()
    assert len(parents) == 2
    assert git(repo, "show", parents[0] + ":left") == "a"
    assert git(repo, "show", parents[1] + ":right") == "b"
    assert subprocess.check_output(
        ["git", "-C", repo, "show", "release:nested/binary"], env=ENV, timeout=10,
    ) == b"\xff\0\n"

    before = git(repo, "rev-parse", tip + "^")
    for branch, oid in (("z-destination", before), ("z-locked", before), ("a-source", tip),
                        ("partial/nested", tip)):
        git(repo, "update-ref", "refs/heads/" + branch, oid)
    git(repo, "pack-refs", "--all", "--prune")
    git(repo, "symbolic-ref", "refs/heads/alias", "refs/heads/main")
    git(repo, "symbolic-ref", "refs/heads/dangling", "refs/heads/absent")
    # Git's legacy symlink spelling stores a full ref relative to the Git
    # directory, even when the target is packed and has no loose file.
    (repo / "refs/heads/symlink").symlink_to("refs/heads/main")
    subprocess.run([fixture, "alias", repo, tip, before, tip.upper()], env=ENV, check=True, timeout=30)
    assert git(repo, "symbolic-ref", "refs/heads/alias") == "refs/heads/main"
    assert git(repo, "symbolic-ref", "refs/heads/symlink") == "refs/heads/main"
    assert git(repo, "symbolic-ref", "--no-recurse", "refs/heads/dangling") == "refs/heads/absent"
    assert git(repo, "rev-parse", "refs/heads/z-destination") == tip
    assert git(repo, "rev-parse", "refs/heads/a-source") == tip
    assert git(repo, "rev-parse", "refs/heads/partial/nested") == tip
    (repo / "refs/heads/dangling").unlink()
    (repo / "refs/heads/symlink").unlink()

    # Ref lock contention with unchanged tips must be a Git failure. The
    # adapter must not clean up a file owned by another writer.
    lock = repo / "refs/heads/main.lock"
    lock.write_bytes(b"held")
    subprocess.run([fixture, "locked", repo, tip, "blocked", before], env=ENV, check=True, timeout=30)
    assert git(repo, "rev-parse", "HEAD") == tip
    assert git(repo, "rev-parse", "refs/heads/z-locked") == before
    assert lock.read_bytes() == b"held"
    lock.unlink()

    # Both processes have the same reviewed ID. Exactly one may publish.
    git(repo, "config", "core.filesRefLockTimeout", "4000")
    writers = []
    try:
        for value in ("first", "second"):
            writers.append(subprocess.Popen(
                [fixture, "race", repo, tip, value], env=ENV, stdout=subprocess.PIPE, text=True))
        outputs = [child.communicate(timeout=30)[0].strip() for child in writers]
        assert all(child.returncode == 0 for child in writers)
    finally:
        for child in writers:
            if child.poll() is None:
                child.kill()
                child.wait()
    assert outputs.count("stale") == 1
    winner = 1 - outputs.index("stale")
    assert outputs[winner] == git(repo, "rev-parse", "HEAD")
    assert git(repo, "rev-parse", "HEAD^") == tip
    assert git(repo, "show", "HEAD:race") == ("first", "second")[winner]
    assert not (repo / "index").exists()
    assert not list(repo.rglob("*.lock"))
    git(repo, "fsck", "--strict", "--no-dangling")


def blocked_open(base, fixture):
    # A FIFO config holds Git inside open(). Observe its PID before signalling
    # the fixture and require its disappearance after both shutdown paths.
    repo = base / "blocked"
    git(base, "init", "--bare", "--template=", repo)
    (repo / "config").rename(repo / "saved")
    os.mkfifo(repo / "config")
    for mode in ("cancel", "cancel-diff", "cancel-patch", "timeout"):
        flag = base / mode
        with subprocess.Popen([fixture, mode, repo, flag]) as process:
            children = Path(f"/proc/{process.pid}/task/{process.pid}/children")
            deadline = time.monotonic() + 5
            while not (child := children.read_text().strip()):
                if time.monotonic() >= deadline:
                    process.kill()
                    raise AssertionError("Git did not start")
                time.sleep(0.005)
            if mode in ("cancel", "cancel-diff", "cancel-patch"):
                flag.touch()
            assert process.wait(timeout=15) == 0
            assert not Path("/proc", child).exists()


if __name__ == "__main__":
    fixture, inventory = map(Path, sys.argv[1:])
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder).resolve()
        for algorithm in ("sha1", "sha256"):
            check_repo(base, algorithm, fixture, inventory)
            check_writes(base, algorithm, fixture)
        git(base, "init", "--template=", "work")
        work = base / "work" / ".git"
        alias = base / "alias"
        alias.symlink_to(work, target_is_directory=True)
        for mode, directory in (("worktree", work), ("symlink", alias)):
            subprocess.run([fixture, mode, directory], check=True, timeout=20)
        blocked_open(base, fixture)
