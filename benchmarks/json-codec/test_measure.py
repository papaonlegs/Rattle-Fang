import json
from pathlib import Path
import tempfile
import unittest

import check_verdict
import measure
import prepare_client


class ProfileTests(unittest.TestCase):
    def test_exact_payload_and_reference(self):
        for route in ("record", "string"):
            for size in (512, 8192, measure.MIB):
                for pattern in ("printable", "escaped"):
                    request, response, decoded = measure.payload(route, size, pattern)
                    self.assertEqual(len(request), size)
                    self.assertEqual(response, request)
                    value = json.loads(request)
                    if route == "record":
                        value = value["text"]
                    self.assertEqual(len(value.encode("utf-8")), decoded)
                    if pattern == "escaped":
                        self.assertIn("\x01", value)
                        self.assertIn('"', value)
                        self.assertIn("\\", value)
        request, response, decoded = measure.payload("nodes", measure.MIB, "indexed")
        self.assertEqual(len(request), measure.MIB)
        self.assertEqual(json.loads(request), [0] * 8191)
        self.assertEqual((response, decoded), (b"8191", 8191))

    def test_matrix_has_distinct_scopes_and_equal_pairs(self):
        seen = set()
        paired = large = 0
        for repetition, scope, cell, arms in measure.cells():
            route, size, pattern, clients, count = cell
            self.assertEqual(count % clients, 0)
            for arm in arms:
                key = repetition, scope, cell, arm
                self.assertNotIn(key, seen)
                seen.add(key)
            if scope == "paired-default":
                self.assertEqual(set(arms), {"base", "head"})
                self.assertIn(size, (512, 8192))
                paired += len(arms)
            else:
                self.assertEqual(arms, ("large-head",))
                self.assertEqual(size, measure.MIB)
                large += len(arms)
        self.assertEqual((paired, large), (288, 120))

    def test_accounting_rejects_missing_or_failed_work(self):
        raw = {"latency_ns": [1000, 2000, 3000, 4000], "errors": [], "elapsed_ns": 200000,
               "connections": 2, "cpu_ns": 100000}
        accounting, metrics = measure.validate_raw(raw, 0, 2, 4)
        self.assertEqual(accounting["successes"], 4)
        self.assertEqual(metrics["p99_ms"], 0.004)
        self.assertEqual(metrics["client_cpu_us_per_request"], 25)
        raw["latency_ns"] = [1000, 2000]
        raw["errors"] = ["bad body"]
        accounting, metrics = measure.validate_raw(raw, 1, 2, 4)
        self.assertEqual((accounting["errors"], accounting["unattempted"]), (1, 1))
        self.assertIsNone(metrics)
        raw["latency_ns"] = [1000, 2000, 3000, 4000]
        raw["errors"] = []
        raw["cpu_ns"] = 0
        accounting, metrics = measure.validate_raw(raw, 0, 2, 4)
        self.assertEqual(accounting["successes"], 4)
        self.assertIsNone(metrics)
        self.assertIn("metric_error", accounting)

    def test_shared_client_overlay_is_exact_anchor_only(self):
        source = (Path(__file__).resolve().parents[1] / "client" / "main.go").read_text()
        changed = prepare_client.materialize(source)
        self.assertIn("profileRequestBody", changed)
        self.assertIn('flag.String("profile-path"', changed)
        self.assertIn("func measure(", changed)
        with self.assertRaises(ValueError):
            prepare_client.materialize(changed)
        with self.assertRaises(ValueError):
            prepare_client.materialize(source.replace("const timeout = 8 * time.Second", "const timeout = 9 * time.Second"))

    def test_native_verdict_action_requires_checked_command(self):
        target = "json_default_server"
        graph = {
            "actions": [{"targetId": 1, "mnemonic": "RattleVerdict", "outputIds": [1],
                         "arguments": ["bin/rattle", "verdict", "@args"],
                         "paramFiles": [{"execPath": "args",
                                         "arguments": ["--output", "out/json_default_server.verdict",
                                                       "--checked-logic", "logic", "--logic-hashes", "hashes"]}]}],
            "targets": [{"id": 1, "label": "//:" + target}],
            "artifacts": [{"id": 1, "pathFragmentId": 2}],
            "pathFragments": [{"id": 1, "label": "out"},
                              {"id": 2, "label": target + ".verdict", "parentId": 1}],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "action.json"
            path.write_text(json.dumps(graph))
            check_verdict.check_verdict(path, target)
            graph["actions"][0]["paramFiles"][0]["arguments"] += ["--axiom", "unsafe"]
            path.write_text(json.dumps(graph))
            with self.assertRaises(AssertionError):
                check_verdict.check_verdict(path, target)
            graph["actions"][0]["paramFiles"][0]["arguments"] = ["--output", "out/json_default_server.verdict"]
            path.write_text(json.dumps(graph))
            with self.assertRaises(AssertionError):
                check_verdict.check_verdict(path, target)


if __name__ == "__main__":
    unittest.main()
