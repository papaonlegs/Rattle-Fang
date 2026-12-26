#!/usr/bin/env python3
"""Independent stdlib HTTP/2 wire client for the bounded prior-knowledge pilot.

Only the exercised RFC frame and literal/static-name HPACK subset is asserted.
This is not a full HTTP/2 conformance suite. Curl support is probed separately.
"""
import json
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PREFACE = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n"
DATA, HEADERS, RST, SETTINGS, PING, GOAWAY, WINDOW, CONT = 0, 1, 3, 4, 6, 7, 8, 9
END, END_HEADERS, ACK = 1, 4, 1
STATUS_NAME = 8
CONTENT_LENGTH_NAME = 28


def frame(kind, flags, stream, payload=b""):
    assert 0 <= stream <= 0x7fffffff and len(payload) <= 0xffffff
    return len(payload).to_bytes(3, "big") + bytes((kind, flags)) + struct.pack("!I", stream) + payload


def setting(identifier, value):
    return struct.pack("!HI", identifier, value)


def integer(value, prefix, flags=0):
    limit = (1 << prefix) - 1
    if value < limit:
        return bytes((flags | value,))
    out = bytearray((flags | limit,))
    value -= limit
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def literal(name_index, value, name=b""):
    out = integer(name_index, 4)
    if not name_index:
        out += integer(len(name), 7) + name
    return out + integer(len(value), 7) + value


def request(path, method=b"GET", length=None, expect=False):
    block = bytes((0x82 if method == b"GET" else 0x83 if method == b"POST" else 0x02, 0x86))
    if method not in (b"GET", b"POST"):
        block = literal(2, method) + b"\x86"
    block += literal(4, path) + literal(1, b"localhost")
    if length is not None:
        block += literal(CONTENT_LENGTH_NAME, str(length).encode())
    if expect:
        block += literal(0, b"100-continue", b"expect")
    return block


def exact(sock, length):
    result = bytearray()
    while len(result) < length:
        data = sock.recv(length - len(result))
        if not data:
            raise EOFError("unexpected connection EOF")
        result.extend(data)
    return bytes(result)


def receive(sock):
    header = exact(sock, 9)
    length = int.from_bytes(header[:3], "big")
    kind, flags = header[3], header[4]
    stream = struct.unpack("!I", header[5:])[0] & 0x7fffffff
    assert length <= 16384, ("oversize peer frame", length)
    return kind, flags, stream, exact(sock, length)


def send(sock, *args):
    sock.sendall(frame(*args))


def connect(port, initial_window=None, table_zero=False):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    settings = b""
    if initial_window is not None:
        settings += setting(4, initial_window)
    if table_zero:
        settings += setting(1, 0)
    sock.sendall(PREFACE + frame(SETTINGS, 0, 0, settings))
    saw_settings = saw_ack = False
    for _ in range(4):
        k, f, sid, data = receive(sock)
        assert k == SETTINGS and sid == 0
        if f & ACK:
            assert not data and not saw_ack
            saw_ack = True
        else:
            assert not saw_settings
            saw_settings = True
            send(sock, SETTINGS, ACK, 0)
        if saw_settings and saw_ack:
            return sock
    raise AssertionError("incomplete settings handshake")


def read_int(data, pos, prefix):
    mask = (1 << prefix) - 1
    value = data[pos] & mask
    pos += 1
    if value < mask:
        return value, pos
    shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value += (byte & 127) << shift
        if not byte & 128:
            return value, pos
        shift += 7
        assert shift <= 28


def read_string(data, pos):
    assert not data[pos] & 128, "fixture only decodes literal raw HPACK strings"
    length, pos = read_int(data, pos, 7)
    assert pos + length <= len(data)
    return data[pos:pos + length], pos + length


def response_status(block, table_zero=False, expect_no_length=False):
    # RFC 7541 literal/static-name decoding independent of the Fang encoder.
    pos, status = 0, None
    if table_zero:
        assert block and block[0] == 0x20, "peer table size update missing"
    while pos < len(block):
        first = block[pos]
        if first & 0x80:
            index, pos = read_int(block, pos, 7)
            if expect_no_length:
                assert index != CONTENT_LENGTH_NAME, "unexpected Content-Length"
            if 8 <= index <= 14:
                status = (b"200", b"204", b"206", b"304", b"400", b"404", b"500")[index - 8]
        elif first & 0xe0 == 0x20:
            value, pos = read_int(block, pos, 5)
            assert value == 0
        else:
            prefix = 6 if first & 0x40 else 4
            index, pos = read_int(block, pos, prefix)
            if index == 0:
                name, pos = read_string(block, pos)
            else:
                name = b":status" if index == STATUS_NAME else b"content-length" if index == CONTENT_LENGTH_NAME else b"other"
            if expect_no_length:
                assert name != b"content-length", "unexpected Content-Length"
            value, pos = read_string(block, pos)
            if name == b":status":
                status = value
    assert status is not None, "missing response :status"
    return status


def collect(sock, streams, table_zero=False):
    """Read bounded response frames, separating connection, streams and bodies."""
    result = {sid: {"status": None, "body": bytearray(), "end": False, "block": bytearray()} for sid in streams}
    for _ in range(200):
        k, f, sid, payload = receive(sock)
        if k == WINDOW:
            continue
        if k == PING and f & ACK:
            continue
        assert sid in result, (k, sid)
        obj = result[sid]
        if k in (HEADERS, CONT):
            obj["block"].extend(payload)
            if f & END_HEADERS:
                obj["status"] = response_status(bytes(obj["block"]), table_zero)
            if f & END:
                obj["end"] = True
        elif k == DATA:
            obj["body"].extend(payload)
            if f & END:
                obj["end"] = True
        else:
            raise AssertionError((k, f, sid, payload))
        if all(o["end"] for o in result.values()):
            return result
    raise AssertionError("unbounded frame sequence")


def health(port):
    with connect(port, table_zero=True) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/health"))
        obj = collect(sock, [1], True)[1]
        assert obj["status"] == b"200" and obj["body"] == b"ok"
        send(sock, HEADERS, END | END_HEADERS, 3, request(b"/health"))
        obj = collect(sock, [3], True)[3]
        assert obj["status"] == b"200" and obj["body"] == b"ok"


def padded_echo(port):
    with connect(port) as sock:
        send(sock, HEADERS, END_HEADERS, 1, request(b"/echo", b"POST", 3))
        send(sock, DATA, END | 8, 1, b"\x02abc\0\0")
        obj = collect(sock, [1])[1]
        assert obj["status"] == b"200" and obj["body"] == b"abc"


def slow_stream(port):
    with connect(port, initial_window=0) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/large"))
        send(sock, HEADERS, END | END_HEADERS, 3, request(b"/health"))
        statuses = {}
        for _ in range(8):
            k, f, sid, payload = receive(sock)
            assert k != DATA, "zero stream window emitted DATA"
            if k == HEADERS:
                assert f & END_HEADERS
                statuses[sid] = response_status(payload)
            if set(statuses) == {1, 3}:
                break
        assert statuses == {1: b"200", 3: b"200"}
        send(sock, WINDOW, 0, 3, struct.pack("!I", 2))
        k, f, sid, payload = receive(sock)
        assert (k, f, sid, payload) == (DATA, END, 3, b"ok")
        send(sock, WINDOW, 0, 1, struct.pack("!I", 32768))
        body = bytearray()
        for _ in range(4):
            k, f, sid, payload = receive(sock)
            assert k == DATA and sid == 1
            body.extend(payload)
            if f & END:
                break
        assert body == b"x" * 32768


def invalid_length_isolated(port):
    with connect(port) as sock:
        send(sock, HEADERS, END_HEADERS, 1, request(b"/echo", b"POST", 3))
        send(sock, DATA, END, 1, b"x")
        send(sock, HEADERS, END | END_HEADERS, 3, request(b"/health"))
        reset = False
        header = None
        body = bytearray()
        for _ in range(16):
            k, f, sid, payload = receive(sock)
            if k == WINDOW:
                continue
            if k == RST:
                assert sid == 1 and struct.unpack("!I", payload)[0] == 1
                reset = True
            elif k == HEADERS:
                assert sid == 3
                header = response_status(payload)
            elif k == DATA:
                assert sid == 3
                body.extend(payload)
            else:
                raise AssertionError((k, sid))
            if reset and header and body == b"ok":
                return
        raise AssertionError("malformed length affected a valid stream")


def expect(port):
    with connect(port) as sock:
        send(sock, HEADERS, END_HEADERS, 1, request(b"/echo", b"POST", 65536, expect=True))
        k, f, sid, payload = receive(sock)
        assert (k, sid) == (HEADERS, 1) and f & END
        assert response_status(payload) == b"417"
        k, _, sid, payload = receive(sock)
        assert (k, sid, payload) == (RST, 1, b"\0\0\0\0")


def goaway(sock, code):
    for _ in range(64):
        k, _, sid, data = receive(sock)
        if k == GOAWAY:
            assert sid == 0 and struct.unpack("!I", data[4:8])[0] == code
            return
    raise AssertionError("missing GOAWAY")


def malformed_sequence(port):
    with connect(port) as sock:
        send(sock, HEADERS, 0, 1, b"\x82")
        send(sock, PING, 0, 0, b"12345678")
        goaway(sock, 1)


def continuation_flood(port):
    with connect(port) as sock:
        send(sock, HEADERS, 0, 1, b"")
        sock.sendall(frame(CONT, 0, 1) * 9)
        goaway(sock, 11)


def reset_flood(port):
    with connect(port) as sock:
        send(sock, HEADERS, END_HEADERS, 1, request(b"/echo", b"POST", 3))
        sock.sendall(frame(RST, 0, 1, b"\0\0\0\x08") * 40)
        goaway(sock, 11)


def to_the_end(sock):
    """The frames until Fang ends the connection. A reset raises ConnectionResetError."""
    data = bytearray()
    while part := sock.recv(65536):
        data += part
    frames = []
    while data:
        length = int.from_bytes(data[:3], "big")
        assert len(data) >= 9 + length, "cut frame"
        frames.append((data[3], data[4], bytes(data[9:9 + length])))
        del data[:9 + length]
    return frames


def codes(frames):
    return [struct.unpack("!I", data[4:8])[0] for kind, _, data in frames if kind == GOAWAY]


def end_without_reset(port):
    """Bytes within the drain limits that arrive around Fang's close must not reset the connection, which could lose
    its last frames."""
    leave, ping = frame(GOAWAY, 0, 0, bytes(8)), frame(PING, 0, 0, b"12345678")
    for pause in (None, 0, 0.00005, 0.0001, 0.0002, 0.001, 0.01):
        for _ in range(40):
            with connect(port) as sock:
                sock.sendall(leave if pause is not None else leave + ping)
                if pause is not None:
                    time.sleep(pause)
                    sock.sendall(ping)
                assert codes(to_the_end(sock)) == [0]
    for _ in range(40):
        # Fang refuses this PING at its header, for its stream, and leaves the payload unread.
        with connect(port) as sock:
            send(sock, PING, 0, 3, b"12345678")
            assert codes(to_the_end(sock)) == [1]
        # Fang compares the first 24 bytes and leaves the others unread.
        with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
            sock.sendall(b"INVALID CONNECTION PREFACE\r\n\r\n")
            assert to_the_end(sock) == []


def end_after_response(port):
    """A request that Fang accepted before the client's GOAWAY gets its whole response, then a normal end."""
    with connect(port, initial_window=0) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/large"))
        assert receive(sock)[0] == HEADERS
        send(sock, GOAWAY, 0, 0, bytes(8))
        kind, _, _, data = receive(sock)
        assert kind == GOAWAY and struct.unpack("!II", data[:8]) == (1, 0)
        # PING replies need no answer, so the response ends while most of them are unread.
        sock.sendall(frame(WINDOW, 0, 1, struct.pack("!I", 32768)) + frame(PING, ACK, 0, b"12345678") * 20)
        body = [(flags, data) for kind, flags, data in to_the_end(sock) if kind == DATA]
        assert b"".join(data for _, data in body) == b"x" * 32768 and body[-1][0] & END


def end_is_bounded(port):
    """A client that never closes doesn't keep the socket: Fang gives it up once its loop sees that 100 ms passed."""
    with connect(port) as sock:
        start = time.monotonic()
        send(sock, PING, 0, 3, b"12345678")
        assert codes(to_the_end(sock)) == [1]
        while True:
            try:
                sock.sendall(b"x")
            except (BrokenPipeError, ConnectionResetError):
                break
            assert time.monotonic() - start < 5, "the socket is still open"
            time.sleep(0.005)
        # The few bytes stay within the limit, so only the deadline can end it. A pause of this client only adds time.
        assert time.monotonic() - start > 0.09, "closed before the deadline"


def closing_slots_give_way(port):
    """64 clients that never close take every slot, and a new client is still served. Earlier slots may expire while
    the others are opened."""
    held = []
    try:
        for _ in range(64):
            held.append(connect(port))
            send(held[-1], PING, 0, 3, b"12345678")
        # Fang has ended each one before the new client comes. Until then it would refuse a 65th connection.
        for sock in held:
            assert codes(to_the_end(sock)) == [1]
        health(port)
    finally:
        for sock in held:
            sock.close()


def timeout_isolation(port):
    with socket.create_connection(("127.0.0.1", port), timeout=7) as slow:
        slow.sendall(PREFACE[:1])
        health(port)
        start = time.monotonic()
        assert slow.recv(1) == b"", "partial preface did not close"
        assert time.monotonic() - start < 7


def drain(port, process):
    with connect(port, initial_window=0) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/large"))
        k, _, sid, _ = receive(sock)
        assert (k, sid) == (HEADERS, 1)
        process.stdin.write(b"\n")
        process.stdin.flush()
        k, _, sid, payload = receive(sock)
        assert (k, sid) == (GOAWAY, 0)
        assert struct.unpack("!II", payload[:8]) == (1, 0)
        send(sock, WINDOW, 0, 1, struct.pack("!I", 32768))
        body = bytearray()
        for _ in range(4):
            k, f, sid, payload = receive(sock)
            assert k == DATA and sid == 1
            body.extend(payload)
            if f & END:
                break
        assert body == b"x" * 32768


def trailer_fields(block):
    assert block and block[0] == 0x20
    pos, fields = 1, []
    while pos < len(block):
        # The server uses a never-indexed literal with a new name here.
        assert block[pos] & 0xf0 == 0x10
        index, pos = read_int(block, pos, 4)
        assert index == 0
        name, pos = read_string(block, pos)
        value, pos = read_string(block, pos)
        fields.append((name, value))
    return fields


def trailers(port):
    with connect(port, initial_window=0, table_zero=True) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/trailer"))
        k, f, sid, data = receive(sock)
        assert (k, f, sid) == (HEADERS, END_HEADERS, 1)
        assert response_status(data, True, expect_no_length=True) == b"200"
        # Stream one cannot send DATA; the zero-DATA error still completes.
        send(sock, HEADERS, END | END_HEADERS, 3, request(b"/empty-trailer"))
        k, f, sid, data = receive(sock)
        assert (k, f, sid) == (HEADERS, END_HEADERS, 3)
        assert response_status(data, True, expect_no_length=True) == b"200"
        k, f, sid, data = receive(sock)
        assert (k, f, sid) == (HEADERS, END | END_HEADERS, 3)
        assert trailer_fields(data) == [(b"grpc-status", b"7")]
        send(sock, WINDOW, 0, 1, struct.pack("!I", 6))
        assert receive(sock) == (DATA, 0, 1, b"answer")
        k, f, sid, data = receive(sock)
        assert (k, f, sid) == (HEADERS, END | END_HEADERS, 1)
        assert trailer_fields(data) == [(b"x-result", b"ok")]
        send(sock, HEADERS, END | END_HEADERS, 5, request(b"/head-trailer", b"HEAD"))
        k, f, sid, data = receive(sock)
        assert (k, f, sid) == (HEADERS, END | END_HEADERS, 5)
        assert response_status(data, True) == b"200"


def observe(port, expected):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        with connect(port) as sock:
            send(sock, HEADERS, END | END_HEADERS, 1, request(b"/observe"))
            actual = collect(sock, [1])[1]["body"]
            if actual == expected:
                return
        time.sleep(0.01)
    raise AssertionError(("cooperative callback observation timeout", expected, actual))


def cooperative_cancellation(port):
    with connect(port) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/cancel"))
        observe(port, b"1:0")
        send(sock, RST, 0, 1, b"\x00\x00\x00\x08")
        observe(port, b"1:1")
        send(sock, HEADERS, END | END_HEADERS, 3, request(b"/health"))
        assert collect(sock, [3])[3]["body"] == b"ok"
    with connect(port) as sock:
        send(sock, HEADERS, END | END_HEADERS, 1, request(b"/cancel"))
        observe(port, b"2:1")
    observe(port, b"2:2")


def curl_probe(port):
    version = subprocess.run(["curl", "--version"], check=True, text=True, capture_output=True).stdout
    print(version, flush=True)
    features = next((line for line in version.splitlines() if line.startswith("Features:")), "")
    if "HTTP2" not in features.split():
        return "unavailable"
    result = subprocess.run(["curl", "--http2-prior-knowledge", "--fail", "--silent", "--show-error",
                             "--max-time", "5", "--write-out", "|%{http_version}",
                             f"http://127.0.0.1:{port}/health"], check=True, capture_output=True)
    assert result.stdout in (b"ok|2", b"ok|2.0")
    # Capture the actual libcurl header callback separately from the body.
    # Trailer-bearing H2 responses end at trailing HEADERS, not a byte count.
    with tempfile.TemporaryDirectory(prefix="fang-h2-curl-") as directory:
        headers = Path(directory) / "headers"
        trailer_result = subprocess.run(
            ["curl", "--http2-prior-knowledge", "--fail", "--silent", "--show-error",
             "--dump-header", str(headers), "--max-time", "5", "--write-out", "|%{http_version}|%{http_code}",
             f"http://127.0.0.1:{port}/trailer"], check=True, capture_output=True)
        wire_headers = headers.read_bytes()
        assert trailer_result.stdout in (b"answer|2|200", b"answer|2.0|200"), trailer_result.stdout
        initial, separator, terminal = wire_headers.partition(b"\r\n\r\n")
        assert separator and initial.startswith(b"HTTP/2 200"), wire_headers
        assert b"x-result:" not in initial.lower() and b"content-length:" not in initial.lower(), wire_headers
        assert terminal.splitlines() == [b"x-result: ok"], wire_headers
        print("curl trailer: actual HTTP/2 200, exact body and terminal x-result", flush=True)
    return "verified HTTP/2 and response trailers"


def main(binary):
    process = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    results = {}
    stopped = False
    try:
        # The fixture has one READY line; outer hosted timeout bounds failures.
        ready = process.stdout.readline().decode().strip()
        assert ready.startswith("READY "), ready
        port = int(ready.split()[1])
        for case in (health, padded_echo, slow_stream, invalid_length_isolated, expect,
                     malformed_sequence, continuation_flood, reset_flood, end_without_reset, end_after_response,
                     end_is_bounded, closing_slots_give_way, timeout_isolation, trailers, cooperative_cancellation):
            case(port)
            results[case.__name__] = "passed"
            print(case.__name__ + ": passed", flush=True)
        results["curl"] = curl_probe(port)
        with connect(port) as idle:
            drain(port, process)
            stopped = True
            results["drain"] = "passed"
            assert codes(to_the_end(idle)) == [0]
            # This client never closes. The server must not wait for it until the drain ends after 8 seconds.
            assert process.wait(timeout=5) == 0
    finally:
        if process.poll() is None:
            if not stopped:
                process.stdin.close()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            else:
                process.kill()
                process.wait()
        diagnostics = process.stderr.read().decode()
        if diagnostics:
            print(diagnostics, file=sys.stderr)
        print(json.dumps(results, sort_keys=True), flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
