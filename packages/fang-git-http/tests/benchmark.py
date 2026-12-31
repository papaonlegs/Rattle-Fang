"""Measure fresh mirror clones and concurrent small requests on isolated Linux servers."""

import argparse
import hashlib
import json
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fang-process-stream" / "tests"))
from compare import measure


def benchmark(pid, url, probe_url, config, ca, *, verify=False):
    context = ssl.create_default_context(cafile=ca)
    env = dict(PATH="/usr/bin:/bin", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=str(Path(config).resolve()))
    if ca:
        env["GIT_SSL_CAINFO"] = str(Path(ca).resolve())

    def probe():
        with urlopen(probe_url, context=context, timeout=5) as response:
            assert len(response.read(4097)) <= 4096

    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "mirror.git"

        def run():
            subprocess.run(["git", "-c", "protocol.version=2", "-c", "http.version=HTTP/1.1",
                            "clone", "--quiet", "--mirror", url, target],
                           env=env, timeout=180, check=True, capture_output=True)
            end = time.monotonic()
            size = sum(path.stat().st_size for path in (target / "objects" / "pack").glob("*.pack"))
            refs = subprocess.check_output(["git", "show-ref", "--dereference"], cwd=target, env=env, timeout=10)
            return size, hashlib.sha256(refs).hexdigest(), end

        result = measure(int(pid), run, probe)
        if verify:
            subprocess.run(["git", "fsck", "--strict"], cwd=target, env=env, timeout=30,
                           check=True, capture_output=True)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "after"):
        parser.add_argument("--" + name, required=True, nargs=4, metavar=("PID", "URL", "PROBE_URL", "GIT_CONFIG"))
    parser.add_argument("--ca")
    args = parser.parse_args()
    baseline = benchmark(*args.before, args.ca)
    candidate = benchmark(*args.after, args.ca)
    if baseline["digest"] != candidate["digest"] or baseline["bytes"] != candidate["bytes"] or not baseline["bytes"]:
        raise RuntimeError("expected identical refs and nonempty matched pack sizes")
    print(json.dumps({"reference": baseline, "candidate": candidate}, indent=2))
