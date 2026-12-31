# Measure sync operations

Open the [sync profile workflow](../../.github/workflows/sync-profile.yml) summary for the PR. It compares the optimized API against the exact base SHA and against the control in the same candidate binary. The first comparison includes shared changes such as string escaping and frame reuse. The second isolates the choice of API. For prepared reads the reference uses strict reset, while both candidate modes use controlled reads. These synthetic operations do not measure end-to-end application performance.

The workflow builds the base checkout with the same harness, substituting `legacy.rt` for the new API module. It runs all six orderings of the three arms, 512 operations per arm and order. The tables show medians and the range of paired percentage changes. The artifact includes raw samples, build logs, machine details and hashes.

| Case | One operation | Sizes | `base` | `fast` |
| --- | --- | --- | --- | --- |
| `json` | Encode and compare a page with two nested objects per record | 1, 100, 1,000 records | Compose finished containers | Write one preallocated document |
| `http` | Fetch and compare a response over a new loopback connection | 1 KiB, 64 KiB, 1 MiB | Append borrowed bytes | Transfer the same size vector |
| `pool` | Check out and release one idle session | 1 slot | Strict reset | Controlled lease, cache off |
| `prepared` | Lease, execute a parameterized SELECT, check the result and release | 1 slot | Controlled, cache off | Controlled, four cache slots |
| `decode` | Fetch and count six text fields totaling 320 bytes per row | 1, 100, 1,000 rows | Owned rows | Borrowed fields |
| `batch` | Insert a complete batch in a temporary table cleared on commit | 1, 10, 100 inserts | Explicit transaction, serial inserts | One implicit transaction and Sync |

## Time a candidate on Linux

Use the [pinned Rattle toolchain](../../docs/STATUS.md#rattle-baseline), Bazel 9.3.1, Python 3 and Linux procfs. Counting also requires GDB with Python support on Linux x86-64. The four database cases need the [disposable PostgreSQL fixture](../../packages/fang-postgres/README.md) on 127.0.0.1 port 15432 with database and role `fang`. Never enable trust on a production server. To omit the database, pass `--case json --case http`.

```sh
cd benchmarks/sync
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:sync_profile //:sync_allocations
python3 -I measure.py bazel-bin/sync_profile --pairs 4 --operations 512 > samples.jsonl
python3 -I measure.py bazel-bin/sync_allocations --allocations-only > allocations.jsonl
```

Keep the exact candidate and compiler SHAs, machine description, database version, command, run URL and raw JSON lines together. The two-arm command above alternates order and runs one process per arm with 16 warmups. Verify the process exit status before using any output. A failed operation or incomplete run invalidates the comparison.

## Read the results

- Throughput counts complete operations per second. P50, P55, P95 and P99 use the nearest rank of the raw nanosecond samples. HTTP includes the Python client, connection setup and response check in elapsed time. All cases run serially.
- CPU uses the child process CPU clock across all its threads divided by operation count. An unresolved interval produces `null`. Peak RSS is the process high-water mark in KiB including startup, warmup and sample storage. Neither metric includes the database or Python.
- The diagnostic target `sync_allocations` uses the same operations with compiler inlining disabled (`fuel = 0`). GDB counts calls to the pinned runtime's allocation, zeroed allocation and resize functions between two markers across all threads. The timing target keeps O3 and runs without a debugger.
- Each diagnostic binary must first request 257 bytes, 4,096 zeroed bytes and a resize to 513 bytes. The driver requires one call of each kind with those exact sizes before measuring workloads. A change to the ABI, registers or symbols can require an update to [the profiler](allocations.py).
- The allocation pass runs two operations after warmup. The six integers in `requests` give calls and requested bytes for each function in calibration order. A resize counts its entire new size. These totals measure allocator requests rather than live memory or OS mappings. A warmed controlled checkout can make zero requests. The HTTP window includes worker activity and synchronization.

## Compare against a revision

Build both binaries again from the same harness in a separate directory. For the reference, copy `legacy.rt` over `optimized.rt` and point the `fang` and `fang_postgres` module overrides at the reference checkout. The [workflow](../../.github/workflows/sync-profile.yml) shows the exact build commands. Pass each reference binary to the matching driver. The report needs all three arms.

```sh
python3 -I measure.py bazel-bin/sync_profile --reference "$REFERENCE_TIME" --pairs 6 > paired.jsonl
python3 -I report.py paired.jsonl 6
python3 -I measure.py bazel-bin/sync_allocations --reference "$REFERENCE_COUNTS" --allocations-only > counts.jsonl
python3 -I report.py counts.jsonl 1
```

Read the absolute medians alongside the paired changes. A ratio of medians can differ from the median of six ratios. A range spanning zero means that the direction changed between rounds. The allocation pass has one observation per arm. Neither table estimates a confidence interval.

## Attribute sync RSS across phases

[Issue #645](https://github.com/hvckfy/Rattle-Fang/issues/645) tracks the additional process peak RSS seen in the historical standalone sync comparison. The [existing sync profile workflow](../../.github/workflows/sync-profile.yml) also rebuilds the exact historical production roots `1238583eeed30c2ae093c7732e5d2ca69d7aca5f` (reference) and `805eed14464667bfd80762b658ee3e4714a4aab6` (candidate), using the original ordinary timing sources from the candidate. It repeats JSON at 1, 100 and 1,000 records, batch at 1, 10 and 100 inserts, and one prepared SELECT, in all six three-arm orders of 512 operations. This is a new matched runner, not a byte-identical copy of the previous Debian executables. The existing ordinary current-pair timings and GDB allocation pass remain separate and unchanged.

The phase-aware O3 targets `sync_rss_combined`, `sync_rss_json` and `sync_rss_postgres` mirror those bounded workloads. The combined target retains the HTTP, JSON and database routes; the isolated controls link only the JSON application's Fang package or only the PostgreSQL package, respectively. Their program sources and call graph differ from the original timing executable, so compare link profiles and phases **within the diagnostic matrix**, not their absolute RSS with the old timing build. The reference diagnostic substitutes each legacy API implementation for its optimized counterpart, as in the original harness.

The diagnostic driver runs the seven workloads in all six three-arm orders of 512 operations; combined and isolated runs alternate first position inside each arm. The 252 diagnostic samples and 126 historical ordinary samples are serial; each uses a fresh process. Five separate pipe rendezvous delimit:

- **Startup:** the executable has parsed its arguments but has not constructed the workload, connected to the database or allocated the latency vector.
- **Warm:** workload initialization and 16 warmup operations have completed; the latency vector capacity is reserved but has not been filled.
- **Steady:** the 512 measured operations have finished and their latency entries are still retained, before printing and teardown.
- **Released:** the workload call returned, the latency vector was printed and the workload-owned values left scope. This is not a forced allocator trim.
- **Trimmed:** after the ordinary released snapshot, call the pinned Rattle runtime's `std::alloc::release_kept()`, then take a second snapshot. This diagnostic-only intervention is outside the measured operation interval. It asks the allocator to return freed large blocks and unused memory; a decrease is evidence for reclaimable resident pages, not an inventory of everything retained by the allocator.

The parent confirms each expected marker, stops the child with SIGSTOP, waits for the stopped state and reads its procfs data before resuming the child and advancing the rendezvous. Phase stops and reads occur outside the recorded operation interval. The executable device and inode must match the selected binary. The driver requires all expected procfs fields, all five phases, positive operation timings and a successful child exit. Each raw observation records its position in the exact arm/layout order; the report refuses a reordered or incomplete matrix. Binary digests are rechecked after the matrix. Missing fields are invalid, not zero.

The raw snapshot stores process `VmHWM`, `VmRSS`, `RssAnon`, `RssFile` and `RssShmem` from status (the Linux RSS counters are approximate), the sum of mapping RSS, PSS, anonymous, private and swap KiB from smaps, and the RSS and anonymous portion of mappings matching the executable's device and inode. Executable-mapping RSS can include COW anonymous pages; subtracting that portion describes the nonanonymous part of those mappings, not all process file-backed memory. Do not equate status RSS and the smaps sum. Neither process snapshot includes PostgreSQL or the Python driver.

Report the explicitly tracked vector capacities in bytes: the reserved latency entries and the reference JSON document or batch-row argument vector where applicable. These are logical capacities, not page counts. The prepared case has no such tracked workload vector; private connection, statement-cache, runtime and allocator capacities are not exposed by this diagnostic. Anonymous growth during work and pages remaining after workload scope exit can guide a retention investigation, but do not by themselves establish which allocator or live buffer caused a difference. The released-to-trimmed RSS and anonymous deltas help distinguish the response to an explicit release from the ordinary post-scope footprint. A zero or positive delta does not prove that no allocator retention exists. Adding the trim call also changes the diagnostic link layout, so compare all five phases within the same new matrix, not absolute RSS against the earlier four-phase binaries. No trim or new allocation is added to the historical ordinary timing build or production.

The artifact retains `rss-inputs.txt` (historical roots, source and binary digests, compiler and executable sizes), `rss-historical-timing.jsonl`, `rss-historical-timing.md`, `rss-phases.jsonl` and `rss-phases.md`. The latter reports per-phase medians and ranges, paired KiB changes, combined-versus-isolated comparisons, tracked capacities, CPU per operation, P99 and throughput. An unresolved CPU interval is unavailable, not zero. The reports retain the exact binary identity and paired ranges.

### First four-phase hosted evidence (2026-12-30)

[Run 52755908896, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52755908896) passed on exact diagnostic head `35d64733a3c710910011b3138f14c7aafd14687f` and base `5aaa90018a599269496856b91bfd6dff88f27fc9`. Its complete [artifact 18246720623](https://github.com/hvckfy/Rattle-Fang/actions/runs/52755908896/artifacts/18246720623) has SHA-256 `5b20802cd26c297bf4633fc479b2a204e60310f0f7e8bcfd6cd9cd55adf69795`. The inputs record Ubuntu 24.04, four logical CPUs (AMD EPYC 9V74, two cores with two threads each), Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, and the digest-pinned PostgreSQL 17.6 service. This is **not the original eight-vCPU Debian 13 VM** and is not an environment-identical reproduction. All 126 historical ordinary, 252 phase-aware, 252 current-pair timing and 42 current-pair allocation rows were retained. All four report bodies were independently regenerated byte-for-byte from those raw rows with the original parsers, and the historical identity/phase/order inventories were checked.

The ordinary historical executable sizes reproduced 743,440 → 808,160 bytes (+64,720 bytes). Ordinary peak KiB, medians (min–max), and absolute six-pair differences:

| Workload | Reference | Candidate control | Candidate fast | Reference → fast | Control → fast |
| --- | ---: | ---: | ---: | ---: | ---: |
| JSON 1 | 564 (560–564) | 676 (672–676) | 676 (672–676) | +112 (108–116) | 0 (-4–4) |
| JSON 100 | 612 (608–612) | 718 (716–720) | 718 (716–720) | +106 (104–112) | 0 (-4–4) |
| JSON 1,000 | 804 (800–804) | 984 (984–988) | 912 (912–916) | +110 (108–116) | -72 (-72–-68) |
| Prepared SELECT | 576 (572–576) | 680 (676–680) | 688 (684–692) | +114 (112–116) | +8 (8–12) |
| Batch 1 | 572 (568–576) | 678 (676–680) | 680 (676–684) | +106 (104–116) | +2 (0–4) |
| Batch 10 | 576 (572–580) | 684 (684–688) | 696 (692–700) | +120 (116–128) | +12 (8–16) |
| Batch 100 | 576 (572–576) | 684 (684–688) | 708 (708–712) | +134 (132–136) | +24 (20–28) |

CPU/operation and throughput remained favorable versus the historical reference in the median of every case. The large JSON case measured CPU/op -24.6% (-25.1…-23.0), P99 -23.0% (-29.9…-20.5) and throughput +32.6% (+29.9…+33.5); batch 100 measured CPU/op -78.9% (-79.3…-78.7), throughput +496.8% (+172.6…+725.9), but P99 -56.2% (-95.6…+117.3) was inconclusive across pairs. The artifact includes all CPU/P99/throughput and within-candidate ranges. Peak RSS includes all phases and is not an allocation measurement.

Independent phase binaries were 747,664 → 816,504 bytes combined, 246,864 → 285,888 JSON-only, and 319,088 → 344,744 PostgreSQL-only. Before constructing the workload, the nonanonymous executable mapping contribution was exactly +68 KiB in all combined pairs, +36 KiB in JSON-only and +48 KiB in PostgreSQL-only; within-candidate executable-mapping contribution was unchanged. During steady processing, the same reference-to-fast contribution was +4 KiB for combined JSON and +64 KiB for combined PostgreSQL, versus +36 and +24 KiB in the isolated profiles, respectively. These are resident mapping observations, not the file length itself or an attribution of the ordinary binary's exact peak: the earlier ordinary and diagnostic binaries have different call graphs and mapping layouts.

The same-candidate anonymous difference at steady and released was identical in the four-phase run; both arm binaries are the same. Median paired KiB change (min–max) versus control:

| Workload | Combined anonymous | Isolated anonymous |
| --- | ---: | ---: |
| JSON 1 | 0 (0–4) | 0 (-8–12) |
| JSON 100 | 0 (-4–4) | 0 (-12–4) |
| JSON 1,000 | -72 (-76–-68) | -74 (-80–-64) |
| Prepared SELECT | +8 (8–8) | +8 (0–12) |
| Batch 1 | 0 (-4–0) | -4 (-4–4) |
| Batch 10 | +12 (8–16) | +8 (8–20) |
| Batch 100 | +24 (20–28) | +24 (20–28) |

The explicitly tracked latency capacity was 8,192 B for all samples; the reference JSON vector or batch argument capacities were identical across compared arms (the batch-100 vector was 1,600 B), and prepared had no tracked workload vector. The actual request pipeline builds a bounded request vector and a returned counts vector; no direct private driver-capacity or allocator-live-byte measurement was made. The persistent 24 KiB batch-100 difference is therefore a real path-linked anonymous footprint in this run, not proven permanent live storage or proven allocator retention.

### Five-phase follow-up

The [six-pair repeat](https://github.com/hvckfy/Rattle-Fang/actions/runs/52775926329) at `0771b1c9` added a snapshot after `std::alloc::release_kept()`. For a batch of 100 rows, the median paired difference in anonymous RSS between the fast and control paths of the same candidate remained +24 KiB in both profiles. The combined profile ranged from +20 to +28 KiB and the PostgreSQL-only profile from +16 to +28 KiB. These ranges and medians were the same before and after the call. The paired difference in executable mapping RSS was zero in both profiles.

The call did not eliminate the measured gap. These snapshots cannot identify which allocations account for the pages, how long they live or how much memory could be saved in production. Keep [#645](https://github.com/hvckfy/Rattle-Fang/issues/645) open for attribution. The [general benchmark suite](https://github.com/hvckfy/Rattle-Fang/actions/runs/52775926248) also passed on this revision after the earlier fixture corrections.

## Check ordinary HTTP traffic

Use `traffic.py` to check whether changes to shared code affect existing applications. Build `//:fang_server` in each checkout's `benchmarks` module. Build the [shared HTTP client](../client/build.sh) once with `bash benchmarks/client/build.sh "$CLIENT"` from the repository root. Pass the executables and a fresh output directory.

```sh
python3 -I traffic.py "$REFERENCE_SERVER" "$CANDIDATE_SERVER" "$CLIENT" "$OUTPUT"
```

For the 1,024-client samples, set a soft open-file limit of at least 8,192 in the benchmark shell before starting the driver. The driver checks its own limit and the live server's soft limit after readiness. A failed sample is saved in `samples.jsonl` before the run stops. A sufficient descriptor budget alone does not establish that the load generator or TCP stack kept up.

The default placement is 2+2 logical CPUs. Pass `--cpus-per-side 4` with at least eight available CPUs to use 4+4. The driver takes the first group in affinity order for the server and the next group for the client. Check the physical topology separately. The client pins its event loops within its mask. Keep different placements in separate output directories.

The [loopback harness](../run.py) checks status, body, connections, request count and shutdown. It assigns two logical CPUs to the server and two others to the client. With two servers, each workload runs four pairs, alternating which server goes first. Pass `--axum "$AXUM_SERVER"` to include the [pinned Axum server](../axum/Cargo.toml) built with `cargo build --locked --release`. The three-server run uses all six orders for every workload. The mixed route uses Tokio timers in Axum and deferred responses in Fang.

Repeat with `--additional` in a second fresh directory to cover the remaining eight workload and client combinations of the [historical Axum matrix](../../docs/benchmarks.md#axum). This adds keep-alive at 64 clients and new TCP at 64, 256 and 1,024 clients for both payloads. Compare within each run. The older hosted machines and CPU placement differ.

Prefer a dedicated Linux network namespace with only loopback for these runs. The full matrix can exhaust a shared connection tracking table. Where Linux exposes its occupancy, the driver waits for headroom between samples and refuses to proceed after three minutes. A timeout invalidates the run. Keep its logs and restart in a fresh output directory.

Keep-alive uses 65,536 requests with up to 16 per connection at 16, 256 and 1,024 clients. New TCP uses 8,192 requests at 16 clients. Mixed traffic alternates immediate plaintext with deferred JSON (1 ms) over 16,384 requests at 256 clients.

Read `metrics` in `samples.jsonl` for throughput, latency in milliseconds, CPU time per request and peak process RSS in MiB. Keep each sample's `measurement.json` for raw nanoseconds. The JSON route returns static bytes and does not exercise `JsonBuffer`.
