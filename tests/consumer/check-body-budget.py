"""Hold many uploads open and compare a server with a body budget with one without it.

Slow clients send all but the last byte of a body. Meanwhile the check counts the
refused uploads, measures small requests on another connection, and reads the memory
of the server. Then every upload ends, and the server must accept uploads again.
"""

import json
import re
import select
import socket
import subprocess
import sys
import time
from pathlib import Path

BINARY = "bazel-bin/body_budget_fixture"
BODY = 4 * 1024 * 1024
CLIENTS = 12
FITTING = 2
SMALL_REQUESTS = 2000
MIB = 1024 * 1024
BUSY = (b"HTTP/1.0 503 Service Unavailable\r\nConnection: close\r\nContent-Length: 20\r\n\r\n"
        b"Service Unavailable\n")


def expect(actual, expected, what):
    if actual != expected:
        raise ValueError(f"{what}: expected {expected!r}, got {actual!r}")


def connect(port):
    client = socket.create_connection(("127.0.0.1", port), timeout=20)
    client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    return client


def read_exactly(client, count):
    data = b""
    while len(data) < count:
        part = client.recv(count - len(data))
        if not part:
            raise ValueError(f"the server closed after {data!r}")
        data += part
    return data


def read_to_end(client):
    data = b""
    while part := client.recv(4096):
        data += part
    return data


def ok(text):
    head = f"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: {len(text)}\r\n\r\n"
    return (head + text).encode()


def upload_head(chunked, path="/upload", length=BODY, json_media=False):
    framing = "Transfer-Encoding: chunked" if chunked else f"Content-Length: {length}"
    media = "Content-Type: application/json\r\n" if json_media else ""
    return f"POST {path} HTTP/1.1\r\nHost: localhost\r\n{media}{framing}\r\n\r\n".encode()


def peak_memory(pid):
    status = Path(f"/proc/{pid}/status").read_text()
    return int(re.search(r"^VmHWM:\s+(\d+) kB$", status, re.MULTILINE)[1]) * 1024


def small_requests(port):
    """Latency of GET requests on one connection after another, in milliseconds."""
    times = []
    expected = ok("ready")
    while len(times) < SMALL_REQUESTS:
        with connect(port) as client:
            for _ in range(50):
                start = time.perf_counter()
                client.sendall(b"GET /ready HTTP/1.1\r\nHost: localhost\r\n\r\n")
                expect(read_exactly(client, len(expected)), expected, "small request")
                times.append((time.perf_counter() - start) * 1000)
    times.sort()
    return times[len(times) // 2], times[len(times) * 99 // 100]


def refuse(client):
    expect(read_to_end(client), BUSY, "refused upload")
    client.close()


def check_fixed_length(port, budget, path="/upload", length=BODY, json_media=False):
    """Declare every body first, so the refused clients have sent nothing in vain."""
    clients = [connect(port) for _ in range(CLIENTS)]
    for client in clients:
        client.sendall(upload_head(False, path, length, json_media))
    refused = []
    if budget:
        deadline = time.monotonic() + 10
        while len(refused) < CLIENTS - FITTING and time.monotonic() < deadline:
            waiting = [client for client in clients if client not in refused]
            refused += select.select(waiting, [], [], 1)[0]
    # An admitted upload has no answer yet.
    waiting = [client for client in clients if client not in refused]
    refused += select.select(waiting, [], [], 0.3)[0]
    for client in refused:
        refuse(client)
    admitted = [client for client in clients if client not in refused]
    expect(len(admitted), FITTING if budget else CLIENTS, "admitted uploads")
    return admitted


def check_chunked(port):
    """A chunked body needs room before its first byte."""
    with connect(port) as client:
        client.sendall(upload_head(True) + b"400\r\n" + b"x" * 1024 + b"\r\n1\r\n")
        refuse(client)


def check_recovery(port):
    with connect(port) as client:
        client.sendall(upload_head(False) + bytes(BODY))
        expect(read_exactly(client, len(ok(str(BODY)))), ok(str(BODY)), "upload after the load")


def run(budget):
    command = [BINARY, "budget"] if budget else [BINARY]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as server:
        try:
            port = int(server.stdout.readline().removeprefix("READY "))
            idle = peak_memory(server.pid)
            admitted = check_fixed_length(port, budget)
            for client in admitted:
                client.sendall(bytes(BODY - 1))
            if budget:
                check_chunked(port)
            p50, p99 = small_requests(port)
            for client in admitted[1:]:
                client.sendall(b"x")
                expect(read_exactly(client, len(ok(str(BODY)))), ok(str(BODY)), "slow upload")
                client.close()
            # A client that gives up returns its share too.
            admitted[0].close()
            time.sleep(0.2)
            for _ in range(2 * FITTING):
                check_recovery(port)
            peak = peak_memory(server.pid)
            if server.poll() is not None:
                raise RuntimeError(f"the server stopped: {server.returncode}")
            server.stdin.close()
            expect(server.wait(timeout=10), 0, "exit status")
        finally:
            if server.poll() is None:
                server.kill()
    name = "with a budget" if budget else "without a budget"
    print(f"{name}: {len(admitted)} of {CLIENTS} uploads admitted, peak {(peak - idle) / MIB:.1f} MiB above idle, "
          f"small requests p50 {p50:.3f} ms, p99 {p99:.3f} ms")
    return peak - idle


def run_json(path, payload, expected_count):
    """Two admitted 1 MiB JSON uploads in flight, then release and recover.

    The body reservation bounds buffered wire bytes; record RSS, not a purported
    JSON allocation quota. Sending both final bytes before reading either reply
    allows concurrent handlers without asserting that their allocations overlap.
    """
    expect(len(payload), MIB, "JSON workload bytes")
    # Python's standard JSON decoder independently validates this valid ASCII subset.
    decoded = json.loads(payload)
    if path == "/json-string":
        expect(isinstance(decoded, str), True, "reference JSON string")
    else:
        expect(isinstance(decoded, list) and all(item == 0 for item in decoded), True, "reference JSON array")
    expect(len(decoded), expected_count, "reference decoded count")
    del decoded
    expected = ok(str(expected_count))
    with subprocess.Popen([BINARY, "json-budget"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True) as server:
        admitted = []
        try:
            port = int(server.stdout.readline().removeprefix("READY "))
            idle = peak_memory(server.pid)
            admitted = check_fixed_length(port, True, path, len(payload), True)
            for client in admitted:
                client.sendall(payload[:-1])
            for client in admitted:
                client.sendall(payload[-1:])
            for client in admitted:
                expect(read_exactly(client, len(expected)), expected, "admitted JSON")
                client.close()
            # Reuse the aggregate budget after both callbacks release their request bodies.
            with connect(port) as client:
                client.sendall(upload_head(False, path, len(payload), True) + payload)
                expect(read_exactly(client, len(expected)), expected, "JSON recovery")
            peak = peak_memory(server.pid)
            server.stdin.close()
            expect(server.wait(timeout=10), 0, "JSON fixture exit")
        finally:
            for client in admitted:
                client.close()
            if server.poll() is None:
                server.kill()
    print(f"{path}: {FITTING}/{CLIENTS} admitted, peak {(peak - idle) / MIB:.1f} MiB above idle, "
          "both decoded and recovery passed")


def main():
    if sys.argv[1:] == ["--json"]:
        run_json("/json-string", b'"' + b"x" * (MIB - 2) + b'"', MIB - 2)
        many = b"[" + b",".join([b"0"] * 8191) + b"]"
        run_json("/json-nodes", many + b" " * (MIB - len(many)), 8191)
        return
    if len(sys.argv) != 1:
        raise ValueError("unexpected fixture argument")
    unbounded = run(False)
    bounded = run(True)
    if unbounded < CLIENTS * BODY * 0.9:
        raise ValueError(f"the load did not fill memory: {unbounded} bytes")
    # While a body grows, its old and new buffers exist together.
    allowance = 3 * FITTING * BODY + 16 * MIB
    if bounded > allowance:
        raise ValueError(f"the budget did not bound memory: {bounded} bytes, expected at most {allowance}")


if __name__ == "__main__":
    main()
