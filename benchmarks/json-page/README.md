# Measure JSON page serialization

For [#672](https://github.com/hvckfy/Rattle-Fang/issues/672), start with [fresh pages on Debian](BORROWED.md) for encoding borrowed fields with the public array writer. The [earlier hosted results](../optional/json.md) and [experiment with prepared strings](QUOTED.md) use different inputs. These fixtures isolate output construction and exclude the database, HTTP, input parsing and authentication.

The comparison uses public Fang output APIs from the checked-out revision with [pinned source blobs](run.py), the existing [sync timing helper](../sync/measure.py), and the idea of the [Fang-Atuin fixed-schema output writer](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/packages/atuin-record-codec/src/lib.rt#L257-L355). It does not import Atuin or change its code. All fields are synthetic; the label in the key-shaped field is not a real key. The representative writer fixes field order and nesting, freshly classifies each actual string, uses bulk append for printable unescaped ASCII, and delegates other strings to the public bounded Fang quote function. It never trusts a caller-supplied classification or exposes arbitrary raw JSON. It uses signed stack decimal formatting rather than Atuin's application-specific nonnegative decimal loop, and does not perform UUID encoding, application field admission, or request validation.

## Fixed workloads

- Zero, one and 100 records; zero is the same empty-array control for both profiles and is timed once per arm and repetition.
- Two nested objects per record, seven string fields (including an empty string), and two signed integers. Index values vary across zero, one, minus one and both i64 extremes. A 750-byte payload per row has a distinct two-digit ASCII prefix. The plain profile uses printable text; the escaped profile contains quotes, backslash, C0 controls, DEL in the tag and valid UTF-8 Unicode. Payload byte lengths before escaping are equal. No external input.
- Same 1 MiB complete encoded document ceiling in every arm. This is a codec bound, not a memory quota. Independent Python code-point quoting models Fang's canonical C0 escaping and checks the value using the standard JSON decoder; every arm must emit byte-identical complete output before timing. Exact-limit success, one-byte-short rejection (including escaped expansion), empty array, invalid UTF-8, NUL escaping, signed extremes and incomplete single-buffer output are checked separately without timed invalid cases.

| Arm | Operation |
| --- | --- |
| `nested` | Compose a JsonArray and nested JsonWriter containers with explicit limits. |
| `buffer` | One fresh JsonBuffer, capacity hint `2 + 1024 * rows` bytes clamped by the same limit. |
| `fixed` | One fresh private fixed-layout page writer with the same capacity hint. |

The nested public constructors do not combine an explicit larger limit with a capacity hint; the measured arm uses the actual explicit-limit API and its normal growth. A fresh page is encoded and compared byte-for-byte on every timed operation. This check and result disposal are included in measured cost equally across page arms. It is not a pure inner-loop timing or maximum service throughput claim.

There are 6 balanced orders of the three primary arms in each of 5 distinct cells (90 measured samples). Interleaved same-binary JsonBuffer A/A controls use four alternating pairs in each cell (40 additional samples). Separate growth panels pair each single-buffer arm's ordinary hint with initial capacity 2 in the four nonempty cells (64 samples). The separate component panels use 4 repeats of classification and public standalone quoting in each of the four nonempty profiles, plus signed decimal formatting at 1 and 100 rows (40 samples). These diagnostics measure their own checked operations; their times are not additive or exclusive attribution of page CPU. Classification makes one pass over actual bytes for printable ASCII and also checks UTF-8 for nonplain text. The fixed path calls the public quote helper for nonplain text, which performs its own validation/allocation. No optimization of these paths is assumed.

All **234** samples use 16 warmups and exactly 512 timed operations in fresh processes. Workloads, arms and counts cannot be selected through the wrapper. The standalone component operations use the same synthetic field values and validate their results; they do not produce pages and must not be ranked against page throughput. The capacity-hint panels measure growth effects, not a count of allocations. Warm retained-buffer reuse is a separate follow-up; this initial comparison keeps fresh output ownership and does not change JsonBuffer::reuse.

## Retained observations

- Raw nanoseconds for all 512 operations, nearest-rank P50/P55/P95/P99, completion operations/s, child process CPU nanoseconds and CPU/document (or CPU/component operation), and peak process RSS in KiB come from the existing non-HTTP timing protocol. Parent envelope and common inherited affinity are recorded; the wrapper refuses unresolved, inconsistent, incomplete, or physically implausible accounting. The elapsed interval reconstructed from the helper's rate is labeled as such. Process CPU includes measured-loop validation and timing, not just serializer instructions. Peak RSS includes setup, warmup and latency/reference storage.
- The independent untimed output check retains encoded length, SHA-256 and final returned vector capacity (bytes) for each arm/cell. Capacity is not allocator traffic, physical memory ownership, or a global memory limit.
- Measure [allocation counts and bytes](ALLOCATIONS.md) separately from the timing profile. The diagnostic binary uses distinct markers and proof settings. Missing allocation evidence is not zero.
- The manifest binds the fixed source markers for the two current public writer files and the existing timing helper, harness source hashes, actual executable SHA-256, Linux kernel/architecture and common observed affinity. These marker checks are not complete source-tree or proof admission; the hosted job must independently bind the actual reviewed commit/tree, pinned toolchain and proof-enabled build. The ordinary comparison uses one executable for all arms, not two different checkout builds.
- A failure or source/binary/mask change produces no completion record. Retain partial diagnostics but do not calculate comparative results from them. Require all 234 planned rows, all 25 byte-oracle receipts, the successful completion record, actual process exit zero, and exact independent replay before reporting medians and paired ratios. Compare the three page arms within each workload, show all paired results and their observed range; the A/A controls describe same-arm variation. No invented confidence interval or global framework ranking.

## Fresh borrowed pages

The buffer arm uses `JsonBuffer::write_array` for every page, with the same known row count and capacity hint as the fixed arm. The public builder returns the complete empty array directly for zero rows. The ordinary profile above continues to measure the incremental `array`, `end`, `finish` sequence.

[parity.rt](parity.rt) adapts the [Fang-Atuin record writer](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/packages/atuin-record-codec/src/lib.rt#L257-L355). It keeps the field order, independent validation of four dynamic fields, nonnegative index and timestamp, manual decimal loop, plain flags and fallback quoting. All three arms receive the same preformatted UUIDs and the same synthetic byte slices. The fixed arm uses the current Fang fallback. The buffer arm passes checked borrows to `string_ref`. The nested arm composes `JsonWriter` and `JsonArray` after row validation. The application still owns its schema, field limits, NUL policy, UUID conversion and error mapping.

[parity.py](parity.py) checks 18 complete documents against the independent byte oracle. It measures both payloads at 0, 1 and 100 rows in all six orders of the three writers. Each of the 108 samples includes 16 warmups followed by 512 timed operations. One operation writes 256 empty pages, 16 single-record pages or one 100-record page. Short pages sometimes produced zero elapsed time on the Debian VM. The two shorter workloads use fixed batches to keep timing windows above that resolution. Encoder selection runs before the timed loop. Report CPU and rate per document, but P99 for the entire measured operation. Each document includes validation, encoding, full byte comparison and disposal. No prepared field survives an operation. Database work, UUID formatting, HTTP and transport costs are outside the measurement.

[replay_parity.py](replay_parity.py) checks the source markers, document receipts, order, CPU totals, timing windows, percentiles and completion record. Its CSV reports medians and the six paired CPU ratios against the fixed writer. A CPU ratio below one means less process time per document. Compare each payload and size separately. A median of sample P99 values describes these batches only.

## Hosted verification

The [JSON page workflow](../../.github/workflows/json-page-profile.yml) runs for pull requests affecting the fixture or workflow. It pins Rattle to `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel to 9.3.1 on Ubuntu 24.04. Use the measured checkout on the approved Linux runner with an empty output directory.

```sh
cd benchmarks/json-page
python3 -I -B test_run.py
python3 -I -B test_quoted.py
python3 -I -B test_parity.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:json_page_profile //:json_parity_profile
python3 -I -B parity.py > "$OUT/parity.jsonl"
python3 -I -B replay_parity.py "$OUT/parity.jsonl" > "$OUT/parity.csv"
python3 -I -B run.py > "$OUT/samples.jsonl"
```

The artifact `fang-json-page-<run-id>-<attempt>` records checkout, toolchain, kernel, CPU topology, executable hashes and both raw series with checksums. The workflow verifies the borrowed series and runs [replay.py](replay.py) on the ordinary series. Each series has a separate 30-minute measurement envelope and a 36-minute step limit. Report only completed jobs with matching identities and successful replay. Incomplete artifacts are diagnostic only.

Compare allocator traffic only after both calibrated control modes pass on the measured host. The original measurements predate the optional `JsonQuoted` path. Follow the [indexed request guidance](../../docs/DESIGN.md) to distinguish malformed input from a valid document too large to index. Application migration, semantic validation and error precedence remain the consumer's responsibility.
