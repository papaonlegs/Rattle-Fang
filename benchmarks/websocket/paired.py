"""Matched Fang WebSocket echo on the exact PR event revisions."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys

# In isolated mode, import the adjacent comparison driver only.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


SESSIONS = 64
REPETITIONS = 6
CASES = {"binary-64": 65536, "fragmented-text-64": 65536,
         "binary-65536": 4096, "fragmented-text-65536": 4096}


def schedule(placements):
    cells = [(budget, case) for budget in placements for case in CASES]
    for i in range(REPETITIONS):
        # Rotate the first cell. Balance which image runs first within each cell.
        order = ("base", "head") if i % 2 == 0 else ("head", "base")
        for budget, case in cells[i:] + cells[:i]:
            yield budget, case, i + 1, order


def observations(row, case, cpus):
    data = row["Metrics"]
    if (row["Status"] != "passed" or data["Status"] != "passed" or data["Sessions"] != SESSIONS
            or data["ShutdownInvalid"] or data["ShutdownGoingAway"] + data["ShutdownAbrupt"] != SESSIONS):
        raise ValueError("incomplete process or shutdown")
    phase, = data["Phases"]
    expected = CASES[case]
    if (phase["Name"] != case or phase["Errors"] or phase["Expected"] != expected
            or phase["Success"] != expected or len(phase["LatencyNS"]) != expected
            or any(ns <= 0 for ns in phase["LatencyNS"])):
        raise ValueError("incomplete echo observations")
    for role, affinity in zip(("Server", "Client"), cpus, strict=True):
        for when in ("Before", "After"):
            if run.parse_affinity(phase[role + when]["Affinity"]) != set(affinity):
                raise ValueError("affinity changed during echo")
    metrics = {k: phase[k] for k in ("RPS", "P50NS", "P95NS", "P99NS")}
    if any(not math.isfinite(v) or v <= 0 for v in metrics.values()):
        raise ValueError("invalid echo timing")
    for role in ("Server", "Client"):
        seconds = phase[role + "CPUSeconds"]
        metrics[role + "US"] = (1e6 * seconds / expected
                               if phase["CPUStatus"] == "measured" and seconds > 0 else None)
        metrics[role + "PeakRSS"] = phase[role + "After"]["PeakRSS"]
    return metrics


def compare(base, head):
    return {key: None if value in (None, 0) or head[key] is None else 100 * (head[key] / value - 1)
            for key, value in base.items()}


def summary(report):
    lines = ["# Paired WebSocket echo", "",
             f"Base `{report['base']}` → head `{report['head']}` on {report['cpu_model']}.",
             "", "Median paired changes in percent, with range. A dash means an incomplete metric.",
             "Positive latency means slower. CPU is per echo. RSS is the process high-water mark.",
             "", "| Placement | Case | Pairs | Echo/s | P50 | P95 | P99 | P99 higher | Server CPU | Client CPU | Server RSS |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]

    def cell(changes, metric):
        values = [c[metric] for c in changes if c[metric] is not None]
        if len(values) != REPETITIONS:
            return "—"
        return f"{statistics.median(values):+.2f} ({min(values):+.2f} to {max(values):+.2f})"

    for budget in report["placement"]:
        for case in CASES:
            changes = [p["change"] for p in report["pairs"]
                       if p["budget"] == budget and p["case"] == case and p["change"] is not None]
            values = [cell(changes, key) for key in ("RPS", "P50NS", "P95NS", "P99NS")]
            values.append(str(sum(c["P99NS"] > 0 for c in changes)) if len(changes) == REPETITIONS else "—")
            values.extend(cell(changes, key) for key in ("ServerUS", "ClientUS", "ServerPeakRSS"))
            lines.append(f"| {budget} | {case} | {len(changes)}/{REPETITIONS} | " + " | ".join(values) + " |")
    return "\n".join(lines) + "\n"


def measure(report, binaries, output, sample=run.sample):
    failed = False
    for budget, case, repetition, order in schedule(report["placement"]):
        cpus = report["placement"][budget]
        pair = dict(budget=budget, case=case, repetition=repetition, order=order, change=None)
        for arm in order:
            name = f"{budget}-{case}-{repetition}-{arm}"
            entry = pair[arm] = {"logs": name}
            try:
                row = sample(binaries[arm], binaries["client"], output / name, arm, budget,
                             repetition, SESSIONS, *cpus, report["ticks"], report["backlog"], echo_case=case)
                if row["Status"] != "passed":
                    raise ValueError(row.get("Error", "failed sample"))
                metrics = observations(row, case, cpus)
                entry.update(metrics=metrics, client_near_budget=row["Metrics"]["Phases"][0]["ClientNearBudget"])
            except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as error:
                entry["error"] = str(error)
                failed = True
            print(name, entry.get("error", "passed"), flush=True)
        if "metrics" in pair["base"] and "metrics" in pair["head"]:
            pair["change"] = compare(pair["base"]["metrics"], pair["head"]["metrics"])
        report["pairs"].append(pair)
        (output / "paired.json").write_text(json.dumps(report, indent=2) + "\n")
        (output / "summary.md").write_text(summary(report))
    return int(failed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True)
    binaries = {arm: args.bin_dir / arm for arm in ("base", "head", "client")}
    cpus = sorted(os.sched_getaffinity(0))
    topology = {cpu: (Path("/sys/devices/system/cpu") / f"cpu{cpu}/topology/thread_siblings_list").read_text().strip()
                for cpu in cpus}
    report = {
        "base": os.environ["BASE_SHA"], "head": os.environ["HEAD_SHA"],
        "run_id": os.environ["GITHUB_RUN_ID"], "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "cpu_model": next(line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                          if line.startswith("model name")),
        "placement": run.placement(cpus), "thread_siblings": topology,
        "runner_image": os.environ.get("ImageVersion"), "kernel": os.uname().release,
        "ticks": os.sysconf("SC_CLK_TCK"), "backlog": min(4096, int(Path("/proc/sys/net/core/somaxconn").read_text())),
        "rattle": os.environ["RATTLE_COMMIT"], "bazel": Path("fang/.bazelversion").read_text().strip(),
        "go": subprocess.check_output(["go", "version"], text=True).strip(),
        "sha256": {arm: hashlib.sha256(path.read_bytes()).hexdigest() for arm, path in binaries.items()},
        "sessions": SESSIONS, "cases": CASES, "pairs": [],
    }
    return measure(report, binaries, args.output)


if __name__ == "__main__":
    raise SystemExit(main())
