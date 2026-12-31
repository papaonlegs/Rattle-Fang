#!/usr/bin/env python3
"""Target the isolated native HTTP body budget and known logical operations."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import time

SPEC = importlib.util.spec_from_file_location("exercise", Path(__file__).with_name("exercise.py"))
assert SPEC and SPEC.loader
exercise = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(exercise)

BUDGET = 131072
FIXED = 98304
CHUNK = 3000
CHUNK_RESERVED = 4096
REUSE = 16384
TOTAL = FIXED + CHUNK_RESERVED + BUDGET + REUSE
REFUSAL = b"Service Unavailable\n"


def request_head(method, target, framing, close):
    return (method + b" " + target + b" HTTP/1.1\r\nHost: localhost\r\nConnection: "
            + (b"close" if close else b"keep-alive") + b"\r\n" + framing + b"\r\n")


def fixed_head(length, close=True):
    return request_head(b"POST", b"/logical", b"Content-Length: " + str(length).encode() + b"\r\n", close)


def response(reader, status, expected_size):
    status_line = reader.readline(4097)
    if not status_line.startswith((b"HTTP/1.0 ", b"HTTP/1.1 ")) or not status_line.endswith(b"\r\n"):
        raise RuntimeError("invalid target HTTP status line")
    if status_line.split(b" ", 2)[1] != str(status).encode():
        raise RuntimeError("unexpected target HTTP status")
    wire_size = len(status_line)
    headers = {}
    for _ in range(32):
        line = reader.readline(4097)
        if len(line) > 4096 or not line.endswith(b"\r\n"):
            raise RuntimeError("invalid target response header")
        wire_size += len(line)
        if line == b"\r\n":
            break
        name, sep, value = line[:-2].partition(b":")
        name = name.lower()
        if not sep or name in headers:
            raise RuntimeError("missing or duplicate target response header")
        headers[name] = value.strip()
    else:
        raise RuntimeError("too many target response headers")
    if headers.get(b"content-length") != str(expected_size).encode():
        raise RuntimeError("invalid target response length")
    if status == 200 and headers.get(b"x-profile-fixture") != b"yes":
        raise RuntimeError("missing target middleware header")
    body = reader.read(expected_size)
    if len(body) != expected_size:
        raise RuntimeError("truncated target response")
    return body, wire_size + len(body)


def connect(port):
    return socket.create_connection(("127.0.0.1", port), timeout=5)


def verify_body(reader, length):
    data, wire = response(reader, 200, 8)
    if data != length.to_bytes(8, "little"):
        raise RuntimeError("wrong logical body response")
    return wire


def probe(port):
    with connect(port) as conn, conn.makefile("rb") as reader:
        conn.sendall(request_head(b"GET", b"/logical-pending", b"", True))
        data, wire = response(reader, 200, 16)
        return (int.from_bytes(data[:8], "little"), int.from_bytes(data[8:], "little")), wire


def await_budget(port, expected, observation):
    # A probe witnesses successful instrumentation publication AFTER actual
    # debit/credit; sleep only limits retry rate, not correctness of arrival.
    for _ in range(100):
        current, wire = probe(port)
        observation["probes"] += 1
        observation["wire_bytes"] += wire
        observation["response_body_bytes"] += 16
        if current == expected:
            return
        if current[0] > expected[0] or current[1] > expected[1]:
            raise RuntimeError("budget changed beyond expected witness")
        time.sleep(0.01)
    raise RuntimeError("expected actual budget publication not observed")


def check_chunk_growth(row):
    # One chunk starts at zero and must stop at both reservation boundaries.
    # Each extra input split adds a distinct intermediate length to both sums.
    required = (0, 1024, 2048)
    extra = row["calls"] - len(required)
    if row["logical_bytes"] != CHUNK or not len(required) <= row["calls"] <= CHUNK:
        raise RuntimeError("unexpected complete logical operation: chunk_growth")
    optional = [offset for offset in range(1, CHUNK) if offset not in required]
    minimum = sum(required) + sum(optional[:extra])
    maximum = sum(required) + sum(optional[len(optional) - extra:])
    before = row["before_bytes_sum"]
    if not minimum <= before <= maximum or row["after_bytes_sum"] != before + CHUNK:
        raise RuntimeError("incorrect actual chunk vector lengths")


def check_observed(observed, target):
    counters = target["counters"]
    validated = []
    skipped = []

    def eligible(name):
        if not counters[name]["complete"]:
            skipped.append(name)
            return False
        validated.append(name)
        return True

    def exact(name, calls, size):
        if not eligible(name):
            return False
        row = counters[name]
        if (row["calls"], row["logical_bytes"]) != (calls, size):
            raise RuntimeError("unexpected complete logical operation: " + name)
        return True

    # Even on an otherwise incomplete attempt, every independently complete
    # row must pass its fixture expectation; contention is never a reason to
    # suppress a fatal validation mismatch in another counter.
    probes = observed["probes"]
    exact("budget_acquire", 6, TOTAL)
    if exact("budget_refuse", 1, REUSE):
        refused = counters["budget_refuse"]
        if refused["before_bytes_sum"] != 0 or refused["after_bytes_sum"] != 0:
            raise RuntimeError("refusal did not observe exhausted budget")
    # Only a reservation that holds bytes is released: not the refused one, nor those of the probes.
    exact("budget_release", 4, TOTAL)
    exact("budget_noop", probes, 0)
    for name in ("unbudgeted_noop", "unbudgeted_grow", "unbudgeted_drop"):
        exact(name, 0, 0)
    # The refused body is never sized.
    exact("body_initial_resize", 3 + probes, 2 * 65536 + REUSE)
    if exact("body_grow_resize", 1, FIXED - 65536):
        growth = counters["body_grow_resize"]
        if growth["before_bytes_sum"] != 65536 or growth["after_bytes_sum"] != FIXED:
            raise RuntimeError("incorrect actual fixed-body resize lengths")
    if eligible("chunk_growth"):
        check_chunk_growth(counters["chunk_growth"])
    if eligible("body_buffer_copy"):
        copied = counters["body_buffer_copy"]
        # May legitimately be zero if TCP splits the header and body, but is
        # bounded by the actual 1KiB native input buffer for each of three bodies.
        if copied["calls"] != probes + 3 or not 0 <= copied["logical_bytes"] <= 3 * 1024:
            raise RuntimeError("unexpected buffered-copy observation")
    exact("serialized_output", 4 + probes, observed["wire_bytes"])
    exact("serialized_body_copy", 4 + probes, observed["response_body_bytes"])
    checks = {"validated_complete_counters": validated, "skipped_incomplete_counters": skipped}
    if target["complete"] != (not skipped):
        raise RuntimeError("inconsistent logical target completeness")
    if skipped:
        return checks, {"status": "unavailable", "reason": "contended logical operation loss; no conservation inferred"}
    return checks, {"status": "verified_complete_single_budget",
                    "acquired_bytes": TOTAL, "released_bytes": TOTAL,
                    "refused_offered_bytes": REUSE, "verified_wire_bytes": observed["wire_bytes"],
                    "verified_response_body_bytes": observed["response_body_bytes"]}


def target_once(binary, placement):
    observed = {"probes": 0, "wire_bytes": 0, "response_body_bytes": 0,
                "fixed_bytes": FIXED, "chunk_bytes": CHUNK, "budget": BUDGET,
                "reused_bytes": REUSE, "held_aborted_bytes": BUDGET}
    server = None
    held = None
    with exercise.affinity(placement["client"]):
        try:
            with exercise.affinity(placement["server"]):
                server = subprocess.Popen([str(binary), "--logical-budget"], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            port = exercise.read_ready_port(server)
            observed["server_affinity_first"] = exercise.verify_server_affinity(server.pid, placement["server"])
            # Fixed body forces a real 65536 -> 98304 logical resize. Reuse
            # this same connection for the canonical chunked growth path.
            with connect(port) as conn, conn.makefile("rb") as reader:
                conn.sendall(fixed_head(FIXED, close=False) + b"x" * FIXED)
                observed["wire_bytes"] += verify_body(reader, FIXED)
                conn.sendall(request_head(b"POST", b"/logical", b"Transfer-Encoding: chunked\r\n", True)
                             + f"{CHUNK:x}\r\n".encode() + b"x" * CHUNK + b"\r\n0\r\n\r\n")
                observed["wire_bytes"] += verify_body(reader, CHUNK)
                if reader.read(1) != b"":
                    raise RuntimeError("extra data after terminal chunk response")
                observed["response_body_bytes"] += 16
            prior = FIXED + CHUNK_RESERVED
            await_budget(port, (prior, prior), observed)
            held = connect(port)
            held.sendall(fixed_head(BUDGET) + b"x")
            await_budget(port, (prior + BUDGET, prior), observed)
            # The pinned held body has consumed the actual budget. Refuse a
            # second request before its body is sent, not by declared limit.
            with connect(port) as conn, conn.makefile("rb") as reader:
                conn.sendall(fixed_head(REUSE))
                data, wire = response(reader, 503, len(REFUSAL))
                if data != REFUSAL:
                    raise RuntimeError("unexpected body budget refusal response")
                observed["wire_bytes"] += wire
                observed["response_body_bytes"] += len(REFUSAL)
            await_budget(port, (prior + BUDGET, prior), observed)
            # A half-close of an incomplete body causes disposal without a
            # response. Verify actual credit publication before attempting reuse.
            held.shutdown(socket.SHUT_WR)
            try:
                if held.recv(1):
                    raise RuntimeError("incomplete body unexpectedly produced a response")
            except ConnectionResetError:
                pass
            held.close()
            held = None
            await_budget(port, (prior + BUDGET, prior + BUDGET), observed)
            with connect(port) as conn, conn.makefile("rb") as reader:
                conn.sendall(fixed_head(REUSE) + b"x" * REUSE)
                observed["wire_bytes"] += verify_body(reader, REUSE)
                observed["response_body_bytes"] += 8
            await_budget(port, (TOTAL, TOTAL), observed)
            observed["server_affinity_last"] = exercise.verify_server_affinity(server.pid, placement["server"])
            server.stdin.close()
            server.stdin = None
            stdout, _ = server.communicate(timeout=10)
            if server.returncode:
                raise RuntimeError("logical target server failed")
        finally:
            if held is not None:
                held.close()
            exercise.close_fixture(server)
    target = exercise.parse_logical(stdout)
    if target is None:
        raise RuntimeError("logical target counters unavailable")
    if any(row["overflow"] for row in target["counters"].values()):
        raise RuntimeError("logical target counter overflow")
    checks, reconciliation = check_observed(observed, target)
    return {"observed": observed, "logical": target, "counter_checks": checks, "reconciliation": reconciliation}


def collect_targets(binary, placement, output, revision, toolchain):
    output.mkdir()
    report = {"schema_version": 1, "revision": revision, "toolchain": toolchain,
              "placement": "shared", "cpu_sets": placement,
              "scope": "targeted single-budget logical lifecycle; not a matched performance sample",
              "status": "running", "attempts": []}

    def persist(status):
        report["status"] = status
        pending = output / "logical-budget.json.tmp"
        pending.write_text(json.dumps(report, indent=2) + "\n")
        pending.replace(output / "logical-budget.json")

    # Preserve each bounded attempt independently. A later fatal failure
    # records only its attempt index/status, without untrusted raw output.
    persist("running")
    for index in range(3):
        try:
            result = target_once(binary, placement)
        except Exception:
            report["failed_attempt"] = {"attempt": index + 1,
                                        "status": "fatal_protocol_validation_or_collection_failure"}
            persist("fatal")
            (output / "logical-budget.md").write_text(
                "# Logical budget fixture failed\n\nFatal failure; no retry or conservation inferred. See hosted job and preceding JSON attempts.\n")
            raise
        report["attempts"].append(result)
        if result["logical"]["complete"]:
            persist("verified")
            return report
        persist("running")
    persist("unavailable")
    (output / "logical-budget.md").write_text(
        "# Logical budget fixture unavailable\n\nNo complete loss-free attempt; no conservation inferred. See JSON for all observed incomplete attempts.\n")
    raise RuntimeError("no complete loss-free logical budget fixture")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    placement = exercise.placements(sorted(os.sched_getaffinity(0)), "both")["shared"]
    report = collect_targets(binary, placement, args.output,
                             subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
                             os.environ.get("RATTLE_COMMIT"))
    attempts = report["attempts"]
    result = attempts[-1]
    observed = result["observed"]
    lines = ["# Native HTTP logical budget and buffer fixture", "",
             "Complete loss-free single-budget fixture, not a physical allocation total or performance sample.", "",
             f"Validated fixed body {FIXED} bytes, chunked body {CHUNK} bytes, held incomplete body {BUDGET} "
             f"bytes, refused offer {REUSE} bytes, reused body {REUSE} bytes.",
             f"Actual acquired/released logical budget: {TOTAL}/{TOTAL} bytes.",
             f"Validated serialized wire/body bytes: {observed['wire_bytes']}/{observed['response_body_bytes']}.",
             f"Publication probes: {observed['probes']}; attempts: {len(attempts)}.", "",
             "| Operation | Calls | Before sum | After sum | Logical bytes | Dropped | Overflow |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for name, row in result["logical"]["counters"].items():
        lines.append(f"| {name} | {row['calls']} | {row['before_bytes_sum']} | {row['after_bytes_sum']} | "
                     f"{row['logical_bytes']} | {row['dropped_calls']} | {row['overflow']} |")
    lines += ["", "Counters cover explicit callsites; overlapping categories are not summed. "
              "Budget before/after represents remaining logical capacity, while vector before/after "
              "represents logical length (not actual allocation or capacity). "
              "No reconciliation is inferred for incomplete attempts or matched sampled workloads."]
    (args.output / "logical-budget.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
