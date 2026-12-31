"""Hosted-only authenticated prior strict proof/calibration admission.

Only this manual pre-measurement step receives a read-only Actions token.
The token is never forwarded to an artifact redirect, retained, or logged.
No caller-supplied artifact identity alone authorizes measurement.
"""
import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import stat
import statistics
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import controlled
import controlled_tcp
from strict_build_inputs import canonical_json, exact_json, digest, regular, require, write_new
from strict_graph import CONTROL_NAMES, controls, verify
from strict_pair import FILES as PROOF_ARM_FILES

REPO = "hvckfy/Rattle-Fang"
API = "https://api.github.com/repos/" + REPO
WORKFLOW = ".github/workflows/controlled-benchmark-verified.yml"
MAX_ARCHIVE = 512 * 1024 * 1024
MAX_EXPANDED = 4 * 1024 * 1024 * 1024
MAX_FILE = 128 * 1024 * 1024
SHA = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
ID = re.compile(r"[1-9][0-9]*\Z")


class NoCredentialRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        require(parsed.scheme == "https" and parsed.hostname and not parsed.username
                and not parsed.password and req.get_method() == "GET",
                "unsafe artifact download redirect")
        # Always reconstruct without Authorization, even across a
        # same-host redirect. Only the original exact API request sends it.
        return urllib.request.Request(newurl, headers={"Accept": "application/octet-stream",
                                                       "User-Agent": "fang-controlled-admission"})


def descriptor(value):
    require(isinstance(value, dict) and set(value) == {"id", "sha256", "run", "attempt"}
            and all(isinstance(value[k], str) and ID.fullmatch(value[k])
                    for k in ("id", "run", "attempt"))
            and isinstance(value["sha256"], str) and SHA.fullmatch(value["sha256"]),
            "wrong exact independently reviewed artifact descriptor")
    return value


def validate_metadata(data, run, wanted, name):
    require(data["id"] == int(wanted["id"]) and data["name"] == name
            and data["expired"] is False and data["digest"] == "sha256:" + wanted["sha256"]
            and type(data["size_in_bytes"]) is int and 0 < data["size_in_bytes"] <= MAX_ARCHIVE
            and data["workflow_run"]["id"] == int(wanted["run"]),
            "wrong/expired artifact ID, digest, size, name or owning run")
    require(run["id"] == int(wanted["run"]) and run["run_attempt"] == int(wanted["attempt"])
            and run["repository"]["full_name"].lower() == REPO.lower()
            and run["head_repository"]["full_name"].lower() == REPO.lower()
            and run["event"] == "workflow_dispatch"
            and run["path"].split("@", 1)[0] == WORKFLOW
            and run["status"] == "completed" and run["conclusion"] == "success"
            and isinstance(run["head_sha"], str) and COMMIT.fullmatch(run["head_sha"])
            and data["workflow_run"]["head_sha"] == run["head_sha"],
            "wrong exact same-repository completed manual strict run/attempt/workflow")
    require(data["archive_download_url"] == API + "/actions/artifacts/" + wanted["id"] + "/zip",
            "wrong artifact API download origin")


def validate_job_steps(payload, measurement):
    jobs = [job for job in payload["jobs"] if job["name"] == "strict"]
    require(len(jobs) == 1 and jobs[0]["status"] == "completed" and jobs[0]["conclusion"] == "success",
            "wrong exact completed strict CI job")
    required = {"Verify the exact harness and unchanged workload inputs",
                "Test and build the native HTTP/1 generator",
                "Build and verify both exact proof-strict images",
                "Retain both actual images and exact strict proof companion before any measurement"}
    if measurement:
        required |= {"Retain independent host and measured image observations",
                     "Independently fetch and replay actual prior strict proof and calibration evidence",
                     "Run the balanced samples in an isolated loopback namespace",
                     "Replay completed raw measurement and exact approved host/capacity",
                     "Retain separate raw controlled measurement"}
    steps = jobs[0]["steps"]
    require(all(sum(s["name"] == name and s["status"] == "completed" and
                    s["conclusion"] == "success" for s in steps) == 1
                and sum(s["name"] == name for s in steps) == 1 for name in required),
            "missing/skipped/failed exact strict CI evidence step")


class GitHub:
    def __init__(self, token):
        require(isinstance(token, str) and token and len(token) < 4096,
                "missing read-only admission API token")
        self.token = token
        self.opener = urllib.request.build_opener(NoCredentialRedirect())

    def request(self, suffix, accept):
        require(re.fullmatch(r"/actions/[A-Za-z0-9/-]+", suffix) is not None, "unsafe artifact API path")
        req = urllib.request.Request(API + suffix, headers={"Accept": accept,
                         "X-GitHub-Api-Version": "2022-11-28",
                         "User-Agent": "fang-controlled-admission"})
        req.add_unredirected_header("Authorization", "Bearer " + self.token)
        return self.opener.open(req, timeout=60)

    def json(self, suffix):
        try:
            with self.request(suffix, "application/vnd.github+json") as stream:
                raw = stream.read(1024 * 1024 + 1)
            require(len(raw) <= 1024 * 1024, "oversized artifact API response")
            return exact_json(raw)
        except (OSError, urllib.error.URLError, ValueError):
            raise ValueError("could not authenticate exact GitHub Actions artifact/run metadata") from None

    def fetch(self, wanted, expected_name, path):
        wanted = descriptor(wanted)
        artifact = self.json("/actions/artifacts/" + wanted["id"])
        run = self.json("/actions/runs/" + wanted["run"] + "/attempts/" + wanted["attempt"])
        validate_metadata(artifact, run, wanted, expected_name)
        validate_job_steps(self.json("/actions/runs/" + wanted["run"] + "/attempts/" +
                                     wanted["attempt"] + "/jobs"), "-measure-" in expected_name)
        h = hashlib.sha256()
        count = 0
        try:
            with self.request("/actions/artifacts/" + wanted["id"] + "/zip", "application/octet-stream") as stream:
                with path.open("xb") as file:
                    for part in iter(lambda: stream.read(1024 * 1024), b""):
                        count += len(part)
                        require(count <= artifact["size_in_bytes"] <= MAX_ARCHIVE,
                                "oversized original artifact")
                        h.update(part)
                        file.write(part)
        except (OSError, urllib.error.URLError, ValueError):
            raise ValueError("could not fetch original exact GitHub Actions artifact") from None
        require(count == artifact["size_in_bytes"] and h.hexdigest() == wanted["sha256"],
                "original downloaded artifact size/digest differs")
        return run


def unzip(path, output):
    output.mkdir()
    with zipfile.ZipFile(path) as archive:
        files, declared, total = set(), set(), 0
        for item in archive.infolist():
            name = item.filename
            clean = name.rstrip("/") if item.is_dir() else name
            require(clean and re.fullmatch(r"[A-Za-z0-9._+/-]+", clean) and
                    all(p not in ("", ".", "..") for p in clean.split("/"))
                    and name not in declared, "unsafe/duplicate original archive entry")
            declared.add(name)
            mode = item.external_attr >> 16
            require(not stat.S_ISLNK(mode) and stat.S_IFMT(mode) in
                    ((0, stat.S_IFDIR) if item.is_dir() else (0, stat.S_IFREG)),
                    "nonregular original archive member")
            if item.is_dir():
                (output / clean).mkdir(parents=True, exist_ok=True)
                continue
            total += item.file_size
            require(item.file_size <= MAX_FILE and total <= MAX_EXPANDED and len(files) < 10000,
                    "oversized original artifact expansion")
            target = output / clean
            target.parent.mkdir(parents=True, exist_ok=True)
            count = 0
            with archive.open(item) as source, target.open("xb") as sink:
                for part in iter(lambda: source.read(1024 * 1024), b""):
                    count += len(part)
                    require(count <= item.file_size, "oversized actual archive member")
                    sink.write(part)
            require(count == item.file_size, "truncated original archive member")
            files.add(clean)
        require(files and len(files) < 10000, "invalid original archive inventory")
        # zipfile read checks CRC for each complete member.
    return files


def read_json(path):
    return exact_json(regular(path))


def validate_proof(api, wanted, output, current=None):
    raw = output / "proof.zip"
    run = api.fetch(wanted, "fang-controlled-strict-proof-" + wanted["attempt"], raw)
    files = unzip(raw, output / "proof")
    root = output / "proof"
    pair = read_json(root / "pair.json")
    require(pair["schema"] == "strict-controlled-pair-2" and pair["explicit_proof_strict"] is True
            and pair["run_id"] == wanted["run"] and pair["run_attempt"] == wanted["attempt"]
            and pair["harness"] == run["head_sha"]
            and pair["profile"] in ("new-tcp", "keep-alive")
            and all(COMMIT.fullmatch(pair[k]) for k in ("harness", "harness_tree", "base", "base_tree", "head", "head_tree"))
            and pair["base"] != pair["head"], "wrong prior strict proof companion association")
    if current is not None:
        keys = ("harness", "harness_tree", "profile", "base", "base_tree", "head", "head_tree",
                "compiler", "overlay", "binaries", "identical_builds")
        require(all(pair[k] == current[k] for k in keys), "prior strict proof companion differs from fresh exact pair")
    expected = {"pair.json", "client.elf"} | {
        arm + "/" + name for arm in ("base", "head") for name in PROOF_ARM_FILES | {"fang_server.elf"}}
    require(files == expected, "wrong exact proof companion archive inventory")
    for arm in ("base", "head"):
        arm_root = root / arm
        expected_files = pair["files"][arm]
        require(set(expected_files) == PROOF_ARM_FILES | {"fang_server.elf"},
                "wrong exact proof companion member ledger")
        for name, identity in expected_files.items():
            require(digest(regular(arm_root / name)) == identity, "proof companion member bytes differ")
        source = read_json(arm_root / "source.json")
        image = read_json(arm_root / "image.json")
        proof = read_json(arm_root / "graph.json")
        projected = regular(arm_root / "projection.json")
        require(source["schema"] == "strict-controlled-source-2" and
                image["schema"] == "strict-controlled-image-2" and proof["schema"] == "strict-controlled-graph-2"
                and (source["revision"], image["revision"], proof["revision"]) == (pair[arm],) * 3 and
                (source["tree"], image["tree"], proof["tree"]) == (pair[arm + "_tree"],) * 3 and
                source["overlay"] == pair["overlay"] and image["compiler"] == pair["compiler"]
                and image["source_manifest_sha256"] == digest(regular(arm_root / "source.json"))["sha256"]
                and tuple(proof["negative_controls"]) == CONTROL_NAMES
                and proof["projection_sha256"] == digest(projected)["sha256"]
                and proof["raw_graph_sha256"] == image["graph_sha256"],
                "prior exact proof/source/graph association differs")
        graph_value = exact_json(projected)
        again, _ = verify(graph_value, source)
        require(again == {k: v for k, v in proof.items() if k not in
                          ("raw_graph_sha256", "raw_graph_bytes", "projection_sha256", "negative_controls")},
                "prior retained actual proof graph replay differs")
        require(tuple(controls(graph_value, source, again)) == CONTROL_NAMES,
                "prior retained proof mutation replay differs")
        binaries = [regular(arm_root / name) for name in
                    ("verdict.elf", "published.elf", "fang_server.elf")]
        require(binaries[0] == binaries[1] == binaries[2]
                and digest(binaries[0]) == image["verdict"] == image["published"] == image["installed"] ==
                pair["binaries"][arm] and binaries[0].startswith(b"\x7fELF"),
                "prior actual verdict/publication/image bytes differ")
    client = regular(root / "client.elf")
    require(digest(client) == pair["files"]["client.elf"] == pair["binaries"]["client"]
            and client.startswith(b"\x7fELF"), "wrong prior actual generator image")
    require(pair["identical_builds"] is (pair["binaries"]["base"] == pair["binaries"]["head"]),
            "wrong prior strict A/A identity declaration")
    return pair


def host_record(path, pair, metadata=None):
    lines = regular(path).decode("utf-8").splitlines()
    require(len(lines) >= 4 and lines[0] == "run=" + pair["run_id"] + " attempt=" + pair["run_attempt"] +
            " workflow_sha=" + pair["harness"] + " profile=" + pair["profile"] + " pair_source=manual-dispatch"
            and lines[1] == "base=" + pair["base"] + " head=" + pair["head"] +
            " rattle=3237c1496bb7566637d2bacf51c67d8c984d4e56",
            "wrong strict independent host/run/revision record")
    image_match = re.fullmatch(r"pair_manifest_sha256= image=(\S+)", lines[2])
    require(image_match is not None, "missing strict runner image identity")
    actual_trees = [line for line in lines[3:-1] if re.fullmatch(r"[0-9a-f]{40} [0-9a-f]{40}", line)]
    require(set(actual_trees) == {pair[k] + " " + pair[k + "_tree"] for k in ("harness", "base", "head")},
            "strict independent revision trees differ")
    for arm in ("base", "head", "client"):
        name = "client" if arm == "client" else pair[arm]
        hashes = [l for l in lines[3:-1] if re.fullmatch(r"[0-9a-f]{64}  .+/" + name, l)]
        sizes = [l for l in lines[3:-1] if re.fullmatch(r"[1-9][0-9]* .+/" + name, l)]
        require(len(hashes) == len(sizes) == 1 and hashes[0].split()[0] == pair["binaries"][arm]["sha256"]
                and int(sizes[0].split()[0]) == pair["binaries"][arm]["bytes"],
                "strict independent measured image identity differs")
    observed = exact_json(lines[-1])
    require(observed["cpu_model"] and observed["uname"]["release"] and observed["cpu_affinity"]
            and observed["cgroup_ns"] == observed["init_cgroup_ns"]
            and set(observed["topology"]) == set(map(str, observed["cpu_affinity"])),
            "wrong observed strict host topology/cgroup namespace")
    cpus = observed["cpu_affinity"]
    require(cpus == sorted(set(cpus)) and all(type(cpu) is int and cpu >= 0 for cpu in cpus)
            and re.fullmatch(r"cgroup:\[[1-9]\d*\]", observed["cgroup_ns"])
            and any(line.split(" - ", 1)[0].split()[3:5] == ["/", "/sys/fs/cgroup"]
                    for line in observed["cgroup_mounts"]), "wrong visible original cgroup-v2 root/CPU identity")
    quotas = observed["cpu_quota_chain"]
    require(quotas and quotas[0]["path"] == "/" and all(
            entry["cpu_max"] is None if entry["path"] == "/" and entry["cpu_max"] is None else
            (re.fullmatch(r"(max|[1-9][0-9]*) ([1-9][0-9]*)", entry["cpu_max"]) is not None and
             (entry["cpu_max"].split()[0] == "max" or
              int(entry["cpu_max"].split()[0]) >= len(observed["cpu_affinity"]) * int(entry["cpu_max"].split()[1])))
            for entry in quotas), "restrictive or unknown strict host CPU quota")
    for before, after in zip(quotas, quotas[1:]):
        require(after["path"].startswith(before["path"].rstrip("/") + "/")
                and after["path"].rsplit("/", 1)[0].rstrip("/") == before["path"].rstrip("/")
                and after["path"].rsplit("/", 1)[1] not in ("", ".", ".."),
                "wrong complete strict cgroup ancestor chain")
    require(observed["cgroup"] == "0::" + quotas[-1]["path"] + "\n",
            "strict cgroup observation detached from quota chain")
    harness = {}
    for family in ("controlled.py", "controlled_tcp.py", "run.py"):
        matches = [line.split()[0] for line in lines if re.fullmatch(
            r"[0-9a-f]{64}  benchmarks/" + re.escape(family), line)]
        require(len(matches) == 1, "wrong observed strict harness digest")
        harness[family] = matches[0]
    client = [line for line in lines if re.fullmatch(r"fang-http-client 1 linux epoll \S.*", line)]
    require(len(client) == 1 and lines.count("bazel 9.3.1") == 1, "wrong observed strict toolchain")
    if metadata is not None:
        require(metadata["harness_commit"] == pair["harness"] and
                metadata["runner_image"] == image_match[1]
                and metadata["cpu_model"] == observed["cpu_model"]
                and metadata["uname"] == observed["uname"]
                and metadata["cpu_affinity"] == observed["cpu_affinity"]
                and metadata["topology"] == observed["topology"]
                and metadata["root_cgroup_cpu_max"] == quotas[0]["cpu_max"]
                and metadata["open_file_limit"] == observed["open_file_limit"]
                and metadata["client_version"] == client[0] and metadata["bazel_version"] == "bazel 9.3.1"
                and type(metadata["client_cpu_count"]) is int and metadata["client_cpu_count"] == len(cpus)
                and metadata["python_version"] == observed["python_version"]
                and all(harness[k] == v for k, v in metadata["harness"].items()),
                "strict recorded actual host metadata differs")
    return {"cpu_model": observed["cpu_model"], "image": image_match[1],
            "kernel": observed["uname"]["release"], "cpus": observed["cpu_affinity"],
            "topology": observed["topology"], "quota_chain": [e["cpu_max"] for e in quotas],
            "open_files": observed["open_file_limit"], "client_version": client[0],
            "bazel": "bazel 9.3.1", "python": observed["python_version"], "harness": harness}


def near(a, b):
    return type(a) in (float, int) and type(b) in (float, int) and math.isfinite(a) and math.isfinite(b) \
        and math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def ka_raw(report, output):
    """Retain the original KA driver/recompute and independently bind
    actual raw client phase counts/tail/elapsed to each complete scheduled row.
    CPU/RSS are observations; no new legacy schema or timing claims.
    """
    controlled.recompute(report)
    canonical = set()
    fingerprints = set()
    for row, key in zip(report["samples"], controlled.schedule()):
        arm, workload, clients, repetition, lead = key
        logs = ("lead-in" if lead else "controlled") + f"-{workload}-keep-alive-{clients}-{repetition}-{arm}"
        require(row["logs"] == logs, "wrong exact KA raw phase path")
        for phase, (nclient, per_client, batch) in controlled.phases(clients).items():
            rel = logs + "/" + phase + ".json"
            require(rel not in canonical, "duplicate KA phase member")
            canonical.add(rel)
            raw = read_json(output / rel)
            latencies = controlled_tcp.checked_latencies(raw, nclient, per_client, batch)
            expected = nclient * per_client
            saved = row[phase]
            times = sorted(latencies)
            metrics = {"average": statistics.mean(times) / 1e6,
                       **{"p" + str(p): times[math.ceil(expected * p / 100) - 1] / 1e6 for p in (50, 95, 99)}}
            require(saved["successes"] == expected and saved["connections"] == raw["connections"]
                    and near(saved["elapsed_seconds"], raw["elapsed_ns"] / 1e9)
                    and near(saved["requests_per_second"], expected * 1e9 / raw["elapsed_ns"])
                    and set(saved["latency_ms"]) == set(metrics)
                    and all(near(saved["latency_ms"][k], v) for k, v in metrics.items()),
                    "actual raw KA latency/counts disagree with report")
            if phase == "measurement":
                require(saved["max_latency_ms"] == max(latencies) / 1e6
                        and saved["requests_ge_100ms"] == sum(x >= 100_000_000 for x in latencies)
                        and saved["requests_ge_1s"] == sum(x >= 1_000_000_000 for x in latencies),
                        "actual KA raw tail counters differ")
            if phase in ("warmup", "measurement"):
                h = hashlib.sha256(canonical_json(latencies)).hexdigest()
                require(h not in fingerprints, "copied KA raw latency vector")
                fingerprints.add(h)
    actual = {p.relative_to(output).as_posix() for p in output.rglob("*.json")
              if p.name in ("readiness.json", "warmup.json", "measurement.json")}
    require(actual == canonical, "missing/extra KA raw phase inventory")
    progress = [exact_json(row) for row in regular(output / "progress.jsonl").splitlines()]
    require(len(progress) == len(report["samples"]), "wrong legacy KA progress count")
    for row, saved in zip(progress, report["samples"]):
        require(row == {k: v for k, v in saved.items() if k != "order"},
                "KA progress differs from recorded pre-order sample")
    return fingerprints


def measurement(output, pair, expected_kind):
    report = read_json(output / "controlled-results.json")
    meta = report["metadata"]
    require(meta["run_id"] == pair["run_id"] and meta["run_attempt"] == pair["run_attempt"]
            and meta["rattle_commit"] == "3237c1496bb7566637d2bacf51c67d8c984d4e56"
            and meta["revisions"] == {k: pair[k] for k in ("base", "head")}
            and meta["identical_builds"] is (expected_kind == "a-a") and
            meta["binaries"]["client"] == pair["binaries"]["client"] and
            all(meta["binaries"][arm + "-" + str(i)] == pair["binaries"][arm]
                for arm in ("base", "head") for i in (1, 2)), "wrong strict measured pair identity/kind")
    host = host_record(output / "host-identity.log", pair, meta)
    require(meta["client_build_info"] == "client-build-info.log"
            and regular(output / "client-build-info.log") == (host["client_version"] + "\n").encode(),
            "strict client identity differs from measured image")
    approval = read_json(output / "measurement-approval.json")
    require(approval["kind"] == expected_kind and approval["profile"] == pair["profile"]
            and approval["binaries"] == pair["binaries"], "wrong recorded strict measurement approval")
    if pair["profile"] == "new-tcp":
        controlled_tcp.recompute(report, output)
        expected_phases = {row["logs"] + "/" + phase + ".json" for row in report["samples"]
                           for phase in ("readiness", "warmup", "measurement")}
        require({p.relative_to(output).as_posix() for p in output.rglob("*.json")
                 if p.name in ("readiness.json", "warmup.json", "measurement.json")} == expected_phases,
                "missing/extra exact raw TCP phase inventory")
        controlled_tcp.check_host_log(meta, {k: pair[k + "_tree"] for k in ("harness", "base", "head")},
                                      output / "host-identity.log")
        fingerprint = {row["raw_evidence"][phase]["latency_sha256"] for row in report["samples"]
                       for phase in ("warmup", "measurement")}
        require(len(fingerprint) == 2 * len(report["samples"]), "duplicate raw latency fingerprint")
        capacity = controlled_tcp.host_key(meta, pair["run_id"], report["samples"][0]["listener"]["sysctls"])
        require(capacity[0] != "unpooled", "unmatched strict TCP calibration host")
    else:
        fingerprint = ka_raw(report, output)
        capacity = None
    return {"host": host, "capacity": capacity}, fingerprint


def approve(current, approval, api, host_path):
    require(set(approval) == {"kind", "profile", "proof", "calibrations", "binaries"}
            and approval["kind"] in ("a-a", "a-b") and approval["profile"] == current["profile"]
            and approval["binaries"] == current["binaries"]
            and current["identical_builds"] is (approval["kind"] == "a-a"), "wrong exact fresh proof-strict approval")
    require(all(type(image["bytes"]) is int and image["bytes"] > 0 and SHA.fullmatch(image["sha256"])
                for image in approval["binaries"].values()), "invalid approved image identity")
    proof_id = descriptor(approval["proof"])
    calibrations = approval["calibrations"]
    require(isinstance(calibrations, list) and len(calibrations) == (0 if approval["kind"] == "a-a" else 2),
            "first strict A/A requires no prior calibration; A/B requires two actual strict A/A calibrations")
    ids = {proof_id["id"]}
    runs = set()
    host = host_record(host_path, current)
    with tempfile.TemporaryDirectory(prefix="strict-prior-proof-") as directory:
        validate_proof(api, proof_id, Path(directory), current=current)
    identities, fingerprints, capacity = [], set(), None
    for item in calibrations:
        require(isinstance(item, dict) and set(item) == {"proof", "measure"}, "wrong strict calibration descriptor")
        p, m = descriptor(item["proof"]), descriptor(item["measure"])
        require(p["id"] != m["id"] and not ids.intersection({p["id"], m["id"]}) and
                (p["run"], p["attempt"]) == (m["run"], m["attempt"]) and
                (m["run"], m["attempt"]) not in runs, "duplicate or unassociated strict calibration artifact/run")
        ids.update({p["id"], m["id"]})
        runs.add((m["run"], m["attempt"]))
        with tempfile.TemporaryDirectory(prefix="strict-calibration-") as directory:
            root = Path(directory)
            companion = root / "companion"
            companion.mkdir()
            pair = validate_proof(api, p, companion)
            require(pair["profile"] == current["profile"] and pair["harness"] == current["harness"]
                    and pair["harness_tree"] == current["harness_tree"] and pair["overlay"] == current["overlay"]
                    and pair["compiler"] == current["compiler"] and pair["identical_builds"]
                    and pair["binaries"]["base"] == pair["binaries"]["head"] == current["binaries"]["base"]
                    and pair["binaries"]["client"] == current["binaries"]["client"],
                    "strict calibration source/profile/base/client image differs")
            raw = root / "measurement.zip"
            run = api.fetch(m, "fang-controlled-strict-measure-" + pair["profile"] + "-" + m["attempt"], raw)
            require(run["head_sha"] == pair["harness"], "wrong strict calibration workflow association")
            raw_output = root / "measurement"
            unzip(raw, raw_output)
            if pair["profile"] == "new-tcp":
                with zipfile.ZipFile(raw) as z:
                    controlled_tcp.check_archive_phases(z, z.namelist(), read_json(raw_output / "controlled-results.json"))
            observed, found = measurement(raw_output, pair, "a-a")
            require(observed["host"] == host and not fingerprints.intersection(found) and
                    (capacity is None or capacity == observed["capacity"]),
                    "strict A/A calibrations differ by host/profile/capacity or copied raw measurements")
            capacity = observed["capacity"]
            fingerprints.update(found)
            identities.append(item)
    return {**approval, "verified_host": host, "verified_capacity": capacity}


def manual_allowed(event, repository):
    return event == "workflow_dispatch" and repository.lower() == REPO.lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pair", type=Path, required=True)
    parser.add_argument("--host", type=Path, required=True)
    parser.add_argument("--approval", type=Path, required=True)
    parser.add_argument("--postcheck", type=Path)
    args = parser.parse_args()
    pair = read_json(args.pair)
    require(manual_allowed(os.environ.get("GITHUB_EVENT_NAME", ""), os.environ.get("GITHUB_REPOSITORY", "")),
            "sampling forbidden outside same-repository manual dispatch")
    if args.postcheck is not None:
        approval = read_json(args.approval)
        actual, _ = measurement(args.postcheck, pair, approval["kind"])
        require(actual["host"] == approval["verified_host"]
                and (approval["kind"] == "a-a" or
                     canonical_json(actual["capacity"]) == canonical_json(approval["verified_capacity"])),
                "actual postmeasurement host/capacity differs from accepted calibrations")
        print("Exact raw strict measurement replay and host admission passed", flush=True)
        return
    token = os.environ.pop("STRICT_ARTIFACT_TOKEN", "")
    raw = os.environ.pop("STRICT_MEASUREMENT_APPROVAL", "").encode()
    require(0 < len(raw) <= 8192, "measurement requires independently reviewed artifact identities")
    result = approve(pair, exact_json(raw), GitHub(token), args.host)
    write_new(args.approval, canonical_json(result))
    print("Independently fetched and replayed prior strict proof/calibration artifacts; approved images matched", flush=True)


if __name__ == "__main__":
    main()
