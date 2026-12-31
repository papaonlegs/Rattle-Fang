"""Measure both arms on one runner, retaining operation-level timings."""
import itertools
import json
import math
import os
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
import tempfile


def child(args, notes=None):
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen(args, stdout=output, stderr=notes) as proc:
            _, status, usage = os.wait4(proc.pid, 0)
            proc.returncode = os.waitstatus_to_exitcode(status)
            if proc.returncode:
                raise RuntimeError(f"child exited with {proc.returncode}")
        output.seek(0)
        rows = [list(map(int, line.split())) for line in output]
    return rows, dict(cpu_us=1e6 * (usage.ru_utime + usage.ru_stime),
                      peak_rss_kib=usage.ru_maxrss)


def postgres(exe, arm, case):
    pool, policy, work = case
    rows, sample = child([exe, pool, policy, arm, work])
    assert len(rows) == 1000 and all(len(row) == 4 for row in rows)
    exchanges, resets, hits, times = zip(*rows)
    assert min(times) > 0
    sample.update(exchanges=sum(exchanges), resets=sum(resets), hits=sum(hits),
                  latency_ns=times, p99_us=sorted(times)[989] / 1000,
                  completed=len(times), ops_s=len(times)*1e9/sum(times))
    return sample


def server_cpu_us():
    """CPU time of the disposable PostgreSQL container, with all of its processes."""
    path = Path(f"/sys/fs/cgroup/system.slice/docker-{os.environ['PG_CONTAINER']}.scope/cpu.stat")
    return int(re.search(r"^usage_usec (\d+)$", path.read_text(), re.M)[1])


def variants(exe, arm, case):
    """One opt-in of the managed scoped transaction, or the control that repeats the baseline."""
    pool, change, work = case
    api = change if arm == "changed" and change != "control" else "managed"
    with tempfile.TemporaryFile() as notes:
        before = server_cpu_us()
        rows, sample = child([exe, pool, "scoped", api, work], notes)
        server = server_cpu_us() - before
        notes.seek(0)
        parses, reused, size = map(int, re.fullmatch(
            rb"registered inserts: (\d+) parses, (\d+) hits, (\d+) request bytes\n", notes.read()).groups())
    assert len(rows) == 1000 and all(len(row) == 4 for row in rows)
    exchanges, resets, hits, times = zip(*rows)
    begin, read = 1, work.startswith("mixed")
    # BEGIN, the insert or its batch, COMMIT, and the read unless BEGIN carries it.
    assert set(exchanges) == {begin + 2 + (read and api != "pipelined")}, set(exchanges)
    assert sum(resets) == 0 and sum(hits) == 1000 * read
    # The warmup wave is included, and a batch parses once. Prepared inserts parse once on each connection.
    assert parses + reused == 1000 + int(pool)
    assert parses == (int(pool) if api == "prepared" else 1000 + int(pool)), parses
    ordered = sorted(times)
    sample.update(api=api, exchanges=sum(exchanges), hits=sum(hits), insert_parses=parses, insert_hits=reused,
                  insert_request_bytes=size, server_cpu_us=server, server_cpu_us_op=server / len(times),
                  latency_ns=times, p50_us=ordered[499] / 1000, p95_us=ordered[949] / 1000,
                  p99_us=ordered[989] / 1000, completed=len(times), ops_s=len(times) * 1e9 / sum(times))
    return sample


def workers(exe, arm, case):
    clients, load = case
    rows, sample = child([exe, arm, clients, load])
    elapsed, refused, contended = rows.pop(0)
    waits = [value for value, in rows]
    assert waits and len(waits) + refused == 256 * int(clients)
    assert load == "saturated" or refused == 0
    sample.update(completed=len(waits), rejected=refused, contended=contended, wait_ns=waits,
                  ops_s=len(waits)*1e9/elapsed, elapsed_ns=elapsed,
                  p99_us=sorted(waits)[math.ceil(.99*len(waits))-1]/1000)
    return sample


def secrets(exe, arm, case):
    count = 1000000
    rows, sample = child([exe, arm, str(count)])
    (elapsed, checksum), = rows
    n = count % 251
    assert checksum == count//251 * 125 * 251 + n*(n-1)//2
    sample.update(completed=count, elapsed_ns=elapsed, ops_s=count*1e9/elapsed)
    return sample


def allocations(exe):
    helper = Path(__file__).resolve().parents[1] / "sync/measure.py"
    spec = importlib.util.spec_from_file_location("sync_measure", helper)
    meter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(meter)
    binary = str(Path(exe).with_name("sync_allocations").resolve())
    meter.calibrate(binary)
    readings = []
    for arm in ("local", "owned"):
        totals = []
        for count in (8, 16):
            raw = subprocess.check_output(meter.debugger([binary, arm, str(count)]),
                                          timeout=90)
            counters = meter.counts(raw)
            totals.append(counters)
            calls = sum(counters[::2])
            size = sum(counters[1::2])
            # Owned storage adds a sentinel byte to the 96-byte value.
            expected = (count, count*97) if arm == "owned" else (0, 0)
            if (calls, size) != expected:
                raise RuntimeError(f"unexpected Rattle heap requests: {arm} {count} {counters}")
        readings.append(dict(arm=arm, requests=totals, counts=[8, 16],
                             calls_per_op=calls/count, bytes_per_op=size/count))
    return readings


def main(name, exe):
    table = {
        "postgres": (postgres, ["direct", "managed"], itertools.product(
            ["1", "100"], ["strict", "scoped"], ["single", "batch", "mixed"])),
        "postgres-variants": (variants, ["baseline", "changed"], [
            (pool, change, work) for pool in ("1", "100") for change, works in (
                ("control", ("single", "mixed")), ("prepared", ("single", "batch", "mixed")),
                ("pipelined", ("mixed", "mixed-batch"))) for work in works]),
        "workers": (workers, ["local", "executor"], itertools.product(
            ["1", "4", "16"], ["steady", "saturated"])),
        "secrets": (secrets, ["local", "owned"], [("96",)]),
    }
    run, arms, cases = table[name]
    cases = list(cases)
    for pair in range(6):
        order = arms if pair % 2 == 0 else arms[::-1]
        for case in cases if pair % 2 == 0 else cases[::-1]:
            matched = []
            for arm in order:
                row = run(exe, arm, case)
                row.update(arm=arm, pair=pair, case=case, cpu_us_op=row["cpu_us"]/row["completed"])
                print(json.dumps(row), flush=True)
                if name == "postgres":
                    matched.append(tuple(row[k] for k in ("exchanges", "resets", "hits")))
            if matched and matched[0] != matched[1]:
                raise RuntimeError(f"protocol mismatch {case} {matched}")
    if name == "secrets":
        print(json.dumps(dict(profiler="rattle-heap", allocations=allocations(exe))))
    print(json.dumps(dict(complete=True, rows=len(cases)*12)))


if __name__ == "__main__":
    main(*sys.argv[1:])
