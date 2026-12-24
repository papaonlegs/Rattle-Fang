#!/usr/bin/env python3
"""Compare two Fang builds with balanced A/A and A/B samples on one runner."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import time

# The hosted interpreter uses -I. Import only the adjacent harness.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


# Two copies of each build. Names of one length keep the process arguments alike.
ARMS = ("base-1", "head-1", "base-2", "head-2")
# A Williams square. Over its four rows every arm takes each position once and directly follows each
# other arm once. That holds within a cell only. A row ends with the other copy of the build that it
# starts with, and the next cell uses the same row. The first sample of a cell therefore always follows
# its own build, on another cell: four of the twelve ordered pairs of arms, never the other eight.
SQUARE = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))
CELLS = tuple((workload, clients) for workload in run.WORKLOADS for clients in (16, 256, 1024))
REPETITIONS = 16
REQUESTS = run.LATENCY_REQUESTS
METRICS = {
    "requests_per_second": "Req/s", "server_cpu_us_per_request": "Server CPU/req",
    "client_cpu_us_per_request": "Client CPU/req", "p50_ms": "P50", "p95_ms": "P95", "p99_ms": "P99",
    "server_peak_rss_mib": "Peak RSS",
}
# Chosen before any run: the change of head against base over all cells, one value per repetition. A higher
# value is better for the first metric and worse for the second. An interval that holds both no change and a
# loss of this many percent decides nothing.
PRIMARY = {"requests_per_second": 1, "server_cpu_us_per_request": -1}
LOSS = 1.0
CONTRASTS = {"head_base": "A/B: head against base", "base_copies": "A/A: base copies", "head_copies": "A/A: head copies"}
# Two-sided 95% quantiles of Student's t, by degrees of freedom: up to ten runs, and sixteen repetitions.
T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 15: 2.131}
RUN_LIMIT = 10
SCHEMA = 1
SHARES = ("server_cpu_share", "client_cpu_share")
HARNESS = ("controlled.py", "run.py")
IDENTICAL = "**Base and head are the same executable, byte for byte.** Every comparison below is an A/A control."


def build_of(arm):
    return arm.partition("-")[0]


def settings():
    """The design, as every report states it."""
    return dict(arms=list(ARMS), square=[list(row) for row in SQUARE], cells=[list(cell) for cell in CELLS],
                repetitions=REPETITIONS, requests_per_sample=REQUESTS, mode="keep-alive", requests_per_connection=16,
                copies="new files before each repetition", primary=dict(contrast="head_base", metrics=list(PRIMARY), loss_percent=LOSS))


def options_of(lead_in):
    return dict(variant="lead-in" if lead_in else "controlled", requests=REQUESTS, stagger_ms=0, trace=False)


def schedule():
    """Yield every sample in run order. A lead-in repeats how a repetition ends, so that each begins alike."""
    for repetition in range(1, REPETITIONS + 1):
        row = [ARMS[index] for index in SQUARE[(repetition - 1) % len(SQUARE)]]
        yield row[-1], *CELLS[-1], repetition, True
        for workload, clients in CELLS:
            for arm in row:
                yield arm, workload, clients, repetition, False


def record_order(rows):
    """Derive each sample's position and predecessor from the recorded times, not from the plan."""
    ordered = sorted(rows, key=lambda row: row["started_seconds"])
    previous, position = None, 0
    for sequence, row in enumerate(ordered, 1):
        if previous is not None and previous["finished_seconds"] > row["started_seconds"]:
            raise ValueError(f"{row['logs']} overlaps {previous['logs']}")
        cell = [row[name] for name in ("workload", "clients", "repetition", "lead_in")]
        same = previous is not None and cell == [previous[name] for name in ("workload", "clients", "repetition", "lead_in")]
        position = position + 1 if same else 1
        row["order"] = dict(
            sequence=sequence, position=position,
            transition="first" if previous is None else "within-cell" if same else "between-cells",
            follows=None if previous is None else {
                name: previous[name] for name in ("framework", "workload", "clients", "repetition", "lead_in")})
        previous = row
    return ordered


def check_order(rows):
    """Require the complete design in the recorded order: balance within each cell, and the known unbalanced
    transitions between cells and after a lead-in."""
    ordered = record_order(rows)
    if len({row["logs"] for row in rows}) != len(rows):
        raise ValueError("a sample is recorded twice")
    seen = {}
    for row in ordered:
        order = row["order"]
        follows = order["follows"]
        if row["lead_in"]:
            continue
        if follows is None:
            raise ValueError(f"{row['logs']} has no predecessor")
        cell = (row["workload"], row["clients"])
        square = (row["repetition"] - 1) // len(SQUARE)
        counts = seen.setdefault((cell, square), {"position": [], "follows": []})
        counts["position"].append((row["framework"], order["position"]))
        if order["transition"] == "within-cell":
            counts["follows"].append((row["framework"], follows["framework"]))
            continue
        # The first sample of a cell follows the last of the cell before it, or the lead-in.
        index = CELLS.index(cell)
        if (follows["workload"], follows["clients"]) != CELLS[index - 1] or follows["lead_in"] != (index == 0):
            raise ValueError(f"{row['logs']} does not follow the cell before it")
        if follows["repetition"] != row["repetition"]:
            raise ValueError(f"{row['logs']} follows another repetition")
        if follows["framework"] == row["framework"] or build_of(follows["framework"]) != build_of(row["framework"]):
            raise ValueError(f"{row['logs']} does not follow the other copy of its build")
    positions = sorted((arm, position) for arm in ARMS for position in range(1, len(ARMS) + 1))
    pairs = sorted((arm, other) for arm in ARMS for other in ARMS if arm != other)
    if set(seen) != {(cell, square) for cell in CELLS for square in range(REPETITIONS // len(SQUARE))}:
        raise ValueError("a cell is missing")
    for (cell, square), counts in seen.items():
        if sorted(counts["position"]) != positions or sorted(counts["follows"]) != pairs:
            raise ValueError(f"cell {cell} is not balanced in square {square + 1}")
    if sum(row["lead_in"] for row in rows) != REPETITIONS:
        raise ValueError("wrong number of lead-in samples")
    return coverage(ordered)


def coverage(rows):
    """Count for each cell how often each arm took each position, and which arm ran just before it: on the same
    cell, on the cell before it, or as a lead-in."""
    def kind(order):
        if order["transition"] == "within-cell":
            return "within_cell"
        return "after_lead_in" if order["follows"]["lead_in"] else "after_another_cell"

    result = []
    for workload, clients in CELLS:
        measured = [row for row in rows if not row["lead_in"] and (row["workload"], row["clients"]) == (workload, clients)]
        for arm in ARMS:
            orders = [row["order"] for row in measured if row["framework"] == arm]
            result.append(dict(
                workload=workload, clients=clients, framework=arm,
                positions=[sum(order["position"] == position for order in orders) for position in range(1, len(ARMS) + 1)],
                **{name: {other: sum(order["follows"]["framework"] == other and kind(order) == name for order in orders)
                          for other in ARMS} for name in ("within_cell", "after_another_cell", "after_lead_in")},
            ))
    return result


def analyze(row, cpus):
    """Keep the metrics of a complete sample. Any value that is missing or not positive fails it."""
    measurement = row["measurement"]
    window = measurement["server_cpu_window"]
    metrics = run.latency_metrics(row)
    # The requests alone. The recorded windows also cover the client's start and its report, which use little CPU.
    available = (measurement["elapsed_seconds"] or 0) * cpus
    if available > 0:
        metrics["server_cpu_share"] = window["delta_ticks"] / window["ticks_per_second"] / available
        metrics["client_cpu_share"] = measurement["client_cpu"]["seconds"] / available
    for name in (*METRICS, *SHARES):
        value = metrics.get(name)
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"{name} is not a positive number: {value}")
    if measurement["successes"] != REQUESTS or measurement["errors"] or measurement["unattempted"]:
        raise ValueError("wrong number of requests")
    if not math.isclose(metrics["requests_per_second"] * measurement["elapsed_seconds"], REQUESTS, rel_tol=1e-9):
        raise ValueError("the throughput is not that of the elapsed time")
    if not metrics["p50_ms"] <= metrics["p95_ms"] <= metrics["p99_ms"]:
        raise ValueError("the latency percentiles are out of order")
    stalls = measurement["requests_ge_1s"]
    if type(stalls) is not int or not 0 <= stalls <= REQUESTS:
        raise ValueError(f"the number of stalled requests is impossible: {stalls}")
    row["metrics"] = metrics


def percent(logarithm):
    return 100 * math.expm1(logarithm)


def estimate(values):
    """Mean of log ratios with a 95% interval, as percent changes. In percent, that mean is a geometric one."""
    mean, deviation = statistics.mean(values), statistics.stdev(values)
    half = T95[len(values) - 1] * deviation / math.sqrt(len(values))
    return dict(count=len(values), higher=sum(value > 0 for value in values), mean_log_ratio=mean,
                sd_log_ratio=deviation, percent=percent(mean), low=percent(mean - half), high=percent(mean + half))


def contrast(samples, metric):
    """The log ratios of one cell and repetition: head against base, and each build against its own copy."""
    logs = {arm: math.log(samples[arm]["metrics"][metric]) for arm in ARMS}
    return dict(head_base=(logs["head-1"] + logs["head-2"] - logs["base-1"] - logs["base-2"]) / 2,
                base_copies=logs["base-2"] - logs["base-1"], head_copies=logs["head-2"] - logs["head-1"])


def compare(rows):
    """Compare only within one cell and repetition. Lead-in samples take no part."""
    blocks = {}
    for row in rows:
        if row["lead_in"]:
            continue
        block = blocks.setdefault((row["workload"], row["clients"], row["repetition"]), {})
        if row["framework"] in block:
            raise ValueError(f"{row['logs']} is a second sample of its arm")
        block[row["framework"]] = row
    expected = {(*cell, repetition) for cell in CELLS for repetition in range(1, REPETITIONS + 1)}
    if set(blocks) != expected or any(set(block) != set(ARMS) for block in blocks.values()):
        raise ValueError("samples are missing")
    ratios = {key: {metric: contrast(block, metric) for metric in METRICS} for key, block in blocks.items()}
    repetitions = range(1, REPETITIONS + 1)
    overall = {metric: {name: estimate([statistics.mean(ratios[(*cell, repetition)][metric][name] for cell in CELLS)
                                        for repetition in repetitions]) for name in CONTRASTS} for metric in METRICS}
    cells = []
    for workload, clients in CELLS:
        values = {}
        for build in ("base", "head"):
            samples = [row["metrics"] for repetition in repetitions
                       for arm, row in blocks[workload, clients, repetition].items() if build_of(arm) == build]
            values[build] = {metric: run.spread([sample[metric] for sample in samples])
                             for metric in (*METRICS, *SHARES)}
        stalled = {build: sum(row["measurement"]["requests_ge_1s"] for repetition in repetitions
                              for arm, row in blocks[workload, clients, repetition].items() if build_of(arm) == build)
                   for build in ("base", "head")}
        cells.append(dict(
            workload=workload, clients=clients, values=values, requests_ge_1s=stalled,
            changes={metric: {name: estimate([ratios[workload, clients, repetition][metric][name] for repetition in repetitions])
                              for name in CONTRASTS} for metric in METRICS}))
    deltas = [dict(workload=workload, clients=clients, repetition=repetition, change_percent={
        metric: {name: percent(value) for name, value in contrasts.items()} for metric, contrasts in metrics.items()})
        for (workload, clients, repetition), metrics in ratios.items()]
    return dict(overall=overall, cells=cells, repetitions=deltas)


def show(change):
    return f"{change['percent']:+.2f}% ({change['low']:+.2f} to {change['high']:+.2f})"


def reading(change, direction):
    """Say what an interval supports. One that includes zero never shows that nothing changed."""
    worst, best = sorted((direction * change["low"], direction * change["high"]))
    if best < 0:
        return "worse, and the interval excludes zero"
    if worst > 0:
        return "better, and the interval excludes zero"
    if worst <= -LOSS:
        return f"**inconclusive**: the interval includes both no change and a loss of {LOSS:g}%"
    return f"no change shown, and a loss of {LOSS:g}% lies outside the interval"


def readings(values):
    """Read the primary contrast of each primary metric, and name each control that misses zero."""
    lines = []
    for metric, direction in PRIMARY.items():
        lines.append(f"- **{METRICS[metric]}:** {reading(values[metric]['head_base'], direction)}.")
        for name in ("base_copies", "head_copies"):
            if values[metric][name]["low"] > 0 or values[metric][name]["high"] < 0:
                lines.append(f"- {METRICS[metric]}, {CONTRASTS[name]}: this control misses zero, so identical executables differed too.")
    return lines


def summary(report):
    metadata = report["metadata"]
    lines = [
        f"## Controlled comparison: {report['status']}", "",
        f"Base `{metadata['revisions']['base']}` · head `{metadata['revisions']['head']}` · {metadata['cpu_model']}", "",
    ]
    comparison = report["comparison"]
    if comparison is None:
        lines += [f"**No comparison.** {report['reason'] or 'The run did not complete.'}", "",
                  "`progress.jsonl` holds every sample up to there. See also the per-sample logs."]
        return "\n".join(lines) + "\n"
    lines += [f"{sum(not row['lead_in'] for row in report['samples'])} measured samples and "
              f"{sum(row['lead_in'] for row in report['samples'])} lead-in samples of {REQUESTS:,} requests.", ""]
    if metadata["identical_builds"]:
        lines += [IDENTICAL, ""]
    metrics = [name for name in METRICS if name != "client_cpu_us_per_request"]
    lines += [
        "### All cells", "",
        f"Geometric mean of the change with its 95% interval over {REPETITIONS} repetitions. Each repetition gives one value, "
        f"the mean log ratio of its {len(CELLS)} cells.", "",
        "| Metric | " + " | ".join(CONTRASTS.values()) + " |", "| --- |" + " ---: |" * len(CONTRASTS),
        *(f"| {title} | " + " | ".join(show(comparison["overall"][metric][name]) for name in CONTRASTS) + " |"
          for metric, title in METRICS.items()), "",
    ]
    if not metadata["identical_builds"]:
        lines += ["What the A/B change over all cells says about this run alone. Repeat the run before you rely on it, because these "
                  "intervals leave out the spread between runs:", "", *readings(comparison["overall"]), ""]
    lines += [
        "### Each cell", "", f"Geometric mean of the {REPETITIONS} paired changes with its 95% interval.", "",
        "| Payload | Clients | Comparison | " + " | ".join(METRICS[metric] for metric in metrics) + " |",
        "| --- | ---: | --- |" + " ---: |" * len(metrics),
    ]
    for cell in comparison["cells"]:
        for name, title in CONTRASTS.items():
            lines.append(f"| {cell['workload']} | {cell['clients']} | {title} | "
                         + " | ".join(show(cell["changes"][metric][name]) for metric in metrics) + " |")
    lines += [
        "", "### Absolute values", "", "Medians over both copies of a build.", "",
        "| Payload | Clients | Build | Req/s | P50 ms | P95 ms | P99 ms | Server CPU µs/req | Client CPU µs/req | Peak MiB "
        "| Server CPU share | Client CPU share | Requests ≥1 s |",
        "| --- | ---: | --- |" + " ---: |" * 10,
    ]
    for cell in comparison["cells"]:
        for build, values in cell["values"].items():
            middle = {name: value["median"] for name, value in values.items()}
            lines.append(
                f"| {cell['workload']} | {cell['clients']} | {build} | {middle['requests_per_second']:,.0f} | {middle['p50_ms']:.3f} | "
                f"{middle['p95_ms']:.2f} | {middle['p99_ms']:.2f} | {middle['server_cpu_us_per_request']:.2f} | "
                f"{middle['client_cpu_us_per_request']:.2f} | {middle['server_peak_rss_mib']:.1f} | "
                f"{middle['server_cpu_share']:.0%} | {middle['client_cpu_share']:.0%} | {cell['requests_ge_1s'][build]} |")
    lines += [
        "", f"- The samples are {REPETITIONS} repetitions × {len(CELLS)} cells × {len(ARMS)} copies on one runner, not "
        f"{REPETITIONS * len(CELLS) * len(ARMS)} independent observations. Each interval uses {REPETITIONS} values and describes "
        "the spread within this run. One run says nothing about the spread between runs or about other processors.",
        f"- Within a cell every copy took each position and directly followed each other copy {REPETITIONS // len(SQUARE)} times. "
        "Between cells the order is not balanced: the first sample of a cell always followed the other copy of its own build, "
        "on the cell before it or on a lead-in.",
        "- Every change is computed from logarithms of ratios, so all means of changes and of copies are geometric, not arithmetic.",
        "- An A/A column compares single samples and the A/B column geometric means of two, so at equal noise an A/A interval is about 1.4 times as wide.",
        "- About one in twenty of these intervals misses zero by chance alone, even between identical executables. Read the A/B change next to both A/A columns.",
        "- The server and the client share all CPUs and keep them busy together, so a change in server cost moves throughput by less than its own size.",
        "- The last column counts requests that took 1 s or more, over all samples of a build. One stalled connection can move its whole cell.",
        "", "See `controlled-results.json` for the recorded order, every per-repetition change and all values, and the per-sample logs for raw latency.",
    ]
    return "\n".join(lines) + "\n"


def measure(report, binaries, output, sample=run.sample, clock=time.monotonic, renew=lambda: None):
    """Run the whole schedule. The first failed sample ends the run, because the rest could not be balanced.
    `renew` runs before each repetition, ahead of its lead-in."""
    cpus = report["metadata"]["cpu_affinity"]
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))

    def publish():
        (output / "controlled-results.json").write_text(json.dumps(report, indent=2) + "\n")
        (output / "summary.md").write_text(summary(report))

    def fail(reason):
        report.update(status="failed", reason=reason, comparison=None)
        publish()
        print(reason, file=sys.stderr)
        return 1

    publish()
    begin = clock()
    for arm, workload, clients, repetition, lead_in in schedule():
        if lead_in:
            try:
                renew()
            except (OSError, ValueError) as error:
                return fail(f"repetition {repetition}: {error}")
        started = clock() - begin
        row = sample(arm, workload, clients, "keep-alive", repetition, binaries, output, env, options_of(lead_in))
        row.update(lead_in=lead_in, started_seconds=started, finished_seconds=clock() - begin)
        report["samples"].append(row)
        if row["status"] == "passed":
            try:
                analyze(row, len(cpus))
            except (KeyError, TypeError, ValueError, ZeroDivisionError) as error:
                row.update(status="failed", reason=f"invalid measurement: {error}")
        # Append each sample. Rewriting the growing report would lengthen the pause before every next one.
        with (output / "progress.jsonl").open("a") as stream:
            print(json.dumps(row), file=stream)
        if row["status"] != "passed":
            return fail(f"{row['logs']}: {row['reason']}")
    try:
        report["coverage"] = check_order(report["samples"])
        report["comparison"] = compare(report["samples"])
    except ValueError as error:
        return fail(f"invalid run: {error}")
    report["status"] = "passed"
    publish()
    return 0


def copy_builds(bin_dir, revisions):
    """Copy each revision's executable twice and check that the copies are separate files with its digest.

    Two equal files can differ a little in speed for as long as both exist, for example by where they lie in memory.
    No interval over repetitions would show that, so the returned function replaces every copy by a new one."""
    originals = {build: bin_dir / revision for build, revision in revisions.items()}
    identities = run.binary_identity(originals)
    binaries = {"client": bin_dir / "client", **{arm: bin_dir / arm for arm in ARMS}}

    def renew():
        for arm in ARMS:
            # Write the new file before the old one goes, so that it cannot take the same place.
            fresh = bin_dir / f"{arm}.new"
            shutil.copy(originals[build_of(arm)], fresh)
            with fresh.open("rb") as copied:
                os.fsync(copied.fileno())
            os.replace(fresh, binaries[arm])
        return check_copies(binaries, identities)

    return binaries, renew(), renew


def check_copies(binaries, originals):
    images = run.binary_identity(binaries)
    for arm in ARMS:
        if images[arm] != originals[build_of(arm)]:
            raise ValueError(f"{arm} is not a copy of the {build_of(arm)} executable")
        if any(other != arm and binaries[arm].samefile(binaries[other]) for other in ARMS):
            raise ValueError(f"{arm} shares its file with another arm")
    return images


def topology(cpus, root=Path("/sys/devices/system/cpu")):
    return {cpu: {name: (root / f"cpu{cpu}/topology" / name).read_text().strip()
                  for name in ("physical_package_id", "core_id", "thread_siblings_list")} for cpu in cpus}


def agrees(saved, value):
    """Whether a saved value is the recomputed one. Another C library may round the last digits differently, and another
    JSON writer may leave out the point of a whole number."""
    if isinstance(value, float):
        return type(saved) in (int, float) and math.isclose(saved, value, rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(value, dict):
        # `higher` counts the ratios above one. The last digit of a logarithm decides it when two samples tie.
        return isinstance(saved, dict) and saved.keys() == value.keys() and all(
            agrees(saved[name], value[name]) for name in value if name != "higher")
    if isinstance(value, (list, tuple)):
        return isinstance(saved, (list, tuple)) and len(saved) == len(value) and all(map(agrees, saved, value))
    return type(saved) is type(value) and saved == value


def phases(clients):
    """What run.sample asks for in each phase: the clients, and the requests for each client and on each connection."""
    return dict(readiness=(1, 1, 1), warmup=(clients, max(4, 1024 // clients), 16), measurement=(clients, REQUESTS // clients, 16))


def check_sample(row):
    """Require everything that a passed sample of this design records about its own success."""
    measurement, window = row["measurement"], row["measurement"]["server_cpu_window"]
    design = dict(status="passed", reason=None, server_exit_code=0, mode="keep-alive", max_requests_per_connection=16,
                  diagnostic=options_of(row["lead_in"]))
    if not agrees({name: row[name] for name in design}, design):
        raise ValueError("not a passed sample of this design")
    for phase, (clients, requests, batch) in phases(row["clients"]).items():
        connections = clients * math.ceil(requests / batch)
        counts = dict(status="passed", client_exit_code=0, expected_requests=clients * requests, successes=clients * requests,
                      errors=0, unattempted=0, connections=connections, expected_connections=connections)
        if not agrees({name: row[phase][name] for name in counts}, counts):
            raise ValueError(f"the {phase} did not pass with its exact counts")
    cpu = run.observed(100 * window["delta_ticks"] / window["ticks_per_second"] / window["seconds"])
    if not agrees(row["server_cpu_percent"], cpu):
        raise ValueError("the saved server CPU percentage does not match its ticks")
    if not 0 <= row["started_seconds"] <= row["started_seconds"] + measurement["elapsed_seconds"] <= row["finished_seconds"] < math.inf:
        raise ValueError("impossible times")


def recompute(report):
    """Compare a saved run again from its raw samples. Each value that the file derives from them must agree: the
    metrics, the order, its coverage and the comparison."""
    metadata = report["metadata"]
    if (report["matrix"], report["status"], report["reason"]) != ("controlled", "passed", None):
        raise ValueError("only complete controlled runs can be combined")
    if report["schema_version"] != SCHEMA or report["settings"] != settings():
        raise ValueError("the run has another report format or design than this harness. Use the harness that wrote it")
    images = metadata["binaries"]
    if any(images[arm] != images[f"{build_of(arm)}-1"] for arm in ARMS):
        raise ValueError("the copies of a build differ")
    if metadata["identical_builds"] is not (images["base-1"]["sha256"] == images["head-1"]["sha256"]):
        raise ValueError("the run says wrongly whether its builds are identical")
    rows = []
    for saved in report["samples"]:
        row = {name: value for name, value in saved.items() if name not in ("metrics", "order")}
        try:
            check_sample(row)
            analyze(row, len(metadata["cpu_affinity"]))
        except ValueError as error:
            raise ValueError(f"{row['logs']}: {error}") from None
        rows.append(row)
    ordered = record_order(rows)
    if [(row["framework"], row["workload"], row["clients"], row["repetition"], row["lead_in"]) for row in ordered] != list(schedule()):
        raise ValueError("the samples are not the whole schedule in its order")
    counts, comparison = check_order(rows), compare(rows)
    for saved, row in zip(report["samples"], rows):
        # Another version of the harness may record further metrics. Those that both know must agree as well.
        names = {*METRICS, *SHARES, *(saved["metrics"].keys() & row["metrics"].keys())}
        if not agrees({name: saved["metrics"].get(name) for name in names}, {name: row["metrics"][name] for name in names}):
            raise ValueError(f"{row['logs']}: the saved metrics do not match its measurement")
        if not agrees(saved["order"], row["order"]):
            raise ValueError(f"{row['logs']}: the saved order is not that of the recorded times")
    if not agrees(report["coverage"], counts):
        raise ValueError("the saved coverage does not follow from the recorded times")
    if not agrees(report["comparison"], comparison):
        raise ValueError("the saved comparison does not follow from the samples")
    return comparison


def combine(reports, labels=None):
    """Compare whole runs of the same executables, each recomputed from its samples. Runs on different processors or CPU
    counts, or on hosted runners and other machines, stay apart. `labels` name the reports in errors."""
    identities, versions, processors, names, samples = [], [], {}, set(), set()
    if not reports:
        raise ValueError("no run is given")
    if len(reports) > RUN_LIMIT:
        raise ValueError(f"combine at most {RUN_LIMIT} runs")
    lines = ["## Controlled runs", "", "| Run | Base | Head | Processor | Runner image | Kernel |", "| --- | --- | --- | --- | --- | --- |"]
    for index, report in enumerate(reports, 1):
        label = labels[index - 1] if labels else f"report {index}"
        try:
            comparison = recompute(report)
            metadata = report["metadata"]
            identities.append({name: metadata["binaries"][name]["sha256"] for name in ("base-1", "head-1", "client")})
            versions.append(metadata["harness"])
            system = (metadata["runner_image"], metadata["uname"]["release"])
            revisions, model = metadata["revisions"], metadata["cpu_model"]
            name = f"{metadata['run_id']} attempt {metadata['run_attempt']}" if metadata["run_id"] else f"local {index}"
        except (KeyError, TypeError, AttributeError, ArithmeticError) as error:
            raise ValueError(f"{label}: not a report of a controlled run: {error!r}") from error
        except ValueError as error:
            raise ValueError(f"{label}: {error}") from error
        if identities[-1] != identities[0]:
            raise ValueError(f"{label}: the runs compare different executables")
        if name in names:
            raise ValueError(f"{label}: run {name} is listed twice")
        names.add(name)
        # Two samples with the same three percentiles, in nanoseconds, are most likely copies. Refuse them, even if that
        # may hit a genuine pair one day. Nothing else takes part, because a copy could change it and keep these metrics.
        for row in report["samples"]:
            sample = tuple(round(1e6 * row["measurement"]["latency_ms"][name]) for name in ("p50", "p95", "p99"))
            if sample in samples:
                raise ValueError(f"{label}: {row['logs']} of run {name} looks like a copy: another sample has the same P50, P95 and P99")
            samples.add(sample)
        machine = "hosted runner" if system[0] else "another machine"
        # Two machines that don't name their processor may have different ones.
        processor = model or f"Unknown processor of run {name}"
        processors.setdefault(f"{processor}, {len(metadata['cpu_affinity'])} CPUs, {machine}", []).append((name, system, comparison))
        lines.append(f"| {name} | `{revisions['base']}` | `{revisions['head']}` | {model or 'unknown'} | {system[0] or 'none'} | {system[1]} |")
    identical = identities[0]["base-1"] == identities[0]["head-1"]
    lines.append("")
    if identical:
        lines += [IDENTICAL, ""]
    if any(version != versions[0] for version in versions):
        lines += ["**The runs used different versions of the harness.** Part of a difference between them may come from that.", ""]
    for processor, group in processors.items():
        lines += [f"### {processor}", ""]
        if any(system != group[0][1] for _, system, _ in group):
            lines += ["**These runs used different runner images or kernels.** Part of a difference between them may come from that.", ""]
        lines += ["| Run | Metric | " + " | ".join(CONTRASTS.values()) + " |", "| --- | --- |" + " ---: |" * len(CONTRASTS)]
        between = {} if len(group) == 1 else {metric: {name: estimate(
            [comparison["overall"][metric][name]["mean_log_ratio"] for *_, comparison in group])
            for name in CONTRASTS} for metric in METRICS}
        for metric, title in METRICS.items():
            for run_name, _, comparison in group:
                values = comparison["overall"][metric]
                lines.append(f"| {run_name} | {title} | " + " | ".join(show(values[name]) for name in CONTRASTS) + " |")
            if between:
                lines.append(f"| **Between {len(group)} runs** | {title} | " + " | ".join(
                    f"{show(value)}, SD {100 * value['sd_log_ratio']:.2f}" for value in between[metric].values()) + " |")
        if between and not identical:
            lines += ["", "What the A/B change between these runs says:", "", *readings(between)]
        lines += ["", "One run gives no spread between runs." if not between else
                  "A run's own interval covers the spread within it. The row between runs is the geometric mean of the runs' changes, "
                  "each run as one value.", ""]
    lines.append("Runs on processors of different names or with different CPU counts are not pooled, and neither are hosted runners "
                 "and other machines.")
    return "\n".join(lines) + "\n"


def load(path):
    try:
        return json.loads(path.read_text())
    except ValueError as error:
        raise ValueError(f"{path}: not a report of a controlled run: {error}") from error


def revision(text):
    if not re.fullmatch(r"[0-9a-f]{40}", text):
        raise argparse.ArgumentTypeError("use a full lowercase commit hash")
    return text


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    measured = commands.add_parser("measure", help="run the balanced samples")
    measured.add_argument("--base", type=revision, required=True)
    measured.add_argument("--head", type=revision, required=True)
    measured.add_argument("--bin-dir", type=Path, required=True, help="holds client and one executable named after each commit")
    measured.add_argument("--output", type=Path, required=True)
    combined = commands.add_parser("combine", help="compare whole runs of the same executables")
    combined.add_argument("reports", nargs="+", type=Path, metavar="controlled-results.json")
    args = parser.parse_args(arguments)
    if args.command == "combine":
        try:
            print(combine([load(path) for path in args.reports], args.reports), end="")
        except (OSError, ValueError) as error:
            parser.error(str(error))
        return 0
    if args.base == args.head:
        parser.error("base and head must differ")
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "controlled-results.json").exists():
        parser.error(f"{args.output} already holds a run")
    revisions = dict(base=args.base, head=args.head)
    binaries, images, renew = copy_builds(args.bin_dir.resolve(), revisions)
    cpus = sorted(os.sched_getaffinity(0))
    metadata = run.metadata(cpus, binaries, args.output)
    metadata["harness_commit"] = metadata.pop("fang_commit")
    # A pull request's harness comes from a merge commit that GitHub replaces, so record the files themselves.
    metadata["harness"] = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest() for name in HARNESS}
    tracking = {"before": run.connection_tracking()}
    metadata.update(
        revisions=revisions, binaries=images, connection_tracking=tracking, topology=topology(cpus),
        identical_builds=images["base-1"]["sha256"] == images["head-1"]["sha256"])
    report = dict(
        schema_version=SCHEMA, matrix="controlled", status="incomplete", reason=None, metadata=metadata,
        settings=settings(), samples=[], coverage=None, comparison=None)

    def sample(*case):
        row = run.sample(*case)
        tracking["after"] = run.connection_tracking()
        return row

    return measure(report, binaries, args.output, sample, renew=renew)


if __name__ == "__main__":
    sys.exit(main())
