"""Matched default JSON codec and candidate-only 1 MiB HTTP/1 profiles."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys

# Reuse the repository's existing procfs, readiness and metadata helpers.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run

MIB = 1024 * 1024
REPETITIONS = 6
BATCH = 100
CLIENT_TIMEOUT = 240


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def payload(route, size, pattern):
    if route == "nodes":
        if size != MIB or pattern != "indexed":
            raise ValueError("invalid indexed cell")
        array = b"[" + b",".join([b"0"] * 8191) + b"]"
        data = array + b" " * (size - len(array))
        if json.loads(data) != [0] * 8191:
            raise ValueError("independent JSON index fixture mismatch")
        return data, b"8191", 8191
    prefix, suffix = (b'{"text":"', b'"}') if route == "record" else (b'"', b'"')
    available = size - len(prefix) - len(suffix)
    if available < 0:
        raise ValueError("invalid document size")
    # Fang emits six-digit lowercase control escapes, quote and backslash
    # escapes. Choose only the canonical subset shared with the stdlib oracle.
    if pattern == "escaped":
        block = b"\\u0001\\\"\\\\x"
    elif pattern == "printable":
        block = b"x"
    else:
        raise ValueError("invalid string pattern")
    count, remainder = divmod(available, len(block))
    data = prefix + block * count + b"x" * remainder + suffix
    decoded = json.loads(data)
    expected = json.dumps(decoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(data) != size or expected != data:
        raise ValueError("independent canonical JSON fixture mismatch")
    value = decoded["text"] if route == "record" else decoded
    return data, expected, len(value.encode("utf-8"))


def cells():
    small = [(route, size, variant, clients, 16384 if size == 512 else 4096)
             for route in ("record", "string") for size in (512, 8192)
             for variant in ("printable", "escaped") for clients in (1, 16, 64)]
    big = [(route, MIB, variant, clients, 512)
           for route in ("record", "string") for variant in ("printable", "escaped")
           for clients in (1, 2, 4, 8)]
    big += [("nodes", MIB, "indexed", clients, 512) for clients in (1, 2, 4, 8)]
    for repetition in range(1, REPETITIONS + 1):
        for cell in small if repetition % 2 else reversed(small):
            yield repetition, "paired-default", cell, ("base", "head") if repetition % 2 else ("head", "base")
        for cell in big if repetition % 2 else reversed(big):
            yield repetition, "candidate-only-large", cell, ("large-head",)


def validate_raw(raw, code, clients, count):
    if count % clients:
        raise ValueError("nonintegral request count")
    times = raw["latency_ns"]
    errors = raw["errors"]
    expected_connections = clients * math.ceil((count // clients) / BATCH)
    if (type(raw["elapsed_ns"]) is not int or raw["elapsed_ns"] <= 0
            or not isinstance(times, list) or not all(type(t) is int and t > 0 for t in times)
            or not isinstance(errors, list) or not all(isinstance(error, str) for error in errors)
            or type(raw["connections"]) is not int or raw["connections"] < 0
            or len(times) + len(errors) > count):
        raise ValueError("invalid client metric or accounting")
    result = {
        "successes": len(times), "errors": len(errors),
        "unattempted": count - len(times) - len(errors),
        "connections": raw["connections"], "expected_connections": expected_connections,
        "client_exit_code": code, "elapsed_seconds": raw["elapsed_ns"] / 1e9,
    }
    if code or errors or len(times) != count or raw["connections"] != expected_connections:
        return result, None
    if type(raw.get("cpu_ns")) is not int or raw["cpu_ns"] <= 0:
        result["metric_error"] = "client CPU delta unavailable or below resolution"
        return result, None
    times = sorted(times)
    metrics = {
        "rps": count * 1e9 / raw["elapsed_ns"],
        "client_cpu_us_per_request": raw["cpu_ns"] / 1000 / count,
        **{f"p{p}_ms": times[math.ceil(count * p / 100) - 1] / 1e6 for p in (50, 95, 99)},
    }
    return result, metrics


def phase(client, port, route, request, response, clients, count, path, pid, env):
    command = [str(client), "-port", str(port), "-workload", "json-profile",
               "-profile-path", "/" + route, "-profile-request", str(request),
               "-profile-response", str(response), "-clients", str(clients),
               "-requests", str(count // clients), "-batch", str(BATCH)]
    before = run.cpu_snapshot(pid)
    with path.with_suffix(".json").open("w") as out, path.with_suffix(".stderr.log").open("w") as err:
        completed = subprocess.run(command, stdout=out, stderr=err, env=env, timeout=CLIENT_TIMEOUT)
    after = run.cpu_snapshot(pid)
    raw = json.loads(path.with_suffix(".json").read_text())
    accounting, metrics = validate_raw(raw, completed.returncode, clients, count)
    return accounting, metrics, before, after


def sample(binary, client, route, request, response, clients, count, logs, env, warmup):
    logs.mkdir()
    with (logs / "server.stdout.log").open("w") as stdout, (logs / "server.stderr.log").open("w") as stderr:
        server = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=stdout, stderr=stderr, env=env)
        metrics = None
        row = {}
        try:
            port = run.await_port(server, logs / "server.stdout.log")
            accounting, warm, _, _ = phase(client, port, route, request, response, clients, warmup,
                                            logs / "warmup", server.pid, env)
            row["warmup"] = accounting
            if warm is None:
                raise RuntimeError("warmup had errors or wrong connection count")
            ready = run.peak_rss(server.pid)
            accounting, metrics, before, after = phase(client, port, route, request, response, clients, count,
                                                        logs / "measured", server.pid, env)
            row["measurement"] = accounting
            peak = run.peak_rss(server.pid)
            if metrics is None:
                raise RuntimeError("measured sample had errors, missing requests or wrong connection count")
            if before is None or after is None or after[0] <= before[0] or after[1] <= before[1]:
                raise RuntimeError("server CPU window unavailable or below clock tick resolution")
            if ready["value"] is None or peak["value"] is None or peak["value"] < ready["value"]:
                raise RuntimeError("server peak RSS unavailable")
            hz = os.sysconf("SC_CLK_TCK")
            ticks = after[0] - before[0]
            row["server_cpu_window"] = {"ticks": ticks, "hz": hz, "seconds": after[1] - before[1],
                                        "scope": "server process across entire measured client subprocess"}
            row["metrics"] = {**metrics, "server_cpu_us_per_request": ticks * 1e6 / hz / count,
                              "server_peak_rss_mib": peak["value"] / MIB,
                              "server_warmed_hwm_mib": ready["value"] / MIB,
                              "server_peak_growth_mib": (peak["value"] - ready["value"]) / MIB}
            row["status"] = "passed"
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, KeyError, TypeError) as error:
            row["status"] = "failed"
            row["failure"] = str(error)
        finally:
            if server.stdin is not None:
                server.stdin.close()
            try:
                status = server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                status = server.wait(timeout=10)
                row["status"] = "failed"
                row["failure"] = "server shutdown timeout"
            row["server_exit_code"] = status
            if status != 0:
                row["status"] = "failed"
                row.setdefault("failure", "server nonzero exit")
    return row


def verify_identity(base, head):
    if not all(re.fullmatch(r"[0-9a-f]{40}", value) for value in (base, head)) or base == head:
        raise ValueError("need distinct full source revisions")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != head:
        raise ValueError("unexpected checked-out harness")


def summarize(report):
    rows = report["samples"]
    lines = ["# JSON codec HTTP/1 diagnostic", "", 
             f"Status: **{report['status']}**; {len(rows)}/{report['expected_samples']} sample records.",
             "", "Matched default small requests use the same fixture and client on both revisions.",
             "Large 1 MiB rows are candidate-only, not a comparison or memory guarantee.", ""]
    groups = {}
    for row in rows:
        key = (row["scope"], row["route"], row["bytes"], row["pattern"], row["clients"])
        groups.setdefault(key, []).append(row)
    lines += ["| Scope | Route | Encoded bytes | Payload | Clients | Arm | RPS | P99 ms | Server CPU µs/req | Client CPU µs/req | Peak RSS MiB |",
              "| --- | --- | ---: | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |"]
    names = ("rps", "p99_ms", "server_cpu_us_per_request", "client_cpu_us_per_request", "server_peak_rss_mib")
    pairs = []
    for key, group in sorted(groups.items()):
        scope, route, size, variant, clients = key
        for arm in (("base", "head") if scope == "paired-default" else ("large-head",)):
            samples = [r for r in group if r["arm"] == arm]
            if len(samples) != REPETITIONS or any(r["status"] != "passed" for r in samples):
                continue
            values = [statistics.median(r["metrics"][name] for r in samples) for name in names]
            lines.append(f"| {scope} | {route} | {size} | {variant} | {clients} | {arm} | "
                         + " | ".join(f"{value:.3f}" for value in values) + " |")
        if scope == "paired-default" and len(group) == 2 * REPETITIONS and all(r["status"] == "passed" for r in group):
            indexed = {(r["repetition"], r["arm"]): r for r in group}
            if len(indexed) != 2 * REPETITIONS:
                raise ValueError("duplicate paired sample")
            changes = {name: [100 * (indexed[n, "head"]["metrics"][name] /
                                     indexed[n, "base"]["metrics"][name] - 1)
                              for n in range(1, REPETITIONS + 1)] for name in names}
            pairs.append({"route": route, "encoded_bytes": size, "payload": variant, "clients": clients,
                          "paired_percent_changes": changes,
                          "median_percent_change": {name: statistics.median(v) for name, v in changes.items()}})
    report["paired_default"] = pairs
    lines += ["", "All per-repetition paired deltas, raw client timings, error counts, CPU windows and warmed high-water marks are in the artifacts.",
              "Peak memory is process VmHWM, including warmup; request aggregate admission is not a JSON allocation quota.",
              "Do not interpret failed or incomplete samples as a performance comparison."]
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    verify_identity(args.base, args.head)
    output = args.output.resolve()
    output.mkdir(exist_ok=True)
    binaries = {name: (args.bin_dir / name).resolve() for name in ("base", "head", "large-head", "client")}
    affinity = sorted(os.sched_getaffinity(0))
    env = dict(os.environ, GOMAXPROCS=str(len(affinity)))
    report = {"base": args.base, "head": args.head, "status": "incomplete", "samples": [],
              "metadata": run.metadata(affinity, binaries, output),
              "binary_sha256": {name: digest(path) for name, path in binaries.items()},
              "default": {"workers": 64, "request_response_cap": 65536, "aggregate_transport_budget": None},
              "large": {"workers": 8, "request_response_cap": MIB, "aggregate_transport_budget": 8 * MIB},
              "cpu_scope": "shared runner affinity; client CPU is the generator's measured process window",
              "optimization": "pinned rattle_binary o3=True"}
    plan = list(cells())
    report["expected_samples"] = sum(len(arms) for _, _, _, arms in plan)
    fixtures = output / "fixtures"
    fixtures.mkdir()
    prepared = {}
    for repetition, scope, cell, arms in plan:
        route, size, pattern, clients, count = cell
        key = route, size, pattern
        if key not in prepared:
            data, expected, decoded_count = payload(*key)
            stem = f"{route}-{size}-{pattern}"
            request = fixtures / f"{stem}.request"
            response = fixtures / f"{stem}.response"
            request.write_bytes(data)
            response.write_bytes(expected)
            prepared[key] = (request, response, decoded_count, digest(request), digest(response))
        request, response, decoded_count, request_sha, response_sha = prepared[key]
        for arm in arms:
            logs = output / f"{scope}-{route}-{size}-{pattern}-c{clients}-r{repetition}-{arm}"
            row = {"scope": scope, "route": route, "bytes": size, "pattern": pattern, "clients": clients,
                   "repetition": repetition, "arm": arm, "expected_requests": count,
                   "request_sha256": request_sha, "response_sha256": response_sha,
                   "response_bytes": response.stat().st_size, "decoded_bytes_or_nodes": decoded_count}
            row.update(sample(binaries[arm], binaries["client"], route, request, response, clients, count,
                              logs, env, 512 if scope == "paired-default" else 32))
            report["samples"].append(row)
            print(f"{logs.name}: {row['status']}", flush=True)
            (output / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    report["status"] = "passed" if (len(report["samples"]) == report["expected_samples"]
                                    and all(row["status"] == "passed" for row in report["samples"])) else "failed"
    (output / "summary.md").write_text(summarize(report))
    (output / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    if report["status"] != "passed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
