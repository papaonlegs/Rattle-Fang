"""Independent Git CLI and raw HTTP client for the loopback-only consumer."""

import base64
import http.client
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "fang-process-stream" / "tests"))
from loopback import serve


BASE = "/team/demo.git"
READ = BASE + "/info/refs?service=git-upload-pack"
WRITE = BASE + "/info/refs?service=git-receive-pack"
PUSH = BASE + "/git-receive-pack"
FETCH = BASE + "/git-upload-pack"
RECEIVE = "application/x-git-receive-pack-request"
UPLOAD = "application/x-git-upload-pack-request"
LIMIT = 16 * 1024 * 1024


def basic(role):
    return "Basic " + base64.b64encode(f"{role}:fixture".encode("ascii")).decode("ascii")


def checks(server):
    with server.open("/checks") as response:
        assert response.status == 200
        return int(response.read())


def child_usage(server):
    # A completed Git invocation leaves a waited-child fault count even
    # when it is too short to sample its PID or a CPU tick. Also reject
    # live children on any of the fixture's worker threads.
    proc = Path("/proc", str(server.process.pid))
    for children in (proc / "task").glob("*/children"):
        try:
            assert not children.read_text().strip()
        except FileNotFoundError:
            continue
    fields = (proc / "stat").read_text().rsplit(")", 1)[1].split()
    return tuple(int(fields[number - 3]) for number in (11, 13, 16, 17))


def git(cwd, *args, server=None, role="reader", version=2, reject=False):
    env = dict(PATH="/usr/bin:/bin", GIT_TERMINAL_PROMPT="0", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
               GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid")
    if server and server.cert:
        env["GIT_SSL_CAINFO"] = str(server.cert)
    cmd = ["git", "-c", f"protocol.version={version}", "-c", f"http.extraHeader=Authorization: {basic(role)}",
           "-c", "http.version=HTTP/1.1", *args]
    result = subprocess.run(cmd, cwd=cwd, env=env, timeout=60, capture_output=True)
    if reject:
        assert result.returncode, "unexpected Git success"
    else:
        result.check_returncode()
    return result.stdout.strip()


def connect(server):
    if server.cert:
        return http.client.HTTPSConnection("127.0.0.1", server.port, context=server.context, timeout=12)
    return http.client.HTTPConnection("127.0.0.1", server.port, timeout=12)


def request(server, path, expected, role="reader", body=None, **headers):
    if role:
        headers["Authorization"] = basic(role)
    client = connect(server)
    try:
        client.request("GET" if body is None else "POST", path, body=body, headers=headers)
        response = client.getresponse()
        assert response.status in expected, (path, response.status)
        if response.status != 413:
            assert response.getheader("Cache-Control") == "private, no-store"
        if response.status == 401:
            assert response.getheader("WWW-Authenticate") == 'Basic realm="Git"'
        else:
            assert response.getheader("WWW-Authenticate") is None
        return response.status, response.read()
    finally:
        client.close()


def wait_for_slot(server, busy):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        status, _ = request(server, READ, (200, 503))
        if (status == 503) == busy:
            return
        time.sleep(0.02)
    raise AssertionError("unexpected transfer admission state")


def incomplete_push(server, body):
    client = connect(server)
    client.request("POST", PUSH, body=body, headers={
        "Content-Type": RECEIVE, "Authorization": basic("writer"), "Content-Length": str(len(body) + 1),
    })
    wait_for_slot(server, True)
    return client


def exercise(root, server):
    url = server.url + BASE
    bare = root / "storage.git"
    work = root / "work"
    initial = child_usage(server)
    request(server, READ, (401,), role=None)
    request(server, READ, (401,), role=None, Authorization="Basic dTpw!AAA")
    request(server, READ, (401,), role=None, Authorization=basic("reader"), authorization=basic("reader"))
    request(server, READ, (401,), role=None, Authorization=basic("reader").replace(" ", "  "))
    request(server, READ, (503,), role="outage")
    request(server, READ + "&extra=1", (404,))
    request(server, WRITE, (403,))
    request(server, READ, (400,), **{"Git-Protocol": "version=9"})
    assert child_usage(server) == initial
    _, refs = request(server, READ, (200,), **{"Git-Protocol": "version=2"})
    assert child_usage(server) != initial, "successful Git discovery must be observable"
    assert b"version 2\n" in refs
    request(server, FETCH, (415,), body=b"0000", **{"Content-Type": UPLOAD, "Content-Encoding": "gzip"})
    request(server, PUSH, (403,), body=b"0000", **{"Content-Type": RECEIVE})
    request(server, PUSH, (413,), "writer", b"", **{"Content-Type": RECEIVE, "Content-Length": str(LIMIT + 1)})
    request(server, PUSH, (200,), "writer", b"0000", **{"Content-Type": RECEIVE})
    with server.open("/health") as health:
        assert health.read() == b"0"
    assert git(root, "ls-remote", url, server=server) == b""
    git(root, "clone", url, work, server=server)
    git(work, "symbolic-ref", "HEAD", "refs/heads/main")
    binary = os.urandom(2 * 1024 * 1024)
    (work / "binary").write_bytes(binary)
    git(work, "add", "binary")
    git(work, "commit", "-m", "binary")
    git(work, "tag", "-a", "v1", "-m", "annotated")
    git(work, "push", url, "main", "refs/tags/v1", server=server, reject=True)
    git(work, "push", url, "main", "refs/tags/v1", server=server, role="writer")
    # The fixture always returns an error from post_push.
    with server.open("/health") as health:
        assert health.read() == b"1"
    for version in (0, 1, 2):
        clone = root / f"reader{version}"
        git(root, "clone", url, clone, version=version, server=server)
        assert (clone / "binary").read_bytes() == binary
        assert git(clone, "cat-file", "-t", "refs/tags/v1") == b"tag"
        assert git(clone, "rev-parse", "v1^{}") == git(work, "rev-parse", "HEAD")

    (work / "more").write_bytes(os.urandom(9 * 1024 * 1024))
    git(work, "add", "more")
    git(work, "commit", "-m", "beyond control limit")
    git(work, "push", url, "main", "HEAD:refs/heads/keep", server=server, role="writer")
    git(clone, "fetch", url, "main", server=server)
    oid = git(work, "rev-parse", "HEAD")
    assert git(clone, "rev-parse", "FETCH_HEAD") == oid

    git(bare, "config", "http.uploadpack", "false")
    request(server, FETCH, (403,), body=b"0000", **{"Content-Type": UPLOAD})
    git(bare, "config", "http.uploadpack", "true")
    git(root, "clone", url, root / "cgi", server=server)
    assert (root / "cgi" / "more").read_bytes() == (work / "more").read_bytes()

    config = bare / "config"
    original = config.read_bytes()
    try:
        config.write_bytes(b"[malformed\n")
        request(server, READ, (502,))
    finally:
        config.write_bytes(original)

    command = oid + b" " + b"0" * len(oid) + b" refs/heads/keep\0report-status\n"
    deletion = f"{len(command) + 4:04x}".encode() + command + b"0000"
    # All Git bytes arrive, but the HTTP body never reaches the declared length.
    interrupted = incomplete_push(server, deletion)
    interrupted.close()
    wait_for_slot(server, False)
    assert git(bare, "rev-parse", "refs/heads/keep") == oid

    # A complete request loses its grant while a single byte is outstanding.
    prior = checks(server)
    slow = incomplete_push(server, deletion[:-1])
    try:
        assert checks(server) == prior + 1
        before = child_usage(server)
        server.post("/revoke")
        slow.send(deletion[-1:])
        response = slow.getresponse()
        assert response.status == 401
        assert response.getheader("WWW-Authenticate") == 'Basic realm="Git"'
        response.read()
        assert checks(server) == prior + 2
        assert child_usage(server) == before
    finally:
        slow.close()
    assert git(bare, "rev-parse", "refs/heads/keep") == oid
    request(server, READ, (200,))


if __name__ == "__main__":
    for tls in (False, True):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            git(root, "init", "--bare", "--template=", "--initial-branch=main", "storage.git")
            with serve(sys.argv[1], root, tls) as server:
                exercise(root, server)
