#!/usr/bin/env python3
"""Compare matched WebSocket routes on the exact same hosted Linux runner."""
import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import statistics
import subprocess
import time

FRAMEWORKS = ("fang", "gin", "axum")
CLIENTS = (64, 256, 1024)
REPETITIONS = 3
SERVER_TIMEOUT = 15
SAMPLE_TIMEOUT = 150


def wait_ready(process, stdout):
    end = time.monotonic() + SERVER_TIMEOUT
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"server exited before ready: {process.returncode}")
        text = stdout.read_text()
        match = re.fullmatch(r"READY (\d+)\s*", text)
        if match and 1 <= int(match.group(1)) <= 65535:
            return int(match.group(1))
        time.sleep(0.02)
    raise RuntimeError("no valid server readiness line")


def affinity_string(cpus):
    return ",".join(str(cpu) for cpu in cpus)


def parse_affinity(raw):
    cpus = set()
    for part in raw.split(","):
        if "-" in part:
            first, last = map(int, part.split("-"))
            cpus.update(range(first, last + 1))
        else:
            cpus.add(int(part))
    return cpus


def placement(cpus):
    if len(cpus) != 4:
        raise RuntimeError("matched policy requires four runner CPUs")
    return {"shared": (cpus, cpus), "split_2_2": (cpus[:2], cpus[2:])}


def listener_backlog(port):
    command = ["ss", "-H", "-ltn", f"sport = :{port}"]
    text = subprocess.check_output(command, text=True, timeout=5).strip().splitlines()
    if len(text) != 1:
        raise RuntimeError("could not identify unique listening socket")
    fields = text[0].split()
    if len(fields) < 4 or fields[0] != "LISTEN":
        raise RuntimeError("unexpected listener observation")
    return int(fields[2])


def stop(process, name):
    if process.stdin and not process.stdin.closed:
        process.stdin.close()
    try:
        code = process.wait(timeout=SERVER_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise RuntimeError(f"{name} did not terminate")
    if code != 0:
        raise RuntimeError(f"{name} exited with {code}")


def sample(binary, client, output, framework, budget, repetition, clients, server_cpus, client_cpus, ticks, backlog,
           *, echo_case=None):
    output.mkdir()
    ready = output / "shutdown.ready"
    report_file = output / "report.json"
    server_output = output / "server.stdout.log"
    env = {**os.environ, "GOMAXPROCS": str(len(server_cpus)), "TOKIO_WORKER_THREADS": str(len(server_cpus))}
    row = {
        "Framework": framework, "Budget": budget, "Repetition": repetition,
        "Sessions": clients, "RequestedServerCPUs": list(server_cpus),
        "RequestedClientCPUs": list(client_cpus), "Status": "failed",
    }
    server = None
    load = None
    try:
        with server_output.open("wb") as out, (output / "server.stderr.log").open("wb") as log:
            server = subprocess.Popen(["taskset", "-c", affinity_string(server_cpus), str(binary)],
                                      stdout=out, stderr=log, stdin=subprocess.PIPE, env=env)
        port = wait_ready(server, server_output)
        observed = listener_backlog(port)
        row["ListenerSendQ"] = observed
        if observed != backlog:
            raise RuntimeError(f"listener Send-Q {observed}, expected {backlog}")
        env["GOMAXPROCS"] = str(len(client_cpus))
        extra = [] if echo_case is None else ["-echo-case", echo_case]
        with (output / "client.stdout.log").open("wb") as out, (output / "client.stderr.log").open("wb") as log:
            load = subprocess.Popen(["taskset", "-c", affinity_string(client_cpus), str(client),
                                     "-port", str(port), "-pid", str(server.pid), "-clients", str(clients),
                                     "-ticks", str(ticks), "-server-cpus", str(len(server_cpus)),
                                     "-client-cpus", str(len(client_cpus)), "-output", str(report_file),
                                     "-ready", str(ready), *extra], stdout=out, stderr=log, stdin=subprocess.PIPE, env=env)
        deadline = time.monotonic() + SAMPLE_TIMEOUT
        while not ready.exists() and load.poll() is None:
            if time.monotonic() >= deadline:
                raise RuntimeError("client did not reach shutdown checkpoint")
            if server.poll() is not None:
                raise RuntimeError("server exited before shutdown checkpoint")
            time.sleep(0.05)
        if not ready.exists():
            raise RuntimeError("client failed before shutdown checkpoint")
        # Initiate the server stop and allow the same client to observe every session.
        shutdown = time.monotonic()
        server.stdin.close()
        load.stdin.write(b"\n")
        load.stdin.flush()
        stop(load, "client")
        stop(server, "server")
        row["ShutdownWallSeconds"] = time.monotonic() - shutdown

        result = json.loads(report_file.read_text())
        if result["Status"] != "passed":
            raise RuntimeError(result["Error"])
        if parse_affinity(result["ReadyServer"]["Affinity"]) != set(server_cpus):
            raise RuntimeError("server affinity changed")
        if parse_affinity(result["ReadyClient"]["Affinity"]) != set(client_cpus):
            raise RuntimeError("client affinity changed")
        row["Status"] = "passed"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        row["Error"] = str(error)
    finally:
        if load is not None and load.poll() is None:
            load.kill()
            load.wait()
        if server is not None and server.poll() is None:
            try:
                stop(server, "server")
            except (OSError, RuntimeError, subprocess.SubprocessError):
                if server.poll() is None:
                    server.kill()
                    server.wait()
        if report_file.exists():
            row["Metrics"] = json.loads(report_file.read_text())
        (output / "sample.json").write_text(json.dumps(row, indent=2) + "\n")
    return row


def median(values):
    return statistics.median(values)


def summarize(rows, metadata):
    lines = [
        "# Matched WebSocket diagnostics",
        "",
        f"Commit: {metadata['commit']}; CPU: {metadata['cpu_model']}.",
        "",
        "Median of three fresh process pairs. P99 is the median of per-sample nearest-rank P99 values.",
        "CPU percentages are utilization relative to each process's assigned logical CPUs, not total machine CPU.",
        "The one-second idle phase uses current process RSS; peak RSS includes all earlier phases.",
        "Client CPU near-budget is a diagnostic flag (>=90%), not proof of saturation. No throughput threshold.",
        "",
        "| Budget | Sessions | Server | Phase | Valid samples | Median ops/s | P50 ms | P95 ms | P99 ms | Server CPU % | Client CPU % | Client near-budget/measured runs | Server RSS MiB | Server peak RSS MiB | Threads |",
        "| --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for budget, clients, framework in itertools.product(metadata["placement"], CLIENTS, FRAMEWORKS):
        group = [r for r in rows if r["Budget"] == budget and r["Sessions"] == clients and r["Framework"] == framework and r["Status"] == "passed"]
        for name in ("upgrade", "idle", "mixed_http", "text", "binary", "ping"):
            phases = [p for r in group for p in r["Metrics"]["Phases"] if p["Name"] == name]
            if not phases:
                lines.append(f"| {budget} | {clients} | {framework} | {name} | 0 | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a | n/a |")
                continue
            value = lambda key: median([p[key] for p in phases])
            def cpu_pct(key):
                values = [p[key] for p in phases if p[key] is not None]
                return f'{median(values)*100:.1f}' if values else 'n/a'
            rss = median([p["ServerAfter"]["RSS"] for p in phases]) / 2**20
            peak = median([p["ServerAfter"]["PeakRSS"] for p in phases]) / 2**20
            threads = median([p["ServerAfter"]["Threads"] for p in phases])
            timings = "n/a | n/a | n/a | n/a" if name == "idle" else f"{value('RPS'):.1f} | {value('P50NS')/1e6:.3f} | {value('P95NS')/1e6:.3f} | {value('P99NS')/1e6:.3f}"
            lines.append(f"| {budget} | {clients} | {framework} | {name} | {len(phases)} | {timings} | {cpu_pct('ServerCPUFraction')} | {cpu_pct('ClientCPUFraction')} | {sum(p['ClientNearBudget'] is True for p in phases)}/{sum(p['ClientNearBudget'] is not None for p in phases)} | {rss:.3f} | {peak:.3f} | {threads:g} |")
    lines += ["", "## Lifecycle", "",
              "| Budget | Sessions | Server | Valid samples | Going-away close frames | Abrupt closes | Invalid/timeout | Median stop wall ms |",
              "| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |"]
    for budget, clients, framework in itertools.product(metadata["placement"], CLIENTS, FRAMEWORKS):
        group = [r for r in rows if r["Budget"] == budget and r["Sessions"] == clients and r["Framework"] == framework and r["Status"] == "passed"]
        if group:
            count = lambda key: sum(r["Metrics"][key] for r in group)
            lines.append(f"| {budget} | {clients} | {framework} | {len(group)} | {count('ShutdownGoingAway')} | {count('ShutdownAbrupt')} | {count('ShutdownInvalid')} | {median([r['ShutdownWallSeconds'] for r in group])*1000:.2f} |")
    failures = [r for r in rows if r["Status"] != "passed"]
    lines += ["", f"Passed {len(rows)-len(failures)}/{len(rows)} samples.", ""]
    for row in failures:
        lines.append(f"- Failed {row['Framework']} / {row['Budget']} / {row['Sessions']} / repetition {row['Repetition']}: {row.get('Error', 'unknown')}")
    return "\n".join(lines)+"\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in FRAMEWORKS + ("client", "output"):
        parser.add_argument("--"+name, type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir()
    cpus = sorted(os.sched_getaffinity(0))
    policy = placement(cpus)
    ticks = os.sysconf("SC_CLK_TCK")
    backlog = min(4096, int(Path("/proc/sys/net/core/somaxconn").read_text()))
    sources = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    model = next((line.split(":",1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines() if line.startswith("model name")), "unknown")
    binaries = {name: getattr(args,name).resolve() for name in FRAMEWORKS+("client",)}
    metadata = {
        "commit": sources, "cpu_model": model, "placement": policy, "clock_ticks": ticks,
        "expected_listener_send_q": backlog, "kernel": os.uname().release, "runner_image": os.environ.get("ImageVersion"),
        "binaries_sha256": {name: hashlib.sha256(path.read_bytes()).hexdigest() for name,path in binaries.items()},
        "go_version": subprocess.check_output(["go","version"],text=True).strip(),
        "rust_version": subprocess.check_output(["rustc","+1.100.1","--version"],text=True).strip(),
        "rattle_commit": os.environ["RATTLE_COMMIT"],
        "toolchain_bazel": subprocess.check_output(["bazel","--version"],text=True).strip(),
        "go_checksums": (Path(__file__).parent/"gin"/"go.sum").read_text(),
        "cargo_lock_sha256": hashlib.sha256((Path(__file__).parent/"axum"/"Cargo.lock").read_bytes()).hexdigest(),
    }
    rows = []
    for budget, (server, client) in policy.items():
        for clients in CLIENTS:
            for repetition in range(REPETITIONS):
                order = FRAMEWORKS[repetition:] + FRAMEWORKS[:repetition]
                for name in order:
                    row = sample(binaries[name], binaries["client"], args.output/f"{budget}-{clients}-{repetition}-{name}", name, budget, repetition, clients, server, client, ticks, backlog)
                    rows.append(row)
                    print({key:value for key,value in row.items() if key != "Metrics"},flush=True)
                    (args.output/"results.json").write_text(json.dumps({"metadata":metadata,"samples":rows},indent=2)+"\n")
    summary = summarize(rows,metadata)
    (args.output/"comparison.md").write_text(summary)
    print(summary)
    return 0 if all(row["Status"]=="passed" for row in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
