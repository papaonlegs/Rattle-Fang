import unittest
import os
import sys
import io
import hashlib
import json
import re
import shutil
import subprocess
import struct
from unittest.mock import MagicMock, Mock, patch
from pathlib import Path
import tempfile

import fang_prof as prof
import elf_layout as elf
import elf_oracle_fixture
import elf_profile_oracle
import prepare_core
import exercise
import exercise_grpc
import exercise_h2
import exercise_ws
import exercise_logical


class ProfileTests(unittest.TestCase):
    def test_wait_vocabulary_appends_stages_without_synthesizing_history(self):
        names = [name.lower() for operations in prepare_core.WAIT_OPERATIONS.values() for name, _ in operations]
        self.assertEqual(tuple(names + ["timer_resume_drop"]), exercise.WAIT_NAMES)
        prior = exercise.CORE_NAMES[:-len(exercise.WAIT_NAMES)]
        header = "\n".join(f"TRACE_STAGE {i} {name}" for i, name in enumerate(prior))
        meta = "\nTRACE_META 1 4 0 0 0 0 0 0"
        self.assertNotIn("timer_read", exercise.parse_timeline(header + meta)["stages"])
        with self.assertRaises(RuntimeError):
            exercise.parse_timeline(header + f"\nTRACE_STAGE {len(prior)} timer_read" + meta)
        for path, operations in prepare_core.WAIT_OPERATIONS.items():
            fixture = "\n".join(anchor for _, anchor in operations)
            wrapped = prepare_core.instrument_wait_operations(fixture, path)
            for name, _ in operations:
                self.assertEqual(wrapped.count("profile_meter::" + name), 1)
            for text in ("", fixture + fixture):
                with self.assertRaises(ValueError):
                    prepare_core.instrument_wait_operations(text, path)

    def test_timer_delay_bounds_require_one_ordered_generation(self):
        def event(stage, start, duration, generation=1):
            return dict(stage=stage, start_ns=start, duration_ns=duration,
                        correlation=dict(slot=7, generation=generation, ordinal=2))

        arm = event("timer_arm", 10, 4)
        read = event("timer_read", 37, 1)
        callback = event("deferred_callback", 40, 4)
        def bounds(*rows):
            return exercise.timer_lateness({"events": rows}, 20)
        result = bounds(read, callback, arm)
        self.assertEqual(result["lower"]["p99_ns"], 6)
        self.assertEqual(result["upper"]["p99_ns"], 10)
        self.assertEqual(bounds(event("timer_arm", 10, 25), read, callback)["lower"]["p50_ns"], 0)
        self.assertIsNone(bounds(arm, event("timer_read", 37, 1, 2), callback)["upper"]["p50_ns"])
        for rows in ((arm, read, callback, callback), (arm, event("timer_read", 12, 1), callback),
                     (arm, event("timer_read", 20, 1), event("deferred_callback", 22, 1))):
            with self.assertRaises(ValueError):
                bounds(*rows)

    def test_generated_meter_proof_import_precedes_definitions(self):
        imports = "from Rattle.core.specs.Lemmas.Auto use auto\n"
        definitions = "\npub ruleset root-default_tactic = (auto)\n"
        addition = "pub from Rattle.core.specs.Lemmas.Auto use auto as profile_meter-accumulator-default_tactic\n"
        self.assertEqual(prepare_core.add_meter_proof_import(imports + definitions),
                         imports + addition + definitions)
        for text in (definitions, imports + imports + definitions):
            with self.assertRaises(ValueError):
                prepare_core.add_meter_proof_import(text)

    def test_logical_counter_anchors_observe_actual_mutation(self):
        self.assertEqual(tuple(name.lower() for name in prepare_core.LOGICAL_NAMES), exercise.LOGICAL_NAMES)
        take, hold, release = [new for _, new in prepare_core.LOGICAL_COUNTERS["src/body_budget.rt"]]
        # Each record follows the one checked helper that changes the numbers, and reads them under the lock.
        self.assertLess(take.index("ledger::hold(&mut *left, held, bytes)"), take.index("LOGICAL_BUDGET_ACQUIRE.record"))
        self.assertLess(take.index("ledger::hold(&mut *left, held, bytes)"), take.index("LOGICAL_BUDGET_REFUSE.record"))
        self.assertLess(take.index("(*left, bytes - *held)"), take.index("ledger::hold("))
        self.assertLess(hold.index("ledger::raise(&mut self.bytes, bytes)"), hold.index("LOGICAL_UNBUDGETED_GROW.record"))
        self.assertLess(release.index("ledger::release(budget.capacity, &mut *left, &mut self.bytes)"),
                        release.index("LOGICAL_BUDGET_RELEASE.record"))
        self.assertLess(release.index("(*left, self.bytes)"), release.index("ledger::release("))
        append = prepare_core.LOGICAL_COUNTERS["src/protocol.rt"][1][1]
        self.assertLess(append.index("wire.extend_from_slice(body)"), append.index("LOGICAL_SERIALIZED_BODY_COPY.record"))
        self.assertLess(append.index("LOGICAL_SERIALIZED_BODY_COPY.record"), append.index("LOGICAL_SERIALIZED_OUTPUT.record"))
        for operation in ("request.body.extend_from_bytes(", "chunks.push("):
            anchor, = [new for old, new in prepare_core.LOGICAL_COUNTERS["src/lib.rt"] if operation in old]
            self.assertLess(anchor.index("let before = request.body.len()"), anchor.index(operation))
            self.assertLess(anchor.index(operation), anchor.index("logical_growth.observe(before, request.body.len())"))

    def test_logical_chunk_growth_across_input_splits(self):
        size = exercise_logical.CHUNK
        counters = {name: {"complete": False} for name in exercise.LOGICAL_NAMES}
        target = {"complete": False, "counters": counters}
        observed = {"probes": 1, "wire_bytes": 100, "response_body_bytes": 16}
        for offsets in ((0, 1024, 2048), (0, 900, 1024, 1924, 2048, 2948), range(size)):
            counters["chunk_growth"] = {"complete": True, "calls": len(offsets), "logical_bytes": size,
                                        "before_bytes_sum": sum(offsets), "after_bytes_sum": sum(offsets) + size}
            checks, _ = exercise_logical.check_observed(observed, target)
            self.assertEqual(checks["validated_complete_counters"], ["chunk_growth"])
        for calls, before, after, total in ((0, 0, 0, 0), (2, 1024, 4024, size), (size + 1, 0, size, size),
                                            (3, 3072, 6071, size), (3, 3072, 6072, size - 1),
                                            (4, 3072, 6072, size), (4, 6072, 9072, size)):
            counters["chunk_growth"] = {"complete": True, "calls": calls, "logical_bytes": total,
                                        "before_bytes_sum": before, "after_bytes_sum": after}
            with self.assertRaises(RuntimeError):
                exercise_logical.check_observed(observed, target)

    def test_budget_records_are_placed_once_and_outside_the_checked_helpers(self):
        source = (Path(__file__).resolve().parents[2] / "src/body_budget.rt").read_text(encoding="utf-8")
        prepared = source
        for old, new in prepare_core.LOGICAL_COUNTERS["src/body_budget.rt"]:
            self.assertEqual(source.count(old), 1)
            prepared = prepare_core.replace_once(prepared, old, new)
        for name, count in (("BUDGET_ACQUIRE", 1), ("BUDGET_REFUSE", 1), ("BUDGET_NOOP", 1), ("BUDGET_RELEASE", 1),
                            ("UNBUDGETED_NOOP", 1), ("UNBUDGETED_GROW", 1), ("UNBUDGETED_DROP", 1)):
            self.assertEqual(prepared.count(f"LOGICAL_{name}.record("), count)
        # Each helper is still called exactly where it was.
        for call in ("ledger::hold(", "ledger::raise(", "ledger::step(", "ledger::release("):
            self.assertEqual(source.count(call), prepared.count(call))
        # The former bodies are refused, and so is a body that has a record already.
        former = "        if bytes > *left { return false; }\n        *left -= bytes;\n        true"
        with self.assertRaises(ValueError):
            prepare_core.replace_once(source, former, former)
        with self.assertRaises(ValueError):
            prepare_core.replace_once(prepared + prepared, prepare_core.LOGICAL_COUNTERS["src/body_budget.rt"][0][0], "")
        # No clock or counter goes into the checked module.
        self.assertFalse(any(path.startswith("src/body_budget/") for path in
                             prepare_core.INJECTIONS.keys() | prepare_core.LOGICAL_COUNTERS.keys()))

    def test_logical_target_checks_complete_rows_even_with_other_loss(self):
        counters = {name: {"complete": False} for name in exercise.LOGICAL_NAMES}
        counters["budget_release"] = {"complete": True, "calls": 6, "logical_bytes": 1}
        target = {"complete": False, "counters": counters}
        observed = {"probes": 1, "wire_bytes": 100, "response_body_bytes": 16}
        with self.assertRaisesRegex(RuntimeError, "unexpected complete logical operation: budget_release"):
            exercise_logical.check_observed(observed, target)
        counters["budget_release"]["logical_bytes"] = exercise_logical.TOTAL
        checks, reconciliation = exercise_logical.check_observed(observed, target)
        self.assertEqual(checks["validated_complete_counters"], ["budget_release"])
        self.assertEqual(len(checks["skipped_incomplete_counters"]), len(exercise.LOGICAL_NAMES) - 1)
        self.assertEqual(reconciliation["status"], "unavailable")

    def test_logical_target_retains_prior_incomplete_attempt_on_fatal_failure(self):
        partial = {"logical": {"complete": False}, "reconciliation": {"status": "unavailable"}}
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "output"
            with patch.object(exercise_logical, "target_once", side_effect=[partial, RuntimeError("private diagnostic")]) as run:
                with self.assertRaises(RuntimeError):
                    exercise_logical.collect_targets(Path("fixture"), {}, output, "revision", "toolchain")
            self.assertEqual(run.call_count, 2)
            raw = (output / "logical-budget.json").read_text()
            report = json.loads(raw)
            self.assertEqual(report["status"], "fatal")
            self.assertEqual(report["attempts"], [partial])
            self.assertEqual(report["failed_attempt"]["attempt"], 2)
            self.assertNotIn("private diagnostic", raw)

    def test_logical_counter_schema_loss_and_bounds(self):
        rows = ["LOGICAL_COUNTER budget_acquire 2 5 3 2 0 0"] + [
            f"LOGICAL_COUNTER {name} 0 0 0 0 0 0" for name in exercise.LOGICAL_NAMES[1:]]
        result = exercise.parse_logical("\n".join(rows))
        self.assertTrue(result["complete"])
        self.assertEqual(result["counters"]["budget_acquire"]["logical_bytes"], 2)
        self.assertIsNone(exercise.parse_logical("READY 1234"))
        for bad in (rows[:-1], rows + [rows[0]], ["LOGICAL_COUNTER invalid 0 0 0 0 0 0"] + rows,
                    ["LOGICAL_COUNTER budget_acquire 0 0 1 0 0 0"] + rows[1:],
                    ["LOGICAL_COUNTER budget_acquire 1 0 0 -1 0 0"] + rows[1:],
                    ["LOGICAL_COUNTER budget_acquire 1 0 0 0 0 2"] + rows[1:],
                    ["LOGICAL_COUNTER budget_acquire 2 3 5 2 0 0"] + rows[1:]):
            with self.assertRaises(RuntimeError):
                exercise.parse_logical("\n".join(bad))
        for replacement in ("LOGICAL_COUNTER budget_acquire 2 5 3 2 1 0",
                            "LOGICAL_COUNTER budget_acquire 2 5 3 2 0 1"):
            partial = exercise.parse_logical("\n".join([replacement] + rows[1:]))
            self.assertFalse(partial["complete"])
            self.assertFalse(partial["counters"]["budget_acquire"]["complete"])
            self.assertTrue(partial["counters"]["budget_release"]["complete"])

    def test_stat_comm_parentheses(self):
        values = ["R"] + ["0"] * 21
        values[11:13] = ["12", "34"]
        values[17] = "7"
        values[19] = "1234"
        self.assertEqual(prof.stat_fields("44 (name ) with spaces) " + " ".join(values)),
                         {"state": "R", "user_ticks": 12, "system_ticks": 34, "threads": 7, "start_ticks": 1234})

    def test_memory_fields_do_not_invent_pss(self):
        result = prof.numeric_fields("Rss: 8 kB\nPss: 3 kB\n", prof.ROLLUP, True)
        self.assertEqual(result["Rss"]["value"], 8192)
        self.assertEqual(result["Pss"]["value"], 3072)
        self.assertEqual(result["Pss_Anon"]["status"], "unavailable")

    def test_mapping_summary_discards_names_addresses(self):
        result = prof.mapping_summary("1000-2000 rw-p 0 00:00 0 [heap]\n"
                                      "3000-5000 r--p 0 08:02 42 /private/file\n"
                                      "6000-7000 rw-s 0 00:00 12 /dev/shm/name\n")
        self.assertEqual(result["anonymous"], {"count": 1, "virtual_bytes": 4096})
        self.assertEqual(result["file_or_device"]["virtual_bytes"], 8192)
        self.assertEqual(result["shared_memory"]["count"], 1)
        self.assertNotIn("/private", str(result))
        self.assertNotIn("3000", str(result))

    def test_churn_and_counter_decrease(self):
        left = ({("1", 10): (5, 6), ("2", 15): (7, 8)}, 0)
        right = ({("1", 10): (6, 9), ("2", 16): (99, 99)}, 0)
        result = prof.switch_delta(left, right)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["value"]["involuntary"], 3)
        self.assertEqual(result["value"]["new_observed_threads"], 1)
        self.assertEqual(prof.switch_delta(left, ({("1", 10): (4, 9)}, 0))["status"], "unavailable")

    def test_cpu_uses_ticks_and_wall_seconds(self):
        left = {"user_ticks": 7, "system_ticks": 8, "monotonic_ns": 10}
        right = {"user_ticks": 107, "system_ticks": 58, "monotonic_ns": 1_000_000_010}
        value = prof.cpu_delta(left, right, 100)["value"]
        self.assertEqual(value["user_seconds"], 1)
        self.assertEqual(value["cpu_percent_of_one_core"], 150)

    def test_perf_counters_and_symbols(self):
        data = prof.parse_stat("12.34;ms;task-clock;1000;100.00\n<not supported>;;instructions;0;0\n")
        self.assertEqual(data["task-clock"]["value"]["count"], 12.34)
        self.assertEqual(data["instructions"]["status"], "unavailable")
        self.assertEqual(prof.parse_symbols("50.00%;[.] work\n10.00%;/private/path\n"),
                         [{"symbol": "[.] work", "sample_percent": 50.0},
                          {"symbol": "[unresolved]", "sample_percent": 10.0}])

    def test_perf_stat_report_requires_measured_counters(self):
        empty = prof.stat_report("<not supported>;;instructions;0;0\n")
        self.assertEqual(empty["status"], "unavailable")
        self.assertIsNone(empty["value"])
        partial = prof.stat_report("12.34;ms;task-clock;1000;100.00\n")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(partial["value"]["task-clock"]["value"]["count"], 12.34)

    def test_identity_validation_rejects_dead_or_unreadable_process(self):
        values = ["Z"] + ["0"] * 21
        values[19] = "1234"
        with patch("fang_prof.bounded_text", return_value="42 (gone) " + " ".join(values)):
            self.assertFalse(prof.identity_matches(42, 1234))
        values[0] = "S"
        with patch("fang_prof.bounded_text", return_value="42 (alive) " + " ".join(values)):
            self.assertTrue(prof.identity_matches(42, 1234))
            self.assertFalse(prof.identity_matches(42, 4321))
        with patch("fang_prof.bounded_text", side_effect=OSError):
            self.assertFalse(prof.identity_matches(42, 1234))

    def test_perf_refuses_reused_pid_before_attach(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=False), \
                patch("fang_prof.subprocess.Popen") as popen:
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            result = perf.finish()
            popen.assert_not_called()
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_discards_data_after_pid_reuse(self):
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", side_effect=[True, False]), \
                patch("fang_prof.subprocess.Popen", return_value=process), \
                patch("fang_prof.stat_report") as parse:
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            perf.output.write_text("12.34;ms;task-clock;1000;100.00\n")
            result = perf.finish()
            parse.assert_not_called()
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_discards_even_if_intermediate_identity_was_lost(self):
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", return_value=process):
            perf = prof.Perf("flat", 42, 0.1, Path(temporary), 100)
            result = perf.finish(identity_lost=True)
            self.assertEqual(result["reason"], prof.PERF_IDENTITY)
            self.assertIsNone(result["value"])

    def test_perf_subprocess_limit_errors_fall_back(self):
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", side_effect=subprocess.SubprocessError("preexec")):
            perf = prof.Perf("stat", 42, 0.1, Path(temporary), 100)
            self.assertEqual(perf.finish()["status"], "unavailable")
        process = Mock(wait=Mock(return_value=0))
        with tempfile.TemporaryDirectory() as temporary, \
                patch("fang_prof.shutil.which", return_value="/usr/bin/perf"), \
                patch("fang_prof.identity_matches", return_value=True), \
                patch("fang_prof.subprocess.Popen", return_value=process), \
                patch("fang_prof.subprocess.run", side_effect=subprocess.SubprocessError("preexec")):
            perf = prof.Perf("flat", 42, 0.1, Path(temporary), 100)
            self.assertEqual(perf.finish()["status"], "unavailable")

    def test_anchor_rejects_missing_or_ambiguous_source(self):
        self.assertEqual(prepare_core.replace_once("one anchor two", "anchor", "span"), "one span two")
        for text in ("unrelated", "anchor anchor"):
            with self.assertRaises(ValueError):
                prepare_core.replace_once(text, "anchor", "span")

    def test_every_anchor_matches_the_current_sources(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as temporary:
            core = Path(temporary) / "core"
            for name in ("src", "proofs", "tools/fang-prof", "tests/consumer",
                         "packages/fang-https-openssl", "packages/fang-grpc/server"):
                shutil.copytree(root / name, core / name, symlinks=True)
            shutil.copy(root / "BUILD.bazel", core)
            # An anchor that is missing or occurs twice raises here, before any build.
            prepare_core.transform(core)
            library = (core / "src/lib.rt").read_text()
            meters = re.findall(r"static ([A-Z0-9_]+): Meter = ", (core / "src/profile_meter.rt").read_text())
        # Each stage has one meter, even with spans at several places.
        self.assertEqual(sorted(name.lower() for name in meters), sorted(exercise.CORE_NAMES))
        # A whole response goes through one of these two functions, never through both.
        senders = {}
        for name in ("send_response", "write_response"):
            start = library.index(f"\nfn {name}")
            senders[name] = library[start:library.index("\n}\n", start)]
        for name, body in senders.items():
            self.assertEqual(body.count("&crate::profile_meter::SOCKET_WRITE, "), 1, name)
            self.assertEqual([other for other in senders if other + "(" in body.split("{", 1)[1]], [], name)
        self.assertEqual(library.count("&crate::profile_meter::SOCKET_WRITE, "), len(senders))

    def test_head_buffer_span_is_outside_the_head_loop(self):
        anchors = [anchor for anchor, stage, _ in prepare_core.INJECTIONS["src/lib.rt"] if stage == "HEAD_BUFFER"]
        self.assertEqual(anchors, [prepare_core.HEAD_LOOP])
        # The copy differs from the source by one line, and that line stands before the loop.
        span = ("        let _profile = crate::profile_meter::span(&crate::profile_meter::HEAD_BUFFER, "
                "input.end - input.next);\n")
        self.assertEqual(prepare_core.SPECIAL["HEAD_BUFFER"], span + prepare_core.HEAD_LOOP)
        self.assertEqual([line.strip() for line in prepare_core.HEAD_LOOP.split("\n")], [
            "while input.next < input.end {",
            "input.next += head.run(&input.bytes[input.next..input.end]);",
            "if input.next == input.end { break; }",
            "let byte = input.bytes[input.next];",
            "input.next += 1;",
            "match head.push(byte) {",
        ])

    def test_head_loop_is_instrumented_once_and_the_scanner_never(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "src/lib.rt").read_text()
        reader = source[source.index("fn read_head<"):source.index("fn read_body<")]
        # The exact loop stands once in the source, in `read_head`, with its one run and one push.
        self.assertEqual(source.count(prepare_core.HEAD_LOOP), 1)
        self.assertEqual(reader.count(prepare_core.HEAD_LOOP), 1)
        self.assertEqual((reader.count("head.run("), reader.count("head.push(")), (1, 1))
        prepared = prepare_core.replace_once(source, prepare_core.HEAD_LOOP, prepare_core.SPECIAL["HEAD_BUFFER"])
        self.assertEqual(prepared.count("profile_meter::HEAD_BUFFER"), 1)
        self.assertEqual(len(prepared.splitlines()), len(source.splitlines()) + 1)
        self.assertLess(prepared.index("profile_meter::HEAD_BUFFER"), prepared.index("head.run("))
        # A loop of another shape is refused, not left without its span: the former byte-only loop, and a
        # second copy of the present one.
        former = prepare_core.HEAD_LOOP.replace(
            "            input.next += head.run(&input.bytes[input.next..input.end]);\n"
            "            if input.next == input.end { break; }\n", "")
        self.assertNotEqual(former, prepare_core.HEAD_LOOP)
        for text in (source.replace(prepare_core.HEAD_LOOP, former), source + prepare_core.HEAD_LOOP):
            with self.assertRaises(ValueError):
                prepare_core.replace_once(text, prepare_core.HEAD_LOOP, prepare_core.SPECIAL["HEAD_BUFFER"])
        # No span goes into the checked scanner or any other module below `src/protocol/`.
        targets = set(prepare_core.INJECTIONS) | set(prepare_core.LOGICAL_COUNTERS)
        self.assertEqual([path for path in targets if path.startswith("src/protocol/")], [])

    def test_body_socket_span_wraps_read_once(self):
        replacement = prepare_core.SPECIAL["SOCKET_BODY_READ"]
        self.assertLess(replacement.index("profile_meter::span"), replacement.index("stream.read"))
        self.assertEqual(replacement.count("stream.read"), 1)

    def test_tail_handoffs_end_old_request_context(self):
        for target, replacement in prepare_core.TAIL_HANDOFFS.items():
            self.assertLess(replacement.index("drop(_profile)"), replacement.index("drop(_context)"))
            self.assertLess(replacement.index("drop(_context)"), replacement.index(target))
            if "upgrade" in target:
                self.assertLess(replacement.index("enter(0, None, 0)"), replacement.index(target))

    def test_websocket_lifetime_uses_separate_owner(self):
        start = next(replacement for original, replacement in prepare_core.WS_POOL.items()
                     if "let buffered = input.bytes" in original)
        self.assertLess(start.index("enter_ws"), start.index("WS_SESSION"))
        release = next(replacement for original, replacement in prepare_core.WS_POOL.items()
                       if "let upgraded =" in original)
        self.assertLess(release.index("profile_lifetime.take()"), release.index("WS_RELEASE"))
        self.assertEqual(len(prepare_core.WS_POOL_STAGES) + len(prepare_core.WS_SESSION_STAGES)
                         + len(prepare_core.INJECTIONS["src/websocket.rt"]), len(exercise.WS_NAMES))

    def test_trace_config_and_supported_readiness_anchors(self):
        for rate, capacity in ((0, 1), (1, 0), (65537, 1), (1, 65537)):
            with self.assertRaises(ValueError):
                prepare_core.trace_config(rate, capacity)
        prepare_core.trace_config(1, 65536)
        old = "fn next(&self, timeout_ms: u32) -> io::Result<Option<u64>> {"
        new = "fn next(&self, timeout_ms: u32) -> io::Result<Option<(u32, u64)>> {"
        for primary in (old, new):
            for anchor in (old, new):
                self.assertEqual(prepare_core.readiness_anchor(anchor, primary), anchor)
        for text in ("missing", old + new, old + old):
            with self.assertRaises(ValueError):
                prepare_core.readiness_anchor(text, old)

    def test_grpc_domain_and_exact_pre_grpc_vocabulary(self):
        def header(names):
            return "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(names))
        meta = "\nTRACE_META 1 4 1 0 0 0 0 0\n"
        def trace(stage, stream, domain, names=exercise.CORE_NAMES):
            index = names.index(stage)
            return exercise.parse_timeline(header(names) + meta + f"TRACE_EVENT {index} 2 9 {stream} 0 8 0 0 {domain}")
        call = trace("grpc_handler", 3, 7)["events"][0]["correlation"]
        h2 = trace("h2_terminal_trailer_written", 3, 4)["events"][0]["correlation"]
        self.assertEqual(call, {"slot": 2, "generation": 9, "stream_id": 3, "kind": "grpc_call"})
        self.assertEqual(h2, {"slot": 2, "generation": 9, "stream_id": 3, "kind": "http2_stream"})
        for stage, stream, domain in (("grpc_handler", 0, 7), ("grpc_handler", 3, 4),
                                      ("h2_terminal_trailer_written", 3, 7), ("handler", 3, 7),
                                      ("grpc_handler", 0x80000000, 7), ("grpc_handler", 3, 1)):
            with self.assertRaises(RuntimeError):
                trace(stage, stream, domain)
        # Exact pre-gRPC #408 vocabulary, including H2 and TLS but no new
        # terminal cursor marker or RPC stages.
        prior_tls = ("tls_reserve", "tls_reserve_refused", "tls_permit_hold", "tls_accept_wait", "tls_accept_call",
                     "tls_accept_poll", "tls_accept_sleep", "tls_connection", "tls_context_new", "tls_context_dispose",
                     "tls_reload", "tls_context_lock", "tls_session_create", "tls_handshake_call", "tls_handshake_ok",
                     "tls_handshake_error", "tls_read_call", "tls_read_eof", "tls_read_error", "tls_write_call",
                     "tls_write_error", "tls_shutdown_call", "tls_shutdown_ok", "tls_shutdown_error", "tls_close_ffi",
                     "tls_socket_drop", "tls_outcome_served", "tls_outcome_rejected", "tls_outcome_exchange_failed",
                     "tls_outcome_cancelled", "tls_exchange", "tls_idle_read", "tls_body_copy")
        prior = tuple(name for name in exercise.CORE_NAMES if name in exercise.PRE_TLS_VOCABULARY) + prior_tls
        self.assertEqual(set(prior), exercise.PRE_GRPC_VOCABULARY)
        previous = trace("h2_worker_run", 3, 4, names=prior)
        self.assertNotIn("grpc_dispatch", previous["stages"])
        self.assertNotIn("h2_terminal_trailer_written", previous["stages"])
        self.assertIn("tls_connection", previous["stages"])

    def test_grpc_bridge_and_terminal_cursor_boundary(self):
        self.assertEqual(set(name.lower() for _, name in prepare_core.GRPC_STAGES), exercise.GRPC_NAMES)
        boundary = next(replacement for original, replacement in prepare_core.GRPC_SERVER.items()
                        if "request.http2_context()" in original)
        self.assertLess(boundary.index("request.http2_context()"), boundary.index("profile_grpc_enter"))
        self.assertLess(boundary.index("profile_grpc_enter"), boundary.index("GrpcPhase::Dispatch"))
        terminal = next(replacement for original, replacement in prepare_core.H2_SESSION.items()
                        if "reply.trailer_pos" in original and "H2_TERMINAL_TRAILER_WRITTEN" in replacement)
        self.assertLess(terminal.index("reply.trailer_pos += length"), terminal.index("H2_TERMINAL_TRAILER_WRITTEN"))
        self.assertIn("if trailing && last && terminal", terminal)

    def test_tls_domains_and_exact_prior_h2_vocabulary(self):
        def header(names):
            return "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(names))
        meta = "\nTRACE_META 1 4 1 0 0 0 0 0\n"
        def trace(stage, ordinal, domain, slot=0, names=exercise.CORE_NAMES):
            index = names.index(stage)
            return exercise.parse_timeline(header(names) + meta + f"TRACE_EVENT {index} {slot} 9 {ordinal} 0 8 0 0 {domain}")
        conn = trace("tls_connection", 0, 5)["events"][0]["correlation"]
        self.assertEqual(conn, {"slot": 0, "generation": 9, "ordinal": 0, "kind": "tls_connection"})
        request = trace("tls_exchange", 3, 6)["events"][0]["correlation"]
        self.assertEqual(request, {"slot": 0, "generation": 9, "ordinal": 3, "kind": "tls_request"})
        self.assertEqual(trace("handler", 3, 6)["events"][0]["correlation"], request)
        prior_h2 = ("h2_connection", "h2_owner_read", "h2_owner_write", "h2_owner_submit", "h2_owner_tick",
                    "h2_owner_arm", "h2_owner_error", "h2_input_copy", "h2_preface", "h2_frame_length",
                    "h2_frame_receive", "h2_frame_decode", "h2_hpack_push", "h2_hpack_encode", "h2_body_copy",
                    "h2_ready", "h2_work_take", "h2_queue_wait", "h2_worker_run", "h2_completion", "h2_header_output",
                    "h2_data_output", "h2_trailer_output", "h2_zero_allowance", "h2_wire_encode", "h2_write_progress",
                    "h2_receive_credit", "h2_window_update", "h2_credit_written", "h2_stream_reset", "h2_stream_discard",
                    "h2_stream_finished", "h2_drain", "h2_connection_fail")
        prior = exercise.LEGACY_CORE_NAMES + prior_h2
        self.assertEqual(set(prior), exercise.PRE_TLS_VOCABULARY)
        previous = trace("h2_worker_run", 3, 4, slot=2, names=prior)
        self.assertEqual(previous["events"][0]["correlation"]["kind"], "http2_stream")
        self.assertNotIn("tls_connection", previous["stages"])
        self.assertIn("h2_queue_outcomes", previous)
        for stage, ordinal, domain, slot in (("tls_exchange", 0, 5, 0), ("tls_connection", 1, 6, 0),
                                             ("tls_accept_wait", 0, 5, 0), ("tls_exchange", 101, 6, 0),
                                             ("tls_exchange", 1, 6, 2), ("handler", 0, 5, 0),
                                             ("tls_exchange", 3, 1, 0), ("h2_worker_run", 3, 6, 0)):
            with self.assertRaises(RuntimeError):
                trace(stage, ordinal, domain, slot)
        with self.assertRaises(RuntimeError):
            trace("handler", 3, 6, names=prior)

    def test_tls_bridge_stages_and_request_boundary(self):
        self.assertEqual(set(name.lower() for _, name in prepare_core.TLS_STAGES), exercise.TLS_NAMES)
        boundary = next(replacement for original, replacement in prepare_core.TLS_CORE.items() if "let start" in original)
        self.assertLess(boundary.index("enter_tls_request"), boundary.index("TlsPhase::Exchange"))
        self.assertLess(boundary.index("TlsPhase::Exchange"), boundary.index("read_head"))
        root = Path(__file__).resolve().parents[2]
        source = (root / "packages/fang-https-openssl/src/lib.rt").read_text()
        provider = prepare_core.instrument_tls_provider(source)
        accepted = provider[provider.index("self.accept_connection(stop)?"):]
        self.assertLess(accepted.index("return Ok(profile_outcome(Outcome::Cancelled))"),
                        accepted.index("profile_tls_enter"))
        self.assertLess(accepted.index("profile_tls_enter"), accepted.index("TlsPhase::Connection"))
        self.assertLess(accepted.index("TlsPhase::Connection"), accepted.index("Instant::try_now"))
        for replacement in prepare_core.TLS_PROVIDER.values():
            if "TlsPhase::ContextNew" in replacement or "TlsPhase::Reload" in replacement:
                self.assertNotIn("chain.len()", replacement)
                self.assertNotIn("key.len()", replacement)

    def test_tls_poll_covers_both_listener_waits(self):
        root = Path(__file__).resolve().parents[2]
        source = (root / "packages/fang-https-openssl/src/lib.rt").read_text()
        provider = prepare_core.instrument_tls_provider(source)
        span = "profile_tls_span(TlsPhase::AcceptPoll, 0);"
        self.assertEqual(provider.count(span), 2)
        self.assertIn(span + "\n    let answer = linux::poll(&mut entry, 1, wait_ms);", provider)
        self.assertIn(span + "\n                        signal.wait(&self.listener)?", provider)
        wait = "                    hinted = signal.wait(&self.listener)?;"
        for invalid in (source.replace(wait, ""), source + wait):
            with self.assertRaisesRegex(ValueError, "instrumentation anchor must match once"):
                prepare_core.instrument_tls_provider(invalid)

    def test_http2_explicit_domains_and_queue_dispositions(self):
        header = "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(exercise.CORE_NAMES))
        def trace(stage, stream, domain, completion=0, generation=9):
            index = exercise.CORE_NAMES.index(stage)
            return exercise.parse_timeline(header + f"\nTRACE_META 1 4 1 0 0 0 0 0\nTRACE_EVENT {index} 2 {generation} {stream} 0 8 0 {completion} {domain}")
        conn = trace("h2_connection", 0, 3)["events"][0]["correlation"]
        self.assertEqual(conn, {"slot": 2, "generation": 9, "stream_id": 0, "kind": "http2_connection"})
        sid = trace("h2_worker_run", 3, 4)["events"][0]["correlation"]
        self.assertEqual(sid, {"slot": 2, "generation": 9, "stream_id": 3, "kind": "http2_stream"})
        self.assertEqual(trace("h2_queue_wait", 3, 4, 1)["h2_queue_outcomes"]["dequeued"]["count"], 1)
        self.assertEqual(trace("h2_queue_wait", 3, 4, 2)["h2_queue_outcomes"]["terminal"]["count"], 1)
        self.assertEqual(trace("exchange", 3, 1)["events"][0]["correlation"]["ordinal"], 3)
        for stage, stream, domain in (("h2_worker_run", 3, 1), ("exchange", 3, 4),
                                      ("h2_queue_wait", 0, 3), ("h2_connection", 3, 4),
                                      ("h2_frame_receive", 0x80000000, 4), ("ws_session", 0, 3)):
            with self.assertRaises(RuntimeError):
                trace(stage, stream, domain)
        with self.assertRaises(RuntimeError):
            trace("h2_connection", 0, 3, generation=0)

    def test_http2_queue_scope_stays_with_work_owner(self):
        publication = next(replacement for original, replacement in prepare_core.H2_SERVER.items()
                           if "queue.waiting.push_back(work)" in original)
        self.assertLess(publication.index("Completion::Terminal"), publication.index("profile_wait = Some"))
        self.assertLess(publication.index("profile_wait = Some"), publication.index("queue.waiting.push_back(work)"))
        dequeue = next(replacement for original, replacement in prepare_core.H2_SERVER.items()
                       if "queue.waiting.pop_front()" in original)
        self.assertLess(dequeue.index("queue.waiting.pop_front()"), dequeue.index("Completion::Resumed"))
        self.assertEqual(len(prepare_core.H2_SERVER_STAGES) + len(prepare_core.H2_SESSION_STAGES)
                         + len(prepare_core.INJECTIONS["src/http2_state.rt"])
                         + len(prepare_core.INJECTIONS["src/hpack.rt"]), len(exercise.H2_NAMES))

    def test_hpack_push_scope_is_only_the_call_and_keeps_stage_order(self):
        stages = prepare_core.INJECTIONS["src/hpack.rt"]
        self.assertEqual([stage for _, stage, _ in stages], ["H2_HPACK_PUSH", "H2_HPACK_ENCODE"])
        self.assertNotIn("H2_HPACK_PUSH", prepare_core.H2_SESSION_STAGES)
        anchor, stage, size = stages[0]
        self.assertEqual((anchor, stage, size), (prepare_core.HPACK_PUSH_CALL, "H2_HPACK_PUSH", "fragment.len()"))
        tail = (".map_err(|error| Fatal(if matches!(error, hpack::Error::Limit) "
                "{ ENHANCE } else { COMPRESSION }))?;")
        self.assertEqual(anchor, "        let result = self.hpack.push(fragment, end)" + tail)
        replacement = prepare_core.H2_SESSION[anchor]
        expected = ("        let result = {\n"
                    "            let _profile = crate::profile_meter::span(&crate::profile_meter::H2_HPACK_PUSH, fragment.len());\n"
                    "            self.hpack.push(fragment, end)\n"
                    "        }" + tail)
        self.assertEqual(replacement, expected)
        self.assertEqual(replacement.count("self.hpack.push(fragment, end)"), 1)
        self.assertEqual(prepare_core.number_spans(replacement).count(
            "crate::profile_meter::ID_H2_HPACK_PUSH, fragment.len()"), 1)
        self.assertEqual(prepare_core.replace_once(anchor, anchor, replacement), replacement)
        for text in ("missing", anchor + "\n" + anchor):
            with self.assertRaises(ValueError):
                prepare_core.replace_once(text, anchor, replacement)

    def test_matched_websocket_zero_retained_session_pairs(self):
        stages = {name: {"calls": 0} for name in exercise.CORE_NAMES}
        for name in ("ws_session", "ws_release", "ws_upgrade_write", "ws_turn", "ws_decoder_feed",
                     "ws_payload_copy", "ws_enqueue", "ws_encode_copy", "ws_flush", "ws_frame_dispatch", "ws_close_frame"):
            stages[name]["calls"] = 1
        stages["ws_callback"]["calls"] = exercise_ws.MESSAGES_PER_SESSION + 2
        trace = {"metadata": {"recorded": 1, "counter_overflow": 0, "generation_exhausted": 0},
                 "events": [{"correlation": None, "stage": "readiness"}]}
        result = exercise_ws.validate_session_trace(trace, stages, sessions=1, target=False)
        self.assertEqual(result["retained_pair_status"], "no_retained_pair")
        self.assertEqual(result["callback_inside_lifetime_pairs"], 0)
        self.assertEqual(result["retained_session_identities"], 0)

    def test_legacy_actual_websocket_vocabulary_and_mixed_rejection(self):
        # The generated stage order from the #405 archived source, rather than
        # a synthetic dictionary containing H2 names absent from that artifact.
        prior = ("socket_fill", "head_buffer", "body_read", "socket_body_read", "socket_write",
                 "route_lookup", "dispatch", "pre_middleware", "post_middleware", "context_pre", "handler",
                 "serialize", "readiness", "socket_receive", "epoll_ctl_add", "epoll_ctl_mod", "epoll_ctl_del",
                 "socket_peek", "socket_send", "accept_call", "worker_wait", "watch_join", "watch_leave",
                 "admission", "slot_claim", "park", "release", "finish", "suspend", "deferred_buffer_copy",
                 "deferred_buffer_restore", "resume", "exchange", "deferred_wait",
                 "ws_session", "ws_upgrade_write", "ws_turn", "ws_release", "ws_decoder_feed", "ws_flush",
                 "ws_frame_dispatch", "ws_abort", "ws_enqueue", "ws_callback", "ws_payload_copy",
                 "ws_queue_reject", "ws_queue_copy", "ws_encode_copy", "ws_backpressure_tail",
                 "ws_close_frame", "ws_send_would_block", "deferred_callback", "body_reservation")
        self.assertEqual(set(prior), set(exercise.LEGACY_CORE_NAMES))
        def header(names):
            return "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(names))
        old = f"TRACE_EVENT {prior.index('ws_session')} 2 9 0 0 8 0 0"
        meta = "\nTRACE_META 1 4 1 0 0 0 0 0\n"
        result = exercise.parse_timeline(header(prior) + meta + old)
        self.assertEqual(result["events"][0]["correlation"]["kind"], "websocket_session")
        self.assertNotIn("h2_queue_wait", result["stages"])
        self.assertNotIn("h2_queue_outcomes", result)
        older = tuple(name for name in prior if not name.startswith("ws_"))
        old_request = f"TRACE_EVENT {older.index('exchange')} 2 9 1 0 8 0 0"
        self.assertEqual(exercise.parse_timeline(header(older) + meta + old_request)["events"][0]["correlation"]["ordinal"], 1)
        for malformed in (header(prior) + meta + old + " 2",
                          header(exercise.CORE_NAMES) + meta + f"TRACE_EVENT {exercise.CORE_NAMES.index('exchange')} 2 9 1 0 8 0 0",
                          header(prior) + "\nTRACE_META 1 4 2 0 0 0 0 0\n" + old + "\n" + old + " 2",
                          header(prior[:-1]) + meta + old):
            with self.assertRaises(RuntimeError):
                exercise.parse_timeline(malformed)

    def test_numbered_stage_identifiers_include_protocol_digit(self):
        for name in ("H2_OWNER_ERROR", "WS_TURN", "DEFERRED_WAIT"):
            original = f"crate::profile_meter::span(&crate::profile_meter::{name}, 0)"
            numbered = prepare_core.number_spans(original)
            self.assertEqual(numbered, f"crate::profile_meter::span(&crate::profile_meter::{name}, crate::profile_meter::ID_{name}, 0)")

    def test_websocket_correlation_is_session_only(self):
        header = "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(exercise.LEGACY_CORE_NAMES))
        def trace(stage, ordinal):
            index = exercise.LEGACY_CORE_NAMES.index(stage)
            return exercise.parse_timeline(header + f"\nTRACE_META 1 4 1 0 0 0 0 0\nTRACE_EVENT {index} 2 9 {ordinal} 0 8 0 0")
        session = trace("ws_session", 0)["events"][0]["correlation"]
        self.assertEqual(session, {"slot": 2, "generation": 9, "ordinal": 0, "kind": "websocket_session"})
        self.assertEqual(trace("socket_send", 0)["events"][0]["correlation"], session)
        self.assertEqual(trace("exchange", 1)["events"][0]["correlation"], {"slot": 2, "generation": 9, "ordinal": 1})
        for stage, ordinal in (("exchange", 0), ("deferred_wait", 0), ("ws_callback", 1)):
            with self.assertRaises(RuntimeError):
                trace(stage, ordinal)

    def test_timeline_bounds_correlation_and_distribution(self):
        header = "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(exercise.LEGACY_CORE_NAMES))
        handler = exercise.LEGACY_CORE_NAMES.index("handler")
        exchange = exercise.LEGACY_CORE_NAMES.index("exchange")
        body = f"TRACE_META 16 4 3 2 1 4 0 0\nTRACE_EVENT {handler} 0 21 1 10 5 0 0\n" \
               f"TRACE_EVENT {exchange} 0 21 1 5 20 0 0\nTRACE_EVENT {handler} 0 22 1 11 7 0 0"
        trace = exercise.parse_timeline(header + "\n" + body)
        self.assertEqual(trace["metadata"]["selected_outcomes"], 10)
        self.assertEqual(trace["stages"]["handler"]["p50_ns"], 5)
        self.assertEqual(trace["stages"]["handler"]["p999_ns"], 7)
        self.assertEqual(trace["stages"]["handler"]["total_ns"], 12)
        self.assertIsNone(trace["stages"]["resume"]["p99_ns"])
        self.assertNotEqual(trace["events"][0]["correlation"], trace["events"][2]["correlation"])
        exercise.validate_fixture_correlation(trace)
        for malformed in (body.replace("16 4 3", "16 2 3"),
                          body.replace("16 4 3", "16 4 4"),
                          body.replace("0 21 1", "0 0 1"),
                          body.replace("10 5", "10 -5"),
                          body + "\n" + body.splitlines()[-1]):
            with self.assertRaises(RuntimeError):
                exercise.parse_timeline(header + "\n" + malformed)

    def test_schedstat_and_cpu_identity(self):
        self.assertEqual(prof.schedstat_fields("12 34 56\n"), (12, 34, 56))
        for malformed in ("1 2", "1 2 -3", "1 2 3 4", "1 2 18446744073709551616"):
            with self.assertRaises(ValueError):
                prof.schedstat_fields(malformed)
        left = ({("1", 10): (5, 6, 10, 4, (100, 20, 1)),
                 ("2", 7): (3, 5, 9, 2, (30, 2, 1))}, 0)
        right = ({("1", 10): (6, 9, 20, 6, (300, 55, 3)),
                  ("2", 8): (5, 9, 50, 20, (500, 60, 9))}, 0)
        delta = prof.thread_cpu_delta(left, right, 100, True)
        self.assertEqual(delta["status"], "partial")
        result = delta["value"]
        self.assertEqual(result["observed_surviving_threads"], 1)
        self.assertEqual(result["user_seconds"], 0.1)
        self.assertEqual(result["system_seconds"], 0.02)
        self.assertEqual(result["scheduler"]["value"]["runnable_wait_ns"], 35)
        self.assertEqual(result["scheduler"]["status"], "partial")
        self.assertNotIn("tid", result["threads"][0])
        self.assertIsNone(prof.thread_cpu_delta(left, right, 100, False)["value"]["scheduler"]["value"])
        decreasing = ({("1", 10): (6, 9, 9, 6, (300, 55, 3))}, 0)
        self.assertEqual(prof.thread_cpu_delta(left, decreasing, 100, True)["status"], "unavailable")

    def test_schedstats_control_unavailable_is_not_zero_wait(self):
        with tempfile.TemporaryDirectory() as temporary:
            proc = Path(temporary)
            self.assertEqual(prof.schedstats_state(proc)["status"], "unavailable")
            setting = proc / "sys/kernel/sched_schedstats"
            setting.parent.mkdir(parents=True)
            setting.write_text("0\n")
            self.assertIs(prof.schedstats_state(proc)["value"], False)
            setting.write_text("1\n")
            self.assertIs(prof.schedstats_state(proc)["value"], True)

    def test_perf_syscall_counter_vocabulary(self):
        parsed = prof.stat_report("12;;syscalls:sys_enter_epoll_ctl;1000;100.00\n", prof.SYSCALL_EVENTS)
        self.assertEqual(parsed["status"], "partial")
        self.assertEqual(parsed["value"]["syscalls:sys_enter_epoll_ctl"]["value"]["count"], 12)
        self.assertIsNone(parsed["value"]["raw_syscalls:sys_enter"]["value"])

    def test_fixture_readiness_leaves_following_output_for_communicate(self):
        for text, line, port in ((True, b"1\n", 1), (False, b"65535\r\n", 65535)):
            script = ("import os, time; os.write(1, b'READ'); time.sleep(0.02); "
                      f"os.write(1, b'Y ' + {line!r} + b'STAGE next\\n'); os.read(0, 1)")
            process = subprocess.Popen([sys.executable, "-I", "-c", script], text=text,
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            try:
                self.assertEqual(exercise.read_ready_port(process), port)
                self.assertTrue(os.get_blocking(process.stdout.fileno()))
                output, _ = process.communicate(timeout=5)
                self.assertEqual(output, "STAGE next\n" if text else b"STAGE next\n")
                self.assertEqual(process.returncode, 0)
            finally:
                exercise.close_fixture(process)

    def test_fixture_readiness_refuses_invalid_or_unfinished_first_records(self):
        for data in (b"", b"READY 42", b"READY 42\r", b"\nREADY 42\n", b"WAIT 42\n", b"READY 0\n",
                     b"READY 65536\n", b"READY +1\n", b"READY 1_2\n", b"READY 3 extra\n",
                     b"READY \xff\n", b"READY 1\r\r\n", b"READY " + b"9" * 100 + b"\nREADY 1\n"):
            read, write = os.pipe()
            with self.subTest(data=data), os.fdopen(read, "rb") as stream:
                with os.fdopen(write, "wb") as writer:
                    writer.write(data)
                with self.assertRaises(RuntimeError):
                    exercise.read_ready_port(Mock(stdout=stream, poll=Mock(return_value=None)))

    def test_fixture_readiness_rechecks_deadline_and_process_before_acceptance(self):
        for failure in ("timed out", "exited"):
            read, write = os.pipe()
            with os.fdopen(read, "rb") as stream, os.fdopen(write, "wb", buffering=0) as writer:
                writer.write(b"READY 80\n")
                process = Mock(stdout=stream, poll=Mock(return_value=None))
                read_byte = os.read
                with patch.object(exercise, "time") as clock:
                    clock.monotonic.return_value = 0

                    def delayed_read(fd, size):
                        data = read_byte(fd, size)
                        if data == b"\n":
                            if failure == "timed out":
                                clock.monotonic.return_value = 10
                            else:
                                process.poll.return_value = 0
                        return data

                    with patch.object(exercise.os, "read", delayed_read), self.assertRaisesRegex(RuntimeError, failure):
                        exercise.read_ready_port(process)

    def test_unterminated_fixture_startup_is_bounded_and_never_measured(self):
        script = "import os, time; os.write(1, b'READY 42'); time.sleep(3)"
        process = subprocess.Popen([sys.executable, "-I", "-c", script],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        read_port = exercise.read_ready_port
        try:
            with (tempfile.TemporaryDirectory() as temporary,
                  patch.object(subprocess, "Popen", return_value=process),
                  patch.object(exercise, "read_ready_port", lambda child: read_port(child, timeout=0.2)),
                  patch.object(exercise, "verify_server_affinity") as affinity,
                  patch.object(exercise, "load") as load):
                with self.assertRaisesRegex(RuntimeError, "timed out"):
                    exercise.run_one("fixture", "wait", False, None, Path(temporary) / "attempt",
                                     "shared", {"server": os.sched_getaffinity(0)}, False)
                affinity.assert_not_called()
                load.assert_not_called()
                self.assertIsNotNone(process.returncode)
                self.assertTrue(process.stdin.closed and process.stdout.closed)
        finally:
            exercise.close_fixture(process)

    def test_shared_and_split_cpu_selection(self):
        masks = exercise.placements({9, 2, 4, 7, 11}, "both")
        self.assertEqual(masks["shared"], {"server": [2, 4, 7, 9], "client": [2, 4, 7, 9]})
        self.assertEqual(masks["split"], {"server": [2, 4], "client": [7, 9]})
        with self.assertRaises(ValueError):
            exercise.placements({1, 2, 3}, "split")

    def test_paired_statistics_not_ratio_of_unpaired_medians(self):
        baseline = [{"repetition": n, "v": v} for n, v in enumerate([10, 20, 100])]
        candidate = [{"repetition": n, "v": v} for n, v in enumerate([20, 10, 100])]
        with patch("exercise.metrics", side_effect=lambda row: {"rps": row["v"], "pss_bytes": None}):
            result = exercise.paired_changes(baseline, candidate)
        self.assertEqual(result["rps"], {"pairs": 3, "median_percent": 0.0, "min_percent": -50.0, "max_percent": 100.0})
        self.assertIsNone(result["pss_bytes"]["median_percent"])
        with self.assertRaises(ValueError):
            exercise.paired_changes(baseline, candidate[:-1])

    def test_mod_anchors_require_expected_legacy_and_lasting_counts(self):
        old = "MOD"
        new = "SPAN"
        lasting = "fn arm_lasting(&self, fd: RawFd, token: u64) -> io::Result<()> {"
        self.assertEqual(prepare_core.replace_mod_calls("MOD MOD", old, new), "SPAN SPAN")
        self.assertEqual(prepare_core.replace_mod_calls(lasting + " MOD MOD MOD", old, new),
                         lasting + " SPAN SPAN SPAN")
        for sample in ("MOD", "MOD MOD MOD", lasting + " MOD MOD"):
            with self.assertRaises(ValueError):
                prepare_core.replace_mod_calls(sample, old, new)

    def test_deferred_publication_and_disposal_scope_anchors(self):
        publish = next(new for old, new in prepare_core.DEFERRED_LIFECYCLE.items() if "slot.parked" in old)
        self.assertLess(publish.index("arm_cancel"), publish.index("DEFERRED_WAIT"))
        self.assertLess(publish.index("Completion::Terminal"), publish.index("slot.parked"))
        self.assertLess(publish.index("slot.parked"), publish.index("note_deferred_publication"))
        resume = next(new for old, new in prepare_core.DEFERRED_LIFECYCLE.items() if "if !refunded" in old)
        self.assertLess(resume.index("if !refunded"), resume.index("Completion::Resumed"))
        self.assertLess(resume.index("Completion::Resumed"), resume.index("drop(wait)"))
        for original, replacement in prepare_core.DEFERRED_LIFECYCLE.items():
            self.assertEqual(prepare_core.replace_once(original, original, replacement), replacement)
            with self.assertRaises(ValueError):
                prepare_core.replace_once(original + original, original, replacement)
        terminal = next(new for old, new in prepare_core.DEFERRED_LIFECYCLE.items() if "remove_wait" in old)
        self.assertLess(terminal.index("profile_wait.take()"), terminal.index("remove_wait"))
        for replacement in prepare_core.DEFERRED_CALLBACKS.values():
            self.assertEqual(replacement.count("DEFERRED_CALLBACK"), 1)

    def test_completion_owner_layout_keeps_exact_legacy_wait_and_dispatch_anchors(self):
        old = prepare_core.DEFERRED_LAYOUT_OLD + "\n" + prepare_core.DEFERRED_RELEASE_OLD
        new = prepare_core.DEFERRED_LAYOUT_NEW + "\n" + prepare_core.DEFERRED_RELEASE_NEW
        self.assertEqual(prepare_core.deferred_layout(old), prepare_core.DEFERRED_LIFECYCLE)
        variants = prepare_core.deferred_layout(new)
        self.assertEqual(len(variants), len(prepare_core.DEFERRED_LIFECYCLE))
        publish = variants[prepare_core.DEFERRED_PUBLISH_OLD]
        self.assertLess(publish.index("Pending::Legacy"), publish.index("DEFERRED_WAIT"))
        self.assertLess(publish.index("Completion::Terminal"), publish.index("slot.parked"))
        self.assertLess(publish.index("slot.parked"), publish.index("note_deferred_publication"))
        release = variants[prepare_core.DEFERRED_RELEASE_NEW]
        self.assertLess(release.index("profile_wait.take()"), release.index("remove_wait"))
        for bad in (old + new, new + prepare_core.DEFERRED_RELEASE_OLD,
                    old + prepare_core.DEFERRED_RELEASE_NEW,
                    prepare_core.DEFERRED_LAYOUT_NEW + "\n",
                    new + prepare_core.DEFERRED_LAYOUT_NEW):
            with self.assertRaises(ValueError):
                prepare_core.deferred_layout(bad)
        anchor, = [anchor for anchor, stage, _ in prepare_core.INJECTIONS["src/routing.rt"] if stage == "DISPATCH"]
        adapter = "match self.dispatch_mode(request, body, response_limit, None)? {"
        current = anchor + "\n" + adapter + "\n" + prepare_core.DISPATCH_MODE
        self.assertEqual(prepare_core.dispatch_anchor(anchor, anchor), anchor)
        self.assertEqual(prepare_core.dispatch_anchor(current, anchor), prepare_core.DISPATCH_MODE)
        for bad in (current + prepare_core.DISPATCH_MODE, current + anchor,
                    anchor + prepare_core.DISPATCH_MODE, prepare_core.DISPATCH_MODE):
            with self.assertRaises(ValueError):
                prepare_core.dispatch_anchor(bad, anchor)

    def test_deferred_wait_completion_and_pipeline_identity(self):
        header = "\n".join(f"TRACE_STAGE {index} {name}" for index, name in enumerate(exercise.LEGACY_CORE_NAMES))
        def stage(name):
            return exercise.LEGACY_CORE_NAMES.index(name)
        rows = [
            f"TRACE_EVENT {stage('deferred_buffer_copy')} 1 7 1 1 1 64 0",
            f"TRACE_EVENT {stage('deferred_wait')} 1 7 1 3 20 0 1",
            f"TRACE_EVENT {stage('resume')} 1 7 1 22 20 0 0",
            f"TRACE_EVENT {stage('deferred_callback')} 1 7 1 24 3 0 0",
            f"TRACE_EVENT {stage('deferred_buffer_restore')} 1 7 1 30 1 64 0",
            f"TRACE_EVENT {stage('exchange')} 1 7 2 43 2 0 0",
            f"TRACE_EVENT {stage('deferred_wait')} 1 8 1 2 40 0 2",
        ]
        def parse(records):
            return exercise.parse_timeline(header + f"\nTRACE_META 1 16 {len(records)} 0 0 0 0 0\n" + "\n".join(records))
        trace = parse(rows)
        self.assertEqual(trace["deferred_wait_outcomes"]["resumed"]["count"], 1)
        self.assertEqual(trace["deferred_wait_outcomes"]["terminal"]["p99_ns"], 40)
        self.assertEqual(exercise.validate_deferred_correlation(trace, expect_terminal=True, expect_pipeline=True),
                         {"wait_callback_pairs": 1, "nonempty_suffix_next_exchange_pairs": 1})
        for malformed in (rows[1][:-1] + "0", rows[1][:-1] + "3", rows[0][:-1] + "1"):
            with self.assertRaises(RuntimeError):
                parse([malformed])
        for bad in ([row.replace("1 24 3 0 0", "1 22 3 0 0") for row in rows],
                    [row.replace("30 1 64", "30 1 63") for row in rows],
                    [row.replace("2 43 2", "2 41 2") for row in rows],
                    rows + [f"TRACE_EVENT {stage('deferred_callback')} 1 8 1 43 1 0 0"]):
            with self.assertRaises(AssertionError):
                exercise.validate_deferred_correlation(parse(bad), expect_terminal=True, expect_pipeline=True)

    def test_pipelined_response_parser_is_bounded_and_exact(self):
        first = b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-Profile-Fixture: yes\r\n\r\ndefer"
        second = b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\nX-Profile-Fixture: yes\r\n\r\nfast"
        stream = io.BytesIO(first + second)
        exercise.read_fixture_response(stream, b"defer")
        exercise.read_fixture_response(stream, b"fast")
        self.assertEqual(stream.read(), b"")
        for bad in (first.replace(b"Content-Length: 5", b"Content-Length: 6"), first[:-1],
                    first.replace(b"X-Profile-Fixture: yes", b"X-Profile-Fixture: no"),
                    first.replace(b"X-Profile-Fixture: yes", b"X-Profile-Fixture: " + b"x" * 4097)):
            with self.assertRaises(RuntimeError):
                exercise.read_fixture_response(io.BytesIO(bad), b"defer")

    def test_load_clock_stops_before_the_percentile(self):
        class Clock:
            now = 10

            def monotonic(self):
                self.now += 2
                return self.now

            def sort(self, values):
                self.now += 100
                return sorted(values)

        response = Mock(status=200, getheader=Mock(return_value="yes"), read=Mock(return_value=b"wait"))
        connection = Mock(getresponse=Mock(return_value=response))
        streams = {sid: dict(status=b"200", body=b"ok", end=True) for sid in range(1, 16, 2)}
        cases = (
            (exercise, exercise.http.client, dict(HTTPConnection=Mock(return_value=connection)),
             lambda: exercise.load(1, "wait", [0], b"wait"), "requests", "requests_per_second", "p99_ns", 1024),
            (exercise_h2, exercise_h2.wire, dict(connect=MagicMock(), collect=Mock(return_value=streams)),
             lambda: exercise_h2.load(1, [0]), "completed_streams", "streams_per_second_including_connections",
             "batch_p99_ns", 512),
            (exercise_grpc, exercise_grpc.wire, dict(connect=MagicMock(), rpc_send=Mock(), rpc_collect=Mock(), assert_rpc=Mock()),
             lambda: exercise_grpc.load(1, [0]), "completed_rpcs", "rpcs_per_second_including_connections",
             "rpc_status_roundtrip_p99_ns", 512),
            (exercise_ws, exercise_ws, dict(session=MagicMock(), expect_frame=Mock(), close_session=Mock()),
             lambda: exercise_ws.matched_load(1, [0]), "echoed_messages", "messages_per_second_including_sessions",
             "echo_p99_ns", 512),
        )
        for module, target, fakes, load, count, rate, percentile, expected in cases:
            clock = Clock()
            shared = getattr(module, "ex", module)
            with self.subTest(module=module.__name__), patch.multiple(target, **fakes), \
                    patch("time.monotonic", clock.monotonic), patch("os.sched_getaffinity", return_value={0}, create=True), \
                    patch.object(module, "sorted", clock.sort, create=True), \
                    patch.object(shared, "sorted", clock.sort, create=True):
                result = load()
            # One clock step passes between start and stop. A sort inside the window would add 100 seconds.
            self.assertEqual((result[count], result["elapsed_seconds"], result[rate]), (expected, 2, expected / 2))
            self.assertGreaterEqual(result[percentile], 0)
            self.assertGreaterEqual(clock.now, 114)

    def test_percentile_is_the_nearest_rank_of_unsorted_values(self):
        values = [3, 1, 2]
        self.assertEqual((exercise.p99(values), values), (3, [3, 1, 2]))
        self.assertEqual(exercise.p99(list(range(100, 0, -1))), 99)
        self.assertEqual(exercise.p99(list(range(101, 0, -1))), 100)

    def test_collection_bound(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "proc"
            path.write_bytes(b"012345")
            with self.assertRaises(ValueError):
                prof.bounded_text(path, 5)


class ElfLayoutTests(unittest.TestCase):
    @staticmethod
    def fixture(kind=2, base=0x400000, second_load=None, include_symbols=True):
        # Synthetic metadata only: these bytes are never executed.
        data = bytearray(0x700)
        ident = b"\x7fELF\x02\x01\x01" + bytes(9)
        struct.pack_into("<16sHHIQQQIHHHHHH", data, 0, ident, kind, 62, 1, 0,
                         64, 0x500, 0, 64, 56, 1 if second_load is None else 2, 64, 6, 0)
        struct.pack_into("<IIQQQQQQ", data, 64, 1, 5, 0, base, 0, 0x200, 0x240, 0x1000)
        if second_load is not None:
            struct.pack_into("<IIQQQQQQ", data, 120, 1, 5, second_load, base + 0x100, 0,
                             32, 32, 1)
        strings = b"\0first\0opaque/path\0other\0zero\0undef\0not_code\0"
        data[0x280:0x280 + len(strings)] = strings
        symbols = [(0, 0, 0, 0, 0, 0),
                   (1, 0x12, 0, 1, base + 0x100, 16),
                   (7, 0x12, 0, 1, base + 0x100, 16),
                   (19, 0x12, 0, 1, base + 0x108, 16),
                   (25, 0x12, 0, 1, base + 0x110, 0),
                   (30, 0x12, 0, 0, 0, 8),
                   (36, 0x12, 0, 2, base + 0x140, 8)]
        if include_symbols:
            for index, row in enumerate(symbols):
                struct.pack_into("<IBBHQQ", data, 0x300 + index * 24, *row)
        sections = [(0,) * 10,
                    (0, 1, 6, base + 0x100, 0x100, 64, 0, 0, 16, 0),
                    (0, 1, 2, base + 0x140, 0x140, 16, 0, 0, 8, 0),
                    (0, 8, 6, base + 0x200, 0x200, 16, 0, 0, 16, 0),
                    (0, 3, 0, 0, 0x280, len(strings), 0, 0, 1, 0),
                    (0, 2, 0, 0, 0x300, len(symbols) * 24, 4, 1, 8, 24)
                    if include_symbols else (0,) * 10]
        for index, row in enumerate(sections):
            struct.pack_into("<IIQQQQIIQQ", data, 0x500 + index * 64, *row)
        return data

    def test_static_layout_aliases_overlap_and_relative_projection(self):
        image = bytes(self.fixture())
        report = elf.inspect(image)
        pie = elf.inspect(bytes(self.fixture(3, 0)))
        self.assertEqual(report["elf"]["sha256"], hashlib.sha256(image).hexdigest())
        self.assertEqual(report["elf"]["type"], "ET_EXEC")
        self.assertEqual(pie["elf"]["type"], "ET_DYN")
        self.assertEqual(report["executable_sections"], pie["executable_sections"])
        self.assertEqual(report["symbol_range_groups"], pie["symbol_range_groups"])
        self.assertEqual(report["load_segments"][0], {
            "program_index": 0, "permissions": "r-x", "file_offset": 0,
            "image_relative_start": 0, "file_bytes": 512, "memory_bytes": 576,
            "zero_filled_bytes": 64, "alignment_bytes": 4096,
        })
        sections = {row["section_index"]: row for row in report["executable_sections"]}
        self.assertEqual(set(sections), {1, 3})
        self.assertEqual(sections[1]["projection"], "file_backed")
        self.assertEqual(sections[1]["image_relative_start"], 0x100)
        self.assertEqual(sections[3]["projection"], "no_file_bytes")
        self.assertIsNone(sections[3]["file_offset"])
        self.assertEqual(report["symbol_entry_counts"], {
            "non_function": 1, "undefined": 1, "zero_sized": 1, "unsupported_index": 0,
            "outside_admitted_section": 1, "outside_section_range": 0, "admitted": 3,
        })
        one, two = report["symbol_range_groups"]
        self.assertEqual((one["image_relative_start"], one["size_bytes"], one["file_offset"]), (0x100, 16, 0x100))
        self.assertEqual([row["entry_index"] for row in one["entries"]], [1, 2])
        self.assertEqual((two["image_relative_start"], two["size_bytes"]), (0x108, 16))
        self.assertEqual(report["coverage_bytes"], {
            "unique_executable_load_file_offsets": 512,
            "unique_executable_load_file_image": 512,
            "unique_executable_load_memory_image": 576,
            "unique_admitted_executable_sections": 64,
            "multiple_admitted_sections": 0,
            "executable_file_image_outside_admitted_sections": 448,
            "unique_admitted_symbol_ranges": 24,
            "multiple_admitted_symbol_groups": 8,
            "admitted_section_bytes_not_attributed_to_symbols": 40,
        })
        self.assertEqual(report["unavailable"]["resident_pages"], "not observed")
        outputs = json.dumps(report) + elf.summary(report)
        for hidden in ("opaque/path", "\"first\"", "\"other\"", "4194304", "0x400000"):
            self.assertNotIn(hidden, outputs)

    def test_program_flags_and_overlapping_projection_are_not_section_flags(self):
        same = elf.inspect(bytes(self.fixture(second_load=0x100)))
        conflict = elf.inspect(bytes(self.fixture(second_load=0x110)))
        self.assertEqual(same["coverage_bytes"]["unique_executable_load_file_image"], 512)
        self.assertEqual(same["coverage_bytes"]["unique_admitted_symbol_ranges"], 24)
        self.assertEqual(conflict["executable_sections"][0]["projection"], "ambiguous")
        self.assertEqual(conflict["symbol_range_groups"], [])
        no_exec = self.fixture()
        struct.pack_into("<I", no_exec, 68, 4)
        report = elf.inspect(bytes(no_exec))
        self.assertEqual(report["executable_sections"][0]["projection"], "unmapped_or_split")
        self.assertEqual(report["coverage_bytes"]["unique_admitted_executable_sections"], 0)

    def test_exact_table_aliases_and_section_overlap_are_nonadditive(self):
        image = self.fixture()
        struct.pack_into("<H", image, 60, 7)
        image[0x400:0x430] = image[0x300:0x330]
        struct.pack_into("<IIQQQQIIQQ", image, 0x500 + 6 * 64, 0, 11, 0, 0,
                         0x400, 48, 4, 1, 8, 24)
        struct.pack_into("<QQQQ", image, 0x500 + 2 * 64 + 8, 6, 0x400110, 0x110, 16)
        report = elf.inspect(bytes(image))
        self.assertEqual([row["kind"] for row in report["symbol_tables"]], ["static", "dynamic"])
        self.assertEqual(len(report["symbol_range_groups"][0]["entries"]), 3)
        self.assertEqual(report["coverage_bytes"]["unique_admitted_executable_sections"], 64)
        self.assertEqual(report["coverage_bytes"]["multiple_admitted_sections"], 16)
        self.assertEqual(report["coverage_bytes"]["unique_admitted_symbol_ranges"], 24)
        self.assertEqual(report["coverage_bytes"]["multiple_admitted_symbol_groups"], 8)

    def test_absent_tables_and_nonadmitted_symbols_do_not_invent_ranges(self):
        stripped = elf.inspect(bytes(self.fixture(include_symbols=False)))
        self.assertEqual(stripped["symbol_tables"], [])
        self.assertEqual(stripped["coverage_bytes"]["admitted_section_bytes_not_attributed_to_symbols"], 64)
        sectionless = self.fixture()
        struct.pack_into("<Q", sectionless, 40, 0)
        struct.pack_into("<H", sectionless, 60, 0)
        report = elf.inspect(bytes(sectionless))
        self.assertEqual(report["elf"]["section_table"], "absent")
        self.assertEqual(report["executable_sections"], [])
        changed = self.fixture()
        struct.pack_into("<H", changed, 0x300 + 24 + 6, 0xffff)
        struct.pack_into("<Q", changed, 0x300 + 2 * 24 + 8, 0x400140)
        report = elf.inspect(bytes(changed))
        self.assertEqual(report["symbol_entry_counts"]["unsupported_index"], 1)
        self.assertEqual(report["symbol_entry_counts"]["outside_section_range"], 1)
        self.assertEqual(report["symbol_entry_counts"]["admitted"], 1)

    def test_bounded_and_unsupported_metadata_refused(self):
        for offset, fmt, value in ((4, "<B", 1), (7, "<B", 9), (18, "<H", 183), (56, "<H", 0xffff),
                                   (60, "<H", 0), (64 + 32, "<Q", 0x241),
                                   (64 + 48, "<Q", 3), (0x500 + 5 * 64 + 56, "<Q", 16),
                                   (0x300 + 24, "<I", 999)):
            with self.subTest(offset=offset):
                data = self.fixture()
                struct.pack_into(fmt, data, offset, value)
                with self.assertRaises(ValueError):
                    elf.inspect(bytes(data))
        with self.assertRaises(ValueError):
            elf.inspect(bytes(self.fixture()[:0x600]))
        with self.assertRaises(ValueError):
            elf.checked_end((1 << 64) - 1, 1)

    def test_owned_regular_fixture_and_report_privacy(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = root / "owned-sensitive-name"
            payload = bytes(self.fixture())
            path.write_bytes(payload)
            self.assertEqual(elf.read_fixture(path), payload)
            selected = elf.identity(path.stat())
            changed = selected[:-1] + (selected[-1] + 1,)
            with patch.object(elf, "identity", side_effect=[selected, selected, changed, selected]):
                with self.assertRaises(ValueError):
                    elf.read_fixture(path)
            alias = root / "alias"
            alias.symlink_to(path)
            with self.assertRaises(ValueError):
                elf.read_fixture(alias)
            output = root / "report"
            with patch("sys.argv", ["elf_layout.py", "--elf", str(path), "--output", str(output)]):
                self.assertEqual(elf.main(), 0)
            for name in ("elf-layout.json", "elf-layout.md"):
                text = (output / name).read_text()
                self.assertNotIn(str(path), text)
                self.assertNotIn("owned-sensitive-name", text)
                self.assertNotIn("opaque/path", text)
            self.assertEqual(json.loads((output / "elf-layout.json").read_text())["elf"]["sha256"],
                             hashlib.sha256(payload).hexdigest())

    def test_compiled_fixed_elf_readelf_table_oracle(self):
        receipts = []
        for variant in ("EXEC", "DYN"):
            with self.subTest(variant=variant):
                try:
                    with tempfile.TemporaryDirectory() as temporary:
                        receipt = elf_oracle_fixture.check_compiled_fixture(Path(temporary), variant)
                except OSError:
                    raise AssertionError("owned compiled ELF oracle: temporary fixture unavailable") from None
                receipts.append(receipt)
        if len(receipts) == 2:
            print("Owned compiled ELF oracle: " + json.dumps(receipts, sort_keys=True))


class ElfProfileOracleTests(unittest.TestCase):
    PROGRAMS = """\
Elf file type is EXEC (Executable file)
There are 2 program headers, starting at offset 64

Program Headers:
  Type Offset VirtAddr PhysAddr FileSiz MemSiz Flg Align
  LOAD 0x000000 0x0000000000400000 0x0000000000400000 0x000200 0x000240 R E 0x1000
  GNU_STACK 0x000000 0x0000000000000000 0x0000000000000000 0x000000 0x000000 RW 0x10

 Section to Segment mapping:
"""
    SECTIONS = """\
There are 6 section headers, starting at offset 0x500:
Section Headers:
  [Nr] Name Type Address Off Size ES Flg Lk Inf Al
  [ 0] NULL 0000000000000000 000000 000000 00 0 0 0
  [ 1] .text PROGBITS 0000000000400100 000100 000010 00 AX 0 0 16
  [ 2] .data PROGBITS 0000000000400120 000120 000008 00 WA 0 0 8
  [ 3] .symtab SYMTAB 0000000000000000 000300 0000a8 18 4 1 8
  [ 4] .strtab STRTAB 0000000000000000 000400 000040 00 0 0 1
  [ 5] .shstrtab STRTAB 0000000000000000 000440 000040 00 0 0 1
Key to Flags:
"""
    SYMBOLS = """\
Symbol table '.symtab' contains 7 entries:
 Num: Value Size Type Bind Vis Ndx Name
   0: 0000000000000000 0 NOTYPE LOCAL DEFAULT UND
   1: 0000000000400100 8 FUNC GLOBAL DEFAULT 1 synthetic_alpha
   2: 0000000000400100 8 FUNC GLOBAL DEFAULT 1 synthetic_alias
   3: 0000000000400104 8 FUNC GLOBAL DEFAULT 1 synthetic_overlap
   4: 0000000000400110 0 FUNC GLOBAL DEFAULT 1 synthetic_empty
   5: 0000000000000000 0 FUNC GLOBAL DEFAULT UND synthetic_undefined
   6: 0000000000400120 8 OBJECT LOCAL DEFAULT 2 synthetic_data
"""

    @staticmethod
    def report():
        members = [{"table_section_index": 3, "entry_index": i, "code_section_index": 1,
                    "name": "redacted"} for i in (1, 2, 3)]
        return {
            "elf": {"type": "ET_EXEC", "file_bytes": 2048, "section_table": "present"},
            "load_segments": [{"program_index": 0, "permissions": "r-x", "file_offset": 0,
                               "image_relative_start": 0, "file_bytes": 512, "memory_bytes": 576,
                               "zero_filled_bytes": 64, "alignment_bytes": 4096}],
            "executable_sections": [{"section_index": 1, "type": 1, "flags": 6, "size_bytes": 16,
                                     "image_relative_start": 256, "file_offset": 256,
                                     "name": "redacted", "projection": "file_backed"}],
            "symbol_tables": [{"section_index": 3, "kind": "static", "entries": 7}],
            "symbol_entry_counts": {"non_function": 2, "undefined": 1, "zero_sized": 1,
                                    "unsupported_index": 0, "outside_admitted_section": 0,
                                    "outside_section_range": 0, "admitted": 3},
            "symbol_range_groups": [
                {"group": 0, "image_relative_start": 256, "size_bytes": 8, "file_offset": 256,
                 "entries": members[:2]},
                {"group": 1, "image_relative_start": 260, "size_bytes": 8, "file_offset": 260,
                 "entries": members[2:]}],
            "coverage_bytes": {"unique_executable_load_file_offsets": 512,
                               "unique_executable_load_file_image": 512,
                               "unique_executable_load_memory_image": 576,
                               "unique_admitted_executable_sections": 16,
                               "multiple_admitted_sections": 0,
                               "executable_file_image_outside_admitted_sections": 496,
                               "unique_admitted_symbol_ranges": 12,
                               "multiple_admitted_symbol_groups": 4,
                               "admitted_section_bytes_not_attributed_to_symbols": 4}}

    def parsed(self):
        kind, programs = elf_profile_oracle.program_rows(self.PROGRAMS)
        sections = elf_profile_oracle.section_rows(self.SECTIONS)
        symbols = elf_profile_oracle.symbol_rows(self.SYMBOLS, sections)
        return kind, programs, sections, symbols

    def test_selected_table_tuples_and_independent_coverage(self):
        receipt = elf_profile_oracle.selected_projection(self.report(), *self.parsed())
        self.assertEqual((receipt["program_rows"], receipt["section_rows"], receipt["symbol_entries"]),
                         (2, 6, 7))
        self.assertEqual((receipt["symbol_range_groups"], receipt["groups_with_multiple_entries"]), (2, 1))
        self.assertEqual(receipt["coverage_bytes"], self.report()["coverage_bytes"])
        self.assertEqual(elf_profile_oracle.totals([(3, 4), (5, 3), (8, 0), (12, 2)]), (7, 2))
        serialized = json.dumps(receipt)
        # Coverage uses fixed aggregate key names; no individual coordinates.
        for hidden in ("synthetic_", "00400100", "4194560", '"image_relative_start":', '"file_offset":'):
            self.assertNotIn(hidden, serialized)

    def test_program_interpreter_annotation_and_zero_alignment(self):
        # Pure readelf grammar shapes, not captured output from a real image.
        interp = "  INTERP 0x000080 0x0000000000400080 0x0000000000400080 0x000012 0x000012 R 0x1"
        note = "      [Requesting program interpreter: /synthetic/loader]"
        source = self.PROGRAMS.replace("2 program headers", "3 program headers")
        source = source.replace("  LOAD ", interp + "\n" + note + "\n  LOAD ").replace("RW 0x10", "RW 0")
        kind, programs = elf_profile_oracle.program_rows(source)
        self.assertEqual(len(programs), 3)
        self.assertEqual((programs[0][0], programs[1][0], programs[2][-1]), ("INTERP", "LOAD", 0))
        _, _, sections, symbols = self.parsed()
        report = self.report()
        report["load_segments"][0]["program_index"] = 1
        receipt = elf_profile_oracle.selected_projection(report, kind, programs, sections, symbols)
        self.assertEqual((receipt["program_rows"], receipt["load_rows"]), (3, 1))
        self.assertEqual(receipt["coverage_bytes"], report["coverage_bytes"])
        self.assertNotIn("/synthetic/loader", json.dumps(programs))
        self.assertNotIn("/synthetic/loader", json.dumps(receipt))

        invalid = {
            "missing": source.replace(note + "\n", ""),
            "duplicate_note": source.replace(note, note + "\n" + note),
            "orphan_note": self.PROGRAMS.replace("  LOAD ", note + "\n  LOAD "),
            "incorrect_indent": source.replace(note, " " + note),
            "excess_length": source.replace("/synthetic/loader", "/synthetic/loader-long"),
            "unsupported_text": source.replace("/synthetic/loader", "/synthetic/loader "),
            "duplicate_interp": source.replace("3 program headers", "4 program headers").replace(
                interp + "\n" + note, interp + "\n" + note + "\n" + interp + "\n" + note),
            "bare_nonzero_alignment": source.replace("RW 0\n", "RW 2\n"),
            "bare_offset": source.replace("LOAD 0x000000", "LOAD 0"),
        }
        for label, malformed in invalid.items():
            with self.subTest(case=label), self.assertRaises(elf_profile_oracle.Unavailable):
                elf_profile_oracle.program_rows(malformed)

    def test_incomplete_or_unmatched_tables_do_not_establish_a_match(self):
        with self.assertRaises(elf_profile_oracle.Unavailable):
            elf_profile_oracle.program_rows(self.PROGRAMS.replace("2 program headers", "3 program headers"))
        with self.assertRaises(elf_profile_oracle.Unavailable):
            elf_profile_oracle.section_rows(self.SECTIONS.replace("6 section headers", "7 section headers"))
        sections = elf_profile_oracle.section_rows(self.SECTIONS)
        for symbols in (self.SYMBOLS.rsplit("   6:", 1)[0], self.SYMBOLS + self.SYMBOLS,
                        self.SYMBOLS.replace("   3:", "   2:")):
            with self.assertRaises(elf_profile_oracle.Unavailable):
                elf_profile_oracle.symbol_rows(symbols, sections)
        wrong = self.report()
        wrong["coverage_bytes"]["multiple_admitted_symbol_groups"] = 0
        with self.assertRaises(elf_profile_oracle.Mismatch):
            elf_profile_oracle.selected_projection(wrong, *self.parsed())
        wrong = self.report()
        wrong["symbol_range_groups"][0]["entries"][1]["entry_index"] = 3
        with self.assertRaises(elf_profile_oracle.Mismatch):
            elf_profile_oracle.selected_projection(wrong, *self.parsed())

    def test_noncanonical_selection_and_refusal_do_not_expose_input(self):
        with patch.object(exercise.importlib.util, "spec_from_file_location") as loader:
            exercise.write_fixture_elf_oracle(Path("alternate"), Path("unused"), "unused", Path("unused"))
            loader.assert_not_called()
        with patch.object(elf_profile_oracle, "fixture_identity", side_effect=OSError("synthetic private path")):
            refused = elf_profile_oracle.inspect_owned_fixture(Path("unused"), "unused")
        self.assertEqual(refused["status"], "unavailable")
        self.assertNotIn("synthetic private path", json.dumps(refused))

    def test_optional_receipt_write_failure_does_not_change_ordinary_result(self):
        directory = Path(exercise.__file__).resolve().parent
        with (patch.object(Path, "cwd", return_value=directory),
              patch.object(Path, "is_symlink", return_value=True),
              patch.object(Path, "open", side_effect=OSError("synthetic private output")),
              patch("builtins.print") as notice):
            exercise.write_fixture_elf_oracle(Path("bazel-bin/profile_fixture"), Path("unused"),
                                              "unused", Path("unused"))
        notice.assert_called_once_with("Compiled ELF oracle receipt unavailable")


if __name__ == "__main__":
    unittest.main()
