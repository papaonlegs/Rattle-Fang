"""Cold sync/ready mirror pairs, with independent small requests and periodic heartbeats.

Use the two loopback fixture binaries on the same isolated Linux host. The
same single mirror transfer runs alongside two independent HTTP clients.
One measures request duration, the other measures lateness of scheduled
heartbeats through receipt of their replies, including client scheduling.
Missed heartbeat periods are skipped to avoid catch-up bursts. These are
external observations. They cannot isolate event-loop scheduling latency.

CPU covers the server and its waited children including probe traffic and
the last polling interval. Server VmHWM covers the lifetime of the fresh
process. Recursively sampled child RSS can miss short-lived processes and
double count shared pages. A null value means no resident child was sampled.
Validate the final complete event before using a run. Short samples can
have a nearest-rank p99 equal to their maximum.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import BASE, CONFIG, ENV, MIB, basic, children, command, fixture, serve, small
from compare import cpu, memory


MODES = ("sync", "ready")
PERIOD = 0.010


def emit(event, **details):
    print(json.dumps({"event": event, **details}, sort_keys=True, allow_nan=False), flush=True)


def percentile(samples):
    if not samples:
        raise RuntimeError("no concurrent probe")
    return 1000 * sorted(samples)[math.ceil(0.99 * len(samples)) - 1]


def child_rss(server):
    # Include upload-pack and pack-objects behind git http-backend. Count
    # each observed PID once. A process can disappear between any two reads.
    pending = children(server)
    seen = set()
    total = 0
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        try:
            total += memory(pid, "VmRSS")
            for path in Path(f"/proc/{pid}/task").glob("*/children"):
                pending.update(int(value) for value in path.read_text().split())
        except (FileNotFoundError, ProcessLookupError, StopIteration):
            continue
    return total


def probes(server, path, periodic, gate, stop):
    samples = []
    gate.wait(timeout=5)
    due = time.monotonic()
    while not stop.is_set():
        sent = time.monotonic()
        small(server, path)
        received = time.monotonic()
        # A heartbeat includes scheduling delay from its intended release.
        # Small requests measure only service on a fresh connection.
        samples.append((sent, received - (due if periodic else sent)))
        if periodic:
            due += PERIOD
            while due <= received:
                due += PERIOD
        else:
            due = received + PERIOD
        stop.wait(max(0, due - time.monotonic()))
    return samples


def clone(server, target, gate, stop):
    env = dict(ENV)
    if server.cert:
        env["GIT_SSL_CAINFO"] = str(server.cert)
    args = ["git", "-c", "protocol.version=2", "-c", "http.version=HTTP/1.1",
            "-c", "http.extraHeader=Authorization: " + basic("reader"),
            "clone", "--quiet", "--mirror", server.url + BASE, target]
    gate.wait(timeout=5)
    start = time.monotonic()
    try:
        subprocess.run(args, check=True, timeout=60, capture_output=True, env=env)
        return start, time.monotonic()
    finally:
        stop.set()


def sample(binary, root, tls, mode, refs):
    with serve(binary, root, tls, controlled=(mode == "ready")) as server, tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "mirror.git"
        pid = server.process.pid
        # The synchronous fixture has no dedicated heartbeat path. Use the
        # same tiny GET for both modes to keep request and response work equal.
        small(server, "/health")
        before = cpu(pid)
        gate = threading.Barrier(3)
        stop = threading.Event()
        sampled = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            transfer = pool.submit(clone, server, target, gate, stop)
            requests = pool.submit(probes, server, "/health", False, gate, stop)
            heartbeats = pool.submit(probes, server, "/health", True, gate, stop)
            while not transfer.done():
                sampled.append((time.monotonic(), child_rss(server)))
                stop.wait(0.003)
            start, end = transfer.result()
            small_times = [latency for sent, latency in requests.result() if start <= sent < end]
            heartbeat_times = [latency for sent, latency in heartbeats.result() if start <= sent < end]
        server_cpu, git_cpu = (a - b for a, b in zip(cpu(pid), before))
        server_peak = memory(pid, "VmHWM")
        child_peak = max((value for sent, value in sampled if start <= sent < end and value), default=None)
        # Check the result outside all transfer, CPU, RSS and probe windows.
        size = sum(path.stat().st_size for path in (target / "objects/pack").glob("*.pack"))
        actual = command(target, "show-ref", "--dereference")
        if not size or actual != refs:
            raise RuntimeError(f"invalid mirror for {mode}")
        command(target, "fsck", "--strict")
        elapsed = end - start
        return dict(bytes=size, seconds=elapsed, mib_per_second=size / MIB / elapsed,
                    server_cpu_seconds=server_cpu, child_cpu_seconds=git_cpu,
                    cpu_seconds=server_cpu + git_cpu, server_peak_kib=server_peak,
                    sampled_child_tree_peak_kib=child_peak, small_requests=len(small_times),
                    small_p99_ms=percentile(small_times), heartbeats=len(heartbeat_times),
                    heartbeat_p99_ms=percentile(heartbeat_times),
                    small_ms=[value * 1000 for value in small_times],
                    heartbeat_ms=[value * 1000 for value in heartbeat_times])


def summarize(transport, path, rows):
    for metric in ("seconds", "mib_per_second", "server_cpu_seconds", "child_cpu_seconds", "cpu_seconds",
                   "server_peak_kib", "sampled_child_tree_peak_kib", "small_p99_ms", "heartbeat_p99_ms"):
        paired = [row for row in rows if all(row[side][metric] is not None for side in MODES)]
        differences = [row["ready"][metric] - row["sync"][metric] for row in paired]
        medians = {mode: statistics.median(row[mode][metric] for row in paired) if paired else None
                   for mode in MODES}
        emit("summary", transport=transport, path=path, metric=metric, pairs=len(paired),
             unavailable=len(rows) - len(paired), medians=medians,
             median_ready_minus_sync=statistics.median(differences) if paired else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sync", type=Path, help="existing synchronous git_http_fixture")
    parser.add_argument("ready", type=Path, help="ready Git fixture")
    parser.add_argument("--pairs", type=int, choices=(2, 4, 6, 8), default=4)
    args = parser.parse_args()
    if not __debug__:
        parser.error("keep Python assertions enabled")
    binaries = {name: getattr(args, name).resolve() for name in MODES}
    fingerprints = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in binaries.items()}
    if fingerprints["sync"] == fingerprints["ready"]:
        parser.error("expected different synchronous and readiness executables")
    emit("configuration", platform=platform.platform(), pairs=args.pairs, binary_sha256=fingerprints,
         git=subprocess.check_output(["git", "--version"], env=ENV, text=True).strip(),
         clock_ticks_per_second=os.sysconf("SC_CLK_TCK"), period_ms=PERIOD * 1000,
         heartbeat="scheduled GET /health", small="fresh GET /health",
         child_sampling="recursive /proc RSS, ~3ms, shared pages counted per process, missed peaks possible")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        repo, tip, blob = fixture(root)
        refs = command(repo, "show-ref", "--dereference")
        emit("fixture", payload_bytes=12 * MIB, seed=768, tip=tip.decode(), blob=blob.decode(),
             refs_sha256=hashlib.sha256(refs).hexdigest())
        for path in ("direct", "cgi"):
            if path == "cgi":
                command(repo, "config", "http.uploadpack", "true")
            expected_config = (repo / "config").read_bytes()
            assert (expected_config == CONFIG) == (path == "direct")
            for tls in (False, True):
                transport = "https" if tls else "http"
                rows = []
                for pair in range(args.pairs):
                    row = {}
                    for position, mode in enumerate(MODES if pair % 2 == 0 else MODES[::-1]):
                        assert (repo / "config").read_bytes() == expected_config
                        row[mode] = sample(binaries[mode], root, tls, mode, refs)
                        emit("sample", transport=transport, path=path, pair=pair, position=position,
                             mode=mode, **row[mode])
                    if row["sync"]["bytes"] != row["ready"]["bytes"]:
                        raise RuntimeError("mirror pack sizes differ")
                    rows.append(row)
                summarize(transport, path, rows)
    emit("complete", pairs_per_case=args.pairs, samples=args.pairs * 8)


if __name__ == "__main__":
    main()
