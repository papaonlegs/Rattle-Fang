"""Independent HTTPS clients for the hosted optional server fixture."""
import base64
import contextlib
import hashlib
import io
import pathlib
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import warnings

CONNECTIONS = 25


def openssl(*args):
    subprocess.run(["openssl", *map(str, args)], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=15)


def credentials(directory):
    root = directory / "ca.pem"
    root_key = directory / "ca.key"
    wrong = directory / "wrong.pem"
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=Fang HTTPS CA", "-addext", "basicConstraints=critical,CA:TRUE",
            "-addext", "keyUsage=critical,digitalSignature,keyCertSign,cRLSign", "-keyout", root_key, "-out", root)
    openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=Wrong CA", "-keyout", directory / "wrong.key", "-out", wrong)
    ext = directory / "leaf.ext"
    ext.write_text("basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature\n"
                   "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n")
    chains, keys, fingerprints = [], [], []
    for i in (1, 2):
        key = directory / f"key{i}.pem"
        leaf = directory / f"leaf{i}.pem"
        csr = directory / f"leaf{i}.csr"
        chain = directory / f"chain{i}.pem"
        openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", key)
        openssl("req", "-new", "-key", key, "-subj", "/CN=localhost", "-out", csr)
        openssl("x509", "-req", "-in", csr, "-CA", root, "-CAkey", root_key, "-set_serial", str(i),
                "-days", "1", "-extfile", ext, "-out", leaf)
        chain.write_bytes(leaf.read_bytes() + root.read_bytes())
        chains.append(chain)
        keys.append(key)
        fingerprints.append(hashlib.sha256(ssl.PEM_cert_to_DER_cert(leaf.read_text())).digest())
    # Sign a certificate whose validity has already elapsed, using the same leaf
    # key, so rejecting it proves the date check rather than a key mismatch.
    (directory / "index").write_text("")
    (directory / "serial").write_text("1000\n")
    ca_config = directory / "ca.cnf"
    ca_config.write_text(f"[ca]\ndefault_ca=issuer\n[issuer]\ncertificate={root}\nprivate_key={root_key}\n"
                         f"database={directory / 'index'}\nserial={directory / 'serial'}\nnew_certs_dir={directory}\n"
                         "default_md=sha256\npolicy=policy\n[policy]\ncommonName=supplied\n")
    expired = directory / "expired.pem"
    openssl("ca", "-batch", "-config", ca_config, "-in", directory / "leaf1.csr", "-notext",
            "-startdate", "20000101000000Z", "-enddate", "20000102000000Z",
            "-extfile", ext, "-out", expired)
    assert keys[0].read_text().startswith("-----BEGIN PRIVATE KEY-----")
    # A non-CA certificate can sign a child cryptographically; that must not
    # make it an admissible issuer. A root with pathLen=0 cannot issue a CA.
    def issue(name, issuer, issuer_key, csr, extension):
        output = directory / (name + ".pem")
        extension_file = directory / (name + ".ext")
        extension_file.write_text(extension)
        openssl("x509", "-req", "-in", csr, "-CA", issuer, "-CAkey", issuer_key,
                "-set_serial", str(101 + len(list(directory.glob("*.pem")))),
                "-days", "1", "-extfile", extension_file, "-out", output)
        return output

    intermediate_key = directory / "intermediate.key"
    intermediate_csr = directory / "intermediate.csr"
    openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", intermediate_key)
    openssl("req", "-new", "-key", intermediate_key, "-subj", "/CN=Intermediate", "-out", intermediate_csr)
    non_ca = issue("non-ca", root, root_key, intermediate_csr,
                   "basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyCertSign\n")
    bad_leaf = issue("bad-leaf", non_ca, intermediate_key, directory / "leaf1.csr", ext.read_text())
    bad_issuer = directory / "bad-issuer.pem"
    bad_issuer.write_bytes(bad_leaf.read_bytes() + non_ca.read_bytes() + root.read_bytes())
    limited = directory / "limited.pem"
    openssl("req", "-x509", "-new", "-key", root_key, "-days", "1",
            "-subj", "/CN=Limited CA", "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
            "-addext", "keyUsage=critical,keyCertSign,cRLSign", "-out", limited)
    intermediate = issue("intermediate", limited, root_key, intermediate_csr,
                         "basicConstraints=critical,CA:TRUE,pathlen:0\nkeyUsage=critical,keyCertSign,cRLSign\n")
    limited_leaf = issue("limited-leaf", intermediate, intermediate_key, directory / "leaf1.csr", ext.read_text())
    bad_pathlen = directory / "bad-pathlen.pem"
    bad_pathlen.write_bytes(limited_leaf.read_bytes() + intermediate.read_bytes() + limited.read_bytes())
    no_sign = issue("no-sign", root, root_key, directory / "leaf1.csr",
                    ext.read_text().replace("digitalSignature", "keyEncipherment"))

    def extra_der(src, label, dest):
        lines = src.read_bytes().strip().splitlines()
        der = base64.b64decode(b"".join(lines[1:-1])) + b"\x00"
        dest.write_bytes(b"-----BEGIN " + label + b"-----\n" +
                         base64.encodebytes(der) + b"-----END " + label + b"-----\n")
        return dest

    bad_der = extra_der(directory / "leaf1.pem", b"CERTIFICATE", directory / "bad-der.pem")
    bad_key_der = extra_der(keys[0], b"PRIVATE KEY", directory / "bad-key-der.pem")
    return root, wrong, chains, keys, expired, fingerprints, [bad_issuer, bad_pathlen, no_sign, bad_der, bad_key_der]


class Fixture:
    def __init__(self, process, port, ca):
        self.process, self.port, self.ca = process, port, ca
        self.count = 0

    def tcp(self):
        self.count += 1
        return socket.create_connection(("127.0.0.1", self.port), timeout=5)

    def context(self, version=None, alpn=None, ca=None):
        context = ssl.create_default_context(cafile=str(ca or self.ca))
        if version is not None:
            context.minimum_version = version
            context.maximum_version = version
        if alpn is not None:
            context.set_alpn_protocols(alpn)
        return context

    def request(self, request, *, version=None, alpn=None, identity="localhost", ca=None):
        context = self.context(version, alpn, ca)
        with self.tcp() as raw:
            with context.wrap_socket(raw, server_hostname=identity, suppress_ragged_eofs=False) as tls:
                fingerprint = hashlib.sha256(tls.getpeercert(binary_form=True)).digest()
                selected = tls.selected_alpn_protocol()
                negotiated = tls.version()
                tls.sendall(request)
                response = bytearray()
                while True:
                    data = tls.recv(4096)
                    if not data:
                        break
                    response.extend(data)
                    assert len(response) <= 8192, "unexpected unbounded fixture response"
                # A non-ragged TLS EOF above is required, not just TCP closure.
                return bytes(response), fingerprint, selected, negotiated

    def reject(self, *, version=None, alpn=None, identity="localhost", ca=None, legacy=False):
        context = self.context(version, alpn, ca)
        if legacy:
            context.set_ciphers("DEFAULT:@SECLEVEL=0")
        with self.tcp() as raw:
            try:
                with context.wrap_socket(raw, server_hostname=identity):
                    raise AssertionError("unexpectedly accepted TLS handshake")
            except ssl.SSLError:
                pass

    def plain_rejected(self):
        with self.tcp() as raw:
            raw.sendall(b"GET /health HTTP/1.1\r\nHost:x\r\n\r\n")
            try:
                data = raw.recv(4096)
            except (ConnectionResetError, BrokenPipeError):
                data = b""
            assert not data.startswith(b"HTTP/"), "plaintext fallback"


GET = b"GET /health HTTP/1.1\r\nHost:x\r\n\r\n"
HEALTH = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 7\r\n\r\nhealthy"
ECHO = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 3\r\n\r\nabc"


STREAM_HEAD = b"HTTP/1.1 200 OK\r\nConnection: close\r\nTransfer-Encoding: chunked\r\n\r\n"
STREAM_BODY = b"3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n"


def exercise(f, first, second, wrong):
    for version, name in [(ssl.TLSVersion.TLSv1_2, "TLSv1.2"), (ssl.TLSVersion.TLSv1_3, "TLSv1.3")]:
        wire, cert, selected, negotiated = f.request(GET, version=version, alpn=["http/1.1"])
        assert (wire, cert, selected, negotiated) == (HEALTH, first, "http/1.1", name)
    wire, _, selected, _ = f.request(GET)
    assert wire == HEALTH and selected is None
    f.reject(alpn=["h2"])
    assert f.request(GET, alpn=["h2", "http/1.1"])[2] == "http/1.1"
    f.plain_rejected()
    f.reject(ca=wrong)
    f.reject(identity="wrong.invalid")
    # OpenSSL normally disables TLS 1.1 at its security level. Explicit client
    # configuration attempts the legacy handshake; the server must reject it.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        f.reject(version=ssl.TLSVersion.TLSv1_1, legacy=True)

    # A slow handshake occupies one of two bounded caller workers, not both.
    with f.tcp() as stalled:
        stalled.sendall(b"\x16\x03\x03\x00")
        start = time.monotonic()
        assert f.request(GET)[0] == HEALTH
        assert time.monotonic() - start < 3, "independent worker stalled by a handshake"
        stalled.settimeout(5)
        try:
            while stalled.recv(1024):
                pass
        except ConnectionResetError:
            pass
        assert time.monotonic() - start < 6, "handshake deadline not enforced"

    assert f.request(b"GET /health HTTP/1.1\r\n\r\n")[0].startswith(b"HTTP/1.0 400")
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nContent-Length: 3\r\n\r\nabc")[0] == ECHO
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n")[0] == ECHO
    assert f.request(b"POST /echo HTTP/1.1\r\nHost:x\r\nContent-Length: 65\r\n\r\n")[0].startswith(b"HTTP/1.0 413")
    assert f.request(b"POST /read-stream HTTP/1.1\r\nHost:x\r\nContent-Length: 3\r\n\r\nabc")[0] == ECHO
    assert f.request(b"GET /write-stream HTTP/1.1\r\nHost:x\r\n\r\n")[0] == STREAM_HEAD + STREAM_BODY
    head = f.request(b"HEAD /health HTTP/1.1\r\nHost:x\r\n\r\n")[0]
    assert head == b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
    wire, cert, _, _ = f.request(b"POST /bad-reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
    assert wire.endswith(b"\r\n\r\nretained") and cert == first
    assert f.request(GET)[1] == first
    wire, cert, _, _ = f.request(b"POST /reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
    # The live session pins the old context while its handler publishes the new one.
    assert wire.endswith(b"\r\n\r\nreloaded") and cert == first
    assert f.request(GET)[:2] == (HEALTH, second)
    upgrade = f.request(b"GET /health HTTP/1.1\r\nHost:x\r\nConnection: Upgrade\r\nUpgrade: websocket\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")[0]
    assert upgrade.startswith(b"HTTP/1.0 400"), upgrade
    wire = f.request(b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n")[0]
    assert wire.startswith(b"HTTP/") and b" 200 " not in wire
    assert f.request(GET + GET)[0] == HEALTH, "unsupported persistence unexpectedly served a second request"



def read_response(reader):
    status = reader.readline(8192)
    assert status.startswith(b"HTTP/"), status
    headers = {}
    while True:
        line = reader.readline(8192)
        assert line, "truncated response headers"
        if line == b"\r\n":
            break
        name, value = line.split(b":", 1)
        headers[name.lower()] = value.strip()
    length = int(headers.get(b"content-length", b"0"))
    assert length <= 8192
    body = reader.read(length)
    assert len(body) == length
    return status, headers, body


def open_tls(f):
    return f.context(alpn=["http/1.1"]).wrap_socket(
        f.tcp(), server_hostname="localhost", suppress_ragged_eofs=False)


def expect_response(reader, body, close=False):
    status, headers, got = read_response(reader)
    assert status == b"HTTP/1.1 200 OK\r\n" and got == body, (status, got)
    assert (headers.get(b"connection") == b"close") == close, headers


CLOSE_GET = b"GET /health HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n"


def fd_count(process):
    return len(list(pathlib.Path(f"/proc/{process.pid}/fd").iterdir()))


def wait_fds(process, baseline):
    deadline = time.monotonic() + 2
    while fd_count(process) > baseline and time.monotonic() < deadline:
        time.sleep(0.01)
    assert fd_count(process) <= baseline, "TLS descriptors retained after connection close"


def exercise_persistent(f, first, second):
    baseline = fd_count(f.process)
    fixed = b"POST /echo HTTP/1.1\r\nHost:x\r\nContent-Length: 3\r\n\r\nabc"
    chunked = b"POST /echo HTTP/1.1\r\nHost:x\r\nTransfer-Encoding: chunked\r\n\r\n3\r\ndef\r\n0\r\n\r\n"
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        # Four pipeline requests; the cap is three and the fourth must never run.
        tls.sendall(fixed + chunked + GET + b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n")
        expect_response(reader, b"abc")
        expect_response(reader, b"def")
        expect_response(reader, b"healthy", close=True)
        assert reader.read(1) == b""
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        # Deliberately fragment both headers and body across TLS writes.
        for start in range(0, len(fixed), 5):
            tls.sendall(fixed[start:start+5])
        expect_response(reader, b"abc")
        tls.sendall(CLOSE_GET)
        expect_response(reader, b"healthy", close=True)
        assert reader.read(1) == b""
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        assert hashlib.sha256(tls.getpeercert(binary_form=True)).digest() == first
        tls.sendall(b"POST /bad-reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
        expect_response(reader, b"retained")
        tls.sendall(b"POST /reload HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n")
        expect_response(reader, b"reloaded")
        tls.sendall(GET)
        expect_response(reader, b"healthy", close=True)
        assert hashlib.sha256(tls.getpeercert(binary_form=True)).digest() == first
        assert reader.read(1) == b""
    assert f.request(CLOSE_GET)[:2] == (HEALTH, second)
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(GET + b"GET /health HTTP/1.1\r\n\r\n" +
                    b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n")
        expect_response(reader, b"healthy")
        assert read_response(reader)[0].startswith(b"HTTP/1.0 400")
        assert reader.read(1) == b""
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(GET + b"GET /write-stream HTTP/1.1\r\nHost:x\r\n\r\n")
        expect_response(reader, b"healthy")
        assert reader.read(len(STREAM_HEAD)) == STREAM_HEAD
        assert reader.read(len(STREAM_BODY)) == STREAM_BODY
        assert reader.read(1) == b""
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(GET + b"GET /defer HTTP/1.1\r\nHost:x\r\n\r\n" +
                    b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n")
        expect_response(reader, b"healthy")
        status, headers, body = read_response(reader)
        assert status.startswith(b"HTTP/1.0 501") and headers[b"connection"] == b"close"
        assert body == b"Not Implemented\n"
        assert reader.read(1) == b""
    for framing in (b"Content-Length: 0\r\n", b""):
        with open_tls(f) as tls, tls.makefile("rb") as reader:
            tls.sendall(GET + b"POST /read-stream HTTP/1.1\r\nHost:x\r\n" + framing + b"\r\n" + CLOSE_GET)
            expect_response(reader, b"healthy")
            expect_response(reader, b"")
            expect_response(reader, b"healthy", close=True)
            assert reader.read(1) == b""
    wait_fds(f.process, baseline)
    # This synchronous transport has two workers and keeps both occupied while
    # waiting for follow-up TLS bytes. A third TLS handshake waits for one
    # idle deadline; it must not create another serving worker or wait forever.
    with open_tls(f) as a, a.makefile("rb") as ar:
        with open_tls(f) as b, b.makefile("rb") as br:
            a.sendall(GET)
            b.sendall(GET)
            expect_response(ar, b"healthy")
            expect_response(br, b"healthy")
            started = time.monotonic()
            assert f.request(CLOSE_GET)[0] == HEALTH
            delay = time.monotonic() - started
            assert 0.4 <= delay < 4, f"unexpected idle worker delay {delay:.3f}s"
            print(f"two idle TLS workers delayed a third handshake/response by {delay:.3f}s")
            # TLS I/O timeout invalidates the session; a fatal/ragged close can
            # occur rather than a successful close_notify.
            for reader in (ar, br):
                try:
                    assert reader.read(1) == b""
                except (ssl.SSLError, ConnectionResetError):
                    pass
    wait_fds(f.process, baseline)
    with open_tls(f) as tls:
        reader = tls.makefile("rb")
        tls.sendall(GET)
        expect_response(reader, b"healthy")
        reader.close()
        # A client close_notify between requests is clean EOF for the server.
        with tls.unwrap():
            pass
    # A partial follow-up request is bounded independently of a successful
    # exchange; it cannot keep a worker forever or dispatch an incomplete head.
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(GET)
        expect_response(reader, b"healthy")
        tls.sendall(b"GET /never HTTP/1.1\r\nHost:")
        started = time.monotonic()
        try:
            assert reader.read(1) == b""
        except (ssl.SSLError, ConnectionResetError):
            pass
        delay = time.monotonic() - started
        assert 0.4 <= delay < 4, f"unexpected partial request deadline {delay:.3f}s"
    print("persistent TLS descriptor cleanup and 14 connections passed")


def read_chunk(reader, expected):
    # This fixture knows the canonical lowercase framing emitted by Fang.
    # Require the entire bounded size line, including CRLF, and the final CRLF.
    size_line = f"{len(expected):x}\r\n".encode("ascii")
    assert reader.readline(32) == size_line, "unexpected chunk size line"
    assert reader.read(len(expected)) == expected
    assert reader.read(2) == b"\r\n", "incomplete chunk terminator"


def check_chunk_decoder():
    # Finite synthetic response bytes only, never sent to any listener.
    for raw, expected in ((b"a\r\n0123456789\r\n", b"0123456789"),
                          (b"0\r\n\r\n", b"")):
        reader = io.BytesIO(raw)
        read_chunk(reader, expected)
        assert reader.read(1) == b""
    for raw in (b"00\r\n\r\n", b"0\r\n", b"0\n\r\n"):
        try:
            read_chunk(io.BytesIO(raw), b"")
        except AssertionError:
            continue
        raise AssertionError("incorrect terminal framing admitted by fixture decoder")


def read_checkpoint(process, marker, seconds, *, strict=False):
    # Pass on the ordinary output before the marker. At the deadline the fixture is
    # killed, which ends its output, so a missing marker always fails in bounded time.
    timer = threading.Timer(seconds, process.kill)
    timer.start()
    try:
        for line in process.stdout:
            if line == marker:
                return
            if strict:
                raise AssertionError(f"expected {marker!r}, got {line!r}")
            print(line, end="")
    finally:
        timer.cancel()
    raise AssertionError(f"missing FD checkpoint, fixture exit code {process.wait(timeout=5)}")


def finish_fixture(process):
    # At most 100 short outcome lines can remain. Keep the same text reader
    # throughout: a checkpoint may already have buffered the completion line,
    # which communicate(timeout=...) would bypass by reading the pipe directly.
    if process.stdin is not None:
        process.stdin.close()
    process.wait(timeout=10)
    with process.stdout as stream:
        return stream.read()


def check_checkpoint_reader():
    # One pipe write can supply the greeting, nested checkpoints and final
    # result in a single buffered read, even when the child has already exited.
    source = r"import os; os.write(1, b'READY 1\nHELD\nCANCELLED\nFINISHED\n')"
    with subprocess.Popen([sys.executable, "-I", "-c", source], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as process:
        assert process.stdout.readline() == "READY 1\n"
        read_checkpoint(process, "HELD\n", 5)
        read_checkpoint(process, "CANCELLED\n", 5)
        output = finish_fixture(process)
        assert process.returncode == 0 and output == "FINISHED\n", repr(output)

    # Marker present, fixture alive without a marker, fixture exited without a marker.
    for source, seconds, code in (("print('served\\nREADY', flush=True); input()", 10, None),
                                  ("print('served', flush=True); input()", 3, -9),
                                  ("print('served')", 10, 0)):
        with subprocess.Popen([sys.executable, "-I", "-c", source], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as process:
            output, failure = io.StringIO(), None
            try:
                with contextlib.redirect_stdout(output):
                    read_checkpoint(process, "READY\n", seconds)
                assert process.poll() is None, "checkpoint reader stopped a ready fixture"
            except AssertionError as error:
                failure = str(error)
            finally:
                process.kill()
        expected = None if code is None else f"missing FD checkpoint, fixture exit code {code}"
        assert failure == expected, (failure, expected)
        assert output.getvalue() == "served\n", output.getvalue()


def check_final_fds(f, baseline):
    # The fixture has served its last connection and waits for one byte, so this
    # check does not race with its exit. Do not retry or waive a failed observation.
    assert f.process.poll() is None, "fixture exited before FD verification"
    wait_fds(f.process, baseline)
    assert f.process.poll() is None, "fixture exited during FD verification"
    assert f.process.stdin.write("y") == 1
    f.process.stdin.flush()


def expect_failed_stream(f):
    never = b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n"
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(b"GET /fail HTTP/1.1\r\nHost:x\r\n\r\n" + never)
        assert reader.read(len(STREAM_HEAD)) == STREAM_HEAD
        read_chunk(reader, b"abc")
        try:
            assert reader.read(1) == b"", "failed stream sent a final chunk or second response"
        except (ssl.SSLEOFError, ConnectionResetError):
            pass


def expect_body_interruption(tls):
    try:
        assert tls.recv(1) == b"", "interrupted upload unexpectedly got a response"
    except (ssl.SSLError, ConnectionResetError):
        pass


def exercise_body_deadlines(f):
    # The companion fixture serves these two connections sequentially and
    # independently checks its actual decoded progress and Interrupted result.
    baseline = fd_count(f.process)
    post = b"POST /read-stream HTTP/1.1\r\nHost:x\r\n"
    with open_tls(f) as tls:
        started = time.monotonic()
        tls.sendall(post + b"Content-Length: 8\r\n\r\na")
        expect_body_interruption(tls)
        delay = time.monotonic() - started
        assert 0.65 <= delay < 2, f"unexpected isolated idle deadline {delay:.3f}s"
    wait_fds(f.process, baseline)
    with open_tls(f) as tls:
        # Keep a legal, incomplete fixed body progressing at short intervals.
        # The final byte arrives about 2.5 s into the 3 s total-body budget.
        started = time.monotonic()
        tls.sendall(post + b"Content-Length: 64\r\n\r\na")
        last = time.monotonic()
        for step in range(1, 11):
            target = started + step * 0.25
            time.sleep(max(0, target - time.monotonic()))
            tls.sendall(b"a")
            current = time.monotonic()
            assert current - last < 0.75, "client did not maintain bounded body progress"
            last = current
        assert 2.3 <= last - started < 2.8, "client missed the final progress window"
        expect_body_interruption(tls)
        closed = time.monotonic()
        assert 2.5 <= closed - started < 3.8, "unexpected isolated overall deadline"
        assert closed - last < 1, "overall case could instead be idle expiry"
    read_checkpoint(f.process, "BODY_DEADLINES_FDS_READY\n", 2, strict=True)
    check_final_fds(f, baseline)


def acknowledge(f):
    assert f.process.stdin.write("y") == 1
    f.process.stdin.flush()


def exercise_ready(f):
    tail = b" HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n"
    short = b"GET /ok" + tail
    held = b"GET /job?hold HTTP/1.1\r\nHost:x\r\n\r\n"
    assert f.request(short)[0].endswith(b"\r\n\r\nshort")
    baseline = fd_count(f.process)
    # One unfinished handshake, one pending result and two ordinary requests
    # sharing a single owner. No result can arrive until we release the sender.
    with f.tcp(), open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(held + short)
        read_checkpoint(f.process, "HELD\n", 5)
        assert f.request(b"GET /job" + tail)[0].startswith(b"HTTP/1.1 503 ")
        assert f.request(short)[0].endswith(b"\r\n\r\nshort")
        acknowledge(f)
        status, headers, body = read_response(reader)
        assert status == b"HTTP/1.1 201 Created\r\n" and body == b"done"
        assert headers[b"x-job"] == b"final" and headers[b"x-content-type-options"] == b"nosniff"
        assert headers[b"content-type"] == b"application/octet-stream" and b"connection" not in headers
        expect_response(reader, b"short", close=True)
        assert reader.read(1) == b""
    error = f.request(b"GET /job?error" + tail)[0]
    assert error.startswith(b"HTTP/1.1 503 ") and error.endswith(b"\r\n\r\nbusy")
    assert b"\r\nretry-after: 7\r\n" in error.lower()
    head = f.request(b"HEAD /job" + tail)[0]
    assert head.startswith(b"HTTP/1.1 201 ") and head.endswith(b"\r\n\r\n")
    assert b"x-job: head\r\n" in head.lower() and b"content-length:" not in head.lower()
    with open_tls(f) as tls:
        tls.sendall(b"GET /job?drop" + tail)
        expect_body_interruption(tls)
    with open_tls(f) as tls:
        start = time.monotonic()
        tls.sendall(held)
        read_checkpoint(f.process, "HELD\n", 5)
        expect_body_interruption(tls)
        assert 1.5 <= time.monotonic() - start < 4
        acknowledge(f)
        read_checkpoint(f.process, "CANCELLED\n", 3)
    with open_tls(f) as tls:
        tls.sendall(held)
        read_checkpoint(f.process, "HELD\n", 5)
        tls.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    acknowledge(f)
    read_checkpoint(f.process, "CANCELLED\n", 3)
    wait_fds(f.process, baseline)
    with open_tls(f) as tls:
        tls.sendall(held)
        read_checkpoint(f.process, "HELD\n", 5)
        acknowledge(f)
        read_checkpoint(f.process, "CANCELLED\n", 3)
        expect_body_interruption(tls)


def exercise_binary(f, port):
    read_checkpoint(f.process, "BINARY_READY\n", 5)
    close = b" HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n"
    post = b"POST /binary?"
    ordinary = b"GET /ok" + close
    chunked = b" HTTP/1.1\r\nHost:x\r\nTransfer-Encoding: chunked\r\n\r\n"
    prefix = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: application/octet-stream\r\n"
    large = 67125248
    block = bytes(range(256)) * 64
    full = prefix + b"Content-Length: " + str(large).encode() + b"\r\n\r\n"

    def plain():
        return socket.create_connection(("127.0.0.1", port), timeout=5)

    def tls():
        return open_tls(f)

    def short(connect, path=b"/ok", expected=b"ordinary"):
        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(b"GET " + path + close)
            expect_response(reader, expected, close=True)
            assert reader.read(1) == b""

    def aborted(reader):
        try:
            assert reader.read(1) == b"", "unexpected terminal chunk or response"
        except (ssl.SSLEOFError, ConnectionResetError):
            pass

    # Initialize both owners before recording the steady descriptor count.
    short(plain)
    short(tls)
    baseline = fd_count(f.process)
    for connect in (plain, tls):
        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(post + b"gate" + chunked + b"2\r\n\0")
            read_checkpoint(f.process, "PAUSED\n", 4)
            short(connect)
            short(connect, b"/control?release", b"ok")
            sock.sendall(b"\x01\r\n1\r\n\x02\r\n0\r\n\r\n" + ordinary)
            expect_response(reader, b"stored")
            expect_response(reader, b"ordinary", close=True)
            assert reader.read(1) == b""

        # A pending reply has consumed the entire body but has not committed
        # a status. Release permits reuse, cancellation suppresses the pipeline.
        for case in (b"reply", b"withdraw"):
            with connect() as sock, sock.makefile("rb") as reader:
                sock.sendall(b"GET /binary?" + case + b" HTTP/1.1\r\nHost:x\r\n\r\n" + ordinary)
                read_checkpoint(f.process, "PAUSED\n", 4)
                short(connect)
                if case == b"reply":
                    short(connect, b"/control?release", b"ok")
                    expect_response(reader, b"accepted")
                    expect_response(reader, b"ordinary", close=True)
                    assert reader.read(1) == b""
                else:
                    short(connect, b"/control?cancel", b"ok")
                    aborted(reader)
            wait_fds(f.process, baseline)

        for case in (b"hold", b"cancel", b"expire", b"fail", b"disconnect"):
            with connect() as sock, sock.makefile("rb") as reader:
                started = time.monotonic()
                sock.sendall(b"GET /binary?" + case + close + ordinary)
                status, headers, _ = read_response(reader)
                assert status == b"HTTP/1.1 200 OK\r\n" and headers[b"transfer-encoding"] == b"chunked"
                assert b"content-length" not in headers and headers[b"connection"] == b"close"
                read_chunk(reader, b"\0\xff")
                if case != b"fail":
                    read_checkpoint(f.process, "PAUSED\n", 4)
                if case == b"hold":
                    short(connect)
                    short(connect, b"/control?release", b"ok")
                    read_chunk(reader, b"\x11")
                    read_chunk(reader, b"")
                    assert reader.read(1) == b""
                elif case == b"disconnect":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                else:
                    if case == b"cancel":
                        short(connect, b"/control?cancel", b"ok")
                    aborted(reader)
                    if case == b"expire":
                        elapsed = time.monotonic() - started
                        assert 0.25 <= elapsed < 2, f"unexpected 300 ms binary idle timeout {elapsed:.3f}s"
            if case in (b"expire", b"disconnect"):
                wait_fds(f.process, baseline)
                short(connect, b"/control?closed", b"ok")

        for case in (b"short", b"over"):
            with connect() as sock, sock.makefile("rb") as reader:
                sock.sendall(b"GET /binary?" + case + close + ordinary)
                want = prefix + b"Content-Length: 3\r\n\r\n\0\xff"
                assert reader.read(len(want)) == want
                aborted(reader)

        for fields, code in ((chunked + b"Z\r\n", 400),
                             (b" HTTP/1.1\r\nHost:x\r\nContent-Length: 67125249\r\n\r\n", 413)):
            with connect() as sock, sock.makefile("rb") as reader:
                sock.sendall(post + b"upload" + fields)
                assert read_response(reader)[0].startswith(f"HTTP/1.0 {code} ".encode())
                assert reader.read(1) == b""

        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(post + b"upload HTTP/1.1\r\nHost:x\r\nContent-Length: " + str(large).encode() + b"\r\n\r\n")
            for _ in range(large // len(block)):
                sock.sendall(block)
            sock.sendall(ordinary)
            expect_response(reader, b"stored")
            expect_response(reader, b"ordinary", close=True)
            assert reader.read(1) == b""

        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(b"GET /binary?large" + close)
            assert reader.read(len(full)) == full
            # The payload exceeds the socket queues. Leave it unread while an
            # ordinary client must still complete through this same owner.
            time.sleep(0.1)
            short(connect)
            for _ in range(large // len(block)):
                assert reader.read(len(block)) == block
            assert reader.read(1) == b""

        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(b"HEAD /binary?large" + close)
            assert reader.read(len(full)) == full and reader.read(1) == b""
        wait_fds(f.process, baseline)
    check_final_fds(f, baseline)
    read_checkpoint(f.process, "STOP_READY\n", 5)
    with contextlib.ExitStack() as stack:
        readers = []
        for connect in (plain, tls):
            sock = stack.enter_context(connect())
            reader = stack.enter_context(sock.makefile("rb"))
            sock.sendall(b"GET /binary?stop" + close + ordinary)
            status, headers, _ = read_response(reader)
            assert status == b"HTTP/1.1 200 OK\r\n" and headers[b"transfer-encoding"] == b"chunked"
            read_chunk(reader, b"\0\xff")
            read_checkpoint(f.process, "PAUSED\n", 4)
            readers.append(reader)
        acknowledge(f)
        for reader in readers:
            aborted(reader)


def composed_head(reader, code):
    line = reader.readline(256)
    assert line.startswith((b"HTTP/1.1 ", b"HTTP/1.0 ")) and line.endswith(b"\r\n"), line
    assert line.split()[1] == str(code).encode(), line
    if code == 303:
        assert line == b"HTTP/1.1 303 See Other\r\n", line
    if code == 417:
        assert line == b"HTTP/1.1 417 Expectation Failed\r\n", line
    fields = {}
    for _ in range(72):
        line = reader.readline(8192)
        assert line.endswith(b"\r\n"), line
        if line == b"\r\n":
            return fields
        name, value = line[:-2].split(b": ", 1)
        name = name.lower()
        # The fixture sets exactly one cookie and no multi-line fields.
        assert name not in fields, (name, value)
        fields[name] = value
    raise AssertionError("excessive response fields")


def policy(fields):
    assert fields[b"x-content-type-options"] == b"nosniff"
    assert fields[b"referrer-policy"] == b"no-referrer"


def no_interim(sock):
    # No makefile read has been attempted on this socket. Reading one byte
    # directly tolerates TLS control records and detects premature HTTP bytes.
    timeout = sock.gettimeout()
    try:
        sock.settimeout(0.08)
        data = sock.recv(1)
    except TimeoutError:
        return
    finally:
        sock.settimeout(timeout)
    raise AssertionError(("early response", data))


def truncated(reader):
    try:
        assert reader.read(1) == b"", "unexpected bytes after interruption"
    except (ssl.SSLEOFError, ConnectionResetError):
        pass


class Composed:
    cont = b"HTTP/1.1 100 Continue\r\n\r\n"
    expect = b"Expect: 100-continue\r\n"
    fixed = b"Content-Length: 3\r\n"
    chunks = b"Transfer-Encoding: chunked\r\n"
    data = b"a\0\xff"
    origin = b"Origin: https://app.test\r\n"

    def __init__(self, process, connect):
        self.process, self.connect = process, connect

    @staticmethod
    def request(path, method=b"GET", fields=b"", close=True, version=b"1.1"):
        return (method + b" " + path + b" HTTP/" + version + b"\r\nHost:x\r\n"
                + fields + (b"Connection: close\r\n" if close else b"") + b"\r\n")

    @contextlib.contextmanager
    def open(self, request, marker=None):
        with self.connect() as sock, sock.makefile("rb") as reader:
            if isinstance(sock, ssl.SSLSocket):
                assert sock.selected_alpn_protocol() == "http/1.1"
            sock.settimeout(8)
            sock.sendall(request)
            if marker:
                read_checkpoint(self.process, marker + "\n", 4, strict=True)
            yield sock, reader

    def final(self, reader, code, body, close=True):
        fields = composed_head(reader, code)
        assert b"transfer-encoding" not in fields
        assert int(fields.get(b"content-length", b"0")) == len(body)
        assert reader.read(len(body)) == body
        assert (fields.get(b"connection") == b"close") == close
        if close:
            assert reader.read(1) == b""
        return fields

    def ordinary(self, path=b"/heartbeat", body=b"alive", method=b"GET"):
        with self.open(self.request(path, method)) as (_, reader):
            policy(self.final(reader, 200, body))

    def signal(self, action):
        self.ordinary(b"/signal?" + action, b"ok", b"POST")

    def representations(self):
        for case, extra, status, body, span in (
                (b"file", b"", 200, b"abcdef", None),
                (b"file", b"Range: bytes=1-3\r\n", 206, b"bcd", b"bytes 1-3/6"),
                (b"file", b"Range: bytes=9-\r\n", 416, b"", b"bytes */6"),
                (b"git", b"", 200, b"abcdef", None)):
            with self.open(self.request(b"/fixed?" + case, fields=extra)) as (_, reader):
                reference = self.final(reader, status, body)
            with self.open(self.request(b"/transfer?" + case, fields=extra)) as (_, reader):
                if case == b"git":
                    fields = composed_head(reader, status)
                    assert fields.pop(b"transfer-encoding") == b"chunked"
                    assert b"content-length" not in fields
                    assert reference.pop(b"content-length") == b"6"
                    read_chunk(reader, body)
                    read_chunk(reader, b"")
                    assert reader.read(1) == b""
                    assert fields[b"content-type"] == b"application/x-git-upload-pack-result"
                else:
                    fields = self.final(reader, status, body)
                    assert fields[b"etag"] == b'"release-v1"' and fields[b"accept-ranges"] == b"bytes"
                    assert fields.get(b"content-range") == span
                    assert fields[b"content-disposition"] == b'attachment; filename="release.bin"'
                    assert fields[b"x-checksum-sha256"] == hashlib.sha256(b"abcdef").hexdigest().encode()
                policy(fields)
                assert fields[b"cache-control"] == b"private, no-store"
                assert fields == reference, (fields, reference)

        for case, length in ((b"file", b"6"), (b"git", None)):
            with self.open(self.request(b"/transfer?" + case, b"HEAD")) as (_, reader):
                fields = composed_head(reader, 200)
                policy(fields)
                assert fields.get(b"content-length") == length
                assert b"transfer-encoding" not in fields and reader.read(1) == b""

        for case in (b"duplicate", b"policy", b"media", b"framing", b"mismatch", b"quota"):
            extra = b"Range: bytes=1-3\r\n" if case == b"mismatch" else b""
            with self.open(self.request(b"/transfer?" + case, fields=extra)) as (_, reader):
                fields = composed_head(reader, 500)
                assert b"content-range" not in fields and b"cache-control" not in fields
                size = int(fields[b"content-length"])
                assert size <= 128 and len(reader.read(size)) == size
                assert reader.read(1) == b""

        for case in (b"fail", b"stall"):
            with self.open(self.request(b"/transfer?" + case)) as (_, reader):
                fields = composed_head(reader, 200)
                policy(fields)
                assert fields[b"content-type"] == b"application/x-git-upload-pack-result"
                assert fields[b"transfer-encoding"] == b"chunked"
                read_chunk(reader, b"ab")
                if case == b"stall":
                    read_checkpoint(self.process, "WORK\n", 4, strict=True)
                    self.signal(b"abort")
                truncated(reader)


        # Backpressure on a typed fixed-length response must not block a
        # second request. Abort before the producer can fill the full body.
        with self.open(self.request(b"/transfer?slow")) as (sock, reader):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
            fields = composed_head(reader, 200)
            policy(fields)
            assert fields[b"content-type"] == b"application/x-git-upload-pack-result"
            assert fields[b"content-length"] == b"67125248" and reader.read(2) == b"aa"
            time.sleep(0.1)
            self.ordinary()
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    def uploads(self, baseline):
        def start(case, fields, version=b"1.1", close=False):
            return self.request(b"/transfer?" + case, b"POST", fields, close, version)

        for fields, version, status in (
                (self.fixed + b"Expect: other\r\n", b"1.1", 417),
                (self.fixed + self.expect + self.expect, b"1.1", 417),
                (self.fixed + self.expect, b"1.0", 417),
                (b"Content-Length: 0\r\n" + self.expect, b"1.1", 417),
                (b"Content-Length: 4\r\n" + self.expect, b"1.1", 413)):
            with self.open(start(b"direct", fields, version)) as (_, reader):
                body = b"Content Too Large\n" if status == 413 else b""
                self.final(reader, status, body)
        with self.open(self.request(b"/heartbeat", fields=self.expect + self.fixed)) as (_, reader):
            self.final(reader, 417, b"")

        # The body and a second request are already on the wire. The
        # application consumes no prefix until the explicit resume.
        upload = start(b"verify", self.fixed + self.expect) + self.data + self.request(b"/heartbeat")
        with self.open(upload, "WORK") as (sock, reader):
            no_interim(sock)
            self.signal(b"resume")
            assert reader.read(len(self.cont)) == self.cont
            self.final(reader, 200, b"stored", close=False)
            self.final(reader, 200, b"alive")

        with self.open(start(b"direct", self.chunks + b"Expect: 100-Continue\r\n")) as (sock, reader):
            assert reader.read(len(self.cont)) == self.cont
            sock.sendall(b"1\r\na\r\n2\r\n\0\xff\r\n0\r\n\r\n" + self.request(b"/heartbeat"))
            self.final(reader, 200, b"stored", close=False)
            self.final(reader, 200, b"alive")

        # A chunked message has no total size at admission. Admission
        # cannot waive the decoded ceiling.
        with self.open(start(b"direct", self.chunks + self.expect)) as (sock, reader):
            assert reader.read(len(self.cont)) == self.cont
            sock.sendall(b"4\r\n")
            self.final(reader, 413, b"Content Too Large\n")

        with self.open(start(b"deny", self.fixed + self.expect), "WORK") as (sock, reader):
            no_interim(sock)
            self.signal(b"resume")
            fields = self.final(reader, 401, b"")
            policy(fields)
            assert fields[b"www-authenticate"] == b"Token"
            assert fields[b"cache-control"] == b"private, no-store"

        for case in (b"expire", b"cancel"):
            before = time.monotonic()
            with self.open(start(case, self.fixed + self.expect), "WORK") as (_, reader):
                if case == b"cancel":
                    self.signal(b"cancel")
                truncated(reader)
            if case == b"expire":
                assert 0.25 <= time.monotonic() - before < 2
                self.signal(b"expired")

        before = time.monotonic()
        with self.open(start(b"expire-save", self.fixed) + self.data, "WORK") as (_, reader):
            truncated(reader)
        assert 0.25 <= time.monotonic() - before < 2
        self.signal(b"retired")

        # A client can disappear before permission to upload is granted.
        with self.open(start(b"verify", self.fixed + self.expect), "WORK") as (sock, _):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        wait_fds(self.process, baseline)
        self.signal(b"expired")

        with self.open(start(b"direct", self.fixed + self.expect)) as (sock, reader):
            assert reader.read(len(self.cont)) == self.cont
            sock.sendall(self.data[:1])
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    def late(self, profile, decision, code):
        request = self.request(b"/signin/" + profile, b"POST", self.origin)
        with self.open(request, "JOB") as (sock, reader):
            no_interim(sock)
            if decision == b"redirect":
                # The sender slot is occupied. No new producer may be issued.
                with self.open(request) as (_, second):
                    fields = composed_head(second, 503)
                    assert b"location" not in fields and b"set-cookie" not in fields
                    assert fields[b"atuin-version"] == b"exact"
                    assert fields[b"x-clacks-overhead"] == b"GNU Terry Pratchett"
                    assert fields[b"access-control-allow-origin"] == b"https://app.test"
                    assert fields[b"vary"] == b"Origin"
                    size = int(fields[b"content-length"])
                    assert size <= 128 and len(second.read(size)) == size
                    assert second.read(1) == b""
                self.ordinary()
            self.ordinary(b"/publish?" + decision, b"sent", b"POST")
            fields = self.final(reader, code, b"deny" if code == 401 else b"")
            policy(fields)
            assert fields[b"access-control-allow-origin"] == b"https://app.test"
            assert fields[b"vary"] == b"Origin"
            assert fields[b"atuin-version"] == (b"exact" if profile == b"token" else b"capture")
            assert fields[b"x-clacks-overhead"] == b"GNU Terry Pratchett"
            if code == 303:
                assert fields[b"set-cookie"] == b"session=sample; Path=/; Secure; HttpOnly; SameSite=Lax"
                assert fields[b"location"] == b"/account?tab=overview"
                # Follow the local redirect with GET. Only the authenticated
                # TLS client may return the Secure fixture cookie.
                secure = isinstance(sock, ssl.SSLSocket)
                cookie = fields[b"set-cookie"].split(b";", 1)[0]
                extra = b"Cookie: " + cookie + b"\r\n" if secure else b""
                with self.open(self.request(fields[b"location"], fields=extra)) as (_, follow):
                    policy(self.final(follow, 200, b"account" if secure else b"public"))
            else:
                assert b"set-cookie" not in fields and b"location" not in fields
            if code == 401:
                assert fields[b"www-authenticate"] == (b"Token" if profile == b"token" else b"Bearer")
            else:
                assert b"www-authenticate" not in fields
            assert fields.get(b"retry-after") == (b"7" if code == 429 else None)

    def completions(self):
        fields = self.origin + b"Access-Control-Request-Method: POST\r\n"
        with self.open(self.request(b"/signin/token", b"OPTIONS", fields)) as (_, reader):
            response = self.final(reader, 204, b"")
            policy(response)
            assert b"atuin-version" not in response and b"x-clacks-overhead" not in response
            assert response[b"access-control-allow-origin"] == b"https://app.test"
            assert b"POST" in response[b"access-control-allow-methods"]
            assert response[b"vary"] == b"Origin, Access-Control-Request-Method, Access-Control-Request-Headers"
        rejected = b"Origin: https://other.test\r\nAccess-Control-Request-Method: POST\r\n"
        with self.open(self.request(b"/signin/token", b"OPTIONS", rejected)) as (_, reader):
            response = self.final(reader, 204, b"")
            policy(response)
            assert b"access-control-allow-origin" not in response
            assert response[b"vary"] == b"Origin, Access-Control-Request-Method, Access-Control-Request-Headers"
        self.late(b"token", b"deny", 401)
        self.late(b"other", b"deny", 401)
        self.late(b"token", b"busy", 429)

    def long_work(self):
        # Admission and post-upload work both outlive the five-second
        # socket idle timeout. A third socket actually idle on request data
        # must still expire in that interval.
        pending = self.request(b"/transfer?verify", b"POST", self.fixed + self.expect)
        saved = self.request(b"/transfer?save", b"POST", self.fixed) + self.data
        idle = self.request(b"/transfer?direct", b"POST", self.fixed + self.expect)
        with self.open(pending, "WORK") as (waiter, first), self.open(saved, "WORK") as (queued, last):
            no_interim(waiter)
            no_interim(queued)
            with self.open(pending) as (_, refused):
                fields = self.final(refused, 503, b"")
                policy(fields)
                assert fields[b"cache-control"] == b"private, no-store"
            with self.open(idle) as (_, reader):
                assert reader.read(len(self.cont)) == self.cont
                start = time.monotonic()
                self.late(b"token", b"redirect", 303)
                truncated(reader)
                elapsed = time.monotonic() - start
                assert 4.5 <= elapsed < 7, elapsed
                time.sleep(max(0, 5.3 - elapsed))
            self.ordinary()
            self.signal(b"resume")
            assert first.read(len(self.cont)) == self.cont
            waiter.sendall(self.data)
            self.final(first, 200, b"stored")
            self.signal(b"finish")
            self.final(last, 200, b"stored")


def read_event(reader, buffer):
    """Return the ID and data of one complete event, or None after the terminal chunk."""
    while b"\n\n" not in buffer:
        size = int(reader.readline(32), 16)
        data = reader.read(size)
        assert len(data) == size and reader.read(2) == b"\r\n", "truncated event stream"
        if not size:
            assert not buffer, "unfinished event before the terminal chunk"
            return None
        buffer += data
    frame, _, rest = bytes(buffer).partition(b"\n\n")
    buffer[:] = rest
    event, lines = None, []
    for line in frame.split(b"\n"):
        name, _, value = line.partition(b":")
        value = value.removeprefix(b" ")
        if name == b"id":
            event = value
        else:
            assert name == b"data", line
            lines.append(value)
    return event, b"\n".join(lines)


def exercise_reconnect(connect, head):
    def subscribe(stack, cursor=None):
        sock = stack.enter_context(connect())
        reader = stack.enter_context(sock.makefile("rb"))
        field = b"" if cursor is None else b"Last-Event-ID: " + cursor + b"\r\n"
        sock.sendall(b"GET /log HTTP/1.1\r\nHost:x\r\nConnection: close\r\n" + field + b"\r\n")
        return reader

    with contextlib.ExitStack() as stack:
        reader = subscribe(stack)
        assert reader.read(len(head)) == head
        cursor, data = read_event(reader, bytearray())
        assert (cursor, data) == (b"log-1", b"one\nid: log-9"), (cursor, data)
    # The server queued two events. Everything after the last complete one is
    # requested again, including the event that its full queue had refused.
    with contextlib.ExitStack() as stack:
        reader, buffer = subscribe(stack, cursor), bytearray()
        assert reader.read(len(head)) == head
        assert read_event(reader, buffer) == (b"log-2", b"")
        cursor, data = read_event(reader, buffer)
        assert (cursor, data) == (b"log-3", b"three"), (cursor, data)
        assert read_event(reader, buffer) is None and reader.read(1) == b""
    for cursor, status in ((cursor, b"HTTP/1.1 200 "), (b"log-4", b"HTTP/1.1 400 ")):
        with contextlib.ExitStack() as stack:
            reply = subscribe(stack, cursor).read()
            assert reply.startswith(status), reply
            assert b"id: " not in reply, reply


def exercise_parked(f, port):
    read_checkpoint(f.process, "EVENT_BASELINE\n", 5)
    baseline = fd_count(f.process)
    acknowledge(f)
    read_checkpoint(f.process, "EVENTS_READY\n", 5)
    tasks = pathlib.Path(f"/proc/{f.process.pid}/task")
    threads = {t.name for t in tasks.iterdir()}
    peers = (lambda: socket.create_connection(("127.0.0.1", port), timeout=5), lambda: open_tls(f))
    tail = b" HTTP/1.1\r\nHost:x\r\nConnection: close\r\n\r\n"
    head = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/event-stream\r\n"
    stream = head + b"Transfer-Encoding: chunked\r\n\r\n"
    legacy = b"HTTP/1.0 501 Not Implemented\r\nConnection: close\r\nContent-Length: 16\r\n\r\nNot Implemented\n"

    def exact(connect, request, expected):
        with connect() as sock, sock.makefile("rb") as reader:
            sock.sendall(request)
            assert reader.read(len(expected)) == expected
            assert reader.read(1) == b""

    def events(stack, connect, case):
        sock = stack.enter_context(connect())
        reader = stack.enter_context(sock.makefile("rb"))
        sock.sendall(b"GET /events?" + case + tail)
        assert reader.read(len(stream)) == stream
        return sock, reader

    for connect in peers:
        exercise_reconnect(connect, stream)
        exact(connect, b"HEAD /events" + tail, head + b"\r\n")
        exact(connect, b"GET /events HTTP/1.0\r\n\r\n", legacy)
        with contextlib.ExitStack() as stack:
            start = time.monotonic()
            _, expired = events(stack, connect, b"expire")
            truncated(expired)
            elapsed = time.monotonic() - start
            assert 0.25 <= elapsed < 2, ("event idle timeout", elapsed)

    with contextlib.ExitStack() as stack:
        stopping = [events(stack, connect, b"stop")[1] for connect in peers]
        # Both owners have retired the expired requests before writing these
        # heads. Keep both subscriptions live until the explicit stop.
        parked = fd_count(f.process)
        idle = [events(stack, connect, b"idle")[1] for connect in peers]
        cancelled = [events(stack, connect, b"cancel")[1] for connect in peers]
        active = [events(stack, connect, b"active")[1] for connect in peers]
        for reader in active:
            read_chunk(reader, b"data: a\ndata: b\n\n")
            read_chunk(reader, b"data: \n\n")
        for connect in peers:
            with contextlib.ExitStack() as lost:
                sock, _ = events(lost, connect, b"reset")
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        acknowledge(f)
        for index in range(8):
            read_checkpoint(f.process, "NEXT_EVENT\n", 5)
            assert {t.name for t in tasks.iterdir()} == threads, "extra thread while waiting for events"
            for connect in peers:
                exact(connect, CLOSE_GET, HEALTH)
            acknowledge(f)
            for reader in active:
                read_chunk(reader, f"data: event {index}\n\n".encode("ascii"))
        for reader in idle:
            read_chunk(reader, b"data: last\n\n")
        for reader in active + idle:
            read_chunk(reader, b"")
            assert reader.read(1) == b""
        for reader in cancelled:
            truncated(reader)
        read_checkpoint(f.process, "EVENT_STOP\n", 5)
        wait_fds(f.process, parked)
        assert fd_count(f.process) == parked, "parked sessions did not survive until stop"
        acknowledge(f)
        for reader in stopping:
            truncated(reader)
    read_checkpoint(f.process, "EVENTS_DRAINED\n", 5)
    check_final_fds(f, baseline)


def exercise_composed(f, port):
    read_checkpoint(f.process, "COMPOSED_READY\n", 5)
    plain = Composed(f.process, lambda: socket.create_connection(("127.0.0.1", port), timeout=5))
    tls = Composed(f.process, lambda: open_tls(f))
    for peer in (plain, tls):
        peer.ordinary()
    baseline = fd_count(f.process)
    for peer in (plain, tls):
        peer.representations()
        peer.uploads(baseline)
        peer.completions()
        peer.long_work()
        wait_fds(f.process, baseline)
    check_final_fds(f, baseline)


def exercise_fixed(f):
    prefix = b"HTTP/1.1 201 Created\r\nConnection: close\r\nContent-Length: "
    full = prefix + b"4\r\n\r\n"
    tail = b" HTTP/1.1\r\nHost:x\r\n\r\nGET /never HTTP/1.1\r\nHost:x\r\n\r\n"
    assert f.request(b"GET /fixed" + tail)[0] == full + b"\0a\xffb"
    assert f.request(b"HEAD /fixed" + tail)[0] == full
    for case, expected in ((b"empty", prefix + b"0\r\n\r\n"), (b"late", full + b"\0a\xffb"),
                           (b"short", full + b"\0a"), (b"over", full + b"\0a"), (b"idle", full + b"\0a")):
        with open_tls(f) as tls, tls.makefile("rb") as reader:
            tls.sendall(b"GET /fixed?" + case + tail)
            assert reader.read(len(expected)) == expected, case
            try:
                assert reader.read(1) == b"", "additional data after failed producer"
            except (ssl.SSLEOFError, ConnectionResetError):
                pass


def exercise_producer_results(f):
    # The server handles just these two connections in order and asserts
    # each marker and serve outcome directly, before exiting successfully.
    assert f.request(b"GET /write-stream HTTP/1.1\r\nHost:x\r\n\r\n")[0] == STREAM_HEAD + STREAM_BODY
    expect_failed_stream(f)


def exercise_streams(f):
    baseline = fd_count(f.process)
    never = b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n"
    post = b"POST /read-stream HTTP/1.1\r\nHost:x\r\n"
    # Two distinct body encodings and a follow-up request on one TLS session.
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        fixed = post + b"Content-Length: 64\r\n\r\n" + b"x" * 64
        chunked = post + b"Transfer-Encoding: chunked\r\n\r\n1\r\na\r\n2\r\nbc\r\n0\r\n\r\n"
        for start in range(0, len(fixed), 9):
            tls.sendall(fixed[start:start+9])
        expect_response(reader, b"x" * 64)
        tls.sendall(chunked[:-4])
        tls.sendall(chunked[-4:] + CLOSE_GET)
        expect_response(reader, b"abc")
        expect_response(reader, b"healthy", close=True)
        assert reader.read(1) == b""

    for fields, code in ((b"Content-Length: 65\r\n\r\n", 413),
                         (b"Transfer-Encoding: chunked\r\n\r\n41\r\n", 413),
                         (b"Transfer-Encoding: chunked\r\n\r\nz\r\n", 400)):
        wire = f.request(post + fields + never)[0]
        assert wire.startswith(f"HTTP/1.0 {code} ".encode()), wire
        assert wire.count(b"HTTP/") == 1 and b"Connection: close\r\n" in wire

    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(b"POST /early HTTP/1.1\r\nHost:x\r\nContent-Length: 3\r\n\r\nabc" + never)
        expect_response(reader, b"unread", close=True)
        assert reader.read(1) == b""

    head = f.request(b"HEAD /write-stream HTTP/1.1\r\nHost:x\r\n\r\n" + never)[0]
    assert head == b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n"
    legacy = f.request(b"GET /write-stream HTTP/1.0\r\n\r\n")[0]
    assert legacy.startswith(b"HTTP/1.0 500 "), legacy
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.sendall(b"GET /events HTTP/1.1\r\nHost:x\r\n\r\n" + never)
        status, headers, _ = read_response(reader)
        assert status == b"HTTP/1.1 200 OK\r\n"
        assert headers[b"content-type"] == b"text/event-stream"
        assert headers[b"connection"] == b"close" and headers[b"transfer-encoding"] == b"chunked"
        read_chunk(reader, b"data: one\n\n")
        # A buffered producer would wait forever for this acknowledgement.
        release = f.request(b"POST /release HTTP/1.1\r\nHost:x\r\nConnection: close\r\nContent-Length: 0\r\n\r\n")[0]
        assert release.endswith(b"\r\n\r\nreleased")
        read_chunk(reader, b"data: two\n\n")
        read_chunk(reader, b"")
        assert reader.read(1) == b""

    # Never retain the whole body on either side of the transfer.
    with open_tls(f) as tls, tls.makefile("rb") as reader:
        tls.settimeout(25)
        block = b"x" * 65536
        blocks = 1025
        started = time.monotonic()
        tls.sendall(b"POST /large HTTP/1.1\r\nHost:x\r\nContent-Length: " +
                    str(len(block) * blocks).encode() + b"\r\n\r\n")
        for _ in range(blocks):
            tls.sendall(block)
        assert reader.read(len(STREAM_HEAD)) == STREAM_HEAD
        for _ in range(blocks):
            read_chunk(reader, block)
        read_chunk(reader, b"")
        assert reader.read(1) == b""
        print(f"TLS {len(block) * blocks} bytes each way in {time.monotonic() - started:.3f}s")

    expect_failed_stream(f)
    with open_tls(f) as tls:
        tls.sendall(b"GET /download HTTP/1.1\r\nHost:x\r\n\r\n")
        assert tls.recv(1) == b"H"
        # Disconnect while the large response is still being written.
    with open_tls(f) as tls:
        tls.sendall(post + b"Content-Length: 8\r\n\r\na")
        started = time.monotonic()
        expect_body_interruption(tls)
        delay = time.monotonic() - started
        assert 0.65 <= delay < 2, f"unexpected streaming idle deadline {delay:.3f}s"
    assert f.request(CLOSE_GET)[0] == HEALTH
    # Both workers print their outcomes and finish before the checkpoint.
    read_checkpoint(f.process, "STREAMS_FDS_READY\n", 10)
    check_final_fds(f, baseline)


def exercise_cancel(f):
    with open_tls(f) as idle, idle.makefile("rb") as idle_reader:
        idle.sendall(GET)
        expect_response(idle_reader, b"healthy")
        with open_tls(f) as tls, tls.makefile("rb") as reader:
            tls.sendall(b"POST /stop HTTP/1.1\r\nHost:x\r\nContent-Length: 0\r\n\r\n"
                    b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n")
            expect_response(reader, b"stopping", close=True)
            assert reader.read(1) == b""
        # Wake the other active TLS read after stop; no callback may dispatch.
        idle.sendall(b"GET /never HTTP/1.1\r\nHost:x\r\n\r\n")
        assert idle_reader.read(1) == b""


class PartialHandshake:
    """A TLS client that stops after the first server bytes, so the server is inside its handshake."""
    def __init__(self, f):
        self.raw = f.tcp()
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.tls = f.context(alpn=["http/1.1"]).wrap_bio(self.incoming, self.outgoing, server_hostname="localhost")
        assert not self.advance()
        self.receive()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.raw.close()

    def advance(self):
        try:
            self.tls.do_handshake()
            done = True
        except ssl.SSLWantReadError:
            done = False
        self.raw.sendall(self.outgoing.read())
        return done

    def receive(self):
        data = self.raw.recv(65536)
        if data:
            self.incoming.write(data)
        else:
            self.incoming.write_eof()

    def finish(self):
        while not self.advance():
            self.receive()

    def read(self):
        while True:
            try:
                return self.tls.read(1)
            except ssl.SSLWantReadError:
                self.receive()


def set_stop(port):
    with socket.create_connection(("127.0.0.1", port), timeout=5) as control:
        assert control.recv(1) == b"", "stop flag not acknowledged"


def exercise_handshake_cancel(f, control):
    with PartialHandshake(f):
        # The client leaves, so the server's handshake fails after stop.
        set_stop(control)
    with PartialHandshake(f) as client:
        # The handshake completes after stop. Without close_notify this read raises SSLEOFError.
        set_stop(control)
        client.finish()
        assert client.read() == b"", "HTTP data after stop"
    f.plain_rejected()
    assert f.request(CLOSE_GET)[0] == HEALTH


def main(executable):
    check_chunk_decoder()
    check_checkpoint_reader()
    with tempfile.TemporaryDirectory() as temporary:
        directory = pathlib.Path(temporary)
        root, wrong, chains, keys, expired, fingerprints, invalid = credentials(directory)
        for mode, count in (("single", CONNECTIONS), ("persistent", 14), ("streams", 14),
                            ("body-deadlines", 2), ("producer-results", 2), ("fixed", 7), ("ready", 11), ("binary", 29),
                            ("composed", 63), ("parked", 20), ("cancel", 2), ("accept-cancel", 1), ("handshake-cancel", 4), ("shutdown", 2)):
            process = subprocess.Popen([executable, str(chains[0]), str(keys[0]), str(chains[1]),
                                        str(keys[1]), str(expired), str(root), str(directory / "ca.key"),
                                        *map(str, invalid), mode, str(count)],
                                       stdin=subprocess.PIPE if mode in ("body-deadlines", "streams", "ready", "binary", "composed", "parked") else None,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                ready = process.stdout.readline()
                assert ready.startswith("READY "), ready
                f = Fixture(process, int(ready.split()[1]), root)
                if mode == "single":
                    exercise(f, *fingerprints, wrong)
                elif mode == "persistent":
                    exercise_persistent(f, *fingerprints)
                elif mode == "streams":
                    exercise_streams(f)
                elif mode == "body-deadlines":
                    exercise_body_deadlines(f)
                elif mode == "binary":
                    plain = process.stdout.readline()
                    assert plain.startswith("PLAIN "), plain
                    exercise_binary(f, int(plain.split()[1]))
                elif mode == "composed":
                    plain = process.stdout.readline()
                    assert plain.startswith("PLAIN "), plain
                    exercise_composed(f, int(plain.split()[1]))
                elif mode == "parked":
                    plain = process.stdout.readline()
                    assert plain.startswith("PLAIN "), plain
                    exercise_parked(f, int(plain.split()[1]))
                elif mode == "ready":
                    exercise_ready(f)
                elif mode == "fixed":
                    exercise_fixed(f)
                elif mode == "producer-results":
                    exercise_producer_results(f)
                elif mode == "cancel":
                    exercise_cancel(f)
                elif mode == "handshake-cancel":
                    control = process.stdout.readline()
                    assert control.startswith("CONTROL "), control
                    exercise_handshake_cancel(f, int(control.split()[1]))
                elif mode == "shutdown":
                    # The next admission must wake after both polling windows.
                    time.sleep(0.4)
                    exercise_cancel(f)
                expected = 0 if mode == "accept-cancel" else count
                assert f.count == expected, (f.count, expected)
                output = finish_fixture(process)
                print(output, end="")
                assert process.returncode == 0, (mode, process.returncode, output)
                if mode == "body-deadlines":
                    assert output.count("isolated body deadlines passed") == 1, "missing body-deadline fixture completion"
                if mode == "binary":
                    assert output.count("binary transfers passed") == 1, output
                if mode == "composed":
                    assert output.count("composed TCP and HTTPS passed") == 1, output
                if mode == "parked":
                    assert output.count("parked TCP and HTTPS events passed") == 1, output
                if mode == "ready":
                    assert output.count("ready completion passed") == 1, repr(output)
                if mode == "fixed":
                    assert output.count("fixed stream outcomes passed") == 1, output
                if mode == "cancel":
                    assert output.count("cancelled") == 2, output
                if mode == "accept-cancel":
                    assert "accept cancelled" in output
                if mode == "handshake-cancel":
                    assert "handshake cancelled" in output, output
                if mode == "shutdown":
                    assert output.count("shutdown passed") == 1, output
                print(f"{mode}: {f.count} actual HTTPS connections passed")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)


if __name__ == "__main__":
    main(sys.argv[1])
