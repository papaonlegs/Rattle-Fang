"""Loopback HTTP/1.1 wire checks and a fixed two-client schedule."""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
from pathlib import Path
import threading
import time


path = Path(__file__).resolve().parents[1] / "measure.py"
spec = importlib.util.spec_from_file_location("transport", path)
transport = importlib.util.module_from_spec(spec)
spec.loader.exec_module(transport)

SHORT = 8
GROUPS = 128
HEALTH = b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
BLOCK = transport.BLOCK
DOWNLOAD = 1024 * 1024
UPLOAD = BLOCK * 16
CONTINUE = b"HTTP/1.1 100 Continue\r\n\r\n"
POLICY = {b"connection": b"close", b"x-content-type-options": b"nosniff",
          b"referrer-policy": b"no-referrer"}
REDIRECT = {b"location": b"/home",
            b"set-cookie": b"sample=fixture; Path=/; Secure; HttpOnly; SameSite=Lax"}
DENIED = {b"www-authenticate": b"Token", b"cache-control": b"private, no-store"}
TYPED = {b"content-type": b"application/zip", b"cache-control": b"private, no-store",
         b"content-disposition": b'attachment; filename="sample.zip"', b"etag": b'"sample"',
         b"accept-ranges": b"bytes", b"x-checksum": b"fixture"}
TEXT = {b"content-type": transport.TEXT}
DEFAULT = {b"content-type": transport.BINARY}
UPLOAD_CASES = {"accept", "refuse", "prefix", "no-expect"}


def head(action):
    if action == "health":
        return HEALTH
    upload = action in UPLOAD_CASES
    if action in ("default", "typed"):
        start = b"GET /download"
    elif upload:
        start = b"POST /upload"
    else:
        assert action in ("inline", "delayed")
        start = b"POST /login"
    choice = b"0" if action in ("default", "refuse", "inline") else b"1"
    wire = start + b" HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\nX-Case: " + choice + b"\r\n"
    if upload:
        wire += f"Content-Length: {len(UPLOAD)}\r\n".encode("ascii")
        if action != "no-expect":
            wire += b"Expect: 100-continue\r\n"
    elif start == b"POST /login":
        wire += b"Content-Length: 0\r\n"
    return wire + b"\r\n"


def final(reader, status, fields, body, blocks=1):
    first = reader.readline(256)
    assert first == b"HTTP/1.1 " + status + b"\r\n", first
    expected = {**POLICY, **fields, b"content-length": str(blocks * len(body)).encode("ascii")}
    actual = {}
    for _ in range(len(expected)):
        line = reader.readline(8192)
        assert line.endswith(b"\r\n"), line[:100]
        name, value = line[:-2].split(b": ", 1)
        key = name.lower()
        assert key not in actual, key
        actual[key] = value
    assert actual == expected, actual
    assert reader.readline(8192) == b"\r\n"
    for _ in range(blocks):
        assert reader.read(len(body)) == body
    assert reader.read(1) == b""


def request(server, action, wire):
    with server.connect(nodelay=True) as (sock, reader):
        if action == "prefix":
            sock.sendall(wire + UPLOAD[:173])
        else:
            sock.sendall(wire)
        if action == "health":
            final(reader, b"200 OK", TEXT, b"healthy")
        elif action in ("inline", "delayed"):
            final(reader, b"303 See Other", REDIRECT, b"")
        elif action in ("default", "typed"):
            fields = TYPED if action == "typed" else DEFAULT
            final(reader, b"200 OK", fields, BLOCK, DOWNLOAD // len(BLOCK))
        elif action == "refuse":
            # A waiting client sends zero payload bytes on a final refusal.
            final(reader, b"401 Unauthorized", DENIED, b"")
        else:
            if action != "no-expect":
                assert reader.read(len(CONTINUE)) == CONTINUE
            sock.sendall(UPLOAD[173:] if action == "prefix" else UPLOAD)
            final(reader, b"200 OK", TEXT, b"stored")


def timed(server, action, wire):
    start = time.monotonic_ns()
    request(server, action, wire)
    return start, time.monotonic_ns()


def run(server, action):
    if action == "health":
        return [timed(server, "health", HEALTH) for _ in range(SHORT * GROUPS)], []
    wire = head(action)
    barrier = threading.Barrier(2, timeout=15)

    def background():
        results = []
        try:
            for _ in range(GROUPS):
                barrier.wait()
                results.append(timed(server, action, wire))
            return results
        except Exception:
            barrier.abort()
            raise

    short = []
    with ThreadPoolExecutor(max_workers=1) as other:
        pending = other.submit(background)
        try:
            for _ in range(GROUPS):
                barrier.wait()
                short.extend(timed(server, "health", HEALTH) for _ in range(SHORT))
        except threading.BrokenBarrierError:
            pending.result()
            raise
        except Exception:
            barrier.abort()
            raise
        return short, pending.result()
