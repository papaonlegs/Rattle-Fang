"""Tests for benchmarks/strike/compare.py. They are here so that the harness test pattern of the workflows finds them."""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_run import fake_client

SPEC = importlib.util.spec_from_file_location("strike_compare", Path(__file__).parent / "strike" / "compare.py")
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

CLIENTS = 16
PER_CLIENT = compare.REQUESTS // CLIENTS
ELAPSED = 1_000_000


def client_raw(**change):
    """The output of the client for one measured keep-alive sample."""
    return dict(dict(elapsed_ns=ELAPSED, connections=CLIENTS * PER_CLIENT // 16, latency_ns=[1000] * compare.REQUESTS,
                     errors=[]), **change)


def without(name):
    raw = client_raw()
    del raw[name]
    return raw


def latencies(value):
    return client_raw(latency_ns=[value] + [1000] * (compare.REQUESTS - 1))


class ClientSummaryTests(unittest.TestCase):
    def setUp(self):
        self.cpus = sorted(os.sched_getaffinity(0))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def phase(self, raw, code=0):
        client = self.root / "client"
        client.write_text(f"#!{sys.executable}\nprint({json.dumps(raw)!r})\nraise SystemExit({code})\n")
        client.chmod(0o755)
        return compare.phase(client, 1, "json", CLIENTS, PER_CLIENT, 16, self.cpus, self.root, "measurement")

    def sample(self, measured, repetition):
        client, server = self.root / "client", self.root / "server"
        fake_client(client, measured, compare.REQUESTS)
        server.write_text(f"#!{sys.executable}\nimport sys\nprint('READY 8080', flush=True)\nsys.stdin.read()\n")
        server.chmod(0o755)
        with patch.object(compare, "backlog", return_value=4096), patch.object(compare, "ready", wraps=compare.ready) as ready:
            row = compare.sample(server, client, self.root / f"sample-{repetition}", "fang", "shared", "json", "keep-alive",
                                 CLIENTS, repetition, self.cpus, self.cpus, os.sysconf("SC_CLK_TCK"), 4096)
        self.assertTrue(ready.call_args.args[0].stdin.closed)
        return row

    def test_a_complete_summary_is_measured(self):
        result = self.phase(client_raw())
        self.assertEqual((result["status"], result["validated"], result["connections"]), ("passed", compare.REQUESTS, 1024))
        self.assertAlmostEqual(result["rps"], compare.REQUESTS * 1e9 / ELAPSED)
        self.assertEqual(result["p99_ms"], 0.001)

    def test_malformed_summaries_are_rejected_before_statistics(self):
        cases = [("not an object", []), ("not an object", None)]
        cases += [(name, without(name)) for name in ("elapsed_ns", "connections", "latency_ns", "errors")]
        cases += [("elapsed_ns", client_raw(elapsed_ns=value)) for value in (None, True, 0, -1, 1e6, "1000000")]
        cases += [("connections", client_raw(connections=value)) for value in (None, True, -1, 1024.0, "1024")]
        cases += [("latency_ns", latencies(value)) for value in (None, True, -1, 1000.0, float("nan"), "1000", ELAPSED + 1)]
        cases += [("latency_ns", client_raw(latency_ns=None)), ("errors", client_raw(errors=None)), ("errors", client_raw(errors=[1]))]
        # Too few and too many samples without an error, and connections that do not fit them.
        cases += [("successes", client_raw(latency_ns=[1000] * count)) for count in (0, compare.REQUESTS - 1, compare.REQUESTS + 1)]
        cases += [("connections for", client_raw(connections=count)) for count in (1023, 1025)]
        with patch.object(compare, "percentile", side_effect=AssertionError("statistics of an invalid summary")):
            for index, (reason, raw) in enumerate(cases):
                with self.subTest(index=index, reason=reason), \
                        self.assertRaisesRegex(ValueError, f"^invalid client result: .*{reason}") as caught:
                    self.phase(raw)
                self.assertLess(len(str(caught.exception)), 200)

    def test_request_errors_keep_their_counts_but_do_not_pass(self):
        raw = client_raw(latency_ns=[1000] * (compare.REQUESTS - 1), errors=["reset"])
        result = self.phase(raw, code=1)
        self.assertEqual([result[name] for name in ("status", "validated", "errors", "exit")],
                         ["failed", compare.REQUESTS - 1, ["reset"], 1])
        self.assertNotIn("rps", result)

    def test_a_complete_summary_fails_with_an_exit_code_or_a_heartbeat(self):
        for change, code in (({}, 1), ({"heartbeat_ns": 100000}, 0), ({"heartbeat_error": "broken timer"}, 0)):
            with self.subTest(change=change, code=code):
                result = self.phase(client_raw(**change), code)
                self.assertEqual(result["status"], "failed")
                self.assertNotIn("rps", result)

    def test_rejected_summaries_do_not_enter_the_report(self):
        # Two rejected samples, then a valid one from the same harness process.
        outputs = (json.dumps(latencies(True)), '{"elapsed_ns": 1', None)
        rows = [self.sample(measured, repetition) for repetition, measured in enumerate(outputs)]
        self.assertEqual([row["status"] for row in rows], ["failed", "failed", "passed"], rows)
        self.assertEqual(rows[0]["error"], "invalid client result: latency_ns")
        for row, measured in zip(rows[:2], outputs):
            self.assertNotIn("measurement", row)
            logs = self.root / f"sample-{row['repetition']}"
            self.assertEqual((logs / "measurement.json").read_text(), measured + "\n")
            self.assertEqual(json.loads((logs / "sample.json").read_text())["error"], row["error"])
        report = compare.summary(rows, dict(fang_commit="test", strike_commit="test", cpu_model="test", placement=["shared"]))
        self.assertIn("| shared | json | keep-alive | 16 | Fang (proof-enabled O3) | 1/3 | 16384000 |", report)
        self.assertIn("rep 0: invalid client result: latency_ns", report)
        self.assertIn("Passed 1/3 executed samples.", report)


if __name__ == "__main__":
    unittest.main()
