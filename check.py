"""Check one run of `h2_paced.py --persistent` from its raw records alone, without the code that measured.

python3 -I check.py DIRECTORY   (metadata.json, samples.jsonl.xz and summary.md of the run)

A run that also recorded what the host took, `machine-3`, has more columns, and `end.json`.
"""
import collections, hashlib, json, lzma, statistics, sys
from pathlib import Path

root = Path(sys.argv[1])
meta = json.loads((root / "metadata.json").read_text())
rows = [json.loads(line) for line in lzma.open(root / "samples.jsonl.xz", "rt")]
text = (root / "summary.md").read_text()
assert len(rows) == len(meta["plan"]) == 66 and len(set(meta["binaries"].values())) == 1 and len(meta["binaries"]) == 4
more = "| Stolen ticks |" in text
if more:  # The run ended by itself, with these samples, and in the place where it began.
    end = json.loads((root / "end.json").read_text())
    assert end["samples_sha256"] == hashlib.sha256(lzma.open(root / "samples.jsonl.xz").read()).hexdigest()
    assert end["binaries"] == meta["binaries"] and all(end[name] == meta[name] for name in ("boot", "group", "cpu_limits", "affinity"))


def rank(values, percent):  # nearest rank, with ten observations beyond it
    values = sorted(values)
    at = -(-len(values) * round(10 * percent) // 1000)
    return values[at - 1] if len(values) - at >= 10 or percent == 50 else None


def ms(value):
    return "n/a" if value is None else f"{value / 1e6:.3f}"


pools, order, totals = collections.defaultdict(list), collections.defaultdict(list), collections.Counter()
for number, (row, plan) in enumerate(zip(rows, meta["plan"])):
    case = row["case"]
    assert row["sequence"] == number and [row["repetition"], row["placement"], row["arm"], case] == plan and not row["errors"] and row["exit"] == 0
    assert row["server_cpus"] == ([0, 1, 2, 3] if row["placement"] == "shared" else row["server_cpus"]) and set(map(tuple, row["affinity_before"] + row["affinity_after"])) == {tuple(row["server_cpus"])}
    if row["placement"] == "split":
        assert len(row["server_cpus"]) == len(row["client_cpus"]) == 2 and not set(row["server_cpus"]) & set(row["client_cpus"])
    if not row["repetition"]:
        continue
    lanes, period, streams = case["lanes"], 10 ** 9 // 48, row["streams"]
    assert row["occupied"] == [lanes] and len(streams) == 1024 * lanes and {(lane, number) for lane, _, number, *_ in streams} == {(lane, 2 * wave + 1) for lane in range(lanes) for wave in range(1024)}
    assert len(row["connections"]) == lanes
    sent = collections.defaultdict(list)
    for lane, _, number, due, start, stop in streams:
        assert due == number // 2 * period + lane * period // lanes and due <= start < stop
        sent[lane].append((number, start, stop))
    late, answer, whole = [s - d for *_, d, s, _ in streams], [e - s for *_, s, e in streams], [e - d for *_, d, _, e in streams]
    # Never two streams open on a connection, and never faster than the server allows.
    closest = 10 ** 18
    for lane in sent.values():
        lane.sort()
        for before, after in zip(lane, lane[1:]):
            assert before[2] <= after[1]
            closest = min(closest, after[1] - before[1])
    assert closest >= 10 ** 9 / 64, closest
    speed = [sum(1023e9 / (lane[-1][at] - lane[0][at]) for lane in sent.values()) for at in (1, 2)]
    cpu = {name: (row["after"][name] - row["before"][name]) / (row["after"]["wall_ns"] - row["before"]["wall_ns"]) for name in ("client_ns", "server_ns")}
    cells = [f"| {lanes} | {row['placement']} | {row['arm']} | {row['repetition']} | {48 * lanes} | {speed[0]:.2f} | {speed[1]:.2f} "]
    if more:
        before, after = row["process"]
        assert before == after and before["image"] == meta["original"] and before["group"] == meta["group"]
        cells[0] += f"| {len(streams) * 1e9 / (row['after']['wall_ns'] - row['before']['wall_ns']):.2f} "
    cells += [", ".join(ms(value) for value in (rank(found, 50), rank(found, 99), rank(found, 99.9), max(found))) for found in (late, answer, whole)]
    line = f"{cells[0]}| {cells[1]} | {sum(x > 10 ** 6 for x in late)}/{len(late)} | {sum(x >= period for x in late)}/{len(late)} | {cpu['client_ns']:.3f} | {cpu['server_ns']:.3f} | {cells[2]} | {cells[3]} |"
    if more:
        first, last = row["host"]
        stolen = sum(last["steal"][cpu] - ticks for cpu, ticks in first["steal"].items())
        groups = [b["nr_throttled"] - a["nr_throttled"] if "unavailable" not in (a, b) else "unavailable" for a, b in zip(first["throttled"], last["throttled"], strict=True)]
        line += f" {stolen} | {' / '.join(map(str, groups))} |"
        totals["stolen ticks"] += stolen
    assert line in text, line
    key = lanes, row["placement"]
    pools[key, row["arm"]].append((late, answer, whole, 1e-3 * (row["after"]["server_ns"] - row["before"]["server_ns"]) / len(streams), row["metrics"]["limited"]))
    order[key].append(row["arm"])
    totals["streams"] += len(streams)
    totals["late by over 1 ms"] += sum(x > 10 ** 6 for x in late)
    totals["late by a period"] += sum(x >= period for x in late)
    totals["limited samples"] += row["metrics"]["limited"]
    for name, value in row["kernel"].items():
        totals[f"kernel {name}"] += value or 0
for (lanes, placement), arms in order.items():
    blocks = [arms[at:at + 4] for at in range(0, 16, 4)]
    assert all(len({block[place] for block in blocks}) == 4 for place in range(4)) and len({pair for block in blocks for pair in zip(block, block[1:])}) == 12
    found = [pools[(lanes, placement), arm] for arm in sorted(meta["binaries"])]
    for name, values in (
            ("send to response P50 ms, median of four samples", [statistics.median(rank(x[1], 50) for x in own) / 1e6 for own in found]),
            ("send to response P99 ms, median of four samples", [statistics.median(rank(x[1], 99) for x in own) / 1e6 for own in found]),
            ("server CPU us/stream, median of four samples", [statistics.median(x[3] for x in own) for own in found]),
            *((f"{name} P99.9 ms, four samples together", [rank(sum((x[at] for x in own), []), 99.9) / 1e6 for own in found])
              for at, name in enumerate(("late start", "send to response", "due time to response")))):
        line = f"| {lanes} | {placement} | {name} | {', '.join(f'{v:.3f}' for v in values)} | {100 * (max(values) / min(values) - 1):.2f}% | {', '.join(str(sum(x[4] for x in own)) for own in found)} |"
        assert line in text, line
print("agrees:", dict(totals))
