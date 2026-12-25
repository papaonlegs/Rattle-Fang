"""The counts of an instrumented copy of the server under open connections. A diagnostic beside the ordinary samples: its timings rank nothing."""
import json, sys
from pathlib import Path
sys.path.insert(0, "benchmarks")
import h2_paced as p

cases = {case.lanes: case for *_, case in p.persistent() if case.name != "warm"}
plan = [(0, "split", "counting", p.Case("warm", 32, 100))] + [
    (rep, placement, "counting", cases[lanes]) for rep in (1, 2) for lanes in ((4, 16) if rep == 1 else (16, 4)) for placement in (("shared", "split") if rep == 1 else ("split", "shared"))]
out = Path("out/counts")
p.run(plan, {"counting": Path("h2_server_counting").resolve()}, out, p.h.provenance(Path("provenance").read_text()))
STAGES = ("socket_receive", "epoll_ctl_mod", "h2_owner_read", "h2_owner_write", "h2_owner_submit", "h2_owner_tick", "h2_owner_arm", "h2_owner_error", "h2_completion", "h2_worker_run",
          "h2_connection", "h2_connection_fail", "h2_close_setup", "h2_close_evict", "h2_close_discard", "h2_close_event", "h2_close_poll", "h2_close_rearm")
lines = ["| Connections | Placement | Repetition | " + " | ".join(STAGES) + " |", "| --- " * (3 + len(STAGES)) + "|"]
for row in map(json.loads, (out / "samples.jsonl").read_text().splitlines()):
    found = {}
    for line in (out / f"{row['sequence']}.profile").read_text().splitlines():
        if line.startswith("CORE_STAGE "):
            _, stage, count, selected, measured, missing, *_ = line.split()
            assert stage not in found and missing == "0" and selected == measured == str((int(count) + 15) // 16), line
            found[stage] = int(count)
    if row["repetition"]:
        assert not row["errors"] and found["h2_worker_run"] == len(row["streams"])
        lines.append(f"| {row['case']['lanes']} | {row['placement']} | {row['repetition']} | " + " | ".join(str(found[stage]) for stage in STAGES) + " |")
(out / "counts.md").write_text("\n".join(lines) + "\n")
print("\n".join(lines))
