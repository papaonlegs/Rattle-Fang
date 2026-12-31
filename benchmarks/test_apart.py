"""The fixture uses complete synthetic results. No clocks or servers are required."""

import copy
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from collections import Counter
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apart


PLACES = {1: {"server": [2], "idle": [3], "client": [0, 1]}, 2: {"server": [2, 3], "idle": [], "client": [0, 1]}}
CAPACITIES = {(server_cpus, clients): 60000.0 for server_cpus in apart.SHARES for clients in apart.CLIENTS}


def result(runner, p99=lambda arm: 100.0):
    """A run in which every check passes, with the given P99 of the server time for each compared arm."""
    samples = []
    for arm, clients, repetition, options in apart.cases(PLACES, CAPACITIES):
        noise = 1 + 0.01 * ((repetition + runner) % 3 - 1)
        if options["kind"] == "control":
            p50, tail = {"slow-none": (20.0, 40.0), "slow-all": (30.5, 55.0), "slow-tail": (20.0, 225.0)}[arm]
        else:
            p50, tail = 25.0, p99(arm) * noise
        samples.append(dict(
            arm=arm, cell=[options["server_cpus"], clients, options["offered_share"]], repetition=repetition, kind=options["kind"],
            rate=options["rate"], logs="", status="passed", reason=None, rate_met=True, client_limits=[],
            idle_cpu_busy_share=0.02 if options["cpus"]["idle"] else None,
            values=dict(server_p50_us=p50, server_p99_us=tail, scheduled_p99_us=tail + 5, latency_p50_us=60.0, latency_p99_us=300.0,
                        late_p99_us=70.0, server_cpu_us_per_request=14.0)))
    # A report is always read from its file.
    return json.loads(json.dumps(dict(schema_version=3, matrix="apart", samples=samples, metadata=dict(
        cpu_model=f"model {runner % 2}", fang_commit="a" * 40, axum_version="0.8.9", client_version="client 1", run_id=str(runner), run_attempt="1",
        binaries={"axum": {"sha256": "b" * 64}}))))


def failed(reports):
    return [(check["name"], check["server_cpus"]) for check in apart.checks(reports) if not check["passed"]]


class PlacementTest(unittest.TestCase):
    def topology(self, cores):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for cpu, core in enumerate(cores):
            path = root / f"cpu{cpu}" / "topology"
            path.mkdir(parents=True)
            (path / "physical_package_id").write_text("0\n")
            (path / "core_id").write_text(f"{core}\n")
        return root

    def test_the_client_never_gets_a_thread_of_the_server_core(self):
        self.assertEqual(apart.placements([0, 1, 2, 3], self.topology([0, 0, 1, 1])), PLACES)
        self.assertEqual(apart.placements([0, 1, 2, 3], self.topology([0, 1, 0, 1])), {
            1: {"server": [1], "idle": [3], "client": [0, 2]}, 2: {"server": [1, 3], "idle": [], "client": [0, 2]}})

    def test_other_topologies_are_rejected(self):
        for cores in ([0, 0], [0, 1], [0, 0, 1]):
            with self.subTest(cores=cores), self.assertRaisesRegex(ValueError, "two threads"):
                apart.placements(list(range(len(cores))), self.topology(cores))

    def test_the_busy_time_leaves_out_idle_and_guest_time(self):
        stat = Path(self.enterContext(tempfile.TemporaryDirectory())) / "stat"
        stat.write_text("cpu  9 9 9 9 9 9 9 9 9 9\ncpu2 1 2 3 40 5 6 7 8 90 90\ncpu3 10 0 0 90 0 0 0 0 0 0\nintr 5\n")
        self.assertEqual(apart.cpu_times([2], stat), (27, 72))
        self.assertEqual(apart.cpu_times([2, 3], stat), (37, 172))
        self.assertEqual(apart.cpu_times([], stat), (0, 0))


class CasesTest(unittest.TestCase):
    def test_every_order_occurs_equally_often_in_each_cell(self):
        rows = list(apart.cases(PLACES, CAPACITIES))
        orders = {}
        for arm, clients, repetition, options in rows:
            orders.setdefault((options["kind"], options["server_cpus"], clients, options["offered_share"], repetition), []).append(arm)
        for kind, cell in [("compared", cell) for cells in apart.CELLS.values() for cell in cells] + [("control", apart.CONTROL_CELL)]:
            found = Counter(tuple(orders[(kind, *cell, repetition)]) for repetition in range(1, apart.REPETITIONS + 1))
            self.assertEqual(list(found.values()), [apart.REPETITIONS // 6] * 6)
        logs = Counter((options["variant"], clients, repetition, arm) for arm, clients, repetition, options in rows)
        self.assertEqual(max(logs.values()), 1)

    def test_all_servers_of_a_cell_get_the_same_load(self):
        loads = {}
        for _, clients, _, options in apart.cases(PLACES, {**CAPACITIES, (1, 16): 41234.5}):
            loads.setdefault((options["kind"], options["server_cpus"], clients, options["offered_share"]), set()).add(
                (options["rate"], options["requests"]))
            self.assertLessEqual(options["requests"] // clients, apart.MAX_REQUESTS_PER_CLIENT)
        self.assertTrue(all(len(found) == 1 for found in loads.values()))
        self.assertEqual(loads["compared", 1, 16, 65], {(26802, 65536)})
        self.assertEqual(loads["compared", 2, 16, 65], {(39000, 65536)})

    def test_controls_reach_the_server_and_the_client_spins(self):
        rows = list(apart.cases(PLACES, CAPACITIES))
        commands = {arm: apart.run.server_command("slow", options) for arm, _, _, options in rows if options["kind"] == "control"}
        self.assertEqual(commands, {arm: ["slow", option] for arm, option in apart.CONTROLS.items()})
        self.assertTrue(all(options["spin"] for *_, options in rows + list(apart.calibrations(PLACES))))


class RequestTimesTest(unittest.TestCase):
    def raw(self, **changes):
        # Two clients with two requests each, due at 0 and 2 ms, and at 1 and 3 ms.
        return dict(dict(latency_ns=[2600000, 700000, 100000, 100000], blocked_ns=[0, 600000, 0, 0], late_ns=[50000] * 4,
                         dial_ns=[0] * 4, wire_ns=[2500000, 40000, 30000, 20000], receive_ns=[50000, 10000, 20000, 30000]), **changes)

    def test_the_server_time_leaves_out_the_client(self):
        times = apart.request_times(self.raw(), 2, 1000)
        self.assertEqual((times["server_p50_us"], times["server_p99_us"]), (30.0, 2500.0))
        self.assertEqual((times["latency_p50_us"], times["latency_p99_us"]), (100.0, 2600.0))
        self.assertEqual(times["receive_p99_us"], 50.0)

    def test_a_slow_response_delays_the_next_request_of_its_client(self):
        with patch.object(apart, "quantile", side_effect=lambda ordered, permille: list(ordered)):
            times = apart.request_times(self.raw(), 2, 1000)
        # The second request is due at 2 ms, but the first response takes until 2.5 ms.
        self.assertEqual(times["scheduled_p99_us"], [20000, 30000, 540000, 2500000])

    def test_connects_count_from_the_due_time(self):
        with patch.object(apart, "quantile", side_effect=lambda ordered, permille: list(ordered)):
            times = apart.request_times(self.raw(dial_ns=[0, 0, 0, 25000]), 2, 1000)
        self.assertIn(45000, times["scheduled_p99_us"])

    def test_quantiles_use_the_nearest_rank(self):
        values = [1000 * value for value in range(1, 1001)]
        self.assertEqual([apart.quantile(values, permille) for permille in (500, 990, 999)], [500, 990, 999])
        self.assertEqual(apart.quantile([7000], 999), 7)


class CompactTest(unittest.TestCase):
    def test_only_the_first_repetition_keeps_the_request_times(self):
        raw = RequestTimesTest().raw()
        metrics = {name: 1.0 for name in ("server_cpu_us_per_request", "server_switches_per_request", "server_peak_rss_mib")}
        output = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for repetition, status in ((1, "passed"), (2, "passed"), (3, "failed")):
            logs = output / str(repetition)
            logs.mkdir()
            (logs / "measurement.json").write_text(json.dumps(raw))
            row = dict(framework="fang", clients=2, repetition=repetition, logs=logs.name, status=status, reason=None,
                       idle_cpu_busy_share=0.02,
                       diagnostic=dict(kind="compared", server_cpus=1, offered_share=65, rate=1000),
                       measurement=dict(load=dict(rate_met=True, client_limits=[], late_p99_ms=0.07)))
            with patch.object(apart.run, "latency_metrics", return_value=metrics):
                found = apart.compact(row, output)
            self.assertEqual(found["status"], status)
            # A failed sample keeps its request times for inspection.
            self.assertEqual((logs / "measurement.json").exists(), status == "failed")
            self.assertEqual((logs / "measurement.json.gz").exists(), repetition == 1)
        self.assertEqual(json.loads(gzip.decompress((output / "1" / "measurement.json.gz").read_bytes())), raw)


class ChecksTest(unittest.TestCase):
    CLIENT, COPIES, REPEATS = "the client is not the limit", "two copies of one binary do not differ", "the result repeats"

    def reports(self, count=8, **options):
        return [result(runner, **options) for runner in range(count)]

    def scale(self, reports, metric, factor, **wanted):
        """Multiply a value in the samples that have the wanted fields."""
        for runner, report in enumerate(reports):
            for row in report["samples"]:
                if all(row[name] == value for name, value in wanted.items()):
                    row["values"][metric] *= factor(runner) if callable(factor) else factor

    def test_a_clean_comparison_passes(self):
        self.assertEqual(failed(self.reports()), [])
        self.assertEqual(failed(self.reports(16)), [])
        self.assertEqual(failed(self.reports(p99=lambda arm: 130.0 if arm == "axum" else 100.0)), [])

    def test_a_busy_client_is_rejected(self):
        reports = self.reports()
        rows = apart.cell_rows(reports, (1, 64, 80))
        allowed = int(apart.LIMITED_SAMPLES * len(rows))
        for row in rows:
            row["client_limits"] = ["client-cpu"]
        for row in rows[:allowed]:
            row["client_limits"] = ["client-cpu", "late-sends"]
        self.assertEqual(failed(reports), [])
        rows[allowed]["rate_met"] = False
        self.assertEqual(failed(reports), [(self.CLIENT, 1)])

    def test_different_late_sends_are_rejected(self):
        reports = self.reports()
        self.scale(reports, "late_p99_us", 3)
        self.scale(reports, "late_p99_us", 1.09, arm="fang", cell=[2, 64, 50])
        self.assertEqual(failed(reports), [])
        self.scale(reports, "late_p99_us", 1.03, arm="fang", cell=[2, 64, 50])
        self.assertEqual(failed(reports), [(self.CLIENT, 2)])
        # Within half of the time between two requests, the load is the same.
        reports = self.reports()
        self.scale(reports, "late_p99_us", 0.1)
        self.scale(reports, "late_p99_us", 1.5, arm="fang", cell=[2, 64, 50])
        self.assertEqual(failed(reports), [])
        # An interval that includes zero does not show a difference.
        reports = self.reports()
        self.scale(reports, "late_p99_us", lambda runner: 0.6 if runner % 2 else 2.2, arm="fang", cell=[2, 64, 50])
        self.assertEqual(failed(reports), [])

    def test_different_copies_are_rejected(self):
        self.assertEqual(failed(self.reports(p99=lambda arm: 106.0 if arm == "fang-copy" else 100.0)),
                         [(self.COPIES, 1), (self.COPIES, 2)])

    def test_a_single_cell_may_differ_but_not_vary(self):
        reports = self.reports()
        self.scale(reports, "server_p99_us", 1.09, arm="fang-copy", cell=[1, 1024, 80])
        self.assertEqual(failed(reports), [])
        reports = self.reports()
        self.scale(reports, "server_p99_us", lambda runner: 0.8 if runner % 2 else 1.25, arm="fang-copy", cell=[1, 1024, 80])
        self.assertEqual(failed(reports), [(self.COPIES, 1)])

    def test_one_paused_sample_does_not_decide_a_runner(self):
        reports = self.reports()
        self.scale(reports[:1], "server_p99_us", 60.0, arm="fang-copy", cell=[1, 256, 50], repetition=2)
        self.assertEqual(failed(reports), [])
        self.assertLess(abs(apart.compared(reports, (1, 256, 50), "server_p99_us", "fang-copy")["percent"]), 0.5)

    def test_a_hidden_loss_is_rejected(self):
        for arm, metric, factor, name in (("slow-all", "server_p50_us", 0.8, "10 µs on each request"),
                                          ("slow-all", "server_p50_us", 1.3, "10 µs on each request"),
                                          ("slow-tail", "server_p99_us", 0.4, "200 µs on every 50th request")):
            reports = self.reports()
            self.scale(reports, metric, factor, arm=arm)
            with self.subTest(arm=arm, factor=factor):
                self.assertEqual(failed(reports), [(f"a known loss is visible: {name}", None)])

    def test_the_result_needs_several_different_runners(self):
        for count in (7, 17):
            self.assertEqual(failed(self.reports(count)), [(self.REPEATS, 1), (self.REPEATS, 2)])
        reports = self.reports()
        for report in reports:
            report["metadata"]["cpu_model"] = "one model"
        self.assertEqual(failed(reports), [(self.REPEATS, 1), (self.REPEATS, 2)])

    def test_missing_samples_do_not_pass(self):
        reports = self.reports()
        for report in reports:
            report["samples"] = []
        self.assertEqual(len(failed(reports)), len(apart.checks(reports)))

    def test_the_change_has_an_interval_over_the_runners(self):
        reports = [result(runner, p99=lambda arm, runner=runner: 100.0 + (10 + runner if arm == "fang" else 0)) for runner in range(8)]
        found = apart.compared(reports, (1, 16, 65), "server_p99_us")
        self.assertEqual((found["runners"], found["higher"]), (8, 8))
        self.assertAlmostEqual(found["percent"], 13.5, delta=0.1)
        self.assertTrue(10 < found["low"] < found["percent"] < found["high"] < 17)
        # A failed sample leaves out only its own pair.
        broken = copy.deepcopy(reports)
        row = next(row for row in broken[0]["samples"] if (row["arm"], row["cell"]) == ("axum", [1, 16, 65]))
        row["status"], row["values"]["server_p99_us"] = "failed", 1.0
        again = apart.compared(broken, (1, 16, 65), "server_p99_us")
        self.assertEqual(again["runners"], 8)
        self.assertAlmostEqual(again["percent"], found["percent"], delta=0.2)


class PoolTest(unittest.TestCase):
    def pool(self, reports):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        paths = []
        for index, report in enumerate(reports):
            paths.append(root / f"{index}.json")
            paths[-1].write_text(json.dumps(report))
        apart.pool(root / "summary.md", paths)
        return (root / "summary.md").read_text()

    def test_the_summary_has_every_cell_and_check(self):
        text = self.pool([result(runner) for runner in range(8)])
        self.assertEqual(sum(line.startswith("| 16 |") for line in text.splitlines()), sum(map(len, apart.SHARES.values())))
        self.assertEqual(text.count("All checks pass for this table."), 2)
        self.assertEqual(text.count("busy for 2.0% of a sample at the median and 2.0% at most"), 1)
        self.assertNotIn("not passed", text)
        self.assertNotIn("One run is not enough", text)
        one = self.pool([result(0)])
        self.assertIn("One run is not enough", one)
        self.assertEqual(one.count("Do not use this table"), 2)

    def test_a_failed_check_marks_only_its_table(self):
        reports = [result(runner) for runner in range(8)]
        for row in apart.cell_rows(reports, (2, 256, 65)):
            row["client_limits"] = ["late-sends"]
        text = self.pool(reports)
        self.assertEqual((text.count("All checks pass"), text.count("Do not use this table")), (1, 1))
        self.assertLess(text.index("All checks pass"), text.index("Do not use this table"))

    def test_results_that_do_not_belong_together_are_rejected(self):
        for change, message in ((lambda report: report["metadata"].update(fang_commit="c" * 40), "same servers"),
                                (lambda report: report["metadata"].update(client_version="client 2"), "same servers"),
                                (lambda report: report["metadata"].update(run_id="0"), "listed twice"),
                                (lambda report: report.update(matrix="rate"), "same servers")):
            other = result(1)
            change(other)
            with self.assertRaisesRegex(ValueError, message):
                self.pool([result(0), other])


if __name__ == "__main__":
    unittest.main()
