"""Check accounting and corrupt trials without a live executor."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("intervals", Path(__file__).with_name("intervals.py"))
intervals = importlib.util.module_from_spec(spec)
spec.loader.exec_module(intervals)


def decode(header, jobs, phase="burst"):
    lines = [header.encode(), *(str(job).encode() for job in jobs)]
    return intervals.parse(iter(lines), phase, 1, 1500, 2048)


class Trial(unittest.TestCase):
    def test_tail_and_full_retries_are_separate(self):
        row = decode("PHASE 256 254 5 100 0 0", ["1 45 90 2", "7 25 120 0"])
        self.assertEqual((row["offers"], row["accepted"], row["refused"]), (256, 2, 254))
        self.assertEqual((row["retries_per_offer"], row["refused_retries"]), (5 / 256, 3))
        self.assertEqual((row["completed"], row["active_completed"], row["drained"]), (2, 1, 1))
        self.assertEqual((row["p99_ns"], row["drain_ns"], row["cpu_ns_per_completion"]), (45, 20, 750))
        self.assertEqual((row["retried_p99_ns"], row["immediate_p99_ns"]), (45, 25))

    def test_protocol_errors_fail(self):
        header = "PHASE 256 254 5 100 0 0"
        for second in ("1 25 120 0", "7 25 24 0", "7 25 120 4", "256 25 120 0"):
            with self.assertRaises(ValueError):
                decode(header, ["1 45 90 2", second])
        with self.assertRaises(ValueError):
            decode(header, [], "steady")
        with self.assertRaises(ValueError):
            decode("PHASE 65536 65000 0 2048000000 0 0", [], "sustained")
        with self.assertRaises(ValueError):
            decode("PHASE 256 215 0 100 0 0", [f"{i} 30 180 0" for i in range(41)])


if __name__ == "__main__":
    unittest.main()
