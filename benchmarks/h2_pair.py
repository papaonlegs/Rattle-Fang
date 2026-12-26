#!/usr/bin/env python3
"""Compare the HTTP/2 listener of two Fang builds on one runner, with A/A samples beside the A/B ones.

It measures streams on short connections, the same work beside silent connections, one request on each connection, one
connection more than there are slots, and how the server ends a connection after a protocol error. Each sample records
latency, CPU, memory, the way connections ended and the kernel's reset and listen queue counters.

It covers plain HTTP/2 only: not TLS, dynamic-table stress, flow-control stalls or more load than this generator is known to
produce. The client is this one Python process, which runs Python code on one core at a time.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import resource
import select
import socket
import statistics
import subprocess
import sys
import threading
import time

# The hosted interpreter uses -I. Import only the adjacent harness.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from controlled import ARMS, SQUARE, build_of, revision


SCHEMA = 1
REPETITIONS = 8
HARNESS = ("h2_pair.py", "controlled.py", "run.py")
FIXTURE = ("h2_server.rt", "BUILD.bazel")
# What the server is built to allow, not observed here. h2_server.rt sets the first three, and src/http2_server.rt:19-32 the
# next four with the listen backlog in its `bind`. The last four are the limits of one connection in src/http2_state.rt.
SERVER_LIMITS = dict(connections=64, workers=4, drain_seconds=2, waiting_tasks=32, wire_timeout_seconds=5, idle_timeout_seconds=30,
                     listen_backlog=4096, concurrent_streams=16, stream_burst=32, streams_per_second=64, lifetime_streams=1024)
SLOTS = SERVER_LIMITS["connections"]
THREADS = 4
# Fang admits 32 new streams on a connection as an initial burst, then 64 a second, and answers more with
# ENHANCE_YOUR_CALM. A connection here therefore carries 32 streams and the next one follows it. The limit of 16 streams
# that are open together is another one.
STREAMS = 32
TIMEOUT = 5
# A close case stops after this many silent connections, because each one costs the whole timeout.
TIMEOUT_LIMIT = 5
SATURATED = 0.85
# At least ten observations lie beyond each percentile that is reported.
PERCENTILES = {50: 20, 95: 200, 99: 1000}
# The action that proves and links the server, and the arguments that would weaken it.
VERDICT = ("//:h2_server", "RattleVerdict")
WEAKER = ("--fallback", "--axiom")
KERNEL = {"netstat": ("TcpExt:", ("TCPAbortOnData", "TCPAbortOnClose", "ListenOverflows", "ListenDrops")),
          "snmp": ("Tcp:", ("OutRsts", "EstabResets"))}
COUNTERS = tuple(name for _, names in KERNEL.values() for name in names)
ENDINGS = {"eof": "Clean EOF", "reset": "Reset", "broken pipe": "Broken pipe", "timeout": "Timeout", "cut": "Cut frame"}
OUTCOMES = {"answered": "Answered", "eof": "EOF", "reset": "Reset", "broken pipe": "Broken pipe", "refused": "Refused", "timeout": "Timeout"}
PREFACE = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
DATA, HEADERS, SETTINGS, PING, GOAWAY, WINDOW_UPDATE = 0, 1, 4, 6, 7, 8
END_STREAM, ACK, END_HEADERS = 1, 1, 4
PROTOCOL_ERROR = 1
# GET and http are entries of the static table. The path and the authority take their names from it, each with a plain value
# after its length, and add nothing to the dynamic table.
HEALTH = b"\x82\x86\x04\x07/health\x01\x09localhost"


class Failure(Exception):
    """The peer did something that this client does not expect."""


def frame(kind, flags, stream, payload=b""):
    return len(payload).to_bytes(3, "big") + bytes((kind, flags)) + stream.to_bytes(4, "big") + payload


def decode(data):
    """The first whole frame as kind, flags, stream, payload and its length on the wire, or None while a part is missing.
    The reserved bit before the stream is ignored, as RFC 9113 requires."""
    if len(data) < 9:
        return None
    size = int.from_bytes(data[:3], "big")
    if size > 16384:
        raise Failure(f"a frame of {size} bytes")
    if len(data) < 9 + size:
        return None
    return data[3], data[4], int.from_bytes(data[5:9], "big") & 0x7fffffff, bytes(data[9:9 + size]), 9 + size


def status_of(block):
    """The status of a response. Fang begins every field block with a table size update to zero, then writes the status as
    a plain literal."""
    if block[:1] != b"\x20":
        raise Failure(f"no table size update to zero before {bytes(block[:8]).hex()}")
    block = block[1:]
    if block[:1] == b"\x88":
        return b"200"
    if len(block) >= 5 and block[0] in (0x08, 0x18, 0x48) and block[1] == 3:
        return bytes(block[2:5])
    raise Failure(f"no readable status in {bytes(block[:8]).hex()}")


def kind_of(error):
    for kind, name in ((TimeoutError, "timeout"), (ConnectionResetError, "reset"), (BrokenPipeError, "broken pipe"),
                       (ConnectionRefusedError, "refused"), (EOFError, "eof")):
        if isinstance(error, kind):
            return name
    return type(error).__name__


class Client:
    """One connection after its preface and SETTINGS exchange. Every read and write stops after TIMEOUT seconds."""

    def __init__(self, port):
        self.buffer = bytearray()
        self.goaway = self.goaway_ns = self.ending = self.ended_ns = None
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT)
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.sock.sendall(PREFACE + frame(SETTINGS, 0, 0))
            waiting = {0, ACK}
            while waiting:
                kind, flags, stream, _ = self.frame()
                if kind != SETTINGS or stream or flags not in waiting:
                    raise Failure(f"frame {kind} with flags {flags} during the SETTINGS exchange")
                waiting.remove(flags)
                if not flags:
                    self.sock.sendall(frame(SETTINGS, ACK, 0))
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        self.sock.close()

    def frame(self):
        while (found := decode(self.buffer)) is None:
            data = self.sock.recv(65536)
            if not data:
                raise EOFError("the server closed the connection")
            self.buffer += data
        del self.buffer[:found[4]]
        return found[:4]

    def responses(self, streams):
        """Yield each of these streams once its whole response has arrived and is a 200 with the body `ok`."""
        status, bodies = {}, {stream: b"" for stream in streams}
        while bodies:
            kind, flags, stream, payload = self.frame()
            if kind == WINDOW_UPDATE:
                continue
            if kind not in (DATA, HEADERS) or stream not in bodies:
                raise Failure(f"frame {kind} on stream {stream}: {payload[:8].hex()}")
            if kind == DATA:
                bodies[stream] += payload
            elif flags & END_HEADERS and stream not in status:
                status[stream] = status_of(payload)
            else:
                raise Failure("a header block in several frames, or a second one")
            if flags & END_STREAM:
                if (status.get(stream), bodies.pop(stream)) != (b"200", b"ok"):
                    raise Failure("wrong response")
                yield stream

    def get(self, stream=1):
        self.sock.sendall(frame(HEADERS, END_STREAM | END_HEADERS, stream, HEALTH))
        for _ in self.responses((stream,)):
            pass

    def read_end(self, until_goaway=False):
        """Read to the end of the connection, or to its GOAWAY. How it ends is a result here, not an error."""
        while self.ending is None and not (until_goaway and self.goaway_ns):
            try:
                kind, _, _, payload = self.frame()
            except (TimeoutError, ConnectionResetError, BrokenPipeError, EOFError) as error:
                self.ended_ns, self.ending = time.perf_counter_ns(), kind_of(error)
                if self.ending == "eof" and self.buffer:
                    self.ending = "cut"
            else:
                if kind == GOAWAY:
                    self.goaway, self.goaway_ns = int.from_bytes(payload[4:8], "big"), time.perf_counter_ns()

    def finish(self):
        """Leave with GOAWAY and wait for the server's end, so that its slot is free or may be taken by the next connection."""
        self.sock.sendall(frame(GOAWAY, 0, 0, bytes(8)))
        self.read_end()
        if (self.goaway, self.ending) != (0, "eof"):
            raise Failure(f"the connection ended with {self.ending} and GOAWAY code {self.goaway}")

    def silent(self):
        """Whether the connection is still open and the server sent nothing more."""
        self.sock.setblocking(False)
        try:
            self.sock.recv(1, socket.MSG_PEEK)
        except BlockingIOError:
            return not self.buffer
        except OSError:
            pass
        return False

    def offend(self):
        """Break the protocol with a PING on stream 3, then send 8 more bytes. Returns the start and a failure of the last send."""
        start = time.perf_counter_ns()
        self.sock.sendall(frame(PING, 0, 3, bytes(8)))
        try:
            self.sock.sendall(bytes(8))
        except (BrokenPipeError, ConnectionResetError) as error:
            return start, kind_of(error)
        return start, None


class Load:
    """What one case did and saw. `errors` are failures that make the sample invalid. `connections` are measured
    endings and `probes` what a new connection got: both are results."""

    def __init__(self, port, ticks=lambda: 0, sockets=lambda: 0):
        self.port, self.ticks, self.sockets = port, ticks, sockets
        self.expected = self.completed = 0
        self.latency_ns, self.connections, self.probes, self.interval, self.idle = {}, [], [], None, None
        # Without a connection, a server has only its listener.
        self.listeners = sockets()
        self.errors, self.details, self.lock = Counter(), [], threading.Lock()

    def fail(self, error):
        with self.lock:
            self.errors[kind_of(error)] += 1
            self.details.append(f"{type(error).__name__}: {error}")

    @contextlib.contextmanager
    def measure(self):
        ticks, client, start = self.ticks(), time.process_time(), time.monotonic()
        yield
        wall, used = time.monotonic() - start, time.process_time() - client
        self.interval = dict(seconds=wall, client_cpu_seconds=used, server_cpu_ticks=self.ticks() - ticks)

    def occupied(self):
        """How many connections the server holds now, by its own open sockets."""
        return self.sockets() - self.listeners

    def settle(self, connections):
        """Wait until the server holds no more connections than this, or the timeout. Returns how many it holds."""
        limit = time.monotonic() + TIMEOUT
        while (held := self.occupied()) > connections and time.monotonic() < limit:
            time.sleep(0.001)
        return held

    def observe(self, name, start, end):
        if end is not None:
            self.latency_ns.setdefault(name, []).append(end - start)

    def ended(self, client, send, **more):
        """Record a measured ending. A failed send may take the reset away from the next read, so it counts first."""
        if client.goaway not in (None, PROTOCOL_ERROR):
            raise Failure(f"GOAWAY code {client.goaway} after a protocol error")
        ending = send or client.ending
        self.connections.append(dict(goaway=client.goaway is not None, ending=ending, send=send, read=client.ending, **more))
        self.completed += 1
        self.limit_timeouts()

    def time_ending(self, client, start):
        self.observe("goaway", start, client.goaway_ns)
        self.observe("end", start, client.ended_ns if client.ending != "timeout" else None)

    def limit_timeouts(self):
        if sum("timeout" in (row.get("ending"), row.get("release"), row.get("outcome"))
               for row in (*self.connections, *self.probes)) >= TIMEOUT_LIMIT:
            raise Failure(f"{TIMEOUT_LIMIT} connections timed out")


def crowd(load, name, job):
    """Run the job in every client thread. It adds one latency for each finished operation."""
    times = [[] for _ in range(THREADS)]

    def work(mine):
        try:
            job(mine)
        except Exception as error:
            load.fail(error)

    with load.measure(), ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(work, times))
    load.latency_ns[name] = [value for mine in times for value in mine]
    load.completed = len(load.latency_ns[name])


def streams(load, connections, together=1, idle=0):
    """In each thread, one connection after another with STREAMS requests, `together` at a time, beside idle connections."""
    load.expected = THREADS * connections * STREAMS
    batches = [range(first, first + 2 * together, 2) for first in range(1, 2 * STREAMS, 2 * together)]
    requests = [(ids, b"".join(frame(HEADERS, END_STREAM | END_HEADERS, stream, HEALTH) for stream in ids)) for ids in batches]

    def job(times):
        for _ in range(connections):
            with Client(load.port) as client:
                for ids, request in requests:
                    start = time.perf_counter_ns()
                    client.sock.sendall(request)
                    for _ in client.responses(ids):
                        times.append(time.perf_counter_ns() - start)
                client.finish()

    held = []
    try:
        for _ in range(idle):
            held.append(Client(load.port))
        before = load.occupied()
        crowd(load, "stream", job)
        load.idle = dict(requested=idle, occupied_before=before, occupied_after=load.settle(idle),
                         open_at_end=sum(client.silent() for client in held))
        if load.idle["open_at_end"] != idle:
            raise Failure(f"only {load.idle['open_at_end']} of {idle} idle connections were still open")
    finally:
        for client in held:
            client.close()


def warm_up(load, connections=8):
    streams(load, connections)


def streams_sequential(load, connections=64):
    streams(load, connections)


def streams_multiplexed(load, connections=64):
    streams(load, connections, together=8)


def idle_admission_32(load, connections=64):
    streams(load, connections, idle=32)


def idle_admission_60(load, connections=64):
    streams(load, connections, idle=60)


def active_admission(load, count=250):
    """One request on each connection. The client closes without GOAWAY: after one, either side could end first."""
    load.expected = THREADS * count

    def job(times):
        for _ in range(count):
            start = time.perf_counter_ns()
            with Client(load.port) as client:
                client.get()
                times.append(time.perf_counter_ns() - start)

    crowd(load, "request", job)


def close_after_error(load, count=200):
    """The client reads to the end after its error, then closes."""
    load.expected = count
    with load.measure():
        for _ in range(count):
            with Client(load.port) as client:
                start, send = client.offend()
                client.read_end()
                load.time_ending(client, start)
                load.ended(client, send)


def close_held(load, count=64):
    """The client neither sends nor closes after its error. An EOF only shows that the server stopped writing, so the server's
    own list of open sockets tells when it let go of the connection."""
    load.expected = count
    with load.measure():
        for _ in range(count):
            with Client(load.port) as client:
                start, send = client.offend()
                client.read_end()
                released = load.settle(0) == 0
                load.observe("release", start, time.perf_counter_ns() if released else None)
                load.time_ending(client, start)
                load.ended(client, send, release="released" if released else "timeout")


def attempt(load, held, occupied):
    """Try one more connection with one request. What it gets is a result. Only a wrong answer is an error."""
    client, start = None, time.perf_counter_ns()
    try:
        try:
            client = Client(load.port)
            client.get()
            outcome = "answered"
        except (TimeoutError, ConnectionResetError, BrokenPipeError, ConnectionRefusedError, EOFError) as error:
            outcome = kind_of(error)
        load.observe("probe" if outcome == "answered" else "refusal", start, time.perf_counter_ns())
        load.probes.append(dict(held=held, occupied=occupied, outcome=outcome))
        load.limit_timeouts()
        if outcome == "answered":
            client.finish()
    finally:
        if client:
            client.close()


def closing_slots(load, rounds=20, slots=SLOTS):
    """Every slot holds a connection that the server ended and the client did not close. Then a new client comes."""
    load.expected = rounds * slots
    with load.measure():
        for _ in range(rounds):
            held = []
            try:
                for _ in range(slots):
                    held.append(Client(load.port))
                starts = [client.offend() for client in held]
                # Before the server has ended them all, it may refuse another connection. That is the case `slot-boundary`.
                for client in held:
                    client.read_end(until_goaway=True)
                occupied = load.occupied()
                load.observe("setup", starts[0][0], time.perf_counter_ns())
                attempt(load, slots, occupied)
                for client, (_, send) in zip(held, starts):
                    client.read_end()
                    load.ended(client, send)
            finally:
                for client in held:
                    client.close()


def slot_boundary(load, rounds=20, slots=SLOTS):
    """Silent connections in all slots but one, then one connection more. The same with a silent one in the last slot too."""
    load.expected, held = 2 * rounds, []

    def settled(connections):
        occupied = load.settle(connections)
        if occupied > connections:
            raise Failure(f"the server still holds {occupied} connections instead of {connections}")
        return occupied

    try:
        for _ in range(slots - 1):
            held.append(Client(load.port))
        with load.measure():
            for _ in range(rounds):
                attempt(load, slots - 1, settled(slots - 1))
                settled(slots - 1)
                with Client(load.port) as last:
                    attempt(load, slots, settled(slots))
                    last.finish()
                load.completed += 2
        if not all(client.silent() for client in held):
            raise Failure("a held connection ended")
    finally:
        for client in held:
            client.close()


CASES = {
    "streams-sequential": streams_sequential, "streams-multiplexed": streams_multiplexed,
    "idle-admission-32": idle_admission_32, "idle-admission-60": idle_admission_60, "active-admission": active_admission,
    "slot-boundary": slot_boundary,
    "close-after-error": close_after_error, "close-held": close_held, "closing-slots": closing_slots,
}
WARM_UP = "warm-up"
# Their throughput and CPU include opening and ending a connection for every STREAMS streams.
CONNECTION_INCLUSIVE = ("streams-sequential", "streams-multiplexed", "idle-admission-32", "idle-admission-60")
PROBING = ("slot-boundary", "closing-slots")
CLOSING = ("close-after-error", "close-held", "closing-slots")
SERIES = {
    "stream": "Latency per stream", "request": "Connect to response", "goaway": "Error to GOAWAY", "end": "Error to end of reading",
    "release": "Error to closed socket", "setup": "First error to new connection", "probe": "New connection to response",
    "refusal": "New connection to refusal",
}


def cpu_ticks(text):
    """User and system time from /proc/PID/stat. The name in parentheses can hold spaces and parentheses."""
    _, found, rest = text.rpartition(")")
    fields = rest.split()[11:13]
    if not found or len(fields) != 2 or not all(field.isdecimal() for field in fields):
        raise Failure("no processor time in the server's stat file")
    return sum(map(int, fields))


def memory_kib(text):
    """Peak and current resident memory from /proc/PID/status."""
    result = {}
    for key, name in (("peak_rss_kib", "VmHWM"), ("end_rss_kib", "VmRSS")):
        values = re.findall(rf"^{name}:\s*(\d+) kB$", text, re.MULTILINE)
        if len(values) != 1:
            raise Failure(f"{len(values)} readable {name} lines in the server's status file")
        result[key] = int(values[0])
    return result


def counters(text, group, names):
    """Named values from /proc/net/netstat or /proc/net/snmp, where a line of names comes before its line of values. A value
    that is missing, repeated or not a number is None, which means unavailable."""
    lines = [line.split()[1:] for line in text.splitlines() if line.startswith(group + " ")]
    if len(lines) != 2 or len(lines[0]) != len(lines[1]):
        return dict.fromkeys(names)
    found = {name: [value for title, value in zip(*lines) if title == name] for name in names}
    return {name: int(values[0]) if len(values) == 1 and values[0].isdecimal() else None for name, values in found.items()}


def kernel_counters(root=Path("/proc/net")):
    result = {}
    for file, (group, names) in KERNEL.items():
        try:
            text = (root / file).read_text()
        except OSError:
            text = ""
        result.update(counters(text, group, names))
    return result


def kernel_change(before, after):
    return {name: None if None in (before[name], after[name]) else after[name] - before[name] for name in COUNTERS}


def processor(text):
    """The model and the numbers of logical CPUs, cores and sockets from /proc/cpuinfo. What it does not name is None."""
    blocks = [dict(re.findall(r"^(.*?)\s*: (.*)$", block, re.MULTILINE)) for block in text.strip().split("\n\n")]
    blocks = [block for block in blocks if "processor" in block]
    sockets = {block.get("physical id") for block in blocks}
    cores = {(block.get("physical id"), block.get("core id")) for block in blocks}
    return dict(
        model=blocks[0].get("model name") if blocks else None, logical_cpus=len(blocks) or None,
        cores=len(cores) if blocks and not any(None in core for core in cores) else None,
        sockets=len(sockets) if blocks and None not in sockets else None)


def kernel_limits(root=Path("/proc/sys/net")):
    """The limits of the listen queues in this network namespace, or None where unavailable."""
    result = {}
    for name in ("core/somaxconn", "ipv4/tcp_max_syn_backlog"):
        try:
            result[name] = int((root / name).read_text())
        except (OSError, ValueError):
            result[name] = None
    return result


def listen_queue(text, port):
    """The accept queue of the listener on this port, from `ss -Hltn`: how many connections wait in it and how many may. Both
    are None when its line is missing, repeated or unreadable."""
    rows = [fields for fields in map(str.split, text.splitlines())
            if len(fields) >= 4 and fields[0] == "LISTEN" and fields[3].rpartition(":")[2] == str(port)]
    if len(rows) != 1 or not (rows[0][1].isdecimal() and rows[0][2].isdecimal()):
        return dict(waiting=None, limit=None)
    return dict(waiting=int(rows[0][1]), limit=int(rows[0][2]))


def observed_queue(port):
    """What the kernel reports for the server's listener. Without `ss`, or without its answer, nothing is known."""
    try:
        text = subprocess.run(["ss", "-Hltn"], capture_output=True, text=True, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        text = ""
    return listen_queue(text, port)


def open_sockets(pid):
    """How many sockets a process has open, its listener included."""
    count = 0
    for entry in Path(f"/proc/{pid}/fd").iterdir():
        # A descriptor can close between the listing and this look at it.
        with contextlib.suppress(FileNotFoundError):
            count += os.readlink(entry).startswith("socket:")
    return count


def percentile(values, percent):
    """The nearest rank, or None with too few observations to tell it from the maximum."""
    if len(values) < PERCENTILES[percent]:
        return None
    return sorted(values)[math.ceil(len(values) * percent / 100) - 1]


def metrics(row, ticks_per_second):
    interval, completed = row["interval"], row["completed"]
    latency = {name: dict(observations=len(values), max_ms=max(values) / 1e6, **{
        f"p{percent}_ms": None if (value := percentile(values, percent)) is None else value / 1e6 for percent in PERCENTILES})
        for name, values in row["latency_ns"].items()}
    share = interval["client_cpu_seconds"] / interval["seconds"]
    return dict(
        operations_per_second=completed / interval["seconds"], latency=latency, client_cpu_share=share, client_saturated=share > SATURATED,
        server_cpu_us_per_operation=1e6 * interval["server_cpu_ticks"] / ticks_per_second / completed,
        peak_rss_mib=row["peak_rss_kib"] / 1024, end_rss_mib=row["end_rss_kib"] / 1024)


def problem(row):
    """Why a sample is invalid, or None. The endings that a close case measures are results and never a reason."""
    if row["errors"]:
        return "; ".join(f"{count} × {kind}" for kind, count in row["errors"].items()) + f" ({row['details'][0]})"
    if row["completed"] != row["expected"] or not row["expected"]:
        return f"{row['completed']} of {row['expected']} operations completed"
    if not row["server_alive"] or row["server_exit_code"] != 0:
        return f"the server {'ended early' if not row['server_alive'] else 'did not stop cleanly'}, exit code {row['server_exit_code']}"
    return None


def ready(server):
    if not select.select([server.stdout], [], [], 10)[0]:
        raise Failure("the server did not announce its port")
    line = server.stdout.readline().decode()
    if not line.startswith("READY "):
        raise Failure(f"the server announced {line!r}")
    return int(line[6:])


def stop(server):
    """Send the byte that stops the server and return its exit code, or None if it had to be killed."""
    with contextlib.suppress(BrokenPipeError):
        server.stdin.write(b"\n")
    try:
        return server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
        server.wait()
        return None


def sample(binary, name, log, case=None):
    """Run one case against a fresh server. `log` receives its standard error."""
    load, memory, alive, before, queue = Load(None), {}, False, kernel_counters(), listen_queue("", None)
    with log.open("wb") as errors, subprocess.Popen(
            [binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, bufsize=0) as server:
        try:
            load = Load(ready(server), lambda: cpu_ticks(Path(f"/proc/{server.pid}/stat").read_text()), lambda: open_sockets(server.pid))
            queue = observed_queue(load.port)
            (case or {WARM_UP: warm_up, **CASES}[name])(load)
            memory = memory_kib(Path(f"/proc/{server.pid}/status").read_text())
        except Exception as error:
            load.fail(error)
        finally:
            alive = server.poll() is None
            code = stop(server)
    after = kernel_counters()
    row = dict(
        expected=load.expected, completed=load.completed, errors=dict(load.errors), details=load.details[:20], idle=load.idle,
        interval=load.interval, latency_ns=load.latency_ns, connections=load.connections, probes=load.probes, server_alive=alive, server_exit_code=code,
        kernel=kernel_change(before, after), listen_queue=queue, **memory)
    row["reason"] = problem(row)
    row["status"] = "failed" if row["reason"] else "passed"
    if not row["reason"]:
        row["metrics"] = metrics(row, os.sysconf("SC_CLK_TCK"))
    return row


def schedule(repetitions):
    """Yield every sample in run order, with the balanced rows of the controlled comparison."""
    for repetition in range(1, repetitions + 1):
        for case in CASES:
            for index in SQUARE[(repetition - 1) % len(SQUARE)]:
                yield repetition, case, ARMS[index]


def middle(values):
    return None if not values or None in values else statistics.median(values)


def compare(rows, value):
    """One metric of one case: the median of each arm, then head against base and each build's second arm against its first."""
    arms = {arm: [value(row) for row in rows if row["arm"] == arm] for arm in ARMS}
    result = {arm: middle(values) for arm, values in arms.items()}
    base, head = (middle([entry for arm in ARMS if build_of(arm) == build for entry in arms[arm]]) for build in ("base", "head"))
    result.update(head_base=run.percent_change(head, base), base_copies=run.percent_change(result["base-2"], result["base-1"]),
                  head_copies=run.percent_change(result["head-2"], result["head-1"]))
    return result


def show(value):
    return "n/a" if value is None else f"{value:,.0f}" if value >= 1000 else f"{value:.1f}" if value >= 100 else f"{value:.3f}"


def table(rows):
    """The table of one case."""
    inclusive = rows[0]["case"] in CONNECTION_INCLUSIVE
    unit, note = ("stream", ", connection-inclusive") if inclusive else ("operation", "")
    limited = any(row["metrics"]["client_saturated"] for row in rows)

    def line(title, value, ranked=True):
        found = compare(rows, value)
        changes = ("client-limited" if not ranked else "n/a" if found[name] is None else f"{found[name]:+.1f}%" for name in ("head_base", "base_copies", "head_copies"))
        return f"| {title} | " + " | ".join([*(show(found[arm]) for arm in ARMS), *changes]) + " |"

    lines = ["| Median over the repetitions | " + " | ".join(ARMS) + " | A/B: head against base | A/A: base arms | A/A: head arms |",
             "| --- |" + " ---: |" * (len(ARMS) + 3), line(f"{unit.capitalize()}s/s{note}", lambda row: row["metrics"]["operations_per_second"], not limited)]
    for name in [name for name in SERIES if any(name in row["metrics"]["latency"] for row in rows)]:
        # An ending without a GOAWAY leaves a sample without that series.
        found = [row["metrics"]["latency"].get(name, dict(observations=0)) for row in rows]
        counts = sorted({entry["observations"] for entry in found})
        number = f"{counts[0]:,}" if len(counts) == 1 else f"{counts[0]:,} to {counts[-1]:,}"
        for key, title in (("p50_ms", "P50"), ("p95_ms", "P95"), ("p99_ms", "P99"), ("max_ms", "maximum")):
            lines.append(line(f"{SERIES[name]}, {title} ms (n = {number})",
                              lambda row: row["metrics"]["latency"].get(name, {}).get(key)))
    for key, title in (("server_cpu_us_per_operation", f"Server CPU µs/{unit}{note}"), ("client_cpu_share", "Client CPU, cores"),
                       ("peak_rss_mib", "Server peak MiB"), ("end_rss_mib", "Server MiB at the end")):
        lines.append(line(title, lambda row: row["metrics"][key]))
    return lines


def by_arm(samples, cases):
    for case in cases:
        for arm in ARMS:
            yield case, arm, [row for row in samples if (row["case"], row["arm"]) == (case, arm)]


def span(values):
    """All values of a count that should not vary: one number, or the smallest and the largest. A missing one is named first."""
    values = set(values)
    found = (["unavailable"] if None in values else []) + sorted(map(str, values - {None}), key=int)
    return "n/a" if not found else found[0] if len(found) == 1 else f"{found[0]} to {found[-1]}"


def endings(samples):
    """How connections ended in the close cases, over all repetitions of an arm."""
    lines = ["| Case | Arm | Connections | GOAWAY received | " + " | ".join(ENDINGS.values()) + " | Socket not released |",
             "| --- | --- |" + " ---: |" * (len(ENDINGS) + 3)]
    for case, arm, rows in by_arm(samples, CLOSING):
        ended = [connection for row in rows for connection in row["connections"]]
        cells = [len(ended), sum(connection["goaway"] for connection in ended),
                 *(sum(connection["ending"] == ending for connection in ended) for ending in ENDINGS),
                 sum(connection["release"] == "timeout" for connection in ended) if case == "close-held" else ""]
        lines.append(f"| {case} | {arm} | " + " | ".join(map(str, cells)) + " |")
    return lines


def admissions(samples):
    """What one more connection got while the client held others."""
    lines = ["| Case | Arm | Held by the client | Open at the server | New connections | " + " | ".join(OUTCOMES.values()) + " |",
             "| --- | --- |" + " ---: |" * (len(OUTCOMES) + 3)]
    for case, arm, rows in by_arm(samples, PROBING):
        probes = [probe for row in rows for probe in row["probes"]]
        for held in sorted({probe["held"] for probe in probes}):
            group = [probe for probe in probes if probe["held"] == held]
            cells = [held, span(probe["occupied"] for probe in group), len(group),
                     *(sum(probe["outcome"] == outcome for probe in group) for outcome in OUTCOMES)]
            lines.append(f"| {case} | {arm} | " + " | ".join(map(str, cells)) + " |")
    return lines


def kernel(samples):
    """The kernel's counts over all repetitions of an arm. One unavailable value leaves no sum."""
    lines = ["| Case | Arm | " + " | ".join(COUNTERS) + " |", "| --- | --- |" + " ---: |" * len(COUNTERS)]
    for case, arm, rows in by_arm(samples, CASES):
        values = [[row["kernel"][name] for row in rows] for name in COUNTERS]
        lines.append(f"| {case} | {arm} | " + " | ".join("unavailable" if None in found else str(sum(found)) for found in values) + " |")
    return lines


def summary(report):
    metadata = report["metadata"]
    lines = [f"## HTTP/2 comparison: {report['status']}", "",
             f"Base `{metadata['revisions']['base']}` · head `{metadata['revisions']['head']}` · pair from: "
             f"{metadata['provenance'].get('pair source', 'the command line')}", "",
             *(f"- {name}: `{value}`" for name, value in metadata["provenance"].items() if name != "pair source"),
             f"- harness commit: `{metadata['harness_commit']}`",
             *(f"- SHA-256 of the {build} program: `{metadata['binaries'][build]['sha256']}`" for build in ("base", "head")),
             *(f"- SHA-256 of `{name}`: `{digest}`" for name, digest in {**metadata["fixture"], **metadata["harness"]}.items()),
             "- runner: {model}, logical CPUs {logical_cpus}, cores {cores}, sockets {sockets}".format(**metadata["processor"]),
             "- listen queue limit that the kernel reports for the server, over all samples: "
             + span(row["listen_queue"]["limit"] for row in (*report["warm_ups"], *report["samples"]))
             + f" (the server asks for {metadata['server_limits']['listen_backlog']})", ""]
    if report["status"] == "incomplete":
        # Written before the first sample. It stays if the run is stopped, and the samples that ended are in the progress file.
        lines += [f"**No comparison: the run did not finish.** {report['planned_samples']} measured samples were planned. "
                  "`progress.jsonl` holds every sample that ended, with the server's standard error for each."]
        return "\n".join(lines) + "\n"
    if report["status"] != "passed":
        failed = [row for row in (*report["warm_ups"], *report["samples"]) if row["status"] != "passed"]
        lines += [f"**No comparison.** {len(report['samples'])} of {report['planned_samples']} measured samples ran. "
                  f"{len(failed)} samples were invalid, warm-ups included.",
                  "", *(f"- `{row['logs']}`: {row['reason']}" for row in failed[:20]), "",
                  "`progress.jsonl` holds every sample up to there. See also the server's standard error for each sample."]
        return "\n".join(lines) + "\n"
    if metadata["identical_builds"]:
        lines += ["**Base and head are the same executable, byte for byte.** Every comparison below is an A/A control.", ""]
    lines += [
        f"{report['repetitions']} repetitions of {len(CASES)} cases and {len(ARMS)} arms, each sample with a fresh server. Two arms run "
        "the same executable. The A/B column compares the medians over both arms of a build. The A/A columns compare the two arms of "
        "one build and show how far samples differ without any change.", "",
        f"- {len(report['warm_ups'])} warm-up samples, one for each arm, ran before the schedule. `results.json` keeps them apart, and no "
        "comparison uses them.",
        "- There is no pass or fail threshold. One run on a shared runner is not a performance claim.",
        "- Two builds may end connections differently by design: one can close at once, another first wait for the client. The times of "
        "the close cases are not a regression signal by themselves.",
        f"- The client is one Python process with {THREADS} threads. It runs Python code on one core at a time, and the kernel's part of its "
        f"work may add to that. A sample above {SATURATED} cores is marked as saturated, and one such sample makes its case client-limited.",
        "- In a client-limited case each thread waits for an answer before it sends again, and the client sets the pace. Such a closed loop "
        "can't show how much the server could serve or which build serves more, so throughput is printed but not compared. It still "
        "compares server CPU, memory and latency at the load that this client produced; that latency includes the client's own delays.",
        f"- Throughput and server CPU of the stream and idle cases are connection-inclusive: they include opening and ending a connection "
        f"for every {STREAMS} streams. Latency there is per stream, without the connection.",
        "- A percentile needs ten observations beyond it, so P99 needs 1,000. Otherwise the table says n/a and the maximum remains.",
        "- Server CPU is counted in clock ticks, usually of 10 ms, so it is coarse in the short close cases.", ""]
    for case in CASES:
        rows = [row for row in report["samples"] if row["case"] == case]
        saturated = sum(row["metrics"]["client_saturated"] for row in rows)
        lines += [f"### {case}", "", *table(rows), "", f"Client saturated in {saturated} of {len(rows)} samples.", ""]
        if case.startswith("idle-"):
            idle = [row["idle"] for row in rows]
            lines += ["Idle connections requested: {}. Slots occupied before the work: {}, after it: {}.".format(
                *(span(entry[key] for entry in idle) for key in ("requested", "occupied_before", "occupied_after"))), ""]
    lines += ["### How connections ended", "", "Sums over the repetitions.", "", *endings(report["samples"]), "",
              "### One connection more", "", "Sums over the repetitions. In `slot-boundary` the held connections are silent. In "
              "`closing-slots` the server had ended them.", "", *admissions(report["samples"]), "",
              "### Kernel counters", "", "Sums over the repetitions. They cover the whole sample and both ends of each connection, "
              "because client and server share the network namespace. The Listen counters show a full listen queue.", "",
              *kernel(report["samples"]), "", "See `results.json` for the order, every latency, every ending and all counters."]
    return "\n".join(lines) + "\n"


def measure(report, binaries, output, sampler=sample):
    """Run the whole schedule. An invalid sample fails the run at its end, after everything is written."""
    begin = time.monotonic()

    def publish():
        (output / "results.json").write_text(json.dumps(report) + "\n")
        (output / "summary.md").write_text(summary(report))
        (output / "hashes.txt").write_text("".join(
            f"{hashlib.sha256((output / name).read_bytes()).hexdigest()}  {name}\n" for name in ("results.json", "summary.md")))

    def collect(rows, repetition, case, arm):
        logs = f"{case}-{repetition}-{arm}"
        row = dict(sequence=len(report["warm_ups"]) + len(report["samples"]) + 1, case=case, arm=arm, repetition=repetition, logs=logs,
                   started_seconds=time.monotonic() - begin, **sampler(binaries[build_of(arm)], case, output / f"{logs}.stderr.log"))
        row["finished_seconds"] = time.monotonic() - begin
        rows.append(row)
        with (output / "progress.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
        if row["reason"]:
            print(f"{logs}: {row['reason']}", file=sys.stderr)

    publish()
    for arm in ARMS:
        collect(report["warm_ups"], 0, WARM_UP, arm)
    for repetition, case, arm in schedule(report["repetitions"]):
        collect(report["samples"], repetition, case, arm)
    report["status"] = "failed" if any(row["reason"] for row in (*report["warm_ups"], *report["samples"])) else "passed"
    publish()
    return int(report["status"] != "passed")


def digests(names):
    return {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in names}


def provenance(text):
    """What the workflow knows about the pair and the builds, as lines of `name=value`."""
    result = {}
    for line in text.splitlines():
        name, found, value = line.partition("=")
        if not found or not value or name in result or not re.fullmatch(r"[a-z0-9 ]+", name):
            raise Failure(f"malformed or repeated provenance: {line!r}")
        result[name] = value
    return result


def verdict(graph):
    """What to keep of the one action that proves and links the server, in Bazel's action graph with command lines.

    That action may not try again with a weaker build and may assume no axiom. Its arguments are counted and digested, and
    not kept.
    """
    targets = {item.get("id"): item.get("label") for item in graph.get("targets", [])}
    actions = [item for item in graph.get("actions", []) if item.get("mnemonic") == VERDICT[1]]
    if len(actions) != 1 or targets.get(actions[0].get("targetId")) != VERDICT[0]:
        raise Failure(f"the graph does not hold exactly one {VERDICT[1]} action, of {VERDICT[0]}")
    if any(str(item.get("label", "")).endswith(".verdict.axioms") for item in graph.get("pathFragments", [])):
        raise Failure("the verdict declares a list of axioms")
    files = {}
    for item in actions[0].get("paramFiles", []):
        if item["execPath"] in files:
            raise Failure("a parameter file is listed twice")
        files[item["execPath"]] = item["arguments"]

    def expand(arguments, seen=()):
        for argument in arguments:
            if not argument.startswith("@"):
                yield argument
            elif argument[1:] in files and argument[1:] not in seen:
                yield from expand(files[argument[1:]], (*seen, argument[1:]))
            else:
                raise Failure("a parameter file is missing or names itself")

    arguments = list(expand(actions[0].get("arguments", [])))
    if len(arguments) < 2 or Path(arguments[0]).name != "rattle" or arguments[1] != "verdict":
        raise Failure("the action is not the compiler's verdict command")
    if arguments.count("--no-fallback") != 1:
        raise Failure("the verdict does not have --no-fallback exactly once")
    if any(argument.split("=")[0] in WEAKER or argument.startswith("--no-fallback=") for argument in arguments):
        raise Failure("the verdict may fall back or assumes an axiom")
    return dict(arguments=len(arguments), sha256=hashlib.sha256("\0".join(arguments).encode()).hexdigest())


def main(arguments=None, sampler=sample):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measured = commands.add_parser("measure", help="run the balanced samples")
    measured.add_argument("--base", type=revision, required=True)
    measured.add_argument("--head", type=revision, required=True)
    measured.add_argument("--bin-dir", type=Path, required=True, help="holds one executable named after each commit")
    measured.add_argument("--output", type=Path, required=True)
    measured.add_argument("--repetitions", type=int, default=REPETITIONS, help="a multiple of four, for a balanced order")
    measured.add_argument("--provenance", type=Path, help="lines of name=value to keep with the results")
    checked = commands.add_parser("verdict", help="require the no-fallback, zero-axiom verdict of the server in an action graph")
    checked.add_argument("graph", type=Path, help="bazel aquery --output=jsonproto with command lines and parameter files")
    args = parser.parse_args(arguments)
    if args.command == "verdict":
        try:
            kept = verdict(json.loads(args.graph.read_text()))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, Failure) as error:
            parser.error(f"{args.graph}: {error}")
        print(f"{VERDICT[1]} of {VERDICT[0]}: --no-fallback once, no --fallback and no --axiom, no list of axioms; "
              f"{kept['arguments']} arguments with SHA-256 {kept['sha256']}")
        return 0
    if args.base == args.head:
        parser.error("base and head must differ")
    if args.repetitions < 1 or args.repetitions % len(SQUARE):
        parser.error(f"repetitions must be a multiple of {len(SQUARE)}")
    try:
        known = provenance(args.provenance.read_text()) if args.provenance else {}
    except (OSError, ValueError, Failure) as error:
        parser.error(str(error))
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "results.json").exists():
        parser.error(f"{args.output} already holds a run")
    revisions = dict(base=args.base, head=args.head)
    binaries = {build: args.bin_dir.resolve() / commit for build, commit in revisions.items()}
    images = run.binary_identity(binaries)
    metadata = dict(
        revisions=revisions, provenance=known, binaries=images, identical_builds=images["base"]["sha256"] == images["head"]["sha256"],
        harness=digests(HARNESS), fixture=digests(FIXTURE), server_limits=SERVER_LIMITS,
        harness_commit=os.getenv("GITHUB_SHA"), rattle_commit=os.getenv("RATTLE_COMMIT"), run_id=os.getenv("GITHUB_RUN_ID"),
        run_attempt=os.getenv("GITHUB_RUN_ATTEMPT"), runner_image=os.getenv("ImageVersion"), python_version=platform.python_version(),
        uname=platform.uname()._asdict(), processor=processor(Path("/proc/cpuinfo").read_text()), kernel_limits=kernel_limits(),
        open_file_limit=dict(zip(("soft", "hard"), resource.getrlimit(resource.RLIMIT_NOFILE))), cpu_affinity=sorted(os.sched_getaffinity(0)),
        ticks_per_second=os.sysconf("SC_CLK_TCK"))
    order = [list(entry) for entry in schedule(args.repetitions)]
    report = dict(schema_version=SCHEMA, status="incomplete", repetitions=args.repetitions, planned_samples=len(order),
                  metadata=metadata, order=order, warm_ups=[], samples=[])
    return measure(report, binaries, args.output, sampler)


if __name__ == "__main__":
    sys.exit(main())
