"""Check paired echo accounting independently of the measurement job."""

from contextlib import redirect_stdout
import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import paired


POLICY = paired.run.placement([0, 1, 2, 3])


def fixture():
    process = {"Affinity": "0-3", "PeakRSS": 1234}
    phase = dict(Name="binary-65536", Errors=[], Expected=4096, Success=4096, LatencyNS=[10] * 4096,
                 RPS=1024, P50NS=10, P95NS=10, P99NS=10, ServerBefore=process, ServerAfter=process,
                 ClientBefore=process, ClientAfter=process, CPUStatus="measured",
                 ServerCPUSeconds=1, ClientCPUSeconds=0, ClientNearBudget=False)
    return {"Status": "passed", "Metrics": dict(Status="passed", Sessions=64, Phases=[phase],
            ShutdownInvalid=0, ShutdownGoingAway=61, ShutdownAbrupt=3)}


class PairedTests(unittest.TestCase):
    def test_schedule(self):
        rows = list(paired.schedule(POLICY))
        self.assertEqual(len(rows), 48)
        for placement in POLICY:
            for case in ("binary-64", "binary-65536", "fragmented-text-64", "fragmented-text-65536"):
                visits = [(i, order) for budget, name, i, order in rows if (budget, name) == (placement, case)]
                self.assertEqual(visits, [(i, ("base", "head") if i % 2 else ("head", "base"))
                                          for i in range(1, 7)])

    def test_observations(self):
        row = fixture()
        phase = row["Metrics"]["Phases"][0]
        values = paired.observations(row, "binary-65536", POLICY["shared"])
        self.assertEqual(values["ServerUS"], 1e6 / 4096)
        self.assertIsNone(values["ClientUS"])
        phase["CPUStatus"] = "insufficient_window"
        other = paired.observations(row, "binary-65536", POLICY["shared"])
        self.assertIsNone(paired.compare(values, other)["ServerUS"])
        self.assertEqual(paired.compare(dict(RPS=20), dict(RPS=30))["RPS"], 50)
        for case, cpus in (("binary-64", "shared"), ("binary-65536", "split_2_2")):
            with self.assertRaises(ValueError):
                paired.observations(row, case, POLICY[cpus])
        phase["LatencyNS"].pop()
        with self.assertRaises(ValueError):
            paired.observations(row, "binary-65536", POLICY["shared"])

    def test_missing_client_flag_keeps_failed_metrics_out_of_comparison(self):
        def sample(binary, *args, **kwargs):
            row = fixture()
            if binary == "head":
                del row["Metrics"]["Phases"][0]["ClientNearBudget"]
            return row

        report = dict(cpu_model="test", base="b", head="h", ticks=100, placement=POLICY, backlog=4096, pairs=[])
        visit = ("shared", "binary-65536", 1, ("head", "base"))
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), patch.object(
                paired, "schedule", return_value=[visit]):
            binaries = dict(base="base", head="head", client="client")
            self.assertEqual(paired.measure(report, binaries, Path(tmp), sample), 1)
        pair, = report["pairs"]
        self.assertNotIn("metrics", pair["head"])
        self.assertIn("ClientNearBudget", pair["head"]["error"])
        self.assertIsNone(pair["change"])

    def test_failed_arm_invalidates_pair_in_either_order(self):
        def sample(binary, *args, **kwargs):
            return fixture() if binary == "base" else {"Status": "failed", "Error": "timeout"}

        for order in (("base", "head"), ("head", "base")):
            report = dict(cpu_model="test", base="b", head="h", ticks=100, placement=POLICY, backlog=4096, pairs=[])
            binaries = dict(base="base", head="head", client="client")
            with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), patch.object(
                    paired, "schedule", return_value=[("shared", "binary-65536", 1, order)]):
                self.assertEqual(paired.measure(report, binaries, Path(tmp), sample), 1)
                self.assertIn("0/6", (Path(tmp) / "summary.md").read_text())
                self.assertIn("timeout", (Path(tmp) / "paired.json").read_text())
            pair, = report["pairs"]
            self.assertIn("metrics", pair["base"])
            self.assertIsNone(pair["change"])

    def test_complete_cell_uses_the_base_in_both_orders(self):
        heads = [15, 5, 10, 20, 8, 12]

        def sample(binary, client, logs, arm, budget, repetition, *args, **kwargs):
            self.assertEqual(binary, arm)
            row = fixture()
            value = 10 if arm == "base" else heads[repetition - 1]
            row["Metrics"]["Phases"][0].update(P50NS=value, P95NS=value, P99NS=value, LatencyNS=[value] * 4096)
            return row

        report = dict(cpu_model="test", base="b", head="h", ticks=100, placement=POLICY, backlog=4096, pairs=[])
        visits = [v for v in paired.schedule(POLICY) if v[:2] == ("shared", "binary-65536")]
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), patch.object(
                paired, "schedule", return_value=visits):
            binaries = dict(base="base", head="head", client="client")
            self.assertEqual(paired.measure(report, binaries, Path(tmp), sample), 0)
            changes = [round(pair["change"]["P99NS"]) for pair in report["pairs"]]
            self.assertEqual(changes, [50, -50, 0, 100, -20, 20])
            summary = (Path(tmp) / "summary.md").read_text()
            self.assertIn("| shared | binary-65536 | 6/6 |", summary)
            self.assertIn("| +10.00 (-50.00 to +100.00) | 3 |", summary)


if __name__ == "__main__":
    unittest.main()
