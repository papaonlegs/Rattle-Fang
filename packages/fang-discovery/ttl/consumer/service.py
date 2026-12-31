"""Independent loopback service for the hosted TTL consumer."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import sys
import threading


class Service(BaseHTTPRequestHandler):
    def do_POST(self):
        self.connection.settimeout(3)
        if (self.path != "/operation"
                or self.headers.get("Host") != f"localhost:{self.server.server_port}"
                or self.headers.get("Content-Length") != "1"
                or self.rfile.read(1) != b"x"):
            self.send_error(400)
            return
        self.server.writes += 1
        self.close_connection = True
        if self.server.writes == 1:
            self.send_response(204)
            self.end_headers()
        # The second operation has an ambiguous result at the client.

    def log_message(self, *args):
        pass


def main():
    consumer = Path(sys.argv[1]).resolve()
    with HTTPServer(("127.0.0.1", 0), Service) as server:
        server.writes = 0
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            subprocess.run([consumer, str(server.server_port)], timeout=12, check=True)
        finally:
            server.shutdown()
            worker.join()
        if server.writes != 2:
            raise RuntimeError("expected exactly two operations without replay")


if __name__ == "__main__":
    main()
