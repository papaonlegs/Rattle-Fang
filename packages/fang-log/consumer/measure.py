"""Matched, single-process application logger measurements on Linux."""

import json
import math
import os
import platform
import signal
import statistics
import subprocess
import sys
import tempfile


WARMUP = 16_384
ATTEMPTS = 1_048_576
LATENCY_SAMPLES = 16_384
ROUNDS = 8
TEXT = b"level=ERROR timestamp_ms=7 code=outer request_id=2 trace_id=ffffffffffffffffffffffffffffffff attempt=3 elapsed_ms=4 retryable=true source=module:123 cause=inner@mod2:5 cause=leaf\n"
JSON = (json.dumps({
    "level": "ERROR", "timestamp_ms": 7, "code": "outer", "request_id": "2",
    "trace_id": "ff" * 16, "attempt": 3, "elapsed_ms": 4, "retryable": True,
    "source": {"module": "module", "line": 123},
    "causes": [{"code": "inner", "source": {"module": "mod2", "line": 5}},
               {"code": "leaf"}],
}, separators=(",", ":")) + "\n").encode("ascii")


def timed_out(_signum, _frame):
    raise TimeoutError("logger benchmark child exceeded 60 seconds")


def observe(binary, mode, phase):
    env = dict(os.environ, FANG_LOG_BENCH_MODE=mode, FANG_LOG_BENCH_PHASE=phase)
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen([binary], env=env, stdout=output) as child:
            signal.alarm(60)
            try:
                _, status, usage = os.wait4(child.pid, 0)
                child.returncode = os.waitstatus_to_exitcode(status)
            except BaseException:
                child.kill()
                child.wait()
                raise
            finally:
                signal.alarm(0)
            if child.returncode:
                raise RuntimeError(f"{mode}/{phase}: child status {child.returncode}")
        output.seek(0)
        header, *samples = output.read().splitlines()
    warmup, attempts, admitted, writes, written, wall_ns, peak_rss = map(int, header.split())
    expected_attempts = ATTEMPTS if phase == "throughput" else LATENCY_SAMPLES
    expected_admitted = expected_attempts if mode.startswith("enabled-") else 0
    line_bytes = len(TEXT if mode.endswith("-text") else JSON)
    if (warmup, attempts, admitted, writes, written) != (
        WARMUP, expected_attempts, expected_admitted, expected_admitted,
        line_bytes * expected_admitted,
    ) or wall_ns <= 0 or peak_rss <= 0:
        raise RuntimeError(f"{mode}/{phase}: unexpected accounting: {header!r}")
    if phase == "throughput":
        if samples:
            raise RuntimeError("unexpected latency samples in throughput phase")
        return {"attempts": attempts, "admitted": admitted, "bytes": written,
                "wall_ns": wall_ns, "attempts_per_s": attempts * 1e9 / wall_ns,
                "cpu_ns_per_attempt_including_warmup": (usage.ru_utime + usage.ru_stime) * 1e9 / (attempts + warmup),
                "peak_rss_kib": peak_rss, "wait4_peak_rss_kib": usage.ru_maxrss}
    values = sorted(map(int, samples))
    if len(values) != LATENCY_SAMPLES or values[0] < 0:
        raise RuntimeError(f"unexpected latency sample count or value in {mode}")
    return {"sample_count": len(values), **{
        f"p{int(p * 100)}_ns_including_clock": values[math.ceil(p * len(values)) - 1]
        for p in (0.50, 0.95, 0.99)
    }}


def describe(values):
    return {"median": statistics.median(values), "min": min(values), "max": max(values)}


def main():
    binary = os.path.abspath(sys.argv[1])
    available = sorted(os.sched_getaffinity(0))
    cpu = available[0]
    # The observer and its children share one CPU; the observer waits during each sample.
    os.sched_setaffinity(0, {cpu})
    signal.signal(signal.SIGALRM, timed_out)
    rows = []
    for round_index in range(ROUNDS):
        formats = ("text", "json") if round_index % 2 == 0 else ("json", "text")
        for format_name in formats:
            states = ("disabled", "enabled") if (round_index // 2) % 2 == 0 else ("enabled", "disabled")
            for state in states:
                mode = f"{state}-{format_name}"
                row = {"round": round_index + 1, "mode": mode}
                row.update(observe(binary, mode, "throughput"))
                row.update(observe(binary, mode, "latency"))
                rows.append(row)
    metrics = ("attempts_per_s", "cpu_ns_per_attempt_including_warmup", "peak_rss_kib",
               "p50_ns_including_clock", "p95_ns_including_clock", "p99_ns_including_clock")
    summary = {}
    for mode in ("disabled-text", "enabled-text", "disabled-json", "enabled-json"):
        selected = [row for row in rows if row["mode"] == mode]
        summary[mode] = {key: describe([row[key] for row in selected]) for key in metrics}
    paired_deltas = {}
    for format_name in ("text", "json"):
        disabled = {row["round"]: row for row in rows if row["mode"] == "disabled-" + format_name}
        enabled = {row["round"]: row for row in rows if row["mode"] == "enabled-" + format_name}
        paired_deltas[format_name] = {key: describe([enabled[i][key] - disabled[i][key] for i in disabled])
                                     for key in metrics}
    with open("/proc/cpuinfo", encoding="utf-8") as info:
        model = next((line.split(":", 1)[1].strip() for line in info if line.startswith("model name")), "unavailable")
    print(json.dumps({"schema": 1, "revision": os.environ["FANG_LOG_BENCH_REVISION"],
                      "run_id": os.environ.get("GITHUB_RUN_ID"), "attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
                      "cpu_model": model, "cpu": cpu, "available_cpus": len(available),
                      "kernel": platform.release(), "rounds": ROUNDS, "rows": rows,
                      "summary": summary, "paired_enabled_minus_disabled": paired_deltas}, indent=2))


if __name__ == "__main__":
    main()
