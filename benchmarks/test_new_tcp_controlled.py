#!/usr/bin/env python3
"""Independent fixtures for the opt-in controlled new-TCP profile."""

import contextlib
import copy
import hashlib
import io
import json
import math
from pathlib import Path
import tempfile
import unittest
import zipfile
from unittest.mock import patch

import controlled
import controlled_tcp as tcp
import run


def calibration():
    return dict(status="passed", netns="net:[17]", somaxconn=4096,
                probes=[dict(requested=value, expected=value, send_q=value, recv_q=0, inode=value,
                             endpoint=f"127.0.0.1:{10000 + value}", fd=3) for value in (64, 256)])


def policy():
    return {name: run.observed(value) for name, value in (
        ("net/core/somaxconn", 4096), ("net/ipv4/tcp_max_syn_backlog", 1024),
        ("net/ipv4/tcp_syncookies", 1), ("net/ipv4/tcp_abort_on_overflow", 0))}


def listener():
    before = {name: run.observed(17) for name in tcp.TCP_COUNTERS}
    after = {name: run.observed(20) for name in tcp.TCP_COUNTERS}
    return dict(pid=42, endpoint="127.0.0.1:12345", observer_netns=run.observed("net:[17]"),
                server_netns=run.observed("net:[17]"), sysctls=policy(),
                identity=run.observed(dict(inode=52, fd="3", recv_q=0, send_q=4096)),
                sampling=dict(samples=[], truncated=False, stop_reason="sampling disabled by condition"),
                tcp_before=before, tcp_after=after)


def metadata():
    images = {arm: dict(bytes=8, sha256=("a" if arm.startswith("base") else "b") * 64) for arm in controlled.ARMS}
    images["client"] = dict(bytes=9, sha256="c" * 64)
    return dict(revisions=dict(base="a" * 40, head="b" * 40), pair_source="direct", pair_manifest_sha256=None, harness_commit="c" * 40, rattle_commit=tcp.RATTLE_COMMIT,
                fang_optimization="rattle_binary o3 = True", fang_workers=64, fang_queue_capacity=1024,
                fang_server_connection_request_cap=100, client_cpu_count=4, open_file_limit=10240,
                cpu_model="Processor A", cpu_affinity=[0, 1, 2, 3], root_cgroup_cpu_max="max 100000",
                cpu_quota_chain=[dict(path="/", cpu_max="max 100000"), dict(path="/runner", cpu_max="400000 100000")],
                topology={str(cpu): dict(physical_package_id="0", core_id=str(cpu), thread_siblings_list=str(cpu))
                          for cpu in range(4)}, send_q_calibration=calibration(), run_id="17", run_attempt="1",
                runner="ubuntu-24.04", runner_image="image", uname=dict(release="kernel"), client_version="fang-http-client 1 linux epoll test", bazel_version="bazel",
                python_version="python", identical_builds=False, binaries=images,
                harness=dict.fromkeys(tcp.HARNESS, "e" * 64))


def raw_fixture(path, phase, count):
    # A known distribution. The maximum, >=100 ms and >=1 s are independent exact witnesses.
    # The measured fixture puts the 99.9th percentile above P99, not at either of the two tail witnesses.
    times = [1_000_000] * count
    if phase == "measurement":
        for i in range(count // 40):
            times[i] = 2_000_000
        # About 0.2% exceed P99; exactly two requests reach the 100 ms threshold.
        for i in range(count // 500):
            times[i] = 10_000_000
        # Keep each worker's 256 sequential requests within the two-second phase.
        times[0], times[1], times[-1] = 100_000_000, times[-1], 1_000_000_000
    raw = dict(elapsed_ns=2_000_000_000, latency_ns=times, connections=count, errors=[])
    path.write_text(json.dumps(raw))
    result = dict(status="passed", client_exit_code=0, expected_requests=count, successes=count,
                  errors=0, unattempted=0, connections=count, expected_connections=count,
                  elapsed_seconds=2.0, requests_per_second=count / 2)
    if phase == "measurement":
        average = (count + count // 40 + 8 * (count // 500) + 1080) / count
        result.update(latency_ms={"average": average, "p50": 1.0, "p95": 1.0, "p99": 2.0, "p99.9": 10.0},
                      max_latency_ms=1000.0, requests_ge_100ms=2, requests_ge_1s=1)
    else:
        result["latency_ms"] = dict(average=1.0, p50=1.0, p95=1.0, p99=1.0)
    return raw, result


def sample_fixture(root):
    row = dict(framework="base-1", workload="json", mode="new-tcp", clients=256, repetition=1, lead_in=False,
               status="passed", reason=None, shutdown="clean", server_exit_code=0, executable_bytes=8,
               max_requests_per_connection=1, diagnostic=tcp.options_of(False), started_seconds=0.0,
               finished_seconds=8.0, logs="controlled-new-tcp-json-new-tcp-256-1-base-1",
               listener=listener(), server_cpu_percent=run.observed(50.0),
               server_peak_rss_bytes=run.observed(4 * 2**20))
    logs = root / row["logs"]
    logs.mkdir()
    for phase, count in (("readiness", 1), ("warmup", 1024), ("measurement", 65536)):
        _, row[phase] = raw_fixture(logs / f"{phase}.json", phase, count)
    row["measurement"].update(server_cpu_window=dict(seconds=2.0, delta_ticks=100, ticks_per_second=100),
                              server_context_switches=dict(before=run.observed(1), after=run.observed(17)),
                              client_cpu=dict(seconds=1.0),
                              tcp=dict(before=row["listener"]["tcp_before"], after=row["listener"]["tcp_after"]))
    return row


class ProfileTests(unittest.TestCase):
    def test_fixed_research_pair_only_accepts_the_reviewed_exact_historical_commits(self):
        pair = dict(base="e0b6516add9370b86b97f6d9119b1e9b65da0b25", head="7228cd9663c45c91b331385d0a020e9fa07fdcc2")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "research-pair.json"
            content = (json.dumps(pair, indent=2) + "\n").encode()
            path.write_bytes(content)
            digest = hashlib.sha256(content).hexdigest()
            self.assertEqual(tcp.read_research_pair(path), (pair, digest))
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                self.assertEqual(tcp.main(["fixed-pair", "--manifest", str(path)]), 0)
            self.assertEqual(stdout.getvalue().splitlines(),
                             [f"BASE={pair['base']}", f"CANDIDATE={pair['head']}",
                              "CONTROLLED_PAIR_SOURCE=fixed-research", f"CONTROLLED_PAIR_MANIFEST_SHA256={digest}"])
            for name, value in (
                    ("other full SHA", dict(pair, head="a" * 40)),
                    ("reversed", dict(base=pair["head"], head=pair["base"])),
                    ("same", dict(pair, head=pair["base"])),
                    ("short", dict(pair, head=pair["head"][:8])),
                    ("uppercase", dict(pair, head=pair["head"].upper())),
                    ("nonstring", dict(pair, head=True)),
                    ("inject", dict(pair, head=pair["head"] + "\nINJECTED=value")),
                    ("extra key", dict(pair, profile="keep-alive")),
                    ("missing key", dict(base=pair["base"])),
                    ("wrong shape", [pair])):
                path.write_text(json.dumps(value))
                with self.subTest(name=name), self.assertRaises(ValueError):
                    tcp.read_research_pair(path)
            for raw in (b"{", b'{"base":"foo","base":"bar","head":"baz"}', content + b" " * 4097):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    tcp.read_research_pair(path)
            path.write_bytes(content)
            alias = root / "alias"
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                tcp.read_research_pair(alias)
            path.unlink()
            with self.assertRaises(ValueError):
                tcp.read_research_pair(path)

    def test_fixed_research_pair_identity_is_replayed_with_the_artifact(self):
        pair = dict(base="e0b6516add9370b86b97f6d9119b1e9b65da0b25", head="7228cd9663c45c91b331385d0a020e9fa07fdcc2")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            content = (json.dumps(pair) + "\n").encode()
            digest = hashlib.sha256(content).hexdigest()
            meta = dict(metadata(), revisions=pair, pair_source="fixed-research", pair_manifest_sha256=digest)
            tcp.check_metadata(meta)
            with self.assertRaises(ValueError):
                tcp.check_pair_evidence(meta, root)
            path = root / "research-pair.json"
            path.write_bytes(content)
            tcp.check_pair_evidence(meta, root)
            path.write_bytes(content + b" ")
            with self.assertRaisesRegex(ValueError, "retained manifest"):
                tcp.check_pair_evidence(meta, root)
            for bad in (dict(meta, revisions=dict(pair, head="a" * 40)),
                        dict(meta, pair_manifest_sha256=None),
                        dict(meta, pair_source="pull-request")):
                with self.assertRaises(ValueError):
                    tcp.check_metadata(bad)
            with self.assertRaisesRegex(ValueError, "unexpected retained research manifest"):
                tcp.check_pair_evidence(metadata(), root)
            path.unlink()
            tcp.check_pair_evidence(metadata(), root)

    def test_existing_default_remains_keep_alive(self):
        self.assertEqual((controlled.settings()["mode"], controlled.settings()["requests_per_connection"]),
                         ("keep-alive", 16))
        self.assertEqual((tcp.settings()["mode"], tcp.settings()["requests_per_connection"]), ("new-tcp", 1))
        self.assertEqual(tcp.settings()["cells"], controlled.settings()["cells"])
        self.assertEqual(tcp.settings()["repetitions"], 16)

    def test_real_sampler_uses_one_connection_per_request_in_every_phase(self):
        for clients, warmup in ((16, 64), (256, 4), (1024, 4)):
            with self.subTest(clients=clients), tempfile.TemporaryDirectory() as directory:
                seen = []

                def request(client, port, workload, count, per_client, batch, logs, phase, env, *args, **kwargs):
                    seen.append((phase, count, per_client, batch, args))
                    return dict(status="passed"), run.observed(1)

                root = Path(directory)
                binary = root / "binary"
                binary.touch()
                cal = calibration()
                observed = listener()
                with patch.object(run, "request_phase", request), patch.object(run, "await_port", return_value=12345), \
                        patch.object(run, "peak_rss", return_value=run.observed(8)), \
                        patch.object(run, "listener_context", return_value=observed) as identity, \
                        patch.object(run.resource, "getrlimit", return_value=(8192, 8192)), \
                        patch.object(run.resource, "prlimit", create=True, return_value=(8192, 8192)) as limits, \
                        patch.object(run.subprocess, "Popen") as process:
                    process.return_value.pid = 42
                    process.return_value.wait.return_value = 0
                    row = run.sample("base-1", "json", clients, "new-tcp", 1, {"base-1": binary, "client": binary},
                                     root, {}, tcp.options_of(False), cal)
                self.assertEqual((row["status"], row["shutdown"]), ("passed", "clean"))
                if clients == 1024:
                    limits.assert_called_once_with(42, run.resource.RLIMIT_NOFILE)
                    self.assertEqual(row["descriptor_budget"]["server_soft"], 8192)
                else:
                    limits.assert_not_called()
                self.assertEqual([phase[:4] for phase in seen],
                                 [("readiness", 1, 1, 1), ("warmup", clients, warmup, 1),
                                  ("measurement", clients, 65536 // clients, 1)])
                self.assertEqual(seen[-1][4][1]["sampling"], False)
                self.assertEqual(seen[-1][4][1]["requested_backlog"], 4096)
                self.assertTrue(seen[-1][4][1]["extended_tail"])
                self.assertIs(seen[-1][4][2], observed)
                identity.assert_called_once_with(42, 12345, cal)

    def test_actual_listener_identity_is_required(self):
        row = dict(listener=listener())
        row["measurement"] = dict(tcp=dict(before=row["listener"]["tcp_before"], after=row["listener"]["tcp_after"]))
        self.assertEqual(tcp.check_listener(row, calibration()), dict.fromkeys(tcp.TCP_COUNTERS, 3))
        for name, corrupt in (
                ("backlog", lambda r: r["listener"]["identity"]["value"].update(send_q=128)),
                ("inode", lambda r: r["listener"]["identity"]["value"].update(inode=0)),
                ("namespace", lambda r: r["listener"].update(server_netns=run.observed("net:[18]"))),
                ("polls", lambda r: r["listener"]["sampling"]["samples"].append(1)),
                ("cap", lambda r: r["listener"]["sysctls"].update({"net/core/somaxconn": run.observed(128)})),
                ("counter", lambda r: r["listener"]["tcp_after"].update(ListenDrops=run.observed(9)))):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bad = copy.deepcopy(row)
                corrupt(bad)
                tcp.check_listener(bad, calibration())
        for bad in (dict(calibration(), status="unavailable"), dict(calibration(), somaxconn=1024)):
            with self.assertRaises(ValueError):
                tcp.check_calibration(bad)
        bad = calibration()
        bad["probes"][1]["send_q"] = 64
        with self.assertRaises(ValueError):
            tcp.check_calibration(bad)

    def test_recorded_cpu_rss_and_time_ranges_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            row = sample_fixture(root)
            images = metadata()["binaries"]
            tcp.validate_resources(row, 4)

            def window(sample, **changes):
                sample["measurement"]["server_cpu_window"].update(changes)

            def client(sample, seconds):
                sample["measurement"]["client_cpu"]["seconds"] = seconds

            # This pair used to yield a positive ratio and reproduce the saved CPU % exactly.
            impossible = copy.deepcopy(row)
            window(impossible, delta_ticks=-100, ticks_per_second=-100)
            with self.assertRaisesRegex(ValueError, "CPU ticks or frequency"):
                tcp.validate_sample(impossible, root, calibration(), 4, images)

            for field in ("delta_ticks", "ticks_per_second"):
                for value in (0, -1, True, 100.0, math.nan, math.inf):
                    bad = copy.deepcopy(row)
                    window(bad, **{field: value})
                    with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                        tcp.validate_resources(bad, 4)

            for name, changes in (
                    ("duration", [dict(seconds=value) for value in
                                  (0, -1, True, math.nan, math.inf, 1.99, 8.01)]),
                    ("server usage", [dict(delta_ticks=10000), dict(delta_ticks=750)])):
                for change in changes:
                    bad = copy.deepcopy(row)
                    window(bad, **change)
                    with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                        tcp.validate_resources(bad, 4)
            for value in (0, -1, True, math.nan, math.inf, 8.01 + 1):
                bad = copy.deepcopy(row)
                client(bad, value)
                with self.subTest(client_seconds=value), self.assertRaises(ValueError):
                    tcp.validate_resources(bad, 4)

            for field, value in (("started_seconds", -1), ("started_seconds", False), ("finished_seconds", math.inf),
                                 ("finished_seconds", math.nan), ("finished_seconds", 1.99)):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    tcp.validate_resources(dict(row, **{field: value}), 4)

            for value in (0, -4096, True, 0.5, 1025, math.nan, math.inf, 2**64):
                with self.subTest(rss=value), self.assertRaises(ValueError):
                    tcp.validate_resources(dict(row, server_peak_rss_bytes=run.observed(value)), 4)
            with self.assertRaises(ValueError):
                tcp.validate_resources(dict(row, server_peak_rss_bytes=run.unavailable("missing VmHWM")), 4)
            for cpus in (0, -1, True, 4.0):
                with self.subTest(cpus=cpus), self.assertRaises(ValueError):
                    tcp.validate_resources(row, cpus)

            with self.assertRaisesRegex(ValueError, "saved server CPU percentage"):
                tcp.validate_resources(dict(row, server_cpu_percent=run.observed(49.0)), 4)
            # The CPU window includes the entire client subprocess, while the client times only the workload.
            valid = copy.deepcopy(row)
            window(valid, seconds=2.1, delta_ticks=740)
            client(valid, 1.0)
            valid["server_cpu_percent"] = run.observed(100 * 7.4 / 2.1)
            tcp.validate_resources(valid, 4)

    def test_only_complete_unpaced_raw_worker_results_are_accepted(self):
        raw = dict(elapsed_ns=10, latency_ns=[8, 2, 4, 1], connections=4, errors=[])
        self.assertEqual(tcp.checked_latencies(raw, 2, 2, 1), [8, 2, 4, 1])
        for key, value in (("fast_latency_ns", [1]), ("wait_latency_ns", []), ("blocked_ns", [0] * 4),
                           ("dial_ns", [1] * 4), ("workers", []), ("cpu_ns", 1), ("heartbeat_error", "late"),
                           ("elapsed_ns", 2**63), ("latency_ns", [8, 4, 2, 1])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                tcp.checked_latencies({**raw, key: value}, 2, 2, 1)
        # One client failed on its final request. This is possible client output,
        # but cannot appear in a successful controlled measurement.
        with self.assertRaisesRegex(ValueError, "incomplete controlled phase"):
            tcp.checked_latencies(dict(raw, errors=["request failed"], latency_ns=[8, 2, 4]), 2, 2, 1)

    def test_raw_validation_recomputes_phase_counts_and_tail_values(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            row = sample_fixture(root)
            images = metadata()["binaries"]
            tcp.validate_sample(row, root, calibration(), 4, images)
            self.assertEqual(row["metrics"]["p99.9_ms"], 10.0)
            self.assertEqual(row["metrics"]["server_peak_rss_mib"], 4.0)
            self.assertAlmostEqual(row["metrics"]["server_cpu_us_per_request"], 1e6 / 65536)
            self.assertEqual(row["tcp_delta"], dict.fromkeys(tcp.TCP_COUNTERS, 3))
            self.assertEqual(row["measurement"]["requests_ge_100ms"], 2)
            self.assertEqual(row["measurement"]["requests_ge_1s"], 1)
            path = root / row["logs"] / "measurement.json"
            original = json.loads(path.read_text())
            self.assertEqual(row["raw_evidence"]["measurement"]["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            for key, value in (("connections", 65535), ("elapsed_ns", 0), ("errors", ["response body"]),
                               ("latency_ns", [1]), ("latency_ns", [True] * 65536),
                               ("latency_ns", [2_000_000_001] + original["latency_ns"][1:]),
                               ("latency_ns", [10_000_000] * 65536)):
                with self.subTest(key=key), self.assertRaises(ValueError):
                    path.write_text(json.dumps(dict(original, **{key: value})))
                    tcp.validate_sample(copy.deepcopy(row), root, calibration(), 4, images)
            path.write_text(json.dumps(original))
            with self.assertRaisesRegex(ValueError, "sequential phase times"):
                tcp.validate_sample(dict(row, finished_seconds=5.0), root, calibration(), 4, images)
            self.assertIn("latency_sha256", row["raw_evidence"]["warmup"])
            with self.assertRaisesRegex(ValueError, "duplicate JSON"):
                tcp.exact_json(b'{"elapsed_ns": 1, "elapsed_ns": 2}')
            for raw in (b'{"elapsed_ns": NaN}', b'{"elapsed_ns": 1e309}', b'{"elapsed_ns": -1e309}'):
                with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "nonfinite"):
                    tcp.exact_json(raw)
            self.assertEqual(tcp.exact_json(b'{"elapsed_ns": 1e300}')["elapsed_ns"], 1e300)
            for key, value in (("connections", 65535), ("requests_ge_100ms", 0), ("requests_ge_1s", 0),
                               ("successes", 65535), ("latency_ms", dict(row["measurement"]["latency_ms"], **{"p99.9": 1.0}))):
                bad = copy.deepcopy(row)
                bad["measurement"][key] = value
                with self.subTest(key=key), self.assertRaises(ValueError):
                    tcp.validate_sample(bad, root, calibration(), 4, images)
            bad = copy.deepcopy(row)
            bad["warmup"]["connections"] = 64
            with self.assertRaises(ValueError):
                tcp.validate_sample(bad, root, calibration(), 4, images)
            bad = dict(row, executable_bytes=9)
            with self.assertRaises(ValueError):
                tcp.validate_sample(bad, root, calibration(), 4, images)
            # Old summary artifacts and an omitted raw file cannot be accepted by replay.
            old = dict(matrix="controlled", schema_version=1, settings=controlled.settings())
            with self.assertRaisesRegex(ValueError, "not a controlled new-TCP report"):
                tcp.recompute(old, root)
            path.unlink()
            with self.assertRaisesRegex(ValueError, "raw phase must be an ordinary file"):
                tcp.validate_sample(row, root, calibration(), 4, images)
            alias_target = root / "external-phase.json"
            alias_target.write_text(json.dumps(original))
            path.symlink_to(alias_target)
            with self.assertRaisesRegex(ValueError, "raw phase must be an ordinary file"):
                tcp.validate_sample(row, root, calibration(), 4, images)


def synthetic_phase_bytes(row, phase):
    # The replay fixture mocks full-workload sample validation, but uses real
    # compact raw file bytes for every scheduled phase and authenticates them
    # against the original ZIP. The separate raw fixture tests actual counts,
    # latency arrays and resource validation with the real validator.
    identity = hashlib.sha256(f"{row['logs']}/{phase}".encode()).digest()
    latency = 1 + int.from_bytes(identity[:6], "big")
    return json.dumps(dict(elapsed_ns=latency + 1, latency_ns=[latency], connections=1, errors=[])).encode()


def scheduled_rows():
    rows = []
    for index, (arm, workload, clients, repetition, lead) in enumerate(controlled.schedule()):
        ratio = 1.2 if arm.startswith("head") else 1.0
        # Excluded lead-ins deliberately contain extreme values.
        if lead:
            ratio = 100.0
        metrics = dict.fromkeys(tcp.METRICS, ratio)
        metrics.update(server_cpu_share=0.4, client_cpu_share=0.5)
        rows.append(dict(framework=arm, workload=workload, clients=clients, repetition=repetition, lead_in=lead,
                         logs=tcp.scheduled_log(arm, workload, clients, repetition, lead),
                         started_seconds=index * 2, finished_seconds=index * 2 + 1,
                         listener=dict(sysctls=policy()), metrics=metrics,
                         measurement=dict(requests_ge_100ms=3 if not lead else 999, requests_ge_1s=1 if not lead else 999),
                         raw_evidence=dict(readiness={}, measurement=dict(latency_sha256=f"{index:064x}"),
                                           warmup=dict(latency_sha256=f"{1000 + index:064x}")),
                         tcp_delta=dict.fromkeys(tcp.TCP_COUNTERS, 2)))
        if clients == 1024:
            rows[-1]["descriptor_budget"] = dict(minimum=8192, driver_soft=10240, server_soft=8192)
        for phase in tcp.phases(clients):
            rows[-1]["raw_evidence"][phase]["sha256"] = hashlib.sha256(synthetic_phase_bytes(rows[-1], phase)).hexdigest()
    return rows


class ReplayTests(unittest.TestCase):
    def test_canonical_schedule_tail_counts_and_contrasts(self):
        rows = scheduled_rows()
        coverage, result = tcp.complete(rows)
        self.assertEqual(len(rows), 400)
        self.assertEqual(sum(row["lead_in"] for row in rows), 16)
        self.assertEqual(len(result["repetitions"]), 96)
        self.assertEqual(coverage, controlled.check_order(rows))
        for cell in result["cells"]:
            self.assertEqual(cell["requests_ge_100ms"], dict(base=96, head=96))
            self.assertEqual(cell["requests_ge_1s"], dict(base=32, head=32))
            self.assertEqual(cell["tcp_delta"]["head"], dict.fromkeys(tcp.TCP_COUNTERS, 64))
            self.assertEqual(cell["client_capacity_warning"], dict(base=32, head=32))
        for metric in tcp.METRICS:
            for name in ("base_copies", "head_copies"):
                self.assertAlmostEqual(result["overall"][metric][name]["percent"], 0)
            self.assertAlmostEqual(result["overall"][metric]["head_base"]["percent"], 20.0)
        identical = scheduled_rows()
        for row in identical:
            row["metrics"].update(dict.fromkeys(tcp.METRICS, 1.0))
        _, control = tcp.complete(identical)
        for metric in tcp.METRICS:
            for name in controlled.CONTRASTS:
                self.assertAlmostEqual(control["overall"][metric][name]["percent"], 0)
        meta = metadata()
        meta["identical_builds"] = True
        self.assertIn("Every comparison below is an A/A control", tcp.summary(
            dict(status="passed", metadata=meta, comparison=control)))

    def test_exact_direction_counts_do_not_treat_geometric_ties_as_higher(self):
        rows = scheduled_rows()
        for row in rows:
            ratio = {"base-1": 4.0, "base-2": 4.0, "head-1": 2.0, "head-2": 8.0}[row["framework"]]
            row["metrics"].update(dict.fromkeys(tcp.METRICS, ratio))
        _, result = tcp.complete(rows)
        for metric in tcp.METRICS:
            for cell in result["cells"]:
                self.assertEqual(cell["changes"][metric]["head_base"]["higher"], 0)
                self.assertEqual(cell["changes"][metric]["head_copies"]["higher"], 16)
            self.assertEqual(result["overall"][metric]["head_base"]["higher"], 0)
        changed = copy.deepcopy(result)
        changed["overall"]["p99_ms"]["head_base"]["higher"] = 16
        self.assertFalse(tcp.agrees(changed, result))
        changed["overall"]["p99_ms"]["head_base"]["higher"] = False
        self.assertFalse(tcp.agrees(changed, result))

    def test_incomplete_copied_reordered_or_overlapping_runs_fail(self):
        for name, corrupt in (
                ("omit", lambda rows: rows.pop()),
                ("overlap", lambda rows: rows[1].update(started_seconds=0.5)),
                ("order", lambda rows: rows.reverse()),
                ("wrong arm", lambda rows: rows[1].update(framework="head-2")),
                ("copied", lambda rows: rows[30].update(raw_evidence=rows[3]["raw_evidence"])),
                ("copied warmup", lambda rows: rows[30]["raw_evidence"].update(warmup=rows[3]["raw_evidence"]["warmup"])),
                ("changed sysctl", lambda rows: rows[100]["listener"]["sysctls"].update(
                    {"net/ipv4/tcp_syncookies": run.observed(0)}))):
            rows = scheduled_rows()
            corrupt(rows)
            with self.subTest(name=name), self.assertRaises(ValueError):
                tcp.complete(rows)

    def test_unprivileged_namespace_identity_must_match_validated_init(self):
        tcp.check_cgroup_namespace("cgroup:[4026531835]", "cgroup:[4026531835]")
        for expected, observed in ((None, "cgroup:[1]"), ("cgroup:[1]", None),
                                   ("cg:[1]", "cg:[1]"), ("cgroup:[0]", "cgroup:[0]"),
                                   ("cgroup:[01]", "cgroup:[01]"),
                                   ("cgroup:[1]\nOTHER=value", "cgroup:[1]"),
                                   ("cgroup:[1]", "cgroup:[2]")):
            with self.subTest(expected=expected, observed=observed), self.assertRaises(ValueError):
                tcp.check_cgroup_namespace(expected, observed)

    def test_descriptor_limits_match_the_driver_and_allow_unlimited(self):
        meta = metadata()
        tcp.check_descriptor_budget(dict(clients=256), meta)
        budget = dict(minimum=8192, driver_soft=10240, server_soft=8192)
        for limit in (8192, run.resource.RLIM_INFINITY, -1):
            host = dict(meta, open_file_limit=limit)
            tcp.check_metadata(host)
            tcp.check_descriptor_budget(dict(clients=1024, descriptor_budget=dict(
                budget, driver_soft=limit, server_soft=limit)), host)
        for value in (None, True, 8192.0, -2, 0, 8191):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "open file limit"):
                tcp.check_metadata(dict(meta, open_file_limit=value))
        for bad in (None, {}, dict(budget, minimum=4096), dict(budget, driver_soft=8192),
                    dict(budget, driver_soft=10240.0), dict(budget, server_soft=8191), dict(budget, server_soft=None)):
            with self.subTest(budget=bad), self.assertRaisesRegex(ValueError, "descriptor budget"):
                tcp.check_descriptor_budget(dict(clients=1024, descriptor_budget=bad), meta)

    def test_metadata_and_host_configuration_do_not_mix(self):
        meta = metadata()
        tcp.check_metadata(meta)
        for name, corrupt in (
                ("copy", lambda m: m["binaries"]["base-2"].update(sha256="f" * 64)),
                ("identity", lambda m: m.update(identical_builds=True)),
                ("optimizer", lambda m: m.update(fang_optimization="O0")),
                ("generator", lambda m: m.update(client_version="old")),
                ("generator CPU count", lambda m: m.update(client_cpu_count=3)),
                ("topology", lambda m: m["topology"].pop("1")),
                ("attempt", lambda m: m.update(run_attempt=None)),
                ("Rattle pin", lambda m: m.update(rattle_commit="d" * 40))):
            invalid = copy.deepcopy(meta)
            corrupt(invalid)
            with self.subTest(name=name), self.assertRaises(ValueError):
                tcp.check_metadata(invalid)
        same = copy.deepcopy(meta)
        same["binaries"].update({arm: dict(meta["binaries"]["base-1"]) for arm in ("head-1", "head-2")})
        same["identical_builds"] = True
        tcp.check_metadata(same)
        unequal_size = copy.deepcopy(meta)
        for arm in ("head-1", "head-2"):
            unequal_size["binaries"][arm]["sha256"] = meta["binaries"]["base-1"]["sha256"]
            unequal_size["binaries"][arm]["bytes"] = 9
        with self.assertRaisesRegex(ValueError, "same executable digest has different sizes"):
            tcp.check_metadata(unequal_size)
        unequal_size["identical_builds"] = True
        with self.assertRaisesRegex(ValueError, "same executable digest has different sizes"):
            tcp.check_metadata(unequal_size)

        for chain in (
                [],
                [dict(path="/", cpu_max="bad")],
                [dict(path="/", cpu_max="max 100000"), dict(path="/runner", cpu_max="399999 100000")],
                [dict(path="/", cpu_max="max 100000"), dict(path="/runner", cpu_max=None)],
                [dict(path="/", cpu_max="max 100000"), dict(path="/runner/job", cpu_max="max 100000")],
                [dict(path="/", cpu_max="max 100000"), dict(path="/runner", cpu_max="400000 100000"),
                 dict(path="/runner/job", cpu_max="300000 100000")]):
            with self.subTest(chain=chain), self.assertRaises(ValueError):
                tcp.check_metadata(dict(meta, cpu_quota_chain=chain))
        for quota in ("400000 100000", "500000 100000", "max 100000"):
            changed = copy.deepcopy(meta)
            changed["cpu_quota_chain"][-1]["cpu_max"] = quota
            tcp.check_metadata(changed)
        key = tcp.host_key(meta, "17 attempt 1", policy())
        self.assertEqual(key, tcp.host_key(meta, "18 attempt 1", policy()))
        for name, value in (("runner_image", "different"), ("uname", dict(release="different")),
                            ("root_cgroup_cpu_max", "200000 100000"), ("cpu_model", "other"),
                            ("run_id", None), ("open_file_limit", 2048),
                            ("harness", dict.fromkeys(tcp.HARNESS, "f" * 64))):
            self.assertNotEqual(key, tcp.host_key(dict(meta, **{name: value}), "18 attempt 1", policy()))
        self.assertNotEqual(tcp.host_key(meta, "1", dict(policy(), **{"net/ipv4/tcp_syncookies": run.observed(0)})), key)
        local = dict(meta, run_id=None, run_attempt=None)
        self.assertNotEqual(tcp.host_key(local, "local-a", policy()), tcp.host_key(local, "local-b", policy()))

    def test_saved_derived_values_and_cross_run_duplicate_copies_fail(self):
        rows = scheduled_rows()
        coverage, comparison = tcp.complete(rows)
        report = dict(matrix=tcp.MATRIX, schema_version=tcp.SCHEMA, settings=tcp.settings(), status="passed", reason=None,
                      metadata=metadata(), samples=rows, coverage=coverage, comparison=comparison)
        # Exercise all 400 scheduled records without manufacturing 25 million raw latencies. The raw fixture
        # above exercises the real validator; here only that validation is replaced with known results.
        derived = {r["logs"]: {key: copy.deepcopy(r[key]) for key in ("metrics", "raw_evidence", "tcp_delta")} for r in rows}

        def synthetic_validator(row, *_):
            row.update(copy.deepcopy(derived[row["logs"]]))

        def write_progress(value, root):
            progress = root / "progress.jsonl"
            progress.write_text("".join(json.dumps({key: entry for key, entry in row.items() if key != "order"}) + "\n"
                                        for row in value["samples"]))
            value["progress_sha256"] = hashlib.sha256(progress.read_bytes()).hexdigest()

        def fixture(value, root, artifact_id):
            root.mkdir()
            path = root / "controlled-results.json"
            write_progress(value, root)
            path.write_text(json.dumps(value))
            for name in tcp.EXTERNAL_FILES[2:-1]:
                (root / name).write_text(name + "\n")
            meta = value["metadata"]
            trees = dict(harness="1" * 40, base="2" * 40, head="3" * 40)
            lines = [f"run={meta['run_id']} attempt={meta['run_attempt']} workflow_sha={meta['harness_commit']} "
                     f"profile=new-tcp pair_source={meta['pair_source']}",
                     f"base={meta['revisions']['base']} head={meta['revisions']['head']} rattle={meta['rattle_commit']}",
                     f"pair_manifest_sha256={meta['pair_manifest_sha256'] or ''} image={meta['runner_image']}",
                     f"{meta['harness_commit']} {trees['harness']}",
                     f"{meta['revisions']['base']} {trees['base']}", f"{meta['revisions']['head']} {trees['head']}"]
            lines += [f"{digest}  benchmarks/{name}" for name, digest in meta["harness"].items()]
            for name, binary in ((meta["revisions"]["base"], meta["binaries"]["base-1"]),
                                 (meta["revisions"]["head"], meta["binaries"]["head-1"]), ("client", meta["binaries"]["client"])):
                lines += [f"{binary['sha256']}  /tmp/{name}", f"{binary['bytes']} /tmp/{name}"]
            lines += [meta["client_version"], meta["bazel_version"], json.dumps(
                {**{name: meta[name] for name in ("uname", "cpu_model", "cpu_affinity", "topology",
                                                  "cpu_quota_chain", "python_version", "open_file_limit")},
                 "cgroup": "0::/runner\n", "cgroup_mounts": ["1 2 3 / /sys/fs/cgroup rw - cgroup2 cgroup rw"],
                 "cgroup_ns": "cgroup:[1]", "init_cgroup_ns": "cgroup:[1]"})]
            (root / "host-identity.log").write_text("\n".join(lines) + "\n")
            raw_names = []
            for row in value["samples"]:
                for phase in tcp.phases(row["clients"]):
                    name = f"{row['logs']}/{phase}.json"
                    raw = synthetic_phase_bytes(row, phase)
                    self.assertEqual(hashlib.sha256(raw).hexdigest(), row["raw_evidence"][phase]["sha256"])
                    (root / row["logs"]).mkdir(exist_ok=True)
                    (root / name).write_bytes(raw)
                    raw_names.append(name)
            if meta["pair_source"] == "fixed-research":
                marker = (json.dumps(meta["revisions"]) + "\n").encode()
                self.assertEqual(hashlib.sha256(marker).hexdigest(), meta["pair_manifest_sha256"])
                (root / tcp.RESEARCH_ARTIFACT).write_bytes(marker)
                raw_names.append(tcp.RESEARCH_ARTIFACT)
            archive = root / "artifact.zip"
            with zipfile.ZipFile(archive, "w") as stream:
                for name in [*tcp.EXTERNAL_FILES, *raw_names]:
                    stream.write(root / name, name)
            expected = root / "expected.json"
            manifest = dict(artifact_id=artifact_id, artifact_sha256=tcp.file_digest(archive),
                            files={name: tcp.file_digest(root / name) for name in tcp.EXTERNAL_FILES},
                            metadata={name: value["metadata"][name] for name in tcp.EXTERNAL_METADATA}, revision_trees=trees)
            expected.write_text(json.dumps(manifest))
            return path, expected, archive, manifest

        with tempfile.TemporaryDirectory() as directory, patch.object(tcp, "validate_sample", synthetic_validator):
            root = Path(directory)
            path, expected, archive, manifest = fixture(report, root / "first", "81")
            self.assertEqual(tcp.recompute(report, path.parent), comparison)
            self.assertIn("Controlled new-TCP runs", tcp.combine([path], [expected], [archive]))
            for name, corrupt in (
                    ("driver limit", lambda r: r["samples"][0]["descriptor_budget"].update(driver_soft=8192)),
                    ("metrics", lambda r: r["samples"][17]["metrics"].update(p99_ms=10)),
                    ("order", lambda r: r["samples"][17]["order"].update(position=99)),
                    ("hash", lambda r: r["samples"][17]["raw_evidence"]["measurement"].update(latency_sha256="wrong")),
                    ("summary", lambda r: r["comparison"]["cells"][0]["requests_ge_100ms"].update(base=0)),
                    ("higher", lambda r: r["comparison"]["overall"]["p99_ms"]["head_base"].update(higher=0))):
                bad = copy.deepcopy(report)
                corrupt(bad)
                write_progress(bad, path.parent)
                with self.subTest(name=name), self.assertRaises(ValueError):
                    tcp.recompute(bad, path.parent)
            write_progress(report, path.parent)
            ledger = path.parent / "progress.jsonl"
            original = ledger.read_bytes()
            ledger.write_bytes(original + b"{}\n")
            with self.assertRaisesRegex(ValueError, "extra progress"):
                tcp.recompute(report, path.parent)
            ledger.write_bytes(original.replace(b'"repetition": 1', b'"repetition": 2', 1))
            with self.assertRaisesRegex(ValueError, "progress row differs"):
                tcp.recompute(report, path.parent)
            ledger.unlink()
            with self.assertRaisesRegex(ValueError, "missing progress"):
                tcp.recompute(report, path.parent)
            ledger.write_bytes(original)
            for name in ("run_id", "run_attempt", "revisions", "harness_commit", "harness", "binaries",
                         "runner_image", "cpu_quota_chain", "rattle_commit"):
                bad = copy.deepcopy(manifest)
                bad["metadata"][name] = None
                expected.write_text(json.dumps(bad))
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "expected hosted metadata"):
                    tcp.combine([path], [expected], [archive])
            bad = copy.deepcopy(manifest)
            bad["artifact_sha256"] = "0" * 64
            expected.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "original archive digest"):
                tcp.combine([path], [expected], [archive])
            bad = copy.deepcopy(manifest)
            bad["files"]["fang-build.log"] = "0" * 64
            expected.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "expected file digest"):
                tcp.combine([path], [expected], [archive])
            bad = copy.deepcopy(manifest)
            bad["revision_trees"]["base"] = "9" * 40
            expected.write_text(json.dumps(bad))
            with self.assertRaisesRegex(ValueError, "independent revision tree"):
                tcp.combine([path], [expected], [archive])
            expected.write_text(json.dumps(manifest))
            host = path.parent / "host-identity.log"
            host_copy = host.read_text()
            host.write_text(host_copy.replace("Processor A", "Other processor"))
            with self.assertRaisesRegex(ValueError, "independent host configuration"):
                tcp.check_host_log(report["metadata"], manifest["revision_trees"], host)
            host.write_text(host_copy.replace("workflow_sha=" + report["metadata"]["harness_commit"], "workflow_sha=" + "0" * 40))
            with self.assertRaisesRegex(ValueError, "independent run/source identity"):
                tcp.check_host_log(report["metadata"], manifest["revision_trees"], host)
            host.write_text(host_copy)
            phase = f"{report['samples'][0]['logs']}/warmup.json"
            pristine = archive.read_bytes()
            # Mutate the *archive* and update its supplied digest to exercise
            # independent phase presence, raw digest, and marker controls rather
            # than stopping at the outer ZIP digest. The final report is intact.
            for violation, message in (("missing", "missing or invalid archive phase identity"),
                                       ("changing", "archive phase digest differs"),
                                       ("extra", "archive contains unscheduled raw phase"),
                                       ("marker", "unexpected archive fixed research manifest")):
                archive.write_bytes(pristine)
                with zipfile.ZipFile(archive) as source:
                    entries = [(name, source.read(name)) for name in source.namelist()]
                with zipfile.ZipFile(archive, "w") as stream:
                    for name, raw in entries:
                        if name == phase and violation == "missing":
                            continue
                        stream.writestr(name, raw + b" " if name == phase and violation == "changing" else raw)
                    if violation == "extra":
                        stream.writestr("not-scheduled/warmup.json", b"{}")
                    if violation == "marker":
                        stream.writestr(tcp.RESEARCH_ARTIFACT, b"{}")
                modified = dict(manifest, artifact_sha256=tcp.file_digest(archive))
                expected.write_text(json.dumps(modified))
                with self.subTest(violation=violation), self.assertRaisesRegex(ValueError, message):
                    tcp.combine([path], [expected], [archive])
            archive.write_bytes(pristine)
            expected.write_text(json.dumps(manifest))
            fixed = copy.deepcopy(report)
            fixed["metadata"].update(revisions=dict(tcp.RESEARCH_PAIR), pair_source="fixed-research",
                                     pair_manifest_sha256=hashlib.sha256(
                                         (json.dumps(tcp.RESEARCH_PAIR) + "\n").encode()).hexdigest())
            fp, fe, fa, fm = fixture(fixed, root / "fixed", "84")
            self.assertIn("Controlled new-TCP runs", tcp.combine([fp], [fe], [fa]))
            with zipfile.ZipFile(fa) as source:
                entries = [(name, source.read(name)) for name in source.namelist()]
            with zipfile.ZipFile(fa, "w") as stream:
                for name, raw in entries:
                    if name != tcp.RESEARCH_ARTIFACT:
                        stream.writestr(name, raw)
            fe.write_text(json.dumps(dict(fm, artifact_sha256=tcp.file_digest(fa))))
            with self.assertRaisesRegex(ValueError, "archive fixed research manifest differs"):
                tcp.combine([fp], [fe], [fa])
            with self.assertRaisesRegex(ValueError, "one independent expected manifest"):
                tcp.combine([path], [], [archive])
            with self.assertRaisesRegex(ValueError, "duplicate artifact"):
                tcp.combine([path, path], [expected, expected], [archive, archive])
            duplicate = copy.deepcopy(report)
            dp, de, da, _ = fixture(duplicate, root / "duplicate", "82")
            with self.assertRaisesRegex(ValueError, "duplicate run"):
                tcp.combine([path, dp], [expected, de], [archive, da])
            second = copy.deepcopy(report)
            second["metadata"]["run_id"] = "18"
            sp, se, sa, _ = fixture(second, root / "second", "83")
            with self.assertRaisesRegex(ValueError, "copied warmup or measurement"):
                tcp.combine([path, sp], [expected, se], [archive, sa])
            with self.assertRaisesRegex(ValueError, "not a controlled new-TCP report"):
                tcp.recompute(dict(report, schema_version=1), path.parent)



if __name__ == "__main__":
    unittest.main()
