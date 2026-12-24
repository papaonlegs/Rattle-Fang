# Matched WebSocket diagnostics

The three-framework matrix compares the same echo workload on proof-enabled Fang, Gin with Coder WebSocket, and Axum with its supported WebSocket feature. The [paired Fang echo](#paired-fang-echo) measures two revisions of Fang with binary and fragmented text messages. Both diagnostics leave the production dependencies and configuration unchanged. [Autobahn conformance](../../docs/STATUS.md#transport-integration-evaluation) runs separately.

## Pinned implementations

- Fang: the exact checked-out commit, pinned Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, proof-enabled O3 build.
- Gin 1.12.0 and [Coder WebSocket 1.8.17](https://github.com/coder/websocket/tree/v1.8.17) (maintained successor to nhooyr/websocket, ISC license), Go 1.26.12. Gin uses the pre-existing HTTP benchmark's version. Go module checksums and resolved dependencies are committed and retained.
- Axum 0.8.9 with its `ws` feature, Tokio 1.54.2 (same as the ordinary HTTP comparator), tokio-tungstenite and tungstenite 0.29.0, Rust 1.100.1. Axum, Tokio, tokio-tungstenite and tungstenite use MIT licensing. The committed Cargo.lock records the exact resolved dependency checksums.

All listen on IPv4 loopback, use HTTP/1.1 with the same `/echo` and `/health` routes, reject any Origin header, select no subprotocol or compression, and bound a complete message and frame to 65,536 bytes. The harness verifies a valid maximal binary echo and an oversized message rejection; a peer can emit close code 1009 or close the transport. The common client validates upgrades, masks its own frames, checks server flags and lengths, validates every echoed message and Pong payload, and parses and validates an ordinary HTTP response. No generated WebSocket client dependency enters the measurements.

Fang uses fixed 64 workers and a queue capacity of 1,024; the concurrent implementation reserves upgraded sessions from that capacity and leaves worker-count slots for ordinary HTTP. Its public API rejects queue capacities above 1,024. The competitors use idiomatic asynchronous/goroutine serving, with the same explicit maximum of 1,024 upgraded sessions, and no separate application echo queue. At capacity, test that the 1,025th upgrade is refused with HTTP 503; larger matched active workloads are not possible without changing Fang's production cap. Coder limits bytes per message and Axum limits both frame and message sizes. The three-framework matrix times only unfragmented inputs. Axum explicitly sets a 4 KiB input buffer, zero target output buffering and 65,546 maximum write buffer bytes; Go uses its normal transport buffers and synchronous one-message echo; Fang's bounded internal data structures differ. HTTP header parser sizes/caps, kernel send buffers, exact scheduling and upgrade admission accounting are not identical. No-Origin rejection is tested rather than disabling the libraries' origin checks.

The application write timeout is five seconds. Fang has separate 30-second idle and 15-second partial-frame read timeouts; the competitors use a 30-second per-message read timeout (not an exact frame-progress policy). In the three-framework matrix the client waits for each echo before sending the next frame on that socket. A separate bounded slow-reader probe at 64 sessions sends at most 64 maximal frames without reading (up to one second total write budget), confirms an ordinary HTTP response remains possible, and records how the client send path ended; it does not claim the same kernel/backpressure behavior. The servers send 1001 on shutdown where possible; Fang and Axum close without waiting for the peer's reply, while Coder uses its bounded close handshake. The client records actual close frames, abrupt closure, invalid response or timeout and elapsed stop time.

## Hosted matrix and interpretation

Run the independent [WebSocket comparison workflow](../../.github/workflows/websocket-comparison.yml) on the standard four-vCPU GitHub-hosted Ubuntu runner. Each budget runs 64, 256 and 1,024 sessions with three repetitions per framework and rotated process order. Shared uses all four CPUs for both processes; split uses two disjoint CPUs each (server CPU 0/1 of the permitted set, client CPU 2/3). The standalone harness verifies effective process affinity and the listener Send-Q, without modifying the separate HTTP affinity benchmark.

For each fresh process pair, measure parallel upgrades at 16 concurrent dials; allow one quiet second after sessions are open; perform 4,096 new-TCP HTTP health probes across 16 client workers with the upgraded sessions idle; then send 65,536 round-trip messages per phase across all sessions (1,024/256/64 sequential messages per session at 64/256/1,024 sessions), separately for 64-byte text, 64-byte binary and 16-byte ping/pong. The overload and frame-boundary challenges are outside the timed phases. Latencies are nearest-rank per sample, and raw latency counts and outcomes are retained as JSON. The summary gives medians of the three repeated samples. There is no throughput threshold.

The loopback is isolated in a fresh network namespace. Process CPU is sampled from procfs tick differences relative to assigned CPU count; fractions are unavailable for windows shorter than ten procfs ticks or physically implausible tick windows. Raw tick deltas remain recorded. Current RSS, cumulative peak RSS and thread counts are taken before and after each phase. These are non-atomic snapshots, not total kernel socket memory or allocator attribution. The client's measured CPU-window utilization is included; >=90% of its CPU budget is marked near-budget rather than asserted to be a server bottleneck. A shared client/server may contend with the other process; both placements are evidence of different conditions, not arbitrary extrapolation or a universal winner. The quiet window is short and does not establish a long-running idle leak bound.

Artifacts contain exact binary hashes, dependency lock provenance, runner details, per-arm raw profiles, failed results and a human-readable comparison. Do not interpret a partial or failed run as a performance comparison.

## Verified matched result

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

## Paired Fang echo

On pull requests the [comparison workflow](../../.github/workflows/websocket-comparison.yml) also runs a separate [paired driver](paired.py). This checks whether changing the input loop affects echo cost, including the mask and per-byte append. The two arms use the event's exact base and head Fang modules, the same proof-enabled O3 fixture from the head, and one head-built Go client. The job records the event SHAs, fixture tree, three executable digests, toolchain, CPU model and sibling topology. The ordinary three-framework matrix above and the HTTP comparison run separately.

Each condition gets six pairs, with the base first on odd passes and the head first on even passes. The driver rotates the starting condition. Both processes start fresh for each arm in a private loopback namespace on the same runner. They share four logical CPUs or use two disjoint pairs. GOMAXPROCS matches the client allocation. The driver checks listener Send-Q, process affinity and shutdown. Health, Origin, limit checks, upgrades and four warm-up echoes per session precede the timed phase.

| Message | Bytes per echo | Client frames | Sessions | Timed echoes per session |
| --- | ---: | --- | ---: | ---: |
| Binary | 64 | One | 64 | 1,024 |
| Fragmented text | 64 | Two of 32 bytes | 64 | 1,024 |
| Binary | 65,536 | One | 64 | 64 |
| Fragmented text | 65,536 | Two of 32,768 bytes | 64 | 64 |

The [client](client/echo.go) has one outstanding message per connection. It tags both ends with session and sequence numbers and masks each frame independently. The first text frame ends halfway through a four-byte scalar. The continuation completes it. Two frames can arrive in one TCP read. Timing starts after tagging and includes masking, writes, receiving the complete reply and checking its opcode and every payload byte. Batch throughput includes tagging and worker coordination. CPU uses process ticks over the measured phase. Short or implausible windows and zero tick deltas provide no CPU comparison. Peak RSS covers the process lifetime through the phase, including warm-up.

The artifact `fang-websocket-paired-<attempt>` holds the build logs, each process report and latency array, sample status, pair order and changes in `paired.json`, and `summary.md`. The summary reports medians and ranges of six within-pair percentage changes. Each latency percentile is the nearest rank in one process. A failed arm invalidates its pair and fails the job. Incomplete metrics have no summary estimate. No timing threshold applies. Client pressure, split placement, network and scheduling costs are part of these end-to-end measurements. They cannot isolate the CPU cost of a single operation.
