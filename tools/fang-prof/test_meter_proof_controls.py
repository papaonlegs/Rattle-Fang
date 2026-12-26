"""Deterministic tests of the proof-control log attribution, not proof evidence."""
import importlib.util
from pathlib import Path
from subprocess import CompletedProcess
import unittest

SPEC = importlib.util.spec_from_file_location("check_meter_proofs", Path(__file__).with_name("check_meter_proofs.py"))
assert SPEC and SPEC.loader
checks = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checks)

FOOTER = "ERROR: Build did NOT complete successfully\n"
THEOREM = "`accumulator-admit` has goals that its tactic doesn't prove"
MOVE = "this value may have been moved"
PROOF_DIAGNOSTIC = f"error: {THEOREM}\n  --> src/accumulator.rt:42:1\n"
MOVE_DIAGNOSTIC = f"error: {MOVE}\n  --> fixture.rt:123:25\n"


def action(progress, target, mnemonic, rule, diagnostic):
    return (f"ERROR: /tmp/BUILD.bazel:5:7: {progress} {target} failed: (Exit 1): "
            f"rattle failed: error executing {mnemonic} command (from {rule} rule target {target})\n"
            + diagnostic)


def theorem(target):
    return action("Checking the theorem of", target, "RattleTheorem", "_library", PROOF_DIAGNOSTIC)


def result(log, code=1):
    return CompletedProcess([], code, log + FOOTER)


class ProofControls(unittest.TestCase):
    def test_production_and_test_theorems_are_required(self):
        ordinary = theorem("//:fang_prof")
        test = theorem("//:fang_prof.tests")
        checks.require_theorem_rejection(result(ordinary + test), "admit")
        for log in (ordinary, test, test + test, PROOF_DIAGNOSTIC + ordinary + test,
                    ordinary + test + "ERROR: unrelated compilation failure\n",
                    ordinary + test.replace("RattleTheorem", "RattleBodies"),
                    ordinary + test.replace(PROOF_DIAGNOSTIC, "error: syntax failure\n")):
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                checks.require_theorem_rejection(result(log), "admit")
        with self.assertRaises(RuntimeError):
            checks.require_theorem_rejection(result(ordinary + test, code=0), "admit")

    def test_fixture_must_report_the_expected_move_from_actual_binary(self):
        fixture = action("Running the bodies step of", "//:profile_fixture",
                         "RattleBodies", "_binary", MOVE_DIAGNOSTIC)
        test = action("Checking the theorem of", "//:profile_fixture.tests",
                      "RattleTheorem", "_library", MOVE_DIAGNOSTIC)
        checks.require_reuse_rejection(result(fixture), 123)
        checks.require_reuse_rejection(result(fixture + test), 123)
        for log in (test, fixture + "ERROR: unrelated compilation failure\n",
                    fixture.replace("_binary", "_library"), fixture.replace(":123:", ":122:"),
                    fixture.replace("RattleBodies", "RattleObject"),
                    fixture + PROOF_DIAGNOSTIC, test + MOVE_DIAGNOSTIC):
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                checks.require_reuse_rejection(result(log), 123)

    def test_live_borrow_error_is_distinct_and_bound_to_fixture_action(self):
        borrowed = "error: this is moved while it is borrowed\n  --> fixture.rt:123:25\n"
        fixture = action("Running the bodies step of", "//:profile_fixture",
                         "RattleBodies", "_binary", borrowed)
        test = action("Checking the theorem of", "//:profile_fixture.tests",
                      "RattleTheorem", "_library", borrowed)
        checks.require_live_borrow_rejection(result(fixture + test), 123)
        for log in (test, fixture.replace(borrowed, MOVE_DIAGNOSTIC),
                    fixture.replace(":123:", ":122:"),
                    fixture + "ERROR: unrelated compilation failure\n"):
            with self.subTest(log=log), self.assertRaises(RuntimeError):
                checks.require_live_borrow_rejection(result(log), 123)


if __name__ == "__main__":
    unittest.main()
