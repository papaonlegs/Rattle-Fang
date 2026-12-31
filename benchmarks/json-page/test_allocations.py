"""Synthetic GDB output only. No compiler, measured binary or debugger invocation."""
from contextlib import redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("page_allocations", Path(__file__).with_name("allocations.py"))
allocation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(allocation)


def observation(args, expected, counters):
    receipt = ("ALLOC " + " ".join(args[1:]) + "\n").encode("ascii")
    counts = ("COUNTS " + " ".join(map(str, counters)) + "\n").encode("ascii")
    return b"Program stopped.\n" + receipt + expected + b"\nInferior exited.\n" + counts


class AllocationTests(unittest.TestCase):
    def test_fixed_width_arguments_and_exact_page(self):
        plan = {allocation.arguments(kind, size, mode)
                for kind, size in allocation.page.CELLS for mode in allocation.ARMS}
        self.assertEqual(len(plan), 35)
        self.assertEqual({tuple(map(len, args)) for args in plan}, {(5, 1, 1, 3)})
        args = allocation.arguments("page-plain", 0, "nested")
        output = observation(args, b"[]", (2, 100, 1, 12, 3, 340))
        result = allocation.parse_result(args, b"[]", output)
        self.assertEqual(result["allocation_calls"], 6)
        self.assertEqual(result["requested_bytes"], 452)
        self.assertEqual(result["requests"], [2, 100, 1, 12, 3, 340])
        for bad in (output.replace(b"[]", b"{}"), output.replace(b"000", b"001"), output + output,
                    output.replace(b"ALLOC ", b""), output.replace(b"340", b""), output + b"COUNTS 1\n",
                    output.replace(b"340", b"-1"), output.replace(b"2 100", b"0 100")):
            with self.assertRaises(ValueError):
                allocation.parse_result(args, b"[]", bad)

    def test_rejects_failed_controls_and_unobserved_output(self):
        for mode, counts in (("copy", (1, 3, 0, 0, 0, 0)), ("copy", (0, 0, 1, 2, 0, 0)),
                             ("borrow", (1, 2, 0, 0, 0, 0)), ("fixed", (0, 0, 0, 0, 0, 0)),
                             ("nested", (1, 1, 0, 0, 0, 0))):
            args = allocation.arguments("page-plain", 0, mode)
            result = allocation.parse_result(args, b"[]", observation(args, b"[]", counts))
            with self.assertRaises(ValueError):
                allocation.validate(mode, result, 2)

    def test_rejects_missing_marker_receipt_and_register_drift(self):
        for output in (b"COUNTS 1 257 1 4096 1 513\n",
                       b"CALIBRATED\nCOUNTS 1 257 1 4096 1 512\n",
                       b"CALIBRATED\nCOUNTS 1 4096 1 257 1 513\n"):
            with (patch.object(allocation, "observe", return_value=output),
                  patch.object(allocation.page, "record"), self.assertRaises(ValueError)):
                allocation.calibrate(None, "before", 0)

    def test_jsonl_keeps_every_raw_reading_and_no_timing_fields(self):
        pages = {(allocation.PROFILES[kind], f"{size:03d}"): allocation.page.expected_page(kind, size)
                 for kind, size in allocation.page.CELLS}

        def synthetic(binary, args, deadline):
            if args == ("calibrate",):
                return b"CALIBRATED\nCOUNTS 1 257 1 4096 1 513\n"
            _, profile, code, size = args
            expected = pages[(profile, size)]
            counts = [0] * 6 if code == "r" else [1, len(expected), 0, 0, 0, 0]
            return observation(args, expected, counts)

        output = io.StringIO()
        with (patch.object(allocation, "BINARY", Path(__file__)),
              patch.object(allocation.page, "emit", return_value=b"VERIFIED\n"),
              patch.object(allocation, "identity", return_value={"binary_sha256": "0" * 64}),
              patch.object(allocation, "observe", side_effect=synthetic),
              patch.object(allocation.sys, "argv", ["allocations.py"]), redirect_stdout(output)):
            allocation.main()
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(rows[0]["type"], "allocation_manifest")
        self.assertEqual(rows[-1]["type"], "allocation_complete")
        self.assertEqual(rows[-1]["samples"], 35)
        raw = [row for row in rows if row["type"] == "allocation_raw"]
        self.assertEqual(len(raw), 35)
        self.assertEqual(len({tuple(row["arguments"]) for row in raw}), 35)
        phases = [row["phase"] for row in rows if row["type"] == "allocation_calibration"]
        self.assertEqual(phases, ["before", "after"])
        self.assertTrue(all("metrics" not in row and "latencies_ns" not in row for row in rows))


if __name__ == "__main__":
    unittest.main()
