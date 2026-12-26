"""Independent byte-level HTTP oracle for the isolated embedded asset executable."""
import os
import re
import selectors
import socket
import subprocess
import time

NOT_FOUND = b"Not Found\n"
MEDIA = {
    "/assets/index.HTML": b"text/html",
    "/assets/nested/site.CSS": b"text/css",
    "/assets/empty.txt": b"text/plain",
    "/assets/boundary.dat": b"application/octet-stream",
}
MISSING = (
    "/assets", "/assets/", "/assets/not-listed.txt", "/assets/index.html",
    "/assets/nested/SITE.CSS", "/assets/nested/site.CSS/",
    "/assets/./index.HTML", "/assets/../index.HTML",
    "/assets/nested/../index.HTML", "/assets/%2e%2e/index.HTML",
    "/assets/%2E/index.HTML", "/assets/%69ndex.HTML",
    "/assets/nested%2Fsite.CSS", "/assets//index.HTML", "/assets/index.HTML%00",
    "/unlisted.txt", "/index.HTML",
)


def require(condition):
    if not condition:
        raise AssertionError("independent embedded asset wire mismatch")


def response(method, status, body, media=None):
    wire = b"HTTP/1.1 " + status + b"\r\nConnection: close\r\n"
    if media is not None:
        wire += b"Content-Type: " + media + b"\r\n"
    if method == "GET":
        wire += b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n"
    return wire + b"\r\n" + (body if method == "GET" else b"")


def request(port, method, path):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as client:
        client.settimeout(5)
        client.sendall((method + " " + path + " HTTP/1.1\r\nHost: localhost\r\n"
                        "Connection: close\r\n\r\n").encode("ascii"))
        result = bytearray()
        while len(result) <= 8192:
            data = client.recv(min(4096, 8193 - len(result)))
            if not data:
                return bytes(result)
            result.extend(data)
        raise AssertionError("unexpected oversized wire reply")


def ready(process):
    deadline = time.monotonic() + 10
    pending = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        while time.monotonic() < deadline:
            if selector.select(max(0, deadline - time.monotonic())):
                raw = os.read(process.stdout.fileno(), 64 - len(pending))
                require(bool(raw))
                pending.extend(raw)
                if b"\n" in pending:
                    match = re.fullmatch(rb"READY ([1-9][0-9]{0,4})\n", pending)
                    require(match is not None)
                    port = int(match.group(1))
                    require(port <= 65535)
                    return port
                require(len(pending) < 64)
    raise AssertionError("embedded consumer readiness absent")


def exercise(binary, cwd, expected):
    require(binary.is_file() and set(expected).issubset(MEDIA))
    cwd.mkdir()
    # Only the executable is an input to serving; deliberate conflicting
    # files are present in its runtime working directory, not the build tree.
    decoy = cwd / "assets"
    decoy.mkdir()
    (decoy / "index.HTML").write_bytes(b"not the embedded representation")
    (decoy / "not-listed.txt").write_bytes(b"unlisted runtime content")
    count = 0
    with (cwd / "stderr.txt").open("xb") as stderr:
        process = subprocess.Popen([str(binary)], cwd=cwd,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=stderr)
        try:
            port = ready(process)
            for path in MEDIA:
                for method in ("GET", "HEAD"):
                    if path in expected:
                        wire = response(method, b"200 OK", expected[path], MEDIA[path])
                    else:
                        wire = response(method, b"404 Not Found", NOT_FOUND)
                    require(request(port, method, path) == wire)
                    # Query is not part of the validated path; it cannot
                    # substitute a filesystem name for the exact lookup.
                    require(request(port, method, path + "?file=../not-listed.txt") == wire)
                    count += 2
            for path in MISSING:
                for method in ("GET", "HEAD"):
                    require(request(port, method, path) ==
                            response(method, b"404 Not Found", NOT_FOUND))
                    count += 1
            require(request(port, "POST", "/assets/index.HTML") ==
                    b"HTTP/1.1 405 Method Not Allowed\r\nConnection: close\r\n"
                    b"Allow: GET, HEAD\r\nContent-Length: 19\r\n\r\nMethod Not Allowed\n")
            count += 1
            process.stdin.write(b"x")
            process.stdin.flush()
            require(process.wait(timeout=10) == 0 and process.stdout.read(64) == b"")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)
            process.stdin.close()
            process.stdout.close()
    require((cwd / "stderr.txt").stat().st_size == 0)
    return {"actual_get_head_and_missing_exchanges": count, "native_exit": 0,
            "conflicting_runtime_files_not_served": True}
