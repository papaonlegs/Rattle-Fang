"""Owned lookups on two mounts of one fixture process, each with its own state."""

import base64
from contextlib import contextmanager
import os
from pathlib import Path
import random
import socket
import subprocess
import tempfile

from clients import (BASE, ENV, FETCH, PUSH, READ, RECEIVE, UPLOAD, WRITE, call, certificate, checks,
                     child_usage, children, command, connect, eventually, fixture, packet, response,
                     upload)
from loopback import Endpoint


LOGIN = "sample-login"
CHALLENGE = b'WWW-Authenticate: Basic realm="Git review"\r\n'


def credential(login, grant):
    pair = f"{login}:public-fixture-label-for-grant-{grant}"
    return "Basic " + base64.b64encode(pair.encode("ascii")).decode("ascii")


LAPTOP = credential(LOGIN, "A")
OFFICE = credential(LOGIN, "B")


def refusal(status, challenge=b""):
    return (b"HTTP/1.1 " + status + b"\r\nConnection: close\r\nContent-Type: text/plain\r\n" + challenge
            + b"Cache-Control: private, no-store\r\nContent-Length: 19\r\n\r\nGit request failed\n")


@contextmanager
def instances(binary, root, tls):
    pair = certificate(root) if tls else ()
    with open(root / "stderr", "wb") as errors, subprocess.Popen(
            [binary, root, *pair, "--lookup"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, bufsize=0) as process:
        try:
            servers = {}
            for _ in range(2):
                server = Endpoint(process, pair[0] if tls else None)
                servers[response(server, "/repository")] = server
            yield servers[b"storage.git"], servers[b"second.git"]
            process.stdin.close()
            # The fixture exits with an error if a lookup or a permit remains.
            assert process.wait(timeout=12) == 0
            assert process.stdout.read() == b"" and (root / "stderr").read_bytes() == b""
        finally:
            if process.poll() is None:
                process.kill()


def repositories(root):
    repo, tip, _ = fixture(root)
    second = root / "second.git"
    command(root, "init", "--bare", "--template=", "--initial-branch=main", second)
    tree = command(second, "mktree").strip()
    other = command(second, "commit-tree", tree, "-m", "Second storage").strip()
    command(second, "update-ref", "refs/heads/main", other)
    return (repo, tip), (second, other)


def discover(server, grant, status=200, path=READ):
    return call(server, path, status, role=None, headers={"Authorization": grant})


def held(server):
    return int(response(server, "/active")), int(response(server, "/lookups"))


def released(server):
    eventually(lambda: held(server) == (0, 0), "a lookup or a permit was not released")


def git_as(server, grant, cwd, *args):
    env = dict(ENV, **({"GIT_SSL_CAINFO": str(server.cert)} if server.cert else {}))
    result = subprocess.run(["git", "-c", "http.version=HTTP/1.1", "-c", "http.extraHeader=Authorization: " + grant,
                             *args], cwd=cwd, env=env, capture_output=True, timeout=60)
    assert result.returncode == 0, (args, result.returncode, result.stderr)
    return result.stdout.strip()


def deletion(tip):
    return packet(tip + b" " + b"0" * len(tip) + b" refs/heads/main\0report-status\n") + b"0000"


@contextmanager
def uploading(server, grant, body):
    """Pass the first check, then withhold the last byte of a push."""
    checked = checks(server)
    client = connect(server)
    try:
        client.request("POST", PUSH, body=body[:-1], headers={
            "Authorization": grant, "Content-Type": RECEIVE, "Content-Length": str(len(body)),
        })
        eventually(lambda: checks(server) == checked + 1, "the partial push was not admitted")
        yield client
    finally:
        client.close()


@contextmanager
def waiting(server, grant):
    client = connect(server)
    try:
        client.request("GET", READ, headers={"Authorization": grant})
        yield client
    finally:
        client.close()


def finish(client, body, status):
    client.send(body[-1:])
    with client.getresponse() as reply:
        assert reply.status == status, reply.status
        assert reply.getheader("WWW-Authenticate") == ('Basic realm="Git review"' if status == 401 else None)
        assert reply.getheader("Cache-Control") == "private, no-store"
        assert reply.read() == b"Git request failed\n"


def refusals(server, tip):
    def raw(path, grant):
        client = connect(server)
        try:
            client.connect()
            client.send(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n"
                        f"Authorization: {grant}\r\n\r\n".encode("ascii"))
            with client.sock.makefile("rb") as source:
                return source.read()
        finally:
            client.close()

    before = child_usage(server)
    checked = checks(server)
    unauthorized = refusal(b"401 Unauthorized", CHALLENGE)
    unavailable = refusal(b"503 Service Unavailable")
    assert raw(READ, "Basic dTpw!AAA") == unauthorized
    assert raw(READ, credential("outage", "A")) == unavailable
    # One byte above the limit. The mount refuses it before it schedules a task.
    assert raw(READ, credential("excess", "A")) == unavailable
    assert checks(server) == checked
    # Only the last digest byte tells this label from a valid one.
    assert raw(READ, credential(LOGIN, "C")) == unauthorized
    assert raw(READ, credential("sample-logic", "A")) == unauthorized
    assert raw(WRITE, credential("limit", "A")) == refusal(b"403 Forbidden")
    assert checks(server) == checked + 3 and child_usage(server) == before
    assert tip in discover(server, credential("limit", "A"))
    released(server)


def separate_state(root, first, second, tips):
    for index, (server, tip) in enumerate(zip((first, second), tips)):
        for name, grant in (("laptop", LAPTOP), ("office", OFFICE)):
            target = root / f"{name}-{index}"
            git_as(server, grant, root, "clone", server.url + BASE, target)
            assert command(target, "rev-parse", "HEAD").strip() == tip
        released(server)


def revoked_upload(root, first, second, repo, tip):
    work = root / "office-0"
    (work / "office").write_bytes(random.Random(785).randbytes(96 * 1024))
    command(work, "add", "office")
    command(work, "commit", "-m", "office")
    body = deletion(tip)
    checked = checks(first)
    with uploading(first, LAPTOP, body) as client:
        eventually(lambda: held(first) == (1, 1), "an admitted push must hold one lookup")
        first.post("/revoke")
        discover(first, LAPTOP, 401)
        assert tip in discover(first, OFFICE)
        git_as(first, OFFICE, work, "push", first.url + BASE, "HEAD:refs/heads/office")
        assert command(repo, "rev-parse", "refs/heads/office") == command(work, "rev-parse", "HEAD")
        discover(second, LAPTOP)
        eventually(lambda: held(first) == (1, 1), "the independent push did not finish")
        before = child_usage(first)
        prior = checks(first)
        finish(client, body, 401)
        # The first check, two discoveries, then one discovery and two checks of the push.
        assert prior == checked + 6 and checks(first) == prior + 1
        assert child_usage(first) == before
    released(first)
    assert command(repo, "rev-parse", "refs/heads/main").strip() == tip


def changed_lookup(server, repo, tip):
    # The new key changes only the last byte of the digest. The mount compares
    # the complete lookup, so neither the second check nor Git runs.
    body = deletion(tip)
    with uploading(server, LAPTOP, body) as client:
        before = child_usage(server)
        checked = checks(server)
        server.post("/rotate")
        finish(client, body, 403)
        assert checks(server) == checked and child_usage(server) == before
    released(server)
    server.post("/rotate")
    assert tip in discover(server, LAPTOP)
    assert command(repo, "rev-parse", "refs/heads/main").strip() == tip


def refused(server, tip):
    # Two uploads hold the workers and a third task waits in the queue. The
    # first server then refuses in its executor, the second in its permit pool.
    released(server)
    body = deletion(tip)
    with uploading(server, OFFICE, body), uploading(server, OFFICE, body):
        with waiting(server, OFFICE):
            eventually(lambda: held(server) == (3, 3), "each task must hold one permit and one lookup")
            for _ in range(3):
                discover(server, OFFICE, 503)
                assert held(server) == (3, 3)
    released(server)
    assert tip in discover(server, OFFICE)
    released(server)


def disconnected(server, tip):
    client = connect(server)
    try:
        client.connect()
        client.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 256 * 1024)
        client.request("POST", FETCH, body=upload(tip), headers={"Authorization": OFFICE, "Content-Type": UPLOAD})
        reply = client.getresponse()
        assert reply.status == 200 and reply.read(12) == b"0008NAK\nPACK"
        assert held(server) == (1, 1) and children(server)
        reply.close()
    finally:
        client.close()
    released(server)
    assert not children(server)


def silent_child(root, server):
    # A FIFO config stops Git before its first output. Compare everything that
    # Git received, so any trace of the lookup would show.
    argv = [b"/usr/bin/git", b"-c", b"core.hooksPath=/dev/null", b"http-backend"]

    def started():
        for pid in children(server):
            if Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[:-1] == argv:
                return pid

    pid = eventually(started, "silent Git did not start")
    fields = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")[:-1]
    assert dict(field.split(b"=", 1) for field in fields) == {
        b"PATH": b"/usr/bin:/bin", b"LC_ALL": b"C", b"GIT_CONFIG_GLOBAL": b"/dev/null",
        b"GIT_CONFIG_NOSYSTEM": b"1", b"GIT_TERMINAL_PROMPT": b"0", b"GIT_NO_REPLACE_OBJECTS": b"1",
        b"GIT_HTTP_EXPORT_ALL": b"1", b"GIT_PROJECT_ROOT": os.fsencode(root),
        b"GIT_HTTP_MAX_REQUEST_BUFFER": b"8388608", b"PATH_INFO": b"/second.git/info/refs",
        b"REMOTE_USER": b"account-9", b"REQUEST_METHOD": b"GET",
        b"QUERY_STRING": b"service=git-upload-pack", b"CONTENT_LENGTH": b"0",
    }
    return pid


def cancelled(root, first, second, stores, stop):
    (repo, tip), (other, _) = stores
    (other / "config").rename(other / "saved")
    os.mkfifo(other / "config")
    body = deletion(tip)
    with uploading(first, OFFICE, body), uploading(first, OFFICE, body), waiting(first, OFFICE), \
            waiting(second, OFFICE):
        eventually(lambda: held(first) == (3, 3), "uploads and a queued task were not admitted")
        pid = silent_child(root, second)
        assert held(second) == (1, 1)
        stop()
    assert not Path("/proc", str(pid)).exists(), "silent Git child survived listener shutdown"
    assert command(repo, "rev-parse", "refs/heads/main").strip() == tip


def exercise(binary, tls):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve()
        stores = repositories(root)
        (repo, tip), (other, second_tip) = stores
        with instances(binary, root, tls) as (first, second):
            for server, expected in ((first, tip), (second, second_tip)):
                refusals(server, expected)
            separate_state(root, first, second, (tip, second_tip))
            revoked_upload(root, first, second, repo, tip)
            changed_lookup(second, other, second_tip)
            refused(first, tip)
            refused(second, second_tip)
            disconnected(first, tip)

            def stop():
                first.process.stdin.close()
                assert first.process.wait(timeout=12) == 0

            cancelled(root, first, second, stores, stop)
