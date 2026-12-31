"""Run from an approved x86-64 Linux runner with the pinned Rattle checkout."""

from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


PACKAGE = Path(__file__).resolve().parents[1]
FORK = "84a64e1be1fd0897bc4f53e2bfee215a895a7823"
UPSTREAM = "1d1ea2f641ecc63ecd9c342c7a3858265c6695aa"
RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"


def workspace(root):
    for name in ("MODULE.bazel", "BUILD.bazel"):
        shutil.copy(PACKAGE / name, root)
    shutil.copytree(PACKAGE / "src", root / "src")
    consumer = root / "consumer"
    shutil.copytree(PACKAGE / "consumer", consumer, ignore=shutil.ignore_patterns("bazel-*", "*.lock"))
    return consumer


def matrix(upstream):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        consumer = workspace(root)
        for directory in (root, consumer):
            module = directory / "MODULE.bazel"
            contents = module.read_text()
            if contents.count(FORK) != 1 or contents.count(RATTLE) != 1:
                raise ValueError("unexpected module pins")
            if upstream:
                module.write_text(contents.replace(FORK, UPSTREAM)
                                  .replace("hvckfy/rattle-process", "papaonlegs/rattle-process")
                                  .replace('name = "rattle_process", version = "0.1.0"',
                                           'name = "rattle_process", version = "0.2.0"'))
        subprocess.run(["bazel", "build", "//:inventory", "//:fixture", "//:review"], cwd=consumer, check=True)
        subprocess.run([sys.executable, PACKAGE / "tests/repositories.py",
                        consumer / "bazel-bin/fixture", consumer / "bazel-bin/inventory"], check=True)
        subprocess.run([sys.executable, PACKAGE / "tests/review.py", consumer / "bazel-bin/review"], check=True)


if __name__ == "__main__":
    rattle = Path(sys.argv[1]).resolve()
    head = subprocess.check_output(["git", "-C", rattle, "rev-parse", "HEAD"], text=True).strip()
    if head != RATTLE:
        raise ValueError("wrong Rattle checkout")
    graph = subprocess.check_output([
        "bazel", "query", f"--override_module=rattle={rattle / 'rattle'}", "deps(//:fang)",
    ], cwd=PACKAGE.parents[1], text=True)
    for dependency in ("rattle_git", "rattle_process", "packages/rattle-git", "packages/rattle-process"):
        if dependency in graph:
            raise ValueError(f"unexpected Fang edge to {dependency}")
    matrix(False)
    matrix(True)
