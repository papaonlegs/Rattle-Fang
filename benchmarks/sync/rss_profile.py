"""Measure resident pages at synchronized boundaries of the historical sync workloads."""
import argparse
from collections import defaultdict
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import signal
import statistics
import subprocess
import sys
import time

# The CLI runs under -I; import the process-clock helper from this checkout.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import process_clock, timeout

CASES = {"json": (1, 100, 1000), "prepared": (1,), "batch": (1, 10, 100)}
ARMS = ("master", "base", "fast")
LAYOUTS = ("combined", "isolated")
PHASES = ("startup", "warm", "steady", "released", "trimmed")
STATUS_FIELDS = ("VmHWM", "VmRSS", "RssAnon", "RssFile", "RssShmem")
MAP_FIELDS = ("Rss", "Pss", "Anonymous", "Private_Clean", "Private_Dirty", "Swap")
MAP_START = re.compile(r"^([0-9a-f]+)-([0-9a-f]+) [-rwxps]{4} [0-9a-f]+ ([0-9a-f]+):([0-9a-f]+) (\d+)(?:\s+.*)?$")


def kib_fields(lines, required):
    values = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep and key in required:
            match = re.fullmatch(r"\s*(\d+) kB\s*", value)
            if not match or key in values:
                raise ValueError(f"invalid or duplicate procfs field {key}")
            values[key] = int(match[1])
    if set(values) != set(required):
        raise ValueError(f"missing procfs fields {set(required) - set(values)}")
    return values


def parse_smaps(contents, exe_device, exe_inode):
    total = defaultdict(int)
    exe_rss = exe_anon = exe_maps = 0
    current = None
    lines = []
    mappings = 0
    previous_end = 0

    def finish():
        nonlocal exe_rss, exe_anon, exe_maps, mappings
        if current is None:
            if lines:
                raise ValueError("smaps fields before mapping header")
            return
        fields = kib_fields(lines, MAP_FIELDS)
        if fields["Anonymous"] > fields["Rss"]:
            raise ValueError("anonymous pages exceed mapping RSS")
        for key, value in fields.items():
            total[key] += value
        mappings += 1
        if current == (*exe_device, exe_inode):
            exe_maps += 1
            exe_rss += fields["Rss"]
            exe_anon += fields["Anonymous"]

    for line in contents.splitlines():
        match = MAP_START.fullmatch(line)
        if match:
            finish()
            start, end = int(match[1], 16), int(match[2], 16)
            if start >= end or start < previous_end:
                raise ValueError("unsorted or overlapping smaps ranges")
            previous_end = end
            current = (int(match[3], 16), int(match[4], 16), int(match[5]))
            lines = []
        elif re.match(r"^[0-9a-f]+-[0-9a-f]+ ", line):
            raise ValueError("malformed smaps mapping")
        else:
            lines.append(line)
    finish()
    if not mappings or not exe_maps or exe_rss <= 0:
        raise ValueError("missing resident executable mapping")
    return {
        "smaps_rss_kib": total["Rss"],
        "smaps_pss_kib": total["Pss"],
        "smaps_anonymous_kib": total["Anonymous"],
        "smaps_private_kib": total["Private_Clean"] + total["Private_Dirty"],
        "smaps_swap_kib": total["Swap"],
        "executable_map_rss_kib": exe_rss,
        "executable_map_anon_kib": exe_anon,
        "executable_map_nonanon_kib": exe_rss - exe_anon,
        "mapping_count": mappings,
    }


def read_snapshot(pid, expected_executable):
    proc = Path(f"/proc/{pid}")
    executable = (proc / "exe").stat()
    if (executable.st_dev, executable.st_ino) != expected_executable:
        raise ValueError("running executable identity differs from selected binary")
    status = kib_fields((proc / "status").read_text().splitlines(), STATUS_FIELDS)
    maps = parse_smaps((proc / "smaps").read_text(),
                       (os.major(executable.st_dev), os.minor(executable.st_dev)),
                       executable.st_ino)
    return {
        "peak_rss_kib": status["VmHWM"],
        "status_rss_kib": status["VmRSS"],
        "status_anon_kib": status["RssAnon"],
        "status_file_kib": status["RssFile"],
        "status_shmem_kib": status["RssShmem"],
        **maps,
    }


def stopped_snapshot(proc, expected_executable):
    # The protocol first confirms the child has reached a work boundary. Its
    # remaining activity is only the pipe rendezvous. Wait for a real stop
    # before reading the separate procfs files, then resume before releasing it.
    os.kill(proc.pid, signal.SIGSTOP)
    try:
        _, status = os.waitpid(proc.pid, os.WUNTRACED)
        if not os.WIFSTOPPED(status):
            proc.returncode = os.waitstatus_to_exitcode(status)
            raise RuntimeError("child exited before phase snapshot")
        if os.WSTOPSIG(status) != signal.SIGSTOP:
            raise RuntimeError("unexpected child stop signal")
        return read_snapshot(proc.pid, expected_executable)
    finally:
        if proc.returncode is None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except ProcessLookupError:
                pass


def marker(proc, expected):
    got = proc.stdout.readline()
    if got != expected:
        raise ValueError(f"expected phase marker {expected!r}, got {got!r}")


def advance(proc):
    proc.stdin.write(b"G")
    proc.stdin.flush()


def positive_latencies(raw, count):
    if not re.fullmatch(rb"(?:[1-9]\d*\n)+", raw):
        raise ValueError("invalid operation timing output")
    values = list(map(int, raw.splitlines()))
    if len(values) != count:
        raise ValueError("incomplete operation timings")
    return values


def sample(binary, kind, size, mode, count):
    executable = binary.stat()
    identity = executable.st_dev, executable.st_ino
    command = [str(binary), kind, mode, str(size), str(count), "--rss-phases"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        signal.alarm(300)
        try:
            marker(proc, b"STARTUP\n")
            startup = stopped_snapshot(proc, identity)
            advance(proc)
            ready = re.fullmatch(rb"READY ([0-9]+) ([0-9]+)\n", proc.stdout.readline())
            if not ready:
                raise ValueError("missing or invalid READY marker")
            sample_capacity, tracked_capacity = map(int, ready.groups())
            if sample_capacity < count * 16:
                raise ValueError("latency vector capacity smaller than operation count")
            warm = stopped_snapshot(proc, identity)
            clock = process_clock(proc.pid)
            before = time.clock_gettime_ns(clock)
            advance(proc)
            done = re.fullmatch(rb"DONE ([1-9]\d*)\n", proc.stdout.readline())
            if not done:
                raise ValueError("missing or invalid DONE marker")
            cpu = time.clock_gettime_ns(clock) - before
            if cpu < 0:
                raise ValueError("process clock moved backwards")
            steady = stopped_snapshot(proc, identity)
            advance(proc)
            raw = b"".join(proc.stdout.readline() for _ in range(count))
            values = positive_latencies(raw, count)
            marker(proc, b"RELEASED\n")
            released = stopped_snapshot(proc, identity)
            advance(proc)
            marker(proc, b"TRIMMED\n")
            trimmed = stopped_snapshot(proc, identity)
            trailing, _ = proc.communicate(b"S", timeout=60)
            if proc.returncode or trailing:
                raise RuntimeError(f"sync RSS child exited with {proc.returncode} or unexpected trailing output")
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                proc.kill()
    elapsed = int(done[1])
    return {
        "phases": {"startup": startup, "warm": warm, "steady": steady, "released": released, "trimmed": trimmed},
        "sample_capacity_bytes": sample_capacity,
        "tracked_workload_capacity_bytes": tracked_capacity,
        "cpu_ns": cpu,
        "elapsed_ns": elapsed,
        "cpu_ns_per_op": cpu / count if cpu > 0 else None,
        "ops_per_s": count * 1e9 / elapsed,
        "p99_ns": sorted(values)[(count * 99 + 99) // 100 - 1],
        "latencies_ns": values,
    }


def matrix(executables, count):
    fingerprints = {}
    for key, path in executables.items():
        path = path.resolve(strict=True)
        executable = path.stat()
        if not path.is_file() or not os.access(path, os.X_OK):
            raise ValueError("benchmark binary is not executable")
        fingerprints[key] = {"binary_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                             "binary_size_bytes": executable.st_size}
        executables[key] = path

    for kind, sizes in CASES.items():
        isolated = "json" if kind == "json" else "postgres"
        for size in sizes:
            # One complete set of arm permutations. Alternate which link
            # profile runs first inside each arm, without overlapping children.
            for pair, order in enumerate(itertools.permutations(ARMS)):
                layouts = LAYOUTS if pair % 2 == 0 else tuple(reversed(LAYOUTS))
                for arm_position, arm in enumerate(order):
                    revision = "reference" if arm == "master" else "candidate"
                    mode = "fast" if arm == "fast" else "base"
                    for layout_position, layout in enumerate(layouts):
                        key = revision, "combined" if layout == "combined" else isolated
                        result = sample(executables[key], kind, size, mode, count)
                        yield dict(result, **fingerprints[key], case=kind, size=size,
                                   pair=pair, mode=arm, layout=layout, operations=count,
                                   position=arm_position * len(LAYOUTS) + layout_position)
    for key, path in executables.items():
        identity = fingerprints[key]
        if (hashlib.sha256(path.read_bytes()).hexdigest() != identity["binary_sha256"]
                or path.stat().st_size != identity["binary_size_bytes"]):
            raise ValueError("benchmark binary changed during measurement")


def load_complete(path):
    data = {}
    expected = [(case, size, pair, arm, layout, position)
                for case, sizes in CASES.items() for size in sizes
                for pair, order in enumerate(itertools.permutations(ARMS))
                for position, (arm, layout) in enumerate(itertools.product(
                    order, LAYOUTS if pair % 2 == 0 else tuple(reversed(LAYOUTS))))]
    count = None
    fingerprints = {}
    for index, line in enumerate(path.read_text().splitlines()):
        row = json.loads(line)
        key = tuple(row[k] for k in ("case", "size", "pair", "mode", "layout"))
        if (index >= len(expected) or (*key, row["position"]) != expected[index] or key in data
                or any(type(row[k]) is not int for k in ("size", "pair", "position"))):
            raise ValueError("unexpected, disordered or duplicate RSS sample")
        if count is None:
            count = row["operations"]
        if row["operations"] != count or len(row["latencies_ns"]) != count:
            raise ValueError("inconsistent operation count")
        if type(count) is not int or not 100 <= count <= 100000 or any(
                type(v) is not int or v <= 0 for v in row["latencies_ns"]):
            raise ValueError("invalid operation timings")
        if type(row["sample_capacity_bytes"]) is not int or row["sample_capacity_bytes"] < count * 16:
            raise ValueError("invalid sample-vector capacity")
        if type(row["tracked_workload_capacity_bytes"]) is not int or row["tracked_workload_capacity_bytes"] < 0:
            raise ValueError("invalid tracked workload capacity")
        if row["p99_ns"] != sorted(row["latencies_ns"])[(count * 99 + 99) // 100 - 1]:
            raise ValueError("incorrect P99")
        if set(row["phases"]) != set(PHASES):
            raise ValueError("missing RSS phase")
        for phase in PHASES:
            if set(row["phases"][phase]) != SNAPSHOT_FIELDS:
                raise ValueError("missing or unexpected RSS field")
            view = row["phases"][phase]
            if any(type(v) is not int or v < 0 for v in view.values()):
                raise ValueError("invalid RSS field")
            if (not view["mapping_count"] or not view["executable_map_rss_kib"]
                    or view["smaps_anonymous_kib"] > view["smaps_rss_kib"]
                    or view["executable_map_anon_kib"] + view["executable_map_nonanon_kib"]
                        != view["executable_map_rss_kib"]
                    or view["executable_map_rss_kib"] > view["smaps_rss_kib"]):
                raise ValueError("inconsistent mapping RSS")
        if (not re.fullmatch(r"[a-f0-9]{64}", row["binary_sha256"])
                or type(row["binary_size_bytes"]) is not int or row["binary_size_bytes"] <= 0):
            raise ValueError("invalid executable identity")
        case, _, _, arm, layout = key
        executable = ("reference" if arm == "master" else "candidate",
                      "combined" if layout == "combined" else "json" if case == "json" else "postgres")
        identity = row["binary_sha256"], row["binary_size_bytes"]
        if fingerprints.setdefault(executable, identity) != identity:
            raise ValueError("executable identity changed within matrix")
        if (type(row["elapsed_ns"]) is not int or row["elapsed_ns"] <= 0
                or row["ops_per_s"] != count * 1e9 / row["elapsed_ns"]):
            raise ValueError("incorrect operation throughput")
        if (type(row["cpu_ns"]) is not int or row["cpu_ns"] < 0
                or row["cpu_ns_per_op"] != (row["cpu_ns"] / count if row["cpu_ns"] else None)):
            raise ValueError("incorrect CPU metric")
        data[key] = row
    if len(data) != len(expected):
        raise ValueError("incomplete RSS matrix")
    return data, fingerprints


SNAPSHOT_FIELDS = {
    "peak_rss_kib", "status_rss_kib", "status_anon_kib", "status_file_kib", "status_shmem_kib",
    "smaps_rss_kib", "smaps_pss_kib", "smaps_anonymous_kib", "smaps_private_kib", "smaps_swap_kib",
    "executable_map_rss_kib", "executable_map_anon_kib", "executable_map_nonanon_kib", "mapping_count",
}


def summarize(values):
    if any(v is None for v in values):
        return "—"
    return f"{statistics.median(values):.1f} ({min(values):.1f}…{max(values):.1f})"


def paired(left, right):
    if any(v is None for v in left + right):
        return "—"
    return summarize([b - a for a, b in zip(left, right, strict=True)])


def report(path):
    data, fingerprints = load_complete(path)
    print("## Historical source RSS attribution\n")
    print("All entries are median (min…max) over six ordered pairs. "
          "Memory deltas are absolute KiB, not percentages. "
          "File/anon status accounting is approximate; smaps and executable mapping RSS are separate observations.\n")
    print("| Revision | Link profile | Executable bytes | SHA-256 |\n|---|---|---:|---|")
    for (revision, link), (digest, size) in sorted(fingerprints.items()):
        print(f"| {revision} | {link} | {size} | `{digest}` |")
    for layout in LAYOUTS:
        print(f"\n### {layout} link profile: RSS by phase\n")
        print("| Case | Size | Phase | Arm | RSS smaps KiB | Anon smaps KiB | File status KiB | "
              "Executable map RSS KiB | Peak status KiB |\n|---|---:|---|---|---:|---:|---:|---:|---:|")
        for case, sizes in CASES.items():
            for size in sizes:
                for phase in PHASES:
                    for arm in ARMS:
                        rows = [data[case, size, i, arm, layout]["phases"][phase] for i in range(6)]
                        fields = ("smaps_rss_kib", "smaps_anonymous_kib", "status_file_kib",
                                  "executable_map_rss_kib", "peak_rss_kib")
                        cells = [summarize([row[field] for row in rows]) for field in fields]
                        print(f"| {case} | {size} | {phase} | {arm} | " + " | ".join(cells) + " |")
    print("\n### Paired memory deltas (KiB)\n")
    print("| Case | Size | Phase | Comparison | RSS smaps | Anon smaps | File status | Executable map RSS | Peak status |\n"
          "|---|---:|---|---|---:|---:|---:|---:|---:|")
    comparisons = [(f"{layout}: {arm}→fast", (arm, layout), ("fast", layout))
                   for layout in LAYOUTS for arm in ("master", "base")]
    comparisons += [(f"{arm}: combined→isolated", (arm, "combined"), (arm, "isolated")) for arm in ARMS]
    for case, sizes in CASES.items():
        for size in sizes:
            for phase in PHASES:
                for title, left, right in comparisons:
                    cells = []
                    for field in ("smaps_rss_kib", "smaps_anonymous_kib", "status_file_kib",
                                  "executable_map_rss_kib", "peak_rss_kib"):
                        values = [[data[(case, size, i, *arm)]["phases"][phase][field] for i in range(6)]
                                  for arm in (left, right)]
                        cells.append(paired(*values))
                    print(f"| {case} | {size} | {phase} | {title} | " + " | ".join(cells) + " |")
    print("\n### Measured operation interval\n")
    print("| Case | Size | Link | Arm | ops/s | CPU µs/op | P99 µs |\n|---|---:|---|---|---:|---:|---:|")
    for case, sizes in CASES.items():
        for size in sizes:
            for layout in LAYOUTS:
                for arm in ARMS:
                    rows = [data[case, size, i, arm, layout] for i in range(6)]
                    cells = [summarize([row[field] / scale if row[field] is not None else None for row in rows])
                             for field, scale in (("ops_per_s", 1), ("cpu_ns_per_op", 1000), ("p99_ns", 1000))]
                    print(f"| {case} | {size} | {layout} | {arm} | " + " | ".join(cells) + " |")
    print("\n### Anonymous growth and known live capacity\n")
    print("Known capacity covers the latency vector and the explicit reference-document or batch-row vector; "
          "the driver's other live capacities are not exposed. Released follows scope exit; trimmed follows "
          "the pinned allocator's explicit release_kept call. The released→trimmed delta observes the effect "
          "of that intervention, not the allocator's total reserved bytes. The remaining anonymous RSS is "
          "not an allocator-only measurement.\n")
    print("| Case | Size | Link | Arm | Sample capacity bytes | Tracked workload capacity bytes | "
          "Warm→steady anon KiB | Startup→released anon KiB | Steady→released anon KiB | "
          "Released→trimmed anon KiB | Released→trimmed RSS KiB |\n"
          "|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for case, sizes in CASES.items():
        for size in sizes:
            for layout in LAYOUTS:
                for arm in ARMS:
                    rows = [data[case, size, i, arm, layout] for i in range(6)]
                    cells = [summarize([row[field] for row in rows]) for field in
                             ("sample_capacity_bytes", "tracked_workload_capacity_bytes")]
                    comparisons = (("warm", "steady", "smaps_anonymous_kib"),
                                   ("startup", "released", "smaps_anonymous_kib"),
                                   ("steady", "released", "smaps_anonymous_kib"),
                                   ("released", "trimmed", "smaps_anonymous_kib"),
                                   ("released", "trimmed", "smaps_rss_kib"))
                    for before, after, field in comparisons:
                        cells.append(paired(*[[row["phases"][phase][field] for row in rows]
                                              for phase in (before, after)]))
                    print(f"| {case} | {size} | {layout} | {arm} | " + " | ".join(cells) + " |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("measure")
    for revision in ("reference", "candidate"):
        for layout in ("combined", "json", "postgres"):
            run.add_argument(f"--{revision}-{layout}", type=Path, required=True)
    run.add_argument("--operations", type=int, default=512)
    render = commands.add_parser("report")
    render.add_argument("samples", type=Path)
    args = parser.parse_args()
    if args.command == "report":
        report(args.samples)
        return
    if not 100 <= args.operations <= 100000:
        parser.error("use 100..100000 operations")
    signal.signal(signal.SIGALRM, timeout)
    executables = {(revision, layout): getattr(args, f"{revision}_{layout}")
                   for revision in ("reference", "candidate")
                   for layout in ("combined", "json", "postgres")}
    for row in matrix(executables, args.operations):
        print(json.dumps(row, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
