# Paired rattle-git revisions

Use the [standard comparison](../README.md#collect-paired-measurements)
for Forge versus the package. For a package change, run the following
on one approved Linux runner with Python 3.12, Git, strace, Bazel and
the pinned Rattle setup. Start at the Fang repository root with both
commits fetched. `FORGE` must point to a local RattleForge checkout
containing `4619a1422b8c93291a7da035fead59bb277fcddf`. Set `BASE_REVISION`
to the pinned value in [compare.py](compare.py).

The extended cold Forge comparison (`--raw` without `--base-revision`)
includes two separate cases against `forge_git::diff`. The `diff` case
calls `Repository::diff_at` and also computes a structured change summary.
The `patch` case calls `Repository::patch_at` for the patch alone. For both
cases the untimed trace checks every patch byte against the same direct
Git output before timing begins. Each case then runs its own alternating
pairs. The harness checks every timed consumer's count or length after
the child exits. The default 12 operations across two formats and two rounds of 100
pairs produce 9,600 raw samples and 96 summary rows.

The package revision comparison keeps the original consumer and uses
`open` plus `diff` on both revisions. Only the extended cold Forge
comparison includes the `patch` case.

```sh
python3 -IB packages/rattle-git/bench/test_bench_report.py
python3 -IB packages/rattle-git/bench/compare.py "$FORGE" \
  --base-revision "$BASE_REVISION" \
  --rounds 2 --samples 100 --raw pairs.csv --raw-json pairs.json \
  > summary.csv 2> build-and-metadata.log
```

The only accepted baseline includes the extended fixture oracle. Both
optimized executables use its consumer, reader and build files, the
same linked Forge module and the same process dependency. The optional
`--process` override applies to both. The package source trees come from
the baseline (`before`) and committed Fang HEAD (`after`) in separate
temporary workspaces. Both executables invoke only the package adapter.
The run rejects changes in the package build files, identical source trees
or identical executable digests.

Both images first run the pinned reader's 11 fixture checks for SHA-1 and SHA-256,
including the untimed Git execution counts. The timed subset covers
`log-pages`, `diff`, `edit`, `ff`, `merge` and the `tree` control. Each pair
uses the same fixture, with a fresh copy for each write. Starting order
alternates by pair and round. The consumer prints one integer to an
anonymous memory file during timing. The harness checks that integer
after exit and independently verifies resulting refs, parents and trees
for writes. Only successful runs with both formats complete are usable.

The defaults yield 4,800 raw samples and 48 summary rows. The CSV
`implementation` column identifies the revision arm. The `base` and `tip`
columns identify fixture commits. Keep the stderr metadata or optional
schema-2 JSON with the CSVs for the exact revision and executable digests.
Without `--base-revision`, the original Forge/package comparison still
writes schema-1 JSON. Compare paired elapsed times by format, operation
and round within this run. Timing includes process startup and repository
open with potentially warm filesystem caches. A faster synthetic operation
alone does not establish a service speedup.

## Reviewed snapshots and edits

The [review driver](review.py) uses the same pinned Forge source, optimized
two-adapter image, process assumptions and Linux measurement helpers as
the cold comparison. Start with an unused path for the raw CSV.

```sh
timeout 30m python3 -IB packages/rattle-git/bench/review.py "$FORGE" \
  --samples 100 --raw review-pairs.csv > review-summary.csv 2> review-build.log
```

Pass `--process /path/to/checkout` for either supported local process pin.
Each SHA-1 and SHA-256 fixture has the same two immutable tips for both
arms. Pairs alternate order. The default 100 pairs per operation and
format give 1,600 timed invocations. Each starts a new process. Every
repository open and object check is timed. Fixture copies, independent
result checks and cleanup run outside timing.

| Case | Forge | Package | Independent check |
| --- | --- | --- | --- |
| `tag` | `tag_revision` | `tag_snapshot` | Full raw tag ID and peeled commit |
| `files` | `explore` files | `open_reviewed` then `Reviewed::files` | Exact NUL-delimited recursive listing |
| `edit` | `prepare_edit` then `publish` | `open_reviewed`, `Reviewed::prepare_edit` then `publish_edit` | Parent, new bytes, exact file list, unchanged source and identical resulting tree |
| `stale` | `EditError::Conflict` | `WriteError::Stale` | Same existing but incorrect expected commit, every ref unchanged |

Edits use a single LF text payload in a private copy. Forge performs its
browser-specific text checks. The package accepts binary input and checks
the reviewed commit type. Both paths use the same author label and
message. Git timestamps can differ. The harness compares trees and parents.

For `files`, `edit` and `stale` the package opens and verifies the commit
and tree in one command. Forge's file listing and early stale rejection
do not perform these extra object checks. The measured outputs match,
but the APIs have different validation and serialization costs. Each
`tag` call observes the live tag, including the direct-ref check on the
package side.

Pass `--reuse` to append `tag-x8`, `files-x8` and `stale-x8`. Both sides
repeat the complete operation eight times in a single process. The package
opens once per batch. For files and stale preconditions it verifies the
immutable commit and tree once. Every repetition reads the listing or
checks the actual named ref again. The synthetic stale case only exercises
failed preconditions and never publishes. Both arms emit all eight results,
which the harness compares byte for byte with the repeated oracle. No
setup is moved outside timing. The batch is the unit of measurement for
these rows, including `cpu_ms_op`, Git counts and elapsed p99. Divide CPU
and counts by eight for per-call averages. The batch p99 describes the
whole sequence.

Before any timing, separate `strace` runs count successful Git executions
and check complete outputs for every case and arm. Each timed result is
also checked. The raw CSV includes pair, position, Git count, elapsed and
CPU milliseconds and peak RSS in KiB. CPU is user plus system time reported
by Linux `wait4` for the consumer and its waited children. RSS is the
largest individual peak, without summing concurrent residents. Summary
rows show mean CPU, median elapsed time, nearest-rank p99 and maximum peak
RSS. With short smoke runs the p99 can simply be the maximum. Use only a
completed run and retain its build log with the raw and summary CSV files.

## Repeated reads in one process

Run [warm.py](warm.py) separately on the same hosted Ubuntu 24.04 setup.
Use a committed Fang checkout with the baseline revision in its history,
the same `FORGE` directory and the pinned setup-rattle environment above.
The [reader](warm.rt) uses the baseline consumer and build files, the
current committed package sources and rattle-process `84a64e1`. All three
paths share one optimized executable.

```sh
export USE_BAZEL_VERSION=9.3.1
python3 -IB packages/rattle-git/bench/test_warm.py
timeout 30m python3 -IB packages/rattle-git/bench/warm.py "$FORGE" \
  --raw warm.csv --raw-json warm.json > warm-summary.csv
```

One process per object format performs all three rounds on the same small
SHA-1 or SHA-256 repository as the extended cold comparison. Each round
includes 100 triples for each of five operations. The order of operations
rotates by round. Each operation uses all six adapter orders 50 times
across the three rounds.

| Arm | Work inside each interval |
| --- | --- |
| `forge` | Call the stateless RattleForge adapter |
| `open` | Open a package repository and read through it |
| `reuse` | Read through one package repository opened before warmup |

Each arm reads the root tree, the two-commit history with a limit of ten,
four branches, the one-MiB zero blob and a complete patch between the same
two commits. Each arm first runs every operation once outside the sample
set. After every read the consumer checks all returned rows or bytes
against the fixture records, zero bytes or direct Git patch. The package
also verifies commit IDs and computes a structured change summary for
`diff`. Use the `open` and `reuse` arms to isolate the repeated opening cost.

The timer measures wall time from dispatch through the read returning.
Process startup, fixture checks, result destruction and sample output are
outside the interval. Each read still starts Git children. The filesystem
cache can stay warm. Reuse assumes a stable trusted repository path and
configuration for the lifetime of the handle.

The raw CSV contains 9,000 observations in execution order with zero-based
round, triple and position and elapsed nanoseconds. The JSON includes those
observations, revisions, oracle and executable digests, and one opening
duration per format in `open_once_ns`. Treat that single duration as setup
information. The 90 summary rows report median, nearest-rank p99 and
population standard deviation in milliseconds for each format, operation,
round and arm. Each p99 is the second slowest of 100 observations and can
vary with runner noise. Compare arms within this run. The separate cold
comparison includes consumer startup and exit.
