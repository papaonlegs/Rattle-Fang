"""Verify Git Smart HTTP readiness on disposable HTTP and verified HTTPS listeners.

Run on Linux with Git, OpenSSL, strace and a private filesystem supporting
O_TMPFILE. The receive case traces only the fixture's own process tree.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import io
import os
from pathlib import Path
import random
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from clients import (BASE, CONFIG, ENV, FETCH, LIMIT, MIB, PUSH, READ, RECEIVE, UPLOAD, WRITE,
                     basic, call, certificate, checks, child_usage, children, command, connect, eventually,
                     fixture, git, interrupted, packet, response, serve, small, upload)
from loopback import Endpoint
import lookup


def temporary_files(root, server):
    live = []
    for descriptor in Path(f"/proc/{server.process.pid}/fd").iterdir():
        try:
            target = os.readlink(descriptor)
        except FileNotFoundError:
            continue
        if target.startswith(str(root) + "/") and target.endswith(" (deleted)"):
            live.append(target)
    return live


def drained(root, server):
    eventually(lambda: response(server, "/active") == b"0", "transfer permits were not released")
    assert not children(server), "transfer permit released before Git was reaped"
    assert not temporary_files(root, server), "private staging file open after permit release"


def unauthorized(server, expect):
    # http.client transparently consumes interim 100 responses. Inspect the
    # first status line ourselves before sending even one request-body byte.
    client = connect(server)
    try:
        client.connect()
        fields = [f"POST {PUSH} HTTP/1.1", "Host: 127.0.0.1", f"Content-Type: {RECEIVE}",
                  "Content-Length: 8192", "Connection: close"]
        if expect:
            fields.append("Expect: 100-continue")
        client.send(("\r\n".join(fields) + "\r\n\r\n").encode("ascii"))
        with client.sock.makefile("rb") as source:
            status = source.readline(1024)
            assert status.startswith(b"HTTP/1.1 401 "), status
            headers = http.client.parse_headers(source)
            assert headers.get_all("www-authenticate") == ['Basic realm="Git review"']
            assert headers.get_all("cache-control") == ["private, no-store"]
    finally:
        client.close()


def admission(server):
    before = child_usage(server)
    unauthorized(server, False)
    unauthorized(server, True)
    call(server, BASE + "/archive", 401, role=None)
    call(server, READ, 401, role=None, headers={"Authorization": "Basic dTpw!AAA"})
    call(server, READ, 401, role=None, headers={"Authorization": basic("reader"),
                                                "authorization": basic("reader")})
    call(server, READ, 401, role=None, headers={"Authorization": basic("reader").replace(" ", "  ")})
    call(server, WRITE, 403)
    call(server, READ, 503, role="outage")
    call(server, READ, 400, headers={"Git-Protocol": "version=9"})
    call(server, PUSH, 403, body=b"0000", headers={"Content-Type": RECEIVE})
    call(server, FETCH, 415, body=b"0000", headers={"Content-Type": UPLOAD, "Content-Encoding": "gzip"})
    call(server, FETCH, 415, body=b"0000", headers={"Content-Type": RECEIVE})
    client = connect(server)
    try:
        client.request("POST", PUSH, body=b"", headers={
            "Authorization": basic("writer"), "Content-Type": RECEIVE, "Content-Length": str(LIMIT + 1),
        })
        with client.getresponse() as reply:
            assert reply.status == 413, reply.status
            reply.read()
    finally:
        client.close()
    assert child_usage(server) == before
    assert b"version 2\n" in call(server, READ, headers={"Git-Protocol": "version=2"})
    assert b"git-receive-pack" in call(server, WRITE, role="writer")
    call(server, PUSH, role="writer", body=b"0000", headers={"Content-Type": RECEIVE})
    assert response(server, "/events") == b""
    assert response(server, "/health") == b"0"


@contextmanager
def download(server, tip):
    client = connect(server)
    try:
        client.connect()
        client.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 256 * 1024)
        client.request("POST", FETCH, body=upload(tip), headers={
            "Authorization": basic("reader"), "Content-Type": UPLOAD,
        })
        with client.getresponse() as reply:
            assert reply.status == 200 and reply.chunked, (reply.status, reply.getheaders())
            assert reply.getheader("Cache-Control") == "private, no-store"
            assert reply.getheader("Content-Type") == "application/x-git-upload-pack-result"
            yield reply
    finally:
        client.close()


@contextmanager
def archive_download(server):
    client = connect(server)
    try:
        client.connect()
        client.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 128 * 1024)
        client.request("GET", BASE + "/archive", headers={"Authorization": basic("reader")})
        with client.getresponse() as archive:
            assert archive.status == 200 and archive.chunked, archive.status
            assert archive.getheader("Content-Type") == "application/zip"
            assert archive.getheader("Cache-Control") == "private, no-store"
            yield archive
    finally:
        client.close()


def both_permits(root, server, tip):
    # Stopping the first response should not permanently consume either
    # permit. A second request must be able to enter while the next stalls.
    drained(root, server)
    with download(server, tip) as pending:
        assert pending.read(12) == b"0008NAK\nPACK"
        assert b"refs/heads/main" in call(server, READ)
    drained(root, server)


def clone(root, server, tip, blob, name, version):
    target = root / name
    git(root, "clone", server.url + BASE, target, version=version, server=server)
    assert git(target, "rev-parse", "HEAD") == tip
    assert git(target, "rev-parse", "HEAD:payload.bin") == blob
    assert git(target, "cat-file", "-t", "refs/tags/v1") == b"tag"
    assert git(target, "rev-parse", "v1^{}") == tip
    git(target, "fsck", "--strict")
    return target


def downloads(root, server, repo, tip, blob):
    # No progress or sideband. The CGI split must retain the leading pkt-line
    # exactly once and every byte of the pack for this fixed one-blob fixture.
    wire = command(repo, "upload-pack", "--strict", "--stateless-rpc", repo, data=upload(tip))
    assert wire.startswith(b"0008NAK\nPACK") and 10 * MIB < len(wire) < LIMIT
    assert (repo / "config").read_bytes() == CONFIG
    for version in (0, 1, 2):
        work = clone(root, server, tip, blob, f"direct-{version}", version)
    with download(server, tip) as slow:
        first = slow.read(12)
        assert first == wire[:12]
        with archive_download(server) as archive:
            assert archive.read(4) == b"PK\x03\x04"
            assert response(server, "/active") == b"2"
            call(server, READ, 503)
            for _ in range(6):
                small(server, "/heartbeat")
                small(server, "/health")
                time.sleep(0.22)
            assert children(server), "stalled downloads should still own a child"
            assert response(server, "/active") == b"2"
        # The result survives a stall beyond the listener's ordinary 1s idle timeout.
        assert first + slow.read() == wire
    drained(root, server)
    with archive_download(server) as archive:
        with zipfile.ZipFile(io.BytesIO(archive.read())) as payload:
            member, = [name for name in payload.namelist() if name.split("/")[-1] == "payload.bin"]
            assert payload.read(member) == (work / "payload.bin").read_bytes()
    with download(server, tip) as abandoned:
        assert abandoned.read(12) == wire[:12]
    both_permits(root, server, tip)
    git(repo, "config", "http.uploadpack", "false")
    call(server, FETCH, 403, body=upload(tip), headers={"Content-Type": UPLOAD})
    git(repo, "config", "http.uploadpack", "true")
    with download(server, tip) as fallback:
        assert fallback.read() == wire
    clone(root, server, tip, blob, "cgi", 2)
    return work


def http_statuses(trace):
    # The trace also contains request headers. Only expose numeric response codes.
    return [int(code) for code in re.findall(rb"<= Recv header: HTTP/1\.[01] ([0-9]{3})\b", trace or b"")]


def push(server, work, *names, reject=False):
    env = dict(ENV, GIT_TRACE_CURL="1", GIT_TRACE_CURL_NO_DATA="1")
    if server.cert:
        env["GIT_SSL_CAINFO"] = str(server.cert)
    args = ["git", "-c", "protocol.version=2", "-c", "http.version=HTTP/1.1",
            "-c", "http.postBuffer=16777216", "-c", "http.extraHeader=Authorization: " + basic("writer"),
            "push", "--porcelain", server.url + BASE, *(f"HEAD:refs/heads/{name}" for name in names)]
    try:
        result = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=45)
    except subprocess.TimeoutExpired as exc:
        # TimeoutExpired includes the command line with http.extraHeader.
        raise AssertionError((names, "push timed out", http_statuses(exc.stderr))) from None
    # Match the actual outgoing HTTP request lines. Never log trace contents.
    rpc = b"POST " + PUSH.encode("ascii") + b" HTTP/1.1"
    posts = result.stderr.count(rpc)
    details = (names, "exit", result.returncode, "HTTP", http_statuses(result.stderr), "POSTs", posts)
    assert bool(result.returncode) == reject, details
    assert posts == 1, details
    for name in names:
        lines = [line for line in result.stdout.splitlines() if b":refs/heads/" + name.encode() + b"\t" in line]
        assert len(lines) == 1 and lines[0].startswith(b"!\t") == (name == "protected"), (name, details)


def events(server):
    rows = []
    for row in response(server, "/events").splitlines():
        phase, rpc, actor = row.split()
        assert phase in (b"begin", b"end") and actor == b"writer" and rpc
        rows.append((phase, rpc))
    return rows


def attributed(repo, name, oid):
    # Read actual accepted reflog entries. The fixed actor alone would merge
    # two different pushes and an HTTP 200 would also count rejected updates.
    records = (repo / "logs/refs/heads" / name).read_bytes().splitlines()
    row, = records
    fields = row.split()
    assert fields[:2] == [b"0" * len(oid), oid], name
    entry = re.search(rb"<push-([^@> ]+)@example\.invalid>", row)
    assert entry, name
    assert git(repo, "rev-parse", "refs/heads/" + name) == oid
    return entry.group(1)


def new_commit(work, name, data):
    (work / name).write_bytes(data)
    git(work, "add", name)
    git(work, "commit", "-m", name)
    return git(work, "rev-parse", "HEAD")


def pushes(root, server, repo, tip, work):
    git(repo, "config", "core.logAllRefUpdates", "true")
    git(repo, "update-ref", "refs/heads/protected", tip)
    git(repo, "config", "receive.hideRefs", "refs/heads/protected")
    protected = repo / "logs/refs/heads/protected"
    original = protected.read_bytes()
    left = new_commit(work, "left", random.Random(1).randbytes(96 * 1024))
    other = root / "cgi"
    right = new_commit(other, "right", random.Random(2).randbytes(96 * 1024))
    drained(root, server)
    initial = checks(server)
    server.post("/barrier")
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(push, server, work, "left")

        def waiting():
            if first.done():
                first.result()
                raise AssertionError("first push finished before the second discovery")
            return events(server)

        # Hold the first admitted POST at begin_push. The second discovery
        # can use the free worker, then its POST must release the barrier.
        started = eventually(waiting, "first push never reached begin_push")
        assert len(started) == 1 and started[0][0] == b"begin", started
        assert response(server, "/active") == b"1"
        assert checks(server) == initial + 3  # discovery, admission, final authorization
        second = pool.submit(push, server, other, "right")
        second.result(timeout=50)
        first.result(timeout=50)
    assert checks(server) == initial + 6
    rows = events(server)
    assert rows[:1] == started
    assert [row[0] for row in rows] == [b"begin", b"begin", b"end", b"end"], rows
    ids = [attributed(repo, "left", left), attributed(repo, "right", right)]
    assert ids == [rpc for _, rpc in rows[:2]], rows
    accepted = set(ids)
    assert len(accepted) == 2 and accepted == {rpc for _, rpc in rows[2:]}
    reader = root / "direct-0"
    git(reader, "fetch", server.url + BASE, "left", server=server)
    assert git(reader, "rev-parse", "FETCH_HEAD") == left
    git(reader, "fsck", "--strict")
    push(server, work, "protected", reject=True)
    after = events(server)
    assert after[:4] == rows and len(after) == 6, after
    reject = after[4][1]
    assert after[4:] == [(b"begin", reject), (b"end", reject)] and reject not in accepted
    assert git(repo, "rev-parse", "refs/heads/protected") == tip and protected.read_bytes() == original
    push(server, work, "mixed", "protected", reject=True)
    mixed = attributed(repo, "mixed", left)
    assert mixed not in accepted | {reject}
    assert events(server) == after + [(b"begin", mixed), (b"end", mixed)]
    assert git(repo, "rev-parse", "refs/heads/protected") == tip and protected.read_bytes() == original
    server.post("/fail-report")
    # This RPC creates two refs. A callback failure must never replay it.
    push(server, work, "recorded", "second")
    recorded = attributed(repo, "recorded", left)
    assert recorded not in accepted | {mixed, reject}
    assert attributed(repo, "second", left) == recorded
    complete = after + [(b"begin", mixed), (b"end", mixed), (b"begin", recorded), (b"end", recorded)]
    assert events(server) == complete
    assert response(server, "/health") == b"5"
    call(server, PUSH, role="writer", body=b"0000", headers={"Content-Type": RECEIVE})
    assert events(server) == complete and response(server, "/health") == b"5"
    return left


def over_limit(server, repo, work):
    head = new_commit(work, "beyond-limit", random.Random(3).randbytes(6 * MIB))
    git(work, "push", str(repo), "HEAD:refs/heads/large")
    # A well-formed 18 MiB pack crosses the configured output limit after the
    # CGI headers. HTTP framing must make the failure visible to the reader.
    with download(server, head) as reply:
        prefix = interrupted(reply)
        assert prefix.startswith(b"0008NAK\nPACK") and len(prefix) <= LIMIT
    both_permits(repo.parent, server, git(repo, "rev-parse", "main"))


@contextmanager
def staged(root, server, body):
    checked = checks(server)
    client = connect(server)
    try:
        client.request("POST", PUSH, body=body[:-1], headers={
            "Authorization": basic("writer"), "Content-Type": RECEIVE,
            "Content-Length": str(len(body)),
        })
        eventually(lambda: checks(server) == checked + 1 and temporary_files(root, server),
                   "partial upload was not admitted and staged")
        assert response(server, "/active") == b"1"
        yield client
    finally:
        client.close()


def uploads(root, server, repo, tip):
    # A real, complete delete batch except for the last byte. Large enough
    # for the private staging file and small enough for a single client send.
    names = [f"refs/heads/delete-{i:04d}".encode() for i in range(768)]
    changes = b"".join(b"create " + name + b" " + tip + b"\n" for name in names)
    command(repo, "update-ref", "--stdin", data=changes)
    wire = b"".join(packet(tip + b" " + b"0" * len(tip) + b" " + name
                           + (b"\0report-status" if index == 0 else b"") + b"\n")
                    for index, name in enumerate(names)) + b"0000"
    assert len(wire) > 65536
    refs = command(repo, "show-ref")
    reports = events(server)
    with staged(root, server, wire):
        small(server, "/heartbeat")
    both_permits(root, server, tip)
    assert command(repo, "show-ref") == refs and events(server) == reports
    initial = checks(server)
    with staged(root, server, wire) as client:
        before = child_usage(server)
        server.post("/revoke")
        client.send(wire[-1:])
        with client.getresponse() as reply:
            assert reply.status == 401, reply.status
            assert reply.getheader("WWW-Authenticate") == 'Basic realm="Git review"'
            assert reply.getheader("Cache-Control") == "private, no-store"
            reply.read()
        assert checks(server) == initial + 2
        assert child_usage(server) == before
    both_permits(root, server, tip)
    assert command(repo, "show-ref") == refs and events(server) == reports
    assert b"refs/heads/main" in call(server, READ)


def exercise(binary, tls):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        repo, tip, blob = fixture(root)
        with serve(binary, root, tls, controlled=True) as server:
            admission(server)
            work = downloads(root, server, repo, tip, blob)
            head = pushes(root, server, repo, tip, work)
            over_limit(server, repo, work)
            uploads(root, server, repo, head)
        assert not list(repo.rglob("*.lock"))
        git(repo, "fsck", "--strict")


def silent(binary, tls, shutdown):
    # A FIFO config holds a real Git child before CGI output. No fake Git or
    # executable hook is involved. Keep the pipe unread throughout shutdown.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        repo = root / "storage.git"
        command(root, "init", "--bare", "--template=", "--initial-branch=main", repo)
        (repo / "config").rename(repo / "saved")
        os.mkfifo(repo / "config")
        client = None
        try:
            with serve(binary, root, tls, controlled=True) as server:
                client = connect(server)
                client.timeout = 28
                started = time.monotonic()
                client.request("GET", READ, headers={"Authorization": basic("reader")})
                pids = eventually(lambda: children(server), "silent Git did not start")
                assert response(server, "/active") == b"1"
                for _ in range(5):
                    small(server, "/health")
                    small(server, "/heartbeat")
                    time.sleep(0.25)
                assert pids & children(server), "work stopped at the ordinary idle timeout"
                if shutdown:
                    # Keep the HTTP client open while the listener stops.
                    server.process.stdin.close()
                else:
                    try:
                        with client.getresponse() as reply:
                            assert reply.status in (502, 503, 504), reply.status
                            reply.read()
                    except (http.client.RemoteDisconnected, ConnectionResetError):
                        pass
                    elapsed = time.monotonic() - started
                    assert 18 < elapsed < 28, elapsed
                    drained(root, server)
                    small(server, "/health")
            for pid in pids:
                assert not Path("/proc", str(pid)).exists(), "silent Git child survived listener shutdown"
        finally:
            if client is not None:
                client.close()


def receive_trace(binary, tls):
    # Keep tracing out of the measured runs. One separate fixture and one
    # report failure let us count receive-pack executions inside CGI, beyond
    # the outgoing client POST count and the application's callback count.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        repo, _, _ = fixture(root)
        git(repo, "config", "core.logAllRefUpdates", "true")
        git(root, "clone", repo, "work")
        work = root / "work"
        oid = new_commit(work, "trace", b"one transaction\n")
        trace = root / "exec"
        args = ["strace", "-ff", "-qq", "-e", "trace=execve", "-s", "2048", "-o", trace, binary, root]
        cert = None
        if tls:
            cert, key = certificate(root)
            args.extend((cert, key))
        with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as process:
            try:
                server = Endpoint(process, cert)
                server.post("/fail-report")
                push(server, work, "accepted")
                rpc = attributed(repo, "accepted", oid)
                assert events(server) == [(b"begin", rpc), (b"end", rpc)]
                process.stdin.close()
                assert process.wait(timeout=10) == 0
                assert process.stdout.read() == b""
            finally:
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
        invocations = [
            line for path in root.glob("exec.*") for line in path.read_bytes().splitlines()
            if b"execve(" in line and b"receive-pack" in line and b'"--stateless-rpc"' in line
            and b'"--advertise-refs"' not in line and line.rstrip().endswith(b"= 0")
        ]
        assert len(invocations) == 1, ("receive-pack invocation count", len(invocations))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("--transport", choices=("http", "https", "both"), default="both")
    parser.add_argument("--case", choices=("transfer", "lookup", "shutdown", "timeout", "receive", "all"), default="all")
    args = parser.parse_args()
    if not __debug__:
        parser.error("keep Python assertions enabled")
    for tls in (False, True):
        transport = "https" if tls else "http"
        if args.transport not in ("both", transport):
            continue
        for case in ("transfer", "lookup", "shutdown", "timeout", "receive"):
            if args.case not in ("all", case):
                continue
            if case == "transfer":
                exercise(args.binary.resolve(), tls)
            elif case == "lookup":
                lookup.exercise(args.binary.resolve(), tls)
            elif case == "receive":
                receive_trace(args.binary.resolve(), tls)
            else:
                silent(args.binary.resolve(), tls, case == "shutdown")
            print(f"{transport} {case} passed", flush=True)


if __name__ == "__main__":
    main()
