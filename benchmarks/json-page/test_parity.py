"""Pure checks for the fresh borrowed-page fixture and sample schedule."""
import csv
import importlib.util
import io
import itertools
import json
from pathlib import Path
import unittest
from uuid import UUID

spec = importlib.util.spec_from_file_location("replay", Path(__file__).with_name("replay_parity.py"))
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)
parity = replay.parity


class Tests(unittest.TestCase):
    def test_short_batches_normalize_cpu_and_rate_only(self):
        metrics = dict(cpu_ns_per_op=1600, ops_per_s=400, p99_ns=2100, peak_rss_kib=512)
        samples = {(kind, rows, pair, arm): metrics for kind, rows, pair, _, arm in parity.schedule()}
        output = io.StringIO()
        replay.write_csv(samples, output)
        for row in csv.DictReader(io.StringIO(output.getvalue())):
            batch = {"0": 256, "1": 16, "100": 1}[row["rows"]]
            self.assertEqual(int(row["documents_per_operation"]), batch)
            self.assertEqual(float(row["median_cpu_ns_per_doc"]), 1600 / batch)
            self.assertEqual(float(row["median_docs_per_s"]), 400 * batch)
            self.assertEqual(float(row["median_p99_ns_per_operation"]), 2100)

    def test_matched_borrowed_fields(self):
        for kind in ("page-plain", "page-escaped"):
            self.assertEqual(parity.expected_page(kind, 0), b"[]")
            encoded = parity.expected_page(kind, 100)
            rows = json.loads(encoded)
            self.assertEqual(json.loads(parity.expected_page(kind, 1)), rows[:1])
            self.assertEqual(len({UUID(row["id"]) for row in rows}), 100)
            self.assertEqual(len({UUID(row["host"]["id"]) for row in rows}), 1)
            self.assertNotIn(b"\\u0000", encoded)
            self.assertEqual(b"\\u0001" in encoded, kind == "page-escaped")
            self.assertEqual(b"\\u000a" in encoded, kind == "page-escaped")
            for index, row in enumerate(rows):
                self.assertEqual(row["idx"], index)
                self.assertEqual(row["timestamp"], 1_700_000_000_000_000_000 + index)
                self.assertEqual(row["host"]["name"], "")
                self.assertEqual(len(row["data"]["data"].encode("utf-8")), 750)
        for args in (("bad", 0), ("page-plain", 2), ("page-escaped", -1)):
            with self.assertRaises(ValueError):
                parity.expected_page(*args)

    def test_balanced_pairs(self):
        jobs = list(parity.schedule())
        self.assertEqual(jobs, list(replay.schedule()))
        self.assertEqual(len(set(jobs)), 108)
        self.assertEqual(len(jobs), 108)
        cells = set(itertools.product(("page-plain", "page-escaped"), (0, 1, 100)))
        for cell in cells:
            orders = []
            for pair in range(6):
                group = [job for job in jobs if job[:3] == (*cell, pair)]
                self.assertEqual([job[3] for job in group], [0, 1, 2])
                orders.append(tuple(job[4] for job in group))
            self.assertEqual(set(orders), set(itertools.permutations(("buffer", "fixed", "nested"))))

    def test_replay_rejects_inconsistent_metrics(self):
        metrics = dict(latencies_ns=list(range(1, 513)), cpu_ns=1024000, cpu_ns_per_op=2000,
                       peak_rss_kib=512, ops_per_s=500000,
                       **{f"p{p}_ns": (512*p+99)//100 for p in (50, 55, 95, 99)})
        row = dict(parent_envelope_ns=2048000, elapsed_ns_reconstructed_from_rate=1024000)
        replay.verify_sample(dict(row, metrics=metrics), [0])
        for key in ("p50_ns", "p55_ns", "p95_ns", "p99_ns", "cpu_ns_per_op", "ops_per_s"):
            altered = dict(metrics)
            altered[key] += 1
            with self.assertRaises(ValueError):
                replay.verify_sample(dict(row, metrics=altered), [0])
        for raw in ([0] + list(range(2, 513)), list(range(1, 512)), [1] * 512):
            with self.assertRaises(ValueError):
                replay.verify_sample(dict(row, metrics=dict(metrics, latencies_ns=raw)), [0])


if __name__ == "__main__":
    unittest.main()
