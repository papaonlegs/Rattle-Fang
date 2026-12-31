"""Run synchronous wire controls on the HTTP/1 readiness drivers too."""
import io
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time

from integration import cases, interrupted, released
from loopback import line, serve


def cancel_before_reply(server, mode):
    peer = socket.create_connection(("127.0.0.1", server.port), timeout=5)
    if server.context:
        peer = server.context.wrap_socket(peer, server_hostname="127.0.0.1")
    with peer:
        peer.sendall(f"GET /download?{mode} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
        marker, pid = line(server.process).split()
        assert marker == b"waiting" and int(pid) > 0
        with server.open("/health") as health:
            assert health.status == 200 and health.read() == b"ok"
        server.post("/cancel")
        released(server, timeout=2)
        try:
            assert peer.recv(1) == b"", "a cancelled job committed a status"
        except ConnectionResetError:
            pass


def check(server, root):
    with server.open("/download?tar") as response:
        assert response.status == 200 and response.chunked
        assert response.getheader("Content-Type") == "application/x-tar"
        assert response.getheader("Cache-Control") == "private, no-store"
        with tarfile.open(fileobj=io.BytesIO(response.read()), mode="r:") as archive:
            assert archive.getnames() == ["producer.py"]
            assert archive.extractfile("producer.py").read() == (root / "producer.py").read_bytes()
    released(server)

    with server.open("/download?control") as response:
        assert response.status == 200 and response.read() == b"abc" and not response.chunked
    released(server)
    for name in ("overflow", "nonzero", "capture-timeout", "preflight-timeout", "reject", "oversized"):
        with server.open("/download?" + name) as response:
            assert response.status == 502 and response.read() == b"", name
        released(server)

    with server.open("/download?abandon") as response:
        assert interrupted(response) == b""
    released(server)
    for mode in ("preflight-cancel", "capture-cancel"):
        cancel_before_reply(server, mode)
    # While the only application worker is waiting on a silent child, the
    # same I/O owner must serve heartbeats and reject a second transfer.
    with server.open("/download?cancel") as response:
        start = time.monotonic()
        for _ in range(5):
            with server.open("/health") as health:
                assert health.status == 200 and health.read() == b"ok"
        with server.open("/download?empty") as busy:
            assert busy.status == 503
            busy.read()
        assert time.monotonic() - start < 2
        server.post("/cancel")
        assert interrupted(response) == b""
    released(server, timeout=2)

    # Stop while the producer is still blocked. EOF of the independent
    # control pipe stops the driver and must also terminate and reap the job.
    with server.open("/download?cancel") as response:
        assert response.status == 200 and response.chunked
        server.process.stdin.close()
        released(server, timeout=2)
        assert interrupted(response) == b""


def main(binary):
    for tls in (False, True):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shutil.copyfile(Path(__file__).with_name("producer.py"), root / "producer.py")

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, timeout=10,
                                               env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
                                                    "GIT_CONFIG_GLOBAL": "/dev/null"})

            git("init", "--quiet")
            git("add", "producer.py")
            git("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                "commit", "-qm", "fixture")
            archive = git("archive", "--format=tar", "HEAD")
            with serve(binary, root, tls, controlled=True) as server:
                cases(server, root, archive)
                assert not (root / "drained").exists(), "stalled peer drained 128 MiB of child output"
                check(server, root)
            print("Process output passed on", "TLS" if tls else "TCP", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
