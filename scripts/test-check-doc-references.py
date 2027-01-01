"""Exercise the documentation reference checker against a local remote repository."""

import subprocess
import sys
import tempfile
from pathlib import Path


checker = Path(__file__).with_name("check-doc-references.py").resolve()
WEB = "https://github.com/hvckfy/Rattle-Fang"
RAW = "https://raw.githubusercontent.com/hvckfy/Rattle-Fang"
HINT = "See CONTRIBUTING.md#cite-durable-evidence for references that stay available."


def git(root, *arguments):
    identity = ["-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid"]
    return subprocess.check_output(["git", *identity, *arguments], cwd=root, text=True).strip()


with tempfile.TemporaryDirectory() as directory:
    remote = Path(directory, "remote")
    root = Path(directory, "checkout")
    for path in (remote, root):
        path.mkdir()
        git(path, "init", "-q")
    git(remote, "config", "uploadpack.allowFilter", "true")
    tree = git(remote, "write-tree")

    def commit(message, *parents):
        options = [option for parent in parents for option in ("-p", parent)]
        return git(remote, "commit-tree", tree, *options, "-m", message)

    merged = commit("merged")
    default = commit("default", merged)
    tagged = commit("tagged", merged)
    pulled = commit("pulled", merged)
    lost = commit("lost", merged)
    probe = commit("probe", lost)
    for reference, target in [
        ("refs/heads/master", default),
        ("refs/tags/v1.0.0", tagged),
        ("refs/pull/7/head", pulled),
        ("refs/heads/fix/7-merged-elsewhere", pulled),
        ("refs/heads/bench/8-probe", probe),
        ("refs/heads/bench/8-probe-v1.1", probe),
        ("refs/heads/docs/guide", default),
        ("refs/heads/spare", default),
    ]:
        git(remote, "update-ref", reference, target)

    module = 'module(\n    name = "fang",\n    version = "1.1.0",\n)\n'
    (root / "MODULE.bazel").write_text(module, encoding="utf-8")
    page = root / "README.md"
    page.touch()
    (root / "docs" / "guide").mkdir(parents=True)
    (root / "docs" / "guide" / "page.md").write_text("# Guide\n", encoding="utf-8")
    git(root, "add", ".")
    for text, diagnostics in [
        (f"Measured at `{merged}` and `{default[:8]}`.", []),
        (f"The candidate `{pulled[:7]}` is a commit of a pull request.", []),
        (f"[Tag]({WEB}/blob/v1.0.0/docs/README.md) at {tagged}", []),
        (f"[Commit]({WEB}/commit/{pulled}) and [file]({WEB}/blob/{merged[:10]}/a.md#part)", []),
        (f"[Changes]({WEB}/compare/v1.0.0...{default})", []),
        (f"[Declared version]({WEB}/blob/v1.1.0/docs/README.md)", []),
        (f"[Other version]({WEB}/blob/v1.2.0/README.md)", ["link to a branch: v1.2.0/README.md"]),
        (f"[Pull request]({WEB}/pull/7/commits/{pulled}) and [run]({WEB}/actions/runs/12345678)", []),
        ("SHA-256 `" + "a" * 64 + "`, other project `" + "b" * 40 + "`, number 1234567", []),
        ("See `docs/guide` and docs/guide/page.md, a spare part.", []),
        ("The name bench/8-probe-other is not a branch.", []),
        (f"Measured at `{lost[:7]}`.", [f"commit {lost[:7]} is only on a branch"]),
        (f"[Probe]({WEB}/blob/{probe}/probe.bt)", [f"commit {probe} is only on a branch"]),
        (f"[Gone]({WEB}/commit/{'c' * 40})", [f"link to an unknown commit: {'c' * 40}"]),
        (f"[Page]({WEB}/blob/master/README.md)", ["link to a branch: master/README.md"]),
        (f"[Page]({RAW}/master/README.md)", ["link to a branch: master/README.md"]),
        (f"[Changes]({WEB}/compare/v1.0.0...master)", ["link to a branch: master"]),
        (
            f"[Probe]({WEB}/tree/bench/8-probe)",
            ["link to a branch: bench/8-probe"],
        ),
        ("Results are on `bench/8-probe`.", ["branch name: bench/8-probe"]),
        ("Results are on bench/8-probe-v1.1.", ["branch name: bench/8-probe-v1.1"]),
        ("The branch fix/7-merged-elsewhere holds it.", ["branch name: fix/7-merged-elsewhere"]),
    ]:
        page.write_text(f"# Page\n\n{text}\n", encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", checker, remote], cwd=root, text=True, capture_output=True
        )
        expected = [f"README.md:3: {diagnostic}" for diagnostic in diagnostics]
        if not expected:
            result.check_returncode()
        elif result.returncode != 1 or result.stderr.splitlines() != [*expected, HINT]:
            raise SystemExit(f"Unexpected result for {text}: {result}")
        print(f"PASS {text!r}: {diagnostics or 'valid'}")
