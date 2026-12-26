"""Check how the runner reads h2spec's reports. Runs without h2spec and without Fang."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("h2spec_run", HERE / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
INVENTORY = json.loads((HERE / "cases.json").read_text())
GOAWAY = "generic/3.8/1"
# What h2spec 2.6.0 wrote for this case after a TCP reset.
RESET = ("Connection closed\nPING Frame (length:8, flags:0x01, stream_id:0, opaque_data:h2spec\0\0)\n"
         "Error: read tcp 127.0.0.1:42214->127.0.0.1:38903: read: connection reset by peer")


def report(errors=None, leave_out=None):
    """A strict report in h2spec's layout, with the given error texts by case."""
    errors, suites = errors or {}, {}
    for case in INVENTORY:
        if case["id"] != leave_out:
            suites.setdefault(case["suite"], []).append(case)
    text = '<?xml version="1.0" encoding="UTF-8"?>\n<testsuites>\n'
    for name, cases in suites.items():
        wrong = sum(case["id"] in errors for case in cases)
        text += (f'  <testsuite name={quoteattr(name)} package={quoteattr(name)} id={quoteattr(name)} '
                 f'tests="{len(cases)}" skipped="0" failures="0" errors="{wrong}">\n')
        for case in cases:
            text += f'    <testcase package={quoteattr(name)} classname={quoteattr(case["description"])} time="0.0001">'
            if case["id"] in errors:
                text += f'\n      <error>{errors[case["id"]]}</error>\n    '
            text += "</testcase>\n"
        text += "  </testsuite>\n"
    return (text + "</testsuites>\n").encode()


class Reports(unittest.TestCase):
    def read(self, data):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "strict.xml"
            path.write_bytes(data)
            try:
                return run.ledger(path, INVENTORY, "strict"), None
            except ET.ParseError as error:
                found = run.unreadable(path, INVENTORY, error)
                self.assertEqual(path.read_bytes(), data, "the report was changed")
                return None, found

    def test_a_readable_report_gives_every_case(self):
        records, _ = self.read(report({GOAWAY: "Timeout"}))
        self.assertEqual(len(records), 147)
        self.assertEqual([case["id"] for case in records if case["outcome"] != "passed"], [GOAWAY])

    def test_raw_zero_bytes_still_fail_and_the_case_is_named(self):
        records, found = self.read(report({GOAWAY: RESET}))
        self.assertIsNone(records)
        self.assertEqual([place["case"] for place in found], [GOAWAY])
        self.assertIn(r"h2spec\x00\x00)", found[0]["text"])
        self.assertIn("connection reset by peer", found[0]["text"])
        self.assertTrue(found[0]["text"].isascii() and found[0]["text"].isprintable())

    def test_every_unreadable_case_is_named_and_no_other(self):
        _, found = self.read(report({GOAWAY: RESET, "http2/7/1": "Timeout", "http2/7/2": "\x1b[31m"}))
        self.assertEqual([place["case"] for place in found], [GOAWAY, "http2/7/2"])

    def test_markup_in_the_text_is_traced_to_its_case(self):
        _, found = self.read(report({GOAWAY: "opaque_data:<\xff&", "http2/7/1": "Timeout"}))
        self.assertEqual([place["case"] for place in found], [GOAWAY])

    def test_a_cut_report_fails_without_naming_a_case(self):
        whole = report()
        _, found = self.read(whole[:len(whole) // 2])
        self.assertEqual([place["case"] for place in found], [None])

    def test_an_unknown_case_is_not_named(self):
        data = report({GOAWAY: RESET}).replace(b"Sends a GOAWAY frame\"", b"Sends something else\"")
        _, found = self.read(data)
        self.assertEqual([place["case"] for place in found], [None])

    def test_a_missing_case_still_fails(self):
        with self.assertRaisesRegex(ValueError, "missing cases"):
            self.read(report(leave_out=GOAWAY))


if __name__ == "__main__":
    unittest.main()
