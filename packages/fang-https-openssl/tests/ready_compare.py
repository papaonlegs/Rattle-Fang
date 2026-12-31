"""Linux loopback diagnostic. Two TLS slots, one held, 96 timed short requests."""
import argparse
import contextlib
import json
import math
from pathlib import Path
import re
import statistics
import subprocess
import tempfile
import sys
import time

from https_integration import (CLOSE_GET, HEALTH, Fixture, acknowledge, credentials, finish_fixture,
                               open_tls, read_checkpoint, read_chunk, read_response)

COUNT = 96
RELEASE = b"POST /release HTTP/1.1\r\nHost:x\r\nConnection: close\r\nContent-Length: 0\r\n\r\n"


def snapshot(process):
    directory = Path("/proc") / str(process.pid)
    cpus = {t.name: int((t / "schedstat").read_text().split()[0])
            for t in (directory / "task").iterdir()}
    peak = next(int(line.split()[1]) for line in (directory / "status").read_text().splitlines()
                if line.startswith("VmHWM:"))
    return cpus, peak


def timed(f):
    elapsed = []
    before, _ = snapshot(f.process)
    started = time.monotonic_ns()
    for _ in range(COUNT):
        t = time.monotonic_ns()
        assert f.request(CLOSE_GET)[0] == HEALTH
        elapsed.append(time.monotonic_ns() - t)
    wall = time.monotonic_ns() - started
    after, peak = snapshot(f.process)
    assert before.keys() == after.keys(), "thread set changed inside sample"
    cpu = sum(after[k] - before[k] for k in before)
    assert cpu > 0
    elapsed.sort()
    result = {f"p{q}_us": elapsed[math.ceil(q * COUNT / 100) - 1] / 1000 for q in (50, 95, 99)}
    return dict(result, requests=COUNT, errors=0, peak_rss_kib=peak,
                server_cpu_us_per_request=cpu / (COUNT * 1000), requests_per_second=COUNT * 1e9 / wall)


def sample(binary, root, inputs, kind):
    baseline = kind == "sync"
    mode = "streams" if baseline else "measure"
    process = subprocess.Popen([binary, *inputs, mode, "100"], text=True, stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        ready = process.stdout.readline()
        assert ready.startswith("READY "), ready
        f = Fixture(process, int(ready.split()[1]), root)
        if not baseline:
            read_checkpoint(process, "MEASURE_READY\n", 5)
        for _ in range(2):
            assert f.request(CLOSE_GET)[0] == HEALTH
        path = {"sync": b"/events", "binary": b"/binary?hold", "completion": b"/pending"}[kind]
        with open_tls(f) as sock, sock.makefile("rb") as reader:
            sock.sendall(b"GET " + path + b" HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n")
            if not baseline:
                read_checkpoint(process, "PAUSED\n", 4)
            if kind != "completion":
                status, headers, _ = read_response(reader)
                assert status == b"HTTP/1.1 200 OK\r\n" and headers[b"transfer-encoding"] == b"chunked"
                read_chunk(reader, b"data: one\n\n" if baseline else b"\0\xff")
            result = timed(f)
            if kind == "binary":
                wire = f.request(b"GET /control?release HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n")[0]
                assert wire.endswith(b"\r\n\r\nok")
            else:
                assert f.request(RELEASE)[0].endswith(b"\r\n\r\nreleased")
            if kind == "completion":
                status, headers, body = read_response(reader)
                assert status == b"HTTP/1.1 200 OK\r\n" and body == b"done"
            else:
                read_chunk(reader, b"data: two\n\n" if baseline else b"\x11")
                read_chunk(reader, b"")
            assert reader.read(1) == b""
        assert f.count == 100
        if baseline:
            with contextlib.redirect_stdout(sys.stderr):
                read_checkpoint(process, "STREAMS_FDS_READY\n", 10)
        acknowledge(f)
        output = finish_fixture(process)
        assert process.returncode == 0, output
        return result
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base_binary")
    parser.add_argument("candidate_binary")
    parser.add_argument("base_commit")
    parser.add_argument("candidate_commit")
    parser.add_argument("--rounds", default=5, type=int, choices=range(3, 21))
    args = parser.parse_args()
    for sha in (args.base_commit, args.candidate_commit):
        if not re.fullmatch("[0-9a-f]{40}", sha):
            parser.error("use full lowercase Git revisions")
    if not __debug__:
        parser.error("response checks require Python assertions")
    records = []
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        root, _, chains, keys, expired, _, invalid = credentials(directory)
        inputs = list(map(str, [chains[0], keys[0], chains[1], keys[1], expired, root,
                                directory / "ca.key", *invalid]))
        for repeat in range(args.rounds):
            order = ["sync", "completion", "binary"]
            if repeat % 2:
                order.reverse()
            for kind in order:
                binary = args.base_binary if kind == "sync" else args.candidate_binary
                commit = args.base_commit if kind == "sync" else args.candidate_commit
                record = dict(sample(binary, root, inputs, kind), commit=commit, case=kind, repeat=repeat)
                print(json.dumps(record), flush=True)
                records.append(record)
    for case in ("sync", "completion", "binary"):
        for metric in ("server_cpu_us_per_request", "p50_us", "p95_us", "p99_us",
                       "requests_per_second", "peak_rss_kib"):
            values = [r[metric] for r in records if r["case"] == case]
            print(json.dumps(dict(case=case, metric=metric, median=statistics.median(values),
                                  stdev=statistics.stdev(values), low=min(values), high=max(values))))


if __name__ == "__main__":
    main()
