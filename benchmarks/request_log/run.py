#!/usr/bin/env python3
"""Compare a plain server with an inline counting log sink, or with an active CORS policy, using one proof-enabled binary."""
import argparse
import http.client
import json
import os
from pathlib import Path
import runpy
import subprocess

# Reuse the canonical request generator and measured-window helpers, without
# altering the ordinary benchmark workload or its trusted matrix selection.
HARNESS = runpy.run_path(str(Path(__file__).resolve().parents[1] / "run.py"))
REQUESTS = 16384
REPETITIONS = 4
CLIENTS = (16, 64, 256)
REFERENCE = "disabled"
SINKS = {"enabled": "inline relaxed counting sink (no output on serving path)",
         "cors": "none; the arm answers every request with Access-Control-Allow-Origin: *"}


def require_policy(port, workload, arm):
    """The arm's responses have the CORS field exactly if it has the policy."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("GET", "/" + workload, headers={"Connection": "close"})
        response = connection.getresponse()
        response.read()
        allowed = response.headers.get_all("Access-Control-Allow-Origin")
    finally:
        connection.close()
    if response.status != 200 or allowed != (["*"] if arm == "cors" else None):
        raise RuntimeError("the arm does not have its CORS policy")


def sample(server_binary, client, output, env, arm, workload, mode, clients, repetition, calibration):
    logs = output / f"{workload}-{mode}-{clients}-{repetition}-{arm}"
    logs.mkdir()
    batch = 1 if mode == "new-tcp" else 16
    row = dict(framework=arm, workload=workload, clients=clients, mode=mode, repetition=repetition,
               logs=logs.name, status="failed", reason=None, measurement=None,
               diagnostic=dict(variant="request-log", requests=REQUESTS, trace=False, stagger_ms=0))
    stdout = logs / "server.stdout.log"
    try:
        with stdout.open("w") as out, (logs / "server.stderr.log").open("w") as err:
            with subprocess.Popen([str(server_binary), f"--{arm}"], stdin=subprocess.PIPE,
                                  stdout=out, stderr=err, env=env) as process:
                try:
                    port = HARNESS["await_port"](process, stdout)
                    require_policy(port, workload, arm)
                    for phase, count in (("readiness", 1), ("warmup", max(4, 1024 // clients))):
                        row[phase], _ = HARNESS["request_phase"](
                            client, port, workload, 1 if phase == "readiness" else clients,
                            count, 1 if phase == "readiness" else batch, logs, phase, env)
                        if row[phase]["status"] != "passed":
                            raise RuntimeError(f"{phase} sample failed")
                    row["listener"] = HARNESS["listener_context"](process.pid, port, calibration)
                    HARNESS["verify_backlog"](row["listener"], 4096)
                    row["measurement"], row["server_cpu_percent"] = HARNESS["request_phase"](
                        client, port, workload, clients, REQUESTS // clients, batch, logs,
                        "measurement", env, process.pid, row["diagnostic"])
                    row["server_peak_rss_bytes"] = HARNESS["peak_rss"](process.pid)
                    if row["measurement"]["status"] != "passed":
                        raise RuntimeError("measurement failed")
                finally:
                    process.stdin.close()
                    try:
                        row["server_exit_code"] = process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        row["server_exit_code"] = process.wait()
        if row["server_exit_code"] != 0:
            raise RuntimeError("server failed clean shutdown")
        records = [line.split() for line in stdout.read_text().splitlines() if line.startswith("LOG_RECORDS ")]
        if len(records) != 1 or len(records[0]) != 3:
            raise RuntimeError("missing or ambiguous log sink witness")
        observed, missing_clock = map(int, records[0][1:])
        expected = 2 + clients * max(4, 1024 // clients) + REQUESTS if arm == "enabled" else 0
        row["log_events"] = dict(expected=expected, observed=observed, missing_clock=missing_clock)
        if observed != expected or missing_clock != 0:
            raise RuntimeError("inline sink witness differs from successful requests")
        row["status"] = "passed"
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        row["reason"] = str(error)
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True, type=Path)
    parser.add_argument("--client", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--arm", choices=tuple(SINKS), default="enabled", help="the arm to compare with the plain one")
    args = parser.parse_args()
    arms = (REFERENCE, args.arm)
    args.output.mkdir(parents=True, exist_ok=True)
    cpus = sorted(os.sched_getaffinity(0))
    env = os.environ.copy()
    binaries = dict(fang=args.server.resolve(), client=args.client.resolve())
    metadata = HARNESS["metadata"](cpus, binaries, args.output)
    metadata["binaries"] = HARNESS["binary_identity"](binaries)
    report = dict(schema_version=1, reference=REFERENCE, status="incomplete",
                  sink=SINKS[args.arm],
                  requests_per_sample=REQUESTS, repetitions=REPETITIONS, metadata=metadata,
                  samples=[], comparisons=[])
    calibration = HARNESS["calibrate_send_q"]()
    report["send_q_calibration"] = calibration
    target = args.output / "request-log-results.json"

    def publish():
        target.write_text(json.dumps(report, indent=2) + "\n")

    for repetition in range(1, REPETITIONS + 1):
        order = arms if repetition % 2 == 1 else arms[::-1]
        for workload in ("plaintext", "json"):
            for mode in ("keep-alive", "new-tcp"):
                for clients in CLIENTS:
                    for arm in order:
                        row = sample(binaries["fang"], binaries["client"], args.output, env, arm,
                                     workload, mode, clients, repetition, calibration)
                        report["samples"].append(row)
                        publish()
                        print(workload, mode, clients, repetition, arm, row["status"], flush=True)
    report["status"] = "passed" if all(row["status"] == "passed" for row in report["samples"]) else "failed"
    report["comparisons"] = HARNESS["latency_comparisons"](report["samples"], REFERENCE)
    publish()
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
