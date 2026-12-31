#!/usr/bin/env python3
"""Dedicated comparison: proof-enabled Fang vs explicitly UNPROVED external Strike."""
import argparse
import hashlib
import importlib.util
import itertools
import json
import math
import os
from pathlib import Path
import re
import resource
import runpy
import signal
import statistics
import subprocess
import time

_READINESS_SPEC = importlib.util.spec_from_file_location(
    "strike_readiness_record", Path(__file__).resolve().with_name("readiness_record.py")
)
if _READINESS_SPEC is None or _READINESS_SPEC.loader is None:
    raise RuntimeError("readiness parser source unavailable")
READINESS = importlib.util.module_from_spec(_READINESS_SPEC)
_READINESS_SPEC.loader.exec_module(READINESS)


FRAMEWORKS = ("fang", "strike")
CLIENTS = (16, 64, 256, 1024)
WORKLOADS = ("plaintext", "json")
MODES = ("keep-alive", "new-tcp")
REQUESTS = 16384
REPETITIONS = 3
STRIKE_COMMIT = "1134bf2051928e75654ba325135c4c8cea69fc50"
STRIKE_TREE = "24d44d239cf00d05355a53bfa6d0b036bd0950a1"
STRIKE_ARCHIVE_SHA256 = "42d338929aa7d532826a47f83f337d8a761497ef7fe2f511c0f6e1a15e0a0cad"
RATTLE_COMMIT = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
LABELS = {"fang": "Fang (proof-enabled O3)", "strike": "Strike (UNPROVED external O3)"}
# The common client has one output contract. The hosted sandbox keeps this relative path to the shared harness.
HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"))


def mask(cpus):
    # This harness is single-threaded. The child sets affinity before exec;
    # PID is the actual executable, not a resident wrapper process.
    return lambda: os.sched_setaffinity(0, set(cpus))


def require_affinity(pid, cpus):
    actual = sorted(os.sched_getaffinity(pid))
    if actual != list(cpus):
        raise RuntimeError(f"unexpected CPU affinity {actual}, expected {cpus}")
    return actual


def proc(pid):
    path = Path(f"/proc/{pid}")
    stat = (path / "stat").read_text()
    fields = stat[stat.rindex(")") + 1:].split()
    values = {"ticks": int(fields[11]) + int(fields[12])}
    for line in (path / "status").read_text().splitlines():
        key, _, content = line.partition(":")
        if key in ("VmRSS", "VmHWM", "Threads"):
            value = int(content.split()[0])
            values[key] = value if key == "Threads" else value * 1024
    if not all(name in values for name in ("VmRSS", "VmHWM", "Threads")):
        raise RuntimeError("required process metrics unavailable")
    try:
        pss = next(line for line in (path / "smaps_rollup").read_text().splitlines() if line.startswith("Pss:"))
        values["Pss"] = int(pss.split()[1]) * 1024
    except (OSError, StopIteration, ValueError):
        values["Pss"] = None
    return values


def child_cpu():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def ready(server, framework, logs):
    deadline = time.monotonic() + 15
    source = logs / ("server.stdout.log" if framework == "fang" else "server.stderr.log")
    reader = READINESS.ReadinessLog(framework)
    while time.monotonic() < deadline:
        if server.poll() is not None:
            raise RuntimeError(f"server exited before ready: {server.returncode}")
        port = reader.read(source)
        if port is not None and time.monotonic() < deadline:
            return port
        time.sleep(0.01)
    raise RuntimeError("no valid server readiness line")


def backlog(port, cap):
    lines = subprocess.check_output(["ss", "-H", "-ltn", f"sport = :{port}"], text=True, timeout=5).splitlines()
    if len(lines) != 1 or lines[0].split()[0] != "LISTEN":
        raise RuntimeError("listener observation unavailable")
    observed = int(lines[0].split()[2])
    if observed != min(4096, cap):
        raise RuntimeError(f"listener Send-Q {observed}, expected {min(4096, cap)}")
    return observed


def percentile(sorted_times, fraction):
    return sorted_times[math.ceil(len(sorted_times) * fraction) - 1] / 1e6


def phase(client, port, workload, clients, per_client, batch, cpus, logs, name, server=None, ticks=None):
    command = [str(client), "-port", str(port), "-workload", workload, "-clients", str(clients),
               "-requests", str(per_client), "-batch", str(batch)]
    expected = clients * per_client
    expected_connections = clients * math.ceil(per_client / batch)
    file = logs / f"{name}.json"
    before = proc(server.pid) if server else None
    prior_cpu = child_cpu()
    with file.open("w") as out, (logs / f"{name}.stderr.log").open("w") as err:
        load = subprocess.Popen(command, stdout=out, stderr=err, preexec_fn=mask(cpus))
        try:
            if server:
                observed_affinity = require_affinity(load.pid, cpus)
            else:
                observed_affinity = list(cpus)
            code = load.wait(timeout=120)
        finally:
            if load.poll() is None:
                load.kill()
                load.wait(timeout=5)
    elapsed_cpu = child_cpu() - prior_cpu
    after = proc(server.pid) if server else None
    result = json.loads(file.read_text())
    HARNESS["check_client_result"](result, clients, per_client, batch, expected_connections, mixed=False, rated=False)
    times = sorted(result["latency_ns"])
    duration = result["elapsed_ns"] / 1e9
    errors = result["errors"]
    passed = (code == 0 and not errors and len(times) == expected and result["connections"] == expected_connections
              and not any(name in result for name in HARNESS["HEARTBEAT_FIELDS"]))  # Only a fixed rate has a heartbeat.
    data = {"status": "passed" if passed else "failed", "expected": expected,
            "validated": len(times), "errors": errors, "connections": result["connections"],
            "expected_connections": expected_connections, "exit": code, "elapsed_s": duration,
            "client_affinity": observed_affinity, "client_cpu_s": elapsed_cpu}
    if not passed:
        return data
    data.update(rps=expected / duration, p50_ms=percentile(times, .5), p95_ms=percentile(times, .95),
                p99_ms=percentile(times, .99), p999_ms=percentile(times, .999))
    if server:
        server_cpu = (after["ticks"] - before["ticks"]) / ticks
        if server_cpu < 0:
            raise RuntimeError("server CPU ticks decreased")
        frac = elapsed_cpu / duration / len(cpus)
        near = frac >= .90 if duration >= 10 / ticks and frac <= 1.10 else None
        data.update(server_before=before, server_after=after, server_cpu_s=server_cpu,
                    server_cpu_us_per_request=server_cpu * 1e6 / expected,
                    client_cpu_fraction=frac if near is not None else None, client_near_budget=near,
                    peak_rss_bytes=after["VmHWM"], current_pss_bytes=after["Pss"])
    return data


def stop_server(server, framework):
    if server.poll() is None:
        if framework == "fang":
            server.stdin.close()
        else:
            server.send_signal(signal.SIGTERM)
        try:
            code = server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
            raise RuntimeError("server stop timed out")
    else:
        code = server.returncode
    if code != 0:
        raise RuntimeError(f"server exited with {code}")


def sample(binary, client, output, framework, budget, workload, mode, clients, repetition, server_cpus, client_cpus, ticks, cap):
    output.mkdir()
    row = {"framework": framework, "proof_mode": "enabled" if framework == "fang" else "UNPROVED external",
           "budget": budget, "workload": workload, "mode": mode, "clients": clients, "repetition": repetition,
           "server_cpus": list(server_cpus), "client_cpus": list(client_cpus), "status": "failed"}
    server = None
    try:
        with (output / "server.stdout.log").open("w") as out, (output / "server.stderr.log").open("w") as err:
            server = subprocess.Popen([str(binary)], stdin=subprocess.PIPE, stdout=out, stderr=err,
                                      preexec_fn=mask(server_cpus))
        port = ready(server, framework, output)
        row["observed_server_affinity"] = require_affinity(server.pid, server_cpus)
        row["listener_send_q"] = backlog(port, cap)
        batch = 1 if mode == "new-tcp" else 16
        row["readiness"] = phase(client, port, workload, 1, 1, 1, client_cpus, output, "readiness")
        if row["readiness"]["status"] != "passed":
            raise RuntimeError("readiness request failed")
        row["warmup"] = phase(client, port, workload, clients, max(4, 1024 // clients), batch, client_cpus, output, "warmup")
        if row["warmup"]["status"] != "passed":
            raise RuntimeError("warmup requests failed")
        row["measurement"] = phase(client, port, workload, clients, REQUESTS // clients, batch, client_cpus,
                                   output, "measurement", server, ticks)
        if row["measurement"]["status"] != "passed":
            raise RuntimeError("measurement requests failed")
        require_affinity(server.pid, server_cpus)
        start = time.monotonic()
        stop_server(server, framework)
        row["shutdown_ms"] = (time.monotonic() - start) * 1000
        row["status"] = "passed"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        row["error"] = str(error)
    finally:
        if server is not None:
            if server.stdin is not None:
                server.stdin.close()
            if server.poll() is None:
                server.kill()
                server.wait(timeout=5)
        (output / "sample.json").write_text(json.dumps(row, indent=2) + "\n")
    return row


def summary(rows, metadata):
    lines = [
        "# Dedicated Fang vs Strike (UNPROVED external) comparison", "",
        "Fang uses the native proof-enabled O3 build. Strike uses the explicitly approved isolated UNPROVED O3 build.",
        "Strike's source failed the official proof checks; this is a performance diagnostic, not equivalent proof coverage or a safety claim.",
        f"Fang commit: {metadata['fang_commit']}; Strike commit: {metadata['strike_commit']}; CPU: {metadata['cpu_model']}.",
        "Three fresh process pairs per cell; medians of individual P50/P95/P99/P99.9. CPU per request uses procfs ticks.",
        "Peak RSS includes warmup; current PSS is the after-measurement snapshot. Client CPU includes process startup/exit.",
        "Shared CPUs contend; split places two disjoint CPUs each. Client near-budget is a diagnostic, not proof of server saturation.", "",
        "| Budget | Payload | Mode | Clients | Server and proof mode | Valid / expected | req/s | P50 ms | P95 ms | P99 ms | P99.9 ms | Server CPU µs/req | Peak RSS MiB | Current PSS MiB | Client CPU % | Near budget / measured |",
        "| --- | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for budget, workload, mode, clients, framework in itertools.product(metadata["placement"], WORKLOADS, MODES, CLIENTS, FRAMEWORKS):
        group = [r for r in rows if (r["budget"],r["workload"],r["mode"],r["clients"],r["framework"]) ==
                 (budget,workload,mode,clients,framework)]
        valid = [r["measurement"] for r in group if r["status"] == "passed"]
        def median(metric, scale=1, fmt=".2f"):
            values = [r.get(metric) for r in valid if r.get(metric) is not None]
            return format(statistics.median(values) * scale, fmt) if values else "n/a"
        near = sum(r.get("client_near_budget") is True for r in valid)
        measured = sum(r.get("client_near_budget") is not None for r in valid)
        lines.append(f"| {budget} | {workload} | {mode} | {clients} | {LABELS[framework]} | {len(valid)}/{REPETITIONS} | "
                     f"{median('rps',fmt='.0f')} | {median('p50_ms')} | {median('p95_ms')} | {median('p99_ms')} | "
                     f"{median('p999_ms')} | {median('server_cpu_us_per_request')} | {median('peak_rss_bytes',1/2**20)} | "
                     f"{median('current_pss_bytes',1/2**20)} | {median('client_cpu_fraction',100)} | {near}/{measured} |")
    failed = [r for r in rows if r["status"] != "passed"]
    lines += ["", f"Passed {len(rows)-len(failed)}/{len(rows)} executed samples.", ""]
    for row in failed:
        lines.append(f"- Failed {LABELS[row['framework']]} / {row['budget']} / {row['workload']} / {row['mode']} / {row['clients']} / rep {row['repetition']}: {row.get('error', 'unknown')}")
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FRAMEWORKS + ("client", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    parser.add_argument("--fang-commit", required=True)
    parser.add_argument("--rattle-commit", required=True)
    parser.add_argument("--runner-image", required=True)
    args = parser.parse_args()
    if args.rattle_commit != RATTLE_COMMIT or not re.fullmatch(r"[0-9a-f]{40}", args.fang_commit):
        raise RuntimeError("unexpected toolchain or exact Fang revision")
    args.output = args.output.resolve()
    args.output.mkdir()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 4:
        raise RuntimeError("comparison requires four runner CPUs")
    policy = {"shared": (cpus,cpus), "split_2_2": (cpus[:2],cpus[2:])}
    ticks = os.sysconf("SC_CLK_TCK")
    cap = int(Path("/proc/sys/net/core/somaxconn").read_text())
    binaries = {name: getattr(args,name).resolve() for name in FRAMEWORKS+("client",)}
    cpu_model = next((line.split(":",1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")), "unknown")
    metadata = {"fang_commit": args.fang_commit, "strike_commit": STRIKE_COMMIT, "strike_tree": STRIKE_TREE,
                "strike_archive_sha256": STRIKE_ARCHIVE_SHA256, "rattle_commit": args.rattle_commit,
                "client_version": subprocess.check_output([binaries["client"], "--version"], text=True).strip(),
                "runner_image": args.runner_image,
                "cpu_model": cpu_model, "kernel": os.uname().release, "placement": policy,
                "proof_modes": {name: LABELS[name] for name in FRAMEWORKS}, "strike_table_space": 33554432,
                "requests": REQUESTS, "repetitions": REPETITIONS, "clock_ticks": ticks,
                "expected_listener_send_q": min(4096, cap),
                "binary_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name,path in binaries.items()}}
    rows = []
    for cell, (budget, workload, mode, clients) in enumerate(itertools.product(policy, WORKLOADS, MODES, CLIENTS)):
        server_cpus, client_cpus = policy[budget]
        for repetition in range(REPETITIONS):
            order = FRAMEWORKS if (cell+repetition) % 2 == 0 else tuple(reversed(FRAMEWORKS))
            for framework in order:
                row = sample(binaries[framework], binaries["client"], args.output/f"{budget}-{workload}-{mode}-{clients}-{repetition}-{framework}",
                             framework,budget,workload,mode,clients,repetition,server_cpus,client_cpus,ticks,cap)
                rows.append(row)
                print({key: value for key,value in row.items() if key not in ("readiness","warmup","measurement")}, flush=True)
                (args.output/"results.json").write_text(json.dumps({"metadata":metadata,"samples":rows},indent=2)+"\n")
    report = summary(rows,metadata)
    (args.output/"summary.md").write_text(report)
    print(report)
    return 0 if all(row["status"] == "passed" for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
