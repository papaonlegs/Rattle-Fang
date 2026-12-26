"""Finite hosted tests for exact affected-module policy and safe routing."""

import os
import runpy
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path

HERE = Path(__file__).resolve().parent
POLICY = runpy.run_path(str(HERE / "ci-impact.py"))
LEGACY = runpy.run_path(str(HERE / "classify-ci-changes.py"))
LOADER = HERE / "run-ci-classifier.sh"
GATES = POLICY["GATES"]
ALL = set(GATES)


def selected(decision):
    return {name for name, run in decision["gates"].items() if run}


class ScopeTests(unittest.TestCase):
    def test_exact_owner_and_transitive_gate_matrix(self):
        for paths, want, safe in (
            (["docs/guide.md", "README.md"], set(), True),
            (["packages/fang-grpc/server/README.md"], set(), True),
            (["packages/fang-protobuf/src/lib.rt"], ALL, True),
            (["packages/fang-protobuf/proofs/Lib.antt"], ALL, True),
            (["packages/fang-protobuf/tests/schema.proto"], ALL, True),
            (["packages/fang-grpc/src/lib.rt"], {"grpc_wire", "grpc_server"}, True),
            (["packages/fang-grpc/example/main.rt"], {"grpc_wire"}, True),
            (["packages/fang-grpc/server/src/lib.rt"], {"grpc_server"}, True),
            (["tools/fang-protoc/example/sample.proto"], {"protoc"}, True),
            (["tools/fang-protoc/example/generated/fang_proto.rt"], {"protoc"}, True),
            (["packages/fang-grpc/server/src/lib.rt", "tools/fang-protoc/src/lib.rt"],
             {"grpc_server", "protoc"}, True),
            (["packages/fang-api-auth/src/policy.rt"], set(), True),
            (["packages/fang-uuid/proofs/Lib.antt"], set(), True),
            (["packages/fang-mysql/tests/fixture.py"], set(), True),
            (["packages/fang-crypto/src/lib.rt"], ALL, False),
            (["packages/fang-openssl-backend/provenance/source-pin.txt"], ALL, False),
            (["packages/fang-api-auth/ci/check_verdict.py"], ALL, False),
            (["packages/fang-uuid/tests/check_v7_proofs.py"], ALL, False),
            (["src/pool/identity.rt"], ALL, False),
            (["src/lib.rt"], ALL, False),
            (["proofs/Lib.antt"], ALL, False),
            (["specs/Lib.antt"], ALL, False),
            (["BUILD.bazel"], ALL, False),
            ([".bazelversion"], ALL, False),
            (["packages/fang-grpc/server/MODULE.bazel"], ALL, False),
            (["packages/fang-api-auth/BUILD.bazel"], ALL, False),
            (["packages/fang-tls-openssl/MODULE.bazel.lock"], ALL, False),
            ([".github/workflows/fang-uuid.yml"], ALL, False),
            (["scripts/ci-impact.py"], ALL, False),
            (["unexpected/path.rt"], ALL, False),
            (["packages/new-package/src/lib.rt"], ALL, False),
            (["packages/fang-grpc/server/opaque"], ALL, False),
            (["packages/fang-grpc/../src/lib.rt"], ALL, False),
            (["docs/weird\nname.md"], ALL, False),
            (["packages/fang-grpc/server/.gitattributes"], ALL, False),
        ):
            with self.subTest(paths=paths):
                decision = POLICY["classify"](paths)
                self.assertEqual(selected(decision), want)
                self.assertEqual(decision["root_safe"], safe)
                self.assertEqual(decision["full"], not safe)

    def test_every_reviewed_optional_root_has_an_owner(self):
        self.assertEqual(len(POLICY["OPTIONAL_ROOTS"]), 26)
        shared = {"packages/fang-openssl-backend", "packages/fang-openssl35",
                  "packages/fang-tls-openssl", "packages/fang-crypto"}
        for root in sorted(POLICY["OPTIONAL_ROOTS"]):
            decision = POLICY["classify"]([root + "/src/new.rt"])
            self.assertEqual(decision["root_safe"], root not in shared, root)
        self.assertEqual(set(POLICY["DEPENDENTS"]["protobuf"]),
                         {"grpc_example", "grpc_server", "protoc"})

    def test_required_legacy_root_guards_are_conservative(self):
        all_checks = dict.fromkeys(LEGACY["JOBS"], True)
        for path in ("src/pool.rt", "proofs/Lib.antt", ".bazelversion",
                     ".github/workflows/readiness-identity-proofs.yml",
                     "unknown/path.rt", "packages/fang-api-auth/src/policy.rt",
                     "tests/readiness_identity/check_proofs.py",
                     "tests/extra_budget/check_proofs.py", "tests/consumer/check-proxy.py"):
            self.assertEqual(LEGACY["classify"]([path]), all_checks)

    def test_router_preserves_callable_jobs_and_separate_concurrency(self):
        workflow_dir = HERE.parent / ".github/workflows"
        router = (workflow_dir / "affected-codec-gates.yml").read_text()
        names = {
            "protobuf": "fang-protobuf.yml",
            "grpc_wire": "fang-grpc.yml",
            "grpc_server": "fang-grpc-server.yml",
            "protoc": "fang-protoc.yml",
        }
        self.assertIn("  pull_request:\n", router)
        self.assertNotIn("    paths:", router.split("permissions:")[0])
        self.assertIn("  schedule:", router)
        self.assertIn("  workflow_dispatch:", router)
        self.assertIn('git --no-replace-objects show "$BASE_SHA:scripts/ci-impact.py"', router)
        for name in ("affected-codec-gates.yml", "exchange.yml", "rattle-baseline.yml", "benchmarks.yml"):
            guard = (workflow_dir / name).read_text()
            self.assertIn('BASE_REF:', guard)
            self.assertIn('BASE_REPO:', guard)
            self.assertIn('BASE_REPO_ID:', guard)
            before = guard.index('[[ "$BASE_REF" == master')
            extract = guard.index('git --no-replace-objects show "$BASE_SHA:scripts/')
            self.assertLess(before, extract)
            self.assertIn('"$BASE_REPO" == hvckfy/Rattle-Fang', guard[before:extract])
            self.assertIn('"$BASE_REPO_ID" == "${GITHUB_REPOSITORY_ID:-}"', guard[before:extract])
        self.assertIn("true:success|false:skipped", router)
        self.assertIn('test "$FIXTURES" = success', router)
        self.assertIn('test "$PLAN" = success', router)
        self.assertIn("  policy-fixtures:", router)
        self.assertIn("python3 -I scripts/test-ci-impact.py", router)
        self.assertNotIn("needs: policy-fixtures", router)
        self.assertIn('test "$POLICY" = codec-impact-v1', router)
        for gate, filename in names.items():
            source = (workflow_dir / filename).read_text()
            trigger = source.split("permissions:")[0]
            self.assertIn("  workflow_call:", trigger)
            self.assertIn("  workflow_dispatch:", trigger)
            self.assertIn("  push:", trigger)
            self.assertNotIn("  pull_request:", trigger)
            self.assertIn("group: " + filename.removesuffix(".yml") + "-", source)
            self.assertIn("uses: ./.github/workflows/" + filename, router)
            self.assertIn("needs.plan.outputs." + gate + " != 'false'", router)
            self.assertIn("needs." + gate + ".result", router)
        self.assertIn("needs: [policy-fixtures, plan, protobuf, grpc_wire, grpc_server, protoc]", router)


    def test_actual_router_aggregate_shell_rejects_missing_or_wrong_results(self):
        # Exercise the actual inline workflow gate, not a second
        # implementation. The candidate fixture has no routing authority,
        # no token and only fixed synthetic job-result values.
        source = (HERE.parent / ".github/workflows/affected-codec-gates.yml").read_text()
        block = source.split("  affected-codec-gates:\n", 1)[1]
        script = block.split("        run: |\n", 1)[1]
        lines = script.splitlines()
        self.assertTrue(all(not line or line.startswith("          ") for line in lines))
        shell = "\n".join(line[10:] for line in lines)
        with tempfile.TemporaryDirectory() as directory:
            summary = str(Path(directory) / "summary")
            base = {"PATH": "/usr/bin:/bin", "GITHUB_STEP_SUMMARY": summary,
                    "FIXTURES": "success", "PLAN": "success", "POLICY": "codec-impact-v1"}
            names = ("PROTOBUF", "GRPC_WIRE", "GRPC_SERVER", "PROTOC")
            for gate in names:
                base[gate + "_SELECTED"] = "true"
                base[gate + "_RESULT"] = "success"
            good = [base, {**base, **{gate + "_SELECTED": "false" for gate in names},
                           **{gate + "_RESULT": "skipped" for gate in names}},
                    {**base, "GRPC_WIRE_SELECTED": "false", "GRPC_WIRE_RESULT": "skipped"}]
            for env in good:
                with self.subTest(valid=env):
                    r = subprocess.run(["bash", "-c", shell], env=env, cwd=directory, capture_output=True)
                    self.assertEqual(r.returncode, 0)
            corrupt = [{"FIXTURES": "failure"}, {"FIXTURES": "skipped"}, {"PLAN": "failure"},
                       {"PLAN": "skipped"}, {"POLICY": ""}, {"POLICY": "unexpected"}]
            for gate in names:
                corrupt.extend(({gate + "_RESULT": "skipped"}, {gate + "_RESULT": "failure"},
                                {gate + "_RESULT": "cancelled"}, {gate + "_RESULT": ""},
                                {gate + "_SELECTED": "false"}, {gate + "_SELECTED": ""},
                                {gate + "_SELECTED": "unknown"}))
            for mutation in corrupt:
                with self.subTest(invalid=mutation):
                    r = subprocess.run(["bash", "-c", shell], env={**base, **mutation},
                                       cwd=directory, capture_output=True)
                    self.assertNotEqual(r.returncode, 0)


class GitTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(chdir(self.root))
        self.git("init", "-q")
        self.write(".bazelversion", "9.3.1\n")
        self.write("BUILD.bazel", "# root fixture\n")
        self.write("MODULE.bazel", 'module(name = "fang")\n')
        self.write("tests/consumer/MODULE.bazel", 'module(name = "consumer")\n')
        self.write("packages/fang-protobuf/BUILD.bazel", "# protobuf fixture\n")
        self.write("packages/fang-protobuf/src/lib.rt")
        self.write("packages/fang-grpc/src/lib.rt")
        self.write("packages/fang-grpc/server/src/lib.rt")
        self.write("packages/fang-grpc/example/main.rt")
        self.write("tools/fang-protoc/example/sample.proto")
        self.write("docs/guide.md")
        self.base = self.commit()
        self.expected = {path: pair for path, pair in POLICY["inventory"](self.base).items()
                         if POLICY["anchor_path"](path)}
        self.assertFalse(POLICY["plan"](self.base, self.base, self.expected)["full"])

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
            text=True,
        ).strip()

    def write(self, name, content="fixture\n"):
        p = Path(name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Fixture")
        return self.git("rev-parse", "HEAD")

    def reset(self):
        self.git("checkout", "-q", "--detach", self.base)

    def decision(self, head):
        return POLICY["plan"](self.base, head, self.expected)

    def test_real_tree_diff_add_delete_and_rename(self):
        self.write("packages/fang-grpc/server/src/added.rt")
        head = self.commit()
        self.assertEqual(selected(self.decision(head)), {"grpc_server"})
        self.reset()
        self.git("rm", "packages/fang-protobuf/src/lib.rt")
        head = self.commit()
        self.assertEqual(selected(self.decision(head)), ALL)
        self.assertTrue(self.decision(head)["root_safe"])
        self.reset()
        self.git("mv", "packages/fang-grpc/src/lib.rt", "packages/fang-grpc/example/moved.rt")
        head = self.commit()
        self.assertEqual(selected(self.decision(head)), {"grpc_wire", "grpc_server"})
        self.reset()
        self.git("mv", "packages/fang-grpc/src/lib.rt", "docs/moved.md")
        head = self.commit()
        self.assertEqual(selected(self.decision(head)), {"grpc_wire", "grpc_server"})
        self.reset()
        Path("src").mkdir(exist_ok=True)
        self.git("mv", "packages/fang-grpc/src/lib.rt", "src/moved.rt")
        self.assertTrue(self.decision(self.commit())["full"])

    def test_real_generated_schema_and_optional_profile(self):
        self.write("tools/fang-protoc/example/sample.proto", "new schema\n")
        decision = self.decision(self.commit())
        self.assertEqual(selected(decision), {"protoc"})
        self.assertTrue(decision["root_safe"])
        self.reset()
        self.write("packages/fang-api-auth/src/policy.rt")
        decision = self.decision(self.commit())
        self.assertEqual(selected(decision), set())
        self.assertTrue(decision["root_safe"])
        self.reset()
        self.write("packages/fang-grpc/server/new-generator.py")
        self.assertTrue(self.decision(self.commit())["full"])

    def test_anchor_drift_and_stale_base_refuse_narrowing(self):
        self.write("packages/fang-api-auth/src/policy.rt")
        head = self.commit()
        self.assertTrue(self.decision(head)["root_safe"])
        bad = dict(self.expected)
        del bad["BUILD.bazel"]
        self.assertTrue(POLICY["plan"](self.base, head, bad)["full"])
        self.reset()
        self.write("BUILD.bazel", "# changed declaration\n")
        changed = self.commit()
        self.assertTrue(self.decision(changed)["full"])
        self.assertTrue(POLICY["plan"](changed, head, self.expected)["full"])
        self.assertTrue(POLICY["plan"]("f" * 40, head, self.expected)["full"])
        self.assertTrue(POLICY["plan"]("HEAD", head, self.expected)["full"])

    def test_unrepresentable_file_modes_fail_closed(self):
        p = Path("packages/fang-grpc/server/src/lib.rt")
        p.chmod(0o755)
        self.assertTrue(self.decision(self.commit())["full"])
        self.reset()
        (p.parent / "alias.rt").symlink_to("lib.rt")
        self.assertTrue(self.decision(self.commit())["full"])
        self.reset()
        self.write("docs/unknown name.md")
        self.assertTrue(self.decision(self.commit())["full"])

    def test_legacy_exact_diff_rejects_nonregular_and_mode_change(self):
        # The existing root classifier uses the same raw diff for every
        # pair, not just for the optional module exception.
        ordinary_docs = Path("docs/guide.md")
        ordinary_docs.chmod(0o755)
        changed = self.commit()
        self.assertEqual(LEGACY["affected"](self.base, changed),
                         dict.fromkeys(LEGACY["JOBS"], True))
        self.reset()
        (ordinary_docs.parent / "alias.md").symlink_to("guide.md")
        changed = self.commit()
        self.assertEqual(LEGACY["affected"](self.base, changed),
                         dict.fromkeys(LEGACY["JOBS"], True))
        self.reset()
        self.write("docs/guide.md", "unrelated prose\\n")
        changed = self.commit()
        self.assertEqual(LEGACY["affected"](self.base, changed),
                         dict.fromkeys(LEGACY["JOBS"], False))

    def test_legacy_stale_base_even_on_docs_is_full(self):
        self.write("docs/guide.md", "candidate prose\\n")
        head = self.commit()
        self.reset()
        self.write("src/changed.rt")
        divergent = self.commit()
        event = {"action": "opened", "pull_request": {
            "number": 7,
            "base": {"sha": divergent, "ref": "master", "repo": {"id": 1, "full_name": "example/fang"}},
            "head": {"sha": head, "ref": "topic", "repo": {"id": 2}},
        }}
        self.assertEqual(LEGACY["decisions"](divergent, head, event, "example/fang", "exchange.yml"),
                         dict.fromkeys(LEGACY["JOBS"], True))

    def test_legacy_non_master_or_wrong_base_repo_never_narrows(self):
        self.write("docs/guide.md", "candidate prose\\n")
        head = self.commit()
        normal = {"action": "opened", "pull_request": {
            "number": 7,
            "base": {"sha": self.base, "ref": "master", "repo": {"id": 1, "full_name": "example/fang"}},
            "head": {"sha": head, "ref": "topic", "repo": {"id": 2}},
        }}
        self.assertEqual(LEGACY["decisions"](self.base, head, normal, "example/fang", "exchange.yml"),
                         dict.fromkeys(LEGACY["JOBS"], False))
        for ref, repo in (("unprotected", "example/fang"), ("master", "other/fang")):
            event = {"action": "opened", "pull_request": {**normal["pull_request"],
                     "base": {"sha": self.base, "ref": ref, "repo": {"id": 1, "full_name": repo}}}}
            self.assertEqual(LEGACY["decisions"](self.base, head, event, "example/fang", "exchange.yml"),
                             dict.fromkeys(LEGACY["JOBS"], True))

    def test_legacy_loader_never_executes_head_policy(self):
        # Actual loader process; trusted base has exact sibling and the
        # candidate plants both scripts with a forbidden side effect.
        self.write("scripts/ci-impact.py", 'marker = "base"\n')
        self.write("scripts/classify-ci-changes.py",
            'import os, runpy\nfrom pathlib import Path\n'
            'assert runpy.run_path(str(Path(__file__).with_name("ci-impact.py")))["marker"] == "base"\n'
            'Path(os.environ["GITHUB_OUTPUT"]).write_text('
            '"exchange=false\\nconsumer=false\\nbaseline=true\\nbenchmark=true\\n")\n')
        base = self.commit()
        for name in ("scripts/ci-impact.py", "scripts/classify-ci-changes.py"):
            self.write(name, 'raise RuntimeError("untrusted head policy")\n')
        head = self.commit()
        output = self.root / "output"
        env = {**os.environ, "RUNNER_TEMP": str(self.root), "GITHUB_OUTPUT": str(output)}
        r = subprocess.run(["bash", LOADER, base, head], env=env, capture_output=True)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(output.read_text(), "exchange=false\nconsumer=false\n"
                         "baseline=true\nbenchmark=true\nevidence_policy=v1\n")


if __name__ == "__main__":
    unittest.main()
