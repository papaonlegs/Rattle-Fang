"""Hosted loopback peer, independent of the resilience policy implementation."""
import collections
import socketserver
import os
import subprocess
import sys
import threading
import time

counts = collections.Counter()
lock = threading.Lock()
errors = []


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            self.request.settimeout(10)
            mode = self.request.recv(1)
            with lock:
                counts[mode] += 1
            if mode == b"H":
                self.request.sendall(b"K")
            elif mode in (b"F", b"W"):
                # Request was received but no result is sent.
                return
            elif mode == b"T":
                # Hold the connection longer than the client's explicit read limit.
                time.sleep(0.3)
            elif mode in (b"B", b"S", b"P"):
                if self.request.recv(1) != b"G":
                    raise RuntimeError("permit handshake incomplete")
                self.request.sendall(b"K")
            else:
                raise RuntimeError(f"unexpected request: {mode!r}")
        except (OSError, RuntimeError) as exc:
            with lock:
                errors.append(repr(exc))


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = False
    block_on_close = True


def main():
    if len(sys.argv) != 2:
        raise SystemExit("usage: peer.py /path/to/consumer")
    with Server(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            env = dict(os.environ, FANG_RESILIENCE_ADDR=f"127.0.0.1:{server.server_address[1]}")
            result = subprocess.run([sys.argv[1]], env=env, timeout=30, check=False)
        finally:
            server.shutdown()
            thread.join(timeout=5)
        if result.returncode:
            raise SystemExit(result.returncode)
    expected = collections.Counter({b"F": 3, b"S": 1, b"P": 1, b"H": 1, b"T": 1, b"W": 1, b"B": 1})
    if counts != expected or errors:
        raise RuntimeError(f"wrong peer observations: {counts!r}; errors={errors!r}")
    print("actual loopback request counts verified:", dict(counts))


if __name__ == "__main__":
    main()
