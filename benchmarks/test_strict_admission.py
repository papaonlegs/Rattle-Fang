"""Hosted-only finite admission controls without credentials or network."""
import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request
import warnings
import zipfile
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import strict_admission as admission

COMMIT = "a" * 40
HASH = "b" * 64
IMAGE = {"bytes": 12, "sha256": "c" * 64}
OTHER = {"bytes": 13, "sha256": "d" * 64}
CLIENT = {"bytes": 14, "sha256": "e" * 64}


def descriptor(number, run):
    return {"id": str(number), "run": str(run), "attempt": "1", "sha256": HASH}


def metadata():
    wanted = descriptor(123, 456)
    run = {"id": 456, "run_attempt": 1, "repository": {"full_name": admission.REPO},
           "head_repository": {"full_name": admission.REPO}, "event": "workflow_dispatch",
           "path": admission.WORKFLOW, "status": "completed", "conclusion": "success",
           "head_sha": COMMIT}
    name = "fang-controlled-strict-proof-1"
    artifact = {"id": 123, "name": name, "expired": False, "digest": "sha256:" + HASH,
                "size_in_bytes": 100, "workflow_run": {"id": 456, "head_sha": COMMIT},
                "archive_download_url": admission.API + "/actions/artifacts/123/zip"}
    return artifact, run, wanted, name


class AdmissionTests(unittest.TestCase):
    def test_keep_alive_replay_rejects_mixed_and_impossible_worker_results(self):
        key = ("base-1", "json", 2, 1, False)
        logs = "controlled-json-keep-alive-2-1-base-1"
        raw = dict(elapsed_ns=10, latency_ns=[8, 2, 4, 1], connections=2, errors=[])
        warmup = dict(successes=4, connections=2, elapsed_seconds=1e-8, requests_per_second=4e8,
                      latency_ms=dict(average=3.75e-6, p50=2e-6, p95=8e-6, p99=8e-6))
        row = dict(logs=logs, warmup=warmup)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(admission.controlled, "recompute"), \
                patch.object(admission.controlled, "schedule", return_value=[key]), \
                patch.object(admission.controlled, "phases", return_value={"warmup": (2, 2, 16)}):
            root = Path(tmp)
            (root / logs).mkdir()
            (root / "progress.jsonl").write_bytes(admission.canonical_json(row))
            phase = root / logs / "warmup.json"
            phase.write_bytes(admission.canonical_json(raw))
            self.assertEqual(len(admission.ka_raw({"samples": [row]}, root)), 1)
            for bad in (dict(raw, wait_latency_ns=[1]), dict(raw, latency_ns=[8, 4, 2, 1])):
                phase.write_bytes(admission.canonical_json(bad))
                with self.assertRaises(ValueError):
                    admission.ka_raw({"samples": [row]}, root)

    def test_exact_metadata_and_external_associations(self):
        artifact, run, wanted, name = metadata()
        admission.validate_metadata(artifact, run, wanted, name)
        for key, bad in (("id", 321), ("name", "unexpected"), ("expired", True),
                         ("digest", "sha256:" + "0" * 64), ("size_in_bytes", 0),
                         ("archive_download_url", "https://example.test/other"),
                         ("workflow_run", {"id": 999, "head_sha": COMMIT}),
                         ("workflow_run", {"id": 456, "head_sha": "f" * 40})):
            with self.subTest(key=key, bad=bad), self.assertRaises((ValueError, KeyError)):
                admission.validate_metadata({**artifact, key: bad}, run, wanted, name)
        for key, bad in (("id", 999), ("run_attempt", 2),
                         ("repository", {"full_name": "other/repo"}),
                         ("head_repository", {"full_name": "other/repo"}),
                         ("event", "pull_request"), ("path", "other.yml"),
                         ("status", "in_progress"), ("conclusion", "failure"),
                         ("head_sha", "f" * 40)):
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                admission.validate_metadata(artifact, {**run, key: bad}, wanted, name)
        # Missing fields can never authorize a measurement.
        missing = dict(artifact)
        del missing["digest"]
        with self.assertRaises((ValueError, KeyError)):
            admission.validate_metadata(missing, run, wanted, name)
        with self.assertRaises(ValueError):
            admission.descriptor({**wanted, "id": "https://example.test/x"})

    def test_actual_ci_job_steps_required(self):
        names = ["Verify the exact harness and unchanged workload inputs",
                 "Test and build the native HTTP/1 generator",
                 "Build and verify both exact proof-strict images",
                 "Retain both actual images and exact strict proof companion before any measurement",
                 "Retain independent host and measured image observations",
                 "Independently fetch and replay actual prior strict proof and calibration evidence",
                 "Run the balanced samples in an isolated loopback namespace",
                 "Replay completed raw measurement and exact approved host/capacity",
                 "Retain separate raw controlled measurement"]
        whole = {"jobs": [{"name": "strict", "status": "completed", "conclusion": "success",
                           "steps": [{"name": name, "status": "completed", "conclusion": "success"} for name in names]}]}
        admission.validate_job_steps(whole, True)
        for index in range(4):
            for status in ("skipped", "failure"):
                mutated = copy.deepcopy(whole)
                mutated["jobs"][0]["steps"][index]["conclusion"] = status
                with self.assertRaises(ValueError):
                    admission.validate_job_steps(mutated, False)
        truncated = copy.deepcopy(whole)
        truncated["jobs"][0]["steps"] = truncated["jobs"][0]["steps"][:4]
        admission.validate_job_steps(truncated, False)
        with self.assertRaises(ValueError):
            admission.validate_job_steps(truncated, True)

    def test_signed_redirect_drops_token_and_rejects_bad_origin(self):
        handler = admission.NoCredentialRedirect()
        original = Request(admission.API + "/actions/artifacts/123/zip")
        original.add_unredirected_header("Authorization", "Bearer synthetic-secret")
        original.add_header("X-Private", "synthetic-private")
        redirected = handler.redirect_request(original, None, 302, "", {},
                                              "https://artifact-storage.example.test/file?signed=public-fixture")
        self.assertEqual(redirected.get_method(), "GET")
        self.assertFalse(any(k.lower() in ("authorization", "x-private")
                             for k, _ in redirected.header_items()))
        for target in ("http://example.test/blob", "https://name:secret@example.test/blob"):
            with self.subTest(target=target), self.assertRaises(ValueError):
                handler.redirect_request(original, None, 302, "", {}, target)
        self.assertTrue(admission.manual_allowed("workflow_dispatch", admission.REPO))
        self.assertFalse(admission.manual_allowed("pull_request", admission.REPO))
        self.assertFalse(admission.manual_allowed("workflow_dispatch", "other/repo"))

    def test_original_zip_paths_crc_and_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with zipfile.ZipFile(d / "goods.zip", "w") as z:
                z.writestr("base/proof.json", b"fixture")
                z.writestr("pair.json", b"fixture")
            self.assertEqual(admission.unzip(d / "goods.zip", d / "good"),
                             {"base/proof.json", "pair.json"})
            for index, name in enumerate(("../bad", "/bad", "base/../bad")):
                archive = d / f"bad{index}.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    z.writestr(name, b"fixture")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    admission.unzip(archive, d / f"bad{index}")
            with zipfile.ZipFile(d / "dup.zip", "w") as z:
                z.writestr("pair.json", b"fixture")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    z.writestr("pair.json", b"other")
            with self.assertRaises(ValueError):
                admission.unzip(d / "dup.zip", d / "dup")
            with zipfile.ZipFile(d / "link.zip", "w") as z:
                info = zipfile.ZipInfo("symlink")
                info.create_system = 3
                info.external_attr = (0o120777 << 16)
                z.writestr(info, "target")
            with self.assertRaises(ValueError):
                admission.unzip(d / "link.zip", d / "link")

    def test_staged_a_a_and_a_b_calibration_approval(self):
        current = {"profile": "new-tcp", "harness": COMMIT, "harness_tree": COMMIT,
                   "overlay": {}, "compiler": {}, "identical_builds": True,
                   "binaries": {"base": IMAGE, "head": IMAGE, "client": CLIENT}}
        approval = {"kind": "a-a", "profile": "new-tcp", "proof": descriptor(10, 20),
                    "calibrations": [], "binaries": current["binaries"]}
        with patch.object(admission, "host_record", return_value={"host": "one"}), \
             patch.object(admission, "validate_proof", return_value=current) as validate:
            result = admission.approve(current, approval, None, None)
            self.assertEqual(result["kind"], "a-a")
            self.assertEqual(result["verified_host"], {"host": "one"})
            validate.assert_called_once()
            with self.assertRaises(ValueError):
                admission.approve(current, {**approval, "calibrations": [{"proof": {}, "measure": {}}]}, None, None)
        ab = {**current, "identical_builds": False,
              "binaries": {"base": IMAGE, "head": OTHER, "client": CLIENT}}
        ab_approval = {**approval, "kind": "a-b", "binaries": ab["binaries"]}
        with self.assertRaises(ValueError):
            admission.approve(ab, ab_approval, None, None)
        same = {"proof": descriptor(30, 40), "measure": descriptor(31, 40)}
        distinct = {"proof": descriptor(32, 41), "measure": descriptor(33, 41)}
        class API:
            def fetch(self, wanted, name, path):
                # The actual approval path independently opens the original
                # ZIP and checks its extracted report before measurement().
                # Supply a tiny real archive instead of mocking unzip().
                if name != "fang-controlled-strict-measure-new-tcp-1":
                    raise AssertionError("unexpected synthetic artifact request")
                with zipfile.ZipFile(path, "x") as archive:
                    archive.writestr("controlled-results.json", admission.canonical_json({
                        "fixture_run": wanted["run"], "kind": "synthetic admission branch"}))
                return {"head_sha": COMMIT}

        seen = []

        def check_phase_fixture(archive, names, report):
            # Only the full workload schedule is mocked in this small
            # branch/identity fixture. Original ZIP creation, safe
            # extraction, reading and exact report association are real.
            self.assertEqual(names, ["controlled-results.json"])
            self.assertIsNone(archive.testzip())
            self.assertEqual(admission.exact_json(archive.read(names[0])), report)
            self.assertEqual(set(report), {"fixture_run", "kind"})
            self.assertEqual(report["kind"], "synthetic admission branch")
            self.assertIn(report["fixture_run"], ("40", "41"))
            seen.append(report["fixture_run"])

        with patch.object(admission, "host_record", return_value={"host": "one"}), \
             patch.object(admission, "validate_proof", side_effect=[ab, current]), \
             patch.object(admission.controlled_tcp, "check_archive_phases", side_effect=check_phase_fixture) as phase, \
             patch.object(admission, "measurement", return_value=({"host": {"host": "one"}, "capacity": "strict"}, {"one"})):
            with self.assertRaisesRegex(ValueError, "duplicate or unassociated strict calibration artifact/run"):
                admission.approve(ab, {**ab_approval, "calibrations": [same, same]}, API(), None)
            phase.assert_called_once()
            self.assertEqual(seen, ["40"])
        seen.clear()
        with patch.object(admission, "host_record", return_value={"host": "one"}), \
             patch.object(admission, "validate_proof", side_effect=[ab, current, current]), \
             patch.object(admission.controlled_tcp, "check_archive_phases", side_effect=check_phase_fixture) as phase, \
             patch.object(admission, "measurement", side_effect=[
                 ({"host": {"host": "one"}, "capacity": "strict"}, {"one"}),
                 ({"host": {"host": "one"}, "capacity": "strict"}, {"two"})]):
            result = admission.approve(ab, {**ab_approval, "calibrations": [same, distinct]}, API(), None)
            self.assertEqual(result["verified_capacity"], "strict")
            self.assertEqual(phase.call_count, 2)
            self.assertEqual(seen, ["40", "41"])
        for changed in ({**current, "profile": "keep-alive"},
                        {**current, "binaries": {"base": OTHER, "head": OTHER, "client": CLIENT}}):
            with patch.object(admission, "host_record", return_value={"host": "one"}), \
                 patch.object(admission, "validate_proof", side_effect=[ab, changed]):
                with self.assertRaisesRegex(ValueError, "strict calibration source/profile/base/client image differs"):
                    admission.approve(ab, {**ab_approval, "calibrations": [same, distinct]}, API(), None)
        seen.clear()
        with patch.object(admission, "host_record", return_value={"host": "one"}), \
             patch.object(admission, "validate_proof", side_effect=[ab, current]), \
             patch.object(admission.controlled_tcp, "check_archive_phases", side_effect=check_phase_fixture) as phase, \
             patch.object(admission, "measurement", return_value=({"host": {"host": "wrong"}, "capacity": "strict"}, {"one"})):
            with self.assertRaisesRegex(ValueError, "strict A/A calibrations differ by host/profile/capacity"):
                admission.approve(ab, {**ab_approval, "calibrations": [same, distinct]}, API(), None)
            phase.assert_called_once()
            self.assertEqual(seen, ["40"])


if __name__ == "__main__":
    unittest.main()
