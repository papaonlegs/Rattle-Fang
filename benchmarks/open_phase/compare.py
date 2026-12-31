"""Paired JSON keep-alive measurements on the two pinned server images."""

import argparse
from itertools import product
import json
import os
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
from observations import CLIENTS, REQUESTS, above, analyze
import run

REVISIONS = {
    "base": "fb2b9522b1e9998791c0e63225a5e4ee67cbf03e",
    "candidate": "6b3578d4c1df5a8e7ebf19362d2cec868307b78f",
}
IMAGES = {
    "base": "d6a0610a25e18db4f910bf444b4f671dbaefd68a26e24f4fec3fc08edcd47300",
    "candidate": "e784c2ae878362ba579211b0079373c29677c775bc2caf078fafe40aaa113e83",
    "client": "235710413c24f734c45eb874392d6f4b465d4e8412e5d59abeb0b348e76fc729",
}
# Pair each rotation with its reversal. Passes 1 and 3 are base-first,
# 4 and 6 are other-first, and 2 and 5 use opposite arm orders.
# Thus each setting precedes every other three times, under both arm orders.
PASSES = ((0, False), (1, True), (0, True), (2, False), (1, False), (2, True))
REPETITIONS = len(PASSES)
# run.placements may offer more. Another placement would change the number of processes and the time between pairs.
PLACEMENTS = ("shared", "split")


def placements(cpus):
    offered = run.placements(cpus)
    return {name: offered[name] for name in PLACEMENTS}


def schedule(places):
    modes = [dict(open=a, reconnect=b) for a, b in product(("inline", "preopen"), ("aligned", "shifted"))]
    cells = []
    for placement, cpus in places.items():
        for mode in [None, *modes]:
            for same, trace in [(False, False), (True, False), (False, True)]:
                if trace and mode is None:
                    continue
                client = "original" if mode is None else f"{mode['open']}-{mode['reconnect']}"
                label = "aa" if same else "trace" if trace else "ab"
                options = dict(variant=f"{placement}-{client}-{label}", placement=placement,
                               cpus=cpus, requests=REQUESTS, batch=16, requested_backlog=4096,
                               fang_only=True, trace=trace, stagger_ms=0, extended_tail=True)
                # None selects the original client, with the same result checks.
                options["open_phase"] = mode
                cells.append((options, ("base", "control" if same else "candidate")))
    for index, (third, reverse) in enumerate(PASSES):
        start = len(cells) * third // 3
        sequence = cells[start:] + cells[:start]
        if reverse:
            sequence.reverse()
        for options, order in sequence:
            yield index + 1, options, order[::-1] if index % 2 else order


def inspect(row, raw):
    diagnostic = row["diagnostic"]
    observations, groups = analyze(raw, diagnostic.get("open_phase"), diagnostic["trace"])
    metrics = run.latency_metrics(row)
    if row["measurement"]["server_cpu_window"]["delta_ticks"] == 0:
        metrics["server_cpu_us_per_request"] = None
    if metrics["p99_ms"] != observations["p99_ns"] / 1e6:
        raise ValueError("raw P99 disagrees with the harness")
    for name, data in observations["phases"].items():
        metrics[name + "_p99_ms"] = data["p99_ms"]
    metrics["including_setup_rps"] = REQUESTS * 1e9 / observations["elapsed_with_setup_ns"]
    row.update(observations=observations, metrics=metrics)
    return groups


def pair(rows, groups, order):
    if list(rows) != list(order) or set(order) not in ({"base", "control"}, {"base", "candidate"}):
        raise ValueError("wrong arms or execution order")
    other = "control" if "control" in rows else "candidate"
    a, b = rows["base"], rows[other]
    if (a["repetition"] != b["repetition"] or a["diagnostic"] != b["diagnostic"]
            or any(row["framework"] != arm for arm, row in rows.items())):
        raise ValueError("unmatched pair")
    result = dict(variant=a["diagnostic"]["variant"], repetition=a["repetition"], order=order,
                  base=a["logs"], other=b["logs"], change_percent=None, common_threshold=None)
    if a["status"] == b["status"] == "passed":
        cut = a["observations"]["p99_ns"]
        result["common_threshold"] = dict(base_p99_ns=cut, base_p99_ms=cut / 1e6,
                                          base=above(groups["base"], cut), other=above(groups[other], cut))
        result["change_percent"] = {
            key: run.percent_change(b["metrics"][key], value) for key, value in a["metrics"].items()
        }
    return result


def summary(report):
    lines = ["# JSON keep-alive at 1,024 clients", "",
             f"**{report['status']}** · {len(report['samples'])} sample records · shared or split 2+2 logical vCPUs",
             "", "Median paired percent change. Brackets show the range. Positive latency means slower.",
             "Each A/A pair compares two instances of the base image. Traced A/B cells are separate.",
             "A dash indicates an incomplete cell or an unavailable metric.", "",
             "| Cell | Pairs | Req/s from release | Req/s including setup | P50 | P95 | P99 | Higher P99 | "
             "First P99 | Reconnect P99 | CPU/req | RSS |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    cells = {}
    for item in report["pairs"]:
        cells.setdefault(item["variant"], []).append(item["change_percent"])
    for name, pairs in cells.items():
        complete = [p for p in pairs if p is not None]
        fields = []
        for metric in ("requests_per_second", "including_setup_rps", "p50_ms", "p95_ms", "p99_ms", "initial_p99_ms",
                       "reconnect_p99_ms", "server_cpu_us_per_request", "server_peak_rss_mib"):
            values = [p[metric] for p in complete if p[metric] is not None]
            full = len(values) == REPETITIONS
            fields.append((f"{median(values):+.2f} [{min(values):+.2f}, {max(values):+.2f}]" if full else "—"))
            if metric == "p99_ms":
                fields.append(f"{sum(v > 0 for v in values)}/{REPETITIONS}" if full else "—")
        lines.append(f"| {name} | {len(complete)}/{REPETITIONS} | " + " | ".join(fields) + " |")
    lines.extend(["", "Setup covers preopening only. See observations.setup_ns in pairs.json for each duration.",
                  "Sample records include failures before launch. For complete pairs, the file reports counts",
                  "strictly above the base process’s overall P99 and the corresponding phase denominators."])
    return "\n".join(lines) + "\n"


def measure(report, places, binaries, output, sample=run.sample):
    def publish():
        (output / "pairs.json").write_text(json.dumps(report, indent=2) + "\n")
        (output / "summary.md").write_text(summary(report))

    seen = set()
    publish()
    for rep, options, order in schedule(places):
        rows, groups = {}, {}
        for arm in order:
            key = (options["variant"], rep, arm)
            if key in seen:
                raise ValueError("duplicate sample")
            seen.add(key)
            row = dict(logs=None, status="failed", framework=arm, repetition=rep, diagnostic=options)
            try:
                row = sample(arm, "json", CLIENTS, "keep-alive", rep, binaries, output, os.environ.copy(),
                             options, report["send_q_calibration"])
                if row["status"] == "passed":
                    if row.get("shutdown") != "clean":
                        raise ValueError(f"unclean shutdown: {row.get('shutdown')}")
                    raw = json.loads((output / row["logs"] / "measurement.json").read_text())
                    groups[arm] = inspect(row, raw)
            except (OSError, KeyError, ValueError, TypeError, IndexError, ArithmeticError) as error:
                row.update(status="failed", reason=f"measurement failed: {error}")
            if row["status"] != "passed":
                report["status"] = "failed"
            report["samples"].append(row)
            rows[arm] = row
            print(*key, row["status"], row.get("reason") or "", flush=True)
        report["pairs"].append(pair(rows, groups, order))
        if len(report["pairs"]) % 7 == 0 or any(r["status"] != "passed" for r in rows.values()):
            publish()
    if report["status"] != "failed" and len(seen) == len(places) * 14 * REPETITIONS * 2:
        report["status"] = "passed"
    publish()
    return int(report["status"] != "passed")


def verify(images):
    for arm, digest in IMAGES.items():
        if images[arm]["sha256"] != digest:
            raise ValueError(f"unexpected {arm} digest")
    if images["control"] != images["base"] or images["phase_client"]["sha256"] == IMAGES["client"]:
        raise ValueError("wrong same-image or diagnostic control")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 4:
        raise ValueError("expected four logical CPUs")
    places = placements(cpus)
    binaries = {arm: args.bin_dir / name for arm, name in REVISIONS.items()}
    binaries.update(control=binaries["base"], client=args.bin_dir / "client",
                    phase_client=args.bin_dir / "phase_client")
    meta = run.metadata(cpus, binaries, args.output, historical_go_client=True)
    meta["harness_commit"] = meta.pop("fang_commit")
    del meta["go_max_procs"]
    for location in places.values():
        location["client_gomaxprocs"] = len(location["client"])
    root = Path("/sys/devices/system/cpu")
    meta.update(revisions=dict(REVISIONS, control=REVISIONS["base"]), binaries=run.binary_identity(binaries),
                placements=places, clients=CLIENTS, requests=REQUESTS, offered_rate=None,
                topology={cpu: {field: (root / f"cpu{cpu}/topology" / field).read_text().strip()
                                for field in ("physical_package_id", "core_id", "thread_siblings_list")}
                          for cpu in cpus})
    (args.output / "images.json").write_text(json.dumps(meta, indent=2) + "\n")
    verify(meta["binaries"])
    report = dict(schema_version=1, status="incomplete", metadata=meta,
                  send_q_calibration=run.calibrate_send_q(), samples=[], pairs=[])
    return measure(report, places, binaries, args.output)


if __name__ == "__main__":
    sys.exit(main())
