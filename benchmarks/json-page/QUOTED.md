# Paired JsonQuoted page measurements

The [#672](https://github.com/hvckfy/Rattle-Fang/issues/672) profile compares
three ways to write the same synthetic pages. It requires the candidate Fang
checkout that exports `JsonQuoted` and `JsonBuffer::quoted`. The separate
`json_quoted_profile` executable uses the ordinary profile's fixture, baseline
encoder and checked timing loop. A Bazel action renames only the ordinary
entry point in a generated source and appends [quoted.rt](quoted.rt).

| Arm | Work for each timed document |
| --- | --- |
| `buffer` | Call the original `buffer` function with a normal capacity hint. |
| `reuse` | Copy seven previously validated and escaped values per row into a fresh buffer. |
| `prepare` | Create the seven owned quotes per row, copy them into a fresh buffer and drop the prepared page. |

Each row receives its own prepared values even for repeated text. Keys,
integer formatting and structural writes remain in every measured operation.
All three arms use a 1 MiB complete-document limit and the same initial
capacity hint of `2 + 1024 * rows` bytes. Each result must match the complete
nested writer's bytes. Independent Python receipts verify the same bytes
including control escapes, UTF-8 and signed extremes. The startup verifier
also checks the exact encoded size, the one-byte-short rejection and
malformed UTF-8. Prepared values built against the larger limit must obey
the destination budget.

## Hosted Ubuntu 24.04 x86-64

Use the approved setup-rattle checkout at
`3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and Python 3.12.
The following commands assume a fresh output directory and a clean GitHub
checkout. If the hosted wrapper already writes `inputs.txt` and checksums,
keep those files and run replay after the checksum step.

```sh
set -eu
cd benchmarks/json-page
git rev-parse HEAD > "$OUT/inputs.txt"
python3 -I -B test_quoted.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:json_quoted_profile
sha256sum bazel-bin/json_quoted_profile > "$OUT/binary.sha256"
timeout --kill-after=15s 36m python3 -I -B quoted.py > "$OUT/samples.jsonl"
(cd "$OUT" && sha256sum samples.jsonl > samples.sha256)
python3 -I -B replay_quoted.py "$OUT" "$(git rev-parse HEAD)"
```

The driver accepts no benchmark arguments. It records the candidate commit,
JSON sources, common measurement helper, harness, executable digest and
runner metadata. The replay script checks the artifact against that revision,
including receipt bytes by digest, schedule, percentile ranks, CPU per
document and throughput. Keep the full JSONL and build identity. Require
successful exits, the final completion record and replay before comparing.

## Interpreting a pair

For each of 1 and 100 rows, plain and escaped, each of six groups runs all
three arms in one of the six possible orders. Compare each candidate with
`buffer` within the same `kind`, `rows` and `pair`. Every arm occupies each
position twice per cell. There are 12 byte receipts and 72 fresh-process
samples. Each sample has 16 warmups followed by 512 operations. Raw rows
retain all 36,864 operation times, process CPU, CPU per document, documents
per second, nearest-rank p99 and process peak RSS.

The `reuse` result applies only to unchanged field values whose preparation
has already been paid for. `prepare` includes the lifecycle of the temporary
quotes. Both still copy bytes into each new document. Process peak RSS
includes setup, the source fixture, reference page and any retained quotes.
It cannot isolate retained storage. The workload excludes database access,
HTTP, invalidation and production page lifetimes. Report paired spread per
cell and avoid extrapolating a service-level gain.

## Debian 13 replay

The [72 timed samples](quoted-debian.csv) at `5dc0f13` on the
[Debian VM](../optional/git-debian.md) passed receipt and timing replay.
See [run identities](../optional/runs.csv) for the full pin. Each row
reports medians over six samples. The last three columns use the CPU
difference in percent against the matched buffer sample, before rounding.

| Input | Rows | Arm | CPU ns/doc | p50 ns | p99 ns | Doc/s | RSS KiB | Median % | Min % | Max % |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| plain | 1 | buffer | 2166 | 1427 | 2034 | 468250 | 404 | 0.0 | 0.0 | 0.0 |
| plain | 1 | reuse | 1761 | 1189 | 1283 | 577331 | 412 | -18.5 | -31.5 | -8.7 |
| plain | 1 | prepare | 2277 | 1576 | 2064 | 444534 | 408 | 9.8 | -11.6 | 28.3 |
| plain | 100 | buffer | 91162 | 86970 | 147437 | 10976 | 796 | 0.0 | 0.0 | 0.0 |
| plain | 100 | reuse | 47134 | 43931 | 84002 | 21225 | 972 | -48.9 | -52.5 | -46.4 |
| plain | 100 | prepare | 109615 | 104489 | 178437 | 9125 | 1010 | 19.5 | 13.7 | 21.0 |
| escaped | 1 | buffer | 3532 | 2601 | 3744 | 285907 | 428 | 0.0 | 0.0 | 0.0 |
| escaped | 1 | reuse | 1812 | 1194 | 1417 | 561178 | 436 | -49.1 | -53.5 | -42.5 |
| escaped | 1 | prepare | 3706 | 2889 | 4566 | 272292 | 432 | 4.3 | -3.4 | 10.3 |
| escaped | 100 | buffer | 221967 | 211498 | 295498 | 4505 | 1530 | 0.0 | 0.0 | 0.0 |
| escaped | 100 | reuse | 60360 | 56666 | 111370 | 16582 | 1736 | -72.6 | -74.1 | -69.0 |
| escaped | 100 | prepare | 254595 | 244523 | 338381 | 3927 | 1844 | 13.4 | 12.2 | 24.8 |

Reusing prepared fields saved 48.9% of CPU per 100-row plain page and
72.6% per 100-row escaped page at the median. Preparing the fields on
every write cost 19.5% and 13.4% more CPU respectively. The one-row
preparation comparisons changed direction between samples. Keep one-off
writes on the normal buffer and retain prepared bytes only when reuse
and invalidation are known.
