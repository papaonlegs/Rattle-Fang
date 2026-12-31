"""Compare two local, isolated Linux servers serving the same disposable bytes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import ssl
import time
from urllib.request import urlopen


def cpu(pid):
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    ticks = os.sysconf("SC_CLK_TCK")
    return tuple((int(fields[i]) + int(fields[i + 1])) / ticks for i in (11, 13))


def memory(pid, name):
    lines = Path(f"/proc/{pid}/status").read_text().splitlines()
    return int(next(row.split()[1] for row in lines if row.startswith(name + ":")))


def child_memory(pid):
    children = set()
    for path in Path(f"/proc/{pid}/task").glob("*/children"):
        try:
            children.update(path.read_text().split())
        except (FileNotFoundError, ProcessLookupError):
            pass
    total = 0
    for child in children:
        try:
            total += memory(child, "VmRSS")
        except (FileNotFoundError, ProcessLookupError, StopIteration):
            pass
    return total


def measure(pid, run, probe):
    before = cpu(pid)
    start = time.monotonic()
    samples = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(run)
        while not future.done():
            peak = child_memory(pid)
            sent = time.monotonic()
            probe()
            samples.append((sent, time.monotonic() - sent, peak))
            time.sleep(0.01)
        size, digest, end = future.result()
    elapsed = end - start
    server, children = (a - b for a, b in zip(cpu(pid), before))
    # A client can perform validation after the transfer. Exclude probes
    # launched during this tail, especially on short mirror clones.
    latencies = [duration for sent, duration, _ in samples if sent < end]
    peak_children = max((peak for sent, _, peak in samples if sent < end and peak), default=None)
    if not latencies:
        raise RuntimeError("workload too short for concurrent probes")
    return dict(bytes=size, digest=digest, seconds=elapsed, mib_per_second=size / elapsed / 2**20,
                server_cpu_seconds=server, reaped_child_cpu_seconds=children,
                server_peak_kib=memory(pid, "VmHWM"), sampled_direct_children_peak_kib=peak_children,
                small_requests=len(latencies), p99_ms=1000 * sorted(latencies)[math.ceil(.99 * len(latencies)) - 1])


def download(pid, url, health, rate, context=None):
    def run():
        digest = hashlib.sha256()
        count = 0
        start = time.monotonic()
        with urlopen(url, context=context, timeout=30) as data:
            while chunk := data.read(65536):
                digest.update(chunk)
                count += len(chunk)
                if rate is not None:
                    target = count / (rate * 2**20)
                    time.sleep(max(0, target - (time.monotonic() - start)))
        return count, digest.hexdigest(), time.monotonic()

    def probe():
        with urlopen(health, context=context, timeout=5) as data:
            assert len(data.read(4097)) <= 4096

    return measure(int(pid), run, probe)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("before", "after"):
        parser.add_argument("--" + name, nargs=3, metavar=("PID", "DOWNLOAD_URL", "PROBE_URL"), required=True)
    parser.add_argument("--mib-per-second", type=float, default=16)
    parser.add_argument("--ca")
    args = parser.parse_args()
    context = ssl.create_default_context(cafile=args.ca)
    results = {}
    for name in ("before", "after"):
        pid, url, health = getattr(args, name)
        results[name] = download(pid, url, health, args.mib_per_second, context)
    if not results["before"]["bytes"] or results["before"]["digest"] != results["after"]["digest"]:
        raise RuntimeError("different or empty payloads")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
