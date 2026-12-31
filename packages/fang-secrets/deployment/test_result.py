"""Transcript controls only. Never invoke Docker or the service manager."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("result", Path(__file__).with_name("result.py"))
result = importlib.util.module_from_spec(spec)
spec.loader.exec_module(result)
GOOD = b"PRESERVED StripOneLf Length\n"
NO = b"REFUSED Read\n"
DONE = b"COMPLETE\n"


class TestReport(unittest.TestCase):
    def test_owner_and_mode(self):
        meta = b"META probe 0 0 0400 1 regular ro\n"
        self.assertEqual(result.parse("service", meta + GOOD + NO + DONE)["result"], "preserved")
        acl = b"META probe 61000 0 0440 1 regular ro\n"
        self.assertEqual(result.parse("dynamic", acl + NO * 2 + DONE)["result"], "incompatible-policy")
        with self.assertRaises(ValueError):
            result.parse("dynamic", acl + GOOD + NO + DONE)

    def test_corrupt_compose(self):
        meta = b"META probe 1000 1000 0400 1 regular ro\nMETA exposed 1000 1000 0444 1 regular ro\n"
        raw = meta + GOOD + NO * 2 + DONE
        self.assertEqual(result.parse("compose", raw)["result"], "preserved")
        for damaged in (raw.replace(b" ro", b" rw"), raw.replace(b"0444", b"0400"),
                        raw.replace(b"Read", b"Read path"), raw.replace(b"1 regular", b"2 regular"),
                        raw.replace(GOOD, NO), raw.replace(NO, b"", 1), raw + b"extra\n"):
            with self.assertRaises(ValueError):
                result.parse("compose", damaged)


if __name__ == "__main__":
    unittest.main()
