"""Manual paired archive and mirror-clone measurements on isolated Linux runners."""

import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import random
import select
import statistics
import subprocess
import sys
import tempfile
from urllib.request import ProxyHandler, Request, build_opener, install_opener, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
from prepare import FANG, FORGE, HERE, PACKAGES, PROCESS, RATTLE, build, revision

sys.path.insert(0, str(HERE.parent / "tests"))
sys.path.insert(0, str(PACKAGES / "rattle-git/tests"))
from benchmark import benchmark
from compare import download
from repositories import ENV, git, repository


SIDES = ("forge", "fang")
CASES = ("zip", "zip-paced", "clone-direct", "clone-cgi")
PAYLOAD = 12 * 2**20
RATE = 8
CONFIG = b"[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = true\n"
SERVER_ENV = dict(ENV, RF_GIT_MAX_ACTIVE="1", RF_GIT_TIMEOUT_SECONDS="60",
                  RF_GIT_MAX_PUSH_BYTES=str(32 * 2**20), RF_GIT_MAX_DOWNLOAD_BYTES=str(32 * 2**20))


def emit(event, **details):
    print(json.dumps({"event": event, **details}, sort_keys=True, allow_nan=False), flush=True)


def fixture(root):
    root.mkdir(mode=0o700)
    repo = repository(root, "sha1").rename(root / "1.git")
    (repo / "config").write_bytes(CONFIG)
    payload = random.Random(744).randbytes(PAYLOAD)
    blob = git(repo, "hash-object", "-w", "--stdin", data=payload)
    tree = git(repo, "mktree", "-z", data=f"100644 blob {blob}\tpayload.bin\0".encode())
    tip = git(repo, "commit-tree", tree, "-m", "Transport comparison")
    git(repo, "update-ref", "refs/heads/main", tip)
    refs = subprocess.check_output(["git", "-C", repo, "show-ref", "--dereference"], env=ENV, timeout=10)
    archive = subprocess.check_output(["git", "-C", repo, "archive", "--format=zip",
                                       f"--prefix=source-{tip[:8]}/", tip, "--"], env=ENV, timeout=30)
    expected = {"clone": hashlib.sha256(refs).hexdigest(), "zip": hashlib.sha256(archive).hexdigest()}
    emit("fixture", payload_bytes=len(payload), seed=744, blob=blob, commit=tip,
         expected_sha256=expected, zip_bytes=len(archive))
    return repo, tip, expected


@contextmanager
def serve(binary, side, operation, root, tip):
    with subprocess.Popen([binary, f"{side}-{operation}", root, tip], env=SERVER_ENV,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as process:
        try:
            if not select.select([process.stdout], [], [], 15)[0]:
                raise TimeoutError("no loopback port")
            port = int(process.stdout.readline(8))
            if not 1 <= port <= 65535:
                raise ValueError("invalid loopback port")
            url = f"http://127.0.0.1:{port}"
            with urlopen(url + "/health", timeout=5) as response:
                if response.read(16) != b"ok":
                    raise RuntimeError("health check failed")
            try:
                yield process.pid, url
            finally:
                with urlopen(Request(url + "/stop", method="POST", data=b""), timeout=5) as response:
                    response.read(16)
                if process.wait(timeout=10):
                    raise RuntimeError("server failed to shut down")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def sample(binary, side, case, repo, tip, config, expected):
    operation = case.split("-")[0]
    with serve(binary, side, operation, repo.parent, tip) as (pid, url):
        if operation == "zip":
            rate = RATE if case == "zip-paced" else None
            result = download(pid, url + "/archive", url + "/health", rate)
        else:
            result = benchmark(pid, url + "/owner/demo.git", url + "/health", config, None,
                               verify=True)
    if not result["bytes"] or result["digest"] != expected[operation]:
        raise RuntimeError(f"unexpected {case} response from {side}")
    result["cpu_seconds"] = result["server_cpu_seconds"] + result["reaped_child_cpu_seconds"]
    return result


def summarize(case, pairs):
    for metric in ("seconds", "mib_per_second", "p99_ms", "cpu_seconds", "server_peak_kib",
                   "sampled_direct_children_peak_kib"):
        deltas = [pair["fang"][metric] - pair["forge"][metric] for pair in pairs
                  if all(pair[side][metric] is not None for side in SIDES)]
        emit("fang_minus_forge", case=case, metric=metric, pairs=len(deltas),
             unavailable=len(pairs) - len(deltas),
             median=statistics.median(deltas) if deltas else None,
             sample_sd=statistics.stdev(deltas) if len(deltas) > 1 else None)


def run(args):
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as data:
        binary = build(Path(work), args.forge, args.process.resolve(), args.provider)
        root = Path(data).resolve()
        repo, tip, expected = fixture(root / "repos")
        config = root / "gitconfig"
        value = base64.b64encode(b"fixture:read").decode("ascii")
        config.write_text(f"[http]\n\textraHeader = Authorization: Basic {value}\n\tfollowRedirects = false\n")
        for case in CASES:
            if case == "clone-cgi":
                git(repo, "config", "http.uploadpack", "true")
            emit("case", case=case, git_config=(repo / "config").read_text())
            pairs = []
            for index in range(args.pairs):
                pair = {}
                order = SIDES if index % 2 == 0 else SIDES[::-1]
                for position, side in enumerate(order):
                    try:
                        result = sample(binary, side, case, repo, tip, config, expected)
                    except Exception as error:
                        emit("error", case=case, pair=index, side=side, error=str(error))
                        raise
                    emit("sample", case=case, pair=index, position=position, side=side, **result)
                    pair[side] = result
                if pair["forge"]["bytes"] != pair["fang"]["bytes"]:
                    raise RuntimeError(f"unequal transfer sizes in {case} pair {index}")
                pairs.append(pair)
            summarize(case, pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("forge", type=Path, help="checkout containing the pinned Forge commit")
    parser.add_argument("--process", type=Path, default=PACKAGES / "rattle-process")
    parser.add_argument("--pairs", type=int, choices=(2, 4, 6, 8), default=4)
    parser.add_argument("--provider", choices=("system", "isolated"), default="system")
    args = parser.parse_args()
    if not __debug__ or platform.system() != "Linux" or platform.machine() != "x86_64":
        parser.error("use x86-64 Linux with Python assertions enabled")
    install_opener(build_opener(ProxyHandler({})))
    os.environ["no_proxy"] = "127.0.0.1"
    os.environ["USE_BAZEL_VERSION"] = (FANG / ".bazelversion").read_text().strip()
    emit("configuration", fang=revision(FANG), forge=FORGE, process=PROCESS, rattle=RATTLE,
         pairs=args.pairs, provider=args.provider, runner=platform.platform(), image=os.environ.get("ImageVersion"),
         workflow_run=os.environ.get("GITHUB_RUN_ID"), attempt=os.environ.get("GITHUB_RUN_ATTEMPT"),
         cpu_count=os.cpu_count(), clock_ticks=os.sysconf("SC_CLK_TCK"), python=platform.python_version(),
         git=subprocess.check_output(["git", "--version"], env=ENV, text=True, timeout=5).strip(),
         openssl=subprocess.check_output(["openssl", "version"], env=ENV, text=True, timeout=5).strip(),
         bazel=os.environ["USE_BAZEL_VERSION"], git_protocol=2, transport="loopback HTTP/1.1",
         workers=4, queue_capacity=8, active=1, timeout_seconds=60, control_mib=8, max_mib=32,
         paced_mib_per_second=RATE)
    try:
        run(args)
    except Exception as error:
        emit("aborted", error=str(error))
        raise
    emit("complete", cases=len(CASES), samples=2 * len(CASES) * args.pairs, errors=0)


if __name__ == "__main__":
    main()
