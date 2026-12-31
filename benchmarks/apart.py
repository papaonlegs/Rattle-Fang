#!/usr/bin/env python3
"""Compare servers at equal rates while the request generator runs on other physical cores.

`run` takes the samples of one runner. `pool` combines the results of several runners and checks whether this
comparison can be trusted. The limits of these checks are fixed here, before any result is known.
"""

import argparse
import gzip
import itertools
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys

# Isolated mode leaves out this directory.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


ARMS = ("fang", "fang-copy", "axum")
CLIENTS = (16, 64, 256, 1024)
SHARES = {1: (50, 65, 80), 2: (50, 65)}  # By the number of server CPUs, in percent of the capacity.
CELLS = {server_cpus: [(server_cpus, clients, share) for clients in CLIENTS for share in shares]
         for server_cpus, shares in SHARES.items()}
REPETITIONS = 12  # Each order of the three servers twice.
CALIBRATIONS = 3
MAX_REQUESTS_PER_CLIENT = 4096
REQUESTS = 131072

# The control server loses a known time: 10 µs on each request, or 200 µs on every 50th.
CONTROLS = {"slow-none": "--slow=none", "slow-all": "--slow=all", "slow-tail": "--slow=tail"}
CONTROL_CELL = (1, 16, 20)

MIN_RUNNERS, MAX_RUNNERS, MIN_CPU_MODELS = 8, 16, 2
LIMITED_SAMPLES = 0.05  # Largest share of samples in a cell with a missed rate or late sends.
# P99 of the late sends with Fang against Axum: percent, and the time between two requests of the schedule.
LATE_CHANGE, LATE_INTERVALS = 10.0, 0.5
SAME_BINARY_CHANGE = 5.0  # Percent, for P99 of two copies of one file over all cells.
SAME_BINARY_HALF_WIDTH = 10.0  # Percentage points, for the interval of this change in each cell.
ALL_LOSS_US = (9.0, 13.0)
TAIL_LOSS_US = (195.0, 240.0)
AGREEING_RUNNERS = 0.75
# Two-sided 95% quantiles of Student's t, from one degree of freedom on.
STUDENT = (12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145, 2.131)


def placements(cpus, root=Path("/sys/devices/system/cpu")):
    """Give the server one physical core and the client the others. The key is the number of CPUs that the server uses.

    With one CPU, the other threads of the server's core stay idle.
    """
    cores = {}
    for cpu in cpus:
        topology = root / f"cpu{cpu}" / "topology"
        core = tuple(int((topology / name).read_text()) for name in ("physical_package_id", "core_id"))
        cores.setdefault(core, []).append(cpu)
    *others, last = (sorted(threads) for _, threads in sorted(cores.items()))
    if not others or len(last) != 2:
        raise ValueError("the comparison needs a core with two threads for the server and another core for the client")
    client = [cpu for threads in others for cpu in threads]
    return {1: {"server": last[:1], "idle": last[1:], "client": client}, 2: {"server": last, "idle": [], "client": client}}


def options(places, server_cpus, variant, clients, **rest):
    return dict(variant=f"{variant}-{server_cpus}", server_cpus=server_cpus, cpus=places[server_cpus], batch=run.RATE_BATCH,
                stagger_ms=0, trace=False, spin=True, extended_tail=True, requests=min(REQUESTS, clients * MAX_REQUESTS_PER_CLIENT), **rest)


def calibrations(places):
    for repetition in range(1, CALIBRATIONS + 1):
        arms = ("fang", "axum") if repetition % 2 else ("axum", "fang")
        for server_cpus in SHARES:
            for clients in CLIENTS:
                for arm in arms:
                    yield arm, clients, repetition, options(places, server_cpus, "calibration", clients)


def cases(places, capacities):
    """Yield the compared cells and the controls. In each repetition, the servers of a cell run next to each other."""
    def rated(kind, cell, **rest):
        server_cpus, clients, share = cell
        return options(places, server_cpus, f"{kind}-{share}", clients, kind=kind, offered_share=share,
                       rate=int(capacities[server_cpus, clients] * share / 100), **rest)

    orders = list(itertools.permutations(ARMS))
    control_orders = list(itertools.permutations(CONTROLS))
    for repetition in range(1, REPETITIONS + 1):
        for cell in itertools.chain.from_iterable(CELLS.values()):
            for arm in orders[(repetition - 1) % len(orders)]:
                yield arm, cell[1], repetition, rated("compared", cell)
        for arm in control_orders[(repetition - 1) % len(control_orders)]:
            yield arm, CONTROL_CELL[1], repetition, rated("control", CONTROL_CELL, server_options=[CONTROLS[arm]])


def quantile(ordered, permille):
    return ordered[(len(ordered) * permille + 999) // 1000 - 1] / 1000


def request_times(raw, clients, rate):
    """Return percentiles in µs. The harness has already checked the times of the client.

    The server time counts from the send of a request until the kernel receives its response for the client. The scheduled
    time counts from the due time, for a client that sends and reads without any delay of its own. It includes the wait
    for a slow previous response, which the server time alone would hide.
    """
    server = raw["wire_ns"]
    per_client = len(server) // clients
    scheduled = []
    for client in range(clients):
        done = 0
        for request in range(per_client):
            at = client * per_client + request
            due = (request * clients + client) * 1_000_000_000 // rate
            done = max(due, done) + raw["dial_ns"][at] + server[at]
            scheduled.append(done - due)
    result = {}
    for name, values, wanted in (("latency", raw["latency_ns"], (("p50", 500), ("p99", 990), ("p99.9", 999))),
                                 ("server", server, (("p50", 500), ("p95", 950), ("p99", 990), ("p99.9", 999))),
                                 ("scheduled", scheduled, (("p99", 990),)), ("receive", raw["receive_ns"], (("p99", 990),))):
        ordered = sorted(values)
        result.update({f"{name}_{label}_us": quantile(ordered, permille) for label, permille in wanted})
    return result


def compact(row, output):
    """Reduce a sample to the values of the comparison. The request times of the first repetition stay as a file."""
    diagnostic = row["diagnostic"]
    result = dict(arm=row["framework"], cell=[diagnostic["server_cpus"], row["clients"], diagnostic["offered_share"]],
                  repetition=row["repetition"], kind=diagnostic["kind"], rate=diagnostic["rate"], logs=row["logs"],
                  status=row["status"], reason=row["reason"], idle_cpu_busy_share=row["idle_cpu_busy_share"])
    if row["status"] != "passed":
        return result
    path = output / row["logs"] / "measurement.json"
    data = path.read_bytes()
    load, resources = row["measurement"]["load"], run.latency_metrics(row)
    times = request_times(json.loads(data), row["clients"], diagnostic["rate"])
    if row["repetition"] == 1:
        (path.parent / "measurement.json.gz").write_bytes(gzip.compress(data, mtime=0))
    path.unlink()
    return dict(result, rate_met=load["rate_met"], client_limits=load["client_limits"],
                values=dict(times, late_p99_us=1000 * load["late_p99_ms"], **{name: resources[name] for name in (
                    "server_cpu_us_per_request", "server_switches_per_request",
                    "server_peak_rss_mib")}))


def cpu_times(cpus, stat=Path("/proc/stat")):
    """Return the busy and the whole time of these CPUs in clock ticks. The guest times are part of the user times."""
    busy = whole = 0
    for line in stat.read_text().splitlines():
        name, *fields = line.split()
        if name in {f"cpu{cpu}" for cpu in cpus}:
            times = [int(field) for field in fields[:8]]
            whole += sum(times)
            busy += sum(times) - times[3] - times[4]  # Idle, and idle with outstanding I/O.
    return busy, whole


def values(report, kind, cell, arm, metric):
    """Return a value of each repetition that passed. Changes are ratios, so zero does not count as a value."""
    return {row["repetition"]: row["values"][metric] for row in report["samples"]
            if row["status"] == "passed" and (row["kind"], row["arm"], tuple(row["cell"])) == (kind, arm, cell)
            and row["values"].get(metric)}


def change(reports, cell, first, second, metric):
    """The change of the first arm against the second in percent, with a 95% interval over the runners.

    An arm is its kind and its name. Only repetitions in which both passed count. A pause of the virtual machine can
    multiply P99 of one sample, so each runner counts with the median of its repetitions.
    """
    runners = []
    for report in reports:
        one, other = values(report, first[0], cell, first[1], metric), values(report, second[0], cell, second[1], metric)
        ratios = [math.log(one[repetition] / other[repetition]) for repetition in one.keys() & other.keys()]
        if ratios:
            runners.append(statistics.median(ratios))
    if not runners:
        return None
    mean = statistics.mean(runners)
    result = dict(percent=100 * math.expm1(mean), runners=len(runners), higher=sum(value > 0 for value in runners))
    if len(runners) > 1:
        # More runners than the table has use its last value, which gives a slightly wider interval.
        half = STUDENT[min(len(runners) - 2, len(STUDENT) - 1)] * statistics.stdev(runners) / math.sqrt(len(runners))
        result.update(low=100 * math.expm1(mean - half), high=100 * math.expm1(mean + half))
    return result


def compared(reports, cell, metric, first="fang", second="axum"):
    return change(reports, cell, ("compared", first), ("compared", second), metric)


def excludes_zero(found):
    return "low" in found and not found["low"] <= 0 <= found["high"]


def cell_rows(reports, cell):
    return [row for report in reports for row in report["samples"] if (row["kind"], tuple(row["cell"])) == ("compared", cell)]


def limited(row):
    """A spinning client always uses all its CPU time, so only its late sends show that it is the limit."""
    return row["status"] == "passed" and (not row["rate_met"] or "late-sends" in row["client_limits"])


def median_value(reports, kind, cell, arm, metric):
    runners = [statistics.median(found.values()) for report in reports if (found := values(report, kind, cell, arm, metric))]
    return statistics.median(runners) if runners else None


def cell_name(cell):
    return f"{cell[1]} clients at {cell[2]}%"


def client_check(reports, cells):
    problems = []
    for cell in cells:
        rows = cell_rows(reports, cell)
        count = sum(row["status"] != "passed" or limited(row) for row in rows)
        if not rows or count > LIMITED_SAMPLES * len(rows):
            problems.append(f"{cell_name(cell)}: {count} of {len(rows)} samples limited or failed")
        # Late requests can go out together, so a different lateness is a different load.
        late, medians = compared(reports, cell, "late_p99_us"), [median_value(reports, "compared", cell, arm, "late_p99_us") for arm in ("fang", "axum")]
        if (late and abs(late["percent"]) > LATE_CHANGE and excludes_zero(late)
                and abs(medians[0] - medians[1]) > LATE_INTERVALS * 1e6 / statistics.median(row["rate"] for row in rows)):
            problems.append(f"{cell_name(cell)}: P99 of the late sends {show_change(late)}")
    return not problems, "; ".join(problems) or "all cells"


def copies_check(reports, cells):
    found = {cell: compared(reports, cell, "server_p99_us", "fang-copy", "fang") for cell in cells}
    if any(cell is None or "low" not in cell for cell in found.values()):
        return False, "missing cells or only one runner"
    mean = 100 * math.expm1(statistics.mean(math.log1p(cell["percent"] / 100) for cell in found.values()))
    halves = {cell: (interval["high"] - interval["low"]) / 2 for cell, interval in found.items()}
    wide = {cell: half for cell, half in halves.items() if half > SAME_BINARY_HALF_WIDTH}
    return abs(mean) <= SAME_BINARY_CHANGE and not wide, f"P99 {mean:+.1f}% over all cells" + "".join(
        f"; {cell_name(cell)}: interval of ±{half:.0f} points" for cell, half in wide.items())


def repeat_check(reports, cells):
    models = {report["metadata"]["cpu_model"] for report in reports}
    problems = []
    for cell in cells:
        found = compared(reports, cell, "server_p99_us")
        if found is None:
            problems.append(f"{cell_name(cell)}: missing")
        elif excludes_zero(found):
            agreeing = found["higher"] if found["percent"] > 0 else found["runners"] - found["higher"]
            if agreeing < AGREEING_RUNNERS * found["runners"]:
                problems.append(f"{cell_name(cell)}: {agreeing} of {found['runners']} runners agree")
    return (MIN_RUNNERS <= len(reports) <= MAX_RUNNERS and len(models) >= MIN_CPU_MODELS and not problems,
            "; ".join([f"{len(reports)} runners, {len(models)} CPU models", *problems]))


def loss_check(reports, arm, metric, limits):
    shown = []
    for report in reports:
        slow = median_value([report], "control", CONTROL_CELL, arm, metric)
        base = median_value([report], "control", CONTROL_CELL, "slow-none", "server_p50_us")
        if slow is None or base is None:
            return False, "missing"
        shown.append(slow - base)
    if not shown:
        return False, "missing"
    middle = statistics.median(shown)
    return limits[0] <= middle <= limits[1], f"{middle:.1f} µs above the median without a loss, limits {limits[0]:.0f} to {limits[1]:.0f} µs"


def checks(reports):
    """Decide whether the comparison can be trusted. A check without data does not pass.

    The cells with one and with two server CPUs pass or fail on their own. The other checks count for both.
    """
    result = []
    for server_cpus, cells in CELLS.items():
        for name, check in (("the client is not the limit", client_check), ("two copies of one binary do not differ", copies_check),
                            ("the result repeats", repeat_check)):
            result.append((name, server_cpus, *check(reports, cells)))
    result += [("a known loss is visible: 10 µs on each request", None, *loss_check(reports, "slow-all", "server_p50_us", ALL_LOSS_US)),
               ("a known loss is visible: 200 µs on every 50th request", None, *loss_check(reports, "slow-tail", "server_p99_us", TAIL_LOSS_US))]
    return [dict(name=name, server_cpus=server_cpus, passed=bool(passed), detail=detail) for name, server_cpus, passed, detail in result]


def show_change(found):
    if found is None:
        return "n/a"
    text = f"{found['percent']:+.1f}%"
    return text + (f" ({found['low']:+.1f} to {found['high']:+.1f}), {found['higher']}/{found['runners']} higher" if "low" in found else "")


def show(value, digits=1):
    return "n/a" if value is None else f"{value:.{digits}f}"


def summary(reports):
    first = reports[0]["metadata"]
    lines = [
        f"## Server and client on different cores: {len(reports)} runner(s)", "",
        f"Fang `{first['fang_commit']}` · Axum {first['axum_version']} · `/plaintext`, up to {run.RATE_BATCH} requests per connection", "",
        "**Server time** counts from the send of a request until the kernel receives its response for the client. "
        "**Scheduled** counts from the due time, for a client without any delay of its own. **Whole** also has the delays of "
        "the client. Values are medians over the runners, written as Fang / Axum. A change is the mean over the runners of the "
        "median paired log ratio of Fang against Axum, with its 95% interval.",
    ]
    found = checks(reports)
    for server_cpus, cells in CELLS.items():
        lines += [
            "", f"### {server_cpus} server CPU{'s' if server_cpus > 1 else ''}", "",
            "| Clients | Load | Req/s | Server time P50 µs | Server time P99 µs | Change of P99 | Scheduled P99 µs | Change "
            "| Whole P99 µs | Change | Late sends P99 µs | Server CPU µs/req | Limited or failed |",
            "| ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | ---: | --- | ---: | ---: | ---: |",
        ]
        for cell in cells:
            rows = cell_rows(reports, cell)

            def both(metric, cell=cell):
                return " / ".join(show(median_value(reports, "compared", cell, arm, metric)) for arm in ("fang", "axum"))

            lines.append("| " + " | ".join((
                str(cell[1]), f"{cell[2]}%", f"{statistics.median(row['rate'] for row in rows):,.0f}" if rows else "n/a",
                both("server_p50_us"), both("server_p99_us"), show_change(compared(reports, cell, "server_p99_us")),
                both("scheduled_p99_us"), show_change(compared(reports, cell, "scheduled_p99_us")),
                both("latency_p99_us"), show_change(compared(reports, cell, "latency_p99_us")),
                both("late_p99_us"), both("server_cpu_us_per_request"),
                f"{sum(row['status'] != 'passed' or limited(row) for row in rows)}/{len(rows)}")) + " |")
        idle = [row["idle_cpu_busy_share"] for cell in cells for row in cell_rows(reports, cell) if row["idle_cpu_busy_share"] is not None]
        if idle:
            lines += ["", f"The other thread of the server's core was busy for {statistics.median(idle):.1%} of a sample at the median "
                          f"and {max(idle):.1%} at most. This includes the start and the warm-up of the servers."]
        trusted = all(check["passed"] for check in found if check["server_cpus"] in (None, server_cpus))
        lines += ["", "All checks pass for this table." if trusted else "**Do not use this table: at least one check does not pass.**"]
    lines += ["", "### Checks", "", "| Check | Server CPUs | Result | Detail |", "| --- | --- | --- | --- |"]
    lines += [f"| {check['name']} | {check['server_cpus'] or 'all'} | {'passed' if check['passed'] else '**not passed**'} | {check['detail']} |"
              for check in found]
    if len(reports) < MIN_RUNNERS:
        lines += ["", f"One run is not enough. Pool {MIN_RUNNERS} to {MAX_RUNNERS} runners before you use a number from these tables."]
    return "\n".join(lines) + "\n"


def measure(bin_dir, output):
    output.mkdir(parents=True, exist_ok=True)
    binaries = {name: bin_dir.resolve() / name for name in ("fang", "fang-copy", "axum", "slow", "client")}
    copies = run.binary_identity({name: binaries[name] for name in ("fang", "fang-copy")})
    if copies["fang"] != copies["fang-copy"]:
        raise ValueError("the copy of the Fang binary differs")
    cpus = sorted(os.sched_getaffinity(0))
    places = placements(cpus)
    env = dict(os.environ)
    metadata = run.metadata(cpus, binaries, output)
    del metadata["client_cpu_count"]  # The placements have the CPUs of the client.
    metadata.update(final_connection="close-at-limit-only", axum_version="0.8.9", binaries=run.binary_identity(binaries), placements=places, rustc_version=subprocess.check_output(
        ["rustc", "--version"], cwd=Path(__file__).parent / "axum", text=True).strip())
    report = dict(schema_version=3, matrix="apart", status="incomplete", metadata=metadata, capacities=[], samples=[])
    binaries.update({arm: binaries["slow"] for arm in CONTROLS})
    # The server and the client get their CPUs below. This process stays away from the core of the server.
    os.sched_setaffinity(0, places[1]["client"])

    def publish():
        (output / "apart-results.json").write_text(json.dumps(report, indent=1) + "\n")
        (output / "summary.md").write_text(summary([report]))

    def take(arm, clients, repetition, diagnostic):
        idle = diagnostic["cpus"]["idle"]
        busy, whole = cpu_times(idle)
        row = run.sample(arm, "plaintext", clients, "keep-alive", repetition, binaries, output, env, diagnostic)
        busy_after, whole_after = cpu_times(idle)
        row["idle_cpu_busy_share"] = (busy_after - busy) / (whole_after - whole) if whole_after > whole else None
        return row

    found = {}
    for case in calibrations(places):
        row = take(*case)
        if row["status"] != "passed":
            report.update(status="failed", reason=f"{row['logs']}: {row['reason']}")
            publish()
            return 1
        found.setdefault((case[-1]["server_cpus"], row["clients"]), {}).setdefault(row["framework"], []).append(row["measurement"]["requests_per_second"])
    # The slower server sets the rate of a cell, so that both get the same rate.
    capacities = {cell: min(statistics.median(rates) for rates in arms.values()) for cell, arms in found.items()}
    report["capacities"] = [dict(server_cpus=server_cpus, clients=clients, requests_per_second=arms)
                            for (server_cpus, clients), arms in found.items()]
    for case in cases(places, capacities):
        row = compact(take(*case), output)
        report["samples"].append(row)
        if row["status"] != "passed":
            print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
        publish()
    report["status"] = "passed" if all(row["status"] == "passed" for row in report["samples"]) else "failed"
    publish()
    return 0 if report["status"] == "passed" else 1


def pool(output, paths):
    reports = [json.loads(path.read_text()) for path in paths]
    revisions = {(report["metadata"]["fang_commit"], report["metadata"]["client_version"],
                  report["metadata"]["binaries"]["axum"]["sha256"]) for report in reports}
    if len(revisions) != 1 or any(report["matrix"] != "apart" or report["schema_version"] != 3 for report in reports):
        raise ValueError("the results are not from the same servers, client and version of this comparison")
    if len({(report["metadata"]["run_id"], report["metadata"]["run_attempt"]) for report in reports}) != len(reports):
        raise ValueError("a run is listed twice")
    output.write_text(summary(reports))
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("run")
    one.add_argument("--bin-dir", type=Path, required=True)
    one.add_argument("--output", type=Path, required=True)
    several = commands.add_parser("pool")
    several.add_argument("--output", type=Path, required=True)
    several.add_argument("results", type=Path, nargs="+", help="apart-results.json of each run")
    args = parser.parse_args()
    return measure(args.bin_dir, args.output) if args.command == "run" else pool(args.output, args.results)


if __name__ == "__main__":
    sys.exit(main())
