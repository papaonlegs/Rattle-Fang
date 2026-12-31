"""Synthetic schedule and replay tests. No benchmark process is invoked."""
import importlib.util
import itertools
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("replay", Path(__file__).with_name("replay_quoted.py"))
replay = importlib.util.module_from_spec(spec)
spec.loader.exec_module(replay)
quoted = replay.quoted


def examples():
    for kind, size, pair, position, arm in quoted.schedule():
        metrics = dict(latencies_ns=list(range(1, 513)), cpu_ns=1024000, cpu_ns_per_op=2000,
                       peak_rss_kib=512, ops_per_s=500000,
                       **{f"p{p}_ns": (512*p+99)//100 for p in (50, 55, 95, 99)})
        yield dict(type="sample", phase="quoted", kind=kind, rows=size, pair=pair, position=position,
                   arm=arm, operations=512, metrics=metrics, parent_envelope_ns=2048000,
                   elapsed_ns_reconstructed_from_rate=1024000)


class Tests(unittest.TestCase):
    def test_pairs_cover_every_relative_order(self):
        plan = list(quoted.schedule())
        self.assertEqual(len(plan), 72)
        self.assertEqual(set(quoted.CELLS), set(itertools.product(("page-plain", "page-escaped"), (1, 100))))
        for cell in quoted.CELLS:
            orders = [tuple(row[4] for row in plan if row[:2] == cell and row[2] == pair)
                      for pair in range(6)]
            self.assertEqual(set(orders), set(itertools.permutations(("buffer", "reuse", "prepare"))))

    def test_replay_rejects_missing_or_biased_rows(self):
        samples = list(examples())
        replay.verify_samples(samples, [0])
        for invalid in (samples[:-1], samples + samples[:1], samples[::-1]):
            with self.assertRaises(ValueError):
                replay.verify_samples(invalid, [0])
        for key in ("p99_ns", "cpu_ns_per_op", "ops_per_s"):
            samples = list(examples())
            samples[0]["metrics"][key] += 1
            with self.assertRaises(ValueError):
                replay.verify_samples(samples, [0])


if __name__ == "__main__":
    unittest.main()
