import copy
import itertools
import json
import runpy
import resource
import tempfile
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

from run import (SERVER_TIMEOUT, SLOWEST_PERCENT_RULE, adaptive_cases, adaptive_summary, check_client_result, cpu_percent, latency_metrics, slowest_percent, keratine_cases, backlog_cases, binary_identity, calibrate_send_q, check_descriptor_budget, connection_tracking, context_switches,
                 diagnostic_cases, fang_only_arms, fang_only_cases, latency_cases, latency_comparisons, listener_cases, listener_context, main, metadata,
                 observe_client, observed, pinned, placements, queue_row, rate_capacities, rate_cases, rate_metrics, rated_connections, request_phase,
                 MAX_READY_BYTES, await_port, run_matrix_cases, sample, shutdown_classification, tcp_snapshot,
                 memory_cases, process_memory, stack_mapping_residency, server_command, sse_cases, trace_overhead, unavailable,
                 verify_backlog, waiting_cases, waiting_async_cases)


class DiagnosticTests(unittest.TestCase):
    def test_descriptor_budget_checks_the_ready_server_and_driver_independently(self):
        for driver, child, failure in ((8192, 8192, None), (8192, 1024, "server_soft"),
                                       (8191, 16384, "driver_soft"), (resource.RLIM_INFINITY, 8192, None)):
            report = {"clients": 1024}
            with self.subTest(driver=driver, child=child), \
                    patch("run.resource.getrlimit", return_value=(driver, 16384)), \
                    patch("run.resource.prlimit", return_value=(child, 16384)) as limit:
                if failure:
                    with self.assertRaisesRegex(RuntimeError, failure):
                        check_descriptor_budget(report, 42)
                else:
                    check_descriptor_budget(report, 42)
                limit.assert_called_once_with(42, resource.RLIMIT_NOFILE)
                self.assertEqual(report["descriptor_budget"],
                                 {"minimum": 8192, "server_soft": child, "driver_soft": driver})

    def test_descriptor_failure_still_shuts_down_before_any_load(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.subprocess.Popen") as popen, \
                patch("run.await_port", return_value=4096), patch("run.request_phase") as phase, \
                patch("run.resource.prlimit", side_effect=ProcessLookupError("server exited")):
            binary = Path(temp) / "fang"
            binary.write_bytes(b"x")
            popen.return_value.wait.return_value = 0
            report = sample("fang", "json", 1024, "keep-alive", 1,
                            {"fang": binary, "client": binary}, Path(temp), {})
            self.assertEqual(report["status"], "failed")
            self.assertIn("server exited", report["reason"])
            self.assertIsNone(report["descriptor_budget"]["server_soft"])
            phase.assert_not_called()
            popen.return_value.stdin.close.assert_called_once()
            popen.return_value.wait.assert_called_once()

    def test_backlog_pairs_hold_load_fixed_and_reverse_order(self):
        cases = list(backlog_cases())
        self.assertEqual(len(cases), 16)
        cells = set()
        for a, b in zip(cases[::2], cases[1::2], strict=True):
            self.assertEqual(a[:5], b[:5])
            self.assertEqual(a[:4], ("fang", "json", 1024, "new-tcp"))
            self.assertEqual([x[-1]["requested_backlog"] for x in (a, b)],
                             [128, 4096] if a[4] == 1 else [4096, 128])
            for key in ("requests", "stagger_ms", "trace", "sampling"):
                self.assertEqual(a[-1][key], b[-1][key])
            self.assertTrue(a[-1]["trace"] and a[-1]["sampling"])
            cells.add((a[4], a[-1]["requests"], a[-1]["stagger_ms"]))
        self.assertEqual(cells, {(r, n, s) for r in (1, 2) for n in (4096, 16384) for s in (0, 50)})

    def test_backlog_requires_measured_distinct_limits(self):
        listener = {"identity": observed({"send_q": 1024}), "sysctls": {"net/core/somaxconn": observed(1024)}}
        verify_backlog(listener, 4096)
        with self.assertRaisesRegex(ValueError, "differs"):
            verify_backlog(listener, 128)
        listener["sysctls"]["net/core/somaxconn"] = observed(128)
        listener["identity"] = observed({"send_q": 128})
        with self.assertRaisesRegex(ValueError, "distinct"):
            verify_backlog(listener, 4096)
        listener["identity"] = unavailable("inode mismatch")
        with self.assertRaisesRegex(ValueError, "inode mismatch"):
            verify_backlog(listener, 128)

    def test_namespace_counters_match_names(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "netstat").write_text("TcpExt: Extra ListenDrops ListenOverflows\nTcpExt: 7 11 0\n")
            counters = tcp_snapshot(root)
            self.assertEqual(counters["ListenOverflows"]["value"], 0)
            self.assertEqual(counters["ListenDrops"]["value"], 11)
            self.assertIn("reason", counters["TCPSynRetrans"])
            self.assertIn("reason", counters["RetransSegs"])
            (root / "snmp").write_text("Tcp: RetransSegs Other\nTcp: 8\n")
            self.assertIsNone(tcp_snapshot(root)["RetransSegs"]["value"])

    def test_matrix_has_matched_controls(self):
        cases = list(diagnostic_cases())
        self.assertEqual(len(cases), 72)
        samples = []
        for framework, workload, clients, mode, repetition, config in cases:
            self.assertEqual(config["requests"] % clients, 0)
            samples.append(dict(framework=framework, workload=workload, clients=clients, mode=mode,
                                repetition=repetition, diagnostic=config,
                                measurement={"elapsed_seconds": 3 if config["trace"] else 2}))
        pairs = trace_overhead(samples)
        self.assertEqual(len(pairs), 8)
        self.assertTrue(all(pair["batch_elapsed_delta_percent"] == 50 for pair in pairs))

    def test_backlog_matrix_retains_all_samples_after_failed_sample(self):
        cases = list(backlog_cases())
        seen = []

        def fake_sample(framework, workload, clients, mode, repetition, binaries, output, env,
                        diagnostic, calibration):
            index = len(seen)
            seen.append((framework, workload, clients, mode, repetition, diagnostic["requested_backlog"]))
            return {
                "framework": framework, "workload": workload, "clients": clients, "mode": mode,
                "repetition": repetition, "diagnostic": diagnostic,
                "status": "failed" if index == 0 else "passed",
                "reason": "measured workload failed" if index == 0 else None,
                "logs": f"sample-{index}",
                "measurement": {"status": "failed" if index == 0 else "passed",
                                "errors": 4 if index == 0 else 0, "unattempted": 3 if index == 0 else 0},
            }

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test"}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.calibrate_send_q", return_value={"status": "passed", "probes": []}), \
                patch("run.sample", side_effect=fake_sample) as sample, \
                patch.object(sys, "argv", ["run.py", "--matrix", "backlog", "--bin-dir", temp, "--output", temp]):
            status = main()
            result = json.loads((Path(temp) / "backlog-results.json").read_text())
            summary_text = (Path(temp) / "summary.md").read_text()
        self.assertEqual(status, 1)
        self.assertEqual(sample.call_count, len(cases))
        self.assertEqual(seen, [(f, w, c, m, r, d["requested_backlog"]) for f, w, c, m, r, d in cases])
        self.assertEqual(result["status"], "failed")
        self.assertEqual(len(result["samples"]), 16)
        self.assertEqual([row["status"] for row in result["samples"]], ["failed"] + ["passed"] * 15)
        self.assertEqual(result["samples"][0]["measurement"]["errors"], 4)
        self.assertEqual(result["samples"][0]["measurement"]["unattempted"], 3)
        self.assertIn("16 process records", summary_text)

    def test_non_backlog_matrix_stops_after_first_failed_sample(self):
        cases = [("fang", "json", 1, "new-tcp", 1, {}), ("fang", "json", 1, "new-tcp", 2, {})]
        seen, published = [], []
        report = {"samples": [], "status": "incomplete"}

        def run_sample(*case):
            seen.append(case)
            return {"status": "failed", "logs": "sample-0", "reason": "measured workload failed"}

        status = run_matrix_cases("diagnostic", cases, report, lambda: published.append(True), run_sample)
        self.assertEqual(status, 1)
        self.assertEqual(seen, [cases[0]])
        self.assertEqual(len(report["samples"]), 1)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(len(published), 1)

    def test_backlog_shutdown_classification(self):
        self.assertEqual(shutdown_classification(False, 0), "clean")
        self.assertEqual(shutdown_classification(True, -9), "harness-timeout/forced-kill")
        self.assertEqual(shutdown_classification(True, None), "harness-timeout/forced-kill")
        self.assertEqual(shutdown_classification(False, 1), "server-exited-nonzero")

    def _sample_with_shutdown(self, diagnostic, waits):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen") as popen, \
                    patch("run.await_port", return_value=4096), \
                    patch("run.request_phase", return_value=({"status": "passed"}, None)), \
                    patch("run.peak_rss", return_value=observed(1)), \
                    patch("run.listener_context", return_value={"identity": observed({"send_q": 128})}):
                server = popen.return_value
                server.wait.side_effect = waits
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, diagnostic)
                return report, server

    def test_only_the_128_arm_overrides_the_default_backlog(self):
        for requested, options in ((128, ["--backlog=128"]), (4096, [])):
            with self.subTest(requested=requested):
                diagnostic = {"variant": "backlog", "requested_backlog": requested, "requests": 4096}
                with patch("run.subprocess.Popen", side_effect=OSError("not started")) as popen, \
                        tempfile.TemporaryDirectory() as temp:
                    binary = Path(temp) / "fang"
                    binary.write_bytes(b"x")
                    sample("fang", "json", 1, "new-tcp", 1, {"fang": binary, "client": binary}, Path(temp), {},
                           diagnostic)
                self.assertEqual(popen.call_args.args[0], [binary, *options])

    def test_sample_backlog_shutdown_paths_and_schema_gate(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        for waits, status, exit_code, shutdown, reason in (
            ([0], "passed", 0, "clean", None),
            ([1], "failed", 1, "server-exited-nonzero", "server did not shut down cleanly: 1"),
            ([subprocess.TimeoutExpired([], SERVER_TIMEOUT), -9], "failed", -9,
             "harness-timeout/forced-kill", "server did not shut down cleanly: -9"),
        ):
            with self.subTest(shutdown=shutdown):
                report, server = self._sample_with_shutdown(backlog, waits)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["server_exit_code"], exit_code)
                self.assertEqual(report["shutdown"], shutdown)
                self.assertIsNotNone(report["shutdown_ms"])
                self.assertGreaterEqual(report["shutdown_ms"], 0)
                self.assertEqual(report["reason"], reason)
                if shutdown == "harness-timeout/forced-kill":
                    server.kill.assert_called_once_with()
                    self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT), call()])
                else:
                    server.kill.assert_not_called()
                    self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT)])
        for diagnostic in (None, {"variant": "baseline", "requests": 4096, "trace": True},
                           {"variant": "stock", "requests": 4096, "trace": True, "sampling": True}):
            with self.subTest(diagnostic=diagnostic):
                report, server = self._sample_with_shutdown(diagnostic, [0])
                self.assertEqual(report["status"], "passed")
                self.assertNotIn("shutdown", report)
                self.assertIsNotNone(report["shutdown_ms"])
                server.kill.assert_not_called()
                self.assertEqual(server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT)])

    def test_backlog_records_a_failed_sample_shutdown_result(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen") as popen, \
                    patch("run.await_port", return_value=4096), \
                    patch("run.request_phase", side_effect=[
                        ({"status": "passed"}, None), ({"status": "passed"}, None), ({"status": "failed"}, None)
                    ]), \
                    patch("run.peak_rss", return_value=observed(1)), \
                    patch("run.listener_context", return_value={"identity": observed({"send_q": 128})}):
                server = popen.return_value
                server.wait.return_value = 0
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, backlog)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "measured workload failed")
        self.assertEqual(report["shutdown"], "clean")
        self.assertIsNotNone(report["shutdown_ms"])
        server.kill.assert_not_called()

    def test_backlog_records_pre_start_failure(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            binary = output / "fang"
            binary.write_bytes(b"x")
            with patch("run.subprocess.Popen", side_effect=OSError("cannot start")), \
                    patch("run.await_port", return_value=4096):
                report = sample("fang", "json", 1, "new-tcp", 1,
                                {"fang": binary, "client": binary}, output, {}, backlog)
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "cannot start")
        self.assertEqual(report["shutdown"], "not-started")
        self.assertIsNone(report["shutdown_ms"])

    def test_backlog_reports_unknown_shutdown_after_server_starts(self):
        backlog = {"variant": "backlog-128-4096-0ms", "requested_backlog": 128, "requests": 4096}
        report, server = self._sample_with_shutdown(backlog, [OSError("wait failed")])
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["reason"], "wait failed")
        self.assertEqual(report["shutdown"], "started/unknown")
        self.assertIsNone(report["shutdown_ms"])
        server.kill.assert_not_called()


def latency_row(arm, repetition, rps=1000.0, p99=1.0, status="passed", clients=16, cpu_ticks=50):
    failed = status != "passed"
    return dict(
        framework=arm, workload="json", clients=clients, mode="new-tcp", repetition=repetition, status=status,
        reason="measured workload failed" if failed else None, logs=f"{arm}-{repetition}",
        server_peak_rss_bytes=observed(4 * 2**20),
        measurement=dict(
            successes=1000, errors=2 if failed else 0, unattempted=3 if failed else 0,
            requests_ge_100ms=1, requests_ge_1s=0, requests_per_second=None if failed else rps,
            latency_ms=None if failed else dict(p50=0.5, p95=0.8, p99=p99),
            server_cpu_window=dict(delta_ticks=cpu_ticks, ticks_per_second=100),
            server_context_switches=dict(before=observed(500), after=observed(2500)),
            client_cpu=dict(seconds=0.25)))


class WaitingTests(unittest.TestCase):
    def test_memory_matrix_rotates_worker_counts(self):
        cases = list(memory_cases())
        self.assertEqual(len(cases), 75)
        positions = {}
        for start in range(0, 75, 5):
            block = cases[start:start + 5]
            self.assertEqual({case[5]["workers"] for case in block}, {64, 256, 512, 768, 1024})
            self.assertEqual(len({(case[2], case[4], case[5]["wait_ms"]) for case in block}), 1)
            for position, case in enumerate(block):
                self.assertTrue(case[5]["memory_profile"])
                positions.setdefault((case[2], case[5]["wait_ms"], case[5]["workers"]), []).append(position)
        self.assertEqual(len(positions), 15)
        self.assertTrue(all(sorted(seen) == list(range(5)) for seen in positions.values()))

    def test_memory_snapshot_reports_bytes_and_thread_count(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "42").mkdir()
            (root / "42/status").write_text("VmRSS:\t128 kB\nVmSize:\t1024 kB\nThreads:\t66\n")
            (root / "42/smaps_rollup").write_text("Rss: 128 kB\nPrivate_Dirty: 64 kB\n")
            (root / "42/smaps").write_text("example mapping\n")
            result = process_memory(42, root, "ready", keep_maps=True, proc=root)
            self.assertEqual(result["status"]["value"], dict(VmRSS=131072, VmSize=1048576, Threads=66))
            self.assertEqual(result["smaps_rollup"]["value"]["Private_Dirty"], 65536)
            self.assertEqual((root / "ready.smaps").read_text(), "example mapping\n")
            self.assertEqual(process_memory(43, root, "missing", proc=root)["status"]["status"], "unavailable")

    def test_stack_mapping_attribution_deduplicates_and_reports_coverage(self):
        maps = (
            "1000-3000 rw-p 00000000 00:00 0\nRss: 8 kB\nPss: 6 kB\nPrivate_Dirty: 4 kB\n"
            "4000-8000 rw-p 00000000 00:00 0 [stack]\nRss: 4 kB\nPss: 4 kB\nPrivate_Dirty: 4 kB\n"
            "9000-a000 rw-p 00000000 08:02 2 /file\nRss: 4 kB\n"
        )
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tasks = root / "42/task"
            for tid, line in enumerate(("0 0x0 0x0 0x0 0x0 0x0 0x0 0x2000 0x10",
                                        "-1 0x2100 0x10", "-1 0x7000 0x10",
                                        "running", "-1 0x9500 0x10", "bad record", None)):
                task = tasks / str(tid)
                task.mkdir(parents=True)
                if line is not None:
                    (task / "syscall").write_text(line)
            result = stack_mapping_residency(42, maps, root)
            self.assertEqual(result["status"], "measured")
            value = result["value"]
            self.assertEqual(value["coverage"], dict(threads=7, sampled=7, matched=3, running=1,
                                                     inaccessible=1, malformed=1, outside_candidate=1, capped=0))
            self.assertEqual(value["unique_mappings"], 2)
            self.assertEqual(value["size_bytes"], 24576)
            self.assertEqual(value["rss_bytes"], 12288)
            self.assertEqual(value["pss_bytes"], 10240)
            self.assertEqual(value["private_dirty_bytes"], 8192)
            empty = stack_mapping_residency(42, "1000-3000 r--p 00000000 00:00 0", root)
            self.assertEqual(empty["status"], "unavailable")
            self.assertEqual(empty["coverage"]["matched"], 0)

    def test_sse_matrix_rotates_all_four_arms(self):
        cases = list(sse_cases())
        self.assertEqual(len(cases), 16)
        for start in range(0, 16, 4):
            block = cases[start:start + 4]
            self.assertEqual({case[:2] for case in block}, {('fang', 64), ('fang', 256), ('fang', 1024), ('gin', None)})
            self.assertEqual(len({case[2] for case in block}), 1)
        for arm in {case[:2] for case in cases}:
            self.assertEqual(sorted(i % 4 for i, case in enumerate(cases) if case[:2] == arm), [0, 1, 2, 3])

    def test_waiting_matrix_covers_worker_counts_delays_and_rotates(self):
        cases = list(waiting_cases())
        self.assertEqual(len(cases), 400)
        positions = {}
        for start in range(0, len(cases), 4):
            block = cases[start:start + 4]
            self.assertEqual(len({(case[1:5], case[5]["wait_ms"], case[5]["requests"])
                                  for case in block}), 1)
            arms = {(case[0], case[5].get("workers")) for case in block}
            self.assertEqual(arms, {("fang", 64), ("fang", 256), ("fang", 1024), ("gin", None)})
            for position, (framework, workload, clients, mode, _, options) in enumerate(block):
                self.assertEqual(options["requests"] % clients, 0)
                self.assertFalse(options["trace"])
                key = (framework, options.get("workers"), workload, mode, clients, options["wait_ms"])
                positions.setdefault(key, []).append(position)
        self.assertEqual(len(positions), 100)
        self.assertTrue(all(sorted(seen) == [0, 1, 2, 3] for seen in positions.values()))
        self.assertEqual({(case[5]["wait_ms"], case[2]) for case in cases if case[5]["wait_ms"]},
                         {(delay, clients) for delay in (1, 20, 100) for clients in (64, 256, 1024)})

    def test_adaptive_matrix_rotates_arms_and_preserves_burst_load(self):
        cases = list(adaptive_cases())
        self.assertEqual(len(cases), 36)
        self.assertEqual(len({(row[1:5], row[-1]["variant"]) for row in cases}), len(cases))
        order = ["fixed-64", "fixed-1024", "adaptive"]
        for start in range(0, len(cases), 3):
            group = cases[start:start + 3]
            first = group[0][4] - 1
            self.assertEqual([row[-1]["arm"] for row in group], order[first:] + order[:first])
            self.assertEqual(len({(row[1:5], row[-1]["requests"], row[-1]["wait_ms"]) for row in group}), 1)
            self.assertTrue(all(row[-1]["adaptive_profile"] for row in group))
        self.assertEqual(server_command("fang", {"adaptive": True, "wait_ms": 20}),
                         ["fang", "--adaptive", "--wait-ms=20"])

    def test_async_waiting_arms_and_equal_request_counts(self):
        cases = list(waiting_async_cases())
        self.assertEqual(len(cases), 300)
        order = [("fang", 64, False), ("fang", 256, False), ("fang", 1024, False), ("gin", None, False), ("axum", None, False), ("fang", 64, True)]
        for i in range(0, len(cases), 6):
            group = cases[i:i + 6]
            rep = group[0][4]
            first = (rep - 1) % len(order)
            self.assertEqual([(row[0], row[-1].get("workers"), row[-1].get("deferred", False)) for row in group], order[first:] + order[:first])
            self.assertEqual(len({(row[1:5], row[-1]["wait_ms"], row[-1]["requests"]) for row in group}), 1)
            self.assertEqual(group[0][-1]["requests"], 16384)
            self.assertTrue(all(row[-1]["extended_tail"] for row in group))
            self.assertTrue(all(row[-1].get("mixed", False) == (row[1] == "mixed") for row in group))

    def test_keratine_matrix_matches_backlog_workers_and_rotates(self):
        cases = list(keratine_cases())
        self.assertEqual(len(cases), 96)
        for start in range(0, len(cases), 2):
            a, b = cases[start:start + 2]
            self.assertEqual(a[1:], b[1:])
            self.assertEqual((a[0], b[0]), ("fang", "keratine") if a[4] % 2 else ("keratine", "fang"))
            self.assertEqual(a[-1]["workers"], 64)
            self.assertEqual(a[-1]["requested_backlog"], 128)
            self.assertFalse(a[-1]["sampling"])
            self.assertEqual(a[-1]["requests"], min(16384, a[2] * 4096))
            self.assertLessEqual(a[-1]["requests"] // a[2], 4096)

    def test_waiting_server_options_do_not_change_stock_command(self):
        self.assertEqual(server_command("server", None), ["server"])
        self.assertEqual(server_command("server", {"requested_backlog": 128}), ["server", "--backlog=128"])
        self.assertEqual(server_command("fang", {"wait_ms": 20, "workers": 256}),
                         ["fang", "--workers=256", "--wait-ms=20"])
        self.assertEqual(server_command("gin", {"wait_ms": 20}), ["gin", "--wait-ms=20"])
        self.assertEqual(server_command("fang", {"wait_ms": 20, "workers": 64, "deferred": True}),
                         ["fang", "--workers=64", "--deferred", "--wait-ms=20"])
        self.assertEqual(server_command("axum", {"wait_ms": 20, "mixed": True}), ["axum", "--wait-ms=20", "--mixed"])


class FangOnlyTests(unittest.TestCase):
    def test_workflow_uses_one_revision_source_for_selection_build_and_runner(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/benchmarks.yml").read_text()
        source = [line.strip() for line in workflow.splitlines()
                  if line.strip().startswith("BENCHMARK_REVISIONS:")]
        self.assertEqual(len(source), 1)
        self.assertIn("inputs.revisions", source[0])
        self.assertIn("needs.changes.outputs.regression", source[0])
        self.assertIn("needs.changes.outputs.fang_regression", source[0])
        self.assertIn("github.event.pull_request.base.sha", source[0])
        self.assertNotIn("\n          REVISIONS:", workflow)
        for step in ("Validate Fang-only revision selection before building",
                     "Build the same proof-enabled O3 target from every compared commit",
                     "Run alternating loopback samples"):
            body = workflow.split(f"- name: {step}\n", 1)[1].split("\n      - ", 1)[0]
            self.assertIn('read -ra revisions <<< "$BENCHMARK_REVISIONS"', body)
        runner = workflow.split("- name: Run alternating loopback samples\n", 1)[1].split("\n      - ", 1)[0]
        self.assertIn('arguments+=(--revision "$revision")', runner)

    def test_revision_validation_and_rotated_matrix_sizes(self):
        head, first, second = "a" * 40, "b" * 40, "c" * 40
        self.assertEqual(fang_only_arms([], head), ("fang",))
        arms = fang_only_arms([first, second], head)
        self.assertEqual(arms, ("fang", first, second))
        for bad in ([head], [first, first], ["gin"], ["../other"], ["A" * 40], ["a" * 39],
                    [str(n) * 40 for n in range(6)]):
            with self.assertRaises(ValueError):
                fang_only_arms(bad, head)
        for matrix, levels, requests, repetitions in (
            ("fang-routine", (1, 16), 4096, 3),
            ("fang-extended", (1, 16, 64, 256, 1024), 4096, 3),
            ("fang-latency", (16, 64, 256, 1024), 65536, 6),
        ):
            cases = list(fang_only_cases(matrix, arms))
            self.assertEqual(len(cases), 4 * len(levels) * repetitions * len(arms))
            self.assertEqual({row[2] for row in cases}, set(levels))
            self.assertEqual({row[4] for row in cases}, set(range(1, repetitions + 1)))
            for start in range(0, len(cases), len(arms)):
                group = cases[start:start + len(arms)]
                first_position = (group[0][4] - 1) % len(arms)
                self.assertEqual(tuple(row[0] for row in group), arms[first_position:] + arms[:first_position])
                self.assertEqual(len({row[1:5] for row in group}), 1)
                self.assertTrue(all(row[-1]["requests"] == requests and row[-1]["variant"] == matrix
                                    and row[-1]["requests"] % row[2] == 0 for row in group))
        self.assertEqual(len(list(fang_only_cases("fang-routine", ("fang",)))), 16)

    def test_main_single_and_paired_only_select_fang_and_client(self):
        head, ref = "a" * 40, "b" * 40
        for revisions in ([], [ref]):
            with self.subTest(revisions=revisions):
                seen = []

                def fake_sample(framework, workload, clients, mode, repetition, binaries, output, env, diagnostic, calibration):
                    self.assertEqual(set(binaries), {"fang", "client", *revisions})
                    self.assertTrue(diagnostic["extended_tail"] and diagnostic["fang_only"])
                    self.assertEqual(diagnostic["requested_backlog"], 4096)
                    seen.append(framework)
                    row = dict(latency_row(framework, repetition, rps=1100 if framework == "fang" else 1000,
                                           clients=clients), workload=workload, mode=mode, diagnostic=diagnostic)
                    row["measurement"]["latency_ms"]["p99.9"] = 2.0
                    row["memory_after"] = {"smaps_rollup": observed({"Pss": 3 * 2**20})}
                    return row

                with tempfile.TemporaryDirectory() as temp, \
                        patch("run.subprocess.check_output", return_value=head + "\n"), \
                        patch("run.metadata", return_value={"fang_commit": head, "cpu_model": "test"}), \
                        patch("run.binary_identity", return_value={}), \
                        patch("run.calibrate_send_q", return_value={"status": "passed"}), \
                        patch("run.sample", side_effect=fake_sample), \
                        patch.object(sys, "argv", ["run.py", "--matrix", "fang-routine",
                                                   *[arg for revision in revisions for arg in ("--revision", revision)],
                                                   "--bin-dir", temp, "--output", temp]):
                    self.assertEqual(main(), 0)
                    result = json.loads((Path(temp) / "fang-routine-results.json").read_text())
                    text = (Path(temp) / "summary.md").read_text()
                self.assertEqual(result["status"], "passed")
                self.assertEqual(set(seen), {"fang", *revisions})
                self.assertEqual(len(seen), 16 * (1 + len(revisions)))
                self.assertEqual(result["reference"], ref if revisions else None)
                self.assertEqual(result["metadata"]["revision_by_arm"], {"fang": head, **{r: r for r in revisions}})
                self.assertIn("Fang-only routine benchmark", text)
                self.assertIn("samples of 4,096 requests", text)
                self.assertIn("P99.9 ms", text)
                self.assertIn("PSS after MiB", text)
                self.assertTrue(all(row["values"]["p99.9_ms"]["median"] == 2.0 and
                                    row["values"]["server_pss_after_mib"]["median"] == 3.0
                                    for row in result["comparisons"]))
                self.assertNotIn("| gin |", text)
                self.assertNotIn("| axum |", text)
                self.assertNotIn("| keratine |", text)
                if revisions:
                    self.assertIn("Percent change relative to", text)
                    compared = [row for row in result["comparisons"] if row["framework"] == "fang"]
                    self.assertTrue(all(abs(row["change_percent"]["requests_per_second"]["median"] - 10) < 1e-8
                                        for row in compared))
                else:
                    self.assertNotIn("Percent change relative to", text)
                    self.assertTrue(all(row["change_percent"] is None for row in result["comparisons"]))

    def test_fang_only_backlog_is_checked_before_measurement_without_sampling(self):
        diagnostic = next(fang_only_cases("fang-routine", ("fang",)))[-1]
        for backlog in (4096, 128):
            with self.subTest(backlog=backlog), tempfile.TemporaryDirectory() as temp:
                output = Path(temp)
                binary = output / "fang"
                binary.write_bytes(b"x")
                listener = {"identity": observed({"send_q": backlog}),
                            "sysctls": {"net/core/somaxconn": observed(4096)}}
                with patch("run.subprocess.Popen") as popen, \
                        patch("run.await_port", return_value=4096), \
                        patch("run.request_phase", return_value=({"status": "passed"}, None)) as phase, \
                        patch("run.peak_rss", return_value=observed(4)), \
                        patch("run.listener_context", return_value=listener), \
                        patch("run.process_memory", return_value={"smaps_rollup": observed({"Pss": 3})}):
                    popen.return_value.wait.return_value = 0
                    row = sample("fang", "json", 1, "new-tcp", 1,
                                 {"fang": binary, "client": binary}, output, {}, diagnostic, {})
                self.assertEqual(row["fang_only_listener"], listener)
                if backlog == 4096:
                    self.assertEqual(row["status"], "passed")
                    self.assertEqual(phase.call_count, 3)
                    self.assertIsNone(phase.call_args.args[-1])  # no ss sampling during timing
                    self.assertIn("memory_after", row)
                else:
                    self.assertEqual(row["status"], "failed")
                    self.assertEqual(phase.call_count, 2)
                    self.assertIn("Send-Q differs", row["reason"])

    def test_fang_only_metadata_never_queries_foreign_binaries_or_rustc(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch("run.subprocess.run") as run, \
                patch("run.subprocess.check_output", return_value="fang-http-client 1 linux epoll test\n") as output, \
                patch("run.platform.uname") as uname, \
                patch.dict("run.os.environ", {"RATTLE_COMMIT": "test"}):
            uname.return_value._asdict.return_value = {"system": "Linux"}
            binaries = {"fang": Path(temp) / "fang", "client": Path(temp) / "client"}
            result = metadata([0, 1], binaries, Path(temp))
            self.assertEqual((Path(temp) / result["client_build_info"]).read_text(), result["client_version"] + "\n")
        run.assert_not_called()
        self.assertEqual(result["client_cpu_count"], 2)
        self.assertNotIn("go_version", result)
        self.assertEqual([call.args[0] for call in output.call_args_list],
                         [["git", "rev-parse", "HEAD"], ["bazel", "--version"], [binaries["client"], "--version"]])
        self.assertNotIn("rustc_version", result)
        self.assertNotIn("axum_version", result)
        self.assertNotIn("gin_version", result)

    def test_only_go_images_are_examined_by_go(self):
        with tempfile.TemporaryDirectory() as temp, \
                patch("run.subprocess.run") as run, \
                patch("run.subprocess.check_output", return_value="fang-http-client 1 linux epoll test\n") as output, \
                patch("run.platform.uname") as uname, \
                patch.dict("run.os.environ", {"RATTLE_COMMIT": "test"}):
            uname.return_value._asdict.return_value = {"system": "Linux"}
            native = {"client": Path(temp) / "client", "gin": Path(temp) / "gin"}
            metadata([0, 1], native, Path(temp))
            self.assertEqual(run.call_args.args[0], ["go", "version", "-m", native["gin"]])
            output.return_value = "old\n"
            with self.assertRaisesRegex(ValueError, "client version"):
                metadata([0, 1], native, Path(temp))
            result = metadata([0, 1], {"client": native["client"]}, Path(temp), historical_go_client=True)
            self.assertEqual(run.call_args.args[0], ["go", "version", "-m", native["client"]])
            self.assertNotIn("client_version", result)


class LatencyTests(unittest.TestCase):
    def test_each_arm_holds_each_position_equally_often(self):
        arms = ("fang", "a" * 40, "gin")
        cases = list(latency_cases(arms))
        positions, cells = {}, set()
        for start in range(0, len(cases), len(arms)):
            block = cases[start:start + len(arms)]
            self.assertEqual(len({case[1:5] for case in block}), 1)
            self.assertEqual({case[0] for case in block}, set(arms))
            for position, (arm, workload, clients, mode, _, config) in enumerate(block):
                self.assertEqual(config["requests"] % clients, 0)
                self.assertFalse(config["trace"])
                cells.add((workload, clients, mode))
                positions.setdefault((arm, workload, clients, mode), []).append(position)
        self.assertEqual(len(cells), 16)
        self.assertEqual(len(positions), 48)
        self.assertTrue(all(sorted(seen) == [0, 0, 1, 1, 2, 2] for seen in positions.values()))

    def test_context_switches_cover_every_thread(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            for thread, counts in ((42, (5, 7)), (43, (11, 0))):
                task = proc / "42/task" / str(thread)
                task.mkdir(parents=True)
                (task / "status").write_text("Name:\tfang\nvoluntary_ctxt_switches:\t{}\n"
                                             "nonvoluntary_ctxt_switches:\t{}\n".format(*counts))
            self.assertEqual(context_switches(42, proc)["value"], 23)
            self.assertIn("reason", context_switches(41, proc))
            (task / "status").write_text("voluntary_ctxt_switches:\tunknown\n")
            self.assertIn("reason", context_switches(42, proc))

    def test_a_cpu_difference_below_one_tick_is_unavailable_everywhere(self):
        for ticks, cost, share, shown in ((None, None, None, "n/a"), (0, None, None, "n/a"), (-1, None, None, "n/a"),
                                          (1, 10.0, 0.5, "10.00")):
            with self.subTest(ticks=ticks):
                row = latency_row("fang", 1, cpu_ticks=ticks)
                self.assertEqual(latency_metrics(row)["server_cpu_us_per_request"], cost)
                after = None if ticks is None else (5 + ticks, 3.0)
                with patch("run.os.sysconf", return_value=100):
                    self.assertEqual(cpu_percent((5, 1.0), after)["value"], share)
                # The unavailable value can be on either side of a comparison.
                for reference, change in (("base", cost and -98.0), ("fang", cost and 4900.0)):
                    results = latency_comparisons([latency_row("base", 1), row], reference)
                    compared = next(result for result in results if result["framework"] != reference)
                    found = compared["change_percent"]["server_cpu_us_per_request"]
                    if change is None:
                        self.assertIsNone(found)
                    else:
                        self.assertAlmostEqual(found["median"], change)
                row.update(reburst=latency_row("fang", 1)["measurement"], diagnostic=dict(wait_ms=0, arm="fixed-64"))
                text = adaptive_summary(dict(status="passed", samples=[row], metadata=dict(fang_commit="test", cpu_model="test")))
                self.assertIn(f"| 1,000 | 1.00 | 1,000 | 1.00 | {shown} | 500.00 |", text)

    def test_client_cpu_below_the_resolution_is_unavailable(self):
        for seconds, cost in ((None, None), (0, None), (-0.1, None), (0.25, 250.0)):
            row = latency_row("fang", 1)
            row["measurement"]["client_cpu"]["seconds"] = seconds
            with self.subTest(seconds=seconds):
                self.assertEqual(latency_metrics(row)["client_cpu_us_per_request"], cost)

    def test_connection_tracking_reports_unreadable_counters(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "nf_conntrack_count").write_text("12\n")
            tracking = connection_tracking(Path(temp))
        self.assertEqual(tracking["nf_conntrack_count"], observed(12))
        self.assertIn("reason", tracking["nf_conntrack_max"])

    def test_comparison_pairs_repetitions_and_keeps_failures(self):
        rows = [latency_row("base", rep, rps, p99) for rep, rps, p99 in
                ((1, 1000.0, 10.0), (2, 2000.0, 20.0), (3, 1000.0, 40.0), (5, 1000.0, 1.0))]
        rows += [latency_row("fang", rep, rps, p99) for rep, rps, p99 in
                 ((1, 1100.0, 5.0), (2, 2000.0, 15.0), (3, 900.0, 20.0))]
        rows.append(latency_row("fang", 4, status="failed"))
        base, fang = latency_comparisons(rows, "base")
        self.assertIsNone(base["change_percent"])
        self.assertEqual((fang["samples"], fang["passed"], fang["errors"], fang["requests_ge_100ms"]), (4, 3, 5, 4))
        self.assertEqual(fang["values"]["p99_ms"], dict(median=15.0, minimum=5.0, maximum=20.0))
        self.assertEqual(fang["change_percent"]["p99_ms"], dict(median=-50.0, minimum=-50.0, maximum=-25.0))
        change = fang["change_percent"]["requests_per_second"]
        for name, percent in (("median", 0), ("minimum", -10), ("maximum", 10)):
            self.assertAlmostEqual(change[name], percent)
        self.assertAlmostEqual(fang["values"]["server_cpu_us_per_request"]["median"], 500)
        self.assertAlmostEqual(fang["values"]["client_cpu_us_per_request"]["median"], 250)
        self.assertAlmostEqual(fang["values"]["server_switches_per_request"]["median"], 2)

    def test_comparison_reports_missing_metrics_and_reference(self):
        rows = [latency_row("fang", 1, cpu_ticks=None), latency_row("gin", 1, status="failed")]
        fang, gin = latency_comparisons(rows, "gin")
        self.assertIsNone(fang["values"]["server_cpu_us_per_request"])
        self.assertIsNone(fang["change_percent"]["p99_ms"])
        self.assertEqual((gin["passed"], gin["values"]), (0, {}))

    def test_matrix_completes_after_a_failed_sample(self):
        revision, seen = "b" * 40, []

        def fake_sample(framework, workload, clients, mode, repetition, *_):
            seen.append(framework)
            return dict(latency_row(framework, repetition, status="failed" if len(seen) == 1 else "passed",
                                    clients=clients), workload=workload, mode=mode)

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test", "cpu_model": "test"}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.sample", side_effect=fake_sample), \
                patch.object(sys, "argv", ["run.py", "--matrix", "latency", "--revision", revision,
                                           "--bin-dir", temp, "--output", temp]):
            status = main()
            result = json.loads((Path(temp) / "latency-results.json").read_text())
            text = (Path(temp) / "summary.md").read_text()
        self.assertEqual((status, result["status"], result["reference"]), (1, "failed", revision))
        self.assertEqual(set(result["metadata"]["connection_tracking"]), {"before", "after"})
        self.assertEqual(seen[:4], ["fang", revision, "gin", "axum"])
        self.assertEqual(len(result["samples"]), 384)
        self.assertEqual(len(result["comparisons"]), 64)
        self.assertIn("| plaintext | keep-alive | 16 | fang | 5/6 | 1,000 | 0.500 | 0.80 | 1.00 (1.00 to 1.00) "
                      "| 6 | 0 | 5 | 500.0 | 2.00 | 4.0 |", text)
        for target in ("gin", "axum"):
            self.assertIn(f"| json | new-tcp | 1024 | {target} | +0.0 (+0.0 to +0.0) |", text)

    def test_routine_matrix_compares_fang_with_each_target(self):
        seen = []

        def fake_sample(framework, workload, clients, mode, repetition, *args):
            seen.append(framework)
            self.assertEqual(args[-2]["requested_backlog"], 4096)
            self.assertFalse(args[-2]["sampling"])
            row = latency_row(framework, repetition, rps={"fang": 1000.0, "gin": 500.0, "axum": 2000.0, "keratine": 800.0}[framework],
                              clients=clients)
            return dict(row, workload=workload, mode=mode, executable_bytes=1, server_cpu_percent=observed(100))

        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test"}), \
                patch("run.calibrate_send_q", return_value={}), \
                patch("run.sample", side_effect=fake_sample), \
                patch.object(sys, "argv", ["run.py", "--matrix", "routine", "--bin-dir", temp, "--output", temp]):
            self.assertEqual(main(), 0)
            result = json.loads((Path(temp) / "results.json").read_text())
            text = (Path(temp) / "summary.md").read_text()
        self.assertEqual(seen[:8], ["fang", "gin", "axum", "keratine", "keratine", "axum", "gin", "fang"])
        self.assertEqual((len(result["samples"]), len(result["comparisons"])), (64, 24))
        self.assertIn("| plaintext | keep-alive | 1 | Gin | 1000.00 | 500.00 | +100.00% | +0.00% |", text)
        self.assertIn("| plaintext | keep-alive | 1 | Axum | 1000.00 | 2000.00 | -50.00% | +0.00% |", text)
        self.assertIn("| plaintext | keep-alive | 1 | Keratine | 1000.00 | 800.00 | +25.00% | +0.00% |", text)

    def test_revision_requires_the_latency_matrix(self):
        with patch.object(sys, "argv", ["run.py", "--matrix", "routine", "--revision", "c" * 40,
                                        "--bin-dir", "unused", "--output", "unused"]), \
                patch("sys.stderr"), self.assertRaises(SystemExit):
            main()


def client_raw(**change):
    return dict(dict(latency_ns=[1000, 3000, 2000, 1000], errors=[], elapsed_ns=8000, connections=1), **change)


def fake_client(path, measured, requests):
    """Answer the readiness and warm-up requests correctly, and the measured requests with a given text."""
    path.write_text(f"""#!{sys.executable}
import json, sys
count, clients, batch = (int(sys.argv[sys.argv.index(name) + 1]) for name in ("-requests", "-clients", "-batch"))
print("client evidence", file=sys.stderr)
measured = {measured!r}
if measured is None or count * clients != {requests}:
    measured = json.dumps(dict(latency_ns=[1000] * count * clients, errors=[], elapsed_ns=1000000,
                               connections=clients * -(-count // batch)))
print(measured)
""")
    path.chmod(0o755)


class ClientResultTests(unittest.TestCase):
    def check(self, raw, clients=1, per_client=4, batch=4, mixed=False, rated=False):
        connections = rated_connections(clients, per_client, batch) if rated else clients * -(-per_client // batch)
        check_client_result(raw, clients, per_client, batch, connections, mixed=mixed, rated=rated)

    def test_complete_and_failed_results_are_well_formed(self):
        self.check(client_raw())
        self.check(client_raw(latency_ns=[1, 8000], errors=["reset"]))  # Both limits of a latency.
        self.check(client_raw(latency_ns=[], errors=["refused"], connections=0))
        self.check(client_raw(fast_latency_ns=[1000, 2000], wait_latency_ns=[3000, 1000]), mixed=True)
        self.check(client_raw(latency_ns=[], errors=["refused"], connections=0), mixed=True)
        parts = dict(blocked_ns=[0, 1000, 0, 0], late_ns=[999, 1000, 0, 0], dial_ns=[1, 1000, 1, 1])
        self.check(client_raw(connections=4, **parts), batch=1, rated=True)  # The parts can make up the whole latency.
        self.check(client_raw(latency_ns=[], errors=["refused"], connections=0), rated=True)

    def test_malformed_results_are_rejected(self):
        for raw in (None, [], 1, {}):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "invalid client result"):
                self.check(raw)
        for name in client_raw():
            raw = client_raw()
            del raw[name]
            with self.subTest(missing=name), self.assertRaisesRegex(ValueError, name):
                self.check(raw)
        for name, values in dict(
                elapsed_ns=(None, 0, -1, True, 8000.0, float("nan"), "8000", 2**63), connections=(None, -1, False, 1.0),
                errors=(None, {}, "reset", [None]),
                latency_ns=(None, {}, "1000", *([1000, value] for value in (None, 0, -1, True, 1.5, float("nan"), float("inf"), 8001))),
                ).items():
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, name):
                    self.check(client_raw(**{name: value}))

    def test_counts_must_fit_the_workload(self):
        def raw(successes, errors, connections):
            return client_raw(latency_ns=[1000] * successes, errors=["reset"] * errors, connections=connections)

        # Two clients with five requests each and up to two on a connection: six connections if all succeed.
        for successes, errors, connections in ((10, 0, 6), (9, 1, 6), (9, 1, 5), (5, 1, 3), (5, 1, 4), (0, 2, 0), (0, 2, 2), (8, 2, 4)):
            with self.subTest(successes=successes, errors=errors, connections=connections):
                self.check(raw(successes, errors, connections), clients=2, per_client=5, batch=2)
        for successes, errors, connections in ((11, 0, 6), (9, 0, 6), (10, 1, 6), (4, 1, 3), (9, 2, 6), (0, 3, 0),
                                               (10, 0, 4), (10, 0, 7), (9, 1, 4), (9, 1, 7), (0, 2, 3), (1, 2, 4)):
            with self.subTest(successes=successes, errors=errors, connections=connections), self.assertRaises(ValueError):
                self.check(raw(successes, errors, connections), clients=2, per_client=5, batch=2)

    def test_completed_clients_need_all_their_connections(self):
        # Three clients with five requests each and up to two on a connection. Two need three connections each, and the
        # third fails at its connect or at its first request.
        raw = client_raw(latency_ns=[1000] * 10, errors=["reset"])
        for connections in (6, 7):
            self.check(dict(raw, connections=connections), clients=3, per_client=5, batch=2)
        for connections in (5, 8):
            with self.subTest(connections=connections), self.assertRaisesRegex(ValueError, f"{connections} connections"):
                self.check(dict(raw, connections=connections), clients=3, per_client=5, batch=2)

    def test_every_possible_outcome_of_the_client_is_accepted(self):
        def outcomes(per_client, batch, limit):
            """Successes, errors and connections of one worker, for a failure at every step and for none."""
            done = connections = 0
            while done < per_client:
                yield done, 1, connections  # The connect fails.
                connections += 1
                count = min(per_client - done, limit)
                yield from ((done + request, 1, connections) for request in range(count))
                done, limit = done + count, batch
            yield done, 0, connections

        for clients, per_client, batch, rated in itertools.product((1, 2, 3), range(1, 7), range(1, 5), (False, True)):
            workers = [set(outcomes(per_client, batch, batch - worker * batch // min(clients, batch) % batch if rated else batch))
                       for worker in range(clients)]
            for successes, errors, connections in {tuple(map(sum, zip(*each))) for each in itertools.product(*workers)}:
                raw = client_raw(latency_ns=[1000] * successes, errors=["reset"] * errors, connections=connections)
                if rated:
                    dials = [int(batch == 1 or (request > 0 and
                             (request + worker * batch // min(clients, batch)) % batch == 0))
                             for worker in range(clients) for request in range(per_client)]
                    raw.update(blocked_ns=[0] * successes, late_ns=[0] * successes, dial_ns=dials[:successes])
                with self.subTest(clients=clients, per_client=per_client, batch=batch, rated=rated, successes=successes,
                                  errors=errors, connections=connections):
                    self.check(raw, clients=clients, per_client=per_client, batch=batch, rated=rated)

    def test_mixed_requests_must_alternate(self):
        def check(fast, waiting, errors, clients):
            self.check(client_raw(latency_ns=[1000] * (fast + waiting), fast_latency_ns=[1000] * fast,
                                  wait_latency_ns=[1000] * waiting, errors=["reset"] * errors, connections=clients),
                       clients=clients, mixed=True)

        for fast, waiting, errors, clients in ((2, 2, 0, 1), (2, 1, 1, 1), (4, 2, 2, 3), (1, 2, 3, 3)):
            with self.subTest(fast=fast, waiting=waiting, clients=clients):
                check(fast, waiting, errors, clients)
        for fast, waiting, errors, clients in ((3, 1, 0, 1), (1, 2, 1, 1), (3, 0, 3, 3), (0, 3, 3, 3)):
            with self.subTest(fast=fast, waiting=waiting, clients=clients), self.assertRaisesRegex(ValueError, "waiting requests"):
                check(fast, waiting, errors, clients)

    def test_timed_connects_must_match_the_connections(self):
        def check(dials, batch, connections):
            self.check(client_raw(connections=connections, blocked_ns=[0] * 4, late_ns=[0] * 4, dial_ns=dials),
                       batch=batch, rated=True)

        check([0] * 4, 4, 1)
        check([0, 0, 5, 0], 2, 2)  # The first connection is open before the schedule starts.
        check([5] * 4, 1, 4)
        for dials, batch, connections in (([5, 0, 0, 0], 4, 1), ([0] * 4, 2, 2), ([0, 5, 5, 5], 1, 4)):
            with self.subTest(dials=dials, batch=batch), self.assertRaisesRegex(ValueError, "timed connects"):
                check(dials, batch, connections)

    def test_equal_connection_counts_do_not_hide_grouped_reconnects(self):
        def check(dials):
            self.check(client_raw(connections=6, latency_ns=[1000] * 8, blocked_ns=[0] * 8, late_ns=[0] * 8,
                                  dial_ns=dials), clients=4, per_client=2, batch=2, rated=True)

        check([0, 0, 0, 1, 0, 0, 0, 1])
        with self.assertRaisesRegex(ValueError, "interleaved"):
            check([0, 0, 0, 0, 0, 1, 0, 1])

    def test_mixed_latencies_must_be_those_of_all_requests(self):
        for change in ({}, dict(fast_latency_ns=[1000, 2000]), dict(fast_latency_ns=[1000, 2000], wait_latency_ns=[3000]),
                       dict(fast_latency_ns=[1000, 2000], wait_latency_ns=[3000, 1001]),
                       dict(fast_latency_ns=[1000, 2000], wait_latency_ns=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.check(client_raw(**change), mixed=True)
        with self.assertRaisesRegex(ValueError, "mixed"):
            self.check(client_raw(fast_latency_ns=[1000, 2000], wait_latency_ns=[3000, 1000]))

    def test_rated_timings_must_be_complete_and_fit_their_latency(self):
        parts = dict(blocked_ns=[0] * 4, late_ns=[0] * 4, dial_ns=[0] * 4)
        for name in parts:
            for value in (None, [], [0] * 3, [0] * 5, [0, 0, 0, -1], [0, 0, 0, False], [0, 0, 0, 1001]):
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    self.check(client_raw(**{**parts, name: value}), rated=True)
        with self.assertRaisesRegex(ValueError, "exceed"):
            self.check(client_raw(**dict(parts, blocked_ns=[500, 0, 0, 0], late_ns=[501, 0, 0, 0])), rated=True)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            self.check(client_raw(**parts))

    def run_sequence(self, measure, requests):
        """Malformed output fails its own sample, keeps the evidence and does not stop the next sample."""
        valid = dict(latency_ns=[1000] * requests, errors=[], elapsed_ns=1000000, connections=requests // 16)
        cases = (("{}", "elapsed_ns"), (json.dumps(dict(valid, latency_ns=None)), "latency_ns"),
                 (json.dumps(valid)[:-1], "delimiter"), ("", "Expecting value"), (None, None))
        for number, (measured, reason) in enumerate(cases, 1):
            with self.subTest(measured=(measured or "")[:40]), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                server, client = root / "server", root / "client"
                server.write_text(f"#!{sys.executable}\nimport sys\nsys.stdin.read()\nprint('LOG_RECORDS 0 0')\n")
                server.chmod(0o755)
                fake_client(client, measured, requests)
                row = measure(server, client, root, number)
                logs = root / row["logs"]
                if reason is None:
                    self.assertEqual((row["status"], row["reason"]), ("passed", None))
                else:
                    self.assertEqual((row["status"], row["measurement"]), ("failed", None))
                    self.assertIn(reason, row["reason"])
                    self.assertEqual((logs / "measurement.json").read_text(), measured + "\n")
                self.assertEqual(row["warmup"]["status"], "passed")
                self.assertEqual(row["server_exit_code"], 0)
                self.assertEqual((logs / "measurement.stderr.log").read_text(), "client evidence\n")

    def test_a_sample_keeps_malformed_output_and_the_next_sample_runs(self):
        def measure(server, client, output, repetition):
            with patch("run.await_port", return_value=1):
                return sample("fang", "json", 16, "keep-alive", repetition, dict(fang=server, client=client), output, {})
        self.run_sequence(measure, 4096)

    def test_a_request_log_sample_keeps_malformed_output_and_the_next_sample_runs(self):
        log = runpy.run_path(str(Path(__file__).parent / "request_log" / "run.py"))

        def measure(server, client, output, repetition):
            # The fake server has no listener, so its CORS policy cannot be read either.
            with patch.dict(log["HARNESS"], await_port=Mock(return_value=1), listener_context=Mock(), verify_backlog=Mock()), \
                    patch.dict(log["sample"].__globals__, require_policy=Mock()):
                return log["sample"](server, client, output, {}, "disabled", "json", "keep-alive", 16, repetition, {})
        self.run_sequence(measure, log["REQUESTS"])


def rate_raw(count=200, blocked=0, late=1000, connect=0, exchange=9000, cpu=0.5, client_cpus=2, rate=1000):
    """Timings in which every request has the same parts, at exactly the offered rate."""
    elapsed = count * 10**9 // rate
    return dict(latency_ns=[blocked + late + connect + exchange] * count, blocked_ns=[blocked] * count,
                wire_ns=[2000] * count, receive_ns=[1000] * count, clock_drift_ns=100, event_loops=client_cpus,
                late_ns=[late] * count, dial_ns=[connect] * count, elapsed_ns=elapsed, cpu_ns=int(elapsed * cpu * client_cpus),
                heartbeat_ns=100000, heartbeat_expirations=elapsed // 100000)


class RateTests(unittest.TestCase):
    def topology(self, root, cores):
        for cpu, core in enumerate(cores):
            folder = Path(root) / f"cpu{cpu}" / "topology"
            folder.mkdir(parents=True)
            (folder / "physical_package_id").write_text("0\n")
            (folder / "core_id").write_text(f"{core}\n")
        return list(range(len(cores)))

    def test_split_keeps_the_threads_of_a_core_together(self):
        for cores, server, client in (((0, 0, 1, 1), [0, 1], [2, 3]), ((0, 1, 0, 1), [0, 2], [1, 3])):
            with tempfile.TemporaryDirectory() as temp:
                places = placements(self.topology(temp, cores), Path(temp))
            self.assertEqual((places["split"]["server"], places["split"]["client"]), (server, client))
            self.assertFalse(places["split"]["core_shared_by_sides"])
            self.assertEqual(sorted(places["shared"]["server"]), [0, 1, 2, 3])
            self.assertEqual(places["shared"]["server"], places["shared"]["client"])
            self.assertTrue(places["shared"]["core_shared_by_sides"])

    def test_single_gives_the_server_one_cpu_and_the_client_the_rest(self):
        for cores, client, shared in (((0, 0, 1, 1), [1, 2, 3], True), ((0, 1, 0, 1), [2, 1, 3], True),
                                      ((0, 1, 2, 3), [1, 2, 3], False)):
            with self.subTest(cores=cores), tempfile.TemporaryDirectory() as temp:
                single = placements(self.topology(temp, cores), Path(temp))["single"]
                self.assertEqual((single["server"], single["client"]), ([0], client))
                self.assertEqual(single["core_shared_by_sides"], shared)

    def test_split_reports_a_shared_core_and_rejects_odd_counts(self):
        with tempfile.TemporaryDirectory() as temp:
            cpus = self.topology(temp, (0, 0, 0))
            self.assertTrue(placements(cpus[:2], Path(temp))["split"]["core_shared_by_sides"])
            with self.assertRaisesRegex(ValueError, "even number"):
                placements(cpus, Path(temp))

    def test_pinned_processes_size_their_own_scheduler(self):
        env = {"GOMAXPROCS": "4", "A": "b"}
        self.assertEqual(pinned(["server"], env, None), (["server"], env))
        for cpus, mask, count in (([2, 3], "2,3", "2"), ([0], "0", "1"), ([2, 1, 3], "2,1,3", "3")):
            with self.subTest(cpus=cpus):
                self.assertEqual(pinned(["server"], env, cpus),
                                 (["taskset", "-c", mask, "server"], {"GOMAXPROCS": count, "A": "b"}))

    def test_a_rated_sample_pins_each_side_and_counts_the_client_cpus(self):
        capacities = {("single", clients): 1000 for clients in (64, 256, 1024)}
        with tempfile.TemporaryDirectory() as temp:
            places = placements(self.topology(temp, (0, 0, 1, 1)), Path(temp))
            options = next(case[5] for case in rate_cases(("fang",), {"single": places["single"]}, capacities))
            options["include_p55"] = True
            commands, missing = [], []

            def client(command, stdout, env, **_):
                commands.append((command[:3], env["GOMAXPROCS"]))
                count, workers, batch = (int(command[command.index(name) + 1]) for name in ("-requests", "-clients", "-batch"))
                raw = dict(latency_ns=[1000] * count * workers, errors=[], elapsed_ns=1000000, connections=workers * -(-count // batch))
                if "-rate" in command:
                    # 2.1 CPUs are 70% of three, but more than two.
                    connections = rated_connections(workers, count, batch)
                    raw = dict(rate_raw(count=count * workers, cpu=0.7, client_cpus=3, rate=options["rate"]), errors=[],
                               connections=connections)
                    for name in missing:
                        del raw[name]
                    raw["dial_ns"] = [500 if index and (index + worker) % batch == 0 else 0
                                      for worker in range(workers) for index in range(count)]
                json.dump(raw, stdout)
                return Mock(returncode=0)

            binaries = {name: Path(temp) / name for name in ("fang", "client")}
            for path in binaries.values():
                path.touch()
            server = Mock(pid=1, returncode=0)
            server.wait.return_value = server.poll.return_value = 0
            with patch("run.subprocess.Popen", return_value=server) as popen, patch("run.subprocess.run", side_effect=client), \
                    patch("run.await_port", return_value=1), patch("run.tcp_snapshot", return_value={}), \
                    patch("run.context_switches", return_value=unavailable("test")), \
                    patch("run.cpu_snapshot", return_value=None), patch("run.peak_rss", return_value=unavailable("test")):
                row = sample("fang", "plaintext", 64, "keep-alive", 1, binaries, Path(temp), {"GOMAXPROCS": "4"}, options)
                missing.append("cpu_ns")
                failed = sample("fang", "plaintext", 64, "keep-alive", 2, binaries, Path(temp), {"GOMAXPROCS": "4"}, options)
        self.assertEqual(row["status"], "passed", row["reason"])
        self.assertEqual(row["measurement"]["latency_ms"]["p55"], 0.01)
        self.assertEqual((popen.call_args.args[0][:3], popen.call_args.kwargs["env"]["GOMAXPROCS"]), (["taskset", "-c", "0"], "1"))
        self.assertEqual(commands, [(["taskset", "-c", "1,2,3"], "3")] * 6)
        self.assertEqual((failed["status"], failed["reason"], failed["measurement"]["successes"]),
                         ("failed", "the CPU time of the request generator is unavailable", options["requests"]))
        load = row["measurement"]["load"]
        self.assertAlmostEqual(load["client_cpu_share"], 0.7, places=3)
        self.assertEqual(load["client_limits"], [])

    def test_connection_count_follows_the_spread_reconnects(self):
        self.assertEqual(rated_connections(2, 6, 4), 4)
        self.assertEqual(rated_connections(1, 8, 4), 2)
        self.assertEqual(rated_connections(3, 5, 1), 15)
        # One of every 64 workers starts with a full connection.
        self.assertEqual(rated_connections(1024, 128, 64), 16 * 2 + 1008 * 3)
        # The last group is incomplete and does not include a worker with a short first connection.
        self.assertEqual(rated_connections(5, 2, 4), 6)
        self.assertEqual(rated_connections(5, 2, 4, legacy=True), 6)
        self.assertEqual(rated_connections(6, 2, 4), 7)
        self.assertEqual(rated_connections(6, 3, 4), 8)
        self.assertEqual(rated_connections(6, 3, 4, legacy=True), 9)

    def test_receive_and_wire_are_independent_distributions(self):
        raw = rate_raw(count=100)
        raw["receive_ns"] = [index * 10 for index in range(100)]
        raw["wire_ns"] = [9000 - value for value in raw["receive_ns"]]
        raw["clock_drift_ns"] = 50000
        raw["event_loops"] = 1
        load = rate_metrics(raw, 1000, 2, clients=1)
        self.assertEqual((load["wire_p50_ms"], load["wire_p99_ms"]), (0.0085, 0.00899))
        self.assertEqual((load["receive_p50_ms"], load["receive_p99_ms"]), (0.00049, 0.00098))
        self.assertEqual((load["event_loops"], load["clock_drift_ns"]), (1, 50000))

    def test_invalid_or_inconsistent_kernel_observations_are_rejected(self):
        raw = rate_raw(count=2)
        for field in ("wire_ns", "receive_ns"):
            for value in (None, [], [1], [1, 2, 3], [True, 1], [1.5, 1], [1, -1], [1, 9000]):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    rate_metrics(dict(raw, **{field: value}), 1000, 2)
        # Totals fit over the whole run but the second request exceeds its individual exchange.
        with self.assertRaisesRegex(ValueError, "exceed"):
            rate_metrics(dict(raw, wire_ns=[500, 7000], receive_ns=[100, 2001]), 1000, 2)

    def test_only_the_generator_marks_a_sample_as_client_limited(self):
        for change, limits in (
                ({}, []),
                ({"late": 9000}, ["late-sends"]),
                # A slow response delays the next sends of its worker. That is not the generator.
                ({"blocked": 90000}, []),
                ({"connect": 90000}, []),
                ({"cpu": 0.89}, []),
                ({"cpu": 0.91}, ["client-cpu"]),
                ({"cpu": 0.95, "late": 90000}, ["client-cpu", "late-sends"])):
            with self.subTest(change=change):
                self.assertEqual(rate_metrics(rate_raw(**change), 1000, 2)["client_limits"], limits)

    def test_late_sends_count_only_in_the_slowest_percent(self):
        raw = rate_raw(count=1000)
        for index in range(10):
            raw["late_ns"][index] = 50000
            raw["latency_ns"][index] = 59000
        load = rate_metrics(raw, 1000, 2)
        self.assertEqual(load["client_limits"], ["late-sends"])
        self.assertAlmostEqual(load["slowest_percent_share"]["late"], 50 / 59)
        self.assertEqual((load["late_p50_ms"], load["late_p99_ms"], load["exchange_p99_ms"]), (0.001, 0.001, 0.009))

    def test_the_slowest_percent_rounds_up_and_prefers_earlier_requests(self):
        for count, slowest in ((1, 1), (99, 1), (100, 1), (101, 2), (200, 2), (65536, 656)):
            with self.subTest(count=count):
                self.assertEqual(slowest_percent([5] * count), list(range(slowest)))
        latencies = [1] * 100 + [3, 2, 3, 2]
        self.assertEqual(slowest_percent(latencies), [100, 102])
        self.assertEqual(slowest_percent([]), [])

    def test_equal_latencies_take_the_parts_of_the_earlier_request(self):
        for first, last, limits in ((6000, 1000, ["late-sends"]), (1000, 6000, [])):
            raw = rate_raw(count=100)
            raw["late_ns"][0], raw["late_ns"][-1] = first, last
            load = rate_metrics(raw, 1000, 2)
            with self.subTest(first=first):
                self.assertAlmostEqual(load["slowest_percent_share"]["late"], first / 10000)
                self.assertEqual((load["client_limits"], load["slowest_percent_rule"]), (limits, SLOWEST_PERCENT_RULE))

    def test_percentiles_and_the_slowest_percent_use_their_own_order(self):
        raw = rate_raw(count=250)
        # Every late send occurs twice and every exchange 50 times, in an order that no list shares.
        raw["late_ns"] = [index * 37 % 125 * 1000 for index in range(250)]
        raw["latency_ns"] = [late + 9000 + index % 5 * 1000 for index, late in enumerate(raw["late_ns"])]
        before = copy.deepcopy(raw)
        load = rate_metrics(raw, 1000, 2)
        self.assertEqual(raw, before)
        self.assertEqual([load[name] for name in ("late_p50_ms", "late_p99_ms", "exchange_p50_ms", "exchange_p99_ms")],
                         [0.062, 0.123, 0.011, 0.013])
        # Requests 27 and 152 tie for the last of the three places.
        self.assertEqual(slowest_percent(raw["latency_ns"]), [54, 179, 27])
        self.assertAlmostEqual(load["slowest_percent_share"]["late"], (123 + 123 + 124) / (136 + 136 + 135))

    def test_a_rate_needs_the_cpu_time_of_the_client(self):
        for value in (None, 0, -1, True, 1.5, 2**63, 10**400):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "CPU time"):
                rate_metrics(dict(rate_raw(), cpu_ns=value), 1000, 2)
        for value in (1, 2**63 - 1):
            rate_metrics(dict(rate_raw(), cpu_ns=value), 1000, 2)

    def test_a_missed_rate_is_reported_without_blaming_the_client(self):
        load = rate_metrics(rate_raw(), 1020, 2)
        self.assertFalse(load["rate_met"])
        self.assertAlmostEqual(load["achieved_ratio"], 1000 / 1020)
        self.assertEqual(load["client_limits"], [])
        self.assertTrue(rate_metrics(rate_raw(), 1000, 2)["rate_met"])

    def test_incomplete_timings_are_rejected(self):
        raw = rate_raw()
        raw["late_ns"].pop()
        with self.assertRaisesRegex(ValueError, "incomplete"):
            rate_metrics(raw, 1000, 2)

    def test_a_failed_heartbeat_rejects_the_sample_but_counts_every_request(self):
        for change, code, status in (({}, 0, "passed"), ({"heartbeat_error": "broken timer"}, 1, "failed"),
                                     # The generator must not hide the failure behind a clean exit.
                                     ({"heartbeat_error": "broken timer"}, 0, "failed")):
            raw = dict(rate_raw(count=8), errors=[], connections=rated_connections(2, 4, 4), **change)
            raw["dial_ns"][6] = 500  # The second worker reconnects once.
            with self.subTest(change=change, code=code), tempfile.TemporaryDirectory() as temp, \
                    patch("run.tcp_snapshot"), patch("run.context_switches"), \
                    patch("run.pinned", side_effect=lambda command, env, cpus: (command, env)):
                client = Path(temp) / "client"
                client.write_text(f"#!{sys.executable}\nprint({json.dumps(json.dumps(raw))})\nraise SystemExit({code})\n")
                client.chmod(0o755)
                result, _ = request_phase(str(client), 1, "plaintext", 2, 4, 4, Path(temp), "measurement", {}, cpus=[0, 1],
                                          diagnostic={"trace": False, "stagger_ms": 0, "rate": 1000})
            self.assertEqual((result["status"], result["successes"], result["errors"], result["unattempted"]), (status, 8, 0, 0))
            self.assertEqual(result.get("heartbeat_error"), change.get("heartbeat_error"))
            self.assertEqual("load" in result, status == "passed")

    def test_an_unavailable_observation_fails_the_sample_but_keeps_its_counts(self):
        valid = dict(rate_raw(count=8), errors=[], connections=rated_connections(2, 4, 4))
        valid["dial_ns"][6] = 500  # The second worker reconnects once.
        cases = [("cpu_ns", value, "CPU time") for value in (..., None, 0, True, 2**63)]  # Three dots leave the field out.
        cases += [("heartbeat_ns", value, "heartbeat") for value in (..., None, "100000", 50000)]
        cases += [("heartbeat_expirations", value, "heartbeat") for value in (..., None, 1, 2**64, "9" * 10000)]
        cases += [("heartbeat_error", value, None) for value in (None, "", 1, False)]
        cases += [("clock_drift_ns", value, "drift") for value in (..., True, 0.5, -1, 50001)]
        cases += [("event_loops", value, "loop") for value in (..., True, 2.0, 0, 1, 3)]
        cases += [(name, ..., name) for name in ("wire_ns", "receive_ns")]
        for name, value, reason in cases:
            raw = dict(valid, **{name: value})
            if value is ...:
                del raw[name]
            with self.subTest(name=name, value=str(value)[:20]), tempfile.TemporaryDirectory() as temp, \
                    patch("run.tcp_snapshot"), patch("run.context_switches"), \
                    patch("run.pinned", side_effect=lambda command, env, cpus: (command, env)):
                client = Path(temp) / "client"
                client.write_text(f"#!{sys.executable}\nprint({json.dumps(raw)!r})\n")
                client.chmod(0o755)
                result, _ = request_phase(str(client), 1, "plaintext", 2, 4, 4, Path(temp), "measurement", {}, cpus=[0, 1],
                                          diagnostic={"trace": False, "stagger_ms": 0, "rate": 1000})
                self.assertEqual([result[key] for key in ("status", "successes", "errors", "unattempted", "connections")],
                                 ["failed", 8, 0, 0, valid["connections"]])
                self.assertEqual((result["requests_per_second"], result["latency_ms"]), (None, None))
                observation = result["load" if reason else "heartbeat_error"]
                self.assertEqual((observation["value"], observation["status"]), (None, "unavailable"))
                self.assertIn(reason or "heartbeat_error", observation["reason"])
                self.assertLess(len(observation["reason"]), 200)

    def test_a_partial_failure_keeps_its_counts(self):
        raw = dict(latency_ns=[1000] * 5, elapsed_ns=8000, errors=["reset"], connections=2)
        with tempfile.TemporaryDirectory() as temp:
            client = Path(temp) / "client"
            client.write_text(f"#!{sys.executable}\nprint({json.dumps(json.dumps(raw))})\nraise SystemExit(1)\n")
            client.chmod(0o755)
            result, _ = request_phase(str(client), 1, "plaintext", 2, 4, 4, Path(temp), "warmup", {})
        self.assertEqual([result[name] for name in ("status", "successes", "errors", "unattempted", "connections")],
                         ["failed", 5, 1, 2, 2])
        self.assertIsNone(result["requests_per_second"])

    def test_a_sample_without_a_rate_has_no_heartbeat(self):
        for change, status in (({}, "passed"), ({"heartbeat_ns": 100000}, "failed"), ({"heartbeat_expirations": 1}, "failed"),
                               ({"heartbeat_error": "broken timer"}, "failed")):
            raw = dict(latency_ns=[1000] * 8, elapsed_ns=8000, errors=[], connections=2, **change)
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                client = Path(temp) / "client"
                client.write_text(f"#!{sys.executable}\nprint({json.dumps(json.dumps(raw))})\n")
                client.chmod(0o755)
                result, _ = request_phase(str(client), 1, "plaintext", 2, 4, 4, Path(temp), "warmup", {})
            self.assertEqual((result["status"], result["errors"], result["unattempted"]), (status, 0, 0))
            if status == "passed":
                self.assertNotIn("p55", result["latency_ms"])

    def test_the_heartbeat_is_required_and_kept(self):
        load = rate_metrics(rate_raw(), 1000, 2)
        self.assertEqual((load["heartbeat_ns"], load["heartbeat_expirations"]), (100000, 2000))
        for value in (1000, 2**64 - 1):  # Half of the schedule, and the largest value of the client.
            rate_metrics(dict(rate_raw(), heartbeat_expirations=value), 1000, 2)
        for name, others in (("heartbeat_ns", (50000, 200000)), ("heartbeat_expirations", (1, 999))):
            for value in (None, 0, -1, True, 1.5, 2**64, *others):
                with self.subTest(name=name, value=value), self.assertRaisesRegex(ValueError, "heartbeat"):
                    rate_metrics(dict(rate_raw(), **{name: value}), 1000, 2)

    def test_the_slowest_server_sets_the_rate_of_every_server(self):
        scales = {"shared": 3, "split": 2, "single": 1}
        rows = [dict(framework=arm, clients=clients, diagnostic={"placement": place},
                     measurement={"requests_per_second": rps * clients * scale})
                for place, scale in scales.items() for clients in (64, 256, 1024)
                for arm, speeds in (("fang", (900, 1000, 5000)), ("gin", (700, 100, 800))) for rps in speeds]
        capacities = rate_capacities(rows)
        self.assertEqual({place: capacities[place, 64] for place in scales}, {"shared": 2100 * 64, "split": 1400 * 64, "single": 700 * 64})
        arms = ("fang", "gin", "axum", "keratine")
        places = {"shared": {"server": [0, 1, 2, 3], "client": [0, 1, 2, 3]}, "split": {"server": [0, 1], "client": [2, 3]},
                  "single": {"server": [0], "client": [1, 2, 3]}}
        cases = list(rate_cases(arms, places, capacities))
        self.assertEqual(len(cases), 4 * 3 * 3 * 3 * 4)
        positions = {}
        for start in range(0, len(cases), 4):
            block = cases[start:start + 4]
            self.assertEqual(len({(*case[1:5], json.dumps(case[5])) for case in block}), 1)
            for position, (arm, _, clients, _, _, options) in enumerate(block):
                self.assertEqual(options["rate"], 700 * scales[options["placement"]] * clients * options["offered_share"] // 100)
                self.assertEqual(options["cpus"], places[options["placement"]])
                self.assertEqual(options["requests"] % clients, 0)
                positions.setdefault((arm, clients, options["variant"]), []).append(position)
        self.assertTrue(all(sorted(seen) == [0, 1, 2, 3] for seen in positions.values()))

    def test_matrix_marks_client_limited_cells(self):
        capacities = {"shared": 600, "split": 500, "single": 300}
        limited = {("split", 80): "late-sends", ("single", 50): "client-cpu"}

        def fake_sample(framework, workload, clients, mode, repetition, binaries, output, env, options):
            row = latency_row(framework, repetition, clients=clients,
                              rps=float(capacities[options["placement"]]) if framework == "gin" else 1000.0)
            row.update(workload=workload, mode=mode, diagnostic=options)
            if "rate" in options:
                self.assertEqual(options["rate"], capacities[options["placement"]] * options["offered_share"] // 100)
                limit = limited.get((options["placement"], options["offered_share"])) if repetition == 1 else None
                client_cpus = len(options["cpus"]["client"])
                # 70% of three CPUs is more than two CPUs, so a wrong CPU count changes the marks.
                raw = rate_raw(late=90000 if limit == "late-sends" else 0, cpu=0.95 if limit == "client-cpu" else 0.7,
                               client_cpus=client_cpus, rate=options["rate"])
                row["measurement"]["latency_ms"]["p99.9"] = 2.0
                row["measurement"]["load"] = rate_metrics(raw, options["rate"], client_cpus)
            return row

        with tempfile.TemporaryDirectory() as temp:
            places = placements(self.topology(temp, (0, 0, 1, 1)), Path(temp))
        self.assertEqual({name: len(place["client"]) for name, place in places.items()}, {"shared": 4, "split": 2, "single": 3})
        with tempfile.TemporaryDirectory() as temp, \
                patch("run.metadata", return_value={"fang_commit": "test", "cpu_model": "test"}), \
                patch("run.binary_identity", return_value={}), \
                patch("run.placements", return_value=places), \
                patch("run.sample", side_effect=fake_sample), \
                patch("run.os.sched_getaffinity", return_value={0, 1, 2, 3}, create=True), \
                patch.object(sys, "argv", ["run.py", "--matrix", "rate", "--bin-dir", temp, "--output", temp]):
            self.assertEqual(main(), 0)
            result = json.loads((Path(temp) / "rate-results.json").read_text())
            text = (Path(temp) / "summary.md").read_text()
        self.assertEqual((len(result["calibration"]["samples"]), len(result["samples"])), (108, 432))
        self.assertEqual(result["metadata"]["final_connection"], "close-at-limit-only")
        self.assertIn("Wire P99 ms | Receive P99 ms", text)
        self.assertEqual(len(result["comparisons"]), 108)
        self.assertEqual({(cell["placement"], cell["requests_per_second"]) for cell in result["calibration"]["capacities"]},
                         set(capacities.items()))
        for cell in result["comparisons"]:
            self.assertEqual(cell["values"]["wire_p99_ms"]["median"], 0.002)
            self.assertEqual(cell["values"]["receive_p99_ms"]["median"], 0.001)
            limit = limited.get((cell["placement"], cell["offered_share"]))
            self.assertEqual((cell["client_limits"], cell["client_limited"], cell["rate_missed"]),
                             ({limit: 1} if limit else {}, int(bool(limit)), 0))
        self.assertEqual((text.count("**1/4** `late-sends`"), text.count("**1/4** `client-cpu`")), (12, 12))
        self.assertEqual(text.count("| 0 | 0/4 |"), 84)


class ListenerTests(unittest.TestCase):
    endpoint = "127.0.0.1:4096"
    line = "LISTEN 0 128 127.0.0.1:4096 0.0.0.0:* ino:42 sk:10"

    def test_exact_single_listener(self):
        self.assertEqual(queue_row(self.line, self.endpoint), dict(inode=42, recv_q=0, send_q=128))
        for text in ("", self.line + "\n" + self.line, self.line.replace("4096", "40960"),
                     self.line.replace("LISTEN", "ESTAB"), self.line.replace("ino:42", "ino:0"),
                     self.line.replace("ino:42", "ino:42 ino:43"), self.line.replace("0 128", "? 128")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                queue_row(text, self.endpoint)

    def test_namespace_and_descriptor_required(self):
        with tempfile.TemporaryDirectory() as temp, patch("run.read_queue") as read:
            proc = Path(temp)
            for name in ("self", "17"):
                (proc / name / "ns").mkdir(parents=True)
                (proc / name / "ns/net").symlink_to("net:[1]")
            (proc / "17/fd").mkdir()
            somaxconn = proc / "sys/net/core/somaxconn"
            somaxconn.parent.mkdir(parents=True)
            somaxconn.write_text("128\n")
            calibration = dict(status="passed", netns="net:[1]", somaxconn=128)
            fd = proc / "17/fd/8"
            fd.symlink_to("socket:[420]")
            read.return_value = queue_row(self.line, self.endpoint)
            self.assertIn("reason", listener_context(17, 4096, calibration, proc)["identity"])
            fd.unlink()
            fd.symlink_to("socket:[42]")
            ctx = listener_context(17, 4096, calibration, proc)
            self.assertEqual(ctx["identity"]["value"]["fd"], "8")
            self.assertIn("reason", ctx["sysctls"]["net/ipv4/tcp_syncookies"])
            read.reset_mock()
            failed = dict(status="unavailable", reason="indistinguishable")
            self.assertIn("indistinguishable", listener_context(17, 4096, failed, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("512\n")
            self.assertIn("no longer matches", listener_context(17, 4096, calibration, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("128\n")
            somaxconn.unlink()
            self.assertIn("somaxconn unavailable", listener_context(17, 4096, calibration, proc)["identity"]["reason"])
            read.assert_not_called()
            somaxconn.write_text("128\n")
            observer_netns = proc / "self/ns/net"
            observer_netns.unlink()
            self.assertIn(
                "observer network namespace unavailable",
                listener_context(17, 4096, calibration, proc)["identity"]["reason"],
            )
            read.assert_not_called()
            observer_netns.symlink_to("net:[2]")
            read.reset_mock()
            server_netns = proc / "17/ns/net"
            server_netns.unlink()
            self.assertIn(
                "server network namespace unavailable",
                listener_context(17, 4096, calibration, proc)["identity"]["reason"],
            )
            read.assert_not_called()
            server_netns.symlink_to("net:[1]")
            self.assertIn("reason", listener_context(17, 4096, calibration, proc)["identity"])
            read.assert_not_called()

    def test_disposable_listener_calibration(self):
        for limit, queues, inode, reason in ((128, (64, 128), 42, None),
                                             (32, (32, 32), 42, "indistinguishable"),
                                             (128, (64, 256), 42, "differs"),
                                             (128, (64,), 43, "inode mismatch")):
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp, \
                    patch("run.socket.socket") as create, patch("run.read_queue") as read:
                proc = Path(temp)
                for directory in ("self/fd", "self/ns", "sys/net/core"):
                    (proc / directory).mkdir(parents=True)
                (proc / "self/ns/net").symlink_to("net:[1]")
                (proc / "self/fd/8").symlink_to("socket:[42]")
                (proc / "sys/net/core/somaxconn").write_text(str(limit))
                listener = create.return_value.__enter__.return_value
                listener.fileno.return_value = 8
                listener.getsockname.return_value = ("127.0.0.1", 4096)
                read.side_effect = [dict(recv_q=0, send_q=q, inode=inode) for q in queues]
                result = calibrate_send_q(proc)
                self.assertEqual(create.return_value.__exit__.call_count, len(queues))
                self.assertEqual([call.args[0] for call in listener.listen.call_args_list], [64, 256][:len(queues)])
                if reason is None:
                    self.assertEqual(result["status"], "passed")
                    self.assertEqual([p["send_q"] for p in result["probes"]], list(queues))
                else:
                    self.assertEqual(result["status"], "unavailable")
                    self.assertIn(reason, result["reason"])

    def test_queue_sampling_requires_identity_and_matching_inode(self):
        for enabled, identity, reason in ((True, unavailable("unknown owner"), "unknown owner"),
                                          (False, observed({"inode": 42}), "disabled"),
                                          (True, observed({"inode": 41}), "inode changed")):
            with patch("run.subprocess.Popen") as popen, patch("run.read_queue") as read:
                client = popen.return_value.__enter__.return_value
                client.poll.return_value = None
                read.return_value = queue_row(self.line, self.endpoint)
                data = {}
                observe_client([], None, None, {}, 4096, identity, enabled, data)
                self.assertEqual(read.call_count, int(enabled and identity["value"] is not None))
                self.assertEqual(data["samples"], [])
                self.assertIn(reason, data["stop_reason"])

    def test_sampler_spaces_calls_from_completion_and_caps(self):
        now = 0.0
        starts = []

        def read(port, timeout):
            nonlocal now
            starts.append(now)
            now += 0.030
            return queue_row(self.line, self.endpoint)

        def wait(timeout):
            nonlocal now
            if timeout < 1:
                now += timeout
                raise subprocess.TimeoutExpired([], timeout)
            client.poll.return_value = 0

        with patch("run.subprocess.Popen") as popen, patch("run.time.monotonic", lambda: now), \
                patch("run.read_queue", read), patch("run.SS_LIMIT", 3):
            client = popen.return_value.__enter__.return_value
            client.poll.return_value = None
            client.wait.side_effect = wait
            data = {}
            observe_client([], None, None, {}, 4096, observed({"inode": 42}), True, data)
            self.assertTrue(data["truncated"])
            self.assertEqual(len(starts), 3)
            self.assertAlmostEqual(starts[-1], 0.1)
            self.assertAlmostEqual(data["samples"][1]["start_gap_ms"], 50)
            self.assertAlmostEqual(data["samples"][1]["duration_ms"], 30)

    def test_client_timeout_reaps_process(self):
        with patch("run.subprocess.Popen") as popen:
            client = popen.return_value.__enter__.return_value
            client.poll.return_value = None
            client.wait.side_effect = [subprocess.TimeoutExpired([], 120), -9]
            data = {}
            with self.assertRaises(subprocess.TimeoutExpired):
                observe_client([], None, None, {}, 4096, unavailable("no identity"), True, data)
            client.kill.assert_called_once_with()
            client.wait.assert_called_with()
            self.assertIn("timed out", data["stop_reason"])

    def test_process_matrix_and_artifact_identity(self):
        cases = list(listener_cases())
        self.assertEqual(len(cases), 24)
        stock = set()
        for first, second in zip(cases[::2], cases[1::2], strict=True):
            framework, workload, clients, mode, rep, condition = first
            self.assertEqual(first[1:], second[1:])
            self.assertEqual((framework, second[0]), ("fang", "gin") if rep == 1 else ("gin", "fang"))
            self.assertEqual((workload, mode), ("json", "new-tcp"))
            cell = (clients, condition["requests"], condition["stagger_ms"])
            if condition["trace"] and condition["sampling"]:
                stock.add((rep, cell))
            else:
                self.assertEqual(cell, (1024, 4096, 0))
                self.assertNotEqual(condition["trace"], condition["sampling"])
        self.assertEqual(stock, {(rep, cell) for rep in (1, 2) for cell in
                                 ((64, 4096, 0), (1024, 4096, 0), (1024, 4096, 50), (1024, 16384, 0))})
        with tempfile.TemporaryDirectory() as temp:
            binary = Path(temp) / "client"
            binary.write_bytes(b"abc")
            self.assertEqual(binary_identity({"client": binary})["client"], {
                "bytes": 3, "sha256": "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            })


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.log = self.root / "server.stdout.log"
        self.server = Mock(returncode=1)
        self.server.poll.return_value = None

    def test_fragmented_port_and_terminator(self):
        for record in (b"READY 1\n", b"READY 65535\r\n"):
            for split in range(len(record)):
                with self.subTest(record=record, split=split):
                    self.log.write_bytes(b"starting\n" + record[:split])
                    with self.log.open("ab", buffering=0) as writer, patch("run.time.sleep") as sleep:
                        sleep.side_effect = lambda _: writer.write(record[split:])
                        self.assertEqual(await_port(self.server, self.log), int(record.split()[1]))
                        sleep.assert_called_once()

    def test_record_limit_and_long_diagnostic(self):
        exact = b"READY " + b"0" * (MAX_READY_BYTES - len(b"READY 7\n")) + b"7\n"
        self.log.write_bytes(b"x" * (MAX_READY_BYTES + 1) + b"READY 3\n" + exact)
        self.assertEqual(await_port(self.server, self.log), 7)
        self.log.write_bytes(exact[:-1] + b"0\n")
        with self.assertRaisesRegex(RuntimeError, "exceeds byte limit"):
            await_port(self.server, self.log)

    def test_invalid_announcement_is_terminal(self):
        for field in (b"", b"0", b"65536", b"+1", b"3 ", b"8\r1", b"\xff"):
            with self.subTest(field=field):
                self.log.write_bytes(b"READY " + field + b"\nREADY 1\n")
                with self.assertRaisesRegex(RuntimeError, "invalid server readiness"):
                    await_port(self.server, self.log)

    def test_exit_or_expired_deadline_during_read(self):
        self.log.write_bytes(b"READY 42\n")
        self.server.poll.side_effect = [None, 1]
        with self.assertRaisesRegex(RuntimeError, "exited before readiness"):
            await_port(self.server, self.log)
        self.server.poll.side_effect = None
        with patch("run.time.monotonic", side_effect=[0, 0, SERVER_TIMEOUT]):
            with self.assertRaisesRegex(RuntimeError, "did not announce"):
                await_port(self.server, self.log)

    def test_slow_fragments_do_not_renew_the_deadline(self):
        self.log.write_bytes(b"READY ")
        clock = 0
        fragments = iter((b"8", b"0", b"\n"))

        def append_delay(_):
            nonlocal clock
            clock += SERVER_TIMEOUT / 3 + 0.1
            with self.log.open("ab") as writer:
                writer.write(next(fragments))

        with patch("run.time.monotonic", side_effect=lambda: clock), patch("run.time.sleep", side_effect=append_delay):
            with self.assertRaisesRegex(RuntimeError, "did not announce"):
                await_port(self.server, self.log)
        self.assertEqual(self.log.read_bytes(), b"READY 80\n")

    def test_incomplete_sample_times_out_and_reaps_without_load(self):
        binary = self.root / "fang"
        binary.write_bytes(b"x")

        def launch(*args, **kwargs):
            kwargs["stdout"].write("READY 80")
            kwargs["stdout"].flush()
            return self.server

        self.server.wait.side_effect = [subprocess.TimeoutExpired([], SERVER_TIMEOUT), -9]
        with patch("run.subprocess.Popen", side_effect=launch), patch("run.request_phase") as phase, \
                patch("run.time.sleep"), patch("run.time.monotonic", side_effect=range(100)):
            report = sample("fang", "json", 1, "keep-alive", 1, {"fang": binary}, self.root, {})
        self.assertEqual(report["status"], "failed")
        self.assertIn("did not announce", report["reason"])
        self.assertIsNone(report["measurement"])
        phase.assert_not_called()
        self.server.stdin.close.assert_called_once()
        self.server.kill.assert_called_once()
        self.assertEqual(self.server.wait.call_args_list, [call(timeout=SERVER_TIMEOUT), call()])
