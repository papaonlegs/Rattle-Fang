"""Repeated paired mixed HTTP/1.1 measurements with direct loopback peers."""
import argparse
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import platform
import ssl
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("mixed_peer", HERE / "peer.py")
peer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(peer)
transport = peer.transport
BIN = HERE.parents[1] / "bazel-bin/bench/mixed"

# Server entry, client action. Reverse order each round within each pair.
FIXED = {
    "fixed-health": (("control", "health"), ("fixed", "health")),
    "fixed-login": (("fixed", "inline"), ("fixed", "delayed")),
}
READY = {
    "ready-health": (("bare", "health"), ("ready", "health")),
    "ready-login": (("ready", "inline"), ("ready", "delayed")),
    "download": (("ready", "default"), ("ready", "typed")),
    "continue": (("ready", "refuse"), ("ready", "accept")),
    "admission-probe": (("probe", "refuse"), ("probe", "accept")),
    "prefix-probe": (("probe", "no-expect"), ("probe", "prefix")),
}


def samples(protocol, baseline):
    if protocol == "tls":
        return READY
    before = {"ordinary": (("baseline", "health"), ("control", "health"))} if baseline else {}
    return {**before, **FIXED, **READY}


def percentiles(name, times):
    values = sorted(times)
    return {f"{name}_p{label}_us": values[math.ceil(q * len(values) / 1000) - 1] / 1000
            for label, q in (("50", 500), ("99", 990), ("999", 999))}


def diagnostic(protocol, action, report, wall):
    fields = report.split()
    assert len(fields) == 5 and fields[0] == b"COUNTERS", report
    reads, consumed, jobs, busy = map(int, fields[1:])
    expected = 0 if action == "refuse" else len(peer.UPLOAD)
    assert jobs == peer.GROUPS and consumed == expected * jobs
    assert 0 < busy <= wall
    metrics = dict(worker_jobs=jobs, worker_occupied_ns=busy, worker_occupied_pct=100 * busy / wall,
                   worker_us_per_job=busy / (1000 * jobs), sink_bytes_per_upload=consumed / jobs)
    if protocol == "tcp":
        health = (peer.SHORT * peer.GROUPS + transport.WARMUP) * len(peer.HEALTH)
        heads = jobs * len(peer.head(action))
        assert reads == health + heads + consumed, (reads, health, heads, consumed)
        metrics.update(socket_input_bytes=reads, upload_read_bytes_per_job=(reads - health) / jobs,
                       upload_body_read_bytes_per_job=(reads - health - heads) / jobs)
    else:
        assert reads == 0
    return metrics


def measurements(short, other, action, cpu, rss):
    start = min(t for t, _ in short + other)
    end = max(t for _, t in short + other)
    wall = end - start
    count = len(short) + len(other)
    assert len(short) == peer.GROUPS * peer.SHORT
    assert len(other) == (0 if action == "health" else peer.GROUPS)
    assert all(t > s for s, t in short + other)
    values = dict(requests=count, errors=0, wall_ns=wall, server_cpu_ns=cpu, peak_rss_kib=rss,
                  requests_per_second=count * 1e9 / wall, server_cpu_us_per_request=cpu / (count * 1000),
                  health_requests_per_second=len(short) * 1e9 / wall,
                  **percentiles("health", [t - s for s, t in short]))
    if other:
        overlap = [t - s for i, (s, t) in enumerate(short)
                   if s < other[i // peer.SHORT][1] and t > other[i // peer.SHORT][0]]
        assert overlap, "no concurrent requests"
        values.update(overlapping_health_requests=len(overlap),
                      **percentiles("overlap", overlap),
                      **percentiles("background", [t - s for s, t in other]))
        if action in ("default", "typed") or action in peer.UPLOAD_CASES:
            size = peer.DOWNLOAD if action in ("default", "typed") else len(peer.UPLOAD)
            if action == "refuse":
                size = 0
            values.update(payload_bytes_per_transfer=size, payload_mib_per_second=(
                size * len(other) * 1e9 / (wall * 1024 * 1024)))
    spans = {name: [[s - start, t - start] for s, t in series]
             for name, series in (("health", short), ("background", other))}
    return values, spans


def sample(protocol, mode, action, credentials, baseline):
    tls, files = credentials if protocol == "tls" else (None, [])
    if mode == "baseline":
        command = [baseline / "control"]
    elif mode == "control":
        command = [BIN / "control"]
    else:
        command = [BIN / protocol, mode, *files]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as process:
        try:
            server = transport.Server(process, tls)
            for _ in range(transport.WARMUP):
                peer.request(server, "health", peer.HEALTH)
            before, _, _ = transport.snapshot(process)
            short, other = peer.run(server, action)
            after, rss, _ = transport.snapshot(process)
            assert before.keys() == after.keys(), "thread set changed"
            cpu = {key: after[key] - before[key] for key in before}
            assert min(cpu.values()) >= 0 and sum(cpu.values()) > 0
            process.stdin.write(b"q")
            assert process.wait(timeout=15) == 0
            report = process.stdout.read()
            values, spans = measurements(short, other, action, sum(cpu.values()), rss)
            if mode == "probe":
                values.update(diagnostic(protocol, action, report, values["wall_ns"]))
            else:
                assert not report, report
            return dict(metrics=values, spans_ns=spans, thread_cpu_ns=cpu)
        finally:
            if process.poll() is None:
                process.kill()


def summary(cells, rounds, protocols, baseline):
    results = []
    for protocol in protocols:
        for case, pair in samples(protocol, baseline).items():
            groups = [[cells[protocol, case, arm, n] for n in range(rounds)] for arm in (0, 1)]
            names = groups[0][0].keys()
            assert all(sample.keys() == names for group in groups for sample in group)
            metrics = {}
            for name in names:
                left, right = [[record[name] for record in group] for group in groups]
                metric = {"left": transport.stats(left), "right": transport.stats(right)}
                if min(left) > 0:
                    delta = [100 * (y / x - 1) for x, y in zip(left, right)]
                    metric.update(paired_percent=delta, differences=transport.stats(delta))
                metrics[name] = metric
            results.append(dict(protocol=protocol, case=case, arms=pair, metrics=metrics))
    assert len(cells) == len(results) * rounds * 2
    return results


def write_table(destination, results):
    rows = ["# Mixed HTTP/1.1 timing medians", "",
            "Each cell lists the left and right arms. Latencies are in µs. "
            "The raw intervals and per-round differences accompany this table.", "",
            "| Protocol | Pair | Arms | RPS | CPU µs/req | Health p99 | Health p99.9 | Overlap p99 | "
            "Other p99 | KiB RSS | MiB/s | Worker % | Read B/job | Sink B/job |",
            "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for record in results:
        names = ["-".join(arm) for arm in record["arms"]]
        fields = [record["protocol"], record["case"], " / ".join(names)]
        for key in ("requests_per_second", "server_cpu_us_per_request", "health_p99_us", "health_p999_us",
                    "overlap_p99_us", "background_p99_us", "peak_rss_kib", "payload_mib_per_second",
                    "worker_occupied_pct", "upload_read_bytes_per_job", "sink_bytes_per_upload"):
            metric = record["metrics"].get(key)
            fields.append(" / ".join(f"{metric[arm]['median']:.2f}" for arm in ("left", "right"))
                          if metric else "—")
        rows.append("| " + " | ".join(fields) + " |")
    destination.write_text("\n".join(rows) + "\n")


def inputs(protocols, baseline):
    binary = {}
    targets = {name: BIN / name for name in (["control"] if "tcp" in protocols else []) + protocols}
    if baseline:
        targets["baseline"] = baseline / "control"
    for name, path in targets.items():
        ledger = path.with_suffix(".verdict.axioms")
        expected = set()
        if name == "tls":
            expected = {"fang_https_openssl::ffi::fang_https_" + method for method in (
                "context", "context_close", "session", "session_close", "handshake", "read", "write", "shutdown")}
        content = ledger.read_text() if os.path.lexists(ledger) else ""
        names = {line.split()[1].rstrip(",") for line in content.splitlines() if line.startswith("axiom ")}
        assert names == expected and (name == "tls" or not content), (name, names)
        binary[name] = dict(sha256=hashlib.sha256(path.read_bytes()).hexdigest(), imports=sorted(names))
    if baseline:
        revision = (baseline / "revision").read_text().strip()
        assert len(revision) == 40 and all(c in "0123456789abcdef" for c in revision)
        binary["baseline"]["revision"] = revision
        for filename in ("ordinary.rt", "control.rt", "BUILD.bazel"):
            assert (baseline / filename).read_bytes() == (HERE / filename).read_bytes()
    files = [*HERE.glob("*.rt"), *HERE.glob("*.py"), HERE / "BUILD.bazel",
             HERE.parent / "measure.py", HERE.parents[1] / "tests/https_integration.py"]
    digests = {str(f.relative_to(HERE.parents[1])): hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip()
    return dict(binary=binary, harness=digests, revision=revision, kernel=platform.platform(),
        rattle=os.environ.get("RATTLE_COMMIT"), github_run=os.environ.get("GITHUB_RUN_ID"),
        github_attempt=os.environ.get("GITHUB_RUN_ATTEMPT"),
        affinity=sorted(os.sched_getaffinity(0)), python=platform.python_version(), client_tls=ssl.OPENSSL_VERSION,
        client_tcp_nodelay=True, rounds_order="alternating", groups=peer.GROUPS,
        health_per_group=peer.SHORT, warmup=transport.WARMUP)


def main():
    if not __debug__:
        raise RuntimeError("Python assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=4, choices=range(2, 13, 2))
    parser.add_argument("--transport", choices=("both", "tcp", "tls"), default="both")
    parser.add_argument("--baseline", type=Path, help="directory with the matched TCP control built against earlier Fang")
    args = parser.parse_args()
    protocols = ["tcp", "tls"] if args.transport == "both" else [args.transport]
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    if args.baseline and "tcp" not in protocols:
        parser.error("--baseline needs TCP")
    metadata = dict(inputs(protocols, args.baseline), rounds=args.rounds, transports=protocols)
    (out / "inputs.json").write_text(json.dumps(metadata, indent=2) + "\n")
    cells = {}
    with tempfile.TemporaryDirectory() as temp, (out / "samples.jsonl").open("x") as raw:
        credentials = None
        if "tls" in protocols:
            root, _, chains, keys, _, _, _ = transport.peer.credentials(Path(temp))
            context = ssl.create_default_context(cafile=str(root))
            context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_3
            context.set_alpn_protocols(["http/1.1"])
            credentials = context, [chains[0], keys[0]]
        for repeat in range(args.rounds):
            for protocol in protocols:
                for case, pair in samples(protocol, args.baseline).items():
                    for index, arm in enumerate((1, 0) if repeat % 2 else (0, 1)):
                        mode, action = pair[arm]
                        identity = dict(protocol=protocol, case=case, mode=mode, action=action,
                                        arm=arm, round=repeat, order=index)
                        print(json.dumps(identity), flush=True)
                        try:
                            record = sample(protocol, mode, action, credentials, args.baseline)
                        except Exception as error:
                            raw.write(json.dumps(dict(identity, errors=1, exception=type(error).__name__)) + "\n")
                            raise
                        raw.write(json.dumps(dict(identity, **record), allow_nan=False) + "\n")
                        raw.flush()
                        cells[protocol, case, arm, repeat] = record["metrics"]
    results = summary(cells, args.rounds, protocols, args.baseline)
    data = dict(metadata, comparisons=results, samples=len(cells), errors=0)
    (out / "summary.json").write_text(json.dumps(data, allow_nan=False, indent=2) + "\n")
    write_table(out / "summary.md", results)


if __name__ == "__main__":
    main()
