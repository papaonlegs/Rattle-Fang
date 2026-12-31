"""Independent loopback clients for matched transport measurements on Linux."""
from contextlib import contextmanager, ExitStack
import importlib.util
import json
import math
import os
from pathlib import Path
import select
import socket
import ssl
import statistics
import subprocess
import sys
import tempfile
import time

# -I leaves script directories off sys.path. Load only the archived candidate's
# existing certificate generator, outside all timed intervals.
source = Path(__file__).resolve().parents[1] / "tests" / "https_integration.py"
spec = importlib.util.spec_from_file_location("https_peer", source)
peer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(peer)

ROUNDS = 5
WARMUP = 8
SHORT = 128
BULK = 8
BLOCK = bytes(range(256)) * 64
SIZE = 8 * 1024 * 1024
HZ = os.sysconf("SC_CLK_TCK")
HEALTH = b"GET /health"
CASES = ("health", "idle", "hold", "events", "wait", "process-hold", "download", "upload", "process")
READY = ("health", "idle", "hold", "wait", "download", "upload")
TEXT = b"text/plain; charset=utf-8"
BINARY = b"application/octet-stream"


def marker(proc):
    assert select.select([proc.stdout], [], [], 10)[0], "server control timeout"
    line = proc.stdout.readline(128)
    assert line, f"server exited before marker ({proc.poll()})"
    return line


def snapshot(proc):
    directory = Path("/proc") / str(proc.pid)
    cpus = {t.name: int((t / "schedstat").read_text().split()[0])
            for t in (directory / "task").iterdir()}
    peak = next(int(line.split()[1]) for line in (directory / "status").read_text().splitlines()
                if line.startswith("VmHWM:"))
    fields = (directory / "stat").read_text().rsplit(")", 1)[1].split()
    return cpus, peak, int(fields[13]) + int(fields[14])


def children(proc):
    tasks = Path("/proc") / str(proc.pid) / "task"
    return sorted(pid for task in tasks.iterdir() for pid in (task / "children").read_text().split())


def send(sock, request, size=None):
    wire = request + b" HTTP/1.1\r\nHost:localhost\r\nConnection: close\r\n"
    if size is not None:
        wire += f"Content-Length: {size}\r\n".encode("ascii")
    sock.sendall(wire + b"\r\n")


def headers(reader, media, size=None):
    assert reader.readline(8192) == b"HTTP/1.1 200 OK\r\n"
    fields = {}
    while True:
        line = reader.readline(8192)
        assert line.endswith(b"\r\n") and len(fields) <= 32
        if line == b"\r\n":
            break
        name, value = line[:-2].split(b": ", 1)
        assert name.lower() not in fields
        fields[name.lower()] = value
    expected = {b"connection": b"close", b"content-type": media}
    if size is None:
        expected[b"transfer-encoding"] = b"chunked"
    else:
        expected[b"content-length"] = str(size).encode("ascii")
    assert fields == expected, fields


def text_reply(reader, data):
    headers(reader, TEXT, len(data))
    assert reader.read(len(data)) == data
    assert reader.read(1) == b""


def chunk(reader, data):
    assert reader.readline(32) == f"{len(data):x}\r\n".encode("ascii")
    assert reader.read(len(data)) == data and reader.read(2) == b"\r\n"


def drain_process(reader):
    remaining = SIZE
    while remaining:
        line = reader.readline(32)
        size = int(line, 16)
        assert line == f"{size:x}\r\n".encode("ascii") and 0 < size <= min(65536, remaining)
        assert reader.read(size) == bytes(size) and reader.read(2) == b"\r\n"
        remaining -= size
    chunk(reader, b"")
    assert reader.read(1) == b""


class Server:
    def __init__(self, process, tls):
        self.process, self.tls = process, tls
        ready = marker(process)
        assert ready.startswith(b"READY "), ready
        self.address = ("127.0.0.1", int(ready.split()[1]))

    @contextmanager
    def connect(self, small=False, *, nodelay=False):
        with ExitStack() as stack:
            raw = stack.enter_context(socket.socket())
            if nodelay:
                raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                assert raw.getsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY) == 1
            if small:
                raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 65536)
            raw.settimeout(10)
            raw.connect(self.address)
            sock = raw
            if self.tls is not None:
                sock = stack.enter_context(self.tls.wrap_socket(
                    raw, server_hostname="localhost", suppress_ragged_eofs=False))
                assert sock.selected_alpn_protocol() == "http/1.1" and sock.version() == "TLSv1.3"
            reader = stack.enter_context(sock.makefile("rb", buffering=65536))
            yield sock, reader

    def request(self, case, engine):
        with self.connect() as (sock, reader):
            if case == "upload":
                send(sock, b"POST /upload", SIZE)
                for _ in range(SIZE // len(BLOCK)):
                    sock.sendall(BLOCK)
                text_reply(reader, b"stored")
            elif case == "download":
                send(sock, b"GET /download")
                fixed = engine == "fixed"
                headers(reader, BINARY, SIZE if fixed else None)
                for _ in range(SIZE // len(BLOCK)):
                    if fixed:
                        assert reader.read(len(BLOCK)) == BLOCK
                    else:
                        chunk(reader, BLOCK)
                if not fixed:
                    chunk(reader, b"")
                assert reader.read(1) == b""
            elif case == "process":
                send(sock, b"GET /process")
                headers(reader, BINARY)
                drain_process(reader)
            else:
                send(sock, HEALTH)
                text_reply(reader, b"healthy")

    @contextmanager
    def held(self, case):
        if case not in ("idle", "hold", "events", "wait", "process-hold"):
            yield
            return
        with self.connect(small=case == "process-hold") as (sock, reader):
            if case == "idle":
                yield
                send(sock, HEALTH)
                text_reply(reader, b"healthy")
                return
            if case == "process-hold":
                send(sock, b"GET /process")
                headers(reader, BINARY)
                # The child has a bounded pipe. Do not consume the payload
                # until all unrelated requests have passed.
                time.sleep(0.05)
                live = children(self.process)
                assert len(live) == 1, live
                yield
                assert children(self.process) == live, "child no longer held"
                drain_process(reader)
                assert not children(self.process), "unreaped child"
                return
            send(sock, b"GET /" + case.encode("ascii"))
            assert marker(self.process) == b"HELD\n"
            if case != "wait":
                headers(reader, b"text/event-stream" if case == "events" else BINARY)
                chunk(reader, b"data: one\n\n" if case == "events" else b"\0\xff")
            yield
            with self.connect() as (control, reply):
                send(control, b"POST /release", 0)
                text_reply(reply, b"ok")
            if case == "wait":
                text_reply(reader, b"done")
            else:
                chunk(reader, b"data: two\n\n" if case == "events" else b"\x11")
                chunk(reader, b"")
                assert reader.read(1) == b""


def sample(binary, engine, case, transport, tls, cert, key):
    proc = subprocess.Popen([binary, engine, transport, cert, key], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, bufsize=0)
    try:
        server = Server(proc, tls if transport == "https" else None)
        for _ in range(WARMUP):
            server.request("health", engine)
        bulk = case in ("download", "upload", "process")
        count = BULK if bulk else SHORT
        durations = []
        with server.held(case):
            before, _, start_children = snapshot(proc)
            start = time.monotonic_ns()
            for _ in range(count):
                begin = time.monotonic_ns()
                server.request(case, engine)
                durations.append(time.monotonic_ns() - begin)
            wall = time.monotonic_ns() - start
            after, rss, end_children = snapshot(proc)
        assert before.keys() == after.keys(), "thread set changed inside sample"
        cpu = sum(after[k] - before[k] for k in before)
        assert cpu > 0 and end_children >= start_children
        assert not children(proc), "server still owns children"
        proc.stdin.write(b"q")
        assert proc.wait(timeout=12) == 0
        assert proc.stdout.read() == b""
        ordered = sorted(durations)
        percentiles = {f"p{q}_us": ordered[math.ceil(q * count / 100) - 1] / 1000 for q in (50, 95, 99)}
        result = dict(percentiles, requests=count, errors=0, elapsed_ns=durations, wall_ns=wall,
                      server_threads=len(before), server_cpu_ns=cpu, server_cpu_us_per_request=cpu / (count * 1000),
                      peak_rss_kib=rss, requests_per_second=count * 1e9 / wall,
                      child_tick_hz=HZ, reaped_child_cpu_ticks=end_children - start_children)
        if bulk:
            result.update(payload_bytes_per_request=SIZE, payload_mib_per_second=count * SIZE * 1e9 / (wall * 1048576))
        if case == "process":
            result["child_cpu_us_per_request"] = (end_children - start_children) * 1e6 / (HZ * count)
        return result
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        proc.stdin.close()
        proc.stdout.close()


def stats(values):
    return {"median": statistics.median(values), "stdev": statistics.stdev(values),
            "min": min(values), "max": max(values)}


def summarize(out, records, base, candidate):
    assert len(records) == ROUNDS * 2 * (2 * len(CASES) + len(READY) + 1)
    summary = {"base": base, "candidate": candidate, "rounds": ROUNDS, "warmup": WARMUP,
               "samples": len(records), "errors": 0, "comparisons": []}
    lines = ["## HTTP/1 transport measurements", "", f"Base `{base}` and candidate `{candidate}`.", "",
             f"{ROUNDS} paired rounds per workload on one Linux loopback runner. "
             f"All {len(records)} timed samples completed with validated responses and no errors. "
             "Each row compares the candidate mode with the synchronous baseline for the same workload.", "",
             "Cells show the baseline median → candidate median. The final column shows the range of paired "
             "changes in server CPU per request. Full sample distributions and paired differences are in the artifacts.", "",
             "| Protocol | Workload | Mode | Requests/s | P99 µs | CPU µs/request | Peak KiB | Payload MiB/s | CPU range |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    index = {(r["transport"], r["case"], r["role"], r["mode"], r["round"]): r for r in records}
    assert len(index) == len(records)
    for transport in ("http", "https"):
        for case in CASES:
            for mode in ("sync", "ready", "fixed"):
                if mode == "ready" and case not in READY:
                    continue
                if mode == "fixed" and case != "download":
                    continue
                paired = [(index[transport, case, "base", "sync", i],
                           index[transport, case, "candidate", mode, i]) for i in range(ROUNDS)]
                metrics = {}
                for name in ("requests_per_second", "p50_us", "p95_us", "p99_us",
                             "server_cpu_us_per_request", "peak_rss_kib", "payload_mib_per_second",
                             "child_cpu_us_per_request"):
                    if name not in paired[0][0]:
                        continue
                    a = [row[name] for row, _ in paired]
                    b = [row[name] for _, row in paired]
                    delta = [100 * (y / x - 1) for x, y in zip(a, b)] if min(a) > 0 else None
                    metrics[name] = dict(base=stats(a), candidate=stats(b), paired_percent=delta,
                                         paired_percent_stats=stats(delta) if delta is not None else None)
                summary["comparisons"].append(dict(transport=transport, case=case, mode=mode, metrics=metrics))
                cells = [transport, case, mode]
                for name in ("requests_per_second", "p99_us", "server_cpu_us_per_request",
                             "peak_rss_kib", "payload_mib_per_second"):
                    metric = metrics.get(name)
                    cells.append(f"{metric['base']['median']:.1f} → {metric['candidate']['median']:.1f}"
                                 if metric else "—")
                cpu = metrics["server_cpu_us_per_request"]["paired_percent_stats"]
                cells.append(f"{cpu['min']:+.1f}% … {cpu['max']:+.1f}%")
                lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "Each short sample contains 128 new connections. Bulk samples contain eight 8 MiB "
              "transfers, so bulk P99 is the slowest transfer. TLS includes its handshake. The events "
              "case uses synchronous SSE on both revisions. The hold and wait cases time unrelated "
              "health requests while one producer or handler is paused. The process cases include the "
              "real process adapter. Server CPU excludes child CPU, which is recorded separately at "
              "Linux tick resolution for completed downloads. No cross-workload aggregate is calculated.", ""]
    (out / "summary.json").write_text(json.dumps(summary, indent=2, allow_nan=False) + "\n")
    (out / "summary.md").write_text("\n".join(lines))


def main():
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    base, candidate, base_binary, candidate_binary, destination = sys.argv[1:]
    out = Path(destination)
    records = []
    with tempfile.TemporaryDirectory() as temp, (out / "samples.jsonl").open("x") as raw:
        root, _, chains, keys, _, _, _ = peer.credentials(Path(temp))
        tls = ssl.create_default_context(cafile=str(root))
        tls.minimum_version = tls.maximum_version = ssl.TLSVersion.TLSv1_3
        tls.set_alpn_protocols(["http/1.1"])
        for repeat in range(ROUNDS):
            for transport in ("http", "https"):
                for case in CASES:
                    variants = [("base", "sync"), ("candidate", "sync")]
                    if case in READY:
                        variants.append(("candidate", "ready"))
                    if case == "download":
                        variants.append(("candidate", "fixed"))
                    if repeat % 2:
                        variants.reverse()
                    for role, engine in variants:
                        binary = base_binary if role == "base" else candidate_binary
                        metadata = dict(transport=transport, case=case, role=role, mode=engine,
                                        commit=base if role == "base" else candidate,
                                        round=repeat, index=len(records))
                        print(json.dumps(metadata), flush=True)
                        try:
                            result = sample(binary, engine, case, transport, tls, chains[0], keys[0])
                        except Exception as error:
                            raw.write(json.dumps(dict(metadata, errors=1, exception=type(error).__name__)) + "\n")
                            raise
                        record = dict(metadata, **result)
                        raw.write(json.dumps(record, allow_nan=False) + "\n")
                        raw.flush()
                        records.append(record)
    summarize(out, records, base, candidate)


if __name__ == "__main__":
    main()
