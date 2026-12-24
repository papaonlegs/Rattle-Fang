import contextlib
import copy
import inspect
import io
import json
import math
import random
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import controlled
import run


BASE, HEAD = "a" * 40, "b" * 40


def phase(requests, connections):
    return dict(status="passed", successes=requests, errors=0, unattempted=0, expected_requests=requests, connections=connections,
                expected_connections=connections, client_exit_code=0)


def measurement(rate=100_000.0, tail=0.0, ticks=123):
    return dict(
        phase(controlled.REQUESTS, controlled.REQUESTS // 16), requests_per_second=rate,
        elapsed_seconds=controlled.REQUESTS / rate, requests_ge_1s=0,
        latency_ms=dict(average=1.0, p50=1e5 / rate, p95=2e5 / rate + tail, p99=3e5 / rate),
        server_cpu_window=dict(seconds=2.0, delta_ticks=ticks, ticks_per_second=100),
        server_context_switches=dict(before=run.observed(1), after=run.observed(2)),
        client_cpu=dict(seconds=1.02))


class Runner:
    """Stand in for the sampler. The rate of a sample may depend on everything that ran before it. Like real samples,
    no two have the same P95, and neither have two runs with other pauses."""

    def __init__(self, rate=lambda arm, previous, index: 100_000.0, change=None, pause=1.0, ticks=lambda arm, repetition: 123):
        self.rate, self.change, self.pause, self.ticks, self.time, self.arms, self.cases = rate, change, pause, ticks, 0.0, [], []

    def clock(self):
        return self.time

    def sample(self, arm, workload, clients, mode, repetition, binaries, output, env, options):
        rate = self.rate(arm, self.arms[-1] if self.arms else None, len(self.arms))
        self.arms.append(arm)
        self.cases.append((workload, clients, mode, options, env["GOMAXPROCS"]))
        self.time += self.pause + controlled.REQUESTS / rate
        ticks = self.ticks(arm, repetition)
        row = dict(framework=arm, workload=workload, clients=clients, mode=mode, repetition=repetition, status="passed",
                   reason=None, logs=f"{options['variant']}-{workload}-{mode}-{clients}-{repetition}-{arm}",
                   max_requests_per_connection=16, server_exit_code=0, server_cpu_percent=run.observed(100 * ticks / 100 / 2.0),
                   readiness=phase(1, 1), warmup={16: phase(1024, 64), 256: phase(1024, 256), 1024: phase(4096, 1024)}[clients],
                   measurement=measurement(rate, (64_000 * self.pause + len(self.arms)) / 1e6, ticks),
                   server_peak_rss_bytes=run.observed(20 * 2**20), diagnostic=options)
        if self.change:
            self.change(len(self.arms), row)
        return row


def new_report():
    images = {arm: dict(bytes=1, sha256=controlled.build_of(arm)) for arm in controlled.ARMS}
    return dict(schema_version=controlled.SCHEMA, matrix="controlled", status="incomplete", reason=None, samples=[], coverage=None,
                comparison=None, settings=controlled.settings(), metadata=dict(
                    revisions=dict(base=BASE, head=HEAD), cpu_model="Processor A", cpu_affinity=[0, 1, 2, 3], run_id="1",
                    run_attempt="1", runner_image="1", uname=dict(release="kernel 1"), identical_builds=False,
                    harness=dict.fromkeys(controlled.HARNESS, "digest"), binaries=dict(images, client=dict(bytes=1, sha256="client"))))


def execute(runner, **options):
    report = new_report()
    with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
        code = controlled.measure(report, {}, Path(directory), runner.sample, runner.clock, **options)
        stored = json.loads((Path(directory) / "controlled-results.json").read_text())
        text = (Path(directory) / "summary.md").read_text()
        lines = Path(directory) / "progress.jsonl"
        progress = [json.loads(line) for line in lines.read_text().splitlines()] if lines.exists() else []
    assert stored == json.loads(json.dumps(report))
    assert [row["logs"] for row in progress] == [row["logs"] for row in report["samples"]]
    return code, report, text


def change_of(report, name="head_base", metric="requests_per_second"):
    return report["comparison"]["overall"][metric][name]


class OrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, cls.report, cls.text = execute(Runner())
        cls.rows = cls.report["samples"]

    def test_schedule_has_equal_volume_and_the_latency_settings(self):
        runner = Runner()
        execute(runner)
        self.assertEqual(self.code, 0)
        self.assertEqual(len(self.rows), 16 * 6 * 4 + 16)
        self.assertEqual(Counter(row["framework"] for row in self.rows if not row["lead_in"]), dict.fromkeys(controlled.ARMS, 96))
        self.assertEqual({(workload, clients) for workload, clients, *_ in runner.cases},
                         {(workload, clients) for workload in ("plaintext", "json") for clients in (16, 256, 1024)})
        routine = [case for case in run.latency_cases(("fang",)) if case[3] == "keep-alive"]
        for _, _, mode, options, processors in runner.cases:
            self.assertEqual((mode, processors), ("keep-alive", "4"))
            self.assertEqual(dict(options, variant="latency"), routine[0][-1])

    def test_every_cell_is_balanced_by_position_and_predecessor(self):
        # Count from the plain list of what ran, without the harness's own order records.
        positions, within, borders, builds = Counter(), Counter(), Counter(), Counter()
        place = 0
        for before, row in zip(self.rows, self.rows[1:]):
            cell = (row["workload"], row["clients"])
            if row["lead_in"]:
                self.assertEqual((before["workload"], before["clients"]), controlled.CELLS[-1])
                self.assertEqual(before["repetition"] + 1, row["repetition"])
                continue
            inside = not before["lead_in"] and (before["workload"], before["clients"]) == cell
            place = place + 1 if inside else 1
            square = (row["repetition"] - 1) // 4
            positions[cell, square, row["framework"], place] += 1
            (within if inside else borders)[cell, square, row["framework"], before["framework"]] += 1
            builds[cell, square, row["framework"][:4], before["framework"][:4]] += 1
        self.assertEqual((len(positions), set(positions.values())), (6 * 4 * 16, {1}))
        self.assertEqual((len(within), set(within.values())), (6 * 4 * 12, {1}))
        self.assertTrue(all(arm != other for _, _, arm, other in within))
        self.assertEqual((len(borders), set(borders.values())), (6 * 4 * 4, {1}))
        self.assertTrue(all(arm != other and arm[:4] == other[:4] for _, _, arm, other in borders))
        # Within one square of a cell, each build follows each build four times.
        self.assertEqual((len(builds), set(builds.values())), (6 * 4 * 4, {4}))

    def test_each_repetition_starts_with_one_marked_lead_in(self):
        leads = [index for index, row in enumerate(self.rows) if row["lead_in"]]
        self.assertEqual(leads, [index * 25 for index in range(16)])
        self.assertTrue(all(self.rows[index]["logs"].startswith("lead-in-") for index in leads))
        self.assertEqual((self.rows[0]["order"]["transition"], self.rows[0]["order"]["follows"]), ("first", None))
        for index in leads:
            follows = self.rows[index + 1]["order"]["follows"]
            self.assertTrue(follows["lead_in"])
            self.assertEqual(follows["framework"], self.rows[index]["framework"])
            self.assertIn("metrics", self.rows[index])

    def test_report_records_sequence_position_predecessor_and_coverage(self):
        self.assertEqual([row["order"]["sequence"] for row in self.rows], list(range(1, 401)))
        self.assertEqual([row["order"]["position"] for row in self.rows[1:9]], [1, 2, 3, 4] * 2)
        names = ("framework", "workload", "clients", "repetition", "lead_in")
        for before, row in zip(self.rows, self.rows[1:]):
            self.assertEqual(row["order"]["follows"], {name: before[name] for name in names})
            same = all(row[name] == before[name] for name in names[1:])
            self.assertEqual(row["order"]["transition"], "within-cell" if same else "between-cells")

    def test_coverage_is_balanced_within_a_cell_and_not_between_cells(self):
        self.assertEqual(len(self.report["coverage"]), 24)
        for entry in self.report["coverage"]:
            arm = entry["framework"]
            twin = next(other for other in controlled.ARMS if other != arm and other[:4] == arm[:4])
            self.assertEqual(entry["positions"], [4, 4, 4, 4])
            self.assertEqual(entry["within_cell"], {other: 4 * (other != arm) for other in controlled.ARMS})
            # Only the other copy of the same build comes before a cell: on another cell, or as a lead-in.
            only_twin = {other: 4 * (other == twin) for other in controlled.ARMS}
            first = (entry["workload"], entry["clients"]) == controlled.CELLS[0]
            self.assertEqual((entry["after_lead_in"], entry["after_another_cell"]),
                             (only_twin, dict.fromkeys(only_twin, 0)) if first else (dict.fromkeys(only_twin, 0), only_twin))
        self.assertIn("Between cells the order is not balanced", self.text)
        self.assertIn("not 384 independent observations", self.text)

    def rejected(self, change):
        rows = copy.deepcopy(self.rows)
        rows = change(rows) or rows
        with self.assertRaises(ValueError):
            controlled.check_order(rows)

    def test_order_check_rejects_every_kind_of_imbalance(self):
        def swap(first, second):
            def change(rows):
                for name in ("started_seconds", "finished_seconds"):
                    rows[first][name], rows[second][name] = rows[second][name], rows[first][name]
            return change

        def relabel(index, **values):
            return lambda rows: rows[index].update(values)

        controlled.check_order(copy.deepcopy(self.rows))
        self.rejected(swap(2, 3))
        self.rejected(swap(4, 5))
        self.rejected(swap(0, 1))
        self.rejected(swap(25, 26))
        self.rejected(lambda rows: rows[:-1])
        self.rejected(lambda rows: rows[1:])
        self.rejected(lambda rows: rows[:25] + rows[26:])
        self.rejected(lambda rows: rows[:100])
        self.rejected(lambda rows: [row for row in rows if row["clients"] != 16])
        self.rejected(lambda rows: [*rows, dict(rows[-1], started_seconds=999.0, finished_seconds=1000.0)])
        self.rejected(lambda rows: [*rows, dict(rows[0], logs="extra", started_seconds=999.0, finished_seconds=1000.0)])
        self.rejected(relabel(1, framework="head-1"))
        self.rejected(relabel(0, framework="head-2"))
        self.rejected(relabel(0, framework=self.rows[1]["framework"]))
        self.rejected(relabel(0, lead_in=False))
        self.rejected(relabel(0, clients=16))
        self.rejected(relabel(0, repetition=2))
        self.rejected(relabel(3, finished_seconds=self.rows[4]["started_seconds"] + 0.5))

    def test_whole_blocks_out_of_place_are_rejected(self):
        def reorder(order):
            def change(rows):
                times = [(row["started_seconds"], row["finished_seconds"]) for row in rows]
                rows = [rows[index] for index in order]
                for row, (start, finish) in zip(rows, times):
                    row.update(started_seconds=start, finished_seconds=finish)
                return rows
            return change

        indices = list(range(400))
        # Two cells of a repetition, then two repetitions without and with their lead-in samples.
        self.rejected(reorder(indices[:1] + indices[5:9] + indices[1:5] + indices[9:]))
        self.rejected(reorder(indices[:1] + indices[26:50] + indices[25:26] + indices[1:25] + indices[50:]))
        # Whole repetitions may trade places: each still starts with its own lead-in.
        rows = reorder(indices[25:50] + indices[:25] + indices[50:])(copy.deepcopy(self.rows))
        controlled.check_order(rows)


class ComparisonTests(unittest.TestCase):
    def test_equal_builds_show_no_change_and_a_real_change_is_recovered(self):
        _, report, _ = execute(Runner())
        for name in controlled.CONTRASTS:
            self.assertAlmostEqual(change_of(report, name)["percent"], 0)
        _, report, text = execute(Runner(lambda arm, previous, index: 99_000.0 if arm.startswith("head") else 100_000.0))
        self.assertAlmostEqual(change_of(report)["percent"], -1.0)
        self.assertEqual(change_of(report)["higher"], 0)
        self.assertAlmostEqual(change_of(report, metric="p99_ms")["percent"], 100 * (1 / 0.99 - 1))
        for name in ("base_copies", "head_copies"):
            self.assertAlmostEqual(change_of(report, name)["percent"], 0)
        self.assertIn("-1.00%", text)
        for cell in report["comparison"]["cells"]:
            self.assertAlmostEqual(cell["changes"]["requests_per_second"]["head_base"]["percent"], -1.0)
            self.assertEqual(cell["values"]["head"]["requests_per_second"]["median"], 99_000)

    def test_what_the_previous_sample_leaves_behind_cancels(self):
        def carry(arm, previous, index):
            return 100_000.0 * (0.95 if previous and previous.startswith("head") else 1.0)

        _, report, _ = execute(Runner(carry))
        for name in controlled.CONTRASTS:
            self.assertAlmostEqual(change_of(report, name)["percent"], 0)
        # Rotation alone keeps the neighbors: except where a repetition starts, the base follows the head.
        previous, rates = None, {"fang": [], BASE: []}
        for arm, *_ in run.latency_cases(("fang", BASE, "gin", "axum")):
            if arm in rates:
                rates[arm].append(0.95 if previous == "fang" else 1.0)
            previous = arm
        self.assertEqual((Counter(rates["fang"]), Counter(rates[BASE])), ({1.0: 96}, {0.95: 94, 1.0: 2}))

    def test_steady_drift_and_position_effects_cancel(self):
        _, report, _ = execute(Runner(lambda arm, previous, index: 100_000.0 * math.exp(-0.001 * index)))
        for name in controlled.CONTRASTS:
            self.assertAlmostEqual(change_of(report, name)["percent"], 0)
        positions = (0.9, 1.0, 1.1, 1.3)
        _, report, _ = execute(Runner(lambda arm, previous, index: 100_000.0 * positions[(index - 1) % 25 % 4]))
        for name in controlled.CONTRASTS:
            self.assertAlmostEqual(change_of(report, name)["percent"], 0)

    def test_lead_in_samples_never_enter_the_comparison(self):
        _, plain, _ = execute(Runner())
        _, report, _ = execute(Runner(lambda arm, previous, index: 1.0 if index % 25 == 0 else 100_000.0))
        self.assertEqual(report["comparison"], plain["comparison"])
        self.assertEqual(report["samples"][25]["metrics"]["requests_per_second"], 1.0)

    def test_every_repetition_keeps_its_own_changes(self):
        noise = random.Random(485)
        _, report, _ = execute(Runner(lambda arm, previous, index: 100_000.0 * math.exp(noise.gauss(0, 0.03))))
        deltas = report["comparison"]["repetitions"]
        self.assertEqual(len({(d["workload"], d["clients"], d["repetition"]) for d in deltas}), 96)
        rows = {(r["workload"], r["clients"], r["repetition"], r["framework"]): r["metrics"]["p99_ms"]
                for r in report["samples"] if not r["lead_in"]}
        for delta in deltas:
            key = (delta["workload"], delta["clients"], delta["repetition"])
            self.assertAlmostEqual(delta["change_percent"]["p99_ms"]["base_copies"],
                                   100 * (rows[(*key, "base-2")] / rows[(*key, "base-1")] - 1))
            self.assertAlmostEqual(delta["change_percent"]["p99_ms"]["head_base"], 100 * (math.sqrt(
                rows[(*key, "head-1")] * rows[(*key, "head-2")] / rows[(*key, "base-1")] / rows[(*key, "base-2")]) - 1))
        overall = change_of(report)
        self.assertEqual(overall["count"], 16)
        self.assertTrue(overall["low"] < overall["percent"] < overall["high"])

    def test_cpu_shares_and_stalled_requests_are_shown_per_build(self):
        def stall(count, row):
            if row["framework"] == "head-2" and (row["workload"], row["clients"], row["repetition"]) == ("json", 256, 7):
                row["measurement"]["requests_ge_1s"] = 3
            if row["diagnostic"]["variant"] == "lead-in":
                row["measurement"]["requests_ge_1s"] = 50

        _, report, text = execute(Runner(change=stall))
        for cell in report["comparison"]["cells"]:
            hit = (cell["workload"], cell["clients"]) == ("json", 256)
            self.assertEqual(cell["requests_ge_1s"], dict(base=0, head=3 if hit else 0))
            # 1.23 s and 1.02 s of CPU time during 0.65536 s of requests on four CPUs.
            self.assertAlmostEqual(cell["values"]["base"]["server_cpu_share"]["median"], 1.23 / 2.62144)
            self.assertAlmostEqual(cell["values"]["base"]["client_cpu_share"]["median"], 1.02 / 2.62144)
        self.assertEqual(sum(line.endswith("| 47% | 39% | 3 |") for line in text.splitlines()), 1)
        self.assertEqual(sum(line.endswith("| 47% | 39% | 0 |") for line in text.splitlines()), 11)

    def test_interval_table_covers_repetitions_and_runs(self):
        self.assertIn(controlled.REPETITIONS - 1, controlled.T95)
        self.assertLessEqual(set(range(1, controlled.RUN_LIMIT)), set(controlled.T95))

    def test_interval_of_known_values(self):
        value = controlled.estimate([0.01, 0.03])
        self.assertAlmostEqual(value["mean_log_ratio"], 0.02)
        self.assertAlmostEqual(math.log1p(value["high"] / 100), 0.02 + 12.706 * 0.01)
        self.assertEqual((value["count"], value["higher"]), (2, 2))

    def test_reading_of_every_kind_of_interval(self):
        # The same interval of a rate and of a cost, where higher is worse.
        for low, high, words in (
                (-2.0, -0.1, "worse"), (0.1, 2.0, "better"), (-0.9, 0.2, "no change shown"), (0.0, 0.0, "no change shown"),
                (-1.0, 0.2, "**inconclusive**"), (-3.0, 4.0, "**inconclusive**"), (-0.2, 5.0, "no change shown")):
            with self.subTest(low=low, high=high):
                self.assertTrue(controlled.reading(dict(low=low, high=high), 1).startswith(words))
                self.assertTrue(controlled.reading(dict(low=-high, high=-low), -1).startswith(words))

    def test_wide_intervals_are_inconclusive_and_moving_controls_are_named(self):
        noise = random.Random(485)
        _, _, text = execute(Runner(lambda arm, previous, index: 100_000.0 * math.exp(noise.gauss(0, 0.1))))
        self.assertIn("**Req/s:** **inconclusive**", text)
        _, _, text = execute(Runner(lambda arm, previous, index: 98_000.0 if arm == "base-2" else 100_000.0))
        self.assertIn("Req/s, A/A: base copies: this control misses zero", text)
        self.assertNotIn("Req/s, A/A: head copies: this control misses zero", text)

    def test_comparison_needs_exactly_one_sample_per_arm(self):
        _, report, _ = execute(Runner())
        rows = report["samples"]
        for broken in (rows[:-1], [*rows, dict(rows[-1])], [*rows[:-1], dict(rows[-1], framework="other")]):
            with self.assertRaises(ValueError):
                controlled.compare(broken)


class FailureTests(unittest.TestCase):
    def fails(self, change, at=30):
        runner = Runner(change=lambda count, row: change(row) if count == at else None)
        code, report, text = execute(runner)
        self.assertEqual((code, report["status"], report["comparison"]), (1, "failed", None))
        self.assertEqual(len(report["samples"]), at)
        self.assertEqual(report["samples"][-1]["status"], "failed")
        self.assertIn("**No comparison.**", text)
        self.assertIn("`progress.jsonl` holds every sample", text)
        for absent in ("A/B", "measured samples"):
            self.assertNotIn(absent, text)
        return report

    def test_failed_sample_ends_the_run_without_a_comparison(self):
        for at in (1, 2, 400):
            report = self.fails(lambda row: row.update(status="failed", reason="measured workload failed", measurement=None), at)
            self.assertIn("measured workload failed", report["reason"])

    def test_missing_or_invalid_values_fail_the_sample(self):
        def edit(path, value):
            def change(row):
                target = row
                for name in path[:-1]:
                    target = target[name]
                target[path[-1]] = value
            return change

        for path, value in (
                (("measurement",), None), (("measurement", "requests_per_second"), None),
                (("measurement", "requests_per_second"), math.nan), (("measurement", "latency_ms", "p99"), 0),
                (("measurement", "latency_ms"), None), (("measurement", "server_cpu_window", "delta_ticks"), None),
                (("measurement", "server_cpu_window", "delta_ticks"), 0), (("measurement", "elapsed_seconds"), None),
                (("measurement", "client_cpu", "seconds"), 0), (("measurement", "client_cpu", "seconds"), math.nan),
                (("measurement", "client_cpu", "seconds"), math.inf), (("measurement", "successes"), controlled.REQUESTS - 1),
                (("measurement", "errors"), 1), (("measurement", "unattempted"), 1), (("measurement", "requests_ge_1s"), -1),
                (("measurement", "requests_ge_1s"), controlled.REQUESTS + 1), (("measurement", "requests_ge_1s"), 0.5),
                (("measurement", "requests_ge_1s"), None), (("measurement", "requests_ge_1s"), False),
                # Values that contradict each other: another duration than the throughput needs, and P95 above P99.
                (("measurement", "elapsed_seconds"), 1.0), (("measurement", "latency_ms", "p95"), 9.0),
                (("server_peak_rss_bytes",), run.unavailable("gone"))):
            with self.subTest(path=path, value=value):
                self.assertIn("invalid measurement", self.fails(edit(path, value))["reason"])

    def test_copies_are_renewed_before_every_repetition_or_the_run_fails(self):
        runner, seen = Runner(), []
        execute(runner, renew=lambda: seen.append(len(runner.arms)))
        self.assertEqual(seen, [index * 25 for index in range(16)])

        def broken():
            seen.append(len(seen))
            if len(seen) == 3:
                raise ValueError("base-1 is not a copy of the base executable")

        seen = []
        code, report, text = execute(Runner(), renew=broken)
        self.assertEqual((code, len(report["samples"]), report["comparison"]), (1, 50, None))
        self.assertIn("repetition 3: base-1 is not a copy", text)

    def test_unbalanced_order_fails_a_run_of_passed_samples(self):
        broken = [list(row) for row in controlled.SQUARE]
        broken[1] = broken[0]
        with patch.object(controlled, "SQUARE", broken):
            code, report, text = execute(Runner())
        self.assertEqual((code, report["comparison"]), (1, None))
        self.assertIn("is not balanced", report["reason"])
        self.assertIn("**No comparison.**", text)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        for name, content in ((BASE, b"base"), (HEAD, b"head!"), ("client", b"client")):
            (self.path / name).write_bytes(content)

    def copies(self):
        return controlled.copy_builds(self.path, dict(base=BASE, head=HEAD))

    def test_arms_are_separate_identical_copies_of_their_revision(self):
        binaries, images, _ = self.copies()
        self.assertEqual({arm: path.read_bytes() for arm, path in binaries.items()},
                         {"client": b"client", "base-1": b"base", "base-2": b"base", "head-1": b"head!", "head-2": b"head!"})
        self.assertEqual(images["base-1"], images["base-2"])
        self.assertNotEqual(images["base-1"]["sha256"], images["head-1"]["sha256"])
        self.assertEqual(len({path.stat().st_ino for path in binaries.values()}), 5)
        self.assertEqual({len(str(binaries[arm])) for arm in controlled.ARMS}, {len(str(self.path)) + 7})

    def test_renewed_copies_are_new_files_of_the_same_build(self):
        binaries, images, renew = self.copies()
        for _ in range(3):
            before = {arm: binaries[arm].stat().st_ino for arm in controlled.ARMS}
            self.assertEqual(renew(), images)
            for arm in controlled.ARMS:
                self.assertNotEqual(binaries[arm].stat().st_ino, before[arm])
        self.assertEqual({path.name for path in self.path.iterdir()}, {BASE, HEAD, "client", *controlled.ARMS})
        (self.path / BASE).write_bytes(b"other")
        with self.assertRaises(ValueError):
            renew()

    def test_topology_of_the_used_cpus(self):
        for cpu, core in ((0, "0"), (3, "1")):
            place = self.path / f"cpu{cpu}/topology"
            place.mkdir(parents=True)
            for name, value in (("physical_package_id", "0"), ("core_id", core), ("thread_siblings_list", f"{cpu}")):
                (place / name).write_text(value + "\n")
        self.assertEqual(controlled.topology([0, 3], self.path), {
            0: dict(physical_package_id="0", core_id="0", thread_siblings_list="0"),
            3: dict(physical_package_id="0", core_id="1", thread_siblings_list="3")})

    def test_changed_swapped_or_shared_copies_are_rejected(self):
        binaries, _, _ = self.copies()
        originals = run.binary_identity(dict(base=self.path / BASE, head=self.path / HEAD))
        controlled.check_copies(binaries, originals)
        with self.assertRaises(ValueError):
            controlled.check_copies(dict(binaries, **{"base-1": binaries["head-1"]}), originals)
        with self.assertRaises(ValueError):
            controlled.check_copies(dict(binaries, **{"base-1": binaries["base-2"]}), originals)
        binaries["head-2"].write_bytes(b"other")
        with self.assertRaises(ValueError):
            controlled.check_copies(binaries, originals)

    def test_main_labels_the_run_and_its_builds(self):
        for head, identical in ((b"head!", False), (b"base", True)):
            (self.path / HEAD).write_bytes(head)
            runner = Runner()
            output = self.path / f"output-{identical}"
            real = inspect.signature(run.sample)

            def sample(*case):
                real.bind(*case)  # The simulated sampler must be called just like the real one.
                return runner.sample(*case)

            with (patch.object(run, "sample", sample),
                  patch.object(run, "metadata", lambda *_: dict(fang_commit="c" * 40, cpu_model="A", cpu_affinity=[0, 1, 2, 3])),
                  patch.object(run, "connection_tracking", dict), patch.object(controlled, "topology", lambda cpus: {}),
                  patch.object(controlled, "measure", lambda report, binaries, output, sample, renew: controlled_measure(
                      report, binaries, output, sample, runner.clock, renew))):
                arguments = ["measure", "--base", BASE, "--head", HEAD, "--bin-dir", str(self.path), "--output", str(output)]
                code = controlled.main(arguments)
                finished = (output / "controlled-results.json").read_bytes()
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    controlled.main(arguments)
            self.assertEqual((output / "controlled-results.json").read_bytes(), finished)
            report = json.loads((output / "controlled-results.json").read_text())
            self.assertEqual((code, report["status"], report["metadata"]["identical_builds"]), (0, "passed", identical))
            self.assertEqual(report["metadata"]["revisions"], dict(base=BASE, head=HEAD))
            self.assertEqual((report["metadata"]["harness_commit"], "fang_commit" in report["metadata"]), ("c" * 40, False))
            self.assertEqual({name: len(digest) for name, digest in report["metadata"]["harness"].items()},
                             {"controlled.py": 64, "run.py": 64})
            text = (output / "summary.md").read_text()
            self.assertEqual("Every comparison below is an A/A control" in text, identical)
            self.assertEqual("What the A/B change" in text, not identical)
            self.assertEqual("Repeat the run before you rely on it" in text, not identical)
            self.assertIn(BASE, text)

    def test_main_rejects_short_equal_or_missing_revisions(self):
        for arguments in (["--base", BASE, "--head", BASE], ["--base", "abc", "--head", HEAD], ["--base", BASE.upper(), "--head", HEAD],
                          ["--base", BASE]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                controlled.main(["measure", *arguments, "--bin-dir", str(self.path), "--output", str(self.path / "output")])


controlled_measure = controlled.measure


def finished_run(number, head=100_000.0, processor="Processor A", **options):
    """A complete simulated run. Its own pause between samples gives it times and latencies of its own, like every real run."""
    _, report, _ = execute(Runner(lambda arm, previous, _: head if arm.startswith("head") else 100_000.0,
                                  pause=1 + number / 64, **options))
    report["metadata"].update(cpu_model=processor, run_id=str(number))
    return report


class CombineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = [finished_run(1, 98_000.0), finished_run(2, 101_000.0, "Processor B"), finished_run(3, 99_000.0)]

    def test_processors_stay_apart_and_runs_count_once_each(self):
        text = controlled.combine(self.reports)
        first, second = text.split("### Processor B")
        self.assertIn("**Between 2 runs** | Req/s", first)
        # Two runs, 2% and 1% slower, leave a wide interval between runs.
        self.assertIn("**Req/s:** **inconclusive**", first)
        self.assertNotIn("What the A/B change", second)
        self.assertNotIn("Between", second.split("Runs on different")[0])
        self.assertIn("One run gives no spread between runs.", second)
        line = next(line for line in first.splitlines() if "Between 2 runs** | Req/s" in line)
        mean = 100 * (math.sqrt(0.98 * 0.99) - 1)
        self.assertIn(f"{mean:+.2f}%", line)
        self.assertIn(f"SD {100 * abs(math.log(0.98 / 0.99)) / math.sqrt(2):.2f}", line)

    def test_hosted_runners_other_machines_and_cpu_counts_stay_apart(self):
        for values in (dict(runner_image=None), dict(cpu_affinity=[0, 1])):
            second = copy.deepcopy(self.reports[2])
            second["metadata"].update(values)
            if "cpu_affinity" in values:
                # Half the CPUs double the shares, which a real run of that machine would have saved.
                for row in second["samples"]:
                    for name in controlled.SHARES:
                        row["metrics"][name] *= 2
                second["comparison"] = controlled.compare(second["samples"])
            text = controlled.combine([self.reports[0], second])
            self.assertEqual(text.count("One run gives no spread between runs."), 2)
            self.assertNotIn("Between 2 runs", text)

    def test_runs_without_a_processor_name_stay_apart(self):
        text = controlled.combine([self.edited(lambda report: report["metadata"].update(cpu_model=None), index) for index in (0, 2)])
        self.assertEqual(text.count("One run gives no spread between runs."), 2)
        self.assertNotIn("Between 2 runs", text)
        self.assertIn("| unknown |", text)

    def test_runner_image_and_kernel_are_shown_and_a_difference_is_named(self):
        note = "different runner images or kernels"
        text = controlled.combine([self.reports[0], self.reports[2]])
        self.assertIn("| Processor A | 1 | kernel 1 |", text)
        self.assertNotIn(note, text)
        for values in (dict(runner_image="2"), dict(uname=dict(release="kernel 2"))):
            text = controlled.combine([self.reports[0], self.edited(lambda report: report["metadata"].update(values))])
            self.assertIn("**Between 2 runs**", text)
            self.assertIn(note, text)
        # Runs that are not pooled need no such note.
        text = controlled.combine([self.reports[0], self.edited(lambda report: report["metadata"].update(runner_image="2"), index=1)])
        self.assertNotIn(note, text)

    def rejects(self, words, *reports):
        with self.assertRaisesRegex(ValueError, words):
            controlled.combine(reports)

    def edited(self, change, index=2):
        report = copy.deepcopy(self.reports[index])
        change(report)
        return report

    def test_no_or_too_many_runs_are_rejected(self):
        self.rejects("no run is given")
        self.rejects("at most 10", *[self.reports[0]] * 11)

    def test_every_run_up_to_the_limit_counts(self):
        text = controlled.combine([finished_run(number) for number in range(1, controlled.RUN_LIMIT + 1)])
        self.assertIn("**Between 10 runs**", text)

    def test_unfinished_other_or_unrelated_runs_are_rejected(self):
        for words, change in (
                ("only complete", lambda report: report.update(status="failed")),
                ("only complete", lambda report: report.update(status="incomplete")),
                ("only complete", lambda report: report.update(reason="a sample failed")),
                ("only complete", lambda report: report.update(matrix="latency")),
                ("another report format or design", lambda report: report.update(schema_version=2)),
                ("another report format or design", lambda report: report["settings"].update(repetitions=4)),
                ("copies of a build differ", lambda report: report["metadata"]["binaries"]["head-2"].update(sha256="other")),
                ("says wrongly", lambda report: report["metadata"].update(identical_builds=True)),
                ("different executables", lambda report: [
                    report["metadata"]["binaries"][arm].update(sha256="other") for arm in ("head-1", "head-2")])):
            with self.subTest(words=words):
                self.rejects(words, self.reports[0], self.edited(change))

    def test_a_run_counts_once_under_any_name(self):
        # The same hosted run and attempt, although every sample differs.
        self.rejects("run 1 attempt 1 is listed twice", self.reports[0],
                     self.edited(lambda report: report["metadata"].update(run_id="1")))
        # The same samples under another run, attempt or none.
        for values in (dict(run_id="9"), dict(run_attempt="2"), dict(run_id=None, run_attempt=None)):
            self.rejects("looks like a copy", self.reports[0],
                         self.edited(lambda report: report["metadata"].update(values), index=0))

    def test_a_changed_copy_of_a_run_is_not_another_run(self):
        def copied(change):
            def edit(report):
                report["metadata"].update(run_id="9")
                for row in report["samples"]:
                    change(row)
            return self.edited(edit, index=0)

        def exact(row):
            # Below a nanosecond, and within the tolerance for rounding.
            for name in ("p50", "p95", "p99"):
                row["measurement"]["latency_ms"][name] *= 1 + 1e-12

        for change in (
                lambda row: row.update(started_seconds=row["started_seconds"] + 1, finished_seconds=row["finished_seconds"] + 1),
                lambda row: row["measurement"]["latency_ms"].update(unused=1.0),
                lambda row: row["measurement"]["latency_ms"].update(average=2.0),
                lambda row: row["measurement"].update(unused=1.0, max_latency_ms=1.0), lambda row: row.update(unused=1.0),
                lambda row: row["measurement"].update(elapsed_seconds=row["measurement"]["elapsed_seconds"] * (1 + 1e-12)), exact):
            # The copy agrees with itself in every derived value, so only the comparison with its original can refuse it.
            copy_of_first = copied(change)
            self.assertIn("One run gives no spread", controlled.combine([copy_of_first]))
            self.rejects("looks like a copy", self.reports[0], copy_of_first)
        # Another attempt with samples of its own is another run.
        self.assertIn("**Between 2 runs**", controlled.combine([self.reports[0], self.edited(
            lambda report: report["metadata"].update(run_id="1", run_attempt="2"))]))

    def test_measurements_repeated_within_a_run_are_rejected(self):
        def spread_out(report):
            # The first four repetitions fill the run, with every derived value made to fit.
            rows = report["samples"]
            for index in range(100, 400):
                rows[index]["measurement"] = dict(copy.deepcopy(rows[index % 100]["measurement"]), unused=index)
                controlled.analyze(rows[index], 4)
            report["comparison"] = controlled.compare(rows)

        self.rejects("run 3 attempt 1 looks like a copy", self.edited(spread_out))

    def test_partial_or_made_up_samples_are_rejected(self):
        def repeat(rows):
            rows[30] = copy.deepcopy(rows[29])

        def exchange(rows):
            # Each sample keeps its name and its measurement, but the two ran in the other order.
            for name in ("started_seconds", "finished_seconds"):
                rows[30][name], rows[31][name] = rows[31][name], rows[30][name]

        for change in (
                lambda rows: rows.clear(), lambda rows: rows.pop(), lambda rows: rows.pop(0), lambda rows: rows.pop(200),
                lambda rows: rows.append(copy.deepcopy(rows[-1])), lambda rows: rows.__setitem__(slice(None), rows[:100]),
                lambda rows: rows.__setitem__(slice(None), [index for index in range(400)]), repeat, exchange,
                lambda rows: rows[30].update(status="failed"), lambda rows: rows[30]["measurement"].update(status="failed"),
                lambda rows: rows[30].update(mode="new-tcp"), lambda rows: rows[30]["diagnostic"].update(requests=4096),
                lambda rows: rows[30].update(reason="server did not shut down cleanly"), lambda rows: rows[30].update(server_exit_code=1),
                lambda rows: rows[30].update(max_requests_per_connection=1),
                lambda rows: rows[30].update(server_cpu_percent=run.observed(12345)),
                lambda rows: rows[30]["measurement"]["server_cpu_window"].update(ticks_per_second=0),
                lambda rows: rows[30]["measurement"]["server_cpu_window"].update(delta_ticks=10**400),
                lambda rows: rows[25].update(lead_in=False), lambda rows: rows[30].update(lead_in=True),
                lambda rows: rows[30].update(started_seconds=rows[30]["started_seconds"] - 1.2),
                lambda rows: rows[30].update(finished_seconds=rows[30]["started_seconds"] + 0.1),
                lambda rows: rows[399].update(finished_seconds=math.inf), lambda rows: rows[0].update(started_seconds=-1.0),
                lambda rows: rows[30]["measurement"].update(requests_ge_1s=-1), lambda rows: rows[30].update(server_exit_code=False),
                lambda rows: rows[30]["measurement"]["latency_ms"].update(p99=math.nan)):
            self.rejects("^report 1: ", self.edited(lambda report: change(report["samples"])))

    def test_every_phase_must_pass_with_its_exact_counts(self):
        sample = self.reports[2]["samples"][30]

        def refuses(error, words, change):
            row = copy.deepcopy(sample)
            change(row)
            with self.assertRaisesRegex(error, words):
                controlled.check_sample(row)

        controlled.check_sample(sample)
        for name in ("readiness", "warmup", "measurement"):
            words = f"the {name} did not pass"
            for change in (
                    dict(status="failed"), dict(client_exit_code=1), dict(errors=1), dict(unattempted=1), dict(successes=2),
                    dict(expected_requests=2), dict(connections=2), dict(expected_connections=2), dict(successes=2, expected_requests=2),
                    dict(connections=2, expected_connections=2), dict(errors=False), dict(successes=None)):
                with self.subTest(phase=name, change=change):
                    refuses(ValueError, words, lambda row: row[name].update(change))
            refuses(KeyError, "errors", lambda row: row[name].pop("errors"))
            refuses(KeyError, name, lambda row: row.pop(name))
            refuses(TypeError, "", lambda row: row.update({name: None}))
            # Combining whole runs makes the same check.
            self.rejects(words, self.edited(lambda report: report["samples"][30][name].update(errors=1)))
            self.rejects("^report 1: not a report", self.edited(lambda report: report["samples"][30].pop(name)))

    def test_phases_are_those_that_the_sampler_runs(self):
        for clients in (16, 256, 1024):
            seen = {}

            def request(client, port, workload, clients, per_client, batch, logs, name, *_, **__):
                seen[name] = (clients, per_client, batch)
                return dict(status="passed"), run.observed(1.0)

            with tempfile.TemporaryDirectory() as directory, patch.object(run, "request_phase", request), \
                    patch.object(run, "await_port", return_value=1), patch.object(run, "peak_rss", return_value=run.observed(1)), \
                    patch.object(run.subprocess, "Popen") as server:
                server.return_value.wait.return_value = 0
                binary = Path(directory) / "binary"
                binary.touch()
                row = run.sample("base-1", "json", clients, "keep-alive", 1, {"base-1": binary, "client": binary}, Path(directory), {},
                                 controlled.options_of(False))
            self.assertEqual((row["status"], row["reason"]), ("passed", None))
            self.assertEqual(seen, controlled.phases(clients))

    def test_another_balanced_order_is_not_the_schedule(self):
        def exchange_copies(report):
            # Everything that the file derives from the samples follows from them. Only the design is another one.
            names = {"base-1": "base-2", "base-2": "base-1", "head-1": "head-2", "head-2": "head-1"}
            for row in report["samples"]:
                row["framework"] = names[row["framework"]]
            report.update(coverage=controlled.check_order(report["samples"]), comparison=controlled.compare(report["samples"]))

        self.rejects("not the whole schedule", self.edited(exchange_copies))

    def test_values_that_do_not_follow_from_the_samples_are_rejected(self):
        def overall(report):
            return report["comparison"]["overall"]["requests_per_second"]["head_base"]

        for words, change in (
                ("saved comparison", lambda report: overall(report).update(mean_log_ratio=0.0)),
                ("saved comparison", lambda report: overall(report).update(percent=overall(report)["percent"] + 1e-6)),
                ("saved comparison", lambda report: overall(report).update(low=math.nan)),
                ("saved comparison", lambda report: overall(report).update(count=17)),
                ("saved comparison", lambda report: overall(report).update(better=1.0)),
                ("saved comparison", lambda report: report["comparison"]["cells"][3]["requests_ge_1s"].update(head=1)),
                ("saved comparison", lambda report: report["comparison"]["cells"].pop()),
                ("saved comparison", lambda report: report["comparison"]["repetitions"].pop()),
                ("saved comparison", lambda report: report.update(comparison=None)),
                ("saved comparison", lambda report: report.update(comparison=copy.deepcopy(self.reports[0]["comparison"]))),
                ("saved coverage", lambda report: report["coverage"][5]["positions"].append(0)),
                ("saved metrics", lambda report: report["samples"][30]["metrics"].update(requests_per_second=120_000.0)),
                ("saved metrics", lambda report: report["samples"][30]["metrics"].pop("p50_ms")),
                ("saved order", lambda report: report["samples"][30]["order"].update(position=4)),
                ("saved order", lambda report: report["samples"][30]["order"]["follows"].update(framework="head-1")),
                # A faster measurement that was changed everywhere but in the comparison.
                ("saved comparison", self.faster)):
            with self.subTest(words=words):
                self.rejects(words, self.edited(change))

    def test_rounding_and_another_json_writer_do_not_refuse_a_run(self):
        # The copies of a build tie in CPU ticks crosswise in every repetition, so the A/B change is zero but for rounding.
        tied = finished_run(1, ticks=lambda arm, repetition: 100 + 3 * repetition + (arm in ("base-2", "head-1")))

        def printed():
            # Rounding also decides the sign of a printed zero.
            return controlled.combine([tied]).replace("-0.00", "+0.00")

        text = printed()
        exact, counts = math.log, []
        for shift in (-1e-15, 1e-15):
            with patch.object(controlled.math, "log", lambda value: exact(value) * (1 + shift * (value * 1e6 % 3 - 1))):
                self.assertEqual(printed(), text)
                counts.append(controlled.compare(copy.deepcopy(tied["samples"]))["overall"]["server_cpu_us_per_request"]["head_base"]["higher"])
        # The case is there: the count of higher repetitions does depend on the rounding.
        self.assertGreater(len({*counts, tied["comparison"]["overall"]["server_cpu_us_per_request"]["head_base"]["higher"]}), 1)

        def whole(value):
            if isinstance(value, dict):
                return {name: whole(item) for name, item in value.items()}
            if isinstance(value, list):
                return [whole(item) for item in value]
            return int(value) if isinstance(value, float) and value.is_integer() else value

        # Like JavaScript, which writes 0.0 as 0.
        report = whole(json.loads(json.dumps(self.reports[2])))
        self.assertIs(type(report["comparison"]["overall"]["requests_per_second"]["base_copies"]["percent"]), int)
        self.assertEqual(controlled.combine([report]), controlled.combine([self.reports[2]]))
        self.rejects("saved comparison", self.edited(
            lambda report: report["comparison"]["overall"]["requests_per_second"]["base_copies"].update(percent=False)))

    def test_metrics_that_only_one_harness_version_knows_do_not_refuse_a_run(self):
        self.assertIn("run", controlled.combine([self.edited(lambda report: [
            row["metrics"].update(later_metric=1.0) for row in report["samples"]])]))
        self.assertIn("run", controlled.combine([self.edited(lambda report: [
            row["metrics"].pop("server_switches_per_request") for row in report["samples"]])]))
        self.rejects("saved metrics", self.edited(
            lambda report: report["samples"][30]["metrics"].update(server_switches_per_request=99.0)))

    @staticmethod
    def faster(report):
        row = report["samples"][30]
        row["measurement"].update(requests_per_second=200_000.0, elapsed_seconds=controlled.REQUESTS / 200_000)
        controlled.analyze(row, 4)

    def test_same_executables_from_other_commits_and_local_runs_are_named(self):
        second = copy.deepcopy(self.reports[2])
        second["metadata"].update(run_id=None, run_attempt=None, revisions=dict(base="d" * 40, head=HEAD))
        text = controlled.combine([self.reports[0], second])
        self.assertIn(f"| 1 attempt 1 | `{BASE}` | `{HEAD}` | Processor A |", text)
        self.assertIn(f"| local 2 | `{'d' * 40}` | `{HEAD}` | Processor A |", text)
        self.assertNotIn("different versions of the harness", text)
        second["metadata"]["harness"] = {"controlled.py": "digest", "run.py": "other"}
        self.assertIn("different versions of the harness", controlled.combine([self.reports[0], second]))

    def test_identical_builds_are_named_as_a_control(self):
        reports = copy.deepcopy([self.reports[0], self.reports[2]])
        self.assertNotIn("same executable", controlled.combine(reports))
        for report in reports:
            report["metadata"]["identical_builds"] = True
            for arm in ("head-1", "head-2"):
                report["metadata"]["binaries"][arm]["sha256"] = "base"
        text = controlled.combine(reports)
        self.assertIn("Every comparison below is an A/A control", text)
        self.assertNotIn("What the A/B change", text)

    def test_documented_command_reads_files_and_names_its_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / f"{index}.json" for index in range(4)]
            for path, content in zip(paths, (self.reports[0], self.reports[2], {"other": 1}, [])):
                path.write_text(json.dumps(content))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(controlled.main(["combine", str(paths[0]), str(paths[1])]), 0)
            self.assertEqual(output.getvalue(), controlled.combine([self.reports[0], self.reports[2]]))
            damaged = {
                "cut.json": (json.dumps(self.reports[2])[:-9], "not a report"), "text.json": ("no JSON", "not a report"),
                "edited.json": (json.dumps(self.edited(self.faster)), "saved comparison"),
                "none.json": (json.dumps(self.edited(lambda report: report["samples"][30]["measurement"]["server_cpu_window"].update(
                    ticks_per_second=0))), "not a report"),
                "again.json": (json.dumps(self.reports[0]), "listed twice")}
            for file, (content, _) in damaged.items():
                (Path(directory) / file).write_text(content)
            for wrong, words in ((paths[2], "not a report"), (paths[3], "not a report"), (Path(directory) / "missing", "No such file"),
                                 *((Path(directory) / file, words) for file, (_, words) in damaged.items())):
                errors = io.StringIO()
                with self.assertRaises(SystemExit) as stopped, contextlib.redirect_stderr(errors):
                    controlled.main(["combine", str(paths[0]), str(wrong)])
                self.assertEqual(stopped.exception.code, 2)
                self.assertIn(words, errors.getvalue())
                self.assertIn(str(wrong), errors.getvalue())
                self.assertNotIn(str(paths[0]), errors.getvalue())


if __name__ == "__main__":
    unittest.main()
