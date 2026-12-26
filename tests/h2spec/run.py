"""Run the pinned untouched h2spec suite against a separate Fang loopback server."""

import argparse
import collections
import html
import json
import os
import re
from pathlib import Path
import select
import socket
import struct
import subprocess
import time
import xml.etree.ElementTree as ET


def ready(process):
    line = bytearray()
    end = time.monotonic() + 10
    while True:
        left = end - time.monotonic()
        if left <= 0 or not select.select([process.stdout], [], [], left)[0]:
            raise RuntimeError("fixture readiness timeout")
        byte = os.read(process.stdout.fileno(), 1)
        if not byte or len(line) > 128:
            raise RuntimeError(f"invalid fixture readiness: {line!r}")
        if byte == b"\n":
            break
        line += byte
    words = bytes(line).split()
    if len(words) != 2 or words[0] != b"READY" or not words[1].isdigit():
        raise RuntimeError(f"invalid fixture readiness: {line!r}")
    port = int(words[1])
    if not 0 < port <= 65535:
        raise RuntimeError("invalid fixture port")
    return port


def execute(args, mode, root):
    report = root / f"{mode}.xml"
    log = root / f"{mode}.log"
    result = {"mode": mode, "exit_code": None, "fixture_exit": None, "error": None}
    with (root / f"{mode}-fixture.stderr").open("wb") as error, log.open("wb") as output:
        with subprocess.Popen([args.fixture], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=error, bufsize=0) as process:
            try:
                port = ready(process)
                command = [args.h2spec, "--host", "127.0.0.1", "--port", str(port),
                           "--path", "/", "--timeout", "2", "--junit-report", str(report)]
                if mode == "strict":
                    command.append("--strict")
                # No selected sections, no TLS, no patches or exclusions.
                run = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                     timeout=420, check=False)
                result["exit_code"] = run.returncode
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                result["error"] = str(exc)
            finally:
                if process.poll() is None:
                    try:
                        process.stdin.write(b"\n")
                        process.stdin.flush()
                        process.wait(timeout=10)
                    except (OSError, subprocess.TimeoutExpired):
                        process.kill()
                        process.wait(timeout=5)
                result["fixture_exit"] = process.returncode
    return result, report


def ledger(report, inventory, mode):
    expected = {(case["suite"], case["description"]): case for case in inventory
                if mode == "strict" or not case["strict"]}
    if len(expected) != (147 if mode == "strict" else 146):
        raise ValueError("unexpected pinned inventory cardinality")
    root = ET.parse(report).getroot()
    if root.tag != "testsuites":
        raise ValueError("invalid h2spec report root")
    records = []
    observed = set()
    for suite in root.findall("testsuite"):
        cases = suite.findall("testcase")
        counters = collections.Counter()
        for case in cases:
            key = (case.get("package"), case.get("classname"))
            if key not in expected or key in observed or key[0] != suite.get("package"):
                raise ValueError(f"unexpected or duplicate case: {key!r}")
            observed.add(key)
            outcome_tags = [tag for tag in ("failure", "error", "skipped")
                            if case.find(tag) is not None]
            if len(outcome_tags) > 1:
                raise ValueError(f"multiple outcomes: {key!r}")
            tag = outcome_tags[0] if outcome_tags else "passed"
            counters[tag] += 1
            detail = "" if tag == "passed" else "".join(case.find(tag).itertext())
            records.append({**expected[key], "outcome": tag, "detail": detail,
                            "duration_s": case.get("time")})
        if (len(cases) != int(suite.get("tests")) or
                counters["failure"] != int(suite.get("failures")) or
                counters["error"] != int(suite.get("errors")) or
                counters["skipped"] != int(suite.get("skipped"))):
            raise ValueError(f"invalid JUnit totals for {suite.get('package')}")
    if observed != set(expected):
        raise ValueError(f"missing cases: {sorted(set(expected) - observed)!r}")
    return sorted(records, key=lambda case: case["id"])


def unreadable(report, inventory, error):
    """Name the cases whose text makes a report unreadable, for the log. h2spec copies frame bytes into its XML
    unescaped: control characters, which XML doesn't allow, or markup, which the parser's error points to. The report
    stays as h2spec wrote it, and it fails."""
    known = {(case["suite"], case["description"]): case["id"] for case in inventory}
    lines = report.read_bytes().split(b"\n")
    bad = {number for number, line in enumerate(lines) if re.search(rb"[\0-\x08\x0b\x0c\x0e-\x1f]", line)}
    bad.add(error.position[0] - 1)
    found, start, name = [], 0, None
    for number, line in enumerate(lines):
        opened = re.search(rb'<testcase package="([^"]*)" classname="([^"]*)"', line)
        if opened:
            start, name = number, known.get(tuple(html.unescape(text.decode(errors="replace")) for text in opened.groups()))
        if name is not None and b"</testcase>" in line:
            if any(start <= wrong <= number for wrong in bad):
                found.append({"case": name, "line": start + 1, "text": ascii(b"\n".join(lines[start:number + 1])[:2000])})
            name = None
    if not found:
        line = error.position[0]
        found.append({"case": None, "line": line, "text": ascii(b"".join(lines[line - 1:line])[:2000])})
    return found


# Independent RFC 9113 controls, no HTTP/2/HPACK client dependency.
# RFC 7541 Appendix A indices: :method GET=2, :scheme http=6, :path /=4,
# :authority=1. A literal incrementally indexed :path creates dynamic index 62.
PREFACE = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
BASE = b"\x82\x86\x01\x09localhost"
ROOT = BASE + b"\x84"
WITNESS = BASE + b"\x04\x08/witness"
INDEXED_WITNESS = BASE + b"\x44\x08/witness"
DYNAMIC_WITNESS = BASE + b"\xbe"


def frame(kind, flags, stream, payload=b""):
    return len(payload).to_bytes(3, "big") + bytes((kind, flags)) + struct.pack(">I", stream) + payload


class Peer:
    def __init__(self, sock, trace):
        self.sock, self.trace = sock, trace
        self.end = time.monotonic() + 8

    def send(self, *frames):
        self.sock.sendall(b"".join(frames))

    def read(self, n, terminal=False):
        data = bytearray()
        while len(data) < n:
            left = self.end - time.monotonic()
            if left <= 0:
                raise RuntimeError("raw peer deadline")
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(n - len(data))
            except ConnectionResetError:
                if terminal and not data:
                    self.trace.append({"terminal": "ECONNRESET"})
                    return None
                raise
            if not chunk:
                if terminal and not data:
                    self.trace.append({"terminal": "EOF"})
                    return None
                raise RuntimeError("unexpected/truncated EOF")
            data.extend(chunk)
        return bytes(data)

    def recv(self, terminal=False):
        head = self.read(9, terminal)
        if head is None:
            return None
        size = int.from_bytes(head[:3], "big")
        assert size <= 16384, size
        kind, flags, stream = head[3], head[4], int.from_bytes(head[5:], "big") & 0x7fffffff
        payload = self.read(size)
        event = {"kind": kind, "flags": flags, "stream": stream, "size": size}
        if kind in (3, 7, 8):
            event["control"] = payload.hex()
        self.trace.append(event)
        return kind, flags, stream, payload

    def handshake(self):
        self.send(PREFACE, frame(4, 0, 0))
        got_settings = got_ack = False
        for _ in range(10):
            kind, flags, stream, payload = self.recv()
            assert kind == 4 and stream == 0, (kind, flags, stream)
            if flags & 1:
                assert not payload and not got_ack
                got_ack = True
            else:
                assert not got_settings
                got_settings = True
                self.send(frame(4, 1, 0))
            if got_settings and got_ack:
                return
        raise RuntimeError("missing SETTINGS exchange")

    def barrier(self, closed=None, credit=None):
        self.send(frame(6, 0, 0, b"witness!"))
        increments = 0
        for _ in range(30):
            kind, flags, stream, payload = self.recv()
            assert kind != 7 and (closed is None or stream != closed), (kind, stream)
            if kind == 8:
                assert stream == 0 and len(payload) == 4
                increments += int.from_bytes(payload, "big")
            elif kind == 6:
                assert flags == 1 and stream == 0 and payload == b"witness!"
                assert credit is None or increments == credit, (increments, credit)
                self.trace.append({"connection_credit": increments, "expected": credit, "closed_stream": closed})
                return
            else:
                raise RuntimeError(f"unexpected frame before barrier: {kind}/{stream}")
        raise RuntimeError("missing PING ack")

    def response(self, stream, body):
        got_headers = False
        result = bytearray()
        for _ in range(30):
            kind, flags, sid, payload = self.recv()
            assert sid == stream and kind in (0, 1, 9), (kind, sid)
            if kind == 1:
                assert not got_headers
                got_headers = True
            if kind == 0:
                assert got_headers
                result.extend(payload)
            if kind in (0, 1) and flags & 1:
                assert got_headers and bytes(result) == body, (len(result), len(body), result[:30])
                event = {"response_stream": stream, "body_bytes": len(result)}
                if body in (b"1", b"2"):
                    event["dispatch_count"] = int(result)
                self.trace.append(event)
                return
        raise RuntimeError("missing response completion")

    def goaway_close(self, code, optional=False):
        got_goaway = False
        for _ in range(10):
            event = self.recv(terminal=True)
            if event is None:
                assert got_goaway or optional, "connection ended without expected GOAWAY"
                return
            kind, flags, stream, payload = event
            assert kind == 7 and stream == 0 and len(payload) >= 8 and not got_goaway, event
            assert int.from_bytes(payload[4:8], "big") == code, event
            got_goaway = True
        raise RuntimeError("connection did not close")

    def error(self, stream, code):
        for _ in range(20):
            kind, flags, sid, payload = self.recv()
            if kind == 8:
                continue
            if kind == 3:
                assert sid == stream and payload == struct.pack(">I", code), (kind, sid, payload)
                return
            if kind == 7:
                assert sid == 0 and int.from_bytes(payload[4:8], "big") == code, (kind, sid, payload)
                # Connection error is permitted in place of stream error (§5.4.1).
                assert self.recv(terminal=True) is None
                return
            # The active half-closed stream may have response HEADERS/DATA
            # queued before the bad frame reaches the owner.
            assert sid == stream and kind in (0, 1, 9), (kind, sid)
        raise RuntimeError("required error not received")


def modern_case(peer, case):
    if case == "http2/3.5/2":
        peer.send(b"INVALID CONNECTION PREFACE\r\n\r\n")
        peer.goaway_close(1, optional=True)
        return
    peer.handshake()
    if case == "http2/5.4.1/1":
        peer.send(frame(6, 0, 3, b"\0" * 8))
        peer.goaway_close(1)
        return
    if case in ("http2/5.1/8", "http2/5.1/9", "http2/5.1/11", "http2/5.1/12"):
        reset = case.endswith(("/8", "/9"))
        headers = case.endswith(("/9", "/12"))
        if reset:
            peer.send(frame(1, 4, 1, WITNESS), frame(3, 0, 1, struct.pack(">I", 8)))
            peer.barrier(closed=1)
        else:
            peer.send(frame(1, 5, 1, ROOT))
            peer.response(1, b"x" * 32768)
        if headers:
            # A closed stream must not dispatch the late request, but HPACK
            # must consume the entire split block, including dynamic insertion.
            peer.send(frame(1, 1, 1, INDEXED_WITNESS[:-3]), frame(9, 4, 1, INDEXED_WITNESS[-3:]))
            peer.barrier(closed=1, credit=0)
            peer.send(frame(1, 5, 3, DYNAMIC_WITNESS))
        else:
            pad = b"\x05abc" + b"\0" * 5
            peer.send(frame(0, 9, 1, pad))
            peer.barrier(closed=1, credit=len(pad))
            peer.send(frame(1, 5, 3, WITNESS))
        peer.response(3, b"1")
        peer.send(frame(1, 5, 5, WITNESS))
        peer.response(5, b"2")
        return
    if case == "http2/5.3.1/1":
        peer.send(frame(1, 0x25, 1, struct.pack(">IB", 1, 255) + WITNESS))
        peer.response(1, b"1")
        return
    if case == "http2/5.3.1/2":
        peer.send(frame(2, 0, 1, struct.pack(">IB", 1, 255)))
        peer.barrier()
        peer.send(frame(1, 5, 1, WITNESS))
        peer.response(1, b"1")
        return
    if case == "control/idle-data":
        peer.send(frame(0, 1, 1, b"x"))
        peer.goaway_close(1)
        return
    if case == "control/half-closed-data":
        # Set the peer stream send window to zero, keeping response stream
        # active and half-closed(remote) until the invalid extra DATA arrives.
        peer.send(frame(4, 0, 0, struct.pack(">HI", 4, 0)))
        assert peer.recv() == (4, 1, 0, b"")
        peer.send(frame(1, 5, 1, ROOT), frame(0, 1, 1, b"x"))
        peer.error(1, 5)
        return
    if case == "control/priority-zero":
        peer.send(frame(2, 0, 0, b"\0" * 5))
        peer.goaway_close(1)
        return
    if case == "control/priority-length":
        peer.send(frame(1, 4, 1, ROOT), frame(2, 0, 1, b"\0" * 4))
        peer.error(1, 6)
        return
    raise RuntimeError(f"unknown modern case: {case}")


MODERN_CASES = (
    "http2/3.5/2", "http2/5.1/8", "http2/5.1/9", "http2/5.1/11", "http2/5.1/12",
    "http2/5.3.1/1", "http2/5.3.1/2", "http2/5.4.1/1", "control/idle-data",
    "control/half-closed-data", "control/priority-zero", "control/priority-length",
)


def run_modern(args, root):
    results = []
    for case in MODERN_CASES:
        result = {"id": case, "outcome": "failed", "trace": []}
        with (root / ("modern-" + case.replace("/", "-") + ".stderr")).open("wb") as error:
            with subprocess.Popen([args.fixture], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=error, bufsize=0) as process:
                try:
                    port = ready(process)
                    with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
                        modern_case(Peer(conn, result["trace"]), case)
                    result["outcome"] = "passed"
                except (OSError, RuntimeError, AssertionError) as exc:
                    result["error"] = repr(exc)
                finally:
                    if process.poll() is None:
                        try:
                            process.stdin.write(b"\n")
                            process.stdin.flush()
                            process.wait(timeout=10)
                        except (OSError, subprocess.TimeoutExpired):
                            process.kill()
                            process.wait(timeout=5)
                    result["fixture_exit"] = process.returncode
                    if process.returncode != 0:
                        result["outcome"] = "failed"
        results.append(result)
        print("modern", case, result["outcome"], result.get("error", ""), flush=True)
    (root / "modern.json").write_text(json.dumps(results, indent=2) + "\n")
    return results


# Exact, observed upstream diagnostics: ports are the only variable bytes.
# Preserve original JUnit error and requirement. These are not h2spec passes.
TCP_RESET = r"Error: read tcp 127\.0\.0\.1:[0-9]+->127\.0\.0\.1:[0-9]+: read: connection reset by peer"
HISTORICAL = {
    "http2/3.5/2": ("verifier_tcp_reset", re.escape("GOAWAY Frame (Error Code: PROTOCOL_ERROR)\nConnection closed\n") + TCP_RESET),
    "http2/5.1/8": ("obsolete_closed_stream_rule", re.escape("GOAWAY Frame (Error Code: STREAM_CLOSED)\nRST_STREAM Frame (Error Code: STREAM_CLOSED)\nConnection closed\nWINDOW_UPDATE Frame (length:4, flags:0x00, stream_id:0)")),
    "http2/5.1/9": ("obsolete_closed_stream_rule", re.escape("GOAWAY Frame (Error Code: STREAM_CLOSED)\nRST_STREAM Frame (Error Code: STREAM_CLOSED)\nConnection closed\nTimeout")),
    "http2/5.1/11": ("obsolete_closed_stream_rule", re.escape("GOAWAY Frame (Error Code: STREAM_CLOSED)\nRST_STREAM Frame (Error Code: STREAM_CLOSED)\nConnection closed\nWINDOW_UPDATE Frame (length:4, flags:0x00, stream_id:0)")),
    "http2/5.1/12": ("obsolete_closed_stream_rule", re.escape("GOAWAY Frame (Error Code: STREAM_CLOSED)\nConnection closed\nTimeout")),
    "http2/5.3.1/1": ("obsolete_priority_semantics", re.escape("GOAWAY Frame (Error Code: PROTOCOL_ERROR)\nRST_STREAM Frame (Error Code: PROTOCOL_ERROR)\nConnection closed\nDATA Frame (length:16384, flags:0x01, stream_id:1)")),
    "http2/5.3.1/2": ("obsolete_priority_semantics", re.escape("GOAWAY Frame (Error Code: PROTOCOL_ERROR)\nRST_STREAM Frame (Error Code: PROTOCOL_ERROR)\nConnection closed\nTimeout")),
    "http2/5.4.1/1": ("verifier_tcp_reset", "Connection closed\n" + TCP_RESET),
}


def classify(record, verified):
    if record["outcome"] == "passed":
        return "historical_pass"
    known = HISTORICAL.get(record["id"])
    if (known is not None and record["outcome"] == "error" and
            re.fullmatch(known[1], record["detail"]) and record["id"] in verified):
        record["modern_control"] = record["id"]
        return known[0]
    return "blocking"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--h2spec", required=True)
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    root = Path(args.output).resolve()
    root.mkdir(parents=True, exist_ok=True)
    inventory = json.loads(Path(__file__).with_name("cases.json").read_text())
    all_results = []
    success = True
    for mode in ("default", "strict"):
        result, report = execute(args, mode, root)
        try:
            records = ledger(report, inventory, mode)
            result["cases"] = records
            result["counts"] = dict(collections.Counter(case["outcome"] for case in records))
            print(mode, json.dumps(result["counts"], sort_keys=True), flush=True)
            for case in records:
                if case["outcome"] != "passed":
                    print(f"{mode} {case['id']} {case['outcome']}: {case['description']}", flush=True)
            historical_errors = sum(case["outcome"] != "passed" for case in records)
            success &= result["exit_code"] == (1 if historical_errors else 0)
        except (OSError, ET.ParseError, TypeError, ValueError) as exc:
            result["report_error"] = str(exc)
            print(f"{mode} incomplete report: {exc}", flush=True)
            if isinstance(exc, ET.ParseError):
                result["unreadable"] = unreadable(report, inventory, exc)
                for place in result["unreadable"]:
                    print(f"{mode} unreadable: {place['case'] or 'no known case'} at line {place['line']}: {place['text']}", flush=True)
            success = False
        success &= result["fixture_exit"] == 0 and result["error"] is None
        all_results.append(result)
    (root / "ledger.json").write_text(json.dumps(all_results, indent=2, ensure_ascii=False) + "\n")
    modern = run_modern(args, root)
    verified = {case["id"] for case in modern if case["outcome"] == "passed"}
    success &= verified == set(MODERN_CASES)
    for result in all_results:
        if "cases" not in result:
            continue
        records = result["cases"]
        for case in records:
            if case["outcome"] != "passed":
                # Guard the exception policy against accidental relaxation.
                assert classify(dict(case), set()) == "blocking"
                assert classify({**case, "outcome": "skipped"}, verified) == "blocking"
                assert classify({**case, "detail": case["detail"] + "?"}, verified) == "blocking"
                assert classify({**case, "id": "unknown/0/0"}, verified) == "blocking"
            case["gate_disposition"] = classify(case, verified)
        result["gate_counts"] = dict(collections.Counter(case["gate_disposition"] for case in records))
        print(result["mode"], "targeted gate", json.dumps(result["gate_counts"], sort_keys=True), flush=True)
        success &= all(case["gate_disposition"] != "blocking" for case in records)
    (root / "ledger.json").write_text(json.dumps(all_results, indent=2, ensure_ascii=False) + "\n")
    if not success:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
