"""Disposable Linux HTTP/1.1 fixture with an authenticated TLS mode."""

import contextlib
import http.client
import select
import socket
import ssl
import subprocess


def line(server, timeout=7):
    assert select.select([server.stdout], [], [], timeout)[0], "fixture timeout"
    data = server.stdout.readline()
    assert data, f"fixture exited with status {server.poll()}"
    return data.strip()


class Endpoint:
    def __init__(self, process, cert):
        self.process = process
        self.port = int(line(process))
        self.cert = cert
        self.context = ssl.create_default_context(cafile=str(cert)) if cert else None
        self.url = f"{'https' if cert else 'http'}://127.0.0.1:{self.port}"

    def open(self, path, method="GET", small_window=False):
        if self.cert:
            connection = http.client.HTTPSConnection("127.0.0.1", self.port, timeout=8, context=self.context)
        else:
            connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=8)
        connection.connect()
        if small_window:
            connection.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
        connection.request(method, path, headers={"Connection": "close"})
        return connection.getresponse()

    def post(self, path):
        with self.open(path, "POST") as response:
            assert response.status == 204 and response.read() == b""


@contextlib.contextmanager
def serve(binary, root, tls, *, controlled=False):
    cert = None
    args = [binary, root]
    if tls:
        cert, key = root / "localhost.pem", root / "localhost.key"
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                        "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
                        "-addext", "basicConstraints=critical,CA:FALSE", "-out", cert, "-keyout", key],
                       check=True, timeout=15, stderr=subprocess.PIPE)
        args.extend([cert, key])
    with subprocess.Popen(args, stdout=subprocess.PIPE, bufsize=0,
                          stdin=subprocess.PIPE if controlled else None) as process:
        try:
            endpoint = Endpoint(process, cert)
            yield endpoint
            if controlled:
                if not process.stdin.closed:
                    process.stdin.close()
            else:
                endpoint.post("/stop")
            assert process.wait(timeout=8) == 0
            assert process.stdout.read() == b""
        finally:
            if process.poll() is None:
                if controlled:
                    process.stdin.close()
                    try:
                        process.wait(timeout=12)
                    except subprocess.TimeoutExpired:
                        process.kill()
                else:
                    process.kill()
