"""Run all lifecycle scenarios with independent verified TLS and plain TCP clients."""
import hashlib
import http.client
import os
from pathlib import Path
import socket
import ssl
import struct
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from loopback import CHECKSUMS, LARGE, MIB, consume, fixture, head, metadata, require, serve, single


EXPECT = b"Expect: 100-continue\r\n"
FORM = b"Content-Type: multipart/form-data; boundary=example\r\n"
START = b'--example\r\nContent-Disposition: form-data; name="file"; filename="../outside"\r\n\r\n'
CLOSE = b"\r\n--example--\r\n"
ABC = hashlib.sha256(b"abc").hexdigest()


def closed(reader):
    try:
        require(reader.read(1) == b"", "unexpected delivery after cancellation")
    except (ConnectionResetError, ssl.SSLEOFError):
        pass


def saturation(server, staged):
    stats = server.wait(waiting=1, active=1, uploads=staged)
    server.fast()
    server.request("GET", "/private/100m", 503)
    server.request("POST", "/put/raw", 503, fields=EXPECT, wire_length=3)
    require(server.stats()["opened"] == stats["opened"], "slot reused during cleanup")
    return stats


def admission(server):
    before = server.idle()
    for path, accepted in (("/put/refuse", False), ("/put/quota", True)):
        with server.open("POST", path, fields=EXPECT, wire_length=3) as (conn, reader):
            require(saturation(server, 0)["opened"] == before["opened"], "opened before grant")
            # No interim or final status until application admission completes.
            conn.settimeout(0.06)
            try:
                require(False, "premature response", conn.recv(1))
            except socket.timeout:
                pass
            finally:
                conn.settimeout(12)
            server.control("go")
            if accepted:
                require(len(head(reader, 100)) == 0, "unexpected interim fields")
                conn.sendall(b"a")
                server.fast()
                conn.sendall(b"bc")
                head(reader, 201)
            else:
                head(reader, 403)
            reader.read(1024)
        after = server.idle()
        require(after["opened"] == before["opened"] + int(accepted), "refusal staged")
    require(after["published"] == before["published"] + 1, "quota admission")
    require(server.request("GET", "/private/memory", 200)[1] == b"abc", "in-memory publication")


def uploads(server):
    root = server.root
    before = server.idle()
    server.request("POST", "/put/raw", 404, b"abc", access=False)
    require(server.stats()["opened"] == before["opened"], "unauthorized staging")
    for body in (b"", b"ab", b"abd", b"abcd"):
        server.request("POST", "/put/raw", 400, body)
        require(not (root / "object-1").exists(), "length or digest failure published")
    with server.open("POST", "/put/raw", b"a", wire_length=3):
        server.wait(uploads=1)
    require(server.idle()["checks"] == before["checks"], "bad input reached final grant")
    require(not (root / "object-1").exists(), "truncated raw upload published")
    server.request("POST", "/put/raw", 201, b"abc")
    server.request("POST", "/put/raw", 500, b"abc")
    require((root / "object-1").read_bytes() == b"abc", "existing immutable entry lost")
    for tail in (b"", CLOSE[:-2], CLOSE + b"bad", b"\r\n--example-\r\n", b"\r\n" + START + b"abc" + CLOSE):
        server.request("POST", "/put/form", 400, START + b"abc" + tail, FORM)
        require(not (root / "object-2").exists(), "bad later part or closing boundary published")
    for invalid in (START.replace(b'name="file"', b'name="text"'), START.replace(b"../outside", b"")):
        server.request("POST", "/put/form", 400, invalid + b"abc" + CLOSE, FORM)
    with server.open("POST", "/put/form", START + b"abc", FORM, wire_length=len(START) + 99):
        server.wait(uploads=1)
    server.idle()
    require(not (root / "object-2").exists(), "truncated multipart upload published")
    body = START + b"abc" + CLOSE
    chunked = b"".join(b"1\r\n" + bytes([value]) + b"\r\n" for value in body) + b"0\r\n\r\n"
    server.request("POST", "/put/form", 201, chunked, FORM, chunked=True)
    require((root / "object-2").read_bytes() == b"abc", "multipart content")
    require(not (root.parent / "outside").exists(), "filename selected destination")
    for obj in (1, 2):
        info = (root / f"object-{obj}").stat()
        require(info.st_nlink == 1 and info.st_mode & 0o7777 == 0o400, "publication mode")
    before = server.idle()
    for path, status in (("fail-write", 500), ("fail-seal", 500), ("discard", 204)):
        server.request("POST", "/put/" + path, status, b"abc")
    after = server.idle()
    require(after["discarded"] == before["discarded"] + 3 and after["published"] == before["published"],
            "failed or discarded memory publication")
    many = bytes(n % 251 for n in range(32771))
    server.request("POST", "/put/many", 201, many)
    require(server.request("GET", "/private/memory", 200)[1] == many, "multi-block transfer")
    with server.open("POST", "/put/withdraw", b"abc") as (_, reader):
        saturation(server, 1)
        server.control("deny")
        server.control("go")
        head(reader, 403)
        reader.read(1024)
    server.control("allow")
    require(server.idle()["discarded"] == after["discarded"] + 1, "withdrawn grant published")
    require(server.request("GET", "/private/memory", 200)[1] == many, "withdrawal changed prior object")


def cancellation(server, prefix="/put/"):
    before = server.idle()
    with server.open("POST", prefix + "write", b"abc") as (conn, _):
        saturation(server, 1)
        # A reset is an unambiguous transport failure, unlike a half-close.
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    server.wait(cancelled=1, active=1, uploads=1)
    saturation(server, 1)
    server.control("go")
    after = server.idle()
    require(after["discarded"] == before["discarded"] + 1 and after["published"] == before["published"],
            "disconnect while writing")
    for path in ("write", "seal", "lost"):
        before = server.idle()
        with server.open("POST", prefix + path, b"abc") as (_, reader):
            locked = saturation(server, 1)
            require(locked["published"] == before["published"] + int(path == "lost"), "wrong commit point")
            if path != "seal":
                server.control("cancel")
            # The seal case expires at the real post-body work deadline.
            closed(reader)
            saturation(server, 1)
            server.control("go")
        after = server.idle()
        require(after["discarded"] == before["discarded"] + int(path != "lost"), "wrong cleanup", path)
        require(after["published"] == locked["published"], "late commit", path)
    require(server.request("GET", "/private/memory", 200)[1] == b"abc", "commit lost with reply")
    with server.open("GET", "/private/stall") as (_, reader):
        head(reader, 200)
        saturation(server, 0)
        server.control("cancel")
        closed(reader)
        saturation(server, 0)
        server.control("go")
    server.idle()


def ranges(server):
    path = "/private/small"
    tag = '"object-1"'
    server.request("GET", path, 404, access=False)
    server.request("GET", path, 404, fields=b"X-Fixture-Access: granted\r\n")
    for extra in (b"", b"Range: bytes=0-0\r\n", b'If-None-Match: "object-7"\r\n'):
        server.request("GET", "/private/oversized", 404, fields=extra)
    headers, data = server.request("GET", path, 200)
    metadata(headers, tag, 3, checksum=ABC)
    single(headers, "Content-Type", "application/octet-stream")
    require(data == b"abc", "full bytes")
    interval = b"Range: bytes=1-\r\n"
    matching = b'If-Range: "object-1"\r\n'
    before = server.idle()["reads"]
    headers, _ = server.request("HEAD", path, 200, fields=matching + interval)
    metadata(headers, tag, 3, checksum=ABC)
    single(headers, "Content-Type", "application/octet-stream")
    for method in ("HEAD", "GET"):
        headers, _ = server.request(method, path, 304, fields=b'If-None-Match: W/"object-1"\r\n' + interval)
        metadata(headers, tag, None, checksum=ABC)
    headers, _ = server.request("GET", path, 416, fields=b"Range: bytes=3-\r\n")
    metadata(headers, tag, 0, "bytes */3", ABC)
    require(server.idle()["reads"] == before, "metadata-only request read a body")
    headers, data = server.request("GET", path, 206, fields=interval + matching)
    metadata(headers, tag, 2, "bytes 1-2/3", ABC)
    require(data == b"bc", "range content")
    for condition in (interval, b'If-Range: "old"\r\n', matching + matching, b'If-Range: W/"object-1"\r\n'):
        headers, data = server.request("GET", path, 200, fields=interval + condition)
        metadata(headers, tag, 3, checksum=ABC)
        require(data == b"abc", "full fallback")
    with server.open("GET", "/private/current") as (_, reader):
        metadata(head(reader, 200), '"object-5"', 8 * MIB)
        require(reader.read(1) == b"A", "original first byte")
        server.wait(waiting=1, active=1)
        server.control("replace")
        (server.root / "object-5").unlink()
        server.control("go")
        consume(reader, 8 * MIB - 1, b"A")
    server.idle()
    fields = b'Range: bytes=5-\r\nIf-Range: "object-5"\r\n'
    headers, data = server.request("GET", "/private/current", 200, fields=fields)
    metadata(headers, '"object-6"', 3)
    require(data == b"new", "replacement snapshot")


def existing_client(server, path, payload=None):
    """The status and checksum rules of a client that predates the readiness adapter."""
    if server.context:
        conn = http.client.HTTPSConnection("127.0.0.1", server.port, context=server.context, timeout=12)
    else:
        conn = http.client.HTTPConnection("127.0.0.1", server.port, timeout=12)
    headers = {"X-Fixture-Access": "granted", "Connection": "close"}
    try:
        if payload is not None:
            headers.update({"Content-Length": str(len(payload)), "Content-Type": "application/octet-stream",
                            "X-RF-SHA256": hashlib.sha256(payload).hexdigest()})
            conn.putrequest("POST", path)
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.endheaders()
            conn.send(payload)
            reply = conn.getresponse()
            require(reply.status == 204 and not reply.read(), "Upload failed", reply.status)
            return None
        conn.request("GET", path, headers=headers)
        reply = conn.getresponse()
        require(reply.status == 200, "Download failed", reply.status)
        data = reply.read()
        require(hashlib.sha256(data).hexdigest() == reply.getheader("X-RF-SHA256"), "Invalid download digest")
        return data
    finally:
        conn.close()


def mapped(server):
    path, stored = "/mapped/blob", server.root / "object-8"
    payload = bytes(n % 251 for n in range(32771))
    digest = hashlib.sha256(payload).hexdigest()

    def declare(value):
        return f"X-RF-SHA256: {value}\r\n".encode()

    before = server.idle()
    server.request("GET", path, 404)
    for fields in (b"", declare(digest[1:]), declare("g" * 64), declare(digest) * 2):
        server.request("POST", path, 400, b"abc", fields)
    require(server.idle()["opened"] == before["opened"], "malformed declaration opened a draft")
    # The size cap and an incomplete body never reach the digest decision.
    server.request("POST", path, 400, payload + b"x", declare(digest))
    with server.open("POST", path, payload[:-1], declare(digest), wire_length=len(payload)):
        server.wait(uploads=1)
    require(server.idle()["checks"] == before["checks"], "malformed body reached the digest decision")
    server.request("POST", path, 422, payload[:-1] + b"x", declare(digest))
    require(server.idle()["checks"] == before["checks"] + 1 and not stored.exists(), "digest mismatch published")

    before = server.idle()
    existing_client(server, path, payload)
    require(stored.read_bytes() == payload, "acknowledged object")
    require(existing_client(server, path) == payload, "retrieved object")
    tag, interval = '"object-8"', b"Range: bytes=32768-\r\n"
    size = len(payload)
    for base, field in (("/mapped/", CHECKSUMS[1]), ("/private/", CHECKSUMS[0])):
        for method, status, length, span, fields, body in (
            ("GET", 200, size, None, b"", payload),
            ("HEAD", 200, size, None, interval, b""),
            ("GET", 206, 3, f"bytes 32768-32770/{size}", interval, payload[-3:]),
            ("GET", 304, None, None, b'If-None-Match: "object-8"\r\n', b""),
            ("GET", 416, 0, f"bytes */{size}", f"Range: bytes={size}-\r\n".encode(), b""),
        ):
            headers, data = server.request(method, base + "blob", status, fields=fields)
            metadata(headers, tag, length, span, digest, field)
            require(data == body, "representation", base, method, status)
    after = server.idle()
    require(after["hashed"] == before["hashed"] + size, "object hashed again")

    # The immutable entry already exists, so this commit fails after a valid digest.
    other = payload[::-1]
    server.request("POST", path, 500, other, declare(hashlib.sha256(other).hexdigest()))
    require(server.idle()["checks"] == after["checks"] + 1, "publication was not attempted")
    require(existing_client(server, path) == payload, "failed commit changed the object")

    before = server.idle()
    for name, status, published, discarded in (("many", 204, 1, 0), ("discard", 204, 0, 1), ("fail-write", 500, 0, 1),
                                               ("fail-seal", 500, 0, 1)):
        headers, _ = server.request("POST", "/mapped/" + name, status, payload if name == "many" else b"abc")
        after = server.idle()
        if status == 204:
            single(headers, "Content-Length", None)
        require(after["published"] == before["published"] + published
                and after["discarded"] == before["discarded"] + discarded, "configured outcome", name)
        before = after
    cancellation(server, "/mapped/")
    before = server.idle()["published"]
    server.request("POST", "/put/many", 201, payload)
    require(server.idle()["published"] == before + 1, "default profile")


def large(server):
    before = server.idle()["reads"]
    headers, _ = server.request("HEAD", "/private/5g", 200, fields=b"Range: bytes=-1\r\n")
    metadata(headers, '"object-4"', LARGE)
    require(server.idle()["reads"] == before, "large HEAD invoked read_at")
    with server.open("GET", "/private/5g") as (_, reader):
        metadata(head(reader, 200), '"object-4"', LARGE)
        time.sleep(0.15)
        server.fast()
        server.request("GET", "/private/100m", 503)
        require(server.stats()["reads"] - before < 256, "slow peer caused excessive read-ahead")
    server.idle()
    headers, data = server.request("GET", "/private/5g", 206, fields=b"Range: bytes=-2\r\n")
    metadata(headers, '"object-4"', 2, f"bytes {LARGE-2}-{LARGE-1}/{LARGE}")
    require(data == b"\0\0", "large seek")
    server.transfer("/private/5g")
    server.idle()
    for entry in Path(f"/proc/{server.process.pid}/fd").iterdir():
        try:
            target = os.readlink(entry)
        except FileNotFoundError:
            continue
        require(not target.startswith(str(server.root) + "/"), "live transfer descriptor")


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve(strict=True)
    for mode in ("tcp", "tls"):
        with fixture() as files, serve(binary, "ready", mode, files) as server:
            for check in (admission, uploads, cancellation, ranges, mapped, large):
                check(server)
                print(mode, check.__name__, "passed", flush=True)
