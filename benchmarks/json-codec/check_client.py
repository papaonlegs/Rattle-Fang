"""Exercise the actual JSON profile CLI and result contract against a loopback fixture."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import sys
import tempfile
import threading

sys.path.insert(0, str(Path(__file__).resolve().parent))
import measure


class ProfileHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_request(self, *args):
        pass

    def do_POST(self):
        if (self.path != "/record" or self.headers.get("Content-Type") != "application/json"
                or self.headers.get("Content-Length") != str(len(self.server.payload))
                or self.rfile.read(len(self.server.payload)) != self.server.payload):
            self.send_error(400)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.server.payload)))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(self.server.payload)


def check(client, directory):
    fixture, _, _ = measure.payload("record", 512, "printable")
    request = directory / "request"
    response = directory / "expected"
    request.write_bytes(fixture)
    with ThreadingHTTPServer(("127.0.0.1", 0), ProfileHandler) as server:
        server.payload = fixture
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            # Exercise the repeated connection and the partial final batch.
            total = 2 * (measure.BATCH + 1)
            for correct in (True, False):
                response.write_bytes(fixture if correct else fixture[:-1] + b"!")
                counts, metrics, _, _ = measure.phase(
                    client, server.server_port, "record", request, response, 2, total,
                    directory / ("good" if correct else "bad"), os.getpid(), os.environ.copy())
                if correct:
                    if not metrics or counts["successes"] != total or counts["connections"] != 4:
                        raise ValueError(f"native JSON profile rejected its fixture {counts}")
                elif (metrics or counts["successes"] or counts["errors"] != 2
                      or not counts["client_exit_code"]):
                    raise ValueError(f"native JSON profile accepted wrong response bytes {counts}")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(sys.argv[1]).resolve(), Path(tmp))
