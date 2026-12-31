"""Check status, metadata and actual wire bytes including HEAD and 304."""
import http.client
import io
import select
import socket
import subprocess


DATA = b"abcdefghij"
TAG = '"memory-1"'


def response(port, method, fields, path="/"):
    request = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n{fields}\r\n"
    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn, conn.makefile("rb") as reader:
        conn.sendall(request.encode("ascii"))
        raw = reader.read(4097)
    if len(raw) > 4096:
        raise ValueError("unexpected response size")
    head, body = raw.split(b"\r\n\r\n", 1)
    line, headers = head.split(b"\r\n", 1)
    status = int(line.split()[1])
    return status, http.client.parse_headers(io.BytesIO(headers + b"\r\n\r\n")), body


def exercise(port):
    match = f"If-Range: {TAG}\r\n"
    window = "Range: bytes=2-4\r\n"
    for method, fields, code, payload, length, interval in (
        ("GET", "", 200, DATA, "10", None),
        ("GET", match + window, 206, b"cde", "3", "bytes 2-4/10"),
        ("GET", "Range: BYTES=9-\r\n", 206, b"j", "1", "bytes 9-9/10"),
        ("GET", "Range: bytes=-2\r\n", 206, b"ij", "2", "bytes 8-9/10"),
        ("GET", "Range: bytes=10-\r\n", 416, b"", "0", "bytes */10"),
        ("GET", "Range: bytes=-0\r\n", 416, b"", "0", "bytes */10"),
        ("GET", window + window, 200, DATA, "10", None),
        ("GET", window + match + match, 200, DATA, "10", None),
        ("GET", window + f"If-Range: W/{TAG}\r\n", 200, DATA, "10", None),
        ("GET", window + 'If-Range: "other"\r\n', 200, DATA, "10", None),
        ("GET", window + f"If-None-Match: W/{TAG}\r\n", 304, b"", None, None),
        ("HEAD", window + match, 200, b"", "10", None),
        ("HEAD", f"If-None-Match: {TAG}\r\nRange: bytes=99-\r\n", 304, b"", None, None),
    ):
        status, headers, body = response(port, method, fields)
        if status != code or body != payload:
            raise ValueError((method, fields, status, body))
        for key, value in (("ETag", TAG), ("Accept-Ranges", "bytes"), ("Content-Length", length),
                           ("Content-Range", interval), ("Transfer-Encoding", None)):
            if headers.get_all(key, []) != ([] if value is None else [value]):
                raise ValueError((method, fields, key, headers.get_all(key)))


if __name__ == "__main__":
    with subprocess.Popen(["./bazel-bin/bench/memory"], stdout=subprocess.PIPE) as server:
        try:
            if not select.select([server.stdout], [], [], 10)[0]:
                raise RuntimeError("no loopback port")
            port = int(server.stdout.readline())
            exercise(port)
            if response(port, "POST", "Content-Length: 0\r\n", "/stop")[0] != 204 or server.wait(timeout=10):
                raise RuntimeError("unclean shutdown")
        finally:
            if server.poll() is None:
                server.kill()
