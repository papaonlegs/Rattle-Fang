"""Pass through the pinned Atuin status command's two real GETs on loopback."""
import argparse
import contextlib
import hashlib
import http.client
import io
import json
from pathlib import Path
import select
import socket
import sqlite3
import subprocess
import tarfile
import tempfile
import uuid

ARCHIVE = "5cfb3fdd75cbc5ca17c3d709381d67fc2dcc83f34234c957264dad0a15d3cca6"
HOST = "127.0.0.1"
ME = b"/api/v0/me"
CAPS = b"/api/v0/capabilities"
LIMIT = 8192
VERSION = b"18.29.0"
CLACKS = b"GNU Terry Pratchett, Kris Nova"
SCHEMES = {"legacy": b"Token", "hub": b"Bearer"}
VALUES = {"legacy": b"ci-reference-missing", "hub": b"atapi_fixture_public"}


def need(condition, label):
    if not condition:
        raise ValueError(label)


def client_binary(archive, supplied, root):
    need(0 < archive.stat().st_size <= 64 * 1024**2, "wrong archive size")
    raw = archive.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == ARCHIVE, "wrong official client archive")
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as packed:
        members = [m for m in packed if Path(m.name).name == "atuin"]
        need(len(members) == 1 and members[0].isfile()
             and 0 < members[0].size <= 128 * 1024**2, "wrong client member")
        with packed.extractfile(members[0]) as stream:
            binary = stream.read()
    need(len(binary) == members[0].size and binary.startswith(b"\x7fELF\x02\x01"), "wrong ELF")
    if supplied:
        need(supplied.stat().st_size == len(binary) and supplied.read_bytes() == binary,
             "external client differs from the official asset")
        return supplied.resolve()
    # ATUIN_HOME is a directory in this same temporary root. Keep the
    # extracted executable separate, with the original CLI basename.
    tools = root / "bin"
    tools.mkdir(mode=0o700)
    target = tools / "atuin"
    target.write_bytes(binary)
    target.chmod(0o700)
    return target


def environment(root):
    for name in ("config", "home", "data", "atuin"):
        (root / name).mkdir(mode=0o700)
    # This never identifies an account. The stock client migrates the
    # disposable legacy marker on first open of its own private database.
    (root / "data/session").write_bytes(VALUES["legacy"])
    return dict(PATH="/usr/bin:/bin", HOME=str(root / "home"), ATUIN_HOME=str(root / "atuin"),
                ATUIN_CONFIG_DIR=str(root / "config"), XDG_CONFIG_HOME=str(root / "config"),
                XDG_DATA_HOME=str(root / "data"), LANG="C.UTF-8", LC_ALL="C.UTF-8",
                RUST_LOG="off", ATUIN_SESSION=str(uuid.uuid4()), TOKIO_WORKER_THREADS="2")


def configure(root, port, profile):
    def path(name):
        return json.dumps(str(root / name))

    (root / "config/config.toml").write_text(f"""auto_sync = false
update_check = false
sync_protocol = "{profile}"
sync_address = "http://127.0.0.1:{port}"
data_dir = {path("data")}
db_path = {path("data/history.db")}
record_store_path = {path("data/records.db")}
key_path = {path("data/key")}
[meta]
db_path = {path("data/meta.db")}
[sync]
mode = "full"
[daemon]
enabled = false
autostart = false
systemd_socket = false
sync_frequency = "0"
socket_path = {path("daemon.sock")}
pidfile_path = {path("daemon.pid")}
""", encoding="utf-8")


def hub_marker(root):
    # Only the database created by the previous stock CLI in this new
    # private directory. No profile path or marker is accepted as input.
    database = root / "data/meta.db"
    need(database.is_file() and not database.is_symlink(), "stock metadata was not created")
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as db:
        with db:
            db.execute("INSERT INTO meta(key,value,updated_at) VALUES ('hub_session',?,0)",
                       (VALUES["hub"].decode("ascii"),))


@contextlib.contextmanager
def process(args, root, env, control=False):
    with subprocess.Popen(args, cwd=root, env=env, stdin=subprocess.PIPE if control else subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()


def line(server):
    need(select.select([server.stdout], [], [], 5)[0], "fixture checkpoint timeout")
    return server.stdout.readline(128).strip()


def fields(lines):
    headers = {}
    for entry in lines:
        name, sep, value = entry.partition(b":")
        name = name.lower()
        need(sep and name and name not in headers, "duplicate or invalid field")
        headers[name] = value.strip()
    return headers


def packet(sock, request=False):
    data = bytearray()
    while True:
        chunk = sock.recv(LIMIT + 1 - len(data))
        if not chunk:
            break
        data.extend(chunk)
        need(len(data) <= LIMIT, "oversized exchange")
        if request and b"\r\n\r\n" in data:
            break
    head, sep, body = bytes(data).partition(b"\r\n\r\n")
    need(sep and (not request or not body), "incomplete or unexpected request data")
    first, *lines = head.split(b"\r\n")
    return bytes(data), first, fields(lines), body


def outcome(profile, case):
    if case == "stock":
        if profile == "legacy":
            return 403, {"reason": "session not found"}
        return 400, {"reason": "invalid authorization header encoding"}
    if case == "challenge":
        return 401, {"reason": "fixture challenge"}
    return 200, {"username": "fixture"}


def response(source, destination, profile, case):
    raw, status, headers, body = packet(source)
    if case == "caps":
        code, document = 200, {"version": "0000000000000001", "capabilities": {}}
    else:
        code, document = outcome(profile, case)
    need(status.startswith(f"HTTP/1.1 {code} ".encode()), "unexpected final status")
    need(headers.get(b"connection") == b"close" and b"transfer-encoding" not in headers
         and headers.get(b"content-length") == str(len(body)).encode(), "unexpected framing")
    need(headers.get(b"content-type") == b"application/json"
         and headers.get(b"atuin-version") == (None if case == "missing" else VERSION)
         and headers.get(b"x-clacks-overhead") == CLACKS, "wrong response metadata")
    need(headers.get(b"www-authenticate") == (SCHEMES[profile] if code == 401 else None)
         and b"retry-after" not in headers and b"set-cookie" not in headers, "wrong challenge")
    need(body == json.dumps(document, separators=(",", ":")).encode(), "wrong JSON document")
    destination.sendall(raw)
    destination.shutdown(socket.SHUT_WR)


def relay(listener, server, port, profile, case):
    expected = SCHEMES[profile] + b" " + VALUES[profile]
    observed = set()
    with contextlib.ExitStack() as stack:
        # The capability reader starts concurrently. Hold the me response
        # until both requests have arrived, in either observed order.
        for _ in range(2):
            downstream = stack.enter_context(listener.accept()[0])
            downstream.settimeout(5)
            raw, first, headers, _ = packet(downstream, request=True)
            method, path, version = first.split()
            need(method == b"GET" and version == b"HTTP/1.1" and path in (CAPS, ME)
                 and path not in observed, "unexpected stock client request")
            observed.add(path)
            need(headers.get(b"authorization") == expected, "wrong stock client profile")
            upstream = stack.enter_context(socket.create_connection((HOST, port), timeout=5))
            upstream.sendall(raw)
            if path == CAPS:
                response(upstream, downstream, profile, "caps")
            else:
                need(headers.get(b"atuin-version") == VERSION, "wrong client request version")
                need(line(server) == b"HELD", "completion owner not transferred")
                held = upstream, downstream
        need(observed == {CAPS, ME}, "missing stock request")
        # A separate ordinary route on the same single worker must progress.
        with contextlib.closing(http.client.HTTPConnection(HOST, port, timeout=3)) as peer:
            peer.request("GET", "/heartbeat")
            with peer.getresponse() as result:
                need(result.status == 200 and result.read(6) == b"alive", "heartbeat blocked")
        need(not select.select([held[0]], [], [], 0.02)[0], "premature response or closure")
        server.stdin.write({"ok": b"o", "missing": b"o", "stock": b"s", "challenge": b"c"}[case])
        response(*held, profile, case)


def exercise(fixture, client, root, env, profile, case):
    mode = "missing" if case == "missing" else "version"
    with socket.socket() as listener, process([fixture, profile, mode], root, env, True) as server:
        listener.bind((HOST, 0))
        listener.listen(2)
        listener.settimeout(6)
        configure(root, listener.getsockname()[1], profile)
        marker, port = line(server).split()
        need(marker == b"READY" and port.isdigit(), "fixture did not start")
        with process([client, "status"], root, env) as cli:
            relay(listener, server, int(port), profile, case)
            out, err = cli.communicate(timeout=6)
            need(not select.select([listener], [], [], 0)[0], "unexpected extra request")
            code, document = outcome(profile, case)
            if case == "ok":
                need(cli.returncode == 0 and VERSION in out, "status command failed")
            elif case == "missing":
                need(cli.returncode == 1 and b"did not respond like an Atuin sync server" in err,
                     "missing-version control failed")
            else:
                need(cli.returncode == 1 and str(code).encode() in err and document["reason"].encode() in err,
                     "client did not report the expected rejection")
        server.stdin.write(b"q")
        need(server.wait(timeout=5) == 0 and not server.stdout.read(1), "fixture shutdown failed")
    need(not any((root / name).exists() for name in ("daemon.sock", "daemon.pid")), "unexpected daemon")
    print(f"{profile} {case} HTTP {code} CLI {cli.returncode}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--client-archive", required=True, type=Path)
    parser.add_argument("--client", type=Path, help="existing executable identical to the archive member")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fang-atuin-") as directory:
        root = Path(directory).resolve()
        env = environment(root)
        client = client_binary(args.client_archive, args.client, root)
        version = subprocess.run([client, "-V"], cwd=root, env=env, capture_output=True,
                                 timeout=10, check=True)
        need(version.stdout.strip() == b"atuin 18.29.0", "version mismatch")
        for profile in ("legacy", "hub"):
            if profile == "hub":
                hub_marker(root)
            for case in ("ok", "stock", "challenge", "missing"):
                exercise(args.fixture.resolve(), client, root, env, profile, case)
    print("Atuin 18.29.0 completion transport oracle passed")


if __name__ == "__main__":
    main()
