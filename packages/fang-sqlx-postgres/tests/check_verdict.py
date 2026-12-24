"""Use the existing independently reviewed pure profile verdict checker.
Only exact target/theorem selection changes; fail closed on any axiom or fallback.
Hosted CI only; never used by the package at runtime.
"""
import importlib.util
from pathlib import Path
import sys

profile = Path(__file__).resolve().parents[2] / "fang-sqlx-profile/tests/check_verdict.py"
spec = importlib.util.spec_from_file_location("profile_verdict",profile)
if spec is None or spec.loader is None:
    raise SystemExit("missing exact profile verdict checker")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
checker.TARGETS = {
    "test": ("preflight_test_harness","fang_sqlx_postgres.tests.linked-theorem"),
    "fixture": ("preflight_fixture","fang_sqlx_postgres.typing"),
    "apply": ("apply_fixture","fang_sqlx_postgres.typing"),
}
if len(sys.argv)!=3 or sys.argv[1] not in checker.TARGETS:
    raise SystemExit("usage: check_verdict.py test|fixture|apply ACTION.json")
checker.check(sys.argv[1],Path(sys.argv[2]))
