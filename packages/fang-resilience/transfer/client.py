"""Exercise an injected pool across real loopback requests and child streams."""
from http.client import IncompleteRead
import importlib.util
from pathlib import Path
import sys
import time


def helper():
    path = Path(__file__).resolve().parents[2] / "fang-process-stream/tests/loopback.py"
    spec = importlib.util.spec_from_file_location("loopback", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


loopback = helper()


def cleanup(server):
    marker, pid = loopback.line(server.process, timeout=3).split()
    if marker != b"cleanup" or Path(f"/proc/{int(pid)}").exists():
        raise AssertionError("cleanup began before the child was reaped")


def reply(server, path, status, body, method="GET"):
    with server.open(path, method) as response:
        actual = response.read()
        if response.status != status or actual != body:
            raise AssertionError((path, response.status, actual[:80]))
        if method == "HEAD" and response.chunked:
            raise AssertionError("HEAD began a stream")


def expect_state(server, git=0, files=0, cleaning=0):
    expected = f"{git} {files} {cleaning}".encode()
    deadline = time.monotonic() + 2
    while True:
        with server.open("/state") as response:
            state = response.read()
            if response.status != 200:
                raise AssertionError(("state", response.status))
        if state == expected:
            return
        if time.monotonic() >= deadline:
            raise AssertionError(("wrong active counts", state, expected))
        time.sleep(0.005)


def interrupted(response):
    if response.status != 200 or not response.chunked:
        raise AssertionError("stream was never started")
    try:
        response.read()
    except IncompleteRead as exc:
        if exc.partial:
            raise AssertionError("sleeping child produced bytes") from exc
    else:
        raise AssertionError("interrupted stream incorrectly completed")


def progress(server, cleaning):
    # Active Git work blocks all three of its routes. None of the rejected
    # requests should create a child, spend file capacity or delay heartbeats.
    expect_state(server, git=1, cleaning=cleaning)
    for path in ("/archive", "/discovery", "/git"):
        reply(server, path, 503, b"")
    reply(server, "/health", 200, b"ok")
    reply(server, "/file", 200, b"abc")
    cleanup(server)
    expect_state(server, git=1, cleaning=cleaning)


def recover(server):
    expect_state(server)
    reply(server, "/archive", 200, b"abc")
    cleanup(server)
    expect_state(server)


def cases(server):
    expect_state(server)
    for mode, status, body in (("ok", 200, b"abc"), ("setup", 204, b""),
                               ("reject", 204, b""), ("abandon", 204, b""),
                               ("head", 200, b"")):
        reply(server, "/git?" + mode, status, body, "HEAD" if mode == "head" else "GET")
        cleanup(server)
        recover(server)

    with server.open("/git?timeout") as response:
        interrupted(response)
    cleanup(server)
    recover(server)

    with server.open("/git?cancel") as response:
        if response.status != 200 or not response.chunked:
            raise AssertionError("missing live producer")
        progress(server, cleaning=0)
        server.post("/cancel")
        cleanup(server)
        progress(server, cleaning=1)
        server.post("/release")
        interrupted(response)
    recover(server)

    with server.open("/git?disconnect", small_window=True) as response:
        if response.status != 200 or response.read(1) != b"y":
            raise AssertionError("stream did not produce the first byte")
        expect_state(server, git=1)
    # Closing before consuming the body must abort the child before its
    # 12-second deadline and the server's 4-second blocked write timeout.
    cleanup(server)
    progress(server, cleaning=1)
    server.post("/release")
    recover(server)


def main(binary):
    # The helper expects a working directory argument for its other fixtures.
    with loopback.serve(binary, Path.cwd(), False) as server:
        for _ in range(2):
            cases(server)
    print("Transfer admission and cleanup passed twice")


if __name__ == "__main__":
    main(sys.argv[1])
