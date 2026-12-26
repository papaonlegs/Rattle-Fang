import contextlib
import hashlib
import io
import json
import os
import socket
import struct
import tempfile
import threading
import time
import types
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import h2_pair


BASE, HEAD = "a" * 40, "b" * 40
STAT = "77 (a server) (x)) S 1 77 77 0 -1 4194304 500 0 3 0 {user} {system} 9 9 20 0 6 0 100 1000 200\n"
STATUS = "Name:\tserver\nVmPeak:\t  9000 kB\nVmHWM:\t    4096 kB\nVmRSS:\t    2048 kB\nThreads:\t6\n"
NETSTAT = ("TcpExt: SyncookiesSent TCPAbortOnData TCPAbortOnClose ListenOverflows ListenDrops TCPAbortOnMemory\nTcpExt: 1 22 333 0 5 4\n"
           "IpExt: InNoRoutes InOctets\nIpExt: 5 6\n")
SNMP = ("Ip: Forwarding DefaultTTL\nIp: 1 64\nTcp: RtoAlgorithm MaxConn EstabResets OutRsts\nTcp: 1 -1 7 88\n"
        "Udp: InDatagrams\nUdp: 9\n")


class Fake:
    """A small HTTP/2 server with the limits and endings that matter here. Without `hold` it closes at once after an error,
    with the unread bytes still queued, so that the kernel resets the connection. With it, it first stops writing and then
    drops what comes until the client closes or the time is over."""

    def __init__(self, hold=None, body=b"ok", refuse_after=None, slots=None):
        self.hold, self.body, self.refuse_after, self.slots = hold, body, refuse_after, slots
        self.lock, self.open, self.accepted, self.most_streams, self.threads = threading.Lock(), 0, 0, 0, []
        self.listener = socket.create_server(("127.0.0.1", 0), backlog=128)
        self.port = self.listener.getsockname()[1]
        self.acceptor = threading.Thread(target=self.accept)

    def __enter__(self):
        self.acceptor.start()
        return self

    def __exit__(self, *_):
        self.listener.shutdown(socket.SHUT_RDWR)
        self.acceptor.join()
        for thread in self.threads:
            thread.join()
        self.listener.close()

    def sockets(self):
        with self.lock:
            return self.open

    def accept(self):
        while True:
            try:
                sock, _ = self.listener.accept()
            except OSError:
                return
            with self.lock:
                self.accepted += 1
                full = self.slots is not None and self.open >= self.slots
                self.open += not full
            if full:
                sock.close()
                continue
            self.threads.append(threading.Thread(target=self.connection, args=(sock, self.accepted)))
            self.threads[-1].start()

    def connection(self, sock, number):
        try:
            if self.refuse_after is None or number <= self.refuse_after:
                sock.settimeout(10)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.serve(sock)
        except (OSError, EOFError):
            pass
        finally:
            # Count it as closed only afterwards, as a look at the descriptors of a real server does.
            sock.close()
            with self.lock:
                self.open -= 1

    def exact(self, sock, size):
        data = b""
        while len(data) < size:
            part = sock.recv(size - len(data))
            if not part:
                raise EOFError
            data += part
        return data

    def serve(self, sock):
        assert self.exact(sock, 24) == h2_pair.PREFACE
        sock.sendall(h2_pair.frame(h2_pair.SETTINGS, 0, 0))
        streams = 0
        while True:
            header = self.exact(sock, 9)
            size, kind, flags = int.from_bytes(header[:3], "big"), header[3], header[4]
            stream = int.from_bytes(header[5:], "big")
            if kind == h2_pair.PING and stream:
                return self.end(sock, 1)
            self.exact(sock, size)
            if kind == h2_pair.SETTINGS and not flags:
                sock.sendall(h2_pair.frame(h2_pair.SETTINGS, h2_pair.ACK, 0))
            elif kind == h2_pair.HEADERS:
                streams += 1
                with self.lock:
                    self.most_streams = max(self.most_streams, streams)
                if streams > 32:
                    return self.end(sock, 11)
                sock.sendall(h2_pair.frame(h2_pair.HEADERS, h2_pair.END_HEADERS, stream, b"\x20\x08\x03200"))
                sock.sendall(h2_pair.frame(h2_pair.DATA, h2_pair.END_STREAM, stream, self.body))
            elif kind == h2_pair.GOAWAY:
                return self.end(sock, 0)

    def end(self, sock, code):
        sock.sendall(h2_pair.frame(h2_pair.GOAWAY, 0, 0, struct.pack("!II", 0, code)))
        if self.hold is None:
            return
        sock.shutdown(socket.SHUT_WR)
        limit = time.monotonic() + self.hold
        while (left := limit - time.monotonic()) > 0:
            sock.settimeout(left)
            if not sock.recv(4096):
                return


def execute(case, server, listeners=0, **counts):
    """Run a case against the fake server. A real server also counts its listening sockets among its open ones."""
    load = h2_pair.Load(server.port, sockets=lambda: server.sockets() + listeners)
    try:
        case(load, **counts)
    except Exception as error:
        load.fail(error)
    return load


def row_of(load, **changes):
    row = dict(expected=load.expected, completed=load.completed, errors=dict(load.errors), details=load.details,
               server_alive=True, server_exit_code=0)
    return dict(row, **changes)


def invented(arm, case, milliseconds=1.0, seconds=2.0, changes=()):
    """A complete sample with 1,000 equal latencies."""
    closing = case in h2_pair.CLOSING
    connection = dict(goaway=True, ending="eof", send=None, read="eof")
    if case == "close-held":
        connection["release"] = "released"
    probes = [dict(held=64, occupied=64, outcome="answered")] if case in h2_pair.PROBING else []
    row = dict(expected=1000, completed=1000, errors={}, details=[], idle=dict(requested=60, occupied_before=60, occupied_after=60, open_at_end=60),
               probes=probes, connections=[dict(connection)] * (4 if closing else 0),
               interval=dict(seconds=seconds, client_cpu_seconds=1.0, server_cpu_ticks=50),
               latency_ns={"stream": [int(milliseconds * 1e6)] * 1000}, server_alive=True, server_exit_code=0,
               kernel=dict.fromkeys(h2_pair.COUNTERS, 1), listen_queue=dict(waiting=0, limit=4096), peak_rss_kib=4096, end_rss_kib=2048)
    row.update(changes)
    row["reason"] = h2_pair.problem(row)
    row["status"] = "failed" if row["reason"] else "passed"
    if not row["reason"]:
        row["metrics"] = h2_pair.metrics(row, 100)
    return row


def run_main(sampler, *options, base=b"base", head=b"head"):
    """Run the whole command with invented samples. Returns its exit code, results and summary."""
    with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
        root = Path(directory)
        (root / BASE).write_bytes(base)
        (root / HEAD).write_bytes(head)
        code = h2_pair.main(["measure", "--base", BASE, "--head", HEAD, "--bin-dir", directory, "--output", str(root / "out"),
                             *options], sampler)
        progress = [json.loads(line) for line in (root / "out/progress.jsonl").read_text().splitlines()]
        report = json.loads((root / "out/results.json").read_text())
        assert progress == report["warm_ups"] + report["samples"]
        for line in (root / "out/hashes.txt").read_text().splitlines():
            digest, name = line.split("  ")
            assert digest == hashlib.sha256((root / "out" / name).read_bytes()).hexdigest()
        return code, report, (root / "out/summary.md").read_text()


class WireTests(unittest.TestCase):
    def test_frames_survive_a_round_trip_and_wait_for_their_last_byte(self):
        for kind, flags, stream, payload in ((h2_pair.HEADERS, 5, 1, h2_pair.HEALTH), (h2_pair.SETTINGS, 0, 0, b""),
                                             (h2_pair.DATA, 1, 0x7fffffff, bytes(16384))):
            wire = h2_pair.frame(kind, flags, stream, payload)
            self.assertEqual(h2_pair.decode(wire + b"next"), (kind, flags, stream, payload, len(wire)))
            self.assertIsNone(h2_pair.decode(wire[:-1]))
            self.assertIsNone(h2_pair.decode(wire[:8]))
        self.assertEqual(h2_pair.frame(6, 0, 3, b"12345678"), b"\0\0\x08\x06\0\0\0\0\x0312345678")
        # The reserved bit before the stream does not belong to its number.
        self.assertEqual(h2_pair.decode(b"\0\0\0\x04\0\x80\0\0\x05")[2], 5)

    def test_cut_and_oversized_frames(self):
        for size in range(9):
            self.assertIsNone(h2_pair.decode(bytes(size)))
        with self.assertRaises(h2_pair.Failure):
            h2_pair.decode(b"\0\x40\x01" + bytes(6))
        for part, ending in ((b"", "eof"), (b"\0\0\x08\x07", "cut"), (h2_pair.frame(h2_pair.GOAWAY, 0, 0, bytes(8))[:-1], "cut")):
            here, there = socket.socketpair()
            with self.subTest(part), here, there:
                client = h2_pair.Client.__new__(h2_pair.Client)
                client.sock, client.buffer = here, bytearray()
                client.goaway = client.goaway_ns = client.ending = client.ended_ns = None
                there.sendall(part)
                there.shutdown(socket.SHUT_WR)
                client.read_end()
                self.assertEqual((client.ending, client.goaway), (ending, None))

    def test_request_block_and_status_follow_the_static_table(self):
        self.assertEqual(h2_pair.HEALTH, b"\x82\x86" + b"\x04" + bytes((len(b"/health"),)) + b"/health"
                         + b"\x01" + bytes((len(b"localhost"),)) + b"localhost")
        for block, status in ((b"\x20\x88", b"200"), (b"\x20\x08\x03200\x0f\x0d\x012", b"200"), (b"\x20\x48\x03503", b"503")):
            self.assertEqual(h2_pair.status_of(block), status)
        # Without the size update that Fang sends first, with another one, with a field before the status, with a coded status.
        for block in (b"", b"\x08\x03200", b"\x3f\x08\x03200", b"\x20\x0f\x0d\x012", b"\x20\x08\x8220"):
            with self.assertRaises(h2_pair.Failure):
                h2_pair.status_of(block)


class OrderTests(unittest.TestCase):
    def test_each_arm_takes_each_position_and_follows_each_other_arm_once(self):
        order = list(h2_pair.schedule(8))
        self.assertEqual(len(order), 8 * 9 * 4)
        for case in h2_pair.CASES:
            for square in (range(1, 5), range(5, 9)):
                rows = [[arm for number, name, arm in order if (number, name) == (repetition, case)] for repetition in square]
                positions = Counter((arm, place) for row in rows for place, arm in enumerate(row))
                follows = Counter(pair for row in rows for pair in zip(row, row[1:]))
                self.assertEqual((len(positions), set(positions.values())), (16, {1}))
                self.assertEqual((len(follows), set(follows.values())), (12, {1}))


class NumberTests(unittest.TestCase):
    def test_percentiles_are_nearest_ranks(self):
        values = list(range(1000, 0, -1))
        self.assertEqual([h2_pair.percentile(values, percent) for percent in (50, 95, 99)], [500, 950, 990])

    def test_percentiles_need_ten_observations_beyond_them(self):
        for percent, count in ((50, 20), (95, 200), (99, 1000)):
            self.assertIsNone(h2_pair.percentile([1] * (count - 1), percent))
            self.assertEqual(h2_pair.percentile([1] * count, percent), 1)

    def test_process_files(self):
        self.assertEqual(h2_pair.cpu_ticks(STAT.format(user=120, system=34)), 154)
        self.assertEqual(h2_pair.cpu_ticks(STAT.format(user=1, system=2).replace("(a server) (x))", "() 9 9 (\n)")), 3)
        self.assertEqual(h2_pair.memory_kib(STATUS), dict(peak_rss_kib=4096, end_rss_kib=2048))

    def test_malformed_process_files_raise(self):
        good = STAT.format(user=120, system=34)
        for text in ("", "77 server S 1 2 3", good[:good.index("120")], good.replace(" 120 ", " x "), good.replace(" 34 ", " -34 ")):
            with self.subTest(text), self.assertRaises(h2_pair.Failure):
                h2_pair.cpu_ticks(text)
        for text in ("", STATUS.replace("VmHWM", "VmPin"), STATUS.replace("VmRSS", "VmPin"), STATUS + "VmHWM:\t 1 kB\n",
                     STATUS.replace("4096 kB", "4096 MB"), STATUS.replace("4096", "")):
            with self.subTest(text), self.assertRaises(h2_pair.Failure):
                h2_pair.memory_kib(text)

    def test_kernel_counters(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "netstat").write_text(NETSTAT)
            (root / "snmp").write_text(SNMP)
            found = dict(TCPAbortOnData=22, TCPAbortOnClose=333, ListenOverflows=0, ListenDrops=5, OutRsts=88, EstabResets=7)
            self.assertEqual(h2_pair.kernel_counters(root), found)
            (root / "snmp").unlink()
            missing = h2_pair.kernel_counters(root)
        self.assertEqual(missing, dict(found, OutRsts=None, EstabResets=None))
        change = h2_pair.kernel_change(found, dict(missing, TCPAbortOnData=25))
        self.assertEqual(change, dict(TCPAbortOnData=3, TCPAbortOnClose=0, ListenOverflows=0, ListenDrops=0, OutRsts=None, EstabResets=None))

    def test_malformed_kernel_counters_are_unavailable_and_never_zero(self):
        names, values, *rest = NETSTAT.splitlines(keepends=True)
        wanted = ("ListenDrops", "TCPAbortOnData")
        for title, text in dict(empty="", no_values=names, only_values=values, repeated=names + values + names + values,
                                short=names + values.replace(" 4\n", "\n")).items():
            with self.subTest(title):
                self.assertEqual(h2_pair.counters(text + "".join(rest), "TcpExt:", wanted), dict.fromkeys(wanted))
        for title, text in dict(missing=NETSTAT.replace("ListenDrops", "Other"), twice=NETSTAT.replace("SyncookiesSent", "ListenDrops"),
                                word=NETSTAT.replace(" 5 4", " x 4")).items():
            with self.subTest(title):
                self.assertEqual(h2_pair.counters(text, "TcpExt:", wanted), dict(ListenDrops=None, TCPAbortOnData=22))

    def test_listen_queue_of_the_server(self):
        text = ("LISTEN 0      128          0.0.0.0:22        0.0.0.0:*\nLISTEN 3      4096       127.0.0.1:40123      0.0.0.0:*\n"
                "LISTEN 0      511             [::]:4012          [::]:*\n")
        self.assertEqual(h2_pair.listen_queue(text, 40123), dict(waiting=3, limit=4096))
        self.assertEqual(h2_pair.listen_queue(text, 4012), dict(waiting=0, limit=511))
        unknown = dict(waiting=None, limit=None)
        for title, other in dict(empty="", absent=text.replace("40123", "40124"), twice=text + text, word=text.replace("4096", "many"),
                                 short="LISTEN 3 4096\n", closed=text.replace("LISTEN 3", "UNCONN 3")).items():
            with self.subTest(title):
                self.assertEqual(h2_pair.listen_queue(other, 40123), unknown)
        with patch("subprocess.run", side_effect=FileNotFoundError("ss")):
            self.assertEqual(h2_pair.observed_queue(40123), unknown)

    def test_runner_description(self):
        block = "processor\t: {}\nmodel name\t: A CPU: fast\nphysical id\t: {}\ncore id\t\t: {}\npower management:\n\n"
        text = "".join(block.format(*entry) for entry in ((0, 0, 0), (1, 0, 0), (2, 1, 0), (3, 1, 0)))
        self.assertEqual(h2_pair.processor(text), dict(model="A CPU: fast", logical_cpus=4, cores=2, sockets=2))
        self.assertEqual(h2_pair.processor("processor\t: 0\n\nprocessor\t: 1\n"), dict(model=None, logical_cpus=2, cores=None, sockets=None))
        self.assertEqual(set(h2_pair.processor("").values()), {None})
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "core").mkdir()
            (Path(directory) / "core/somaxconn").write_text("4096\n")
            self.assertEqual(h2_pair.kernel_limits(Path(directory)), {"core/somaxconn": 4096, "ipv4/tcp_max_syn_backlog": None})

    def test_recorded_limits_are_those_of_the_server_source(self):
        source = Path(h2_pair.__file__).with_name("h2_server.rt").read_text()
        self.assertIn("connections: {connections}, workers: {workers}, drain_timeout: Duration::from_secs({drain_seconds})".format(
            **h2_pair.SERVER_LIMITS), source)

    def test_metrics_of_a_sample(self):
        found = invented("base-1", "streams-sequential", seconds=1.1)["metrics"]
        self.assertAlmostEqual(found["operations_per_second"], 1000 / 1.1)
        # 50 ticks of 10 ms over 1,000 operations.
        self.assertAlmostEqual(found["server_cpu_us_per_operation"], 500)
        self.assertEqual((found["peak_rss_mib"], found["end_rss_mib"]), (4, 2))
        self.assertEqual(found["latency"]["stream"], dict(observations=1000, p50_ms=1, p95_ms=1, p99_ms=1, max_ms=1))
        self.assertTrue(found["client_saturated"])
        self.assertFalse(invented("base-1", "streams-sequential", seconds=1.2)["metrics"]["client_saturated"])


class SummaryTests(unittest.TestCase):
    def test_changes_compare_medians_beside_both_controls(self):
        values = {"base-1": (1, 2, 3), "base-2": (2, 3, 4), "head-1": (4, 5, 6), "head-2": (5, 6, 6)}
        rows = [dict(arm=arm, value=value) for arm, entries in values.items() for value in entries]
        found = h2_pair.compare(rows, lambda row: row["value"])
        self.assertEqual([found[arm] for arm in h2_pair.ARMS], [2, 5, 3, 6])
        self.assertAlmostEqual(found["head_base"], 100 * (5.5 / 2.5 - 1))
        self.assertAlmostEqual(found["base_copies"], 50)
        self.assertAlmostEqual(found["head_copies"], 20)
        self.assertIsNone(h2_pair.compare(rows + [dict(arm="head-1", value=None)], lambda row: row["value"])["head_base"])

    def test_report_shows_every_arm_the_controls_and_the_endings(self):
        speeds = {"base-1": 1.0, "head-1": 2.0, "base-2": 1.1, "head-2": 3.0}
        arms = iter([*h2_pair.ARMS, *(arm for _, _, arm in h2_pair.schedule(4))])

        def sampler(binary, case, log):
            arm = next(arms)
            self.assertEqual(binary.name, BASE if arm.startswith("base") else HEAD)
            changes = {}
            if case == "close-after-error" and arm.startswith("base"):
                changes["connections"] = [dict(goaway=False, ending="reset", send=None, read="reset")] * 4
            if case == "closing-slots":
                changes["latency_ns"] = {"probe": [1_000_000] * 20}
            if case == h2_pair.WARM_UP:
                changes["latency_ns"] = {"stream": [10**12] * 1000}
            if case == "active-admission":
                changes["kernel"] = dict(dict.fromkeys(h2_pair.COUNTERS, 1), OutRsts=None)
            return invented(arm, case, speeds[arm], changes=changes)

        code, report, text = run_main(sampler, "--repetitions", "4")
        self.assertEqual((code, report["status"], len(report["samples"])), (0, "passed", 4 * 9 * 4))
        self.assertEqual(report["order"], [[row["repetition"], row["case"], row["arm"]] for row in report["samples"]])
        self.assertEqual(report["metadata"]["revisions"], dict(base=BASE, head=HEAD))
        self.assertNotEqual(*(report["metadata"]["binaries"][build]["sha256"] for build in ("base", "head")))
        # 2.5 against 1.05 between the builds, 1.1 against 1 and 3 against 2 within them.
        self.assertIn("| Latency per stream, P99 ms (n = 1,000) | 1.000 | 2.000 | 1.100 | 3.000 | +138.1% | +10.0% | +50.0% |", text)
        self.assertIn("| New connection to response, P99 ms (n = 20) | n/a | n/a | n/a | n/a | n/a | n/a | n/a |", text)
        self.assertIn("| New connection to response, maximum ms (n = 20) | 1.000 |", text)
        self.assertIn("| close-after-error | base-1 | 16 | 0 | 0 | 16 | 0 | 0 | 0 |  |", text)
        self.assertIn("| close-held | head-1 | 16 | 16 | 16 | 0 | 0 | 0 | 0 | 0 |", text)
        self.assertIn("| closing-slots | head-2 | 64 | 64 | 4 | 4 | 0 | 0 | 0 | 0 | 0 |", text)
        self.assertIn("| close-held | head-2 | 4 | 4 | 4 | 4 | 4 | 4 |", text)
        self.assertIn("| active-admission | base-1 | 4 | 4 | 4 | 4 | unavailable | 4 |", text)
        self.assertIn("Idle connections requested: 60. Slots occupied before the work: 60, after it: 60.", text)
        self.assertEqual([(row["sequence"], row["arm"]) for row in report["warm_ups"]], list(enumerate(h2_pair.ARMS, 1)))
        self.assertEqual([row["sequence"] for row in report["samples"]], list(range(5, 5 + 4 * 9 * 4)))
        self.assertIn("4 warm-up samples", text)
        self.assertIn("- listen queue limit that the kernel reports for the server, over all samples: 4096 (the server asks for 4096)", text)
        for digest in (*(image["sha256"] for image in report["metadata"]["binaries"].values()), report["metadata"]["fixture"]["h2_server.rt"]):
            self.assertIn(digest, text)
        for words in ("no pass or fail threshold", "not a performance claim", "not a regression signal", "Client saturated in 0 of 16 samples"):
            self.assertIn(words, text)
        self.assertNotIn("same executable, byte for byte", text)

    def test_throughput_of_a_client_limited_case_is_not_compared(self):
        def sampler(binary, case, log):
            limited = log.name.startswith("streams-multiplexed-3-head-2")
            return invented("", case, seconds=1.0 if limited else 2.0)

        _, _, text = run_main(sampler, "--repetitions", "4")
        limited = "| Streams/s, connection-inclusive | 500.0 | 500.0 | 500.0 | 500.0 | client-limited | client-limited | client-limited |"
        section = text.split("### streams-multiplexed\n")[1].split("###")[0]
        self.assertIn(limited, section)
        self.assertIn("Client saturated in 1 of 16 samples.", section)
        self.assertIn("| Latency per stream, P99 ms (n = 1,000) | 1.000 | 1.000 | 1.000 | 1.000 | +0.0% |", section)
        self.assertIn("| Server CPU µs/stream, connection-inclusive | 500.0 | 500.0 | 500.0 | 500.0 | +0.0% | +0.0% | +0.0% |", section)
        self.assertIn("| Server peak MiB | 4.000 | 4.000 | 4.000 | 4.000 | +0.0% |", section)
        self.assertIn("| Operations/s | 500.0 |", text.split("### active-admission\n")[1].split("###")[0])
        self.assertIn("can't show how much the server could serve", text)
        self.assertEqual(sum("| client-limited |" in line for line in text.splitlines()), 1)

    def test_a_listen_queue_that_was_not_read_is_unavailable(self):
        def sampler(binary, case, log):
            unread = log.name.startswith("close-held-2-")
            return invented("", case, changes=dict(listen_queue=dict(waiting=None, limit=None if unread else 128)))

        _, _, text = run_main(sampler, "--repetitions", "4")
        self.assertIn("over all samples: unavailable to 128 (the server asks for 4096)", text)

    def test_a_run_that_is_stopped_says_so_and_names_no_count(self):
        def sampler(binary, case, log):
            if log.name.startswith("close-held-2-"):
                raise KeyboardInterrupt
            return invented("", case)

        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            root = Path(directory)
            (root / BASE).write_bytes(b"base")
            (root / HEAD).write_bytes(b"head")
            with self.assertRaises(KeyboardInterrupt):
                h2_pair.main(["measure", "--base", BASE, "--head", HEAD, "--bin-dir", directory, "--output", str(root / "out"),
                              "--repetitions", "4"], sampler)
            text, kept = (root / "out/summary.md").read_text(), (root / "out/progress.jsonl").read_text().splitlines()
            self.assertEqual(json.loads((root / "out/results.json").read_text())["status"], "incomplete")
        self.assertGreater(len(kept), 4)
        self.assertIn("**No comparison: the run did not finish.** 144 measured samples were planned.", text)
        self.assertNotIn("samples ran", text)
        self.assertNotIn("invalid", text)

    def test_identical_builds_are_named(self):
        _, report, text = run_main(lambda binary, case, log: invented("", case), "--repetitions", "4", head=b"base")
        self.assertTrue(report["metadata"]["identical_builds"])
        self.assertIn("same executable, byte for byte", text)


class ValidityTests(unittest.TestCase):
    def test_an_error_in_a_stream_case_fails_the_run_after_all_samples(self):
        def sampler(binary, case, log):
            broken = case == "streams-sequential" and log.name.startswith("streams-sequential-2-base-1")
            return invented("", case, changes=dict(errors={"reset": 1}, details=["gone"]) if broken else {})

        code, report, text = run_main(sampler, "--repetitions", "4")
        self.assertEqual((code, report["status"], len(report["samples"])), (1, "failed", 4 * 9 * 4))
        self.assertIn("**No comparison.** 144 of 144 measured samples ran. 1 samples were invalid, warm-ups included.", text)
        self.assertIn("- `streams-sequential-2-base-1`: 1 × reset (gone)", text)

    def test_an_invalid_warm_up_fails_the_run(self):
        code, _, text = run_main(lambda binary, case, log: invented("", case, changes=dict(completed=9) if case == "warm-up" else {}),
                                 "--repetitions", "4")
        self.assertEqual(code, 1)
        self.assertIn("- `warm-up-0-base-1`: 9 of 1000 operations completed", text)

    def test_provenance_is_kept_and_checked(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "provenance"
            file.write_text("pair source=dispatch\nbase tree=abc\nbase override=--override_module=fang=/x\n")
            _, report, text = run_main(lambda binary, case, log: invented("", case), "--repetitions", "4", "--provenance", str(file))
        self.assertEqual(report["metadata"]["provenance"], {
            "pair source": "dispatch", "base tree": "abc", "base override": "--override_module=fang=/x"})
        for words in ("pair from: dispatch", "- base override: `--override_module=fang=/x`"):
            self.assertIn(words, text)
        self.assertIn("pair from: the command line", run_main(lambda binary, case, log: invented("", case), "--repetitions", "4")[2])
        for line in ("name", "name=", "=value", "Name=value", "name=a\nname=b", "\nname=a"):
            with self.subTest(line), self.assertRaises(h2_pair.Failure):
                h2_pair.provenance(line)

    def test_a_reset_after_an_error_is_a_result(self):
        ended = [dict(goaway=False, ending="reset", send="reset", read="eof")]
        code, report, _ = run_main(
            lambda binary, case, log: invented("", case, changes=dict(connections=ended) if case == "close-after-error" else {}),
            "--repetitions", "4")
        self.assertEqual((code, report["status"]), (0, "passed"))

    def test_short_counts_and_a_dead_server_are_invalid(self):
        good = dict(errors={}, details=[], completed=5, expected=5, server_alive=True, server_exit_code=0)
        self.assertIsNone(h2_pair.problem(good))
        for change, words in ((dict(completed=4), "4 of 5"), (dict(completed=0, expected=0), "0 of 0"),
                              (dict(server_alive=False), "ended early"), (dict(server_exit_code=None), "did not stop cleanly")):
            self.assertIn(words, h2_pair.problem(dict(good, **change)))

    def test_arguments(self):
        for base, head, repetitions in ((BASE, BASE, "4"), (BASE[1:], HEAD, "4"), (BASE.upper(), HEAD, "4"), (BASE, HEAD, "6"),
                                        (BASE, HEAD, "0")):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                h2_pair.main(["measure", "--base", base, "--head", head, "--bin-dir", "/none", "--output", "/none",
                              "--repetitions", repetitions])


class CaseTests(unittest.TestCase):
    """Every case against the fake server in this process, with small counts."""

    def test_streams_stay_within_the_limit_of_a_connection(self):
        for case, idle in ((h2_pair.streams_sequential, 0), (h2_pair.streams_multiplexed, 0), (h2_pair.idle_admission_32, 32),
                           (h2_pair.idle_admission_60, 60)):
            with self.subTest(case.__name__), Fake(hold=1) as server:
                load = execute(case, server, connections=2)
                self.assertIsNone(h2_pair.problem(row_of(load)))
                self.assertEqual((load.completed, len(load.latency_ns["stream"])), (4 * 2 * 32,) * 2)
                self.assertEqual((server.most_streams, server.accepted), (32, 4 * 2 + idle))
                self.assertEqual(load.idle, dict(requested=idle, occupied_before=idle, occupied_after=idle, open_at_end=idle))

    def test_a_wrong_body_or_a_lost_connection_makes_a_stream_case_invalid(self):
        for options, words in ((dict(body=b"no"), "wrong response"), (dict(refuse_after=0), " × ")):
            with self.subTest(words), Fake(**options) as server:
                load = execute(h2_pair.streams_sequential, server, connections=2)
                self.assertEqual(sum(load.errors.values()), 4)
                self.assertIn(words, h2_pair.problem(row_of(load)))

    def test_an_idle_connection_that_ends_makes_the_sample_invalid(self):
        with Fake() as server, patch.object(h2_pair.Client, "silent", return_value=False):
            load = execute(h2_pair.idle_admission_32, server, connections=1)
        self.assertIn("only 0 of 32 idle connections", h2_pair.problem(row_of(load)))

    def test_silent_sees_an_end_and_unread_bytes(self):
        with Fake() as server:
            with h2_pair.Client(server.port) as client:
                self.assertTrue(client.silent())
            with h2_pair.Client(server.port) as client:
                client.sock.sendall(h2_pair.frame(h2_pair.GOAWAY, 0, 0, bytes(8)))
                client.sock.recv(1, socket.MSG_PEEK)
                self.assertFalse(client.silent())

    def test_active_admission_uses_one_connection_for_each_request(self):
        with Fake() as server:
            load = execute(h2_pair.active_admission, server, count=5)
        self.assertIsNone(h2_pair.problem(row_of(load)))
        self.assertEqual((load.completed, len(load.latency_ns["request"]), server.accepted), (20, 20, 20))

    def test_close_after_error_counts_resets_and_clean_ends(self):
        for hold, ending in ((None, "reset"), (1, "eof")):
            with self.subTest(ending), Fake(hold) as server:
                load = execute(h2_pair.close_after_error, server, count=10)
                self.assertIsNone(h2_pair.problem(row_of(load)))
                self.assertEqual(Counter(row["ending"] for row in load.connections), {ending: 10})
                self.assertEqual(len(load.latency_ns["end"]), 10)
                self.assertEqual(len(load.latency_ns.get("goaway", [])), sum(row["goaway"] for row in load.connections))

    def test_close_held_waits_for_the_closed_socket_and_not_for_the_eof(self):
        for hold in (None, 0.3):
            with self.subTest(hold), Fake(hold) as server:
                load = execute(h2_pair.close_held, server, count=3)
                self.assertIsNone(h2_pair.problem(row_of(load)))
                self.assertEqual({row["release"] for row in load.connections}, {"released"})
                if hold:
                    self.assertGreaterEqual(min(load.latency_ns["release"]), 290e6)
                    self.assertLess(min(load.latency_ns["end"]), 290e6)

    def test_silent_servers_are_counted_and_end_the_case_after_a_few(self):
        with Fake(hold=1) as server, patch.object(h2_pair, "TIMEOUT", 0.05), patch.object(h2_pair, "TIMEOUT_LIMIT", 2):
            load = execute(h2_pair.close_held, server, count=9)
        self.assertEqual([row["release"] for row in load.connections], ["timeout"] * 2)
        self.assertIn("2 connections timed out", h2_pair.problem(row_of(load)))

    def test_closing_slots_probes_after_every_round(self):
        for hold, ending in ((None, "reset"), (5, "eof")):
            with self.subTest(ending), Fake(hold) as server:
                load = execute(h2_pair.closing_slots, server, rounds=2, slots=8)
                self.assertIsNone(h2_pair.problem(row_of(load)))
                self.assertEqual(Counter(row["ending"] for row in load.connections), {ending: 16})
                self.assertEqual([(probe["held"], probe["outcome"]) for probe in load.probes], [(8, "answered")] * 2)
                if hold:
                    self.assertEqual({probe["occupied"] for probe in load.probes}, {8})
                self.assertNotIn("end", load.latency_ns)
                self.assertEqual((len(load.latency_ns["probe"]), server.accepted), (2, 18))

    def test_a_refused_new_connection_is_a_result(self):
        with Fake(hold=1, refuse_after=8) as server:
            load = execute(h2_pair.closing_slots, server, rounds=1, slots=8)
        self.assertIsNone(h2_pair.problem(row_of(load)))
        self.assertNotIn("probe", load.latency_ns)
        self.assertIn(load.probes[0]["outcome"], ("eof", "reset"))
        self.assertEqual(len(load.latency_ns["refusal"]), 1)

    def test_slot_boundary_records_the_last_admission_and_the_first_refusal(self):
        for limit, last in ((8, ("eof", "reset")), (9, ("answered",))):
            with self.subTest(limit), Fake(hold=1, slots=limit) as server:
                load = execute(h2_pair.slot_boundary, server, rounds=3, slots=8)
                self.assertIsNone(h2_pair.problem(row_of(load)))
                self.assertEqual([(probe["held"], probe["occupied"]) for probe in load.probes], [(7, 7), (8, 8)] * 3)
                self.assertEqual({probe["outcome"] for probe in load.probes[::2]}, {"answered"})
                self.assertLessEqual({probe["outcome"] for probe in load.probes[1::2]}, set(last))

    def test_the_listener_of_a_server_is_not_a_held_connection(self):
        with Fake(hold=1, slots=8) as server:
            load = execute(h2_pair.slot_boundary, server, listeners=1, rounds=2, slots=8)
        self.assertIsNone(h2_pair.problem(row_of(load)))
        self.assertEqual([(probe["held"], probe["occupied"]) for probe in load.probes], [(7, 7), (8, 8)] * 2)
        with Fake(hold=0.3) as server:
            load = execute(h2_pair.close_held, server, listeners=1, count=3)
        self.assertEqual(({row["release"] for row in load.connections}, dict(load.errors)), ({"released"}, {}))
        self.assertGreaterEqual(min(load.latency_ns["release"]), 290e6)

    def test_an_ending_with_another_goaway_code_is_an_error(self):
        for code, accepted in ((None, True), (h2_pair.PROTOCOL_ERROR, True), (0, False), (11, False)):
            with self.subTest(code):
                load, client = h2_pair.Load(0), types.SimpleNamespace(goaway=code, ending="eof")
                if accepted:
                    load.ended(client, None)
                    self.assertEqual(load.connections, [dict(goaway=code is not None, ending="eof", send=None, read="eof")])
                else:
                    with self.assertRaisesRegex(h2_pair.Failure, f"GOAWAY code {code} after a protocol error"):
                        load.ended(client, None)
                    self.assertEqual((load.connections, load.completed), ([], 0))

    def test_a_wrong_answer_at_the_limit_is_an_error_and_not_an_outcome(self):
        with Fake(hold=1, body=b"no") as server:
            load = execute(h2_pair.slot_boundary, server, rounds=1, slots=4)
        self.assertEqual((load.probes, dict(load.errors)), ([], {"Failure": 1}))


class SampleTests(unittest.TestCase):
    """The sampler with this process in the place of the server."""

    class Process:
        def __init__(self, line, code):
            self.pid, self.code, self.stdin = os.getpid(), code, io.BytesIO()
            reader, writer = os.pipe()
            os.write(writer, line)
            os.close(writer)
            self.stdout = open(reader, "rb", buffering=0)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.stdout.close()

        def poll(self):
            return None

        def wait(self, timeout=None):
            assert self.stdin.getvalue() == b"\n"
            return self.code

    def run_sample(self, line, code=0, case=None):
        # `ss` is a process too, so its answer is given here. The test of `observed_queue` covers a machine without it.
        with tempfile.TemporaryDirectory() as directory, patch("subprocess.Popen", lambda *_, **__: self.Process(line, code)), \
                patch("h2_pair.observed_queue", lambda port: dict(waiting=0, limit=port)):
            return h2_pair.sample("server", "active-admission", Path(directory) / "log", case)

    def test_sample_records_the_process_and_the_kernel(self):
        with Fake() as server:
            row = self.run_sample(b"READY %d\n" % server.port, case=lambda load: h2_pair.active_admission(load, count=3))
        self.assertEqual((row["status"], row["reason"], row["completed"]), ("passed", None, 12))
        self.assertGreater(row["metrics"]["peak_rss_mib"], 1)
        self.assertEqual(set(row["kernel"]), set(h2_pair.COUNTERS))
        self.assertEqual(row["listen_queue"], dict(waiting=0, limit=server.port))

    def test_open_sockets_counts_only_sockets(self):
        before = h2_pair.open_sockets(os.getpid())
        with socket.create_server(("127.0.0.1", 0)), tempfile.TemporaryFile():
            self.assertEqual(h2_pair.open_sockets(os.getpid()), before + 1)
        self.assertEqual(h2_pair.open_sockets(os.getpid()), before)

    def test_failures_to_start_stop_or_measure_are_kept(self):
        def broken(load):
            raise ValueError("broken")

        for line, code, case, words in ((b"", 0, None, "announced ''"), (b"READY 1\n", 0, broken, "1 × ValueError (ValueError: broken)"),
                                        (b"READY 1\n", 3, lambda load: vars(load).update(expected=1, completed=1), "exit code 3")):
            with self.subTest(words):
                row = self.run_sample(line, code, case)
                self.assertEqual(row["status"], "failed")
                self.assertIn(words, row["reason"])


class VerdictTests(unittest.TestCase):
    def graph(self, arguments=("bazel-out/x/bin/rattle", "verdict", "--no-fallback", "--output", "h2_server.verdict"), **changes):
        action = dict(targetId=7, mnemonic="RattleVerdict", arguments=list(arguments)) | changes
        return dict(targets=[dict(id=7, label="//:h2_server"), dict(id=8, label="@@fang+//:fang")], actions=[action],
                    pathFragments=[dict(id=1, label="h2_server.verdict")])

    def refused(self, graph, words):
        with self.assertRaisesRegex(h2_pair.Failure, words):
            h2_pair.verdict(graph)

    def test_the_verdict_of_the_server_is_counted_and_digested(self):
        kept = h2_pair.verdict(self.graph())
        self.assertEqual(kept["arguments"], 5)
        self.assertEqual(kept["sha256"], hashlib.sha256(
            b"bazel-out/x/bin/rattle\0verdict\0--no-fallback\0--output\0h2_server.verdict").hexdigest())
        # A flag inside a parameter file counts like one on the command line.
        inside = self.graph(("rattle", "verdict", "@a.params"),
                            paramFiles=[dict(execPath="a.params", arguments=["--no-fallback", "@b.params"]),
                                        dict(execPath="b.params", arguments=["--output", "h2_server.verdict"])])
        self.assertEqual(h2_pair.verdict(inside)["arguments"], 5)

    def test_a_weaker_verdict_is_refused(self):
        self.refused(self.graph(("rattle", "verdict", "--output", "x")), "exactly once")
        self.refused(self.graph(("rattle", "verdict", "--no-fallback", "--no-fallback")), "exactly once")
        for weaker in ("--fallback", "--fallback=1", "--axiom", "--axiom=Prim.Axiom.lem", "--no-fallback=0"):
            self.refused(self.graph(("rattle", "verdict", "--no-fallback", weaker)), "fall back or assumes")
        self.refused(self.graph(("rattle", "verdict", "@a.params"),
                                paramFiles=[dict(execPath="a.params", arguments=["--no-fallback", "--axiom", "x"])]), "fall back")
        ledger = self.graph()
        ledger["pathFragments"].append(dict(id=2, label="h2_server.verdict.axioms"))
        self.refused(ledger, "list of axioms")

    def test_another_action_or_graph_is_refused(self):
        self.refused(self.graph(targetId=8), "exactly one")
        self.refused(self.graph(mnemonic="RattleTheorem"), "exactly one")
        twice = self.graph()
        twice["actions"].append(dict(twice["actions"][0]))
        self.refused(twice, "exactly one")
        self.refused(dict(), "exactly one")
        self.refused(self.graph(("clang", "verdict", "--no-fallback")), "verdict command")
        self.refused(self.graph(("rattle", "build", "--no-fallback")), "verdict command")
        self.refused(self.graph(("rattle", "verdict", "--no-fallback", "@gone.params")), "parameter file")
        loop = [dict(execPath="a.params", arguments=["@a.params"])]
        self.refused(self.graph(("rattle", "verdict", "@a.params"), paramFiles=loop), "parameter file")
        self.refused(self.graph(("rattle", "verdict", "@a.params"), paramFiles=loop * 2), "listed twice")

    def test_the_command_prints_one_line_and_fails_on_a_bad_graph(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "graph.json")
            path.write_text(json.dumps(self.graph()))
            with contextlib.redirect_stdout(io.StringIO()) as printed:
                self.assertEqual(h2_pair.main(["verdict", str(path)]), 0)
            self.assertRegex(printed.getvalue(), r"\ARattleVerdict of //:h2_server: --no-fallback once, .* 5 arguments with SHA-256 [0-9a-f]{64}\n\Z")
            for text in ("{", "[]", json.dumps(self.graph(("rattle", "verdict")))):
                path.write_text(text)
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
                    h2_pair.main(["verdict", str(path)])
                self.assertEqual(stopped.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
