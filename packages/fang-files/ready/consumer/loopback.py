"""Independent, bounded HTTP/1.1 wire client and disposable Linux fixture."""
import contextlib
import http.client
import io
import os
from pathlib import Path
import select
import socket
import ssl
import subprocess
import tempfile
import time


MIB = 1024 * 1024
LARGE = 5120 * MIB
OBJECTS = {"/private/100m": (3, 100 * MIB), "/private/5g": (4, LARGE)}
ACCESS = b"X-Fixture-Access: granted\r\n"
STAT_NAMES = ("active", "uploads", "opened", "published", "discarded", "checks", "reads", "waiting", "cancelled",
              "hashed")


def require(ok, *message):
    if not ok:
        raise AssertionError(message)


def single(headers, name, value):
    values = headers.get_all(name, [])
    require(values == ([] if value is None else [value]), name, value, values)


CHECKSUMS = ("X-Checksum-SHA256", "X-RF-SHA256")


def metadata(headers, tag, length, interval=None, checksum=None, field=CHECKSUMS[0]):
    for name, value in (
        ("Content-Length", None if length is None else str(length)), ("Transfer-Encoding", None),
        ("Content-Range", interval), ("Accept-Ranges", "bytes"), ("ETag", tag),
        ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
        ("Cache-Control", "private, no-store, no-transform"),
        ("Content-Disposition", 'attachment; filename="release.bin"'),
        ("Content-Encoding", None), *((name, checksum if name == field else None) for name in CHECKSUMS),
    ):
        single(headers, name, value)


def head(reader, expected):
    status = reader.readline(256)
    require(status.startswith(f"HTTP/1.1 {expected} ".encode()), expected, status)
    fields = bytearray()
    while True:
        line = reader.readline(8192)
        require(line.endswith(b"\r\n") and len(fields) + len(line) <= 16384, "invalid header")
        fields.extend(line)
        if line == b"\r\n":
            return http.client.parse_headers(io.BytesIO(fields))


def consume(reader, size, value=b"\0"):
    block = value * MIB
    remaining = size
    while remaining:
        n = min(len(block), remaining)
        require(reader.read(n) == block[:n], "body mismatch", size - remaining)
        remaining -= n
    require(reader.read(1) == b"", "unexpected trailing data")


class Server:
    def __init__(self, process, root, context):
        self.process, self.root, self.context = process, root, context
        require(select.select([process.stdout], [], [], 30)[0], "no listener")
        ready = process.stdout.readline(80).split()
        require(len(ready) == 2 and ready[0] == b"READY", "listener startup", ready)
        self.port = int(ready[1])

    @contextlib.contextmanager
    def open(self, method, path, body=b"", fields=b"", *, access=True, wire_length=None, chunked=False):
        with socket.create_connection(("127.0.0.1", self.port), timeout=12) as raw:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            session = self.context.wrap_socket(raw, server_hostname="127.0.0.1") if self.context else raw
            with session, session.makefile("rb") as reader:
                first = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n".encode()
                if chunked:
                    fields += b"Transfer-Encoding: chunked\r\n"
                elif method == "POST":
                    length = len(body) if wire_length is None else wire_length
                    fields += f"Content-Length: {length}\r\n".encode()
                session.sendall(first + (ACCESS if access else b"") + fields + b"\r\n" + body)
                yield session, reader

    def request(self, method, path, status, body=b"", fields=b"", **kwargs):
        with self.open(method, path, body, fields, **kwargs) as (_, reader):
            headers = head(reader, status)
            data = reader.read(65537)
            require(len(data) <= 65536 and os.fsencode(self.root) not in data, "body leak or oversize")
            if method == "HEAD" or status in (204, 304):
                require(not data, "unexpected payload", path)
            else:
                single(headers, "Content-Length", str(len(data)))
            return headers, data

    def fast(self):
        require(self.request("GET", "/fast", 200, access=False)[1] == b"ok", "ordinary response")

    def control(self, op):
        self.request("POST", "/control/" + op, 204)

    def stats(self):
        values = self.request("GET", "/stats", 200)[1].split()
        return dict(zip(STAT_NAMES, map(int, values), strict=True))

    def wait(self, **expected):
        start = time.monotonic()
        while True:
            stats = self.stats()
            if all(stats[k] == v for k, v in expected.items()):
                return stats
            require(time.monotonic() - start < 6, "unrecovered state", stats, expected)
            time.sleep(0.01)

    def idle(self):
        return self.wait(active=0, uploads=0, waiting=0)

    def transfer(self, path):
        obj, size = OBJECTS[path]
        with self.open("GET", path) as (_, reader):
            headers = head(reader, 200)
            metadata(headers, f'"object-{obj}"', size)
            single(headers, "Content-Type", "application/octet-stream")
            consume(reader, size)


@contextlib.contextmanager
def fixture():
    with tempfile.TemporaryDirectory() as name:
        base = Path(name).resolve()
        root = base / "store"
        root.mkdir(mode=0o700)
        for obj, size in (*OBJECTS.values(), (7, LARGE + 1)):
            path = root / f"object-{obj}"
            with path.open("xb") as file:
                file.truncate(size)
            path.chmod(0o400)
        for obj, data in ((5, b"A" * (8 * MIB)), (6, b"new")):
            path = root / f"object-{obj}"
            path.write_bytes(data)
            path.chmod(0o400)
        cert, key = base / "test.pem", base / "test.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-addext", "basicConstraints=critical,CA:FALSE", "-out", cert, "-keyout", key],
                       check=True, timeout=20, stderr=subprocess.PIPE)
        yield root, cert, key


@contextlib.contextmanager
def serve(binary, engine, transport, files):
    root, cert, key = files
    tls = ssl.create_default_context(cafile=cert) if transport == "tls" else None
    with subprocess.Popen([binary, engine, transport, root, cert, key],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as process:
        try:
            yield Server(process, root, tls)
            process.stdin.write(b"S")
            require(process.wait(timeout=20) == 0, "server failure", engine, transport)
            require(not process.stdout.read(), "unexpected output")
        finally:
            if process.poll() is None:
                process.kill()
