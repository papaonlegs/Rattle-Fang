"""Reject documentation references that stop working when a branch is deleted.

A commit stays available on GitHub while the default branch, a tag or a pull
request contains it. Markdown must not name a branch, link to one, or name a
commit that only a branch contains. A release change links its own tag before
the tag exists, so the version that MODULE.bazel declares counts as a tag.
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path


REPOSITORY = "hvckfy/Rattle-Fang"
DEFAULT_BRANCH = "master"
REFSPECS = [
    "+refs/heads/*:refs/heads/*",
    "+refs/tags/*:refs/tags/*",
    "+refs/pull/*/head:refs/pull/*/head",
]
COMMIT = re.compile(r"(?<![0-9A-Za-z_])[0-9a-f]{7,40}(?![0-9A-Za-z_])")
LINK = re.compile(
    r"https?://(?:github\.com/" + REPOSITORY + r"/(?:blob|commits?|compare|raw|tree)"
    r"|raw\.githubusercontent\.com/" + REPOSITORY + r")/([^\s)>\]\"'`#?]+)",
    re.IGNORECASE,
)

DECLARED = re.compile(r'^module\(\s*name = "fang",\s*version = "(\d+\.\d+\.\d+)"', re.MULTILINE)


def git(*arguments, cwd):
    return subprocess.check_output(["git", *arguments], cwd=cwd, text=True)


class History:
    """Commits and names of the remote repository, without its files."""

    def __init__(self, remote, directory):
        git("init", "-q", "--bare", directory, cwd=".")
        git("remote", "add", "origin", remote, cwd=directory)
        git("fetch", "-q", "--no-tags", "--filter=tree:0", "origin", *REFSPECS, cwd=directory)
        self.tags = set(git("tag", "--list", cwd=directory).split())
        branches = git("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads", cwd=directory)
        self.branches = set(branches.split()) - {DEFAULT_BRANCH}
        kept = ["--tags", "--glob=refs/pull/*", f"refs/heads/{DEFAULT_BRANCH}"]
        self.kept = self.index(git("rev-list", *kept, cwd=directory))
        self.branch_only = self.index(
            git("rev-list", "--branches", "--not", *kept, cwd=directory)
        )

    @staticmethod
    def index(commits):
        prefixes = {}
        for commit in commits.split():
            prefixes.setdefault(commit[:7], []).append(commit)
        return prefixes

    @staticmethod
    def contains(prefixes, name):
        return any(commit.startswith(name) for commit in prefixes.get(name[:7], ()))


def errors_in(line, history, branch_names):
    for match in LINK.finditer(line):
        for target in match[1].split("..."):
            reference = target.split("/")[0]
            if reference in history.tags:
                continue
            if not COMMIT.fullmatch(reference):
                yield f"link to a branch: {target}"
            elif not history.contains(history.kept, reference) and not history.contains(
                history.branch_only, reference
            ):
                yield f"link to an unknown commit: {reference}"
    for name in sorted({match[0] for match in COMMIT.finditer(line)}):
        if history.contains(history.branch_only, name) and not history.contains(
            history.kept, name
        ):
            yield f"commit {name} is only on a branch"
    if branch_names:
        for name in sorted({match[0] for match in branch_names.finditer(line)}):
            yield f"branch name: {name}"


def main():
    remote = sys.argv[1] if len(sys.argv) > 1 else f"https://github.com/{REPOSITORY}.git"
    files = git("ls-files", "-z", cwd=".").split("\0")[:-1]
    paths = {parent.as_posix() for name in files for parent in Path(name).parents} | set(files)
    with tempfile.TemporaryDirectory() as directory:
        history = History(remote, directory)
    declared = DECLARED.search(Path("MODULE.bazel").read_text(encoding="utf-8"))
    if declared:
        history.tags.add(f"v{declared[1]}")
    # A name without a slash can be an ordinary word, and a tracked path is not a branch.
    names = sorted(
        (name for name in history.branches if "/" in name and name not in paths),
        key=len,
        reverse=True,
    )
    branch_names = names and re.compile(
        r"(?<![\w./-])(?:" + "|".join(map(re.escape, names)) + r")(?![\w/-]|\.\w)"
    )
    errors = []
    documents = [name for name in files if name.endswith(".md") and not Path(name).is_symlink()]
    for name in documents:
        lines = Path(name).read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(lines, 1):
            errors += [f"{name}:{number}: {text}" for text in errors_in(line, history, branch_names)]
    if errors:
        errors.append("See CONTRIBUTING.md#cite-durable-evidence for references that stay available.")
        raise SystemExit("\n".join(errors))
    print(f"Checked {len(documents)} Markdown files against {len(history.branches)} branches; no errors.")


if __name__ == "__main__":
    main()
