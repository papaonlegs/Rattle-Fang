"""Deterministic compatibility/rotation/counter tests; no benchmark subprocesses."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("revision_compare", Path(__file__).with_name("revision_compare.py"))
assert SPEC and SPEC.loader
rev = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(rev)


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        self.masks = {"shared": {"server": [0, 1, 2, 3], "client": [0, 1, 2, 3]},
                      "split": {"server": [0, 1], "client": [2, 3]}}
        self.revisions = {"baseline": rev.BASELINE, "candidate": rev.CANDIDATE}
        self.meta = {"schema_version": rev.SCHEMA, "toolchain": rev.TOOLCHAIN,
                     "workload": copy.deepcopy(rev.WORKLOAD_SPEC), "units": copy.deepcopy(rev.UNITS),
                     "placements": self.masks, "revisions": self.revisions, "ticks_per_second": 100,
                     "binary_sha256": {arm: str(i) * 64 for i, arm in enumerate(rev.ARMS)}}
        self.rows = []
        for rep, place, position, arm in rev.schedule(self.masks):
            side, mode = arm.split("_")
            self.rows.append({"repetition": rep, "placement": place, "position_in_block": position,
                              "comparison_arm": arm, "revision": self.revisions[side],
                              "binary_sha256": self.meta["binary_sha256"][arm],
                              "cpu_sets": self.masks[place], "workload": rev.WORKLOAD,
                              "requests": rev.CLIENTS * rev.PER_CLIENT, "external_mode": None,
                              "arm": "baseline" if mode == "ordinary" else "core_instrumented",
                              "timeline": {"metadata": {"sample_rate": 16, "capacity": 16384}}
                              if mode == "isolated" else None,
                              "server_metrics": {"status": "measured", "cpu": {"status": "measured"},
                                                 "raw_cpu_ticks": {"ticks_per_second": 100,
                                                                   "user": 20, "system": 10,
                                                                   "snapshot_elapsed_ns": 10**9}}})

    def test_exact_sha_and_input_mismatch(self):
        rev.require_shas(rev.BASELINE, rev.CANDIDATE)
        for invalid in ("master", rev.BASELINE[:12], "../other", "x" * 40, rev.BASELINE):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rev.require_shas(rev.BASELINE, invalid)
        rev.require_common({"tool": "same"}, {"tool": "same"})
        for key in rev.COMMON_PATHS:
            with self.subTest(key=key), self.assertRaises(ValueError):
                rev.require_common({key: "aa"}, {key: "bb"})

    def test_generated_accumulator_is_exact_input_and_legacy_revision_is_supported(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "ordinary"
            isolated = Path(temporary) / "isolated"
            canonical = "tools/fang-prof/src/accumulator.rt"
            generated = "src/profile_meter/accumulator.rt"
            meter = "src/profile_meter.rt"
            source.mkdir()
            (isolated / meter).parent.mkdir(parents=True)
            (isolated / meter).write_bytes(b"old meter")
            # Existing source manifests keep their exact previous path inventory.
            self.assertEqual(rev.isolated_input_paths(source, isolated, []), [meter])
            self.assertEqual(rev.input_digest(isolated, [meter]),
                             rev.input_digest(isolated, rev.isolated_input_paths(source, isolated, [])))

            (source / canonical).parent.mkdir(parents=True)
            (source / canonical).write_bytes(b"exact accumulator")
            (isolated / canonical).parent.mkdir(parents=True)
            (isolated / canonical).write_bytes(b"exact accumulator")
            paths = [canonical]
            with self.assertRaises(ValueError):
                rev.isolated_input_paths(source, isolated, paths)
            (isolated / generated).parent.mkdir()
            (isolated / generated).write_bytes(b"exact accumulator")
            all_inputs = rev.isolated_input_paths(source, isolated, paths)
            self.assertEqual(all_inputs, paths + [meter, generated])
            before = rev.input_digest(isolated, all_inputs)
            (isolated / generated).write_bytes(b"changed accumulator")
            self.assertNotEqual(before, rev.input_digest(isolated, all_inputs))
            with self.assertRaisesRegex(ValueError, "differs from canonical"):
                rev.isolated_input_paths(source, isolated, paths)
            (isolated / generated).unlink()
            (isolated / generated).symlink_to(source / canonical)
            with self.assertRaisesRegex(ValueError, "regular native accumulator"):
                rev.isolated_input_paths(source, isolated, paths)
            (isolated / generated).unlink()
            (isolated / generated).write_bytes(b"exact accumulator")
            (isolated / generated).with_name("extra.rt").write_bytes(b"unexpected")
            with self.assertRaisesRegex(ValueError, "unexpected generated profiler module"):
                rev.isolated_input_paths(source, isolated, paths)
            with self.assertRaises(ValueError):
                rev.isolated_input_paths(source, isolated, [])

    def test_rotation_and_group_validation(self):
        self.assertEqual(len(rev.validate_rows(self.rows, self.masks, self.revisions, self.meta)), 32)
        for place in self.masks:
            for arm in rev.ARMS:
                positions = [position for _, p, position, a in rev.schedule(self.masks) if p == place and a == arm]
                self.assertEqual(sorted(positions), list(range(4)))
        for rows in (self.rows[:-1], [self.rows[0]] + self.rows, list(reversed(self.rows))):
            with self.assertRaises(ValueError):
                rev.validate_rows(rows, self.masks, self.revisions, self.meta)
        for field, value in (("revision", "wrong"), ("requests", 1), ("workload", "cpu"),
                             ("cpu_sets", {}), ("external_mode", "stat"), ("arm", "core_instrumented"),
                             ("binary_sha256", "wrong"), ("position_in_block", 3),
                             ("timeline", {"metadata": {"sample_rate": 16, "capacity": 16384}})):
            rows = copy.deepcopy(self.rows)
            rows[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                rev.validate_rows(rows, self.masks, self.revisions, self.meta)
        rows = copy.deepcopy(self.rows)
        next(r for r in rows if r["timeline"])["timeline"]["metadata"]["sample_rate"] = 1
        with self.assertRaises(ValueError):
            rev.validate_rows(rows, self.masks, self.revisions, self.meta)

    def test_required_process_snapshot_failure(self):
        for metrics in ({}, {"status": "measured"}, {"status": "measured", "cpu": {"status": "unavailable"}}):
            rows = copy.deepcopy(self.rows)
            rows[0]["server_metrics"] = metrics
            with self.assertRaisesRegex(ValueError, "required process endpoint/CPU snapshot unavailable"):
                rev.validate_rows(rows, self.masks, self.revisions, self.meta)

    def test_incompatible_metadata_and_timebase(self):
        for field, value in (("schema_version", 0), ("toolchain", "wrong"),
                             ("units", {}), ("workload", {}), ("placements", {}),
                             ("revisions", {}), ("ticks_per_second", 10)):
            meta = copy.deepcopy(self.meta)
            meta[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                rev.validate_rows(self.rows, self.masks, self.revisions, meta)

    def test_distinct_pairs_and_resolution(self):
        groups = rev.validate_rows(self.rows, self.masks, self.revisions, self.meta)
        observed = dict(zip(rev.ARMS, (100, 110, 125, 132), strict=True))
        def metrics(row):
            return {key: observed[row["comparison_arm"]] if key != "pss_bytes" else None for key in rev.UNITS}
        result = rev.comparison(groups, self.masks, metrics)["shared"]
        self.assertEqual(result["ordinary_revision_delta"]["rps"]["median_percent"], 10)
        self.assertEqual(result["baseline_instrumentation_overhead"]["rps"]["median_percent"], 25)
        self.assertEqual(result["candidate_instrumentation_overhead"]["rps"]["median_percent"], 20)
        self.assertEqual(result["candidate_instrumentation_overhead"]["pss_bytes"]["pairs"], 0)
        old, new = self.rows[0], copy.deepcopy(self.rows[1])
        new["server_metrics"]["raw_cpu_ticks"]["user"] = 0
        self.assertIsNone(rev.paired_metric("server_cpu_ns_per_request", old, new, metrics)["delta_percent"])
        new["server_metrics"]["raw_cpu_ticks"] = None
        self.assertIn("unavailable", rev.paired_metric("server_cpu_ns_per_request", old, new, metrics)["unavailable_reason"])
        self.assertIsNone(rev.paired_metric("rss_bytes", old, new, lambda _: {"rss_bytes": 0})["delta_percent"])
        with self.assertRaises(ValueError):
            rev.paired_metric("rss_bytes", old, new, lambda _: {"rss_bytes": -1})


if __name__ == "__main__":
    unittest.main()
