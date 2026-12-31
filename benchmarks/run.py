#!/usr/bin/env python3
"""Run the pinned loopback benchmark executables on a GitHub-hosted Linux runner."""

import argparse
from bisect import bisect_right
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import platform
import resource
import re
import socket
import statistics
import subprocess
import sys
import time


REQUESTS = 4096
REPETITIONS = 2
ROUTINE_CLIENTS = (1, 16)
EXTENDED_CLIENTS = (64, 256, 1024)
LATENCY_REQUESTS = 65536
LATENCY_REPETITIONS = 6
LATENCY_CLIENTS = (16, 64, 256, 1024)
WAITING_REPETITIONS = 4
WAITING_ASYNC_REQUESTS = 16384
WAITING_ASYNC_REPETITIONS = 5
WAITING_DELAYS = (1, 20, 100)
WAITING_WORKERS = (64, 256, 1024)
MEMORY_WORKERS = (64, 256, 512, 768, 1024)
MEMORY_REPETITIONS = len(MEMORY_WORKERS)
ADAPTIVE_ARMS = ("fixed-64", "fixed-1024", "adaptive")
ADAPTIVE_QUIET_SECONDS = 3.0
MEMORY_QUIET_SECONDS = 1.0
STACK_THREAD_LIMIT = 2048
SSE_STREAMS = 64
SSE_HOLD_SECONDS = 3
SSE_PROBES = 16
WORKLOADS = ("plaintext", "json")
KERATINE_COMMIT = "5d84eab947e4fee822792d3d63e0abb3be192a91"
KERATINE_REQUESTS = 16384
KERATINE_REPETITIONS = 4
KERATINE_CLIENTS = (1, 16, 64)
RATE_CLIENTS = (64, 256, 1024)
RATE_SHARES = (50, 65, 80)
RATE_REQUESTS = 131072
RATE_BATCH = 64
RATE_REPETITIONS = 4
RATE_CALIBRATIONS = 3
RATE_MET = 0.99
CLIENT_CPU_LIMIT = 0.9
LATE_TAIL_LIMIT = 0.5
TARGETS = {"gin": "Gin", "axum": "Axum"}
ROUTINE_TARGETS = {**TARGETS, "keratine": "Keratine"}
TARGET_MATRICES = ("routine", "extended", "latency", "waiting-async")
FANG_ONLY_MATRICES = ("fang-routine", "fang-extended", "fang-latency")
MAX_FANG_REVISIONS = 5
SERVER_TIMEOUT = 10
MAX_READY_BYTES = 128
CLIENT_TIMEOUT = 120
SS_INTERVAL = 0.020
SS_LIMIT = 512


def unavailable(reason):
    return {"value": None, "status": "unavailable", "reason": reason}


def observed(value):
    return {"value": value, "status": "measured"}


def cpu_ticks(pid):
    # The parenthesized comm field can contain spaces and closing parentheses.
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return int(fields[11]) + int(fields[12])


def cpu_snapshot(pid):
    try:
        return (cpu_ticks(pid), time.monotonic())
    except (OSError, ValueError, IndexError):
        return None


def measured_usage(difference):
    """Return a CPU difference, or None if it is missing or below the resolution of its counter."""
    return difference if difference is not None and difference > 0 else None


def server_cpu_us_per_request(phase):
    window = phase["server_cpu_window"]
    ticks = measured_usage(window["delta_ticks"])
    return None if ticks is None else 1e6 * ticks / window["ticks_per_second"] / phase["successes"]


def cpu_percent(before, after):
    if before is None or after is None:
        return unavailable("server CPU counters were not readable")
    ticks = measured_usage(after[0] - before[0])
    if ticks is None:
        return unavailable("server CPU delta is below the procfs clock-tick resolution")
    return observed(100 * ticks / os.sysconf("SC_CLK_TCK") / (after[1] - before[1]))


def context_switches(pid, proc=Path("/proc")):
    """Count the voluntary and involuntary context switches of all threads of a server."""
    counts = []
    try:
        for status in (proc / str(pid) / "task").glob("*/status"):
            counts += [int(line.split()[1]) for line in status.read_text().splitlines()
                       if line.startswith(("voluntary_ctxt_switches:", "nonvoluntary_ctxt_switches:"))]
    except (OSError, ValueError, IndexError) as error:
        return unavailable(f"server context switches were not readable: {error}")
    return observed(sum(counts)) if counts else unavailable("server threads were not readable")


def children_cpu_seconds():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return usage.ru_utime + usage.ru_stime


def peak_rss(pid):
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                _, value, unit = line.split()
                if unit == "kB" and int(value) > 0:
                    return observed(int(value) * 1024)
    except (OSError, ValueError):
        pass
    return unavailable("server VmHWM was not readable or not reported")


def stack_mapping_residency(pid, smaps, proc=Path("/proc")):
    """Bounded, passive attribution to VMAs containing sampled thread stack pointers.

    A VMA can include TLS or other data. This is not exact stack usage or an
    allocator attribution. Missing/active threads and unmapped pointers remain
    visible, and raw syscall arguments, pointers and TIDs are not exported.
    """
    mappings = []
    current = None
    for line in smaps.splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) >= 5 and "-" in fields[0] and len(fields[1]) == 4:
            try:
                start, end = (int(value, 16) for value in fields[0].split("-", 1))
            except ValueError:
                continue
            name = fields[5] if len(fields) == 6 else ""
            current = dict(start=start, end=end, size_bytes=end - start,
                           candidate=(fields[1] == "rw-p" and
                                      (not name or name == "[stack]" or name.startswith("[anon:"))))
            mappings.append(current)
        elif current is not None and len(fields) == 3 and fields[2] == "kB":
            metric = {"Rss:": "rss_bytes", "Pss:": "pss_bytes",
                      "Private_Dirty:": "private_dirty_bytes"}.get(fields[0])
            if metric:
                try:
                    current[metric] = int(fields[1]) * 1024
                except ValueError:
                    pass
    if not mappings:
        return unavailable("no readable smaps VMA headers")
    mappings.sort(key=lambda item: item["start"])
    starts = [item["start"] for item in mappings]
    try:
        tasks = sorted((proc / str(pid) / "task").iterdir())
    except OSError as error:
        return unavailable(f"thread enumeration unavailable: {error.strerror}")
    coverage = dict(threads=len(tasks), sampled=0, matched=0, running=0,
                    inaccessible=0, malformed=0, outside_candidate=0, capped=0)
    matched = set()
    for task in tasks[:STACK_THREAD_LIMIT]:
        coverage["sampled"] += 1
        try:
            # The final two fields of a stopped-in-syscall record are SP and IP.
            # Running threads can change state between observations; do not stop them.
            fields = (task / "syscall").read_text().split()
        except OSError:
            coverage["inaccessible"] += 1
            continue
        if fields == ["running"]:
            coverage["running"] += 1
            continue
        try:
            if len(fields) not in (3, 9):
                raise ValueError("unexpected syscall record")
            number = int(fields[0])
            if (len(fields) == 3) != (number == -1):
                raise ValueError("unexpected syscall fields")
            pointer = int(fields[-2], 16)
        except (ValueError, IndexError):
            coverage["malformed"] += 1
            continue
        index = bisect_right(starts, pointer) - 1
        if index < 0 or pointer >= mappings[index]["end"] or not mappings[index]["candidate"]:
            coverage["outside_candidate"] += 1
            continue
        coverage["matched"] += 1
        matched.add(index)
    coverage["capped"] = max(0, len(tasks) - STACK_THREAD_LIMIT)
    result = dict(coverage=coverage, unique_mappings=len(matched))
    if not matched:
        return dict(unavailable("no thread stack pointer matched a private writable anonymous VMA"),
                    **result)
    for metric in ("size_bytes", "rss_bytes", "pss_bytes", "private_dirty_bytes"):
        values = [mappings[index].get(metric) for index in matched]
        result[metric] = sum(values) if None not in values else None
    return observed(result)


def process_memory(pid, logs, phase, keep_maps=False, proc=Path("/proc"), attribute_stacks=False):
    """Snapshot residency outside measured request time; maps may be unavailable."""
    root = proc / str(pid)
    report = {}
    fields = {
        "status": {"VmSize", "VmRSS", "VmHWM", "RssAnon", "RssFile", "RssShmem", "VmStk", "Threads"},
        "smaps_rollup": {"Rss", "Pss", "Anonymous", "Private_Clean", "Private_Dirty", "Shared_Clean", "Shared_Dirty"},
    }
    for source, keys in fields.items():
        try:
            values = {}
            for line in (root / source).read_text().splitlines():
                key, _, tail = line.partition(":")
                if key not in keys:
                    continue
                pieces = tail.split()
                if len(pieces) == 1 and key == "Threads":
                    values[key] = int(pieces[0])
                elif len(pieces) == 2 and pieces[1] == "kB":
                    values[key] = int(pieces[0]) * 1024
            report[source] = observed(values) if values else unavailable("memory fields were absent")
        except (OSError, ValueError) as error:
            report[source] = unavailable(f"memory snapshot unavailable: {error}")
    if keep_maps or attribute_stacks:
        try:
            maps = (root / "smaps").read_text()
            if keep_maps:
                (logs / f"{phase}.smaps").write_text(maps)
                report["maps"] = observed(f"{phase}.smaps")
            if attribute_stacks:
                report["stack_mappings"] = stack_mapping_residency(pid, maps, proc)
        except OSError as error:
            if keep_maps:
                report["maps"] = unavailable(f"memory map snapshot unavailable: {error}")
            if attribute_stacks:
                report["stack_mappings"] = unavailable("memory map snapshot unavailable")
    return report


def await_port(server, stdout):
    """Wait for a complete port announcement in the server's growing log."""
    def require_running():
        if server.poll() is not None:
            raise RuntimeError(f"server exited before readiness: {server.returncode}")

    deadline = time.monotonic() + SERVER_TIMEOUT
    pending = b""
    skipping = False
    with stdout.open("rb") as stream:
        while time.monotonic() < deadline:
            require_running()
            piece = stream.readline(MAX_READY_BYTES + 1 - len(pending))
            if not piece:
                time.sleep(max(0, min(0.05, deadline - time.monotonic())))
                continue
            # A suffix of a long diagnostic is never a new announcement.
            if skipping:
                skipping = not piece.endswith(b"\n")
                continue
            pending += piece
            if len(pending) > MAX_READY_BYTES:
                if pending.startswith(b"READY "):
                    raise RuntimeError("server readiness record exceeds byte limit")
                skipping = not pending.endswith(b"\n")
                pending = b""
                continue
            if not pending.endswith(b"\n"):
                continue
            record, pending = pending, b""
            if not record.startswith(b"READY "):
                continue
            digits = record.removeprefix(b"READY ")[:-1].removesuffix(b"\r")
            port = int(digits) if digits.isdigit() else 0
            if not 1 <= port <= 65535:
                raise RuntimeError("invalid server readiness record")
            require_running()
            if time.monotonic() < deadline:
                return port
            break
    raise RuntimeError("server did not announce its loopback port")


def tcp_snapshot(root=Path("/proc/net")):
    counters = {}
    for file, group, names in (
        ("netstat", "TcpExt:", ("ListenOverflows", "ListenDrops", "TCPSynRetrans")),
        ("snmp", "Tcp:", ("RetransSegs",)),
    ):
        try:
            header, values = (line.split()[1:] for line in (root / file).read_text().splitlines()
                              if line.startswith(group + " "))
            fields = dict(zip(header, values, strict=True))
            for name in names:
                counters[name] = observed(int(fields[name])) if name in fields else unavailable("field absent")
        except (OSError, ValueError) as error:
            counters.update({name: unavailable(f"{file} unreadable or malformed: {error}") for name in names})
    return counters


def connection_tracking(root=Path("/proc/sys/net/netfilter")):
    """Read the tracked connections of this network namespace and the limit above which new ones are dropped."""
    result = {}
    for name in ("nf_conntrack_count", "nf_conntrack_max"):
        try:
            result[name] = observed(int((root / name).read_text()))
        except (OSError, ValueError) as error:
            result[name] = unavailable(str(error))
    return result


def queue_row(text, endpoint):
    rows = [line.split() for line in text.splitlines() if line.strip()]
    if len(rows) != 1:
        raise ValueError(f"expected one filtered listener, found {len(rows)}")
    fields = rows[0]
    if len(fields) < 6 or fields[0] != "LISTEN" or fields[3] != endpoint:
        raise ValueError("unexpected listener state or endpoint")
    inodes = [field[4:] for field in fields[5:] if field.startswith("ino:")]
    if len(inodes) != 1 or not inodes[0].isdecimal() or int(inodes[0]) <= 0:
        raise ValueError("missing or ambiguous listener inode")
    if not all(q.isdecimal() for q in fields[1:3]):
        raise ValueError("invalid listener queues")
    return dict(inode=int(inodes[0]), recv_q=int(fields[1]), send_q=int(fields[2]))


def read_queue(port, timeout=1):
    output = subprocess.check_output(
        ["ss", "-H", "-O", "-4", "-l", "-t", "-n", "-e", "src", f"127.0.0.1:{port}"],
        text=True, timeout=timeout, stderr=subprocess.PIPE,
    )
    return queue_row(output, f"127.0.0.1:{port}")


def correlate_socket(fd_dir, inode):
    for fd in fd_dir.iterdir():
        try:
            if os.readlink(fd) == f"socket:[{inode}]":
                return fd.name
        except FileNotFoundError:
            continue  # Another descriptor closed during enumeration.
    raise ValueError("socket inode not found in server descriptors")


def calibrate_send_q(proc=Path("/proc")):
    calibration = dict(status="unavailable", probes=[])
    try:
        calibration["netns"] = os.readlink(proc / "self/ns/net")
        limit = int((proc / "sys/net/core/somaxconn").read_text())
        calibration["somaxconn"] = limit
        if limit < 0:
            raise ValueError("invalid negative somaxconn")
        for requested in (64, 256):
            probe = dict(requested=requested, expected=min(requested, limit))
            calibration["probes"].append(probe)
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(requested)
                host, port = listener.getsockname()
                probe["endpoint"] = f"{host}:{port}"
                row = read_queue(port)
                fd = listener.fileno()
                if os.readlink(proc / "self/fd" / str(fd)) != f"socket:[{row['inode']}]":
                    raise ValueError("calibration socket inode mismatch")
                probe.update(fd=fd, **row)
            if probe["send_q"] != probe["expected"]:
                raise ValueError("observed Send-Q differs from min(requested, somaxconn)")
        if len({probe["send_q"] for probe in calibration["probes"]}) != 2:
            raise ValueError("calibration Send-Q outcomes are indistinguishable")
        calibration["status"] = "passed"
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        calibration["reason"] = str(error)
    return calibration


def listener_context(pid, port, calibration, proc=Path("/proc")):
    context = dict(pid=pid, endpoint=f"127.0.0.1:{port}", sysctls={})
    for key, path in (("observer_netns", proc / "self/ns/net"), ("server_netns", proc / str(pid) / "ns/net")):
        try:
            context[key] = observed(os.readlink(path))
        except OSError as error:
            context[key] = unavailable(str(error))
    for name in ("net/core/somaxconn", "net/ipv4/tcp_max_syn_backlog", "net/ipv4/tcp_syncookies",
                 "net/ipv4/tcp_abort_on_overflow"):
        try:
            context["sysctls"][name] = observed(int((proc / "sys" / name).read_text()))
        except (ValueError, OSError) as error:
            context["sysctls"][name] = unavailable(str(error))
    try:
        if calibration["status"] != "passed":
            raise ValueError(f"Send-Q calibration unavailable: {calibration['reason']}")
        observer_netns = context["observer_netns"]
        server_netns = context["server_netns"]
        somaxconn = context["sysctls"]["net/core/somaxconn"]
        if observer_netns["status"] != "measured":
            raise ValueError(f"observer network namespace unavailable: {observer_netns['reason']}")
        if server_netns["status"] != "measured":
            raise ValueError(f"server network namespace unavailable: {server_netns['reason']}")
        if somaxconn["status"] != "measured":
            raise ValueError(f"somaxconn unavailable: {somaxconn['reason']}")
        if (observer_netns["value"] != calibration["netns"]
                or somaxconn["value"] != calibration["somaxconn"]):
            raise ValueError("calibrated namespace or somaxconn no longer matches")
        if server_netns["value"] != observer_netns["value"]:
            raise ValueError("shared network namespace not verified")
        row = read_queue(port)
        fd = correlate_socket(proc / str(pid) / "fd", row["inode"])
        context["identity"] = observed(dict(row, fd=fd))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        context["identity"] = unavailable(str(error))
    return context


def observe_client(command, out, err, env, port, identity, enabled, telemetry):
    samples = telemetry["samples"] = []
    reason = "sampling disabled by condition" if not enabled else identity.get("reason")
    telemetry.update(min_interval_ms=SS_INTERVAL * 1000, cap=SS_LIMIT, truncated=False, stop_reason=reason)
    with subprocess.Popen(command, stdout=out, stderr=err, env=env) as client:
        origin = time.monotonic()
        deadline = origin + CLIENT_TIMEOUT
        previous = None
        try:
            while not reason and client.poll() is None:
                start = time.monotonic()
                if start >= deadline:
                    raise subprocess.TimeoutExpired(command, CLIENT_TIMEOUT)
                try:
                    row = read_queue(port, min(1, deadline - start))
                    if row["inode"] != identity["value"]["inode"]:
                        raise ValueError("listener inode changed")
                except (OSError, ValueError, subprocess.SubprocessError) as error:
                    reason = str(error)
                    break
                end = time.monotonic()
                if client.poll() is not None:
                    reason = "client exited during ss; final reading excluded"
                    break
                samples.append(dict(row, offset_ms=(start - origin) * 1000, duration_ms=(end - start) * 1000,
                                    start_gap_ms=(start - previous) * 1000 if previous is not None else None))
                if telemetry.get("clock") == "CLOCK_MONOTONIC":
                    samples[-1].update(start_ns=round(start * 1e9), end_ns=round(end * 1e9))
                previous = start
                if len(samples) >= SS_LIMIT:
                    telemetry["truncated"] = True
                    reason = "sample cap reached"
                    break
                # Wait after completion, never replay missed sampling slots.
                try:
                    client.wait(timeout=min(SS_INTERVAL, max(0, deadline - end)))
                except subprocess.TimeoutExpired:
                    pass
            telemetry["stop_reason"] = reason or "client exited"
            client.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            telemetry["stop_reason"] = "client process timed out"
            raise
        finally:
            if client.poll() is None:
                client.kill()
                client.wait()
            telemetry["window_ms"] = (time.monotonic() - origin) * 1000
    return client


def placements(cpus, root=Path("/sys/devices/system/cpu")):
    """Share all CPUs, give server and client disjoint halves, or give the server a single CPU.

    The halves keep the threads of a core on one side. The single CPU is meant to leave the client more spare
    CPU time. It does not isolate the server: its core also runs a client thread when the core has two.
    """
    cores = {}
    for cpu in cpus:
        topology = root / f"cpu{cpu}" / "topology"
        core = tuple(int((topology / name).read_text()) for name in ("physical_package_id", "core_id"))
        cores.setdefault(core, []).append(cpu)
    ordered = [cpu for _, threads in sorted(cores.items()) for cpu in threads]
    if len(ordered) < 2 or len(ordered) % 2:
        raise ValueError("the split needs an even number of CPUs")
    half = len(ordered) // 2

    def place(server, client):
        return {"server": server, "client": client, "cores": len(cores),
                "core_shared_by_sides": any(set(threads) & set(server) and set(threads) & set(client)
                                            for threads in cores.values())}

    return {"shared": place(ordered, ordered), "split": place(ordered[:half], ordered[half:]),
            "single": place(ordered[:1], ordered[1:])}


def pinned(command, env, cpus):
    """Restrict a process before it starts any thread, and size the Go scheduler to its own CPUs."""
    if cpus is None:
        return command, env
    return ["taskset", "-c", ",".join(map(str, cpus)), *command], dict(env, GOMAXPROCS=str(len(cpus)))


def first_batch(worker, clients, batch, rated, legacy=False):
    """Interleave reconnects across workers. The frozen startup pair groups them instead."""
    if not rated:
        return batch
    cycle = clients if legacy else min(clients, batch)
    return batch - worker * batch // cycle % batch


def client_connections(clients, per_client, batch, rated, legacy=False):
    """Return connection counts in worker order, including a partial final connection."""
    return [1 + math.ceil(max(0, per_client - first_batch(worker, clients, batch, rated, legacy)) / batch)
            for worker in range(clients)]


def rated_connections(clients, per_client, batch, legacy=False):
    return sum(client_connections(clients, per_client, batch, True, legacy))


HEARTBEAT_NS = 100_000  # The interval in the client.
HEARTBEAT_FIELDS = ("heartbeat_ns", "heartbeat_expirations", "heartbeat_error")
KERNEL_FIELDS = ("wire_ns", "receive_ns", "clock_drift_ns", "event_loops")
MAX_CLOCK_DRIFT_NS = 50_000
RATED_PARTS = ("blocked_ns", "late_ns", "dial_ns")
MIXED_PARTS = ("fast_latency_ns", "wait_latency_ns")
SLOWEST_PERCENT_RULE = "ceil(count / 100) requests, ties to the earlier request"


def check_client_result(raw, clients, per_client, batch, expected_connections, *, mixed, rated, legacy=False):
    """Reject output that the client cannot produce, before it is sorted. A failed request is valid output.

    Each client stops at its first error, so there is at most one error per client, and only a client with an
    error leaves requests out. Whether a possible result also passes is decided by the caller.
    """
    if not isinstance(raw, dict):
        raise ValueError("invalid client result: not an object")

    def integers(name, values, minimum, maximum):
        if not isinstance(values, list) or any(type(value) is not int or not minimum <= value <= maximum for value in values):
            raise ValueError(f"invalid client result: {name}")
        return values

    elapsed, = integers("elapsed_ns", [raw.get("elapsed_ns")], 1, 2**63 - 1)
    integers("connections", [raw.get("connections")], 0, 2**63 - 1)
    errors = raw.get("errors")
    if not isinstance(errors, list) or not all(isinstance(error, str) for error in errors):
        raise ValueError("invalid client result: errors")
    latencies = integers("latency_ns", raw.get("latency_ns"), 1, elapsed)
    successes, failed, connections = len(latencies), len(errors), raw["connections"]
    if failed > clients or not (clients - failed) * per_client <= successes <= clients * per_client - failed:
        raise ValueError(f"invalid client result: {successes} successes and {failed} errors "
                         f"from {clients} clients with {per_client} requests each")
    # The clients without an error made all their requests, over the connections that these need. The others share the
    # remaining successes. A connection carries at most `batch` of them. A client connects again only after a full
    # connection: `first` successes or more on its first one, `batch` on each later one. Its last can have none.
    # Interleaved initial lengths wrap, so the cheapest and costliest subsets are not prefixes and suffixes.
    needed = sorted(client_connections(clients, per_client, batch, rated, legacy))
    completed = clients - failed
    others = successes - completed * per_client
    first = min(first_batch(worker, clients, batch, rated, legacy) for worker in range(clients))
    again = min(failed, others // first)
    again += (others - again * first) // batch
    if not (sum(needed[:completed]) + math.ceil(others / batch) <= connections
            <= min(expected_connections, sum(needed[failed:]) + failed + again)):
        raise ValueError(f"invalid client result: {connections} connections for {successes} successes and {failed} errors")
    # The client leaves out empty lists.
    fast, waiting = (integers(name, raw.get(name, []), 1, elapsed) for name in MIXED_PARTS)
    if sorted(fast + waiting) != (sorted(latencies) if mixed else []):
        raise ValueError("invalid client result: the mixed latencies are not those of all requests")
    # Each client alternates. Those with an even index start with a fast request.
    if not -(clients // 2) <= len(fast) - len(waiting) <= (clients + 1) // 2:
        raise ValueError(f"invalid client result: {len(fast)} fast and {len(waiting)} waiting requests")
    parts = [integers(name, raw.get(name, []), 0, elapsed) for name in RATED_PARTS]
    if any(len(part) != (len(latencies) if rated else 0) for part in parts):
        raise ValueError("invalid client result: incomplete or unexpected request timings")
    if any(sum(times) > latency for latency, *times in zip(latencies, *parts)):
        raise ValueError("invalid client result: request timings exceed their latency")
    # A reused connection opens before the schedule, so the first one of a client has no connect time.
    connects = sum(dial > 0 for dial in parts[2])
    if rated and not failed and connects != connections - (clients if batch > 1 else 0):
        raise ValueError(f"invalid client result: {connects} timed connects for {connections} connections")
    if rated and not failed and not legacy:
        # A previous schedule gave the same total at high concurrency but grouped its reconnects.
        dials = parts[2]
        for worker in range(clients):
            start = worker * per_client
            first = first_batch(worker, clients, batch, rated) if batch > 1 else 0
            # The total above excludes any extra dials outside these positions.
            if any(not dials[start + index] for index in range(first, per_client, batch)):
                raise ValueError("invalid client result: timed connects do not follow the interleaved schedule")


def slowest_percent(latencies):
    """Return the indexes of the slowest 1%, by SLOWEST_PERCENT_RULE. This is not the set of requests above P99."""
    return sorted(range(len(latencies)), key=latencies.__getitem__, reverse=True)[:math.ceil(len(latencies) / 100)]


def check_kernel_timings(raw, exchange, loops):
    """Check the two disjoint parts of the exchange observed via the receive timestamp."""
    if type(raw.get("event_loops")) is not int or raw["event_loops"] != loops:
        raise ValueError("unexpected client event loop count")
    if type(raw.get("clock_drift_ns")) is not int or not 0 <= raw["clock_drift_ns"] <= MAX_CLOCK_DRIFT_NS:
        raise ValueError("missing or excessive client clock drift")
    for name in ("wire_ns", "receive_ns"):
        values = raw.get(name)
        if (not isinstance(values, list) or len(values) != len(exchange)
                or any(type(value) is not int or value < 0 for value in values)):
            raise ValueError(f"invalid client timing: {name}")
    if any(wire + receive > elapsed for wire, receive, elapsed in zip(raw["wire_ns"], raw["receive_ns"], exchange)):
        raise ValueError("kernel timings exceed the exchange")


def rate_metrics(raw, offered, client_cpus, heartbeat=True, *, clients=None):
    """Split the latency since the due time, and tell whether the request generator limits the sample.

    Only a comparison that pins a client from before the heartbeat sets `heartbeat` to False.
    """
    count = len(raw["latency_ns"])
    parts = [raw["blocked_ns"], raw["late_ns"], raw["dial_ns"]]
    if any(len(part) != count for part in parts):
        raise ValueError("incomplete request timings")
    beat = {name: raw.get(name) for name in HEARTBEAT_FIELDS[:2]}
    if not heartbeat:
        if any(name in raw for name in HEARTBEAT_FIELDS):
            raise ValueError("a client without a heartbeat reported one")
        if any(name in raw for name in KERNEL_FIELDS):
            raise ValueError("unexpected kernel timings in a historical sample")
    elif any(type(value) is not int or not 0 < value < 2**64 for value in beat.values()):  # The expirations are a uint64.
        raise ValueError("the heartbeat of the request generator is missing or invalid")
    elif beat["heartbeat_ns"] != HEARTBEAT_NS or 2 * HEARTBEAT_NS * beat["heartbeat_expirations"] < raw["elapsed_ns"]:
        raise ValueError(f"the heartbeat of the request generator did not cover the schedule: {beat}")
    if type(raw.get("cpu_ns")) is not int or not 0 < raw["cpu_ns"] < 2**63:  # An int64.
        raise ValueError("the CPU time of the request generator is unavailable")
    exchange = [latency - sum(others) for latency, *others in zip(raw["latency_ns"], *parts)]
    named = dict(zip(("blocked", "late", "connect", "exchange"), (*parts, exchange)))

    def at(ordered, percent):
        return ordered[math.ceil(count * percent / 100) - 1] / 1e6

    phases = {}
    if heartbeat:
        check_kernel_timings(raw, exchange, min(client_cpus, clients) if clients is not None else client_cpus)
        phases.update(event_loops=raw["event_loops"], clock_drift_ns=raw["clock_drift_ns"])
        for name in ("wire", "receive"):
            ordered = sorted(raw[f"{name}_ns"])
            phases[f"{name}_p50_ms"] = at(ordered, 50)
            phases[f"{name}_p99_ms"] = at(ordered, 99)
    late, exchanges = sorted(raw["late_ns"]), sorted(exchange)
    slowest = slowest_percent(raw["latency_ns"])
    whole = sum(raw["latency_ns"][index] for index in slowest)
    tail = {name: sum(values[index] for index in slowest) / whole for name, values in named.items()}
    achieved = count * 1e9 / raw["elapsed_ns"] / offered
    cpu = raw["cpu_ns"] / raw["elapsed_ns"] / client_cpus
    limits = (["client-cpu"] if cpu >= CLIENT_CPU_LIMIT else []) + (["late-sends"] if tail["late"] >= LATE_TAIL_LIMIT else [])
    return dict(offered_rps=offered, achieved_ratio=achieved, rate_met=achieved >= RATE_MET, client_cpu_share=cpu,
                slowest_percent_rule=SLOWEST_PERCENT_RULE, late_p50_ms=at(late, 50), late_p99_ms=at(late, 99),
                exchange_p50_ms=at(exchanges, 50), exchange_p99_ms=at(exchanges, 99),
                connects=sum(connect > 0 for connect in raw["dial_ns"]), slowest_percent_share=tail, client_limits=limits,
                **beat, **phases)


def check_open_phase_result(raw, mode):
    """Reject malformed output before sorting so the sample retains its logs and shutdown."""
    if not isinstance(raw, dict):
        raise ValueError("invalid connection phase output")
    counts = ("connections", "elapsed_ns")
    if mode:
        counts += ("preopen_errors", "dial_attempts")
    for field in counts:
        if type(raw.get(field)) is not int or not 0 <= raw[field] < 2**63:
            raise ValueError(f"missing or invalid {field} from the connection phase client")
    if not isinstance(raw.get("errors"), list) or not isinstance(raw.get("latency_ns"), list):
        raise ValueError("missing connection phase results")
    if any(type(t) is not int or not 0 < t <= raw["elapsed_ns"] for t in raw["latency_ns"]):
        raise ValueError("invalid connection phase latency")
    if mode:
        closes = raw.get("close_errors", 0)
        if type(closes) is not int or closes < 0 or raw["preopen_errors"] + closes > len(raw["errors"]):
            raise ValueError("invalid connection phase errors")


def request_phase(client, port, workload, clients, per_client, batch, logs, phase, env, pid=None, diagnostic=None,
                  listener=None, cpus=None, *, validate_control=False):
    stdout = logs / f"{phase}.json"
    command = [client, "-port", str(port), "-workload", workload, "-clients", str(clients),
               "-requests", str(per_client), "-batch", str(batch)]
    if diagnostic:
        if diagnostic["trace"]:
            command.append("-trace")
        command.extend(["-stagger", f"{diagnostic['stagger_ms']}ms"])
        if "rate" in diagnostic:
            command.extend(["-rate", str(diagnostic["rate"])])
        if diagnostic.get("spin"):
            command.append("-spin")
        if diagnostic.get("open_phase"):
            options = diagnostic["open_phase"]
            command.extend(["-open", options["open"], "-reconnect", options["reconnect"]])
        tcp_before = tcp_snapshot()
        switches_before, client_cpu_before = context_switches(pid), children_cpu_seconds()
    command, env = pinned(command, env, cpus)
    with stdout.open("w") as out, (logs / f"{phase}.stderr.log").open("w") as err:
        before = cpu_snapshot(pid) if pid is not None else None
        try:
            if listener is None:
                completed = subprocess.run(command, stdout=out, stderr=err, env=env, timeout=CLIENT_TIMEOUT)
            else:
                listener["sampling"] = {}
                listener["tcp_before"] = tcp_before
                completed = observe_client(command, out, err, env, port, listener["identity"],
                                           diagnostic["sampling"], listener["sampling"])
        finally:
            after = cpu_snapshot(pid) if pid is not None else None
            if listener is not None:
                listener["tcp_after"] = tcp_snapshot()
    if diagnostic:
        switches_after, client_cpu_after = context_switches(pid), children_cpu_seconds()
        tcp_after = listener["tcp_after"] if listener is not None else tcp_snapshot()
    raw = json.loads(stdout.read_text())
    if validate_control:
        check_open_phase_result(raw, None)
    elif diagnostic and "open_phase" in diagnostic:
        check_open_phase_result(raw, diagnostic["open_phase"])
    expected = clients * per_client
    rated = bool(diagnostic and "rate" in diagnostic)
    legacy = rated and not diagnostic.get("client_heartbeat", True)
    expected_connections = (rated_connections(clients, per_client, batch, legacy) if rated
                            else clients * math.ceil(per_client / batch))
    # The phase client can also report connection errors outside request attempts.
    # Its shifted reconnects can carry more than batch requests on a single socket.
    if not (diagnostic and diagnostic.get("open_phase")):
        check_client_result(raw, clients, per_client, batch, expected_connections, mixed=workload == "mixed",
                            rated=rated, legacy=legacy)
    times = sorted(raw["latency_ns"])
    correct = (
        completed.returncode == 0 and not raw["errors"]
        and len(times) == expected and raw["connections"] == expected_connections
        and raw["elapsed_ns"] > 0
        and "heartbeat_error" not in raw
        and (rated or not any(name in raw for name in HEARTBEAT_FIELDS + KERNEL_FIELDS))
    )
    mixed_times = None
    if workload == "mixed":
        fast = sorted(raw.get("fast_latency_ns", []))
        waiting = sorted(raw.get("wait_latency_ns", []))
        expected_fast = sum((per_client + (client % 2 == 0)) // 2 for client in range(clients))
        correct = correct and len(fast) == expected_fast and len(waiting) == expected - expected_fast
        mixed_times = {kind: {"successes": len(values), "p99_ms": values[math.ceil(len(values)*0.99)-1]/1e6 if values else None}
                       for kind, values in (("fast", fast), ("waiting", waiting))}
    load = None
    if rated and correct:
        try:
            load = rate_metrics(raw, diagnostic["rate"], len(cpus), not legacy, clients=clients)
        except ValueError as error:  # The requests are valid, so keep their counts.
            load, correct = unavailable(str(error)), False
    result = {
        "status": "passed" if correct else "failed",
        "expected_requests": expected,
        "successes": len(times),
        "errors": len(raw["errors"]),
        "unattempted": expected - len(times) - len(raw["errors"]),
        "connections": raw["connections"],
        "expected_connections": expected_connections,
        "client_exit_code": completed.returncode,
        "elapsed_seconds": raw["elapsed_ns"] / 1e9,
        "requests_per_second": len(times) * 1e9 / raw["elapsed_ns"] if correct else None,
        "latency_ms": {
            "average": statistics.mean(times) / 1e6,
            **{f"p{p}": times[math.ceil(len(times) * p / 100) - 1] / 1e6 for p in (50, 95, 99)},
            **({"p55": times[(len(times) * 55 + 99) // 100 - 1] / 1e6}
               if diagnostic and diagnostic.get("include_p55") else {}),
            **({"p99.9": times[math.ceil(len(times) * 0.999) - 1] / 1e6}
               if diagnostic and diagnostic.get("extended_tail") else {}),
        } if correct else None,
    }
    if diagnostic and diagnostic.get("open_phase"):
        # Failed preopens and closes are errors outside request attempts.
        result["unattempted"] += raw["preopen_errors"] + raw.get("close_errors", 0)
        result["dial_attempts"] = raw["dial_attempts"]
    if "heartbeat_error" in raw:
        # Not a request, so not part of the counts above.
        error = raw["heartbeat_error"]
        result["heartbeat_error"] = error if isinstance(error, str) and error else unavailable("invalid heartbeat_error")
    if mixed_times is not None:
        result["mixed_latency"] = mixed_times
    if load is not None:
        result["load"] = load
    if diagnostic:
        result.update(
            max_latency_ms=max(times) / 1e6 if times else None,
            requests_ge_100ms=sum(t >= 100_000_000 for t in times),
            requests_ge_1s=sum(t >= 1_000_000_000 for t in times),
            server_cpu_window={
                "scope": "server process across entire client subprocess, including startup and JSON output",
                "seconds": after[1] - before[1] if before and after else None,
                "delta_ticks": after[0] - before[0] if before and after else None,
                "ticks_per_second": os.sysconf("SC_CLK_TCK"),
            },
            server_context_switches={"before": switches_before, "after": switches_after},
            client_cpu={"scope": "client process and any ss observers",
                        "seconds": client_cpu_after - client_cpu_before},
            tcp={"scope": "runner network namespace, not per listener", "before": tcp_before, "after": tcp_after},
        )
    return result, cpu_percent(before, after)


def shutdown_classification(timed_out, exit_code):
    if timed_out:
        return "harness-timeout/forced-kill"
    return "clean" if exit_code == 0 else "server-exited-nonzero"


def server_command(binary, diagnostic):
    command = [binary]
    if diagnostic:
        if diagnostic.get("requested_backlog") == 128:
            command.append("--backlog=128")
        if "workers" in diagnostic:
            command.append(f"--workers={diagnostic['workers']}")
        if diagnostic.get("adaptive"):
            command.append("--adaptive")
        if diagnostic.get("deferred"):
            command.append("--deferred")
        if "wait_ms" in diagnostic:
            command.append(f"--wait-ms={diagnostic['wait_ms']}")
        if diagnostic.get("mixed"):
            command.append("--mixed")
        command.extend(diagnostic.get("server_options", ()))
    return command


# The 1,024-client sensitivity control in #578 used 8,192 descriptors.
# Keep that headroom for reconnects, parked waits and runtime descriptors.
HIGH_CONCURRENCY_NOFILE = 8192


def check_descriptor_budget(report, pid):
    if report["clients"] < 1024:
        return
    budget = report["descriptor_budget"] = {
        "minimum": HIGH_CONCURRENCY_NOFILE,
        "driver_soft": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "server_soft": None,
    }
    # A runtime can change its own inherited limit before announcing readiness.
    budget["server_soft"] = resource.prlimit(pid, resource.RLIMIT_NOFILE)[0]
    for key in ("driver_soft", "server_soft"):
        if budget[key] != resource.RLIM_INFINITY and budget[key] < HIGH_CONCURRENCY_NOFILE:
            raise RuntimeError(f"insufficient RLIMIT_NOFILE: {key}={budget[key]}, need {HIGH_CONCURRENCY_NOFILE}")


def sample(framework, workload, clients, mode, repetition, binaries, output, env, diagnostic=None, calibration=None):
    prefix = f"{diagnostic['variant']}-" if diagnostic else ""
    logs = output / f"{prefix}{workload}-{mode}-{clients}-{repetition}-{framework}"
    logs.mkdir()
    batch = 1 if mode == "new-tcp" else (diagnostic or {}).get("batch", 16)
    cpus = (diagnostic or {}).get("cpus", {})
    server_cpus, client_cpus = cpus.get("server"), cpus.get("client")
    report = {
        "framework": framework, "workload": workload, "clients": clients, "mode": mode, "repetition": repetition,
        "max_requests_per_connection": batch, "logs": logs.name,
        "status": "failed", "reason": None, "server_exit_code": None,
        "readiness": None, "warmup": None, "measurement": None,
        "server_cpu_percent": unavailable("measurement did not complete"),
        "server_peak_rss_bytes": unavailable("measurement did not complete"),
        "executable_bytes": binaries[framework].stat().st_size,
    }
    backlog = bool(diagnostic and "requested_backlog" in diagnostic)
    if backlog:
        report["shutdown"] = "not-started"
        report["shutdown_ms"] = None
    stdout = logs / "server.stdout.log"
    if diagnostic:
        report["diagnostic"] = diagnostic

    try:
        with stdout.open("w") as out, (logs / "server.stderr.log").open("w") as err:
            command, server_env = pinned(server_command(binaries[framework], diagnostic), env, server_cpus)
            server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=err, env=server_env)
            if backlog:
                report["shutdown"] = "started/unknown"
            try:
                port = await_port(server, stdout)
                check_descriptor_budget(report, server.pid)
                for phase, count in (("readiness", 1), ("warmup", max(4, 1024 // clients))):
                    report[phase], _ = request_phase(
                        binaries["client"], port, workload, 1 if phase == "readiness" else clients,
                        count, 1 if phase == "readiness" else batch, logs, phase, env, cpus=client_cpus,
                        validate_control=diagnostic is not None and "open_phase" in diagnostic,
                    )
                    if report[phase]["status"] != "passed":
                        raise RuntimeError(f"{phase} workload failed")
                    if diagnostic and diagnostic.get("adaptive_profile"):
                        report.setdefault("memory", {})[phase] = process_memory(server.pid, logs, phase)
                    elif phase == "readiness" and diagnostic and diagnostic.get("memory_profile"):
                        report["memory"] = {"ready": process_memory(
                            server.pid, logs, "ready", repetition == 1, attribute_stacks=True)}

                if diagnostic and "sampling" in diagnostic:
                    report["listener"] = listener_context(server.pid, port, calibration)
                    if "requested_backlog" in diagnostic:
                        verify_backlog(report["listener"], diagnostic["requested_backlog"])
                if diagnostic and diagnostic.get("fang_only"):
                    # Observe the actual listener before measurement; do not sample it in the timed window.
                    report["fang_only_listener"] = listener_context(server.pid, port, calibration)
                    verify_backlog(report["fang_only_listener"], diagnostic["requested_backlog"])
                client = binaries["client"]
                if diagnostic and diagnostic.get("open_phase"):
                    client = binaries["phase_client"]
                    if diagnostic["open_phase"]["reconnect"] == "shifted":
                        report["max_requests_per_connection"] = 24
                report["measurement"], report["server_cpu_percent"] = request_phase(
                    client, port, workload, clients,
                    (diagnostic["requests"] if diagnostic else REQUESTS) // clients, batch, logs, "measurement", env,
                    server.pid, diagnostic, report.get("listener"), client_cpus,
                )
                report["server_peak_rss_bytes"] = peak_rss(server.pid)
                if diagnostic and diagnostic.get("fang_only"):
                    report["memory_after"] = process_memory(server.pid, logs, "after")
                if diagnostic and diagnostic.get("memory_profile"):
                    report["memory"]["after"] = process_memory(
                        server.pid, logs, "after", repetition == 1, attribute_stacks=True)
                    quiet_start = time.monotonic()
                    time.sleep(MEMORY_QUIET_SECONDS)
                    report["memory"]["quiet_elapsed_seconds"] = time.monotonic() - quiet_start
                    report["memory"]["quiet"] = process_memory(
                        server.pid, logs, "quiet", repetition == 1, attribute_stacks=True)
                if report["measurement"]["status"] != "passed":
                    raise RuntimeError(report["measurement"].get("load", {}).get("reason", "measured workload failed"))
                if diagnostic and diagnostic.get("adaptive_profile"):
                    report["memory"]["after"] = process_memory(server.pid, logs, "after")
                    report["first_peak_rss_bytes"] = report["server_peak_rss_bytes"]
                    quiet_start = time.monotonic()
                    time.sleep(ADAPTIVE_QUIET_SECONDS)
                    report["quiet_elapsed_seconds"] = time.monotonic() - quiet_start
                    report["memory"]["quiet"] = process_memory(server.pid, logs, "quiet")
                    report["reburst"], report["reburst_cpu_percent"] = request_phase(
                        binaries["client"], port, workload, clients, diagnostic["requests"] // clients,
                        batch, logs, "reburst", env, server.pid, diagnostic,
                    )
                    report["memory"]["after_reburst"] = process_memory(server.pid, logs, "after_reburst")
                    report["server_peak_rss_bytes"] = peak_rss(server.pid)
                    if report["reburst"]["status"] != "passed":
                        raise RuntimeError("reburst workload failed")
            finally:
                # EOF requests cooperative shutdown; never leave a stuck server running.
                stopping = time.monotonic()
                timed_out = False
                server.stdin.close()
                try:
                    report["server_exit_code"] = server.wait(timeout=SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    server.kill()
                    report["server_exit_code"] = server.wait()
                report["shutdown_ms"] = (time.monotonic() - stopping) * 1000
                if backlog:
                    report["shutdown"] = shutdown_classification(timed_out, report["server_exit_code"])
        if report["server_exit_code"] != 0:
            raise RuntimeError(f"server did not shut down cleanly: {report['server_exit_code']}")
        report["status"] = "passed"
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError) as error:
        report["reason"] = str(error)
    return report


def summary(report):
    def show(value):
        return "n/a" if value is None else f"{value:.2f}"

    if report["matrix"] == "diagnostic":
        return (f"## Manual batch diagnostics: {report['status']}\n\n"
                f"{len(report['samples'])} sample records. See `diagnostic-results.json` and the "
                "per-sample timelines; this is not a routine or extended comparison.\n")
    if report["matrix"] == "backlog":
        return (f"## Fang backlog comparison: {report['status']}\n\n"
                f"{len(report['samples'])} process records. See `backlog-results.json` for the requested and "
                "observed limits, batch tails, shared namespace counters, errors and shutdown.\n")
    if report["matrix"] == "listener":
        rows = report["samples"]
        identified = sum(bool(r.get("listener", {}).get("identity", {}).get("value")) for r in rows)
        sampled = sum(bool(r.get("listener", {}).get("sampling", {}).get("samples")) for r in rows)
        return (f"## Stock listener observation: workload {report['status']}\n\n"
                f"{len(rows)} process records; {identified} listeners identified; {sampled} with queue readings. "
                 "Inspect coverage and missing reasons in `listener-results.json` before interpreting queues.\n")
    if report["matrix"] == "latency" or report["matrix"] in FANG_ONLY_MATRICES:
        return latency_summary(report)
    if report["matrix"] in ("waiting", "waiting-async"):
        return waiting_summary(report)
    if report["matrix"] == "sse":
        return sse_summary(report)
    if report["matrix"] == "rate":
        return rate_summary(report)
    if report["matrix"] == "keratine":
        return keratine_summary(report)
    if report["matrix"] == "memory":
        return memory_summary(report)
    if report["matrix"] == "adaptive":
        return adaptive_summary(report)

    lines = [
        "## Fang, Gin, Axum and Keratine loopback benchmark",
        "",
        f"Status: **{report['status']}** · `{report['matrix']}` · Fang `{report['metadata']['fang_commit']}`",
        "",
        "| Payload | Mode | Clients | Rep | Server | Req/s | Avg ms | P50 ms | P95 ms | P99 ms | OK / errors | CPU % | Peak MiB | Binary bytes |",
        "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |",
    ]
    for row in report["samples"]:
        m = row["measurement"] or {}
        latency = m.get("latency_ms") or {}
        rss = row["server_peak_rss_bytes"]["value"]
        lines.append(
            f"| {row['workload']} | {row['mode']} | {row['clients']} | {row['repetition']} | {row['framework']} | "
            f"{show(m.get('requests_per_second'))} | {show(latency.get('average'))} | "
            f"{show(latency.get('p50'))} | {show(latency.get('p95'))} | {show(latency.get('p99'))} | "
            f"{m.get('successes', 'n/a')} / {m.get('errors', 'n/a')} | {show(row['server_cpu_percent']['value'])} | "
            f"{show(rss / 2**20 if rss is not None else None)} | {row['executable_bytes']} |"
        )
    if report["status"] == "passed":
        lines += [
            "", "### Fang relative to each target (per-framework medians)", "",
            "| Payload | Mode | Clients | Target | Fang req/s | Target req/s | Req/s delta | P99 delta |",
            "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: |",
        ]
        for comparison in report["comparisons"]:
            lines.append(
                f"| {comparison['workload']} | {comparison['mode']} | {comparison['clients']} | "
                f"{ROUTINE_TARGETS[comparison['target']]} | "
                f"{show(comparison['fang_rps_median'])} | {show(comparison['target_rps_median'])} | "
                f"{comparison['rps_delta_percent']:+.2f}% | {comparison['p99_delta_percent']:+.2f}% |"
            )
    else:
        lines += ["", "The matrix did not complete; do not treat these rows as a comparison."]
    if report["status"] == "passed" and report["matrix"] == "routine":
        # Export only already-observed ordinary resource counters, not process identity.
        processor = report["metadata"].get("cpu_model")
        if not isinstance(processor, str) or not re.fullmatch(r"[A-Za-z0-9 ()@+_.:/-]{1,160}", processor):
            processor = "unavailable"
        affinity = report["metadata"].get("cpu_affinity")
        cpu_ids = (", ".join(map(str, affinity))
                   if isinstance(affinity, list) and affinity and
                   all(type(cpu) is int and cpu >= 0 for cpu in affinity) else "unavailable")
        lines += [
            "", "### Ordinary numeric resource counters", "",
            f"Processor: {processor} · CPU affinity: {cpu_ids}", "",
            "| Payload | Mode | Clients | Rep | Server | CPU ticks | Tick Hz | Server CPU µs/req | Peak RSS bytes |",
            "| --- | --- | ---: | ---: | --- | ---: | ---: | ---: | ---: |",
        ]
        for row in report["samples"]:
            measurement = row["measurement"] or {}
            window = measurement.get("server_cpu_window") or {}
            ticks, hz, requests = (window.get("delta_ticks"), window.get("ticks_per_second"),
                                  measurement.get("successes"))
            cpu_per_request = None
            if (row["server_cpu_percent"]["status"] == "measured" and
                type(ticks) is int and ticks > 0 and type(hz) is int and hz > 0 and
                type(requests) is int and requests > 0):
                cpu_per_request = 1e6 * ticks / hz / requests
            else:
                ticks = hz = None
            rss = row["server_peak_rss_bytes"]["value"]
            if type(rss) is not int or rss <= 0:
                rss = None
            lines.append(
                f"| {row['workload']} | {row['mode']} | {row['clients']} | {row['repetition']} | {row['framework']} | "
                f"{ticks if ticks is not None else 'n/a'} | {hz if hz is not None else 'n/a'} | "
                f"{'n/a' if cpu_per_request is None else f'{cpu_per_request:.6f}'} | "
                f"{rss if rss is not None else 'n/a'} |"
            )
    lines += ["", "See `results.json` and the per-sample logs for metadata, raw latency, and unavailable metric reasons."]
    return "\n".join(lines) + "\n"


def compare(workload, mode, clients, samples, target):
    def medians(framework):
        rows = [r["measurement"] for r in samples if r["framework"] == framework]
        return (statistics.median(r["requests_per_second"] for r in rows),
                statistics.median(r["latency_ms"]["p99"] for r in rows))

    fang_rps, fang_p99 = medians("fang")
    target_rps, target_p99 = medians(target)
    return {
        "workload": workload, "mode": mode, "clients": clients, "target": target,
        "fang_rps_median": fang_rps, "target_rps_median": target_rps,
        "fang_p99_ms_median": fang_p99, "target_p99_ms_median": target_p99,
        "rps_delta_percent": 100 * (fang_rps / target_rps - 1),
        "p99_delta_percent": 100 * (fang_p99 / target_p99 - 1),
    }


CLIENT_VERSION_PREFIX = "fang-http-client 1 linux epoll "


def metadata(cpus, binaries, output, *, historical_go_client=False):
    fang_only = "gin" not in binaries
    cpu_info = Path("/proc/cpuinfo").read_text().splitlines()
    quota = Path("/sys/fs/cgroup/cpu.max")
    result = {
        "fang_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "rattle_commit": os.environ["RATTLE_COMMIT"],
        "bazel_version": subprocess.check_output(["bazel", "--version"], text=True).strip(),
        "python_version": platform.python_version(),
        "runner": "ubuntu-24.04",
        "runner_image": os.getenv("ImageVersion"),
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "run_attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        "uname": platform.uname()._asdict(),
        "cpu_model": next((line.split(":", 1)[1].strip() for line in cpu_info if line.startswith("model name")), None),
        "cpu_affinity": cpus,
        "root_cgroup_cpu_max": quota.read_text().strip() if quota.is_file() else None,
        "open_file_limit": resource.getrlimit(resource.RLIMIT_NOFILE)[0],
        "fang_optimization": "rattle_binary o3 = True",
        "fang_workers": 64,
        "fang_queue_capacity": 1024,
        "fang_server_connection_request_cap": 100,
    }
    if not historical_go_client:
        version = subprocess.check_output([binaries["client"], "--version"], text=True).strip()
        if not version.startswith(CLIENT_VERSION_PREFIX) or "\n" in version:
            raise ValueError("unexpected HTTP client version")
        (output / "client-build-info.log").write_text(version + "\n")
        result.update(client_version=version, client_build_info="client-build-info.log", client_cpu_count=len(cpus))
    # Only the frozen JSON diagnostics still build their original client in the pinned source tree.
    go_executables = [binaries["client"]] if historical_go_client else []
    if not fang_only:
        go_executables.append(binaries["gin"])
    if go_executables:
        with (output / "go-build-info.log").open("w") as log:
            subprocess.run(["go", "version", "-m", *go_executables], stdout=log, check=True)
        result.update(go_version=subprocess.check_output(["go", "version"], text=True).strip(),
                      go_build_info="go-build-info.log", go_max_procs=len(cpus))
    if not fang_only:
        result.update(gin_version="v1.12.0", gin_commit="73726dc606796a025971fe451f0aa6f1b9b847f6",
                      axum_version="0.8.9", rustc_version=subprocess.check_output(
                          ["rustc", "--version"], cwd=Path(__file__).parent / "axum", text=True).strip())
    return result


def diagnostic_cases():
    for workload in WORKLOADS:
        for clients in EXTENDED_CLIENTS:
            for mode in ("keep-alive", "new-tcp"):
                variants = [("baseline", REQUESTS, 0, True)]
                if (workload, clients, mode) in (("json", 256, "keep-alive"), ("json", 1024, "new-tcp")):
                    variants += [("long", 16384, 0, True), ("spread", REQUESTS, 50, True),
                                 ("untraced", REQUESTS, 0, False)]
                for repetition in range(1, REPETITIONS + 1):
                    for variant, requests, stagger_ms, trace in (variants if repetition % 2 else reversed(variants)):
                        for framework in (("fang", "gin") if repetition % 2 else ("gin", "fang")):
                            yield (framework, workload, clients, mode, repetition,
                                   dict(variant=variant, requests=requests, stagger_ms=stagger_ms, trace=trace))


def trace_overhead(samples):
    elapsed = {}
    for row in samples:
        key = tuple(row[name] for name in ("framework", "workload", "clients", "mode", "repetition"))
        elapsed.setdefault(key, {})[row["diagnostic"]["variant"]] = row["measurement"]["elapsed_seconds"]
    return [
        {"framework": framework, "workload": workload, "clients": clients, "mode": mode, "repetition": rep,
         "traced_seconds": pair["baseline"], "untraced_seconds": pair["untraced"],
         "batch_elapsed_delta_percent": 100 * (pair["baseline"] / pair["untraced"] - 1)}
        for (framework, workload, clients, mode, rep), pair in elapsed.items()
        if "baseline" in pair and "untraced" in pair
    ]


def listener_cases():
    for clients, requests, stagger in ((64, REQUESTS, 0), (1024, REQUESTS, 0),
                                      (1024, REQUESTS, 50), (1024, 16384, 0)):
        conditions = [("stock", True, True)]
        if (clients, requests, stagger) == (1024, REQUESTS, 0):
            conditions += [("unsampled", True, False), ("untraced", False, True)]
        for rep in range(1, REPETITIONS + 1):
            for arm, trace, sampling in (conditions if rep % 2 else reversed(conditions)):
                for framework in (("fang", "gin") if rep % 2 else ("gin", "fang")):
                    yield framework, "json", clients, "new-tcp", rep, dict(
                        variant=f"{arm}-{requests}-{stagger}ms", requests=requests,
                        trace=trace, sampling=sampling, stagger_ms=stagger,
                    )


def verify_backlog(listener, requested):
    identity = listener["identity"]
    if identity["status"] != "measured":
        raise ValueError(f"listener Send-Q unavailable: {identity['reason']}")
    cap = listener["sysctls"]["net/core/somaxconn"]["value"]
    expected = min(requested, cap)
    if identity["value"]["send_q"] != expected:
        raise ValueError(f"listener Send-Q differs from min({requested}, {cap}) = {expected}")
    if cap <= 128:
        raise ValueError("somaxconn prevents a comparison of distinct queue limits")


def keratine_cases():
    """Matched actual backlog and fixed worker count, rotate both arms on one runner."""
    arms = ("fang", "keratine")
    for repetition in range(1, KERATINE_REPETITIONS + 1):
        ordered = arms if repetition % 2 else tuple(reversed(arms))
        for workload in WORKLOADS:
            for mode in ("keep-alive", "new-tcp"):
                for clients in KERATINE_CLIENTS:
                    for framework in ordered:
                        yield framework, workload, clients, mode, repetition, dict(
                            variant="keratine-backlog-128", requested_backlog=128, workers=64,
                            requests=min(KERATINE_REQUESTS, clients * REQUESTS), stagger_ms=0, trace=False, sampling=False,
                            extended_tail=True)


def keratine_summary(report):
    grouped = {}
    for row in report["samples"]:
        grouped.setdefault((row["workload"], row["mode"], row["clients"], row["framework"]), []).append(row)
    lines = [
        f"## Fang and Keratine: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · Keratine `{KERATINE_COMMIT}` · {report['metadata']['cpu_model']}", "",
        "Both arms use 64 workers, a verified listener Send-Q of 128, equal request counts and the same client. Kernel queue sampling is disabled during measurement.",
        "Medians of the passed repetitions; failed and unattempted requests remain in the artifact.", "",
        "| Payload | Mode | Clients | Server | Passed | Req/s | P50 ms | P95 ms | P99 ms | P99.9 ms | Server CPU µs/req | Peak RSS MiB |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (workload, mode, clients, framework), rows in grouped.items():
        valid_rows = [row for row in rows if row["status"] == "passed"]
        valid = [latency_metrics(row) for row in valid_rows]
        def median(values, digits=2):
            return f"{statistics.median(values):,.{digits}f}" if values and None not in values else "n/a"
        def metric(name, digits=2):
            return median([row[name] for row in valid], digits)
        lines.append("| " + " | ".join(map(str, (workload, mode, clients, framework, f"{len(valid)}/{len(rows)}",
            metric("requests_per_second", 0), metric("p50_ms"), metric("p95_ms"), metric("p99_ms"),
            median([row["measurement"]["latency_ms"]["p99.9"] for row in valid_rows]),
            metric("server_cpu_us_per_request"), metric("server_peak_rss_mib")))) + " |")
    lines += ["", "See `keratine-results.json` for complete samples, listener identity and failure evidence."]
    return "\n".join(lines) + "\n"


def backlog_cases():
    for requests, stagger in ((REQUESTS, 0), (REQUESTS, 50), (16384, 0), (16384, 50)):
        for rep in range(1, REPETITIONS + 1):
            for backlog in ((128, 4096) if rep % 2 else (4096, 128)):
                yield "fang", "json", 1024, "new-tcp", rep, dict(
                    variant=f"backlog-{backlog}-{requests}-{stagger}ms", requested_backlog=backlog,
                    requests=requests, stagger_ms=stagger, trace=True, sampling=True)


def adaptive_cases():
    """Equal fresh-process arms; a second burst starts after an identical quiet interval."""
    for repetition in range(1, len(ADAPTIVE_ARMS) + 1):
        first = repetition - 1
        for delay, clients, requests in ((0, 16, LATENCY_REQUESTS), (1, 1024, 16384),
                                         (20, 1024, LATENCY_REQUESTS), (100, 1024, 16384)):
            for arm in ADAPTIVE_ARMS[first:] + ADAPTIVE_ARMS[:first]:
                options = dict(variant=f"wait-{delay}ms-{arm}", arm=arm, requests=requests, stagger_ms=0, trace=False,
                               wait_ms=delay, adaptive_profile=True)
                if arm.startswith("fixed-"):
                    options["workers"] = int(arm.split("-")[-1])
                else:
                    options["adaptive"] = True
                yield "fang", "json", clients, "keep-alive", repetition, options


def adaptive_summary(report):
    grouped = {}
    for row in report["samples"]:
        options = row["diagnostic"]
        grouped.setdefault((options["wait_ms"], row["clients"], options["arm"]), []).append(row)
    lines = [
        f"## Adaptive worker comparison: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']}", "",
        "Two equal measured request bursts separated by a three-second quiet interval. Initial measurement follows warm-up; reburst does not.",
        "Thread snapshots include control and admission threads; they are not peak worker counts.",
        "", "| Wait ms | Clients | Arm | Passed | First req/s | First P99 ms | Second req/s | Second P99 ms | First CPU µs/req | Second CPU µs/req | Ready RSS MiB | Quiet RSS MiB | Peak RSS MiB | Threads ready/warm/after/quiet/reburst |",
        "| ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for (delay, clients, arm), rows in grouped.items():
        valid = [row for row in rows if row["status"] == "passed"]
        def median(values, digits=2):
            return f"{statistics.median(values):,.{digits}f}" if values and None not in values else "n/a"
        def phase_metric(row, phase, metric):
            return row[phase][metric]
        def memory(row, phase, field):
            return (row.get("memory", {}).get(phase, {}).get("status", {}).get("value") or {}).get(field)
        def mib(value):
            return value / 2**20 if value is not None else None
        lines.append("| " + " | ".join(map(str, (delay, clients, arm, f"{len(valid)}/{len(rows)}",
            median([phase_metric(row, "measurement", "requests_per_second") for row in valid], 0),
            median([row["measurement"]["latency_ms"]["p99"] for row in valid]),
            median([phase_metric(row, "reburst", "requests_per_second") for row in valid], 0),
            median([row["reburst"]["latency_ms"]["p99"] for row in valid]),
            median([server_cpu_us_per_request(row["measurement"]) for row in valid]),
            median([server_cpu_us_per_request(row["reburst"]) for row in valid]),
            median([mib(memory(row, "readiness", "VmRSS")) for row in valid]),
            median([mib(memory(row, "quiet", "VmRSS")) for row in valid]),
            median([mib(row["server_peak_rss_bytes"]["value"]) for row in valid]),
            "/".join(median([memory(row, phase, "Threads") for row in valid], 0)
                     for phase in ("readiness", "warmup", "after", "quiet", "after_reburst"))))) + " |")
    lines += ["", "See `adaptive-results.json` for raw samples, RSS snapshots, and failure reasons."]
    return "\n".join(lines) + "\n"


def memory_cases():
    cells = ((0, 16), (0, 1024), (20, 1024))
    for repetition in range(1, MEMORY_REPETITIONS + 1):
        first = (repetition - 1) % len(MEMORY_WORKERS)
        for delay, clients in cells:
            for workers in MEMORY_WORKERS[first:] + MEMORY_WORKERS[:first]:
                yield "fang", "json", clients, "keep-alive", repetition, dict(
                    variant=f"mem-{delay}ms-{workers}workers", requests=LATENCY_REQUESTS,
                    stagger_ms=0, trace=False, wait_ms=delay, workers=workers, memory_profile=True)


def memory_summary(report):
    cells = {}
    for row in report["samples"]:
        diagnostic = row["diagnostic"]
        cells.setdefault((diagnostic["wait_ms"], row["clients"], diagnostic["workers"]), []).append(row)
    lines = [
        f"## Worker memory comparison: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']}", "",
        "Memory snapshots occur outside measured request time; the ready snapshot follows one health request.",
        "Stack-containing VMAs are a sampled attribution, not exact stack or allocator usage. Running/unreadable threads can be phase-dependent. Report each phase as a snapshot, not an attributed delta without a verified common cohort.", "",
        "| Wait ms | Clients | Workers | Passed | Req/s | P99 ms | Ready RSS MiB | Peak RSS MiB | Threads |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (delay, clients, workers), rows in cells.items():
        valid = [row for row in rows if row["status"] == "passed"]
        def median(values, digits=2):
            return f"{statistics.median(values):,.{digits}f}" if values and None not in values else "n/a"
        def ready(row, key):
            return (row.get("memory", {}).get("ready", {}).get("status", {}).get("value") or {}).get(key)
        def mib(value):
            return value / 2**20 if value is not None else None
        lines.append("| " + " | ".join(map(str, (delay, clients, workers, f"{len(valid)}/{len(rows)}",
                     median([row["measurement"]["requests_per_second"] for row in valid], 0),
                     median([row["measurement"]["latency_ms"]["p99"] for row in valid]),
                     median([mib(ready(row, "VmRSS")) for row in valid]),
                     median([mib(row["server_peak_rss_bytes"]["value"]) for row in valid]),
                     median([ready(row, "Threads") for row in valid], 0)))) + " |")
    lines += ["", "### Post-workload attribution", "",
              "Medians where all passed samples have the metric; mappings are deduplicated and can include TLS.",
              "The quiet snapshot follows a one-second pause after the post-workload snapshot. It is not a trim intervention.",
              "", "| Wait ms | Clients | Workers | After RSS MiB | Quiet RSS MiB | Minimum matched thread pointers % (after) | Stack-containing VMA RSS MiB (after) | Stack-containing VMA virtual MiB (after) |",
              "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for (delay, clients, workers), rows in cells.items():
        valid = [row for row in rows if row["status"] == "passed"]
        def memory_value(row, phase, group, metric):
            return ((row.get("memory", {}).get(phase, {}).get(group, {}).get("value") or {}).get(metric))
        def coverage_ratio(row):
            mapping = row.get("memory", {}).get("after", {}).get("stack_mappings", {})
            coverage = (mapping.get("value") or mapping).get("coverage", {})
            return 100 * coverage["matched"] / coverage["sampled"] if coverage.get("sampled") else None
        lines.append("| " + " | ".join(map(str, (delay, clients, workers,
            median([mib(memory_value(row, "after", "status", "VmRSS")) for row in valid]),
            median([mib(memory_value(row, "quiet", "status", "VmRSS")) for row in valid]),
            f"{min(coverage_ratio(row) for row in valid):.2f}%" if valid and all(coverage_ratio(row) is not None for row in valid) else "n/a",
            median([mib(memory_value(row, "after", "stack_mappings", "rss_bytes")) for row in valid]),
            median([mib(memory_value(row, "after", "stack_mappings", "size_bytes")) for row in valid])))) + " |")
    lines += ["", "See `memory-results.json` and the per-sample map snapshots. VmStk alone is not a measurement of every worker stack."]
    return "\n".join(lines) + "\n"


def sse_cases():
    arms = tuple(("fang", workers) for workers in WAITING_WORKERS) + (("gin", None),)
    for repetition in range(1, WAITING_REPETITIONS + 1):
        first = (repetition - 1) % len(arms)
        for framework, workers in arms[first:] + arms[:first]:
            yield framework, workers, repetition


def sse_sample(framework, workers, repetition, binaries, output, env):
    name = f"sse-{framework}-{workers if workers is not None else 'runtime'}-{repetition}"
    logs = output / name
    logs.mkdir()
    report = dict(framework=framework, workers=workers, repetition=repetition, logs=name,
                  streams=SSE_STREAMS, hold_seconds=SSE_HOLD_SECONDS, ready_streams=0, finished_streams=0,
                  probe_clients=SSE_PROBES, status="failed", reason=None, probe=None,
                  setup_ms=None, server_exit_code=None, server_peak_rss_bytes=unavailable("not measured"))
    command = [binaries[framework], "--sse"]
    if workers is not None:
        command.append(f"--workers={workers}")
    connections = []
    responses = []
    try:
        with (logs / "server.stdout.log").open("w") as out, (logs / "server.stderr.log").open("w") as err:
            server = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=out, stderr=err, env=env)
            try:
                port = await_port(server, logs / "server.stdout.log")
                readiness, _ = request_phase(binaries["client"], port, "json", 1, 1, 1,
                                             logs, "readiness", env)
                if readiness["status"] != "passed":
                    raise RuntimeError("readiness workload failed")
                started = time.monotonic()
                for _ in range(SSE_STREAMS):
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
                    connections.append(connection)
                    connection.request("GET", "/events", headers={"Connection": "close"})
                    response = connection.getresponse()
                    responses.append(response)
                    if (response.status != 200 or response.getheader("Content-Type") != "text/event-stream"
                            or response.read(len(b"data: ready\n\n")) != b"data: ready\n\n"):
                        raise RuntimeError("event stream did not produce the initial event")
                    report["ready_streams"] += 1
                report["setup_ms"] = (time.monotonic() - started) * 1000
                # All 64 initial events must arrive well before the first hold
                # can end. A slow setup is not comparable and is retained as a failure.
                if report["setup_ms"] >= (SSE_HOLD_SECONDS - 1) * 1000:
                    raise RuntimeError("event stream setup consumed the hold interval")
                report["probe"], _ = request_phase(binaries["client"], port, "json", SSE_PROBES, 1, 1,
                                                    logs, "probe", env)
                report["server_peak_rss_bytes"] = peak_rss(server.pid)
                for response in responses:
                    if response.read() != b"data: done\n\n":
                        raise RuntimeError("event stream did not finish with the expected event")
                    report["finished_streams"] += 1
                if report["probe"]["status"] != "passed":
                    raise RuntimeError("HTTP probe workload failed")
            finally:
                for response in responses:
                    response.close()
                for connection in connections:
                    connection.close()
                server.stdin.close()
                try:
                    report["server_exit_code"] = server.wait(timeout=SERVER_TIMEOUT)
                except subprocess.TimeoutExpired:
                    server.kill()
                    report["server_exit_code"] = server.wait()
        if report["server_exit_code"] != 0:
            raise RuntimeError("server did not stop cleanly")
        report["status"] = "passed"
    except (OSError, RuntimeError, subprocess.TimeoutExpired, ValueError, http.client.HTTPException) as error:
        report["reason"] = str(error)
    return report


def sse_summary(report):
    cells = {}
    for row in report["samples"]:
        cells.setdefault((row["framework"], row["workers"]), []).append(row)
    lines = [
        f"## Held event stream comparison: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']}", "",
        f"{SSE_STREAMS} open streams, {SSE_HOLD_SECONDS}s hold, {SSE_PROBES} concurrent normal HTTP probes.",
        "The table reports the median of each sample's probe P99; failed samples are retained.", "",
        "| Server | Workers | Passed | Setup ms | Probe P99 ms | Peak MiB |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for (framework, workers), rows in cells.items():
        valid = [row for row in rows if row["status"] == "passed"]
        def median(values):
            return f"{statistics.median(values):.2f}" if values and None not in values else "n/a"
        rss = [row["server_peak_rss_bytes"]["value"] for row in valid]
        lines.append("| " + " | ".join(map(str, (framework, workers if workers is not None else "runtime",
                     f"{len(valid)}/{len(rows)}", median([row["setup_ms"] for row in valid]),
                     median([row["probe"]["latency_ms"]["p99"] for row in valid]),
                     median([value / 2**20 if value is not None else None for value in rss])))) + " |")
    lines += ["", "See `sse-results.json` and raw client logs for the complete samples."]
    return "\n".join(lines) + "\n"


def waiting_cases():
    """Compare explicit worker counts and Gin using identical delays and request sequences."""
    arms = tuple(("fang", workers) for workers in WAITING_WORKERS) + (("gin", None),)
    cells = [(0, workload, mode, clients, LATENCY_REQUESTS)
             for workload in WORKLOADS for mode in ("keep-alive", "new-tcp") for clients in LATENCY_CLIENTS]
    cells += [(delay, "json", "keep-alive", clients, REQUESTS)
              for delay in WAITING_DELAYS for clients in EXTENDED_CLIENTS]
    for repetition in range(1, WAITING_REPETITIONS + 1):
        first = (repetition - 1) % len(arms)
        for delay, workload, mode, clients, requests in cells:
            for framework, workers in arms[first:] + arms[:first]:
                variant = f"wait-{delay}ms" + (f"-{workers}workers" if workers is not None else "")
                options = dict(variant=variant, requests=requests, stagger_ms=0, trace=False, wait_ms=delay)
                if workers is not None:
                    options["workers"] = workers
                yield framework, workload, clients, mode, repetition, options


def waiting_async_cases():
    """Compare equal delays with asynchronous runtimes and owned Fang continuations."""
    arms = tuple(("fang", workers, False) for workers in WAITING_WORKERS) + (
        ("gin", None, False), ("axum", None, False), ("fang", 64, True))
    cells = [(delay, clients, "json") for delay in WAITING_DELAYS for clients in EXTENDED_CLIENTS]
    # One additional matched mixed-workload cell: clients alternate immediate plaintext
    # and delayed JSON, with opposite starting phases on alternating clients.
    cells.append((20, 1024, "mixed"))
    for repetition in range(1, WAITING_ASYNC_REPETITIONS + 1):
        first = (repetition - 1) % len(arms)
        for delay, clients, workload in cells:
            for framework, workers, deferred in arms[first:] + arms[:first]:
                variant = f"async-wait-{delay}ms" + (f"-{workers}workers" if workers is not None else "")
                options = dict(variant=variant, requests=WAITING_ASYNC_REQUESTS, stagger_ms=0,
                               trace=False, wait_ms=delay, extended_tail=True)
                if workers is not None:
                    options["workers"] = workers
                if deferred:
                    options["deferred"] = True
                    options["variant"] += "-deferred"
                if workload == "mixed":
                    options["mixed"] = True
                    options["variant"] += "-mixed"
                yield framework, workload, clients, "keep-alive", repetition, options


def waiting_summary(report):
    cells = {}
    for row in report["samples"]:
        diagnostic = row["diagnostic"]
        key = (diagnostic["wait_ms"], row["workload"], row["mode"], row["clients"],
               row["framework"] + (" deferred" if diagnostic.get("deferred") else ""), diagnostic.get("workers"))
        cells.setdefault(key, []).append(row)
    lines = [
        f"## Waiting handler comparison: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']}", "",
        "Medians of passed samples only. Failed process starts or requests remain in the artifact.", "",
        "| Wait ms | Payload | Mode | Clients | Server | Workers | Passed | Req/s | P99 ms | Server CPU µs/req | Switches/req | Peak MiB |",
        "| ---: | --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    async_wait = report["matrix"] == "waiting-async"
    if async_wait:
        lines[0] = f"## Blocking and asynchronous waiting comparison: {report['status']}"
        lines[4] += " Axum uses Tokio timers, Gin uses Go timers, Fang uses blocking workers or owned timer continuations; requested delay is not guaranteed elapsed time."
        lines[-2] = lines[-2].replace("P99 ms |", "P99 ms | P99.9 ms | Fast P99 ms | Waiting P99 ms |")
        lines[-1] += " ---: | ---: | ---: |"
    for key, rows in cells.items():
        valid_rows = [row for row in rows if row["status"] == "passed"]
        valid = [latency_metrics(row) for row in valid_rows]
        if async_wait:
            for metrics, row in zip(valid, valid_rows, strict=True):
                metrics["p99.9_ms"] = row["measurement"]["latency_ms"]["p99.9"]
                mixed = row["measurement"].get("mixed_latency", {})
                metrics["fast_p99_ms"] = mixed.get("fast", {}).get("p99_ms")
                metrics["waiting_p99_ms"] = mixed.get("waiting", {}).get("p99_ms")
        def median(metric, precision):
            values = [sample[metric] for sample in valid]
            return f"{statistics.median(values):,.{precision}f}" if values and None not in values else "n/a"
        delay, workload, mode, clients, framework, workers = key
        lines.append("| " + " | ".join(map(str, (delay, workload, mode, clients, framework,
                     workers if workers is not None else "runtime", f"{len(valid)}/{len(rows)}",
                     median("requests_per_second", 0), median("p99_ms", 2),
                     *([median("p99.9_ms", 2), median("fast_p99_ms", 2), median("waiting_p99_ms", 2)] if async_wait else []),
                     median("server_cpu_us_per_request", 1), median("server_switches_per_request", 2),
                     median("server_peak_rss_mib", 1)))) + " |")
    lines += ["", f"See `{report['matrix']}-results.json` for raw samples, limits, and failure reasons."]
    return "\n".join(lines) + "\n"


def latency_cases(arms, clients_levels=LATENCY_CLIENTS, requests=LATENCY_REQUESTS,
                  repetitions=LATENCY_REPETITIONS, variant="latency"):
    """Visit every cell in each repetition and rotate its arms, so runner drift reaches all of them."""
    for repetition in range(1, repetitions + 1):
        first = (repetition - 1) % len(arms)
        for workload in WORKLOADS:
            for mode in ("keep-alive", "new-tcp"):
                for clients in clients_levels:
                    for arm in arms[first:] + arms[:first]:
                        yield arm, workload, clients, mode, repetition, dict(
                            variant=variant, requests=requests, stagger_ms=0, trace=False)


def fang_only_arms(revisions, head):
    """Validate labels before constructing paths or samples; no non-Fang arm is permitted."""
    if len(revisions) > MAX_FANG_REVISIONS:
        raise ValueError(f"at most {MAX_FANG_REVISIONS} reference revisions")
    if any(not re.fullmatch(r"[0-9a-f]{40}", revision) for revision in revisions):
        raise ValueError("references must be full lowercase commit hashes")
    if len(set(revisions)) != len(revisions) or head in revisions:
        raise ValueError("reference revisions must be distinct and differ from the selected head")
    return ("fang", *revisions)


def fang_only_cells(matrix, arms):
    if matrix == "fang-latency":
        return LATENCY_CLIENTS, LATENCY_REQUESTS, LATENCY_REPETITIONS
    if matrix == "fang-routine":
        return ROUTINE_CLIENTS, REQUESTS, max(REPETITIONS, len(arms))
    if matrix == "fang-extended":
        return ROUTINE_CLIENTS + EXTENDED_CLIENTS, REQUESTS, max(REPETITIONS, len(arms))
    raise ValueError("not a Fang-only matrix")


def fang_only_cases(matrix, arms):
    levels, requests, repetitions = fang_only_cells(matrix, arms)
    for *case, diagnostic in latency_cases(arms, levels, requests, repetitions, matrix):
        yield (*case, dict(diagnostic, fang_only=True, extended_tail=True, requested_backlog=4096))


def latency_metrics(row):
    measurement = row["measurement"]
    requests = measurement["successes"]
    before, after = (measurement["server_context_switches"][side]["value"] for side in ("before", "after"))
    rss = row["server_peak_rss_bytes"]["value"]
    client_seconds = measured_usage(measurement["client_cpu"]["seconds"])
    result = dict(
        requests_per_second=measurement["requests_per_second"],
        **{f"{name}_ms": measurement["latency_ms"][name] for name in ("p50", "p95", "p99")},
        server_cpu_us_per_request=server_cpu_us_per_request(measurement),
        client_cpu_us_per_request=None if client_seconds is None else 1e6 * client_seconds / requests,
        server_switches_per_request=None if before is None or after is None else (after - before) / requests,
        server_peak_rss_mib=None if rss is None else rss / 2**20,
    )
    if row.get("diagnostic", {}).get("fang_only"):
        result["p99.9_ms"] = measurement["latency_ms"].get("p99.9")
        pss = row.get("memory_after", {}).get("smaps_rollup", {}).get("value") or {}
        result["server_pss_after_mib"] = pss["Pss"] / 2**20 if "Pss" in pss else None
    return result


def percent_change(value, base):
    return None if value is None or not base else 100 * (value / base - 1)


def spread(values):
    if not values or None in values:
        return None
    return dict(median=statistics.median(values), minimum=min(values), maximum=max(values))


def latency_comparisons(samples, reference):
    """Summarize every arm of every cell and pair it with the reference run of the same repetition."""
    cells = {}
    for row in samples:
        cell = cells.setdefault((row["workload"], row["mode"], row["clients"]), {})
        cell.setdefault(row["framework"], []).append(row)
    result = []
    for (workload, mode, clients), arms in cells.items():
        metrics = {arm: {row["repetition"]: latency_metrics(row) for row in rows if row["status"] == "passed"}
                   for arm, rows in arms.items()}
        base = metrics.get(reference, {})
        for arm, rows in arms.items():
            runs = metrics[arm]
            names = next(iter(runs.values()), {})
            measured = [row["measurement"] for row in rows if row["measurement"]]
            result.append(dict(
                workload=workload, mode=mode, clients=clients, framework=arm, samples=len(rows), passed=len(runs),
                errors=sum(m["errors"] + m["unattempted"] for m in measured),
                requests_ge_100ms=sum(m["requests_ge_100ms"] for m in measured),
                requests_ge_1s=sum(m["requests_ge_1s"] for m in measured),
                values={name: spread([run[name] for run in runs.values()]) for name in names},
                change_percent=None if reference is None or arm == reference else {
                    name: spread([percent_change(run[name], base[repetition][name])
                                  for repetition, run in runs.items() if repetition in base])
                    for name in names},
            ))
    return result


def latency_summary(report):
    fang_only = report["matrix"] in FANG_ONLY_MATRICES
    def median(value, digits):
        return "n/a" if value is None else f"{value['median']:,.{digits}f}"

    def ranged(value, form):
        return "n/a" if value is None else "{} ({} to {})".format(
            *(format(value[name], form) for name in ("median", "minimum", "maximum")))

    def label(arm):
        return arm if arm in ("fang", *TARGETS) else f"`{arm[:9]}`"

    lines = [
        f"## {'Fang-only ' + report['matrix'].removeprefix('fang-') + ' benchmark' if fang_only else 'Latency comparison'}: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']} · "
        f"{len(report['samples'])} samples of {report.get('requests_per_sample', LATENCY_REQUESTS):,} requests", "",
        "Medians over the repetitions of each cell, with the range in parentheses. Counts and errors are totals.", "",
        "| Payload | Mode | Clients | Server | Passed | Req/s | P50 ms | P95 ms | P99 ms | ≥100 ms | ≥1 s | Errors "
        "| Server CPU µs/req | Switches/req | Peak MiB |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if fang_only:
        lines[-2] = lines[-2].replace("P99 ms |", "P99 ms | P99.9 ms |") + " PSS after MiB |"
        lines[-1] += " ---: | ---: |"
    for cell in report["comparisons"]:
        values = cell["values"].get
        lines.append("| " + " | ".join(map(str, (
            cell["workload"], cell["mode"], cell["clients"], label(cell["framework"]),
            f"{cell['passed']}/{cell['samples']}", median(values("requests_per_second"), 0),
            median(values("p50_ms"), 3), median(values("p95_ms"), 2), ranged(values("p99_ms"), ".2f"),
            *([ranged(values("p99.9_ms"), ".2f")] if fang_only else []),
            cell["requests_ge_100ms"], cell["requests_ge_1s"], cell["errors"],
            median(values("server_cpu_us_per_request"), 1), median(values("server_switches_per_request"), 2),
            median(values("server_peak_rss_mib"), 1),
            *([median(values("server_pss_after_mib"), 1)] if fang_only else [])))) + " |")
    if fang_only and report["reference"] is None:
        lines += ["", "Single Fang revision: no comparison or speedup is inferred."]
        lines += ["", f"See `{report['matrix']}-results.json` and per-sample logs for raw latency and unavailable metrics."]
        return "\n".join(lines) + "\n"
    lines += [
        "", f"### Percent change relative to {label(report['reference'])}", "",
        "Medians of the changes within each repetition, with the range in parentheses.", "",
        "| Payload | Mode | Clients | Server | Req/s | P50 | P95 | P99 | Server CPU/req |",
        "| --- | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    change_metrics = ("requests_per_second", "p50_ms", "p95_ms", "p99_ms", "server_cpu_us_per_request")
    if fang_only:
        lines[-2] += " P99.9 | Peak RSS | PSS after |"
        lines[-1] += " ---: | ---: | ---: |"
        change_metrics += ("p99.9_ms", "server_peak_rss_mib", "server_pss_after_mib")
    for cell in report["comparisons"]:
        if cell["change_percent"] is not None:
            lines.append("| " + " | ".join(map(str, (
                cell["workload"], cell["mode"], cell["clients"], label(cell["framework"]),
                *(ranged(cell["change_percent"].get(name), "+.1f") for name in change_metrics)))) + " |")
    lines += ["", f"See `{report['matrix']}-results.json` and the per-sample logs for raw latency and unavailable metrics."]
    return "\n".join(lines) + "\n"


def rate_options(places, placement, variant, **options):
    return dict(variant=f"{variant}-{placement}", placement=placement, cpus=places[placement], batch=RATE_BATCH,
                requests=RATE_REQUESTS, stagger_ms=0, trace=False, extended_tail=True, **options)


def rate_calibrations(arms, places):
    """Without a rate, find the throughput that every server reaches in each placement."""
    for repetition in range(1, RATE_CALIBRATIONS + 1):
        first = (repetition - 1) % len(arms)
        for placement in places:
            for clients in RATE_CLIENTS:
                for arm in arms[first:] + arms[:first]:
                    yield (arm, "plaintext", clients, "keep-alive", repetition,
                           rate_options(places, placement, "calibration"))


def rate_capacities(samples):
    """The slowest server sets the rate of its cell, so that all servers get the same offered rate."""
    runs = {}
    for row in samples:
        cell = runs.setdefault((row["diagnostic"]["placement"], row["clients"]), {})
        cell.setdefault(row["framework"], []).append(row["measurement"]["requests_per_second"])
    return {cell: min(statistics.median(values) for values in arms.values()) for cell, arms in runs.items()}


def rate_cases(arms, places, capacities):
    for repetition in range(1, RATE_REPETITIONS + 1):
        first = (repetition - 1) % len(arms)
        for placement in places:
            for clients in RATE_CLIENTS:
                for share in RATE_SHARES:
                    for arm in arms[first:] + arms[:first]:
                        yield arm, "plaintext", clients, "keep-alive", repetition, rate_options(
                            places, placement, f"rate-{share}", offered_share=share,
                            rate=int(capacities[placement, clients] * share / 100))


def rate_cells(samples):
    """Summarize each server at each placement, concurrency and offered rate."""
    cells = {}
    for row in samples:
        options = row["diagnostic"]
        cells.setdefault((options["placement"], row["clients"], options["offered_share"], row["framework"]), []).append(row)
    result = []
    for (placement, clients, share, framework), rows in cells.items():
        passed = [row for row in rows if row["status"] == "passed"]
        loads = [row["measurement"]["load"] for row in passed]
        measured = [row["measurement"] for row in rows if row["measurement"]]
        resources = [latency_metrics(row) for row in passed]
        limits = [limit for load in loads for limit in load["client_limits"]]
        result.append(dict(
            placement=placement, clients=clients, offered_share=share, framework=framework,
            offered_rps=rows[0]["diagnostic"]["rate"], samples=len(rows), passed=len(passed),
            errors=sum(m["errors"] + m["unattempted"] for m in measured),
            rate_missed=sum(not load["rate_met"] for load in loads),
            client_limited=sum(bool(load["client_limits"]) for load in loads),
            client_limits={limit: limits.count(limit) for limit in sorted(set(limits))},
            values={
                **{name: spread([row["measurement"]["latency_ms"][name] for row in passed])
                   for name in ("p50", "p95", "p99", "p99.9")},
                **{name: spread([load[name] for load in loads])
                   for name in ("achieved_ratio", "client_cpu_share", "late_p50_ms", "late_p99_ms",
                                "exchange_p50_ms", "exchange_p99_ms", "wire_p50_ms", "wire_p99_ms",
                                "receive_p50_ms", "receive_p99_ms")},
                "late_share_of_slowest_percent": spread([load["slowest_percent_share"]["late"] for load in loads]),
                **{name: spread([row[name] for row in resources])
                   for name in ("server_cpu_us_per_request", "client_cpu_us_per_request", "server_peak_rss_mib")},
            }))
    return result


def rate_summary(report):
    def show(value, digits, ranged=False):
        if value is None:
            return "n/a"
        text = f"{value['median']:.{digits}f}"
        return text + (f" ({value['minimum']:.{digits}f} to {value['maximum']:.{digits}f})" if ranged else "")

    def percent(value):
        return "n/a" if value is None else f"{100 * value['median']:.0f}%"

    lines = [
        f"## Equal offered rates: {report['status']}", "",
        f"Fang `{report['metadata']['fang_commit']}` · {report['metadata']['cpu_model']} · keep-alive with up to {RATE_BATCH} "
        f"requests per connection · {RATE_REQUESTS:,} requests per sample", "",
        "The rate is a share of the throughput that the slowest server reaches in the same placement. Latency counts from the "
        "time that a request is due. Exchange excludes blocking, late dispatch and connect time. Wire runs from send to "
        "the final kernel receive timestamp. Receive includes client wake-up, read and validation. "
        "Values are medians, with the range in parentheses. Percentiles of the parts do not add up.", "",
        f"**Limited** counts the samples in which the request generator is the limit: it uses at least {CLIENT_CPU_LIMIT:.0%} of its "
        f"CPUs (`client-cpu`), or its own late sends make up at least {LATE_TAIL_LIMIT:.0%} of the latency of the slowest 1% "
        "(`late-sends`). Do not read these cells as a difference between servers. **Missed** counts the samples below "
        f"{RATE_MET:.0%} of the offered rate.", "",
    ]
    for placement, cpus in report["metadata"].get("placements", {}).items():
        lines.append(f"- `{placement}`: server CPUs {cpus['server']}, client CPUs {cpus['client']}")
    lines += [
        "", "| Placement | Clients | Load | Offered req/s | Server | Passed | P50 ms | P95 ms | P99 ms | P99.9 ms | Exchange P99 ms "
        "| Wire P99 ms | Receive P99 ms | Late P99 ms | Client CPU | Server CPU µs/req | Peak MiB | Errors | Missed | Limited |",
        "| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for cell in report["comparisons"]:
        values = cell["values"]
        limited = f"{cell['client_limited']}/{cell['passed']}"
        if cell["client_limits"]:
            limited = f"**{limited}** " + ", ".join(f"`{name}`" for name in cell["client_limits"])
        lines.append("| " + " | ".join((
            cell["placement"], str(cell["clients"]), f"{cell['offered_share']}%", f"{cell['offered_rps']:,}",
            ROUTINE_TARGETS.get(cell["framework"], "Fang"), f"{cell['passed']}/{cell['samples']}",
            show(values["p50"], 3), show(values["p95"], 2), show(values["p99"], 2, True), show(values["p99.9"], 2),
            show(values["exchange_p99_ms"], 3), show(values["wire_p99_ms"], 3), show(values["receive_p99_ms"], 3),
            show(values["late_p99_ms"], 3), percent(values["client_cpu_share"]),
            show(values["server_cpu_us_per_request"], 1), show(values["server_peak_rss_mib"], 1),
            str(cell["errors"]), str(cell["rate_missed"]), limited)) + " |")
    lines += ["", "See `rate-results.json` for the calibration and all values, and the per-sample logs for the time of each request."]
    return "\n".join(lines) + "\n"


def binary_identity(binaries):
    result = {}
    for name, path in binaries.items():
        with path.open("rb") as binary:
            result[name] = dict(bytes=path.stat().st_size, sha256=hashlib.file_digest(binary, "sha256").hexdigest())
    return result


def run_matrix_cases(matrix, cases, report, publish, run_sample):
    failed = False
    for framework, workload, clients, mode, repetition, diagnostic in cases:
        row = run_sample(framework, workload, clients, mode, repetition, diagnostic)
        report["samples"].append(row)
        if row["status"] != "passed":
            report["status"] = "failed"
            failed = True
            publish()
            print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
            if matrix not in ("backlog", "latency", "waiting", "waiting-async", "memory", "keratine", "adaptive", "rate", *FANG_ONLY_MATRICES):
                return 1
            continue
        publish()
    if matrix == "diagnostic":
        report["trace_overhead_pairs"] = trace_overhead(report["samples"])
    if matrix == "latency" or matrix in FANG_ONLY_MATRICES:
        report["comparisons"] = latency_comparisons(report["samples"], report["reference"])
    if matrix == "rate":
        report["comparisons"] = rate_cells(report["samples"])
    if not failed:
        report["status"] = "passed"
    publish()
    return 1 if failed else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matrix", choices=("routine", "extended", "diagnostic", "listener", "backlog",
                                             "latency", "waiting", "waiting-async", "sse", "memory", "keratine", "adaptive", "rate",
                                             *FANG_ONLY_MATRICES), required=True)
    parser.add_argument("--revision", action="append", default=[], metavar="COMMIT",
                        help="another Fang executable in the bin directory; first is the paired reference")
    parser.add_argument("--bin-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fang_only = args.matrix in FANG_ONLY_MATRICES
    if args.revision and args.matrix != "latency" and not fang_only:
        parser.error("--revision requires the latency or a Fang-only matrix")
    args.output.mkdir(parents=True, exist_ok=True)
    if fang_only:
        try:
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            names = fang_only_arms(args.revision, head) + ("client",)
        except ValueError as error:
            parser.error(str(error))
    else:
        names = ("fang", *args.revision) + (
            tuple(ROUTINE_TARGETS) if args.matrix in ("routine", "extended", "rate") else
            tuple(TARGETS) if args.matrix in TARGET_MATRICES else ("gin",)) + ("client",)
    if args.matrix == "keratine":
        names = ("fang", "keratine", "gin", "client")
    binaries = {name: args.bin_dir.resolve() / name for name in names}
    cpus = sorted(os.sched_getaffinity(0))
    env = dict(os.environ, GOMAXPROCS=str(len(cpus)))
    report = {
        "schema_version": 2, "matrix": args.matrix, "status": "incomplete",
        "metadata": metadata(cpus, binaries, args.output), "samples": [], "comparisons": [],
    }
    levels = ROUTINE_CLIENTS + EXTENDED_CLIENTS if args.matrix == "extended" else ROUTINE_CLIENTS

    def publish():
        filename = (f"{args.matrix}-results.json"
                    if args.matrix in ("listener", "diagnostic", "backlog", "latency", "waiting", "waiting-async", "sse", "memory", "keratine", "adaptive", "rate", *FANG_ONLY_MATRICES) else "results.json")
        (args.output / filename).write_text(json.dumps(report, indent=2) + "\n")
        (args.output / "summary.md").write_text(summary(report))

    if args.matrix == "keratine":
        report["metadata"]["binaries"] = binary_identity(binaries)
        report["metadata"]["keratine_commit"] = KERATINE_COMMIT
        report["send_q_calibration"] = calibrate_send_q()
        def run_keratine_sample(framework, workload, clients, mode, repetition, diagnostic):
            return sample(framework, workload, clients, mode, repetition, binaries, args.output, env,
                          diagnostic, report["send_q_calibration"])
        return run_matrix_cases(args.matrix, keratine_cases(), report, publish, run_keratine_sample)

    if args.matrix == "rate":
        places = placements(cpus)
        arms = names[:-1]
        # The generator has a different CPU budget in each placement.
        report["metadata"].pop("client_cpu_count", None)
        report["metadata"].update(binaries=binary_identity(binaries), keratine_commit=KERATINE_COMMIT,
                                  placements=places, final_connection="close-at-limit-only")

        def run_rate_sample(framework, workload, clients, mode, repetition, diagnostic):
            return sample(framework, workload, clients, mode, repetition, binaries, args.output, env, diagnostic)

        report["calibration"] = {"samples": [], "capacities": []}
        for case in rate_calibrations(arms, places):
            row = run_rate_sample(*case)
            report["calibration"]["samples"].append(row)
            if row["status"] != "passed":
                report["status"] = "failed"
                publish()
                print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
                return 1
        capacities = rate_capacities(report["calibration"]["samples"])
        report["calibration"]["capacities"] = [
            dict(placement=placement, clients=clients, requests_per_second=value)
            for (placement, clients), value in capacities.items()]
        return run_matrix_cases(args.matrix, rate_cases(arms, places, capacities), report, publish, run_rate_sample)

    if args.matrix == "sse":
        report["metadata"]["binaries"] = binary_identity(binaries)
        for framework, workers, repetition in sse_cases():
            report["samples"].append(sse_sample(framework, workers, repetition, binaries, args.output, env))
            publish()
        report["status"] = "passed" if all(row["status"] == "passed" for row in report["samples"]) else "failed"
        publish()
        return 0 if report["status"] == "passed" else 1

    if args.matrix in ("waiting", "waiting-async", "memory", "adaptive"):
        report["metadata"]["binaries"] = binary_identity(binaries)
        report["metadata"]["worker_candidates"] = (ADAPTIVE_ARMS if args.matrix == "adaptive" else
                                                    MEMORY_WORKERS if args.matrix == "memory" else WAITING_WORKERS)
        report["metadata"]["pids_max"] = (Path("/sys/fs/cgroup/pids.max").read_text().strip()
                                          if Path("/sys/fs/cgroup/pids.max").is_file() else None)

        def run_waiting_sample(framework, workload, clients, mode, repetition, diagnostic):
            return sample(framework, workload, clients, mode, repetition, binaries, args.output, env, diagnostic)

        cases = {"memory": memory_cases, "waiting": waiting_cases, "waiting-async": waiting_async_cases, "adaptive": adaptive_cases}[args.matrix]()
        return run_matrix_cases(args.matrix, cases, report, publish, run_waiting_sample)

    if args.matrix == "latency" or fang_only:
        report["reference"] = args.revision[0] if args.revision else (None if fang_only else "gin")
        report["metadata"]["binaries"] = binary_identity(binaries)
        if fang_only:
            levels, requests, repetitions = fang_only_cells(args.matrix, names[:-1])
            report.update(requests_per_sample=requests, repetitions=repetitions, clients=list(levels))
            report["metadata"]["revision_by_arm"] = {"fang": report["metadata"]["fang_commit"], **{r: r for r in args.revision}}
            report["send_q_calibration"] = calibrate_send_q()
            report["metadata"]["requested_backlog"] = 4096
            report["metadata"]["pss_scope"] = "post-measurement procfs smaps_rollup snapshot; not peak PSS"
        tracking = report["metadata"]["connection_tracking"] = {"before": connection_tracking()}

        def run_latency_sample(framework, workload, clients, mode, repetition, diagnostic):
            if fang_only:
                row = sample(framework, workload, clients, mode, repetition, binaries, args.output, env,
                             diagnostic, report["send_q_calibration"])
            else:
                row = sample(framework, workload, clients, mode, repetition, binaries, args.output, env, diagnostic)
            tracking["after"] = connection_tracking()
            return row

        cases = fang_only_cases(args.matrix, names[:-1]) if fang_only else latency_cases(names[:-1])
        return run_matrix_cases(args.matrix, cases, report, publish, run_latency_sample)

    if args.matrix in ("diagnostic", "listener", "backlog"):
        if args.matrix != "diagnostic":
            report["metadata"].update(binaries=binary_identity(binaries), fang_proofs=True,
                                      gin_build_flags=["-mod=readonly", "-trimpath"], client_build_flags=["-trimpath"])
            report["metadata"]["fang_initial_backlog"] = {
                "requested": 128, "evidence_kind": "pinned upstream stdlib source",
                "repository": "https://github.com/anthropics/rattle",
                "commit": "3237c1496bb7566637d2bacf51c67d8c984d4e56",
                "path": "rattle/library/third_party/rust/std/src/net/tcp.rt",
                "observed_syscall_argument": False,
            }
            report["send_q_calibration"] = calibrate_send_q()
        cases = {"listener": listener_cases, "backlog": backlog_cases,
                 "diagnostic": diagnostic_cases}[args.matrix]()

        def run_sample(framework, workload, clients, mode, repetition, diagnostic):
            return sample(framework, workload, clients, mode, repetition, binaries, args.output, env, diagnostic,
                          report.get("send_q_calibration"))

        return run_matrix_cases(args.matrix, cases, report, publish, run_sample)

    report["metadata"]["keratine_commit"] = KERATINE_COMMIT
    report["metadata"]["keratine_backlog_patch"] = hashlib.sha256(
        (Path(__file__).parent / "keratine" / "keratine-backlog.patch").read_bytes()).hexdigest()
    report["send_q_calibration"] = calibrate_send_q()
    diagnostic = dict(variant="matched-backlog-4096", requested_backlog=4096, requests=REQUESTS,
                      stagger_ms=0, trace=False, sampling=False, extended_tail=True)
    for workload in WORKLOADS:
        for clients in levels:
            for mode in ("keep-alive", "new-tcp"):
                first = len(report["samples"])
                for repetition in range(1, REPETITIONS + 1):
                    servers = ("fang", *ROUTINE_TARGETS)
                    for framework in servers if repetition % 2 else reversed(servers):
                        row = sample(framework, workload, clients, mode, repetition, binaries, args.output, env,
                                     diagnostic, report["send_q_calibration"])
                        report["samples"].append(row)
                        if row["status"] != "passed":
                            report["status"] = "failed"
                            publish()
                            print(f"{row['logs']}: {row['reason']}", file=sys.stderr)
                            return 1
                        publish()
                report["comparisons"] += [compare(workload, mode, clients, report["samples"][first:], target)
                                          for target in ROUTINE_TARGETS]
    report["status"] = "passed"
    publish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
