# Matched WebSocket diagnostics

This independent diagnostic compares the fixed echo workload using proof-enabled Fang, Gin with Coder WebSocket, and Axum with its supported WebSocket feature. It is not the independent Autobahn conformance suite; the existing conformance workflow is unchanged. The diagnostic does not change production Fang code, dependencies or configuration. [Independent Autobahn conformance](../../docs/STATUS.md#transport-integration-evaluation) remains separate.

## Pinned implementations

- Fang: the exact checked-out commit, pinned Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, proof-enabled O3 build.
- Gin 1.12.0 and [Coder WebSocket 1.8.17](https://github.com/coder/websocket/tree/v1.8.17) (maintained successor to nhooyr/websocket, ISC license), Go 1.26.12. Gin uses the pre-existing HTTP benchmark's version. Go module checksums and resolved dependencies are committed and retained.
- Axum 0.8.9 with its `ws` feature, Tokio 1.54.2 (same as the ordinary HTTP comparator), tokio-tungstenite and tungstenite 0.29.0, Rust 1.100.1. Axum, Tokio, tokio-tungstenite and tungstenite use MIT licensing. The committed Cargo.lock records the exact resolved dependency checksums.

All listen on IPv4 loopback, use HTTP/1.1 with the same `/echo` and `/health` routes, reject any Origin header, select no subprotocol or compression, and bound a complete message and frame to 65,536 bytes. The harness verifies a valid maximal binary echo and an oversized message rejection; a peer can emit close code 1009 or close the transport. The common client validates upgrades, masks its own frames, checks server flags and lengths, validates every echoed message and Pong payload, and parses and validates an ordinary HTTP response. No generated WebSocket client dependency enters the measurements.

Fang uses fixed 64 workers and a queue capacity of 1,024; the concurrent implementation reserves upgraded sessions from that capacity and leaves worker-count slots for ordinary HTTP. Its public API rejects queue capacities above 1,024. The competitors use idiomatic asynchronous/goroutine serving, with the same explicit maximum of 1,024 upgraded sessions, and no separate application echo queue. At capacity, test that the 1,025th upgrade is refused with HTTP 503; larger matched active workloads are not possible without changing Fang's production cap. Coder limits per-message bytes and Axum limits both frame and message; fragmented inputs are not timed. Axum explicitly sets a 4 KiB input buffer, zero target output buffering and 65,546 maximum write buffer bytes; Go uses its normal transport buffers and synchronous one-message echo; Fang's bounded internal data structures differ. HTTP header parser sizes/caps, kernel send buffers, exact scheduling and upgrade admission accounting are not identical. No-Origin rejection is tested rather than disabling the libraries' origin checks.

The application write timeout is five seconds. Fang has separate 30-second idle and 15-second partial-frame read timeouts; the competitors use a 30-second per-message read timeout (not an exact frame-progress policy). The common client issues one frame at a time per session, so no additional echo is in flight on that socket. A separate bounded slow-reader probe at 64 sessions sends at most 64 maximal frames without reading (up to one second total write budget), confirms an ordinary HTTP response remains possible, and records how the client send path ended; it does not claim the same kernel/backpressure behavior. The servers send 1001 on shutdown where possible; Fang and Axum close without waiting for the peer's reply, while Coder uses its bounded close handshake. The client records actual close frames, abrupt closure, invalid response or timeout and elapsed stop time. For both 1001 at shutdown and 1009 after an oversized message, a valid Close has that code and optionally a reason in UTF-8. A Close without a code, with another code or with an invalid reason is a failure. A disconnect without a Close counts as abrupt and is allowed.

## Hosted matrix and interpretation

The runner allows 15 seconds for the server to write a complete `READY <port>` line to its stdout log. The port uses ASCII decimal digits in the range 1–65535. The 128-byte startup limit includes optional trailing whitespace and the required LF or CRLF. Partial writes do not extend the deadline. Early exit, invalid output or timeout fails the sample before the load client starts.

Run the independent [WebSocket comparison workflow](../../.github/workflows/websocket-comparison.yml) on the standard four-vCPU GitHub-hosted Ubuntu runner. Each budget runs 64, 256 and 1,024 sessions with three repetitions per framework and rotated process order. Shared uses all four CPUs for both processes; split uses two disjoint CPUs each (server CPU 0/1 of the permitted set, client CPU 2/3). The standalone harness verifies effective process affinity and the listener Send-Q, without modifying the separate HTTP affinity benchmark.

For each fresh process pair, measure parallel upgrades at 16 concurrent dials; allow one quiet second after sessions are open; perform 4,096 new-TCP HTTP health probes across 16 client workers with the upgraded sessions idle; then send 65,536 round-trip messages per phase across all sessions (1,024/256/64 sequential messages per session at 64/256/1,024 sessions), separately for 64-byte text, 64-byte binary and 16-byte ping/pong. The overload and frame-boundary challenges are outside the timed phases. Latencies are nearest-rank per sample, and raw latency counts and outcomes are retained as JSON. The summary gives medians of the three repeated samples. There is no throughput threshold.

The loopback is isolated in a fresh network namespace. Process CPU is sampled from procfs tick differences relative to assigned CPU count; fractions are unavailable for windows shorter than ten procfs ticks or physically implausible tick windows. Raw tick deltas remain recorded. Current RSS, cumulative peak RSS and thread counts are taken before and after each phase. These are non-atomic snapshots, not total kernel socket memory or allocator attribution. The client's measured CPU-window utilization is included; >=90% of its CPU budget is marked near-budget rather than asserted to be a server bottleneck. A shared client/server may contend with the other process; both placements are evidence of different conditions, not arbitrary extrapolation or a universal winner. The quiet window is short and does not establish a long-running idle leak bound.

Artifacts contain exact binary hashes, dependency lock provenance, runner details, per-arm raw profiles, failed results and a human-readable comparison. Do not interpret a partial or failed run as a performance comparison.

## Samples, failures and interrupted runs

Each sample is independent: a failed one is recorded and the series continues. The runner reads the client's report once and accepts only its exact fields and types, up to 16 MiB. The operation counts, the phase order and the close counts must be possible for the client: it stops at its first incomplete phase, and it observes shutdown only after all phases are complete.

| File | Content |
| --- | --- |
| `<budget>-<sessions>-<repetition>-<server>/sample.json` | One finished sample with all its latencies, or its failure. It replaces the client's `report.json` when that report is valid. |
| `progress.jsonl` | The metadata, then the name, size and SHA-256 of each saved sample. It holds no results. |
| `results.json` | `metadata` and all `samples`, joined once at the end from the verified sample files. |
| `comparison.md` | The summary tables. |

A failed sample has the first known cause in `Error` and one `FailureCategory`:

- `shutdown`: at least one session ended with an invalid response or a timeout.
- `client`: the client reported another failure.
- `runner`: the runner saw a process, listener or affinity failure that the client did not report.
- `report`: the runner saw no failure, but the report is missing or malformed.

`RunnerError` adds what the runner saw when the client gave the cause. `ReportError` explains a missing or malformed report, `RawReport` holds the first 4 KiB of a malformed one, and its `report.json` stays in the sample directory, cut at 16 MiB.

In the lifecycle table, the close counts cover every attempt with a usable report that observed shutdown, including failed attempts. In such a report each session counts exactly once. An attempt with a missing or malformed report appears under `No usable report`. It can have reached shutdown, but its close outcomes are unknown and not counted. `n/a` means that no report observed shutdown, which is not the same as zero. The median stop time uses only passed samples, and `Stop time samples` gives their number. Failed samples never enter the phase table, and no table ranks the servers.

A sample is finished in this order: the runner writes `sample.json` under a temporary name and renames it, removes the valid `report.json`, and adds the line to `progress.jsonl`. After the last sample it writes `results.json` and then `comparison.md`, each through a temporary name. If the runner process stops, every sample with a `sample.json` is therefore kept, failed ones included. The files are not synced to the disk, so this does not cover a crash of the host.

To continue, repeat the command with `--resume`:

- The metadata must be equal: commit, CPU model, CPU placement, clock ticks, listener queue, kernel, runner image, tool versions, dependency locks and binary digests. This detects a changed setup, but it does not prove that the host is the same machine or has the same load. Resume only on the same host.
- Each indexed file must match its size and SHA-256. A sample that was saved but not indexed has no recorded digest. Both kinds must match the schedule and their recorded outcome. The runner checks the opening probes, the extra session at 1,024 connections and the slow reader at 64 sessions when the client reaches those checkpoints. It recomputes P50, P95 and P99 from raw latencies and throughput from the success count and elapsed time. A failed last phase can lack aggregates if process observation stopped early. The checks cannot reconstruct the original network traffic.
- The runner validates all indexed samples, the next saved sample and matching duplicate reports before it changes files. It repairs an interrupted index by replacing it in one rename, then removes verified duplicate reports. An interrupted cleanup can be retried.
- The sample that was not saved is discarded and runs again. Any other mismatch stops the command and changes no result.
- `metadata.replayed_samples` and the summary show how many samples were not run by the last command.

The checks find accidental damage and mixed runs. They do not authenticate the files. The hosted workflow does not resume; its artifact keeps the saved samples of a stopped run.

## Verified matched result

[Run 52897295773, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52897295773) tested [`4e37139`](https://github.com/hvckfy/Rattle-Fang/commit/4e371394ab3582acd62da8ee1139a198ca081cab) in [#783](https://github.com/hvckfy/Rattle-Fang/pull/783). The merged revision `82df164` has the same source tree. All 54 samples passed on an AMD EPYC 9V74. See the [job summary and logs](https://github.com/hvckfy/Rattle-Fang/actions/runs/52897295773/job/163763393470) for 64, 256 and 1,024 sessions.

The [structured report](https://github.com/hvckfy/Rattle-Fang/actions/runs/52897295773/artifacts/18302865219) records 10,862,208 successful operations, zero operation errors and 24,192 going-away frames for 24,192 sessions. All 18 excess upgrades returned HTTP 503. All 54 maximum-size echoes succeeded. Oversized messages led to 36 closes with code 1009 and 18 abrupt disconnects. The harness accepts both outcomes for this probe.

At **1,024 sessions**, each value is the median of three fresh process pairs. P99 is the median of three sample percentiles. RSS covers the server process. The HTTP probes run while WebSocket sessions are idle.

| CPU budget | Framework | Idle RSS MiB | Text RSS MiB | Text ops/s | Text P99 ms | Binary ops/s | Ping ops/s | Mixed HTTP req/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | Fang | 4.695 | 5.379 | 185,999 | 10.780 | 183,788 | 195,932 | 30,492 |
| Shared | Gin | 39.949 | 63.145 | 118,076 | 23.813 | 120,784 | 129,040 | 23,111 |
| Shared | Axum | 10.547 | 10.848 | 179,259 | 13.649 | 181,998 | 184,464 | 25,799 |
| Split 2+2 | Fang | 5.262 | 5.508 | 140,103 | 11.151 | 142,216 | 144,841 | 23,937 |
| Split 2+2 | Gin | 39.535 | 60.539 | 77,420 | 24.674 | 81,809 | 91,051 | 25,076 |
| Split 2+2 | Axum | 10.516 | 10.707 | 141,089 | 10.561 | 144,203 | 146,992 | 25,247 |

Fang had the lowest idle and text RSS in both placements. With four shared CPUs it also handled the most text, binary and ping operations per second. With two CPUs each, Axum led all three rates. The load client reached at least 90% of its CPU budget in every split text, binary and ping sample for both Fang and Axum. Client CPU may therefore limit the measured rates.

## Earlier comparison at b169b66

The [exact hosted run 51144486384](https://github.com/hvckfy/Rattle-Fang/actions/runs/51144486384) at `b169b664d99164169e118a891f80530bea594563` passed on Ubuntu 24.04, AMD EPYC 9V74, CPUs 0–3. Every arm observed Send-Q 4,096. All 54 samples passed: 10,862,208 validated measured operations, zero operation errors, 24,192/24,192 going-away shutdown frames and 18/18 excess upgrades refused with HTTP 503. All maximal-size messages echoed and all oversized messages were rejected. See the [complete structured results and comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51144486384/artifacts/17582839844) and [resolved dependencies](https://github.com/hvckfy/Rattle-Fang/actions/runs/51144486384/artifacts/17583963907).

At 1,024 sessions, median of three samples per arm; RSS is process memory, not system or kernel socket memory.

| CPU budget | Framework | Idle RSS MiB | Text RSS MiB | Text ops/s | Text P99 ms | Binary ops/s | Ping ops/s | Mixed HTTP req/s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | Fang | 4.020 | 5.195 | 189,073 | 11.620 | 195,527 | 202,448 | 30,203 |
| Shared | Gin | 39.977 | 63.793 | 122,644 | 25.421 | 122,723 | 141,548 | 23,035 |
| Shared | Axum | 10.523 | 10.820 | 187,987 | 13.781 | 191,178 | 200,177 | 26,161 |
| Split 2+2 | Fang | 4.598 | 5.367 | 169,769 | 8.678 | 167,429 | 175,743 | 24,447 |
| Split 2+2 | Gin | 39.461 | 59.629 | 94,162 | 18.823 | 95,243 | 111,614 | 25,619 |
| Split 2+2 | Axum | 10.387 | 10.570 | 172,557 | 9.282 | 179,634 | 187,336 | 25,649 |

Fang had the lowest observed idle and text RSS at 1,024 in both placements. Shared Fang led frame throughput at these session counts, while Axum had lower frame P99 at 64–256 sessions. On split 2+2 Axum led frame throughput and Fang/Axum generated-load clients approached their assigned CPU capacity. Split measurements are not server-only capacity. No universal throughput or reliability claim follows. Full P50/P95/P99, CPU, RSS, lifecycle evidence and raw latencies are retained in the artifact. These longer phases supersede the shorter exploratory run, not the independent Fang-only conformance results.
