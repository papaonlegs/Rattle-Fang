"""Finite tests of the exact native verdict graph checker."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("check_meter_verdict", Path(__file__).with_name("check_meter_verdict.py"))
assert SPEC and SPEC.loader
verdict = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verdict)


def graph_for(target):
    theorem, library_owner, library_step = verdict.TARGETS[target]
    artifacts = [target + ".verdict", theorem, target + ".theorem",
                 target + ".verdict.axioms", "other"]
    directory = "bazel-out/k8-fastbuild/bin/"
    # Model both directly declared and nested input artifacts, and the actual
    # producer actions returned by the dependency aquery.
    return {
        "targets": [{"id": 1, "label": "//:" + target},
                    {"id": 2, "label": library_owner}],
        "pathFragments": [
            {"id": 1, "label": "bazel-out"},
            {"id": 2, "label": "k8-fastbuild", "parentId": 1},
            {"id": 3, "label": "bin", "parentId": 2},
        ] + [
            {"id": index + 4, "label": artifact, "parentId": 3}
            for index, artifact in enumerate(artifacts)
        ],
        "artifacts": [{"id": index + 1, "pathFragmentId": index + 4} for index in range(len(artifacts))],
        "depSetOfFiles": [{"id": 1, "directArtifactIds": [2], "transitiveDepSetIds": [2]},
                          {"id": 2, "directArtifactIds": [3]}],
        "actions": [{
            "targetId": 1, "mnemonic": "RattleVerdict", "outputIds": [1], "inputDepSetIds": [1],
            "arguments": [directory + "rattle", "verdict", "@verdict.params"],
            "paramFiles": [{"execPath": "verdict.params",
                            "arguments": ["--output", directory + artifacts[0], "--checked-logic", "logic",
                                          "--logic-hashes", "hashes", "--no-fallback",
                                          directory + theorem, directory + target + ".theorem"]}],
        }, {
            "targetId": 2, "mnemonic": library_step, "outputIds": [2],
        }, {
            "targetId": 1, "mnemonic": "RattleTheorem", "outputIds": [3],
        }],
    }


class MeterVerdictTests(unittest.TestCase):
    def check_graph(self, target, graph):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "action.json"
            path.write_text(json.dumps(graph), encoding="utf-8")
            verdict.check(target, path)

    def test_exact_native_verdict_inputs_and_commands(self):
        for target in verdict.TARGETS:
            graph = graph_for(target)
            with self.subTest(target=target):
                self.check_graph(target, graph)
            for flag in ("--fallback", "--fallback=true", "--axiom", "--axiom=unchecked", "--no-fallback"):
                wrong = copy.deepcopy(graph)
                wrong["actions"][0]["paramFiles"][0]["arguments"].append(flag)
                with self.subTest(target=target, flag=flag), self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["actions"][0]["paramFiles"][0]["arguments"].remove("--no-fallback")
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["actions"][0]["outputIds"].append(4)
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["targets"][0]["label"] = "//:wrong"
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["actions"][0]["paramFiles"][0]["arguments"][-2] = "detached/" + verdict.TARGETS[target][0]
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["depSetOfFiles"][1]["directArtifactIds"] = []
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)

    def test_full_graph_with_incidental_actions_and_same_owner_other_output(self):
        for target in verdict.TARGETS:
            graph = graph_for(target)
            graph["targets"].append({"id": 3, "label": "//:meter_test"})
            graph["pathFragments"][7]["label"] = "meter_test.sh"
            unrelated = {"targetId": 3, "mnemonic": "FileWrite", "outputIds": [5]}
            graph["actions"].insert(0, unrelated)
            # The observed hosted test graph has an ordinary theorem from the
            # same target/mnemonic as its required linked theorem.
            graph["pathFragments"].append({"id": 9, "label": "unlinked.theorem", "parentId": 3})
            graph["artifacts"].append({"id": 6, "pathFragmentId": 9})
            other_theorem = {"targetId": 2, "mnemonic": verdict.TARGETS[target][2], "outputIds": [6]}
            graph["actions"].append(other_theorem)
            with self.subTest(target=target):
                self.check_graph(target, graph)

            for identifier in (1, 2, 3, 4):
                # The full graph must not hide a competing verdict/theorem
                # producer, or any separate declaration of the axiom ledger.
                wrong = copy.deepcopy(graph)
                wrong["actions"][0]["outputIds"].append(identifier)
                with self.subTest(target=target, competing=identifier), self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            wrong["actions"][2]["targetId"] = 3
            wrong["actions"][2]["mnemonic"] = "FileWrite"
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            del wrong["actions"][2]
            # An unrelated theorem with the expected owner and mnemonic
            # cannot substitute for the missing linked proof output.
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)
            wrong = copy.deepcopy(graph)
            # A different artifact ID with the same output path is also a
            # competing claim even when the real producer is still present.
            wrong["artifacts"].append({"id": 7, "pathFragmentId": 5})
            wrong["actions"][0]["outputIds"].append(7)
            with self.assertRaises(AssertionError):
                self.check_graph(target, wrong)

    def test_exact_theorem_producers_and_paths(self):
        for target in verdict.TARGETS:
            graph = graph_for(target)
            for producer in (1, 2):
                wrong = copy.deepcopy(graph)
                wrong["actions"][producer]["targetId"] = 1 if producer == 1 else 2
                with self.subTest(target=target, producer=producer), self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
                wrong = copy.deepcopy(graph)
                wrong["actions"][producer]["mnemonic"] = "RattleBodies"
                with self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
                wrong = copy.deepcopy(graph)
                wrong["actions"][producer]["outputIds"] = [5]
                with self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
                # Change the path in the actual artifact AND the command,
                # retaining the basename, artifact ID, and producer owner.
                wrong = copy.deepcopy(graph)
                wrong["pathFragments"].append({"id": 9, "label": "detached", "parentId": 3})
                wrong["pathFragments"][producer + 3]["parentId"] = 9
                args = wrong["actions"][0]["paramFiles"][0]["arguments"]
                index = -2 if producer == 1 else -1
                args[index] = "bazel-out/k8-fastbuild/bin/detached/" + Path(args[index]).name
                with self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)
                # Same path and basename, but the declared input belongs to a
                # different artifact ID than the producer's actual output.
                wrong = copy.deepcopy(graph)
                wrong["artifacts"].append({"id": 6, "pathFragmentId": producer + 4})
                wrong["depSetOfFiles"][producer - 1]["directArtifactIds"] = [6]
                with self.assertRaises(AssertionError):
                    self.check_graph(target, wrong)


if __name__ == "__main__":
    unittest.main()
