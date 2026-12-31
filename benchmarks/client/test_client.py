"""Black-box checks of the Linux scheduler and raw sample contract."""
import asyncio
from collections import Counter
import json
import os
import resource
import socket
import subprocess
import unittest

from test_http import reply


CLIENT = os.environ["CLIENT_BINARY"]


def run_client(clients, requests, batch, *flags, pause=0):
    async def exercise():
        accepted, lengths, errors = [], [], []

        async def handler(reader, writer):
            accepted.append(asyncio.current_task())
            count = 0
            closing = False
            try:
                while True:
                    line = await reader.readline()
                    if not line:
                        break
                    if line != b"GET /plaintext HTTP/1.1\r\n":
                        raise ValueError(line)
                    headers = await reader.readuntil(b"\r\n\r\n")
                    closing = b"Connection: close\r\n" in headers
                    if pause and not count and len(accepted) == 1:
                        await asyncio.sleep(pause)
                    writer.write(reply(close=closing))
                    await writer.drain()
                    count += 1
                    if closing:
                        break
                lengths.append((count, closing))
            except Exception as exc:
                errors.append(exc)
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(handler, "127.0.0.1", 0, backlog=2048)
        async with server:
            port = server.sockets[0].getsockname()[1]
            cpus = sorted(os.sched_getaffinity(0))[:2]
            proc = await asyncio.create_subprocess_exec(
                "taskset", "-c", ",".join(map(str, cpus)), CLIENT, "-port", str(port),
                "-clients", str(clients), "-requests", str(requests), "-batch", str(batch),
                *flags, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                out, err = await asyncio.wait_for(proc.communicate(), timeout=20)
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            await asyncio.wait_for(asyncio.gather(*accepted), timeout=5)
        if errors or proc.returncode:
            raise AssertionError((errors[:2], proc.returncode, err, out[:250]))
        result = json.loads(out)
        if result["errors"] or len(result["latency_ns"]) != clients * requests:
            raise AssertionError(result["errors"])
        return result, Counter(lengths)

    return asyncio.run(exercise())


class Scheduler(unittest.TestCase):
    def test_trace_and_stagger(self):
        raw, lengths = run_client(3, 5, 4, "-trace", "-stagger", "10ms")
        self.assertEqual(lengths, {(4, True): 3, (1, True): 3})
        self.assertEqual(raw["connections"], 6)
        self.assertEqual(len(raw["workers"]), 3)
        for key in ("heartbeat_ns", "late_ns", "wire_ns", "receive_ns", "cpu_ns"):
            self.assertNotIn(key, raw)
        for i, worker in enumerate(raw["workers"]):
            self.assertLessEqual(worker["ready_ns"], 0)
            self.assertGreaterEqual(worker["released_ns"], 0)
            prev = worker["started_ns"]
            self.assertGreaterEqual(prev, max(i * 5_000_000, worker["released_ns"]))
            self.assertEqual(len(worker["requests"]), 5)
            for j, r in enumerate(worker["requests"]):
                sequence = [prev, r["start_ns"]]
                if j in (0, 4):
                    sequence.extend([r["dial_start_ns"], r["dial_end_ns"]])
                else:
                    self.assertNotIn("dial_start_ns", r)
                sequence.extend([r["exchange_start_ns"], r["first_response_byte_ns"], r["validated_ns"]])
                self.assertEqual(r["validated_ns"] - r["start_ns"], raw["latency_ns"][5*i+j])
                if j in (3, 4):
                    sequence.extend([r["close_start_ns"], r["close_end_ns"]])
                else:
                    self.assertNotIn("close_end_ns", r)
                self.assertEqual(sequence, sorted(sequence))
                prev = sequence[-1]
            self.assertLessEqual(prev, worker["completed_ns"])
            self.assertLessEqual(worker["completed_ns"], raw["elapsed_ns"])

    def test_rate_separates_busy_time_dials_and_kernel_arrival(self):
        r, lengths = run_client(1, 7, 4, "-rate", "1000", pause=0.05)
        self.assertEqual(lengths, {(4, True): 1, (3, False): 1})
        self.assertEqual(r["blocked_ns"][0], 0)
        self.assertGreaterEqual(r["blocked_ns"][1], 40_000_000)
        self.assertGreaterEqual(r["wire_ns"][0], 40_000_000)
        self.assertEqual([j for j, t in enumerate(r["dial_ns"]) if t], [4])
        self.assertGreater(r["cpu_ns"], 0)
        self.assertEqual(r["heartbeat_ns"], 100_000)
        self.assertGreaterEqual(2 * r["heartbeat_expirations"] * r["heartbeat_ns"], r["elapsed_ns"])
        self.assertLessEqual(r["clock_drift_ns"], 50_000)
        for j, t in enumerate(r["latency_ns"]):
            parts = [r[field + "_ns"][j] for field in ("blocked", "late", "dial", "wire", "receive")]
            self.assertGreaterEqual(min(parts), 0)
            self.assertLessEqual(sum(parts), t)
            self.assertLessEqual(j * 1_000_000 + t, r["elapsed_ns"])

    def test_spin_uses_the_cpu_and_keeps_the_schedule(self):
        share = {}
        for spin in ("true", "false"):
            r, lengths = run_client(1, 200, 100, "-rate", "1000", f"-spin={spin}")
            self.assertEqual(lengths, {(100, True): 2})
            self.assertEqual((r["event_loops"], len(r["wire_ns"])), (1, 200))
            self.assertGreaterEqual(2 * r["heartbeat_expirations"] * r["heartbeat_ns"], r["elapsed_ns"])
            share[spin] = r["cpu_ns"] / r["elapsed_ns"]
        self.assertGreater(share["true"], 2 * share["false"])

    def test_fresh_connections_are_never_preopened(self):
        r, lengths = run_client(3, 4, 1, "-rate", "1000")
        self.assertEqual(lengths, {(1, True): 12})
        self.assertEqual(len(r["dial_ns"]), 12)
        self.assertTrue(all(r["dial_ns"]))

    def test_interleaved_reconnects_and_partial_last_batch(self):
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if soft < 2100:
            resource.setrlimit(resource.RLIMIT_NOFILE, (min(2100, hard) if hard > 0 else 2100, hard))
            self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (soft, hard))
        for clients in (3, 16, 64, 256, 1024):
            with self.subTest(clients=clients):
                requests, batch = 7, 5
                r, lengths = run_client(clients, requests, batch, "-rate", "20000")
                self.assertEqual(r["event_loops"], min(clients, len(os.sched_getaffinity(0)), 2))
                expected = Counter()
                for i in range(clients):
                    first = batch - i * batch // min(batch, clients) % batch
                    dials = r["dial_ns"][i*requests:(i+1)*requests]
                    self.assertEqual([j for j, t in enumerate(dials) if t], list(range(first, requests, batch)))
                    expected[first, True] += 1
                    full, tail = divmod(requests - first, batch)
                    expected[batch, True] += full
                    if tail:
                        expected[tail, False] += 1
                self.assertEqual(expected, lengths)
                self.assertEqual(sum(expected.values()), r["connections"])

    def test_refused_connections_are_counted_once_per_client(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            for batch in (1, 4):
                result = subprocess.run([CLIENT, "-port", str(sock.getsockname()[1]), "-clients", "2",
                                         "-requests", "3", "-rate", "1000", "-batch", str(batch)],
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 1)
                raw = json.loads(result.stdout)
                self.assertEqual(len(raw["errors"]), 2)
                self.assertEqual(raw["connections"], 0)
                self.assertEqual(raw["latency_ns"], [])
