"""Fixtures for strict phase synchronization and resident-page reporting."""
from contextlib import redirect_stdout
import io
import itertools
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import rss_profile as rss


def mapping(start, end, device, inode, rss_kib, anonymous, pss):
    return f"""{start:x}-{end:x} rw-p 00000000 {device} {inode}
Rss: {rss_kib} kB
Pss: {pss} kB
Anonymous: {anonymous} kB
Private_Clean: 0 kB
Private_Dirty: {anonymous} kB
Swap: 0 kB
"""


def snapshot():
    return dict(dict.fromkeys(rss.SNAPSHOT_FIELDS, 4), executable_map_anon_kib=0)


class ProcfsTests(unittest.TestCase):
    def test_smaps_counts_file_mappings_and_cow_separately(self):
        text = (mapping(0x1000, 0x5000, "0a:0b", 123, 16, 4, 10)
                + mapping(0x5000, 0x7000, "00:00", 0, 8, 8, 8)
                + mapping(0x7000, 0x8000, "0a:0b", 456, 4, 0, 2))
        value = rss.parse_smaps(text, (10, 11), 123)
        self.assertEqual(value["smaps_rss_kib"], 28)
        self.assertEqual(value["smaps_anonymous_kib"], 12)
        self.assertEqual(value["smaps_pss_kib"], 20)
        self.assertEqual(value["executable_map_rss_kib"], 16)
        self.assertEqual(value["executable_map_anon_kib"], 4)
        self.assertEqual(value["executable_map_nonanon_kib"], 12)
        self.assertEqual(value["mapping_count"], 3)

    def test_smaps_rejects_missing_duplicate_wrong_unit_and_zero_exe(self):
        original = mapping(0x1000, 0x2000, "0a:0b", 123, 4, 0, 4)
        failures = [
            original.replace("Anonymous: 0 kB\n", ""),
            original.replace("Rss: 4 kB", "Rss: 4 bytes"),
            original + "Rss: 4 kB\n",
            original.replace("Rss: 4 kB", "Rss: 0 kB"),
            original.replace("Anonymous: 0 kB", "Anonymous: 5 kB"),
            original + original,
            "Rss: 9 kB\n" + original,
        ]
        for malformed in failures:
            with self.subTest(malformed=malformed), self.assertRaises(ValueError):
                rss.parse_smaps(malformed, (10, 11), 123)
        with self.assertRaises(ValueError):
            rss.parse_smaps(original, (10, 11), 99)

    def test_status_missing_or_malformed_is_not_zero(self):
        self.assertEqual(rss.kib_fields(["VmRSS: 4 kB", "RssAnon: 0 kB"], ("VmRSS", "RssAnon")),
                         {"VmRSS": 4, "RssAnon": 0})
        for lines in (["VmRSS: 4 kB"], ["VmRSS: 4 kB", "VmRSS: 8 kB", "RssAnon: 0 kB"],
                      ["VmRSS: 4", "RssAnon: 0 kB"]):
            with self.assertRaises(ValueError):
                rss.kib_fields(lines, ("VmRSS", "RssAnon"))

    @unittest.skipUnless(sys.platform == "linux", "requires Linux procfs")
    def test_real_child_stop_snapshot_and_resume(self):
        signal.signal(signal.SIGALRM, rss.timeout)
        signal.alarm(10)
        exe = Path(sys.executable).stat()
        command = [sys.executable, "-u", "-c",
                   "import sys; print('READY'); sys.stdin.buffer.read(1); print('RESUMED')"]
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            rss.marker(proc, b"READY\n")
            rows = rss.stopped_snapshot(proc, (exe.st_dev, exe.st_ino))
            self.assertEqual(set(rows), rss.SNAPSHOT_FIELDS)
            self.assertGreater(rows["executable_map_rss_kib"], 0)
            self.assertGreater(rows["smaps_rss_kib"], 0)
            with self.assertRaises(ValueError):
                rss.stopped_snapshot(proc, (exe.st_dev, exe.st_ino + 1))
            self.assertEqual(proc.communicate(b"G", timeout=5)[0], b"RESUMED\n")
            self.assertEqual(proc.returncode, 0)
        finally:
            signal.alarm(0)
            if proc.poll() is None:
                proc.kill()
                proc.wait()


class ProtocolTests(unittest.TestCase):
    def fixture(self, path, scenario):
        path.write_text(f"""#!{sys.executable}
import sys
scenario = {scenario!r}
count = int(sys.argv[4])
print('STARTUP' if scenario != 'startup' else 'WRONG', flush=True)
sys.stdin.buffer.read(1)
print(f'READY {{count * 16}} 64', flush=True)
sys.stdin.buffer.read(1)
print('DONE 100000' if scenario != 'done' else 'DONE 0', flush=True)
sys.stdin.buffer.read(1)
for _ in range(count):
    print(0 if scenario == 'latency' else 12, flush=True)
print('RELEASED' if scenario != 'released' else 'WRONG', flush=True)
sys.stdin.buffer.read(1)
if scenario == 'missing_trimmed':
    sys.exit(0)
print('TRIMMED' if scenario != 'trimmed' else 'WRONG', flush=True)
sys.stdin.buffer.read(1)
if scenario == 'exit':
    sys.exit(1)
if scenario == 'trailing':
    print('surplus')
""")
        path.chmod(0o755)
        return path

    def test_five_phase_protocol_and_invalid_events(self):
        signal.signal(signal.SIGALRM, rss.timeout)
        with tempfile.TemporaryDirectory() as work:
            for scenario in ("success", "startup", "done", "latency", "released",
                             "trimmed", "missing_trimmed", "exit", "trailing"):
                path = self.fixture(Path(work) / scenario, scenario)
                views = [dict(snapshot(), smaps_rss_kib=20 + i * 4) for i in range(5)]
                with self.subTest(scenario=scenario), patch.object(rss, "stopped_snapshot", side_effect=views) as stop:
                    if scenario == "success":
                        result = rss.sample(path, "json", 1, "fast", 100)
                        self.assertEqual(tuple(result["phases"]), ("startup", "warm", "steady", "released", "trimmed"))
                        self.assertEqual(set(result["phases"]), set(rss.PHASES))
                        self.assertEqual(stop.call_count, 5)
                        self.assertEqual(list(result["phases"].values()), views)
                        self.assertEqual(result["sample_capacity_bytes"], 1600)
                        self.assertEqual(result["p99_ns"], 12)
                        self.assertEqual(len(result["latencies_ns"]), 100)
                    else:
                        with self.assertRaises((ValueError, RuntimeError)):
                            rss.sample(path, "json", 1, "fast", 100)


class MatrixTests(unittest.TestCase):
    def rows(self):
        identities = {}
        for case, sizes in rss.CASES.items():
            for size in sizes:
                for pair, order in enumerate(itertools.permutations(rss.ARMS)):
                    layouts = rss.LAYOUTS if pair % 2 == 0 else tuple(reversed(rss.LAYOUTS))
                    for position, (arm, layout) in enumerate(itertools.product(order, layouts)):
                        identity = ("master" if arm == "master" else "candidate",
                                    "combined" if layout == "combined" else "json" if case == "json" else "postgres")
                        digest = identities.setdefault(identity, f"{len(identities)+1:064x}")
                        yield {"case": case, "size": size, "pair": pair, "mode": arm, "layout": layout,
                               "position": position, "operations": 100, "latencies_ns": [10] * 100, "p99_ns": 10,
                               "elapsed_ns": 1000000000, "cpu_ns": 2000, "ops_per_s": 100., "cpu_ns_per_op": 20.,
                               "binary_sha256": digest, "binary_size_bytes": 1000,
                               "sample_capacity_bytes": 1600, "tracked_workload_capacity_bytes": 64,
                               "phases": {phase: snapshot() for phase in rss.PHASES}}

    def test_complete_matrix_and_invalid_evidence(self):
        rows = list(self.rows())
        self.assertEqual(len(rows), 252)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "samples.jsonl"

            def write(values):
                path.write_text("".join(json.dumps(row) + "\n" for row in values))

            write(rows)
            samples, identities = rss.load_complete(path)
            self.assertEqual(len(samples), 252)
            self.assertEqual(len(identities), 6)
            with redirect_stdout(io.StringIO()) as output:
                rss.report(path)
            self.assertIn("Startup→released anon KiB", output.getvalue())
            self.assertIn("Released→trimmed anon KiB", output.getvalue())
            self.assertIn("Released→trimmed RSS KiB", output.getvalue())
            self.assertIn("combined→isolated", output.getvalue())

            for bad in (rows[:-1], rows + rows[:1], [rows[1], rows[0], *rows[2:]]):
                write(bad)
                with self.assertRaises(ValueError):
                    rss.load_complete(path)
            old_phases = {phase: row for phase, row in rows[0]["phases"].items() if phase != "trimmed"}
            for updates in ({"phases": {"startup": snapshot()}}, {"phases": old_phases}, {"sample_capacity_bytes": 5},
                            {"binary_sha256": "0"*64}, {"p99_ns": 11},
                            {"latencies_ns": [0]*100}, {"position": 4}, {"cpu_ns_per_op": 0}):
                write([dict(rows[0], **updates), *rows[1:]])
                with self.assertRaises(ValueError):
                    rss.load_complete(path)

    def test_matrix_ordering_all_permutations_and_alternating_layouts(self):
        with tempfile.TemporaryDirectory() as work:
            binaries = {}
            for revision, layout in itertools.product(("reference", "candidate"), ("combined", "json", "postgres")):
                path = Path(work) / f"{revision}-{layout}"
                path.write_text("fixture")
                path.chmod(0o755)
                binaries[revision, layout] = path

            with patch.object(rss, "sample", return_value={}):
                values = list(rss.matrix(binaries, 100))

            for case, sizes in rss.CASES.items():
                for size in sizes:
                    for pair, order in enumerate(itertools.permutations(rss.ARMS)):
                        selected = [row for row in values
                                    if (row["case"], row["size"], row["pair"]) == (case, size, pair)]
                        expected_layouts = rss.LAYOUTS if pair % 2 == 0 else tuple(reversed(rss.LAYOUTS))
                        self.assertEqual([(row["mode"], row["layout"]) for row in selected],
                                         list(itertools.product(order, expected_layouts)))
                        self.assertEqual([row["position"] for row in selected], list(range(6)))

    def test_changed_binary_invalidates_matrix(self):
        with tempfile.TemporaryDirectory() as work:
            binaries = {}
            for revision, layout in itertools.product(("reference", "candidate"), ("combined", "json", "postgres")):
                path = Path(work) / f"{revision}-{layout}"
                path.write_text("fixture")
                path.chmod(0o755)
                binaries[revision, layout] = path

            def mutate(path, *_):
                path.write_text("mutated")
                return {}

            with patch.object(rss, "sample", side_effect=mutate), self.assertRaises(ValueError):
                list(rss.matrix(binaries, 100))

    def test_diagnostic_api_workloads_mirror_original_functions(self):
        root = Path(__file__).resolve().parent

        def functions(path):
            source = path.read_text()
            starts = list(re.finditer(r"^pub fn (\w+)\(", source, re.M))
            return {match[1]: source[match.start():starts[i+1].start() if i+1 < len(starts)
                                    else len(source)].strip()
                    for i, match in enumerate(starts)}

        for mode in ("legacy", "optimized"):
            original = functions(root / f"{mode}.rt")
            diagnostic = {}
            for path in (f"json_{mode}.rt", f"postgres_{mode}.rt", f"rss_{mode}_http.rt"):
                diagnostic.update(functions(root / path))
            self.assertEqual(original, diagnostic)


if __name__ == "__main__":
    unittest.main()
