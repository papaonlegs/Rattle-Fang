"""Finite hosted-only helper controls; full positive/negative graph is real aquery."""
import unittest

from check_verdict import (LEDGER_BLOCKS, LEDGER_HEADER, LEDGER_FOOTER, Graph, flag_value,
                           forbidden, indexed, ledger_headers, values,
                           GENRULE_ENV, MALLOC_ENV, require_environment, STD_CRATES,
                           STD_SOURCE_PATHS, STD_SOURCE_TREES, STD_NAMED,
                           require_pinned_named_inventory)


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


class MakerEnvironmentAndSources(unittest.TestCase):
    def test_exact_environment(self):
        for expected in ({}, GENRULE_ENV, MALLOC_ENV):
            values = [{"key": k, "value": v} for k, v in expected.items()]
            require_environment({"environmentVariables": values}, expected, "control")
            for bad in (values + [{"key": "TOKEN", "value": "synthetic-unsupported"}],
                        values + [{"key": "PATH", "value": "/decoy"}],
                        values + [{"key": "MALFORMED"}]):
                with self.assertRaises(AssertionError):
                    require_environment({"environmentVariables": bad}, expected, "control")
            if values:
                for bad in (values + values, [], [{"key": values[0]["key"], "value": "wrong"}]):
                    with self.assertRaises(AssertionError):
                        require_environment({"environmentVariables": bad}, expected, "control")

    def test_exact_std_source_inventory_shape(self):
        self.assertEqual(set(STD_SOURCE_PATHS), STD_CRATES)
        self.assertEqual(set(STD_SOURCE_TREES), STD_CRATES)
        self.assertEqual({name: len(paths) for name, paths in STD_SOURCE_PATHS.items()},
                         {"core": 394, "access": 1, "alloc": 40, "global": 1,
                          "heap": 28, "os": 8, "std": 336})
        for name, paths in STD_SOURCE_PATHS.items():
            self.assertIn("lib.rt", paths)
            self.assertEqual(len(set(paths)), len(paths))
            self.assertRegex(STD_SOURCE_TREES[name], r"^[0-9a-f]{40}$")
            self.assertTrue(all(path.endswith(".rt") and not path.startswith("/")
                                and ".." not in path.split("/") for path in paths))


    def test_exact_pinned_named_access(self):
        prefix = "external/rattle+/library/access/"
        names = ("Elastic.antt", "Empty.antt", "Exit.antt", "Generated.antt",
                 "Item.antt", "Lending.antt", "Lib.antt", "Shape.antt")
        valid = [name + "=" + prefix + "specs/" + name for name in names]
        self.assertEqual(require_pinned_named_inventory("access", "contracts", prefix, valid),
                         STD_NAMED["access"]["contracts"])
        self.assertEqual(require_pinned_named_inventory("access", "theorem", prefix, []),
                         STD_NAMED["access"]["theorem"])
        for bad in (valid[:-1], valid + valid[:1], ["decoy=" + valid[0].split("=", 1)[1]] + valid[1:],
                    [valid[0].replace("/specs/", "/proofs/")] + valid[1:],
                    valid[:1] + [valid[1].replace("Empty.antt", "Extra.antt")] + valid[2:]):
            with self.assertRaises(AssertionError):
                require_pinned_named_inventory("access", "contracts", prefix, bad)
        with self.assertRaises(AssertionError):
            require_pinned_named_inventory("access", "theorem", prefix,
                                           ["Lib.antt=" + prefix + "proofs/Lib.antt"])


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
