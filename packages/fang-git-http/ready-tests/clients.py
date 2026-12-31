"""Loopback-only Git and HTTP clients shared by the readiness scenarios and paired runs."""

import http.client
from pathlib import Path
import random
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from integration import (BASE, FETCH, LIMIT, PUSH, READ, RECEIVE, UPLOAD, WRITE,
                         basic, checks, child_usage, connect, git, serve)


ENV = {
    "PATH": "/usr/bin:/bin", "LC_ALL": "C", "GIT_TERMINAL_PROMPT": "0",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "Fixture", "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
    "GIT_COMMITTER_NAME": "Fixture", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    "GIT_AUTHOR_DATE": "1700000000 +0000", "GIT_COMMITTER_DATE": "1700000000 +0000",
}
CONFIG = b"[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = true\n"
MIB = 1 << 20


def command(repo, *args, data=b""):
    return subprocess.check_output(["git", "-C", repo, *args], env=ENV, timeout=30, input=data)


def fixture(root):
    repo = root / "storage.git"
    command(root, "init", "--bare", "--template=", "--initial-branch=main", "--object-format=sha1", repo)
    (repo / "config").write_bytes(CONFIG)
    data = random.Random(768).randbytes(12 * MIB)
    blob = command(repo, "hash-object", "-w", "--stdin", data=data).strip()
    tree = command(repo, "mktree", "-z", data=b"100644 blob " + blob + b"\tpayload.bin\0").strip()
    tip = command(repo, "commit-tree", tree, "-m", "Fixed transfer").strip()
    command(repo, "update-ref", "refs/heads/main", tip)
    command(repo, "tag", "-a", "v1", "-m", "annotated", tip)
    assert (repo / "config").read_bytes() == CONFIG
    return repo, tip, blob


def certificate(root):
    cert, key = root / "localhost.pem", root / "localhost.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-addext", "basicConstraints=critical,CA:FALSE", "-out", cert, "-keyout", key],
                   check=True, timeout=15, stderr=subprocess.PIPE)
    return cert, key


def packet(line):
    return f"{len(line) + 4:04x}".encode("ascii") + line


def upload(tip):
    return packet(b"want " + tip + b" no-progress ofs-delta\n") + b"0000" + packet(b"done\n")


def response(server, path):
    with server.open(path) as reply:
        assert reply.status == 200, (path, reply.status)
        return reply.read()


def children(server):
    result = set()
    tasks = Path("/proc", str(server.process.pid), "task")
    for path in tasks.glob("*/children"):
        try:
            result.update(int(item) for item in path.read_text().split())
        except (FileNotFoundError, ProcessLookupError):
            continue
    return result


def eventually(predicate, description, timeout=6):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        if value := predicate():
            return value
        time.sleep(0.01)
    raise TimeoutError(description)


def call(server, path, status=200, role="reader", body=None, headers=None):
    fields = dict(headers or {})
    if role:
        fields["Authorization"] = basic(role)
    client = connect(server)
    try:
        client.request("GET" if body is None else "POST", path, body=body, headers=fields)
        reply = client.getresponse()
        assert reply.status == status, (path, reply.status, status)
        assert reply.getheader("Cache-Control") == "private, no-store", reply.getheaders()
        assert reply.getheader("WWW-Authenticate") == ('Basic realm="Git review"' if status == 401 else None)
        if status == 200:
            media = {READ: "git-upload-pack-advertisement", WRITE: "git-receive-pack-advertisement",
                     FETCH: "git-upload-pack-result", PUSH: "git-receive-pack-result"}
            assert reply.getheader("Content-Type") == "application/x-" + media[path]
        return reply.read()
    finally:
        client.close()


def small(server, path):
    with server.open(path) as reply:
        assert reply.status == 200 and len(reply.read(4097)) <= 4096


def interrupted(reply):
    assert reply.status == 200 and reply.chunked, (reply.status, reply.getheaders())
    try:
        reply.read()
    except http.client.IncompleteRead as exc:
        return exc.partial
    raise AssertionError("an incomplete Git stream sent a successful final chunk")
