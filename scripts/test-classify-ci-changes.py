"""Exercise the hosted PR policy with Git histories and synthetic Actions responses."""

import copy
import os
import runpy
import subprocess
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path


CLASSIFIER = Path(__file__).with_name("classify-ci-changes.py").resolve()
LOADER = CLASSIFIER.with_name("run-ci-classifier.sh")
POLICY = runpy.run_path(str(CLASSIFIER))
REPO = "example/fang"
WORKFLOW = "exchange.yml"
PREFIX = f"repos/{REPO}/actions"
ALL = dict.fromkeys(POLICY["JOBS"], True)
SAMPLE = "```rattle\nfn main() {}\n```\n"


class ClassifierTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        repo = self.root / "repo"
        repo.mkdir()
        self.enterContext(chdir(repo))
        self.git("init", "-q")
        self.write("README.md", SAMPLE)
        self.base = self.commit()
        self.write("src/fang.rt")
        self.before = self.commit()
        self.write("docs/guide.md")
        self.head = self.commit()
        self.event = {
            "action": "synchronize", "before": self.before, "after": self.head,
            "pull_request": {
                "number": 7,
                "base": {"sha": self.base, "ref": "master", "repo": {"id": 1, "full_name": REPO}},
                "head": {"sha": self.head, "ref": "topic", "repo": {"id": 2}},
            },
        }
        self.responses = {}
        self.run_url, self.jobs_url = self.evidence(self.before)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", *args],
            text=True,
        ).strip()

    def write(self, name, text="fixture\n"):
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "Fixture")
        return self.git("rev-parse", "HEAD")

    def update_head(self, head):
        self.head = head
        self.event["after"] = self.event["pull_request"]["head"]["sha"] = head

    def evidence(self, sha, workflow=WORKFLOW, *, run_id=91, conclusion="success"):
        pr = copy.deepcopy(self.event["pull_request"])
        pr["head"]["sha"] = sha
        run = {
            "id": run_id, "run_attempt": 2, "event": "pull_request", "status": "completed",
            "conclusion": "success", "head_sha": sha, "path": f".github/workflows/{workflow}",
            "repository": {"full_name": REPO}, "head_repository": {"id": 2},
            "head_branch": "topic", "pull_requests": [pr],
        }
        jobs = [
            {"name": name, "run_id": run_id, "run_attempt": 2, "head_sha": sha,
             "status": "completed", "conclusion": conclusion, "labels": ["ubuntu-24.04"],
             "runner_group_name": "GitHub Actions"}
            for file, name in POLICY["JOBS"].values() if file == workflow
        ]
        runs = f"{PREFIX}/workflows/{workflow}/runs?event=pull_request&head_sha={sha}&per_page=100"
        attempt = f"{PREFIX}/runs/{run_id}/attempts/2/jobs?per_page=100"
        self.responses[runs] = {"total_count": 1, "workflow_runs": [run]}
        self.responses[attempt] = {"total_count": len(jobs), "jobs": jobs}
        return runs, attempt

    def decisions(self, workflow=WORKFLOW, get=None):
        return POLICY["decisions"](self.base, self.head, self.event, REPO, workflow,
                                   get or self.responses.__getitem__)

    def test_follow_up_reuses_only_verified_jobs(self):
        self.assertEqual(self.decisions(), {
            # The root change selects all legacy gates. This workflow
            # can reuse only its own exact prior exchange/consumer jobs.
            "exchange": False, "consumer": False, "baseline": True, "benchmark": True,
        })

    def test_repeated_docs_push_requires_an_actual_success(self):
        skipped = self.head
        self.write("PLAN.md")
        self.update_head(self.commit())
        self.event["before"] = skipped
        self.evidence(skipped, run_id=92, conclusion="skipped")
        self.assertFalse(self.decisions()["consumer"])
        del self.responses[self.run_url]
        self.assertEqual(self.decisions(), ALL)

    def test_scan_does_not_exceed_its_bound(self):
        for i in range(POLICY["SCAN_LIMIT"]):
            previous = self.head
            self.write("docs/guide.md", f"update {i}\n")
            self.update_head(self.commit())
            self.event["before"] = previous
            self.evidence(previous, run_id=100+i, conclusion="skipped")
        self.assertEqual(self.decisions(), ALL)

    def test_docs_follow_up_cannot_reuse_a_modified_pr_workflow(self):
        self.write(".github/workflows/benchmarks.yml")
        previous = self.commit()
        self.write("docs/guide.md", "updated\n")
        self.update_head(self.commit())
        self.event["before"] = previous
        self.evidence(previous)
        self.assertEqual(self.decisions(), ALL)

    def test_missing_failed_ambiguous_mismatched_or_truncated_evidence(self):
        original = copy.deepcopy(self.responses)
        for field, value in (
            ("event", "workflow_dispatch"), ("event", "push"), ("conclusion", "failure"),
            ("status", "in_progress"), ("head_sha", self.base), ("path", ".github/workflows/docs.yml"),
            ("pull_requests", []), ("head_branch", "other"), ("head_repository", {"id": 3}),
            ("run_attempt", 3),
        ):
            with self.subTest(field=field, value=value):
                self.responses = copy.deepcopy(original)
                self.responses[self.run_url]["workflow_runs"][0][field] = value
                self.assertEqual(self.decisions(), ALL)
        for mutate in (
            lambda run, jobs: run.update(total_count=2),
            lambda run, jobs: run.update(total_count=2, workflow_runs=run["workflow_runs"] * 2),
            lambda run, jobs: run["workflow_runs"][0]["pull_requests"][0].update(number=8),
            lambda run, jobs: run["workflow_runs"][0]["pull_requests"][0]["base"].update(sha=self.before),
            lambda run, jobs: jobs.update(total_count=3),
            lambda run, jobs: jobs.update(total_count=0, jobs=[]),
            lambda run, jobs: jobs["jobs"][0].update(name="consumer"),
            lambda run, jobs: jobs["jobs"][0].update(conclusion="failure"),
            lambda run, jobs: jobs["jobs"][0].update(run_attempt=1),
            lambda run, jobs: jobs["jobs"][0].update(runner_group_name="self-hosted"),
        ):
            self.responses = copy.deepcopy(original)
            mutate(self.responses[self.run_url], self.responses[self.jobs_url])
            self.assertEqual(self.decisions(), ALL)
        self.responses = {}
        self.assertEqual(self.decisions(), ALL)

    def test_changed_latest_attempt_is_not_reused(self):
        reads = 0

        def race(endpoint):
            nonlocal reads
            data = copy.deepcopy(self.responses[endpoint])
            if endpoint == self.run_url:
                reads += 1
                if reads == 2:
                    data["workflow_runs"][0]["run_attempt"] += 1
            return data

        self.assertEqual(self.decisions(get=race), ALL)

    def test_changed_inputs(self):
        for path, enabled in (
            ("src/lib.rt", set(ALL)),
            ("src/server.rt", set(ALL)),
            ("src/pool.rt", set(ALL)),
            ("src/readiness.rt", set(ALL)),
            ("src/stream.rt", set(ALL)),
            ("src/buffered_body.rt", set(ALL)),
            ("proofs/Lib.antt", set(ALL)),
            ("BUILD.bazel", set(ALL)),
            ("MODULE.bazel", set(ALL)),
            (".bazelversion", set(ALL)),
            ("docs/unknown\nrule.bzl", set(ALL)),
            ("tests/consumer/app.rt", {"consumer"}),
            ("tests/BUILD.bazel", set(ALL)),
            ("tests/readiness_identity/check_proofs.py", set(ALL)),
            ("tests/extra_budget/check_proofs.py", set(ALL)),
            ("tests/consumer/check-proxy.py", set(ALL)),
            ("benchmarks/gin/go.sum", {"benchmark"}),
            ("benchmarks/client/main.c", {"benchmark"}),
            ("benchmarks/client/build.sh", {"benchmark"}),
            ("benchmarks/json-codec/measure.py", {"benchmark"}),
            ("README.md", {"consumer"}),
            ("docs/guide\nupdated.md", set(ALL)),
            (".github/workflows/benchmarks.yml", set(ALL)),
            (".github/workflows/docs.yml", set(ALL)),
            ("scripts/run-ci-classifier.sh", set(ALL)),
            ("docs/.gitattributes", set(ALL)),
        ):
            with self.subTest(path=path):
                self.git("checkout", "-q", "--detach", self.before)
                self.write(path, SAMPLE.replace("main()", "changed()"))
                self.update_head(self.commit())
                for i, (key, (workflow, _)) in enumerate(POLICY["JOBS"].items()):
                    self.evidence(self.before, workflow, run_id=100+i)
                    self.assertEqual(self.decisions(workflow)[key], key in enabled)

    def test_readme_prose_and_ambiguous_samples(self):
        for data, changed in ((b"prose\n" + SAMPLE.encode(), False),
                              (b"no sample\n", True), (b"\xff", True),
                              ((" " + SAMPLE + SAMPLE).encode(), True),
                              (SAMPLE.replace("```rattle\n", "```rattle \n").encode(), True)):
            self.git("checkout", "-q", "--detach", self.before)
            Path("README.md").write_bytes(data)
            self.update_head(self.commit())
            self.assertEqual(self.decisions()["consumer"], changed)

    def test_source_renamed_to_docs(self):
        self.git("checkout", "-q", "--detach", self.base)
        self.write("src/fang.rt")
        self.base = self.commit()
        self.git("checkout", "-q", "--detach", self.base)
        previous = self.base
        self.event["before"] = previous
        self.event["pull_request"]["base"]["sha"] = self.base
        self.evidence(previous, run_id=92)
        self.write("docs/new.md")
        self.git("rm", "-q", "src/fang.rt")
        self.update_head(self.commit())
        self.assertTrue(self.decisions()["exchange"])

    def test_master_merge_is_not_a_docs_only_update(self):
        self.git("checkout", "-q", "--detach", self.base)
        self.write("proofs/Lib.antt")
        self.base = self.commit()
        self.git("checkout", "-q", "--detach", self.head)
        self.git("merge", "-qm", "Merge master", self.base)
        self.update_head(self.git("rev-parse", "HEAD"))
        self.event["pull_request"]["base"]["sha"] = self.base
        self.evidence(self.before)
        self.assertEqual(self.decisions(), ALL)

    def test_rewrite_or_open_has_no_reuse(self):
        self.git("checkout", "-q", "--detach", self.base)
        self.write("docs/guide.md", "documentation-only\n")
        self.update_head(self.commit())
        self.event["action"] = "opened"
        self.event.pop("before")
        self.event.pop("after")
        self.assertEqual(self.decisions(), dict.fromkeys(POLICY["JOBS"], False))
        self.event["action"] = "synchronize"
        self.event["before"] = self.base
        self.event["after"] = self.head
        self.assertEqual(self.decisions(), dict.fromkeys(POLICY["JOBS"], False))

        self.event["action"] = "opened"
        self.git("checkout", "-q", "--detach", self.base)
        self.write("src/fang.rt")
        self.update_head(self.commit())
        self.event["pull_request"]["head"]["sha"] = self.head
        self.assertEqual(self.decisions(), ALL)

        self.event["action"] = "synchronize"
        self.event["before"] = "a" * 40
        self.assertEqual(self.decisions(), ALL)
        self.assertTrue(self.decisions("benchmarks.yml")["benchmark"])

    def test_docs_change_is_an_archive_input(self):
        for sha, has_guide in ((self.before, False), (self.head, True)):
            names = subprocess.check_output(["git", "archive", sha])
            self.assertEqual(b"docs/guide.md" in names, has_guide)
        release = (CLASSIFIER.parents[1] / ".github/workflows/release.yml").read_text()
        package = release.split("  package:\n")[1].split("    runs-on:")[0]
        self.assertIn("github.event_name == 'pull_request' ||", package)
        self.assertNotIn("needs", package)
        self.assertIn("  reproduce:\n    needs: package\n", release)

    def test_loader_uses_base_and_rejects_malformed_decisions(self):
        output = self.root / "output"
        env = {**os.environ, "RUNNER_TEMP": str(self.root), "GITHUB_OUTPUT": str(output)}
        valid = "".join(f"{key}=true\n" for key in ALL)
        for contents, status, ok in ((None, 0, False), (valid, 0, True), (valid, 1, False),
                                     (valid + "exchange=true\n", 0, False),
                                     (valid.replace("benchmark=true\n", ""), 0, False),
                                     (valid.replace("true", "1"), 0, False)):
            self.git("checkout", "-q", "--detach", self.before)
            base = self.before
            if contents is not None:
                self.write("scripts/classify-ci-changes.py",
                           "import os\nfrom pathlib import Path\n"
                           f"Path(os.environ['GITHUB_OUTPUT']).write_text({contents!r})\n"
                           f"raise SystemExit({status})\n")
                base = self.commit()
            self.write("scripts/classify-ci-changes.py", "raise RuntimeError('untrusted head')\n")
            head = self.commit()
            output.unlink(missing_ok=True)
            result = subprocess.run(["bash", LOADER, base, head], env=env, capture_output=True)
            self.assertEqual(result.returncode == 0, ok)
            if ok:
                self.assertEqual(output.read_text(), valid + "evidence_policy=v1\n")
            else:
                self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
