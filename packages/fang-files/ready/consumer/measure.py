"""Paired checked network transfers. Run only on an isolated Linux runner."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import ssl
import statistics
import subprocess
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopback import MIB, OBJECTS, fixture, require, serve


def emit(event, **fields):
    print(json.dumps(dict(event=event, **fields), allow_nan=False, separators=(",", ":")), flush=True)


def process_clock(pid):
    clock = ctypes.c_int()
    get_clock = ctypes.CDLL(None).clock_getcpuclockid
    get_clock.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_int)]
    error = get_clock(pid, ctypes.byref(clock))
    if error:
        raise OSError(error, "clock_getcpuclockid")
    return clock.value


def probes(server, begin, done):
    samples = []
    require(begin.wait(10), "no transfer")
    while not done.is_set():
        start = time.monotonic_ns()
        server.fast()
        end = time.monotonic_ns()
        samples.append((start, end))
        # One client, at most 250 new connection attempts per second.
        done.wait(max(0, 0.004 - (end - start) / 1e9))
    return samples


def sample(server, path):
    clock = process_clock(server.process.pid)
    for _ in range(4):
        server.fast()
    begin = threading.Event()
    done = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as clients:
        probe = clients.submit(probes, server, begin, done)
        cpu_start = time.clock_gettime_ns(clock)
        start = time.monotonic_ns()
        begin.set()
        try:
            server.transfer(path)
        finally:
            done.set()
        end = time.monotonic_ns()
        cpu = time.clock_gettime_ns(clock) - cpu_start
        observations = probe.result(timeout=30)
    # Include the last overlapping request even when it finishes late.
    latencies = [b - a for a, b in observations if start <= a < end]
    require(latencies and min(latencies) > 0 and cpu > 0, "missing concurrent probe or CPU observations")
    ns = end - start
    size = OBJECTS[path][1]
    status = Path(f"/proc/{server.process.pid}/status").read_text()
    peak = int(re.search(r"^VmHWM:\s*(\d+) kB", status, re.M)[1])
    return dict(elapsed_ns=ns, server_cpu_ns=cpu, cpu_ms_per_mib=cpu * MIB / (size * 1e6),
                peak_rss_kib=peak, mib_per_s=size * 1e9 / (MIB * ns), ordinary_requests=len(latencies),
                ordinary_p99_ms=sorted(latencies)[math.ceil(len(latencies) * 0.99) - 1] / 1e6,
                ordinary_ns=latencies)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--pairs", type=int, choices=range(1, 7), default=2)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    revision = subprocess.check_output(["git", "-C", Path(__file__).resolve().parent, "rev-parse", "HEAD"],
                                       text=True).strip()
    emit("configuration", revision=revision, rattle=os.environ.get("RATTLE_COMMIT"),
         kernel=platform.platform(), binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
         client_tls=ssl.OPENSSL_VERSION, pairs=args.pairs)
    count = 0
    with fixture() as files:
        for transport in ("tcp", "tls"):
            for path, (_, size) in OBJECTS.items():
                samples = {"sync": [], "ready": []}
                for pair in range(args.pairs):
                    order = ("sync", "ready") if pair % 2 == 0 else ("ready", "sync")
                    for position, mode in enumerate(order):
                        with serve(binary, mode, transport, files) as server:
                            result = sample(server, path)
                        samples[mode].append(result)
                        emit("sample", mode=mode, transport=transport, size=size, pair=pair,
                             position=position, **result)
                        count += 1
                for mode, rows in samples.items():
                    medians = {k: statistics.median(row[k] for row in rows)
                               for k in ("elapsed_ns", "server_cpu_ns", "cpu_ms_per_mib", "peak_rss_kib",
                                         "mib_per_s", "ordinary_p99_ms", "ordinary_requests")}
                    emit("medians", mode=mode, transport=transport, size=size, **medians)
    require(count == 8 * args.pairs, "missing mode or transport")
    emit("complete", samples=count)


if __name__ == "__main__":
    main()
