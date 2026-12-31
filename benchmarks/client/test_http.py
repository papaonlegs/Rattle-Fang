"""Loopback HTTP contract of the compiled benchmark generator."""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest


PLAIN = b"Hello, World!"
JSON = b'{"message":"Hello, World!"}'
TEXT = b"text/plain; charset=utf-8"
MEDIA = b"application/json"


def reply(body=PLAIN, media=TEXT, close=True, extra=b""):
    policy = b"close" if close else b"keep-alive"
    return (b"HTTP/1.1 200 OK\r\n" + extra + b"Content-Type: " + media +
            b"\r\nContent-Length: %d\r\nConnection: " % len(body) + policy + b"\r\n\r\n" + body)


class HTTP(unittest.TestCase):
    def exchange(self, requests, *options, valid=True):
        """Check exact requests and send scripted responses on one connection."""
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            listener.settimeout(4)
            port = listener.getsockname()[1]
            command = [os.environ["CLIENT_BINARY"], "-port", str(port),
                       "-requests", str(len(requests)), "-batch", str(len(requests)), *options]
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as client:
                try:
                    sock, _ = listener.accept()
                    with sock, sock.makefile("rb") as stream:
                        sock.settimeout(4)
                        for i, (path, body, response) in enumerate(requests):
                            verb = b"GET" if body is None else b"POST"
                            wire = verb + b" " + path + b" HTTP/1.1\r\nHost: 127.0.0.1:%d\r\n" % port
                            if body is not None:
                                wire += b"Content-Type: application/json\r\nContent-Length: %d\r\n" % len(body)
                            if i + 1 == len(requests):
                                wire += b"Connection: close\r\n"
                            wire += b"\r\n" + (body or b"")
                            self.assertEqual(stream.read(len(wire)), wire)
                            chunks = response if isinstance(response, tuple) else (response,)
                            for chunk in chunks:
                                sock.sendall(chunk)
                    stdout, stderr = client.communicate(timeout=5)
                finally:
                    if client.poll() is None:
                        client.kill()
                        client.communicate()
        self.assertEqual(client.returncode, 0 if valid else 1, stderr)
        raw = json.loads(stdout)
        self.assertEqual(raw["connections"], 1)
        self.assertEqual(len(raw["errors"]), 0 if valid else 1)
        self.assertEqual(len(raw["latency_ns"]), len(requests) if valid else 0)
        return raw

    def test_fragmented_header_body_and_mixed_reuse(self):
        first = reply(close=False).replace(b"Content-Length: 13", b"content-length:\t13  ")
        split = first.index(b"\r\n\r\n") + 2
        got = self.exchange([
            (b"/plaintext", None, (first[:split], first[split:-1], first[-1:])),
            (b"/json", None, reply(JSON, MEDIA, close=False).replace(b"Connection: keep-alive\r\n", b"")),
            (b"/plaintext", None, reply()),
        ], "--workload=mixed", "-stagger", "0.5ms500us")
        self.assertEqual(got["fast_latency_ns"], got["latency_ns"][::2])
        self.assertEqual(got["wait_latency_ns"], got["latency_ns"][1::2])

    def test_rejects_bad_response_before_counting_success(self):
        good = reply()
        for bad in [
            reply(b"Wrong, World!"), good[:-1], good.replace(b"HTTP/1.1", b"HTTP/1.0"),
            good.replace(b"200 OK", b"302 Found"), reply(close=False), reply(media=MEDIA),
            good.replace(b"Content-Length: 13", b"Content-Length: 12"),
            good.replace(b"Content-Length: 13", b"Content-Length: 18446744073709551629"),
            good.replace(b"Content-Length: 13\r\n", b""),
            reply(extra=b"Transfer-Encoding: chunked\r\n"),
            reply(extra=b"Content-Length: 13\r\n"),
            reply(extra=b"Connection: keep-alive\r\n"),
            reply(extra=b"X Bad: value\r\n"),
            reply(extra=b"X: one\x00two\r\n"),
        ]:
            with self.subTest(wire=bad):
                self.exchange([(b"/plaintext", None, bad)], valid=False)

    def test_response_head_bound(self):
        empty = reply(extra=b"X: \r\n")
        padding = 8192 - (len(empty) - len(PLAIN))
        for extra in [0, 1]:
            response = reply(extra=b"X: " + b"a" * (padding + extra) + b"\r\n")
            self.exchange([(b"/plaintext", None, response)], valid=not extra)

    def test_profile_post_and_strict_validation(self):
        with tempfile.TemporaryDirectory() as work:
            source, expected = Path(work) / "in", Path(work) / "out"
            for path, body, answer, media in [
                ("/record", b'{"text":"a"}', b'{"text":"a"}', MEDIA),
                ("/nodes", b"[1,2]", b"2", TEXT),
                ("/string", b'"' + b"x" * (1024 * 1024 - 2) + b'"', None, MEDIA),
            ]:
                with self.subTest(route=path):
                    answer = answer or body
                    source.write_bytes(body)
                    expected.write_bytes(answer)
                    args = ("-workload", "json-profile", "-profile-path", path,
                            "-profile-request", source, "-profile-response", expected)
                    got = self.exchange([
                        (path.encode(), body, reply(answer, media, close=False)),
                        (path.encode(), body, reply(answer, media)),
                    ], *args)
                    self.assertGreater(got["cpu_ns"], 0)
                    wrong = answer[:-1] + b"!"
                    self.exchange([(path.encode(), body, reply(wrong, media))], *args, valid=False)
                    if path == "/record":
                        duplicate = reply(answer, media, extra=b"content-type: application/json\r\n")
                        self.exchange([(path.encode(), body, duplicate)], *args, valid=False)

    def invalid(self, *args):
        process = subprocess.run([os.environ["CLIENT_BINARY"], "-port", "1", *args],
                                 capture_output=True, timeout=4)
        self.assertGreater(process.returncode, 0)
        self.assertFalse(process.stdout)

    def test_bad_arguments(self):
        for args in [
            ["-port", "0"], ["-port", "65536"], ["-clients", "0"], ["-clients", "1025"],
            ["-requests", "4097"], ["-batch", "101"], ["-batch=0"], ["-rate", "-1"],
            ["-rate", "1000001"], ["-rate", "1", "-stagger", "1ns"], ["-rate", "1", "-trace"],
            ["-stagger", "1s1ns"], ["-stagger", "1"], ["-stagger", "-2ms"],
            ["-workload", "unknown"], ["-workload", "json-profile"], ["-requests", "4294967297"],
            ["-profile-path", "/record"], ["-workload"], ["-client", "2"], ["position"],
        ]:
            with self.subTest(options=args):
                self.invalid(*args)

    def test_profile_fixture_and_route_bounds(self):
        with tempfile.TemporaryDirectory() as work:
            fixture = Path(work) / "fixture"
            args = ("-workload", "json-profile", "-profile-request", fixture,
                    "-profile-response", fixture, "-profile-path", "/record")
            self.invalid(*args)
            fixture.write_bytes(b"")
            self.invalid(*args)
            fixture.write_bytes(b"{}")
            pipe = Path(work) / "pipe"
            os.mkfifo(pipe)
            self.invalid(*args, "-profile-request", pipe)
            for extra in [("-profile-path", "/other"), ("-rate", "1"), ("-requests", "16385"),
                          ("-trace",), ("-stagger", "1ms")]:
                self.invalid(*args, *extra)
            with fixture.open("wb") as file:
                file.truncate(8 * 1024 * 1024 + 1)
            self.invalid(*args)
