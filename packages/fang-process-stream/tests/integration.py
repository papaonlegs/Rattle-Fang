"""Run both transports against the same finite producer cases."""

from http.client import IncompleteRead
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from loopback import line, serve


def released(server, timeout=7):
    marker, pid = line(server.process, timeout).split()
    assert marker == b"released"
    assert not Path(f"/proc/{int(pid)}").exists(), "child still live or unreaped"


def interrupted(response):
    assert response.status == 200 and response.chunked
    try:
        response.read()
    except IncompleteRead as exc:
        return exc.partial
    raise AssertionError("truncated stream ended with a final chunk")


def cases(server, root, archive):
    with server.open("/download?short") as data:
        assert data.status == 200 and data.chunked and data.read(1) == b"\0"
        (root / "continue").touch()
        assert data.read() == b"ab\xffc"
    released(server)
    for mode, expected in (("git", archive), ("empty", b"")):
        with server.open("/download?" + mode) as data:
            assert data.status == 200 and data.chunked and data.read() == expected
        released(server)
    with server.open("/download?silent", "HEAD") as data:
        assert data.status == 200 and not data.chunked and data.read() == b""
    released(server)
    for mode in ("partial", "early", "long", "silent", "wait"):
        with server.open("/download?" + mode) as data:
            body = interrupted(data)
            if mode == "long":
                assert b"ab".startswith(body)
            else:
                assert body == (b"abc" if mode in ("partial", "early") else b"")
        released(server)
    with server.open("/download?large") as data:
        assert data.read(1) == b"x"
    released(server, timeout=2)
    with server.open("/download?large", small_window=True) as data:
        with server.open("/health") as health:
            assert health.read() == b"ok"
        # Keep the connection open and do not read until the worker times out.
        released(server)
    with server.open("/download?cancel") as data:
        server.post("/cancel")
        assert interrupted(data) == b""
    released(server, timeout=2)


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
            with serve(binary, root, tls) as server:
                cases(server, root, archive)


if __name__ == "__main__":
    main(sys.argv[1])
