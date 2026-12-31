"""Exercise the warm measurement protocol with synthetic durations."""

import csv
import io
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import warm


class WarmReportTests(unittest.TestCase):
    def test_positions_and_nearest_rank_for_each_format(self):
        lines = ["OPEN 12345"]
        counts = {}
        for run, method, sample, position, arm in warm.schedule():
            lines.append(f"{run} {method} {sample} {arm} {(sample + 1) * 1000000}")
            key = method, arm, position
            counts[key] = counts.get(key, 0) + 1
        self.assertEqual(lines[1:4], ["0 tree 0 forge 1000000", "0 tree 0 open 1000000",
                                      "0 tree 0 reuse 1000000"])
        self.assertEqual(len(counts), 45)
        self.assertEqual(set(counts.values()), {100})
        opened, rows = warm.decode("\n".join(lines))
        self.assertEqual(opened, 12345)
        self.assertEqual(len(rows), 4500)
        results = warm.summarize(rows)
        self.assertEqual(len(results), 45)
        for result in results:
            self.assertEqual((result["n"], result["median_ms"], result["p99_ms"]), (100, 50.5, 99.0))
        raw = io.StringIO()
        warm.write_csv(raw, [dict(format="sha1", base="first", tip="last", samples=rows)], "samples")
        samples = list(csv.DictReader(io.StringIO(raw.getvalue())))
        self.assertEqual(len(samples), 4500)
        for sample, row in zip(samples, rows, strict=True):
            self.assertEqual({key: sample[key] for key in row}, {key: str(value) for key, value in row.items()})

    def test_rejects_missing_extra_reordered_and_invalid_samples(self):
        lines = ["OPEN 50", *(f"{run} {method} {sample} {arm} 50"
                              for run, method, sample, _, arm in warm.schedule())]
        for invalid in (
            lines[1:], lines[:-1], lines + lines[-1:],
            ["OPEN 0", *lines[1:]],
            [lines[0], lines[2], lines[1], *lines[3:]],
            [lines[0], "0 tree 0 forge 0", *lines[2:]],
            [lines[0], "0 tree 0 forge NaN", *lines[2:]],
        ):
            with self.assertRaises(ValueError):
                warm.decode("\n".join(invalid))


if __name__ == "__main__":
    unittest.main()
