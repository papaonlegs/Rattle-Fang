"""Finite hosted-only helper controls; full positive/negative graph is real aquery."""
import unittest

from check_verdict import (LEDGER_BLOCKS, LEDGER_HEADER, LEDGER_FOOTER, Graph, flag_value,
                           forbidden, indexed, ledger_headers, values)


class ExactSelectors(unittest.TestCase):
    def test_exact_value(self):
        self.assertEqual(flag_value(["rattle", "--output", "a"], "--output"), "a")
        for words in ([], ["--output"], ["--output", "--other"],
                      ["--output=a"], ["--output", "a", "--output", "b"],
                      ["--output", "a", "--output=b"]):
            with self.subTest(words=words), self.assertRaises(AssertionError):
                flag_value(words, "--output")

    def test_multiset_selectors(self):
        self.assertEqual(values(["--contracts", "a", "--contracts", "b"], "--contracts"), ["a", "b"])
        for words in (["--contracts"], ["--contracts", "--other"], ["--contracts=a"]):
            with self.subTest(words=words), self.assertRaises(AssertionError):
                values(words, "--contracts")
        for flag in ("--unproved", "--unproved-module", "--if-io-tests", "--sliced"):
            self.assertTrue(forbidden([flag], [flag]))
            self.assertTrue(forbidden([flag + "=x"], [flag]))
            self.assertFalse(forbidden([flag + "-different"], [flag]))

    def test_duplicate_identity(self):
        self.assertEqual(indexed([{"id": "1"}, {"id": 2}]), {1: {"id": "1"}, 2: {"id": 2}})
        with self.assertRaises(AssertionError):
            indexed([{"id": "1"}, {"id": 1}])


class ParameterFiles(unittest.TestCase):
    def test_actual_expansion_rules(self):
        graph = Graph({"actions": [], "targets": [], "pathFragments": [], "artifacts": [], "depSetOfFiles": []})
        action = {"arguments": ["rattle", "@one"], "paramFiles": [
            {"execPath": "one", "arguments": ["theorem", "@two"]},
            {"execPath": "two", "arguments": ["--output", "a"]}]}
        self.assertEqual(graph.command(action), ["rattle", "theorem", "--output", "a"])
        for files in ([], [{"execPath": "one", "arguments": ["@one"]}],
                      [{"execPath": "one", "arguments": ["@two"]},
                       {"execPath": "two", "arguments": ["@one"]}],
                      [{"execPath": "one", "arguments": []},
                       {"execPath": "one", "arguments": []}]):
            with self.subTest(files=files), self.assertRaises(AssertionError):
                graph.command({"arguments": ["rattle", "@one"], "paramFiles": files})


class LedgerShape(unittest.TestCase):
    def test_exact_pinned_historical_file_shape(self):
        # A reordered exact block set is an equivalent ledger. It is
        # only a parser unit fixture; the hosted graph must emit its own.
        good = "\n".join([LEDGER_HEADER] + [line for block in LEDGER_BLOCKS for line in block] + LEDGER_FOOTER)
        reordered = "\n".join([LEDGER_HEADER] + [line for block in reversed(LEDGER_BLOCKS) for line in block] + LEDGER_FOOTER)
        headers = ledger_headers(good)
        self.assertEqual(len(headers), 10)
        self.assertEqual(ledger_headers(reordered), headers)
        bad = (good.replace(headers[0], "", 1), good + "\n" + headers[0],
               good.replace(headers[0], " " + headers[0], 1),
               good + "\naxiom decoy::foo, of the symbol `foo`\n",
               good.replace(LEDGER_HEADER, "note: " + LEDGER_HEADER, 1),
               good.replace(LEDGER_HEADER, "", 1),
               good.replace(LEDGER_FOOTER[0], "", 1),
               good.replace(LEDGER_FOOTER[1], "", 1),
               good.replace(LEDGER_BLOCKS[0][1], "    // Its type is `fn()`.", 1),
               good.replace(LEDGER_BLOCKS[0][2], "    pub safe fn fang_tls_open();", 1),
               good + "\nforeign declaration outside the grammar",
               good.replace(LEDGER_BLOCKS[0][2], LEDGER_BLOCKS[1][2], 1))
        for ledger in bad:
            with self.subTest(ledger=ledger), self.assertRaises(AssertionError):
                ledger_headers(ledger)


if __name__ == "__main__":
    unittest.main()
