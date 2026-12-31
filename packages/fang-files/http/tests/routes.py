"""Independent, disposable HTTP/1 checks against the actual Fang listener."""
import hashlib
import http.client
import io
import os
from pathlib import Path
import resource
import select
import signal
import socket
import subprocess
import tempfile

MAX_BODY = 1 << 20
ORIGINAL = bytes(range(256)) * (MAX_BODY // 256)
REPLACEMENT = ORIGINAL[::-1][17:]
RELEASE = "/static/release.bin"
ACCESS = {"X-Fixture-Access": "granted"}


def expect(condition, message):
    if not condition:
        raise RuntimeError(message)


def restrict_writes():
    # Only the disposable child's regular-file writes are constrained.
    # A longer O_TMPFILE write accepts four bytes and then fails with EFBIG.
    signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
    resource.setrlimit(resource.RLIMIT_FSIZE, (4, 4))


def serve(base, fault=False):
    root = base / "store"
    root.mkdir(mode=0o700)
    outside = base / "outside"
    outside.write_bytes(b"private")
    outside.chmod(0o400)
    (root / "object-3").symlink_to(outside)
    os.mkfifo(root / "object-4", mode=0o400)
    os.link(outside, root / "object-5")
    (root / "object-10").mkdir(mode=0o700)
    (root / "object-11").write_bytes(b"mutable")
    (root / "object-11").chmod(0o600)
    for number, payload in ((6, b"0123456789"), (7, b""), (8, ORIGINAL), (9, REPLACEMENT), (12, b"0123456789abcdef")):
        file = root / f"object-{number}"
        file.write_bytes(payload)
        file.chmod(0o400)

    server = subprocess.Popen(["./bazel-bin/routes", root], stdout=subprocess.PIPE,
                              preexec_fn=restrict_writes if fault else None)
    try:
        expect(select.select([server.stdout], [], [], 10)[0], "no listener")
        port = int(server.stdout.readline())
        run(server, root, port, fault)
        expect(server.wait(timeout=10) == 0, "server exited abnormally")
    finally:
        if server.poll() is None:
            server.kill()
            server.wait()


def wire_head(port, path, headers, missing=False):
    # HTTPResponse.read() suppresses a HEAD payload regardless of the actual
    # wire bytes. Read the underlying stream through the first byte after CRLF.
    with socket.create_connection(("127.0.0.1", port), timeout=8) as client, client.makefile("rb") as reader:
        fields = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
        client.sendall(f"HEAD {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n{fields}\r\n".encode("ascii"))
        status = b"HTTP/1.1 404 Not Found\r\n" if missing else b"HTTP/1.1 200 OK\r\n"
        expect(reader.readline(8192) == status, "HEAD status")
        raw = bytearray()
        while True:
            line = reader.readline(8192)
            expect(line.endswith(b"\r\n") and len(raw) + len(line) <= 16384, "incomplete or oversized HEAD")
            raw.extend(line)
            if line == b"\r\n":
                break
        result = http.client.parse_headers(io.BytesIO(raw))
        expect(result["Connection"] == "close" and not result["Transfer-Encoding"] and
               len(result.get_all("Content-Length", [])) == (0 if missing else 1), "HEAD framing")
        expect(not result["Content-Range"] and reader.read(1) == b"", "unexpected HEAD payload or range")
        return result


def check_resume(port, exchange):
    split = 81923
    resume = {"Range": f"bytes={split}-", "If-Range": '"object-8"'}
    exchange("GET", RELEASE, 404, headers=resume)
    head = wire_head(port, RELEASE, {**ACCESS, **resume})
    expect(head["ETag"] == resume["If-Range"] and head["Content-Length"] == str(len(ORIGINAL)), "release HEAD")
    first, prefix = exchange("GET", RELEASE, 206, headers={**ACCESS, "Range": f"bytes=0-{split - 1}"})
    last, suffix = exchange("GET", RELEASE, 206, headers={**ACCESS, **resume, "Accept-Encoding": "gzip"})
    for headers, start, end, body in ((first, 0, split - 1, prefix), (last, split, len(ORIGINAL) - 1, suffix)):
        expect(headers["Content-Range"] == f"bytes {start}-{end}/{len(ORIGINAL)}", "resume bounds")
        expect(headers["Content-Length"] == str(end - start + 1) and len(body) == end - start + 1, "resume length")
        expect(not headers["Transfer-Encoding"] and not headers["Content-Encoding"], "resume framing")
        for key in ("Content-Type", "Accept-Ranges", "ETag", "Cache-Control", "X-Content-Type-Options"):
            expect(headers[key] == head[key] and head[key] is not None, f"resume metadata {key}")
    digest = hashlib.sha256(prefix)
    digest.update(suffix)
    expect(digest.digest() == hashlib.sha256(ORIGINAL).digest(), "resumed object digest")
    outside = {"Range": f"bytes={len(ORIGINAL)}-", "If-Range": head["ETag"]}
    headers, body = exchange("GET", RELEASE, 416, headers={**ACCESS, **outside})
    expect(not body and headers["Content-Range"] == f"bytes */{len(ORIGINAL)}", "release unsatisfied")

    exchange("POST", "/replace", 204, b"")
    exchange("GET", RELEASE, 404, headers=resume)
    for stale in (resume, outside):
        headers, body = exchange("GET", RELEASE, 200, headers={**ACCESS, **stale})
        expect(headers["ETag"] == '"object-9"' and not headers["Content-Range"], "stale range")
        expect(headers["Content-Length"] == str(len(REPLACEMENT)) and body == REPLACEMENT, "full replacement")
    current = wire_head(port, RELEASE, {**ACCESS, **resume})
    for key in ("Content-Type", "Content-Length", "Accept-Ranges", "ETag", "Cache-Control"):
        expect(current[key] == headers[key], f"replacement HEAD metadata {key}")
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"GET /static/release.bin HTTP/1.1\r\nHost: localhost\r\n"
                       b"X-Fixture-Access: granted\r\nConnection: close\r\n\r\n")
        expect(client.recv(1) == b"H", "stream did not start")


def run(server, root, port, fault):
    def exchange(method, path, status, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
        try:
            client.request(method, path, body=body, headers={"Connection": "close", **(headers or {})})
            response = client.getresponse()
            length = response.length
            result = response.read(MAX_BODY + 1)
            expect(len(result) <= MAX_BODY and (length is None or length == len(result)), "response length")
            expect(response.status == status, f"{method} {path} unexpected {response.status}")
            expect(str(root).encode() not in result, "leaked a local path")
            return response.headers, result
        finally:
            client.close()

    url = "/static/report.TXT"
    if fault:
        form = {"Content-Type": "multipart/form-data; boundary=b"}
        start = b'--b\r\nContent-Disposition: form-data; name="file"; filename="ignored"\r\n\r\n'
        close = b"\r\n--b--\r\n"
        for path, number, prefix, suffix, headers in (
            ("/upload", 1, b"", b"", {}), ("/multipart", 2, start, close, form),
        ):
            target = root / f"object-{number}"
            exchange("POST", path, 500, prefix + b"prefix" + suffix, headers)
            expect(not target.exists(), "partial write was published")
            exchange("POST", path, 204, prefix + b"1234" + suffix, headers)
            exchange("POST", path, 500, prefix + b"abcd" + suffix, headers)
            expect(target.read_bytes() == b"1234", "collision replaced a published object")
        exchange("POST", "/stop", 204, b"")
        return
    for path in (url, "/static/link", "/static/pipe", "/static/hard", "/static/large",
                 "/static/directory", "/static/writable",
                 "/static/%72eport.TXT", "/static/../outside", "/static/%2e%2e%2foutside"):
        exchange("GET", path, 404)
        missing = wire_head(port, path, {}, missing=True)
        expect(not missing["ETag"] and str(root).encode() not in missing.as_bytes(), "missing metadata leak")
    unknown = "/static/plain.unknownext"
    headers, data = exchange("GET", unknown, 200)
    expect(data == b"0123456789abcdef", "inclusive response limit")
    expect(headers["Content-Type"] == "application/octet-stream", "unknown MIME fallback")
    bare = wire_head(port, unknown, {})
    for key in ("Content-Type", "Content-Length", "ETag", "Cache-Control", "X-Content-Type-Options"):
        expect(bare.get_all(key) == headers.get_all(key) and len(bare.get_all(key, [])) == 1, "HEAD parity")
    # A name switched to a link before the next request must fail closed.
    (root / "object-12").rename(root / "retained")
    (root / "object-12").symlink_to(root.parent / "outside")
    exchange("GET", unknown, 404)
    wire_head(port, unknown, {}, missing=True)
    # A short body must drop the unnamed prefix before the next request.
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"POST /upload HTTP/1.1\r\nHost: localhost\r\nContent-Length: 9\r\n\r\nabc")
        client.shutdown(socket.SHUT_WR)
    exchange("GET", url, 404)
    exchange("POST", "/upload", 400, b"x" * 8201)
    exchange("GET", url, 404)
    exchange("POST", "/upload", 204, b"abcdefghij")
    exchange("POST", "/upload", 500, b"collision")
    get, data = exchange("GET", url, 200)
    expect(data == b"abcdefghij" and get["Content-Type"] == "text/plain", "full response")
    expect(get["Content-Length"] == "10" and get["Accept-Ranges"] == "bytes", "metadata")
    expect(get["ETag"] == '"object-1"' and get["X-Content-Type-Options"] == "nosniff", "identity")
    head = wire_head(port, url, {"Range": "bytes=3-5"})
    for key in ("Content-Type", "Content-Length", "Accept-Ranges", "ETag", "Cache-Control"):
        expect(head[key] == get[key], f"HEAD metadata {key}")
    for field, interval, expected in (("2-4", "2-4", b"cde"), ("7-", "7-9", b"hij"),
                                       ("-2", "8-9", b"ij"), ("8-999", "8-9", b"ij")):
        headers, body = exchange("GET", url, 206, headers={
            "Range": "bytes=" + field, "If-Range": get["ETag"], "Accept-Encoding": "gzip",
        })
        expect(headers["Content-Range"] == f"bytes {interval}/10", "selected interval")
        expect(headers["Content-Length"] == str(len(expected)) and body == expected, "window")
        expect(headers["Content-Encoding"] is None, "unexpected representation")
    for condition in ('W/"object-1"', '"old"', "Wed, 21 Oct 2015 07:28:00 GMT"):
        headers, body = exchange("GET", url, 200, headers={"Range": "bytes=2-4", "If-Range": condition})
        expect(body == b"abcdefghij" and not headers["Content-Range"], "validator fallback")
    for field in ("bytes=2-4", "bytes=10-"):
        headers, body = exchange("GET", url, 304, headers={"Range": field, "If-None-Match": get["ETag"]})
        expect(not body and not headers["Content-Length"] and not headers["Content-Range"], "precondition before range")
        expect(headers["ETag"] == get["ETag"], "304 version")
    for field in ("bytes=-0", "bytes=18446744073709551616-"):
        headers, body = exchange("GET", url, 416, headers={"Range": field})
        expect(not body and headers["Content-Length"] == "0" and headers["Content-Range"] == "bytes */10",
               "unsatisfiable interval")
    headers, body = exchange("GET", url, 206, headers={"Range": "bytes=8-18446744073709551616"})
    expect(body == b"ij" and headers["Content-Range"] == "bytes 8-9/10", "saturated end")
    exchange("GET", url, 200, headers={"Range": "bytes=2-4,5-7"})
    for path, size in ((url, 10), ("/static/empty", 0)):
        headers, body = exchange("GET", path, 416, headers={"Range": "bytes=10-"})
        expect(headers["Content-Range"] == f"bytes */{size}", "unsatisfied range")
        expect(headers["Content-Length"] == "0" and not body, "416 framing")
    # The complete object exceeds this route's cap. No request may expose
    # partial content or metadata, even when the requested slice would fit.
    for fields in ({"Range": "bytes=5-"}, {"Range": "bytes=5-", "If-Range": '"object-6"'},
                   {"Range": "bytes=5-", "If-Range": '"old"'}, {"If-None-Match": '"object-6"'}):
        headers, _ = exchange("GET", "/static/large", 404, headers=fields)
        expect(not headers["Content-Range"] and not headers["ETag"], "oversized object metadata")
    check_resume(port, exchange)

    multipart = {"Content-Type": "multipart/form-data; boundary=example"}
    start = (b'--example\r\nContent-Disposition: form-data; name="file"; filename="../outside"'
             b"\r\nContent-Type: application/octet-stream\r\n\r\n")
    close = b"\r\n--example--\r\n"
    for tail in (b"", b"\r\n--example\r\nsecond", b"\r\n" + start + b"second" + close,
                 close[:-2], close[:-1], close + b"unexpected", b"\r\n--example-\r\n"):
        exchange("POST", "/multipart", 400, start + b"x" * 8191 + tail, multipart)
        expect(not (root / "object-2").exists(), "partial multipart publication")
    for bad in (start.replace(b"Content-Disposition", b"content-disposition"),
                start.replace(b'name="file"', b'name="other"'),
                start.replace(b"../outside", b""), start.replace(b"../outside", b"f" * 257),
                start.replace(b"../outside", b"a\\b"), start.replace(b"octet-stream", b"json"),
                start[:-2] + b"X-Extra: value\r\n\r\n"):
        exchange("POST", "/multipart", 400, bad + b"x" + close, multipart)
    exchange("POST", "/multipart", 400, b"--example--\r\n", multipart)
    exchange("POST", "/multipart", 400, start + b"x" + close,
             {"Content-Type": 'multipart/form-data; boundary="example"'})
    exchange("POST", "/multipart", 400, start + b"x" * 8201 + close, multipart)
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.sendall(b"POST /multipart HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
                       b"Content-Type: multipart/form-data; boundary=example\r\n"
                       b"Content-Length: 8500\r\n\r\n" + start + b"x" * 8100)
        client.shutdown(socket.SHUT_WR)
        # A dropped transport may yield an HTTP error or a clean EOF.
        try:
            while client.recv(4096):
                pass
        except ConnectionResetError:
            pass
    exchange("GET", "/static/part.bin", 404)
    expect(not (root / "object-2").exists(), "cancelled multipart publication")
    # A single upload lease is available. Successful reuse proves it was released.
    prefix = b"x" * (8192 - len(start) - 4)
    payload = (prefix + b"\r\n--examplX\x00\xff").ljust(8200, b"x")
    exchange("POST", "/multipart", 204, start + payload + close, multipart)
    headers, body = exchange("GET", "/static/part.bin", 200)
    expect(body == payload and headers["Content-Type"] == "application/octet-stream", "multipart content")
    expect((root.parent / "outside").read_bytes() == b"private", "outside file changed")

    for _ in range(32):
        with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
            client.sendall(b"GET /static/part.bin HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
    exchange("GET", url, 200)
    # After an ordinary following request, no transfer or temporary fd survives.
    for fd in Path(f"/proc/{server.pid}/fd").iterdir():
        try:
            name = os.readlink(fd)
        except FileNotFoundError:
            continue
        expect(not name.startswith(str(root) + "/"), "leaked transfer descriptor")
    exchange("POST", "/stop", 204, b"")


with tempfile.TemporaryDirectory() as directory:
    serve(Path(directory).resolve())
with tempfile.TemporaryDirectory() as directory:
    serve(Path(directory).resolve(), fault=True)
print("Rooted upload, GET, HEAD and byte-range loopback scenarios passed")
