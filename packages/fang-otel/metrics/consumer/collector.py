"""Hosted Linux fixture for a separately supplied OpenTelemetry Collector."""
import http.server
import json
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

ADDRESS = ("127.0.0.1", 14318)
CONFIG = Path(__file__).with_name("collector.yaml").resolve()
START = 1_700_000_000_000_000_000


def attributes(group):
    items = group["resource"]["attributes"]
    result = {item["key"]: item["value"]["stringValue"] for item in items}
    assert len(result) == len(items)
    return result


def inspect_output(directory, mode):
    metrics = json.loads((directory / "metrics.json").read_text())
    traces = json.loads((directory / "traces.json").read_text())
    resource, = metrics["resourceMetrics"]
    spans, = traces["resourceSpans"]
    assert attributes(resource) == {"service.name": "fixture", "service.version": "1.2"}
    assert attributes(spans) == {"service.name": "fixture"}
    scope, = resource["scopeMetrics"]
    trace_scope, = spans["scopeSpans"]
    assert scope["scope"]["name"] == trace_scope["scope"]["name"] == "fang-otel"
    span, = trace_scope["spans"]
    assert span["name"] == "synthetic" and int(span["startTimeUnixNano"]) == START
    counter, duration = scope["metrics"]
    assert (counter["name"], counter["unit"]) == ("fang.request.count", "{request}")
    assert (duration["name"], duration["unit"]) == ("fang.request.duration", "us")
    total = counter["sum"]
    histogram = duration["histogram"]
    assert total["isMonotonic"] is True
    delta = mode == "delta"
    assert total["aggregationTemporality"] == histogram["aggregationTemporality"] == (1 if delta else 2)
    assert len(total["dataPoints"]) == len(histogram["dataPoints"]) == 2
    for i, (number, point) in enumerate(zip(total["dataPoints"], histogram["dataPoints"])):
        start = START + (1_000_000_000 if i and delta else 0)
        end = START + (3_000_000_000 if i else 1_000_000_000)
        for sample in (number, point):
            assert not sample.get("attributes") and not sample.get("exemplars")
            assert int(sample["startTimeUnixNano"]) == start
            assert int(sample["timeUnixNano"]) == end
        buckets = [1, 0, 1, 0, 0]
        expected_sum = 11_001
        if i:
            buckets = [0, 0, 0, 0, 1] if delta else [1, 0, 1, 0, 1]
            expected_sum = 1_000_001 if delta else 1_011_002
        assert int(number["asInt"]) == int(point["count"]) == sum(buckets)
        assert [int(x) for x in point["bucketCounts"]] == buckets
        assert point["sum"] == expected_sum
        assert point["explicitBounds"] == [1000, 10000, 100000, 1000000]


def roundtrip(collector, consumer, mode):
    with tempfile.TemporaryDirectory() as work:
        process = subprocess.Popen([collector, "--config", str(CONFIG)], cwd=work,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("collector exited before readiness")
                try:
                    with socket.create_connection(ADDRESS, timeout=0.1):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("collector did not start")
            subprocess.run([consumer, mode], check=True, timeout=12)
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
        assert process.returncode == 0
        inspect_output(Path(work), mode)


class Malformed(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        assert self.path == "/v1/metrics"
        length = int(self.headers["Content-Length"])
        assert 0 < length <= 65_531
        self.rfile.read(length)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(bytes([10, 3]))

    def log_message(self, *args):
        pass


def main():
    if not __debug__:
        raise RuntimeError("fixture requires assertions")
    collector, consumer = (Path(arg).resolve() for arg in sys.argv[1:])
    version = subprocess.check_output([collector, "--version"], text=True, timeout=5)
    assert re.search(r"\botelcol-contrib version 0\.137\.0(?:\s|$)", version)
    subprocess.run([consumer, "down"], check=True, timeout=8)
    with http.server.HTTPServer(ADDRESS, Malformed) as server:
        server.timeout = 6
        worker = threading.Thread(target=server.handle_request)
        worker.start()
        try:
            subprocess.run([consumer, "malformed"], check=True, timeout=8)
        finally:
            worker.join(timeout=8)
    for mode in ("delta", "cumulative"):
        roundtrip(collector, consumer, mode)


if __name__ == "__main__":
    main()
