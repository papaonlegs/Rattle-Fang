"""Paired HTTP/1 startup diagnostics for the original #462 images."""

import argparse
import json
import os
from pathlib import Path
from statistics import median
import sys

# The hosted interpreter uses -I. Import only the adjacent harness.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from startup_phases import phases


REVISIONS = {
    "base": "fb2b9522b1e9998791c0e63225a5e4ee67cbf03e",
    "candidate": "6b3578d4c1df5a8e7ebf19362d2cec868307b78f",
}
# Both original latency runs produced these same three images.
IMAGES = {
    "base": "d6a0610a25e18db4f910bf444b4f671dbaefd68a26e24f4fec3fc08edcd47300",
    "candidate": "e784c2ae878362ba579211b0079373c29677c775bc2caf078fafe40aaa113e83",
    "client": "235710413c24f734c45eb874392d6f4b465d4e8412e5d59abeb0b348e76fc729",
}
CLIENTS = (1024, 64, 16)
BATCH = 16
REQUESTS = 65536
REPETITIONS = 6
STAGGER_MS = 50


def placements(cpus):
    """Return the two placements of the original comparison. The harness has gained others since."""
    places = run.placements(cpus)
    return {name: places[name] for name in ("shared", "split")}


def pairs(places, rates=None):
    """Balance order within each cell. Rotate cells between passes."""
    cells = []
    for placement in places:
        for clients in CLIENTS:
            if rates is None:
                modes = ["sync", "sync-trace", "stagger", "stagger-trace"]
                if clients == 1024:
                    modes.extend(["listener", "same-image"])
            else:
                modes = ["fixed"]
            cells.extend((placement, clients, mode) for mode in modes)
    for rep in range(1, REPETITIONS + 1):
        rotated = cells[rep - 1:] + cells[:rep - 1]
        for placement, clients, mode in rotated:
            options = dict(
                variant=f"{placement}-{mode}", placement=placement, condition=mode,
                requests=REQUESTS, batch=BATCH, cpus=places[placement],
                trace=mode.endswith("-trace"), stagger_ms=STAGGER_MS if mode.startswith("stagger") else 0,
                requested_backlog=4096,
            )
            if mode == "listener":
                options["sampling"] = True
            else:
                options["fang_only"] = True
            if rates is not None:
                # The pinned client is older than the heartbeat of the current one.
                options.update(rate=rates[placement, clients], client_heartbeat=False)
            arms = ("base", "control" if mode == "same-image" else "candidate")
            yield clients, rep, options, arms if rep % 2 else arms[::-1]


def fixed_rates(rows, places):
    """Choose one load for both arms from the complete untraced control."""
    rates = {}
    for placement in places:
        for clients in CLIENTS:
            capacities = []
            for arm in REVISIONS:
                samples = [r for r in rows if r["framework"] == arm and r["clients"] == clients
                           and r["diagnostic"]["variant"] == f"{placement}-sync"]
                if (sorted(r["repetition"] for r in samples) != list(range(1, REPETITIONS + 1))
                        or any(r["status"] != "passed" for r in samples)):
                    raise ValueError("incomplete synchronized calibration")
                capacities.append(median(r["measurement"]["requests_per_second"] for r in samples))
            offered = int(min(capacities) * 0.65)
            if not 1 <= offered <= 1_000_000:
                raise ValueError("calibrated rate outside the client's range")
            rates[placement, clients] = offered
    return rates


def analyze(row, output):
    options = row["diagnostic"]
    raw = json.loads((output / row["logs"] / "measurement.json").read_text())
    row["phases"] = phases(raw, row["clients"], REQUESTS // row["clients"], BATCH,
                           trace=options["trace"], rate=options.get("rate", 0), stagger_ms=options["stagger_ms"])
    metrics = run.latency_metrics(row)
    for name, phase in row["phases"].items():
        for p in ("p50_ms", "p95_ms", "p99_ms"):
            metrics[f"{name}_{p}"] = phase[p]
    row["metrics"] = metrics


def compare(left, right):
    """Report every paired change against the base, including the A/A control."""
    if (left["clients"], left["repetition"], left["diagnostic"]) != (
            right["clients"], right["repetition"], right["diagnostic"]):
        raise ValueError("unmatched pair")
    options = left["diagnostic"]
    order = [left["framework"], right["framework"]]
    other = "control" if options["condition"] == "same-image" else "candidate"
    if set(order) != {"base", other}:
        raise ValueError("wrong comparison arms")
    base, candidate = (left, right) if order[0] == "base" else (right, left)
    result = dict(clients=base["clients"], variant=options["variant"], repetition=base["repetition"],
                  order=order, base=base["logs"], other=candidate["logs"], change_percent=None)
    if base["status"] == candidate["status"] == "passed":
        result["change_percent"] = {key: run.percent_change(candidate["metrics"][key], value)
                                    for key, value in base["metrics"].items()}
    return result


def summary(report):
    lines = ["# JSON keep-alive startup diagnostics", "",
             f"**{report['status']}** · {len(report['samples'])} process records",
             "", "Median paired percentage changes against the base. Positive latency means slower.",
             "A dash indicates an incomplete cell or an unavailable comparison. Same-image compares two base processes.",
             "", "| Condition | Clients | Pairs | Req/s | P50 | P95 | P99 | Initial P99 | Reconnect P99 | Interior P99 | CPU/req | RSS |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    cells = {}
    for pair in report["pairs"]:
        cells.setdefault((pair["variant"], pair["clients"]), []).append(pair["change_percent"])
    for (name, clients), changes in cells.items():
        complete = [c for c in changes if c is not None]
        values = []
        for metric in ("requests_per_second", "p50_ms", "p95_ms", "p99_ms", "initial_p99_ms",
                       "reconnect_p99_ms", "interior_p99_ms", "server_cpu_us_per_request", "server_peak_rss_mib"):
            series = [c[metric] for c in complete if c[metric] is not None]
            values.append(f"{median(series):+.2f}" if len(series) == REPETITIONS else "—")
        lines.append(f"| {name} | {clients} | {len(complete)}/{REPETITIONS} | " + " | ".join(values) + " |")
    lines.extend(["", "See startup.json for all pairs, phase counts, paired order, load, errors and instrumentation."])
    return "\n".join(lines) + "\n"


def measure(report, places, binaries, output, sample=run.sample):
    env = dict(os.environ, GOMAXPROCS=str(len(os.sched_getaffinity(0))))

    def publish():
        (output / "startup.json").write_text(json.dumps(report, indent=2) + "\n")
        (output / "summary.md").write_text(summary(report))

    publish()
    for fixed in (False, True):
        try:
            rates = fixed_rates(report["samples"], places) if fixed else None
        except ValueError as error:
            report.update(status="failed", calibration_error=str(error))
            publish()
            return 1
        for clients, rep, options, order in pairs(places, rates):
            for arm in order:
                row = sample(arm, "json", clients, "keep-alive", rep, binaries, output, env,
                             options, report["send_q_calibration"])
                report["samples"].append(row)
                if row["status"] == "passed":
                    try:
                        analyze(row, output)
                    except (OSError, KeyError, ValueError, TypeError, IndexError) as error:
                        row.update(status="failed", reason=f"measurement analysis failed: {error}")
                if row["status"] != "passed":
                    report["status"] = "failed"
                print(row["logs"], row["status"], row["reason"] or "", flush=True)
            report["pairs"].append(compare(*report["samples"][-2:]))
            # Publish progress even if the job stops between two pairs.
            with (output / "progress.jsonl").open("a") as stream:
                for row in report["samples"][-2:]:
                    print(json.dumps(row), file=stream)
        publish()
    if report["status"] != "failed":
        report["status"] = "passed"
    publish()
    return int(report["status"] != "passed")


def identify(metadata, places, images):
    metadata["harness_commit"] = metadata.pop("fang_commit")
    del metadata["go_max_procs"]
    for placement in places.values():
        placement["client_gomaxprocs"] = len(placement["client"])
    metadata.update(revisions=dict(REVISIONS, control=REVISIONS["base"]), binaries=images, placements=places)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 4:
        raise ValueError(f"need four logical CPUs for the 2+2 comparison, got {cpus}")
    places = placements(cpus)
    binaries = {arm: args.bin_dir / revision for arm, revision in REVISIONS.items()}
    binaries["client"] = args.bin_dir / "client"
    binaries["control"] = binaries["base"]
    metadata = run.metadata(cpus, binaries, args.output, historical_go_client=True)
    identify(metadata, places, run.binary_identity(binaries))
    root = Path("/sys/devices/system/cpu")
    metadata["topology"] = {
        cpu: {name: (root / f"cpu{cpu}/topology" / name).read_text().strip()
              for name in ("physical_package_id", "core_id", "thread_siblings_list")}
        for cpu in cpus
    }
    (args.output / "images.json").write_text(json.dumps(metadata, indent=2) + "\n")
    for arm, expected in IMAGES.items():
        if metadata["binaries"][arm]["sha256"] != expected:
            raise ValueError(f"{arm} does not match the original comparison image")
    report = dict(schema_version=1, status="incomplete", metadata=metadata,
                  send_q_calibration=run.calibrate_send_q(), samples=[], pairs=[])
    return measure(report, places, binaries, args.output)


if __name__ == "__main__":
    sys.exit(main())
