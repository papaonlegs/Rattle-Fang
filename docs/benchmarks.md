# Fang, Gin, Axum and Keratine benchmarks

The [Fang benchmarks workflow](../.github/workflows/benchmarks.yml) compares four HTTP server stacks (Fang, Gin, Axum and Keratine) in the routine and extended matrices on a single GitHub-hosted Linux runner. Specialized matrices use the explicitly documented subset. It measures the complete loopback exchange, not routing in isolation or performance on a production network.

## Latest verified results

These first tables are the historical verified Gin baseline, not a fresh comparison of all four frameworks on current master. Later evidence appears in [Axum matched backlog](#axum), [Keratine comparison](#keratine-comparison), [equal-rate comparisons](#equal-request-rates), [two-CPU affinity](#two-cpus-each-for-server-and-client), [waiting-handler comparison](#blocking-and-asynchronous-waiting-comparison), and [resident memory attribution](#resident-memory-attribution). Separate [matched WebSocket diagnostics](../benchmarks/websocket/README.md) measure upgraded idle and active sessions; these must not be combined with HTTP figures. The [dedicated Strike comparison](#dedicated-strike-comparison-unproved-external) is separate and uses an explicitly UNPROVED external build; Strike is not a default participant. Each entry describes its own exact revisions, runner and limitations. Do not assume a ranking from measurements performed under different conditions.

The [routine run, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644533668) and [extended run, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644825269) passed for Fang commit [`6cfd1966e0ea8b962b177dda29c8ef8bee654af5`](https://github.com/hvckfy/Rattle-Fang/commit/6cfd1966e0ea8b962b177dda29c8ef8bee654af5). Both completed the request-generator tests and every measured sample with 4,096 successes and zero errors. The tables below are committed snapshots of the verified comparisons. Each linked workflow run retains its structured `results.json`, raw server/client logs, and per-request measurements.

The routine runner was `ubuntu-24.04` image `20261129.29.1` with an AMD EPYC 9V45; the extended runner used the same image and an Intel Xeon 6975P. These are separate runs and not a controlled comparison with one another. The earlier pre-poll run used an Intel Xeon 8573C and the optimized PR run used an AMD EPYC 7763, so those separate runs do not establish a pre/post-poll speedup either.

### Routine matrix

The values are per-framework medians of two samples. Throughput delta is `(Fang / Gin - 1) × 100%`; P99 delta uses the same formula, so a positive latency delta means Fang's P99 is higher.

| Payload | Mode | Clients | Fang req/s | Gin req/s | Req/s Δ | Fang/Gin P99 ms | P99 Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 1 | 20,883.72 | 14,257.05 | +46.48% | 0.14 / 0.20 | -29.71% |
| Plaintext | New TCP | 1 | 7,974.28 | 5,744.00 | +38.83% | 0.15 / 0.21 | -30.87% |
| Plaintext | Keep-alive | 16 | 76,495.46 | 60,779.93 | +25.86% | 1.86 / 1.11 | +67.18% |
| Plaintext | New TCP | 16 | 18,370.36 | 19,471.33 | -5.65% | 3.60 / 2.32 | +55.18% |
| Static JSON | Keep-alive | 1 | 21,552.43 | 14,053.84 | +53.36% | 0.12 / 0.20 | -40.05% |
| Static JSON | New TCP | 1 | 7,679.76 | 5,647.51 | +35.99% | 0.15 / 0.22 | -31.59% |
| Static JSON | Keep-alive | 16 | 71,940.01 | 60,981.55 | +17.97% | 1.68 / 1.25 | +34.73% |
| Static JSON | New TCP | 16 | 18,113.02 | 19,086.30 | -5.10% | 4.34 / 2.47 | +75.36% |

Across the routine samples, server CPU ranged from 46.60% to 155.31% for Fang and 88.80% to 139.01% for Gin. Peak RSS ranged from 3.36 to 3.38 MiB for Fang and 14.93 to 15.73 MiB for Gin. The measured executable sizes were 497,520 bytes for Fang and 20,671,211 bytes for Gin.

### Extended scaling matrix

This manual run also repeated the 1- and 16-client cases; their exact values are available in the linked run's `results.json` artifact. The table shows the additional 64-, 256-, and 1,024-client cases. Values and deltas use the same two-sample calculation as the routine matrix.

| Payload | Mode | Clients | Fang req/s | Gin req/s | Req/s Δ | Fang/Gin P99 ms | P99 Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 64 | 189,447.01 | 119,785.96 | +58.15% | 4.40 / 2.26 | +94.15% |
| Plaintext | New TCP | 64 | 45,667.24 | 41,726.23 | +9.44% | 4.75 / 4.74 | +0.16% |
| Plaintext | Keep-alive | 256 | 179,078.64 | 115,429.84 | +55.14% | 11.38 / 7.38 | +54.31% |
| Plaintext | New TCP | 256 | 3,808.75 | 38,653.99 | -90.15% | 528.59 / 17.98 | +2,840.40% |
| Plaintext | Keep-alive | 1,024 | 64,083.97 | 56,805.37 | +12.81% | 42.21 / 39.97 | +5.62% |
| Plaintext | New TCP | 1,024 | 19,238.92 | 36,114.17 | -46.73% | 49.31 / 51.10 | -3.51% |
| Static JSON | Keep-alive | 64 | 156,100.97 | 117,610.42 | +32.73% | 3.23 / 2.01 | +60.93% |
| Static JSON | New TCP | 64 | 45,436.76 | 41,080.72 | +10.60% | 5.45 / 4.50 | +21.08% |
| Static JSON | Keep-alive | 256 | 201,076.05 | 109,002.88 | +84.47% | 12.79 / 7.80 | +64.08% |
| Static JSON | New TCP | 256 | 46,111.70 | 38,954.50 | +18.37% | 11.86 / 17.44 | -32.03% |
| Static JSON | Keep-alive | 1,024 | 77,033.56 | 59,289.09 | +29.93% | 32.81 / 54.52 | -39.81% |
| Static JSON | New TCP | 1,024 | 37,311.02 | 34,113.82 | +9.37% | 40.20 / 65.78 | -38.89% |

Across the extended samples, server CPU ranged from 9.37% to 156.65% for Fang and 83.73% to 148.65% for Gin. Peak RSS ranged from 3.35 to 3.38 MiB for Fang and 14.64 to 43.45 MiB for Gin. Executable sizes were unchanged from the routine run.

The 256- and 1,024-client plaintext new-TCP cases show substantial run-to-run variance and are investigation leads, not attributed causes. At 256 clients, both Fang repetitions were roughly 3.7–3.9k requests/s versus Gin's 38–39k; Fang's P99 values were 9.40 ms and 1,047.78 ms, with server CPU at 9.37% and 11.64%. At 1,024 clients, Fang ranged from 3,823.63 to 34,654.20 requests/s (the median in the table is 19,238.92), while its two P99 values remained near 49 ms and CPU ranged from 9.85% to 60.77%. All requests succeeded. These low-CPU repetitions and large throughput spreads need profiling and further measurement before attributing a cause or making a general concurrency claim. JSON new-TCP at 256 clients did not show the same throughput gap.

A second manual extended run on current `master`, [run 50647136389, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/50647136389), also passed all samples with 4,096 successes and zero errors. It tested Fang commit `021d9e65c01b23b82e0d33039f06f2e167510520` on `ubuntu-24.04` image `20261129.29.1` with an Intel Xeon 8573C, unlike the Intel Xeon 6975P runner for the extended table above. Its results are not folded into that table. They show further spread: plaintext/new-TCP/256 Fang measured 3,846.66 and 36,223.41 req/s; JSON/keep-alive/256 measured 111,770.28 and 3,867.21; JSON/keep-alive/1,024 measured 66,659.48 and 4,054.37; JSON/new-TCP/1,024 measured 3,652.13 and 3,723.52. Some low-throughput samples had P99 near 1.05 seconds; others had P99 near 13–44 ms. These are short 4,096-request batch outcomes, not evidence of a sustained ~4k req/s ceiling: total client time includes synchronized worker release, dials, response validation, socket close and completion of the slowest worker, while per-request timing starts separately and excludes each final socket close. The run broadens the diagnostic scope beyond one payload and connection mode but does not establish a shared cause.

JSON object serialization and request binding remain excluded from these workloads; the frameworks are not performing equivalent serialization or binding operations here. The JSON endpoint measures delivery of pre-encoded bytes, not a serializer comparison.

## When to run benchmarks

Benchmark a change that can affect work done on every request or connection.

| Trigger | Applies to |
| --- | --- |
| Automatic on pull requests | Changes to `benchmarks/**`, `.github/workflows/benchmarks.yml`, `src/server.rt`, `src/pool.rt`, `src/readiness.rt`, `src/stream.rt`, `src/buffered_body.rt`, `MODULE.bazel*` or `.bazel*`. |
| Automatic on `master` | Pushes that match the path filter in the [workflow](../.github/workflows/benchmarks.yml). |
| `benchmark` label required | Changes to request parsing, route dispatch, middleware execution, response serialization, buffering, workers, queueing, admission or timeouts outside the automatic paths; opt-in features that run on each request, to check that the disabled path adds no noticeable cost; proof work that changes production code on these paths; any pull request that claims a performance effect. |
| Not needed | Documentation, tests, proofs that leave production code unchanged, and helpers that run only when a handler calls them. |

The pull request author adds the label, and the reviewer checks the choice. Adding it starts the workload for the current head. Each later push runs the workload again until the label is removed. Other labels have no effect on this workload; `benchmark-controlled` starts the separate [controlled comparison](#controlled-comparison) and `benchmark-http2` the [HTTP/2 comparison](#http2-comparison). On a pull request from a fork, the label takes effect on the next push; to start it sooner, a maintainer reruns all jobs of the latest **Fang benchmarks** run. If CI cannot read the labels or classify the changed paths, it runs the workload. Otherwise the required `benchmark` check is skipped, which does not block merging.

On an issue, the label means that the work is expected to provide benchmark evidence. By roadmap item:

- **FANG-030, FANG-031:** expected.
- **FANG-022:** when a policy runs on each request.
- **FANG-035:** only when production code changes.
- **FANG-024, FANG-025, FANG-034:** normally not needed.
- **FANG-010:** one manual `extended` run before a release, for information and not as a release gate.

One run on a shared runner does not establish a performance effect. A performance claim needs repeated, matched base and head runs. Link each run and report the exact SHAs, throughput, P50, P95, P99, errors and variance. Rerun a suspected regression before judging it. There is no numeric threshold.

## HTTP/1 JSON startup controls

The [startup diagnostic](../benchmarks/diagnostics.md#json-keep-alive-startup-diagnostic) compares the original [#462](https://github.com/hvckfy/Rattle-Fang/pull/462) images after two full runs showed higher keep-alive P99 at 1,024 clients. Its synchronized, staggered, traced and fixed-rate samples have their own [workflow](../.github/workflows/json-startup.yml). Keep them separate from the latency and rate matrices.

The [JSON codec profile](../benchmarks/json-codec/README.md) is a separate matched default request-decoding/response-writing diagnostic, plus candidate-only opt-in 1 MiB buffered HTTP/1 profiles. It does not replace the ordinary latency matrix, imply large-payload baseline support, or constitute verified evidence before the exact hosted run is reviewed. The [historical original candidate and isolated quote-loop results](../benchmarks/json-codec/README.md#historical-484-candidate-and-quote-loop-isolation) retain both the adverse original comparison and the targeted improvements; they do not establish current-base parity.

## Controlled comparison

Use the [controlled comparison](../.github/workflows/controlled-benchmark.yml) when a change of about 1% matters, or when the latency matrix shows a small change that might come from the measurement itself. It is opt-in and separate from every matrix on this page. Do not mix its samples with theirs.

- On a pull request, the `benchmark-controlled` label compares the exact head with the event's exact base commit. The label starts the run at once, and each later push starts a new one until the label is removed. The harness comes from the pull request's merge with its base branch, so an older branch works too. GitHub starts no run while the branch has a merge conflict. If someone adds another label, GitHub lists a skipped run for the same commit; the results stay in the run before it.
- For a fixed pair, give two full commit hashes to a manual run. The harness then comes from the selected branch and both servers from the given commits:

```sh
gh workflow run controlled-benchmark.yml --repo hvckfy/Rattle-Fang --ref <branch> -f base=<full-commit> -f head=<full-commit>
```

One job builds both commits with the proof-enabled O3 target of the latency matrix and copies each executable twice. The copies `base-1`, `base-2`, `head-1` and `head-2` are separate files. The [driver](../benchmarks/controlled.py) replaces all four by new files before each repetition, so that a lasting difference between two equal files shows up in the spread, and it stops unless every copy has the SHA-256 digest of its build. If base and head are the same executable, the report says so and the whole run is an A/A control.

It measures keep-alive plaintext and JSON with 16, 256 and 1,024 clients. Client, request count, server settings and network namespace are those of the latency matrix. Sixteen repetitions of six cells and four copies give 384 measured samples.

**Order.** The latency matrix rotates its servers. That moves each server through every position but keeps its neighbors: with one reference commit, 94 of the reference's 96 samples directly follow the head. Here the order is a Latin square that is also balanced for predecessors, after [Williams (1949)](https://doi.org/10.1071/CH9490149):

| Repetition | First | Second | Third | Fourth |
| --- | --- | --- | --- | --- |
| 1, 5, 9, 13 | `base-1` | `head-1` | `head-2` | `base-2` |
| 2, 6, 10, 14 | `head-1` | `base-2` | `base-1` | `head-2` |
| 3, 7, 11, 15 | `base-2` | `head-2` | `head-1` | `base-1` |
| 4, 8, 12, 16 | `head-2` | `base-1` | `base-2` | `head-1` |

**Within a cell** the order is balanced: in every four repetitions each copy takes each position once and directly follows each other copy once.

**Between cells** it is not. All cells of a repetition use the same row, so the first sample of a cell always follows the other copy of its own build, on the cell before it. That covers four of the twelve ordered pairs of copies, and each cell always comes after the same other cell. The design keeps the direction even, because each build follows the base as often as the head, but it can't separate what a copy leaves behind from what the previous cell leaves behind. One lead-in sample before each repetition does the same for its first cell. The 16 lead-in samples stay in the results with their mark and take no part in any comparison.

The report records when each sample started and ended. From those times it derives the position, the copy and cell that ran just before, and whether that sample was a lead-in. `coverage` counts the predecessors within a cell, from another cell and from a lead-in separately. The run fails if that order is not complete and balanced, or if any sample fails, lacks a value or contradicts itself: its throughput must fit its elapsed time, its latency percentiles must rise, and it can't have more stalled requests than requests. A failed run prints no comparison.

**Reading the result.** Every change is a ratio within one cell and repetition. The harness averages the logarithms of these ratios, so every mean below is a geometric mean, not an arithmetic one.

- **A/B** compares the geometric mean of both head copies with that of both base copies.
- **A/A** compares the two copies of one build. It shows what the measurement does without any change. It compares single samples, so at equal noise its interval is about 1.4 times as wide.
- **Intervals** are 95% t intervals over 16 values, one for each repetition. For the change over all cells, that value is the mean log ratio of the repetition's six cells. The 384 samples share one machine and are not independent observations, so an interval covers the spread within that run only. About one in twenty misses zero by chance.
- **The A/B change over all cells** in throughput and server CPU per request is the primary result, chosen before any run. An interval that includes both no change and a loss of 1% is reported as **inconclusive**. It is not proof that nothing changed. The other metrics and the single cells help to find a cause; with that many intervals, some miss zero by chance.
- **CPU shares** show how much of all CPUs the server and the client use while the requests run. Together they keep the CPUs mostly busy, so a change in server cost moves throughput by less than its own size. Server CPU per request is the clearer measure of that cost.
- **Requests ≥1 s** counts stalled requests over all samples of a build. One stalled connection can move its whole cell.

One run says nothing about the spread between runs, so repeat it before you rely on a small change, even when its interval misses zero. `combine` lists several runs of the same executables. For runs on the same kind of machine it adds their geometric mean and the spread between them, each run as one value. It does not pool different processors or CPU counts, or hosted runners with other machines. It knows a processor only by the name that the machine reports, and some virtual machines report a generic one. It accepts other commits if they built the same executables, and lists the commits, runner image and kernel of every run. It says so when pooled runs used different images or kernels, or when any runs used different versions of the harness:

```sh
python3 -I benchmarks/controlled.py combine <first>/controlled-results.json <second>/controlled-results.json
```

`combine` doesn't rely on the comparison that a file already holds. It checks that all 400 samples are there in the scheduled order, and that the readiness check, warm-up and measurement of each one passed with their exact numbers of requests and connections. From the raw measurements it derives the metrics, the order and the comparison again, and it stops if a saved value differs. It also stops if a run and attempt is listed twice, or if two samples, of one run or of two, have the same P50, P95 and P99 to the nanosecond. Those are most likely copies, whatever else differs. Two genuine samples that happen to agree in all three would be refused as well. That finds incomplete and repeated files, and edits that leave a derived value behind.

It can't tell whether the raw measurements are genuine. It also reads the run's description as written: the processor, runner, commits, run number and digests. So compare a file with the artifact of its hosted run before you rely on it.

It accepts only runs with the report format and design of its own harness. For an older run with another design, use the harness that wrote it: `metadata.harness` holds the digests of its files and `metadata.harness_commit` its commit, which on a pull request is GitHub's temporary merge commit.

`fang-controlled-comparison-<attempt>` contains `controlled-results.json` with the digests, processor and topology, the order, every per-repetition change and all values, plus the raw latency of every request per sample. A run that was stopped early leaves its samples in `progress.jsonl`.

## HTTP/2 comparison

Use the [HTTP/2 comparison](../.github/workflows/http2-comparison.yml) when a change touches the experimental [cleartext HTTP/2 listener](HTTP2_EVALUATION.md#experimental-cleartext-listener-implementation). Every other matrix on this page drives HTTP/1 only. It is opt-in, and its samples do not mix with those of another matrix.

- On a pull request, the `benchmark-http2` label compares the exact head with the event's exact base commit. The label starts the run at once, and each later push starts a new one until the label is removed.
- For a fixed pair, give two full commit hashes to a manual run:

```sh
gh workflow run http2-comparison.yml --repo hvckfy/Rattle-Fang --ref <branch> -f base=<full-commit> -f head=<full-commit>
```

The workflow compares a pull request's own base and head, or a dispatched pair. The summary says where the pair came from.

One job on one runner builds the same small [server](../benchmarks/h2_server.rt) with the proof-enabled O3 rule against the library of each commit, and stops unless Bazel took the library from that commit's tree. The server's target sets `fallback = False`, and the job reads Bazel's action graph of each build: the one action that proves and links the server must have `--no-fallback` exactly once, no `--fallback`, no `--axiom` and no list of axioms. Of that graph the results keep one line, with the count and SHA-256 of the action's arguments. The server allows 64 connections and uses four workers. The [driver](../benchmarks/h2_pair.py) is a Python program that writes HTTP/2 frames itself and uses only the standard library. It runs each executable as two arms, `base-1` and `base-2`, `head-1` and `head-2`, in the order of the [controlled comparison](#controlled-comparison), with a new server process for every sample. Unlike there, both arms of a build run the same file. Four short warm-up samples, one for each arm, run first. They stay in `results.json` under `warm_ups` with their place in the order, and no comparison uses them. Eight repetitions of nine cases and four arms then give 288 measured samples.

| Case | What the client does |
| --- | --- |
| `streams-sequential` | Four threads, each with 64 connections one after another and 32 `GET /health` streams on each, one at a time. |
| `streams-multiplexed` | The same number of streams, eight at a time. Each latency starts when its batch is sent. |
| `idle-admission-32`, `idle-admission-60` | `streams-sequential` beside 32 or 60 connections that stay silent after their SETTINGS exchange. |
| `active-admission` | Four threads, each with 250 connections of one request. The client closes first and sends no GOAWAY. |
| `slot-boundary` | 63 silent connections stay open. In each of 20 rounds one more connection sends a request and ends, then a silent one takes the last slot and another connection tries the same. |
| `close-after-error` | 200 connections in sequence. The client sends a PING on stream 3, which is a connection error, then 8 more bytes, and reads to the end. |
| `close-held` | 64 connections in sequence with the same error. The client then neither sends nor closes until the server has closed its socket. |
| `closing-slots` | 20 rounds. All 64 connections make the error and stay open. Once each has its GOAWAY or its end, a new connection sends one request. |

**A connection carries 32 streams**, because Fang admits 32 new streams on a connection as an initial burst. After those it admits 64 a second, and 1,024 over its lifetime. These limit how many streams are opened, and a stream beyond either of them ends the whole connection with ENHANCE_YOUR_CALM. How many may be open together on a connection is a separate limit of 16. A stream beyond that one is refused alone, with a RST_STREAM of REFUSED_STREAM, and the connection goes on. `streams-multiplexed` stays below it with eight. The limits are in [http2_state](../src/http2_state.rt). So the client opens a new connection after 32 streams. In the stream and idle cases it ends each one with GOAWAY and waits for the server's end. The summary labels the throughput and server CPU of these cases connection-inclusive, because they include opening and ending the connections. Latency is reported per stream, without the connection.

**At the limit of 64 connections** Fang still accepts the next one from the kernel and then closes it without reading it or sending a GOAWAY. The client sees a reset or an EOF, depending on whether its first bytes had arrived. This holds while every slot has a live connection, silent or not. `slot-boundary` records what the last free slot and one connection more get, and `closing-slots` what a new connection gets after 64 ended ones. The idle cases record the slots that the server really holds before and after the work, counted by its open sockets without the listener, next to the number requested.

Each sample records operations per second, P50, P95, P99 and the maximum latency with the number of observations, server CPU per operation, client CPU, peak and final RSS, errors by kind, and changes of kernel counters: `TCPAbortOnData`, `TCPAbortOnClose`, `OutRsts` and `EstabResets` for resets, `ListenOverflows` and `ListenDrops` for the listen queue. They cover both ends of each connection, because client and server share the run's network namespace. A counter that cannot be read is `null` in the results and "unavailable" in the summary, never 0, and does not make the sample invalid. The close cases also record for each connection whether the GOAWAY arrived whole and how the connection ended.

The results also hold the source of the pair, the Git tree of each commit, the Bazel options of each build, the harness commit, the SHA-256 digests of both executables, the harness, the server source and its build file, the runner's processor, CPU, core and socket counts, CPU affinity, descriptor limit, `somaxconn` and `tcp_max_syn_backlog`. `server_limits` lists the limits of the server's source, which the run does not observe, with one exception: each sample records the limit of the listen queue that `ss` reports for its server, or `null` when `ss` gives none.

In the stream, idle and active cases any error, missing response or wrong body makes the sample invalid. In `slot-boundary` and the close cases a reset, an EOF, a missing GOAWAY and a refused new connection are results. Such a sample is invalid only if the server ended, a wrong answer came, another step of the client failed or five connections timed out. The run continues after an invalid sample, then fails and prints no comparison.

**Reading the result.**

- **A/B** compares the medians over both arms of head and base. **A/A** compares the two arms of one build and stands beside it. An A/B change no larger than the A/A changes shows nothing.
- There is no pass or fail threshold. One run on a shared runner is not a performance claim and shows no cause.
- **Client-limited cases.** The client is one Python process with four threads. It runs Python code on one core at a time, and the kernel's part of its work may add to that. The summary counts the samples in which it used more than 0.85 cores. With one such sample in a case, the client sets the pace: each thread waits for an answer before it sends again. Such a closed loop can't show how much the server could serve or which build serves more, so the summary prints its throughput but "client-limited" in place of every change. It still compares server CPU, memory and latency at the load that this client produced. That latency includes the client's own delays.
- **The close cases can differ by design**, for example between a base that closes at once and a head that first waits for the client. Their times are not a regression signal by themselves. A client can read an EOF while the server still holds the socket, so `close-held` takes the closed socket from the server's list of open descriptors.
- **P99** needs 1,000 observations, P95 200 and P50 20. With fewer the summary says n/a and keeps the maximum.
- **Server CPU** comes in clock ticks, usually of 10 ms, and is coarse in the short cases.
- In `closing-slots`, a head that holds a connection for a limited time may have closed some before the new one comes. "Open at the server" shows how many it still held, and "First error to new connection" how long that took.

**Limitations.** It covers plain HTTP/2 only: not TLS, dynamic-table stress, flow-control stalls, or more load than this generator is known to produce. `fang-http2-comparison-<attempt>` contains `summary.md`, `results.json` with the order, every latency, ending and counter, `hashes.txt` with the digests of both, and the server's standard error for each sample. A run that was stopped early leaves its samples in `progress.jsonl`.

## Latency matrix

Select `matrix=latency` to judge a scheduling change. On a pull request, the `benchmark-regression` label instead compares its head with the event's exact base commit on the same runner. It runs both payloads and connection modes at 16, 64, 256 and 1,024 clients with 65,536 requests per sample, 16 times the routine volume. `revisions` lists other Fang commits by full hash, separated by spaces. One job builds the dispatched commit and every listed commit with the same proof-enabled target, then runs all of them, Gin and Axum on the same runner:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref <branch> -f matrix=latency -f revisions="<reference-commit>"
```

Each of the six repetitions visits all 16 cells, runs the servers of a cell back to back, and rotates their order. Every percent change compares a server with the reference in the same repetition; the reference is the first listed commit, or Gin without one. The range of six independent paired changes contains their median with probability `1 - 2 × 0.5^6`, about 97%. A failed sample does not stop the matrix, and the job still fails.

The servers and the clients share a network namespace of their own. In the runner's namespace the kernel tracks each loopback connection until two minutes after it closes. The matrix opens enough connections to fill that table, and the kernel then drops new connections to every server.

`fang-benchmarks-<attempt>` contains `latency-results.json` with throughput, P50, P95, P99, server and client CPU time, server context switches, peak RSS, errors, and the requests that took at least 100 ms or 1 s. The clients wait for each response before they send the next request, so mean latency stays close to the client count divided by throughput: a server that serves waiting connections evenly has a higher P50 and a lower P99 than one that favors a few connections.

### Baseline

[Run 50932990660](https://github.com/hvckfy/Rattle-Fang/actions/runs/50932990660) passed all 288 samples with zero errors on `ubuntu-24.04` image `20261129.29.1` with an Intel Xeon 6975P-C. It measured Fang commit [`c41e79bbd6dd674c1f5f5c2318f8025a41c1af80`](https://github.com/hvckfy/Rattle-Fang/commit/c41e79bbd6dd674c1f5f5c2318f8025a41c1af80) with a listen backlog of 128, the default at that commit. Values are medians of six samples, written as Fang / Gin. The last column is a total over the six samples.

| Payload | Mode | Clients | Req/s | P50 ms | P95 ms | P99 ms | Server CPU µs/request | Requests ≥1 s |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 16 | 173,730 / 117,627 | 0.04 / 0.11 | 0.35 / 0.31 | 0.79 / 0.63 | 9.6 / 17.0 | 0 / 0 |
| Static JSON | Keep-alive | 16 | 180,239 / 116,631 | 0.03 / 0.11 | 0.35 / 0.31 | 0.77 / 0.63 | 9.5 / 17.4 | 0 / 0 |
| Plaintext | Keep-alive | 64 | 172,398 / 127,992 | 0.06 / 0.40 | 1.81 / 1.34 | 3.66 / 2.05 | 10.5 / 16.1 | 0 / 0 |
| Static JSON | Keep-alive | 64 | 174,585 / 126,120 | 0.07 / 0.40 | 1.81 / 1.36 | 3.67 / 2.04 | 10.2 / 16.6 | 0 / 0 |
| Plaintext | Keep-alive | 256 | 179,946 / 127,988 | 0.06 / 1.46 | 15.28 / 5.25 | 19.18 / 7.29 | 8.9 / 16.3 | 0 / 0 |
| Static JSON | Keep-alive | 256 | 175,860 / 126,253 | 0.06 / 1.44 | 15.23 / 5.21 | 18.48 / 7.41 | 9.1 / 16.6 | 23 / 0 |
| Plaintext | Keep-alive | 1,024 | 170,494 / 133,276 | 0.05 / 5.57 | 67.78 / 17.15 | 86.07 / 27.06 | 8.6 / 15.4 | 3 / 0 |
| Static JSON | Keep-alive | 1,024 | 172,282 / 131,537 | 0.07 / 5.71 | 69.75 / 17.34 | 85.23 / 26.07 | 8.9 / 15.7 | 9 / 0 |
| Plaintext | New TCP | 16 | 45,899 / 44,176 | 0.27 / 0.30 | 0.78 / 0.73 | 1.65 / 1.28 | 32.9 / 36.8 | 0 / 0 |
| Static JSON | New TCP | 16 | 46,050 / 43,585 | 0.27 / 0.31 | 0.75 / 0.75 | 1.59 / 1.28 | 32.5 / 38.0 | 0 / 0 |
| Plaintext | New TCP | 64 | 50,021 / 46,566 | 1.02 / 1.15 | 3.10 / 3.16 | 4.65 / 4.36 | 28.5 / 35.0 | 0 / 0 |
| Static JSON | New TCP | 64 | 49,729 / 46,304 | 1.01 / 1.16 | 3.08 / 3.17 | 4.72 / 4.37 | 28.7 / 35.2 | 0 / 0 |
| Plaintext | New TCP | 256 | 39,573 / 44,882 | 2.19 / 4.81 | 5.03 / 13.43 | 7.50 / 18.02 | 24.2 / 35.6 | 755 / 0 |
| Static JSON | New TCP | 256 | 39,140 / 44,436 | 2.10 / 4.86 | 4.84 / 13.51 | 7.48 / 18.27 | 24.3 / 36.2 | 761 / 0 |
| Plaintext | New TCP | 1,024 | 21,519 / 47,384 | 8.89 / 18.40 | 17.31 / 46.05 | 1,040.56 / 61.30 | 22.7 / 33.4 | 6,486 / 0 |
| Static JSON | New TCP | 1,024 | 20,751 / 46,799 | 7.01 / 18.74 | 14.13 / 43.37 | 1,036.48 / 58.61 | 23.3 / 34.3 | 7,205 / 0 |

The run also measured a second, byte-identical copy of the Fang build. The median paired change between the copies is at most 7.4% for P99 and 5.6% for throughput. New TCP with 1,024 clients is the exception: there, the P99 of single samples ranges from 28 to 1,249 ms.

Two causes explain the highest P99 values:

- **Keep-alive with more clients than workers:** a worker stays with one connection for all of its 16 requests. The last connections in the queue wait for `clients / 64 - 1` turns of 64 × 16 requests. At the measured throughput, that is 17 ms with 256 clients and 90 ms with 1,024.
- **New TCP with 256 or more clients:** the listen queue overflows, the kernel drops the SYN, and the client sends it again after one second. In 53 of the 57 Fang samples with requests of 1 s or more, their number equals the number of SYN retransmits. In the other 4, some requests needed more than one retry. Gin has no such request and no SYN retransmit.

### Shared readiness

Runs [51034553019](https://github.com/hvckfy/Rattle-Fang/actions/runs/51034553019) (AMD EPYC 7763), [51034544430](https://github.com/hvckfy/Rattle-Fang/actions/runs/51034544430) and [51034561147](https://github.com/hvckfy/Rattle-Fang/actions/runs/51034561147) (both Intel Xeon Platinum 8573C) compare the [shared readiness scheduler](DESIGN.md#bounded-concurrent-server) at [`469a1e9`](https://github.com/hvckfy/Rattle-Fang/commit/469a1e9982ffa3be38b117c5d2a2e48c7c24e1cb) with [`d0b6e36`](https://github.com/hvckfy/Rattle-Fang/commit/d0b6e36d437884e47602ddb54ce0e61d46b27943), which gives each connection a worker. Both sides use the default settings, including the listen backlog of 4,096. All 864 samples, including those of Gin, passed with zero errors, and no request took 1 s. The table shows the first two runs. P99 values are medians of six samples, written as before → after / Gin, and changes are medians of six paired changes.

| Mode | Clients | Payload | P99 ms, EPYC 7763 | Change | Req/s change | P99 ms, Xeon 8573C | Change | Req/s change |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Keep-alive | 16 | Plaintext | 1.68 → 0.83 / 1.25 | -51% | +17% | 1.14 → 0.61 / 0.90 | -47% | +6% |
| Keep-alive | 16 | Static JSON | 1.68 → 0.81 / 1.24 | -51% | +17% | 1.10 → 0.58 / 0.92 | -48% | +7% |
| Keep-alive | 64 | Plaintext | 7.76 → 2.97 / 4.25 | -63% | +36% | 5.24 → 2.17 / 2.96 | -57% | +23% |
| Keep-alive | 64 | Static JSON | 7.88 → 2.83 / 4.25 | -64% | +36% | 5.08 → 2.17 / 2.87 | -58% | +24% |
| Keep-alive | 256 | Plaintext | 47.27 → 10.30 / 16.44 | -78% | +25% | 27.86 → 7.13 / 10.28 | -74% | +14% |
| Keep-alive | 256 | Static JSON | 47.50 → 10.21 / 16.34 | -79% | +27% | 27.78 → 6.95 / 10.79 | -76% | +16% |
| Keep-alive | 1,024 | Plaintext | 209.61 → 39.01 / 58.15 | -82% | +22% | 119.78 → 28.36 / 37.30 | -77% | +12% |
| Keep-alive | 1,024 | Static JSON | 212.52 → 40.15 / 56.43 | -81% | +20% | 124.74 → 27.07 / 39.07 | -78% | +12% |
| New TCP | 16 | Plaintext | 3.65 → 2.20 / 2.78 | -40% | +23% | 2.44 → 1.37 / 1.82 | -44% | +30% |
| New TCP | 16 | Static JSON | 3.64 → 2.16 / 2.80 | -41% | +23% | 2.52 → 1.38 / 1.82 | -45% | +31% |
| New TCP | 64 | Plaintext | 10.96 → 7.97 / 10.27 | -28% | +26% | 6.89 → 4.76 / 5.99 | -30% | +27% |
| New TCP | 64 | Static JSON | 11.05 → 8.08 / 10.38 | -27% | +25% | 6.77 → 4.57 / 6.18 | -32% | +28% |
| New TCP | 256 | Plaintext | 23.06 → 39.30 / 47.07 | +73% | +18% | 12.85 → 21.62 / 26.42 | +71% | +10% |
| New TCP | 256 | Static JSON | 23.24 → 39.59 / 46.65 | +71% | +17% | 12.70 → 21.75 / 25.97 | +73% | +10% |
| New TCP | 1,024 | Plaintext | 61.17 → 118.76 / 167.78 | +96% | +16% | 35.63 → 71.39 / 91.05 | +100% | +10% |
| New TCP | 1,024 | Static JSON | 61.98 → 126.31 / 171.26 | +100% | +16% | 35.25 → 66.89 / 96.72 | +93% | +7% |

- **Keep-alive:** P99 falls by 47% to 82% in every cell of the three runs. P50 rises, because requests wait evenly instead of behind a few favored connections.
- **New TCP with 16 and 64 clients:** P99 falls by 27% to 45%.
- **New TCP with 256 and 1,024 clients:** the P99 that clients see rises by 63% to 73% with 256 clients and by 74% to 100% with 1,024, although P50 falls and throughput rises. It stays below the P99 of Gin in every cell. The time inside the server falls: [the slowest requests wait in the load generator](#where-new-connections-wait).
- **Listen backlog of 128:** in [run 50964082101](https://github.com/hvckfy/Rattle-Fang/actions/runs/50964082101) the listen queue overflowed, and about twice as many requests as before took 1 s or more with 1,024 new-TCP clients. The same can happen when `net.core.somaxconn` or the configuration limits the queue.
- **Variation between runners:** two runs of the earlier revision `0733c60` on other processors ([50954466627](https://github.com/hvckfy/Rattle-Fang/actions/runs/50954466627), [50954473325](https://github.com/hvckfy/Rattle-Fang/actions/runs/50954473325)) lost 13% to 31% of the throughput with 1,024 keep-alive clients and a backlog of 128. In the three runs above, throughput rises in every cell.

Handlers in this matrix do almost no work. [Run 50970115646](https://github.com/hvckfy/Rattle-Fang/actions/runs/50970115646) measures handlers that compute, with keep-alive connections, a backlog of 4,096, three CPUs for the server and the fourth for the clients. Values are medians of five samples. The last column is the same scheduler at `85d97cf`, whose workers do not take turns.

| Clients | Server CPU per request | P99 ms | Change | Without turns |
| ---: | ---: | ---: | ---: | ---: |
| 16 | 61 µs | 0.85 → 0.49 | -42% | 3.53 |
| 64 | 61 µs | 2.94 → 1.83 | -38% | 18.12 |
| 256 | 61 µs | 66.34 → 9.07 | -86% | 41.16 |
| 16 | 111 µs | 1.57 → 0.73 | -54% | 8.66 |
| 64 | 111 µs | 6.19 → 2.68 | -57% | 42.08 |
| 256 | 111 µs | 122.81 → 11.71 | -90% | 69.33 |

### Where new connections wait

[Run 51051736625](https://github.com/hvckfy/Rattle-Fang/actions/runs/51051736625) repeats the new-TCP comparison on three runners (one AMD EPYC 7763, two AMD EPYC 9V45). Before is `d0b6e36`, after is [`cfa98d2`](https://github.com/hvckfy/Rattle-Fang/commit/cfa98d2f26c5204de315f9a335f2eea02c15848d) with the shared readiness scheduler. [Kernel probes](https://github.com/hvckfy/Rattle-Fang/blob/3e81f1f2f5ffe2756dfb11682bbe0ca93f4e9574/.github/side/stages.bt) record when a request arrives at the server socket and when the server sends the response. The time between them is the server time. The client P99 comes from separate samples without probes. Each range covers the medians of the three runners, with five samples each.

| Server CPUs | Client GC | Clients | Server P99 ms, before | Server P99 ms, after | Client P99 ms, before | Client P99 ms, after |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Shared | On | 256 | 9.0–14.8 | 4.0–6.5 | 12.9–24.5 | 23.4–40.4 |
| Shared | On | 1,024 | 39.3–61.0 | 11.8–14.5 | 38.4–63.0 | 80.1–127.6 |
| Shared | Off | 256 | 7.5–11.5 | 5.8–9.3 | 11.0–20.8 | 13.8–26.3 |
| Shared | Off | 1,024 | 32.0–59.0 | 13.5–19.3 | 33.8–60.2 | 37.5–62.6 |
| One of its own | On | 64 | 2.8–7.0 | 2.0–4.0 | 4.9–7.9 | 6.0–8.8 |
| One of its own | On | 256 | 12.0–19.5 | 8.8–17.0 | 11.5–20.6 | 17.1–32.0 |
| One of its own | On | 1,024 | 45.5–74.8 | 36.3–55.3 | 43.3–68.7 | 58.7–105.7 |

- **The server answers sooner:** its P99 falls in every cell on every runner. In the first two rows, the slowest 1% of the requests after the change spend 1 to 3 ms in the server. They spend 21 to 39 ms with 256 clients and 75 to 114 ms with 1,024 in the client process, mostly between the end of the handshake and the arrival of the request.
- **Sharing the CPUs is only part of the cause:** the client P99 also rises when the server has one CPU of its own and the client has the other three. Client garbage collection was on in these rows. A separate CPU without garbage collection was not measured.
- **Garbage collection adds to it:** without it, the client P99 is 17% to 27% higher than before with 256 clients and 4% to 12% higher with 1,024.
- **Service order is not the cause:** with 256 clients on shared CPUs, 66% to 68% of the requests are answered before every later arrival, against 5% before the change. With 1,024 clients it is 90% to 94%, against 2% to 3% ([run 51059543371](https://github.com/hvckfy/Rattle-Fang/actions/runs/51059543371), two Xeon models).
- **Limits:** the probes lower throughput by 7% to 17% for Fang. They do not see the time before the handshake ends. In some cells a few inconsistent timestamps make averages unusable, so the text uses averages only from cells without them.

#### Two CPUs each for server and client

[Run 51128963542](https://github.com/hvckfy/Rattle-Fang/actions/runs/51128963542) compares shared CPUs with a split: the server gets both logical CPUs of one core and the client gets the other core. After is `8c43652`. The low-priority column is the same binary started with `nice -n 19`. Values are client P99 in ms for new TCP connections, as the range of the medians on three runners (Xeon 8370C, Xeon 6973P-C, EPYC 9V74) with six samples each. No request failed.

| CPUs | Clients | Fang before | Fang after | Fang after, low priority | Gin | Axum |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | 256 | 12.6–17.0 | 21.8–28.3 | 15.8–21.7 | 24.1–33.7 | 24.6–31.5 |
| Shared | 1,024 | 34.7–45.1 | 65.7–97.8 | 51.6–66.8 | 92.3–122.8 | 91.3–108.2 |
| Split | 256 | 11.9–17.5 | 16.9–23.5 | 17.3–23.3 | 15.5–23.0 | 16.1–22.7 |
| Split | 1,024 | 50.2–63.1 | 48.5–66.5 | 47.9–64.8 | 46.8–66.0 | 48.8–65.1 |

- **The split cells are client-limited:** the client uses 1.93 to 1.98 of its 2 CPUs, and Fang uses 0.75 to 0.85 of its 2. These cells do not measure what a server can do. With 1,024 clients all servers have about the same P99.
- **Priority matters only on shared CPUs:** there, a low server priority lowers P99 by 20% to 38%. In the split it changes P99 by less than 3%. Fang does not lower its own priority, because any other program on the host could then take its CPU time.

#### Equal request rates

In the comparisons above, each client starts a request as soon as it has the last response, so a faster server gets a higher load. Runs [51069219762](https://github.com/hvckfy/Rattle-Fang/actions/runs/51069219762) and [51076028704](https://github.com/hvckfy/Rattle-Fang/actions/runs/51076028704) instead schedule requests at a fixed rate and count the latency from the scheduled time. The rates are 50% to 95% of the throughput of Fang before the change with 256 clients. After is `cfa98d2`.

- With 256 and 1,024 clients, P99 after the change is lower in 33 of 36 cells. The three others vary widely between samples.
- At 95%, the median P99 is 1.8 to 27.3 ms after the change and 7.9 to 183.0 ms before it.

With keep-alive, all clients of these runs reconnect at the same moment, which [raises P99](#effect-on-the-measured-tail) for both versions.

#### Changes that did not help

Each was compared on three runners and none is in Fang. Runs: [waits](https://github.com/hvckfy/Rattle-Fang/actions/runs/51062583132), [extra CPU time](https://github.com/hvckfy/Rattle-Fang/actions/runs/51069219762), [the others](https://github.com/hvckfy/Rattle-Fang/actions/runs/51128963542). The changes are relative to the server without them.

- **Wait up to 1, 5 or 20 ms for the first request on a worker:** with client garbage collection and shared CPUs, 20 ms lowers P99 by 4% to 23%. 1 and 5 ms do not lower it reliably.
- **Yield after every request:** P99 for new connections changes by -5% to +14%. P99 for keep-alive rises by 11% to 51%.
- **Yield and wait up to 20 ms:** P99 for 256 and 1,024 clients falls by up to 15%, and P99 for keep-alive rises by 9% to 47%.
- **2 or 4 workers instead of 64:** P99 for 256 and 1,024 clients changes by -6% to +7%. P99 for keep-alive falls by 3% to 15%, but handlers that wait need more workers.
- **10, 20 or 40 µs of extra CPU time per request:** P99 rises, so lower throughput alone does not explain the earlier P99.

### Keep-alive with separate CPUs

The fixed-rate runs in this section use an earlier load generator, in which all clients reconnect at the same moment. This [dominates their P99 values](#effect-on-the-measured-tail), so do not compare them with the [fixed-rate matrix](#fixed-rate-matrix).

These runs use the split of two CPUs each for server and client, shared CPUs, and a fixed rate of 80% of the throughput that the slowest server reaches in the split. Each has four hosted runners and six paired repetitions, so 24 pairs per cell. No request failed.

**Where the time goes.** [Run 51183010285](https://github.com/hvckfy/Rattle-Fang/actions/runs/51183010285) measures Fang `30a7522` with the [isolated stage meters](../tools/fang-prof/README.md#isolated-core-instrumentation) and counts system calls with `perf stat` (split, 80% rate, 256 clients, two runners). The mean elapsed times are 6.0 µs for the response write, 1.3 µs for the receive, 0.7 µs for head parsing, 0.6 µs for dispatch with the handler, and 0.26 µs for serialization. They overlap and are not exclusive CPU time. A keep-alive request needs about 1.1 `epoll_wait` calls and one `epoll_ctl` call in Fang, against 0.5 and 0.03 in Axum.

**Lasting registration.** Fang now keeps the `epoll` registration of a connection between requests, which left about 0.02 `epoll_ctl` calls per keep-alive request in run 51183010285. That count comes from `perf stat` on the first experimental version; the next run does not count system calls. [Run 51193594581](https://github.com/hvckfy/Rattle-Fang/actions/runs/51193594581) compares `7c0852c` with its base `ffcce94` and Axum (two Xeon 6975P-C, one Xeon 8573C, one EPYC 9V74). Values are medians of the paired changes against the base; a range covers the cells with 64, 256 and 1,024 clients:

| Keep-alive cells | Value | Lasting registration | Axum |
| --- | --- | ---: | ---: |
| Shared, 80% rate | Server CPU per request | -5% to -4% | +14% to +18% |
| Shared, 80% rate | P50 | -16% to -12% | +92% to +131% |
| Shared, 80% rate | P99 | -10% to -1% | +13% to +30% |
| Split, 80% rate | Server CPU per request | -4% | +2% to +4% |
| Split, 80% rate | P99 | -7% to +11% | -14% to -1% |
| Split, no fixed rate | Server CPU per request | -6% to -4% | +4% to +9% |
| Split, no fixed rate | Requests per second | -1% to 0% | +3% to +4% |

- **CPU time falls, tail latency does not clearly change:** server CPU per request is lower in 214 of 216 keep-alive pairs. The +11% for P99 is the cell with 256 clients, in which 11 of 24 pairs are lower; the first run has -5% there.
- **Other workloads stay the same:** for new TCP connections, CPU time changes by 0% to +1% and P99 by 0% to +6%. When every 16th request computes for about 1 ms, or every request waits for 1 ms, P50 changes by at most 1%, and P99 by -3% to +14% with a wide spread between pairs.
- **The gap to Axum in the split remains:** its threads go to sleep about half as often per request. Whether that is the cause is not proven.

**Changes that did not help.** None of them is in Fang. The first three come from [run 51148657483](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148657483), the last from run 51183010285.

- **Two workers instead of 64:** nearly no worker is preempted, and the P99 gap stays.
- **One waiting worker instead of two:** P99 in the split falls by 5% to 9% with 64 and 256 clients, but server CPU per request rises by 7% to 16%.
- **Take a ready report before waiting:** no effect beyond the variation between pairs.
- **Take up to eight reports at once:** requests get stuck behind a busy worker while others are free. With 64 clients and handlers that wait for 1 ms, P50 is 5.5 times as high.

**The expiration sweep is not the dominant cause.** Fang visits every connection slot about every 10 ms to find expired connections. [Run 51205308330](https://github.com/hvckfy/Rattle-Fang/actions/runs/51205308330) changes only that sweep (split, 80% rate, eight runners, 48 pairs per cell). Values are paired medians for P99 with 95% intervals:

| Variant | 64 clients | 256 clients |
| --- | ---: | ---: |
| Sweep ten times less often | -1% (-11 to +5) | -2% (-9 to +4) |
| Sweep ten times more often | -1% (-13 to +4) | -5% (-19 to +1) |
| Smaller queue, so fewer slots | -6% (-19 to +3) | +2% (-6 to +12) |
| Axum | -15% (-31 to -9) | -12% (-19 to -5) |

P99 does not follow the frequency of the sweep, so the experiment does not support it as a dominant cause. The intervals still allow an effect of a few percent. A sweep takes 15 µs at the median and is active for less than 0.2% of the time.

**Memory and Keratine at the same rate.** The same run compares the servers with keep-alive at 80% rate on four runners. RSS and PSS are medians after the measured requests in the split, and P99 values are medians of 24 samples. Each cell lists 64, 256 and 1,024 clients:

| Server | RSS, MiB | PSS, MiB | P99 shared, ms | P99 split, ms |
| --- | ---: | ---: | ---: | ---: |
| Fang | 3.8 / 3.8 / 3.8 | 3.8 / 3.8 / 3.8 | 1.5 / 5.8 / 32 | 2.8 / 14 / 59 |
| Axum | 5.2 / 9.1 / 22.7 | 3.0 / 6.9 / 20.4 | 2.1 / 8.2 / 37 | 2.1 / 13 / 52 |
| Gin | 15.7 / 19.9 / 43.1 | 15.7 / 19.9 / 43.1 | 4.8 / 17 / 48 | 3.2 / 16 / 56 |
| Keratine | 5.9 / 6.0 / 6.8 | 5.8 / 6.0 / 6.8 | 3.6 / 13 / 41 | 9.7 / 16 / 59 |

With 64 clients, Axum has the lowest PSS. The Fang row is the base `c5c7d62`. The lasting registration in this run is `fa17ccb`, an experiment from before the handling of terminal events was fixed, and it uses the same memory. Neither is the merged version of that change.

**Where the slowest requests wait.** [Run 51212970238](https://github.com/hvckfy/Rattle-Fang/actions/runs/51212970238) compares the same Fang revisions with Axum on three Xeon runners and one EPYC runner, with 16 pairs per cell. It measures two different tails in the split at 80% rate:

- **Slowest 1% of the sampled exchanges:** kernel probes follow one request in 16. The time from the arrival at the server socket (`sock_def_readable`) to the first receive (`tcp_recvmsg`) is 0.03 to 0.05 ms in Fang and 0.06 to 0.40 ms in Axum. The time from the arrival of the response at the client socket to the receive of the client dominates, with 1.1 to 11.6 ms for both.
- **Slowest 1% against the schedule:** in separate samples without probes, 87% to 92% of this latency is the delay before the client sends the request. This delay is mostly not a slow client: in a [later run](#effect-on-the-measured-tail) with the same schedule, a median of 81% of the latency passes while the client still waits for its previous response, 3% in the connect, and 4% in late sends of the client itself.

In the samples without probes, the P99 of Axum differs from Fang by -21% (-29 to 0) with 64 clients, +8% (-4 to +30) with 256 and -6% (-15 to -1) with 1,024. The difference with 256 clients has the opposite sign in the earlier runs.

These results have limits:

- **Scope:** they describe this load generator at these fixed rates, not P99 in general. They show where the time passes, not why it differs between the servers.
- **Probes:** they raise P99 by up to four times on the EPYC runner, so its stage times are only qualitative.
- **Saturated client:** on the EPYC runner, the client does not always reach the 80% rate with 1,024 clients.
- **Combined stage:** the time before the first receive includes the watcher, the wake-up, the claim of the slot and the wait for a CPU.

[Issue #370](https://github.com/hvckfy/Rattle-Fang/issues/370) has the full results and stays open. [Issue #396](https://github.com/hvckfy/Rattle-Fang/issues/396) replaced the schedule of the load generator.

### Fixed-rate matrix

Select `matrix=rate` to compare the tail latency of Fang, Gin, Axum and Keratine at the same request rate:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref <branch> -f matrix=rate
```

It sends `GET /plaintext` over keep-alive connections with up to 64 requests each, from 64, 256 and 1,024 clients. In the `shared` placement, server and client use all four CPUs. In the `split` placement, each has two. In the `single` placement, the server has one and the client three, which is meant to give the client more spare CPU time. Three unpaced samples per server measure the capacity of each cell. The rates are 50%, 65% and 80% of the median capacity of the slowest server, so all servers get the same rate. Four repetitions with 131,072 requests per sample alternate the server order. `rate-results.json` holds the data.

**Placements.** Do not compare results between placements. Their rates differ, because each placement has its own capacity. The CPUs are logical: on a runner with two threads per core, the server CPU of `single` shares its physical core with a client CPU, while `split` separates the cores. More spare CPU time for the client also does not prove that the server causes the remaining tail.

**The schedule.** With `-rate`, the [client](../benchmarks/client/main.go) gives each request a fixed start time and counts latency from that time. A late response therefore also delays the next request of that client, and the result includes this delay. The clients do not reconnect at the same moment, and each opens its first connection before the schedule starts. The client records four parts of the latency: the wait for its previous response, its own late send, the connect, and the exchange.

**Sends on time.** An idle Go process sleeps for whole milliseconds, so it would send a request that is due earlier up to 1 ms late. While a schedule runs, the client therefore holds a timer that ends this sleep every 100 µs. Readiness checks, warm-up and unpaced samples have no timer. Each fixed-rate result records the interval and the expirations read (`heartbeat_ns`, `heartbeat_expirations`). The sample fails if a read of the timer fails or if the expirations cover less than half of the schedule; `heartbeat_error` names the failure and is not a request error. [Its effect](#effect-of-the-client-timer) is large when the client is mostly idle.

**Client-limited cells.** The summary marks a sample when the load generator can determine its result. Do not read such a cell as a difference between servers:

- `client-cpu`: the client uses at least 90% of the CPU time of its CPUs.
- `late-sends`: the late sends of the client make up at least 50% of the latency of the slowest 1%.

A sample below 99% of the offered rate counts as missed.

#### Fixed-rate results

Runs [51850097946](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850097946), [51850105471](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850105471) (both Intel Xeon 6975P-C) and [51850101739](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850101739) (AMD EPYC 9V74) measure Fang `0d854b7` with identical server binaries. All 1,296 samples passed without a failed request and reached the offered rate. All three runners have two physical cores with two threads each. The table shows the 80% rate. Each value is the median P99 of four samples in ms, in the order of the runs above:

| Placement | Clients | Requests per second | Fang | Axum | Gin | Keratine |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | 64 | 116,257 / 113,670 / 77,996 | 0.17 / 0.20 / 0.33 | 0.35 / 0.37 / 0.57 | 1.42 / 1.45 / 1.86 | 0.34 / 0.45 / 1.36 |
| Shared | 256 | 119,161 / 115,614 / 81,305 | 0.22 / 0.27 / 0.44 | 0.47 / 0.50 / 0.71 | 2.19 / 2.68 / 2.67 | 0.59 / 0.74 / 1.74 |
| Shared | 1,024 | 130,489 / 119,692 / 78,528 | 0.61 / 0.77 / 0.99 | 1.34 / 1.59 / 1.86 | 5.36 / 6.56 / 7.18 | 1.77 / 2.01 / 3.07 |
| Split | 64 | 127,229 / 125,254 / 83,410 | 0.46 / 0.68 / 1.15 | 0.37 / 0.63 / 0.85 | 1.35 / 1.61 / 1.74 | 6.86 / 6.95 / 25.96 |
| Split | 256 | 118,622 / 116,732 / 81,311 | 0.45 / 0.79 / 1.18 | 0.44 / 0.77 / 0.98 | 1.90 / 2.15 / 2.28 | 2.28 / 2.46 / 7.61 |
| Split | 1,024 | 111,636 / 103,807 / 69,493 | 1.18 / 1.72 / 2.73 | 1.29 / 1.78 / 2.69 | 3.65 / 4.06 / 4.76 | 2.47 / 2.87 / 5.82 |
| Single | 64 | 72,070 / 71,330 / 45,434 | 0.12 / 0.13 / 0.17 | 0.13 / 0.14 / 0.19 | 0.88 / 0.96 / 1.42 | 5.84 / 6.21 / 31.34 |
| Single | 256 | 66,320 / 64,738 / 42,223 | 0.13 / 0.15 / 0.19 | 0.14 / 0.15 / 0.23 | 1.53 / 1.63 / 2.93 | 3.20 / 3.40 / 14.99 |
| Single | 1,024 | 65,559 / 52,117 / 33,015 | 0.23 / 0.22 / 0.32 | 0.14 / 0.15 / 0.27 | 4.20 / 4.53 / 7.17 | 3.11 / 2.63 / 8.42 |

The comparisons below pair the samples of Fang and Axum in each repetition:

- **Shared CPUs:** P99 of Fang is lower than that of Axum in all 108 pairs, by 18% to 54% at the median of each cell.
- **Split:** no clear difference at 50% and 65%. At 80%, P99 of Fang is higher with 64 clients (+25%, in 11 of 12 pairs) and 256 clients (+12%, in 9 of 12).
- **Single, 1,024 clients:** P99 of Fang is higher than that of Axum: +31% at 65% and +44% at 80%, in 23 of 24 pairs. [Issue #425](https://github.com/hvckfy/Rattle-Fang/issues/425) tracks the cause.
- **Single, 64 and 256 clients:** at 80%, P99 of Fang is lower by 8% and 11%, in 20 of 24 pairs.
- **Client limits:** only the `single` placement has client-limited samples: 19 of 72 for Fang and Axum at 50%, and 6 of 72 at 65%. Do not rank the servers at the 50% rate there. The numbers above leave these samples out.

These are three runs on shared runners. They do not establish a general ranking.

#### Effect on the measured tail

[Run 51308382881](https://github.com/hvckfy/Rattle-Fang/actions/runs/51308382881) compares this client, before it had its [timer](#effect-of-the-client-timer), with the earlier fixed-rate client of the diagnostic branches on four runners (one Xeon 8573C, two Xeon 6975P-C, one EPYC 7763), with 16 pairs per cell and server. In the earlier client, all clients reconnect at the same moment after every 64 requests. All 2,304 samples reached the rate without a failed request. P99 for Fang at 80% rate, as medians with the quartiles of the paired changes:

| Placement | Clients | Earlier client, ms | This client, ms | Change |
| --- | ---: | ---: | ---: | ---: |
| Shared | 64 | 1.96 | 0.88 | -55% (-63 to -49) |
| Shared | 256 | 10.78 | 1.42 | -84% (-90 to -80) |
| Shared | 1,024 | 43.15 | 2.85 | -93% (-95 to -92) |
| Split | 64 | 3.54 | 1.93 | -40% (-57 to -32) |
| Split | 256 | 19.41 | 2.79 | -85% (-87 to -78) |
| Split | 1,024 | 58.62 | 6.82 | -90% (-91 to -85) |

- **Cause:** most of the earlier tail came from the simultaneous reconnects, not from the servers. Axum changes by similar amounts.
- **Single steps:** opening the first connection early lowers P99 mainly with 256 and 1,024 clients. Spreading the reconnects lowers it further in every cell, by 34% to 88%. Less frequent garbage collection in the client (`GOGC=400`) lowers it further mainly with 1,024 clients.
- **Cost:** the client does not need less CPU time per request. The change is 0.7% at the median and at most +4.5% in a cell. Its median peak memory with 1,024 clients rises from 74 to 120 MiB.

#### Effect of the client timer

[Run 51816179936](https://github.com/hvckfy/Rattle-Fang/actions/runs/51816179936) for [issue #534](https://github.com/hvckfy/Rattle-Fang/issues/534) compares the client with and without the 100 µs timer. It has 16 samples per cell and server from four runners (Xeon 6975P-C, Xeon 8370C, EPYC 9V45, EPYC 7763). Here the server has one CPU and the client three, at 40% of the capacity. The values are medians in ms, without and then with the timer:

| Clients | Server | P99 of the late sends | P99 |
| ---: | --- | ---: | ---: |
| 64 | Fang | 0.96 / 0.07 | 1.12 / 0.17 |
| 64 | Axum | 0.83 / 0.07 | 1.16 / 0.17 |
| 256 | Fang | 0.99 / 0.07 | 1.16 / 0.21 |
| 256 | Axum | 0.78 / 0.07 | 1.06 / 0.20 |
| 1,024 | Fang | 0.90 / 0.08 | 1.09 / 0.31 |
| 1,024 | Axum | 0.16 / 0.07 | 0.80 / 0.41 |

- **Client limits:** in these cells, 85 of 96 samples are client-limited without the timer and 3 with it.
- **Cost:** the client needs 6% to 14% more CPU time per request in these cells, and up to 6% more with shared CPUs or two CPUs each.
- **Busy client:** with two CPUs each and 80% of the capacity, the timer does not clearly reduce the late sends, and 21 instead of 9 of 96 samples are client-limited.

No request failed. Of all 1,728 samples, which include a 50 µs variant, 14 missed the offered rate.

### Axum

Runs [51053833303](https://github.com/hvckfy/Rattle-Fang/actions/runs/51053833303) (Intel Xeon 6973P-C) and [51053838304](https://github.com/hvckfy/Rattle-Fang/actions/runs/51053838304) (AMD EPYC 9V74) compare Fang, Axum and Gin at [`1665f73`](https://github.com/hvckfy/Rattle-Fang/commit/1665f738e874e665c7e8761f53d7349b6db26ea8). All servers use a listen backlog of 4,096. All 576 samples passed with zero errors, and no request took 1 s. Values are medians of six samples, written as Fang / Axum / Gin. Changes are medians of six paired changes from Axum to Fang.

| Mode | Clients | Payload | Req/s, Xeon 6973P-C | Change | P99 ms | Change | Req/s, EPYC 9V74 | Change | P99 ms | Change |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keep-alive | 16 | Plaintext | 160,658 / 139,464 / 107,081 | +16% | 0.48 / 0.45 / 0.70 | +3% | 105,997 / 93,215 / 74,274 | +14% | 0.67 / 0.62 / 0.95 | +7% |
| Keep-alive | 16 | Static JSON | 160,596 / 138,948 / 103,580 | +16% | 0.47 / 0.46 / 0.72 | +3% | 106,527 / 93,384 / 73,453 | +14% | 0.66 / 0.63 / 0.96 | +6% |
| Keep-alive | 64 | Plaintext | 186,491 / 161,424 / 116,539 | +15% | 1.71 / 1.57 / 2.32 | +10% | 120,311 / 107,627 / 82,976 | +11% | 2.33 / 2.29 / 3.29 | +5% |
| Keep-alive | 64 | Static JSON | 183,011 / 160,900 / 114,749 | +13% | 1.73 / 1.63 / 2.34 | +4% | 120,682 / 108,582 / 82,991 | +11% | 2.35 / 2.15 / 3.21 | +10% |
| Keep-alive | 256 | Plaintext | 180,833 / 160,807 / 116,450 | +13% | 5.79 / 5.96 / 8.48 | -8% | 120,419 / 110,768 / 83,397 | +8% | 8.21 / 8.69 / 12.19 | -3% |
| Keep-alive | 256 | Static JSON | 180,685 / 160,455 / 114,208 | +13% | 5.78 / 6.03 / 8.68 | -4% | 120,583 / 111,082 / 83,349 | +9% | 8.06 / 8.40 / 12.64 | -6% |
| Keep-alive | 1,024 | Plaintext | 167,546 / 150,632 / 109,631 | +12% | 25.52 / 25.42 / 32.24 | +6% | 113,689 / 97,754 / 77,227 | +12% | 32.92 / 35.48 / 45.46 | -7% |
| Keep-alive | 1,024 | Static JSON | 167,912 / 148,058 / 106,701 | +12% | 24.18 / 29.84 / 35.87 | -10% | 111,277 / 100,590 / 76,024 | +12% | 31.07 / 36.28 / 45.29 | -12% |
| New TCP | 16 | Plaintext | 51,004 / 42,973 / 38,705 | +18% | 1.13 / 1.17 / 1.44 | -5% | 30,057 / 25,874 / 22,888 | +16% | 1.61 / 1.65 / 2.03 | -4% |
| New TCP | 16 | Static JSON | 49,401 / 42,800 / 36,187 | +15% | 1.11 / 1.22 / 1.55 | -6% | 30,042 / 25,847 / 22,782 | +16% | 1.62 / 1.68 / 2.03 | -5% |
| New TCP | 64 | Plaintext | 55,953 / 47,772 / 41,846 | +20% | 3.81 / 4.11 / 4.88 | -10% | 33,519 / 30,061 / 25,615 | +11% | 5.69 / 6.10 / 7.27 | -7% |
| New TCP | 64 | Static JSON | 53,752 / 45,018 / 42,222 | +16% | 3.90 / 4.29 / 5.04 | -10% | 33,349 / 30,001 / 25,424 | +11% | 5.74 / 5.88 / 7.35 | -3% |
| New TCP | 256 | Plaintext | 51,842 / 46,424 / 39,970 | +12% | 17.02 / 19.05 / 20.21 | -10% | 32,085 / 29,465 / 24,830 | +9% | 28.00 / 30.60 / 33.47 | -8% |
| New TCP | 256 | Static JSON | 52,006 / 45,973 / 39,538 | +13% | 17.08 / 18.87 / 19.95 | -10% | 31,884 / 29,783 / 24,677 | +8% | 28.36 / 29.96 / 32.63 | -5% |
| New TCP | 1,024 | Plaintext | 48,696 / 44,069 / 37,599 | +12% | 56.72 / 77.31 / 77.43 | -28% | 30,284 / 27,632 / 23,713 | +10% | 102.13 / 109.61 / 123.49 | -9% |
| New TCP | 1,024 | Static JSON | 49,941 / 44,642 / 38,651 | +12% | 55.57 / 77.97 / 73.72 | -29% | 30,099 / 27,435 / 23,632 | +11% | 94.09 / 107.47 / 122.29 | -15% |

- **Throughput:** Fang is 8% to 20% above Axum in every cell of both runs.
- **P99:** Fang is 3% to 29% below Axum for new connections. For keep-alive connections it is 3% to 10% **above** Axum with 16 and 64 clients. With 256 and 1,024 clients the changes range from -12% to +6%.
- **P50:** Fang is lower except with 1,024 new-TCP clients on the Xeon, where it is 5% to 6% higher.
- **Resources:** Fang uses 10% to 36% less server CPU per request. Its peak memory is 3.4 MiB, against 4.1 to 26.2 MiB for Axum and 15.9 to 45.3 MiB for Gin.
- **Gin:** Fang has 27% to 60% more throughput and 12% to 35% lower P99 in every cell.
- **Backlog:** Tokio requests a backlog of 1,024 by default. With it, in [run 51047813706](https://github.com/hvckfy/Rattle-Fang/actions/runs/51047813706) and two more, the listen queue of Axum overflowed with 256 and 1,024 new-TCP clients and some requests took 1 s or more. Those results are not comparable. While a client waits for a retransmit, the others meet a shorter queue.

These requests are small and the handlers return at once. The results do not show how the servers compare with large bodies, many headers or routes, or handlers that wait. A handler that waits holds a Fang worker, and there are 64 workers. Axum handlers can wait without a thread.

### Waiting handler matrix

Select `matrix=waiting` to compare synchronous waiting handlers at different worker counts. A pull request with the `benchmark-waiting` label selects this matrix instead of the routine workload. The diagnostic uses the same fixed responses and validates the same bytes as the latency matrix.

- Fang starts 64, 256 or 1,024 explicitly configured workers with the same 1,024 extra connection slots. Gin uses its normal runtime. No Axum sample is included in this diagnostic.
- The zero-delay cells use both payloads and connection modes at 16, 64, 256 and 1,024 clients with 65,536 requests. The waiting cells use static JSON and keep-alive at 64, 256 and 1,024 clients with 4,096 requests, sleeping 1, 20 or 100 ms inside each handler.
- Four repetitions rotate the four arms. The report retains every sample, including errors and thread-start failures, and summarizes successful samples only. It reports throughput, P99, CPU time, context switches and peak RSS. The runner's PID limit is recorded where available.

A sleep is a controlled surrogate for a blocking operation, not a database or asynchronous-handler benchmark. This matrix does not measure long-lived SSE or establish any worker-count recommendation. Compare the ordinary 64-worker results separately against the base latency matrix before judging a change.

### Explicit worker capacity evidence

The [waiting runs](https://github.com/hvckfy/Rattle-Fang/actions/runs/51070446356) at `9006195` passed 800 of 800 samples over two attempts on Xeon 6975P-C runners. In attempt 1 at 1,024 clients with a 20 ms requested delay, Fang with 64 workers delivered 3,092 req/s (P99 324 ms), Fang with 1,024 delivered 30,481 req/s (56.5 ms, peak RSS 48.9 MiB), and Gin delivered 29,359 req/s (57.6 ms, 56.8 MiB). Attempt 2 put Fang with 1,024 at 29,521 req/s, P99 59.6 ms, and peak RSS 48.9 MiB, versus Gin at 30,563 req/s, 54.9 ms, 52.5 MiB. Increasing workers does not remove the native-thread cost or establish a universal win.

The [worker memory run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51078542982/attempts/1) at `a0c1b3e` passed 75 of 75 samples on Xeon 8573C. With 1,024 clients and a 20 ms requested delay (65,536 measured requests per sample):

| Workers | Req/s | P99 ms | Peak RSS MiB |
| ---: | ---: | ---: | ---: |
| 64 | 3,178 | 323.96 | 3.43 |
| 256 | 12,617 | 82.30 | 11.74 |
| 512 | 24,888 | 46.57 | 22.80 |
| 768 | 36,683 | 40.58 | 33.87 |
| 1,024 | 46,014 | 42.21 | 44.93 |

These are medians, not fixed-throughput comparisons. Ready RSS for 1,024 workers was 8.96 MiB, versus 8,484.6 MiB virtual address space. Anonymous/private-dirty mappings increased after work; the available mapping data does not identify individual stacks or allocator ownership. The [SSE run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51078542982/attempts/2) passed all 16 samples on AMD EPYC 9V74, preserving all initial/final events. With 64 occupied producers, ordinary probe P99 was 2,985.61 / 0.85 / 0.81 ms for 64 / 256 / 1,024 workers, versus Gin 0.86 ms. Peak RSS was 3.45 / 5.16 / 11.43 MiB versus Gin 11.50 MiB.

In the [matched regression run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51078542982/attempts/3) (AMD EPYC 7763, `a0c1b3e` against `7dde604`, same 64 workers, backlog and workload), all 384 samples passed with 25,165,824 measured requests and zero errors. Across 16 cells, geometric mean of paired median changes was −0.21% throughput, −0.10% P99, +0.14% server CPU/request, +0.35% peak RSS; the per-cell paired medians ranged from −0.89% to +0.29% throughput and −4.05% to +3.71% P99. The shared runner does not isolate client scheduling, and these results precede later master changes. Use the same-head hosted comparison for current release decisions. See #192 and #241 for CPU-affinity isolation, #238 for asynchronous waiting comparison.

A [second matched regression](https://github.com/hvckfy/Rattle-Fang/actions/runs/51088449209) on AMD EPYC 9V74 at `7cbea91` versus `421a8d2` passed all 384 samples and 25,165,824 measured requests with zero errors. Geometric mean paired median changes were +0.09% throughput, +0.56% P99, −0.52% CPU/request, +0.33% peak RSS. The per-cell paired medians ranged −2.04% to +1.93% throughput and −4.08% to +8.68% P99. The largest P99 increase was plaintext keep-alive at 256 clients, with individual paired changes from −19.72% to +14.78%; the earlier EPYC 7763 run showed +1.6% median in that cell. This single-cell result is variable, not evidence that the maximum itself adds a systematic fixed-path cost. The head leaves the default worker count and worker loop unchanged; the evidence is specific to the measured runners and configurations.


### Blocking and asynchronous waiting comparison

Select `matrix=waiting-async` or label a pull request `benchmark-waiting-async`. Six rotating arms compare Fang with 64, 256, and 1,024 explicitly configured blocking workers, Fang with 64 workers and owned timer continuations, Gin's runtime and Axum's Tokio runtime. Each cell has the same 16,384 measured requests, static JSON, keep-alive connection policy, and 1, 20, or 100 ms requested delay at 64, 256, or 1,024 clients. Axum uses `tokio::time::sleep(...).await` rather than occupying a native worker while it waits. The default zero-delay fixture is unchanged. The requested duration does not guarantee identical actual wake-up time or timer granularity. An additional matched cell at 20 ms and 1,024 clients alternates immediate plaintext with delayed JSON, retaining separate P99 for both classes. See the [owned continuation evaluation](ASYNC_HANDLERS.md#hosted-evaluation-results) for the later 300-sample matrix, including CPU, RSS, P99.9 and limitations.

[Run 51087698231](https://github.com/hvckfy/Rattle-Fang/actions/runs/51087698231) at `dc63b63` (Intel Xeon 6975P-C, pinned toolchains and shared four-vCPU runner): 225 of 225 samples passed, 3,686,400 measured requests, zero errors. This earlier five-arm blocking snapshot predates the owned-continuation arm. The following medians select Fang with the same configured worker count as clients, not the fastest of its three tested configurations. Each cell includes five repetitions.

| Requested wait ms | Clients | Req/s Fang / Gin / Axum | P99 ms Fang / Gin / Axum | Peak server RSS MiB Fang / Gin / Axum |
| ---: | ---: | --- | --- | --- |
| 1 | 64 | 54,903 / 38,321 / 26,334 | 1.59 / 2.68 / 3.17 | 3.4 / 16.5 / 5.9 |
| 1 | 256 | 102,077 / 93,731 / 84,247 | 8.01 / 7.29 / 6.70 | 11.7 / 24.4 / 9.9 |
| 1 | 1,024 | 94,408 / 100,002 / 121,640 | 36.44 / 33.88 / 32.46 | 44.9 / 52.4 / 26.4 |
| 20 | 64 | 3,162 / 3,062 / 2,992 | 21.03 / 21.83 / 22.38 | 3.4 / 16.6 / 5.8 |
| 20 | 256 | 12,493 / 12,084 / 11,708 | 22.08 / 23.33 / 23.28 | 11.7 / 24.5 / 10.0 |
| 20 | 1,024 | 43,398 / 41,140 / 40,225 | 47.37 / 53.33 / 55.42 | 44.9 / 56.9 / 24.9 |
| 100 | 64 | 638 / 633 / 631 | 101.18 / 102.11 / 102.64 | 3.4 / 16.5 / 6.0 |
| 100 | 256 | 2,547 / 2,529 / 2,511 | 102.36 / 103.98 / 104.11 | 11.7 / 24.9 / 10.5 |
| 100 | 1,024 | 9,839 / 9,764 / 9,735 | 132.55 / 128.79 / 127.36 | 44.9 / 57.2 / 24.7 |

At 1,024 clients requesting a 20 ms delay, Fang with 1,024 workers shows higher throughput and lower P99 than Axum, but Axum uses 24.9 MiB peak process RSS and 13.4 µs server CPU per request versus Fang's 44.9 MiB and 20.1 µs. At 1 ms and 1,024 clients, the better tested Fang configuration was 256 workers (108,503 req/s, P99 31.19 ms, peak RSS 11.7 MiB), still below Axum's throughput. At 100 ms and 1,024 clients, all three full-capacity configurations are similarly limited by the delay, and Axum has lower P99 and CPU cost. Fang's fixed 64 workers remain memory-efficient but cannot cover 1,024 simultaneous blocking handlers. This is a closed-loop synthetic sleep diagnostic, not a database-driver benchmark, hard memory bound or universal superiority claim. Full P99.9, CPU, context switch, memory and error data for all five arms and repetitions is in `waiting-async-results.json` in the run artifact. The shared runner does not separate client CPU contention (#241).

### Adaptive worker lifecycle matrix

Select `matrix=adaptive` or label a pull request `benchmark-adaptive` for the worker lifecycle diagnostic. The three rotating arms are fixed 64 workers, fixed 1,024 workers, and adaptive 64–1,024. Every arm receives the same warm-up and two equal request bursts separated by three quiet seconds. Use 65,536 measured requests per burst with 16 clients and no delay or 1,024 clients and 20 ms wait; use 16,384 with 1,024 clients and 1 or 100 ms wait. The fixed 64-worker arm keeps its default 1,024 extra slots; the other arms have the same maximum worker count and extra slots. All retain the same backlog and payload. The first burst follows warm-up; the second measures ramp-up after quiet without another warm-up. Compare throughput, P99, CPU per request, context switches, peak RSS and current RSS/thread counts at each phase. Record failures and note that phase snapshots do not establish peak thread count or exact stack usage.

In the initial four-arm [adaptive run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51092252564) at `631a986` on AMD EPYC 7763, all 32 samples and 4,194,304 requests across two measured bursts passed with zero errors. With 1,024 clients and 20 ms requested delay, fixed 1,024 workers achieved 41,020 req/s, P99 54.98 ms in the first burst and 41,597 req/s, P99 56.18 ms on reburst. Adaptive 64–1,024 achieved 41,248 req/s, P99 57.18 ms initially and 39,193 req/s, P99 76.94 ms on reburst. Quiet RSS fell from 44.97 MiB fixed to 3.94 MiB adaptive; adaptive threads changed from 66 to 1,026, back to 66, then to 1,026. However, the reburst tail was materially higher than the fixed-capacity case. Opt-in allocator cleanup after retirement also yielded 3.94 MiB quiet RSS, with no measured improvement and a reburst P99 of 77.62 ms. That experiment was removed, not adopted as a default. The subsequent growth policy checks observed ready demand against watcher capacity rather than waiting for every watcher to become occupied; verify the new result rather than assuming it fixes the reburst trade-off. The [subsequent three-arm run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51099292082) at `3149801` on AMD EPYC 9V74 passed all 36 samples and 2,949,120 measured requests with zero errors. At 1,024 clients, the following process medians compare fixed 1,024 workers to adaptive 64–1,024:

| Wait ms | First req/s fixed / adaptive | First P99 ms | Reburst req/s | Reburst P99 ms | Quiet RSS MiB |
| ---: | --- | --- | --- | --- | --- |
| 1 | 69,742 / 71,654 | 40.89 / 40.98 | 71,689 / 70,041 | 45.18 / 46.13 | 40.84 / 3.78 |
| 20 | 44,811 / 44,426 | 44.10 / 44.72 | 44,105 / 42,111 | 46.71 / 74.28 | 44.96 / 3.93 |
| 100 | 9,811 / 9,815 | 131.02 / 131.95 | 9,771 / 9,448 | 133.31 / 193.50 | 44.97 / 3.94 |

At 1 ms, adaptive peak RSS was 22.95 MiB vs 44.96 MiB fixed. At 20 and 100 ms, adaptive warmed to 1,026 total threads and returned to 66 after quiet; peak RSS was about 45 MiB. The reburst at 20 and 100 ms has a material tail penalty (adaptive P99 ranges 70.03–74.94 and 190.48–194.61 ms, fixed 44.22–47.85 and 130.41–142.37 ms). The adaptive path is an explicit opt-in for applications that prefer idle residency over immediate fixed-capacity burst response. The fixed path and default worker count remain unchanged. The result is not a no-regression claim, an asynchronous handler API, or a recommendation to change defaults. The tested implementation precedes the integration with the merged WebSocket and memory diagnostics.

### Resident memory attribution

The [stack-mapping diagnostic](https://github.com/hvckfy/Rattle-Fang/actions/runs/51089783685) at `79ef053` (AMD EPYC 9V74) passed 75 of 75 samples, 4,915,200 requests, and zero errors. The experiment samples `/proc/<pid>/task/<tid>/syscall` stack pointers and matches them to private writable anonymous mappings from `smaps`, deduplicating each mapping. Readings are taken outside the measured workload, at ready, post-work, and after one quiet second. Across 225 snapshots, minimum pointer coverage was 99.61%. Running or inaccessible threads can be phase-dependent; this method does not establish a common mapped-thread cohort for incomplete samples, so do not interpret differences in attributed snapshot totals as stack savings. Treat whole-process RSS separately. Only two to three coalesced mappings were identified per snapshot, which can include TLS and other memory. Do not equate their resident bytes with exact stack usage or their virtual reservation with physical RAM.

With 1,024 clients and 20 ms blocking waits on that runner, 64 workers delivered 3,179 req/s at P99 323.89 ms, peak RSS 3.68 MiB; 1,024 workers delivered 44,110 req/s at P99 45.70 ms, peak RSS 48.94 MiB. For 1,024 workers, whole-process median RSS was 8.97 MiB at ready and 48.94 MiB after work and after one quiet second. Post-work median RSS of VMAs containing all sampled stack pointers was 19.80 MiB (virtual size 8,456.21 MiB); the five repetitions ranged 16.75–22.15 MiB in attributed RSS. The same five samples retained unchanged current RSS over the quiet interval. These are snapshots of coalesced mappings and a retained-memory observation, not proof of allocator attribution, maximum stack demand, or safe stack-size reduction. Process RSS includes resident application and request/response allocations but does not attribute them separately; it excludes kernel socket buffers and other processes and is not an aggregate configured-body-budget measurement. #231 tracks the next optimization evidence.

### Keratine comparison

Select `matrix=keratine` or label a pull request `benchmark-keratine` to compare two Rattle frameworks on one hosted runner. The [separate benchmark module](../benchmarks/keratine/MODULE.bazel) pins [Keratine `5d84eab`](https://github.com/benelog/keratine/commit/5d84eab947e4fee822792d3d63e0abb3be192a91); it uses the same pinned Rattle toolchain and proof-enabled O3 build for the fixture. No Keratine dependency enters the Fang library.

Both arms run the same static plaintext and preencoded JSON payloads, with 64 configured workers, 1,088 connection slots/limit, a 128 backlog (Keratine uses the pinned standard library's listener; Fang explicitly selects 128), matched HTTP/1.1 mode, connection reuse and client. The harness verifies observed listener Send-Q outside the timed interval and uses no queue sampling during measurement. Each of four alternating repetitions uses 4,096 requests at one client and 16,384 at 16 and 64 clients, new TCP and keep-alive (respecting the generator's 4,096-request per-client limit). The target's startup memory allocation, internal parser, scheduler, body budgets, headers and request lifetime semantics are not necessarily identical; compare end-to-end loopback outcomes, not intrinsic framework CPU without client interference. The routine and extended matrices include Keratine alongside Fang, Gin and Axum at a verified common effective backlog of 4,096 (or the kernel cap). The pinned benchmark-only [listener patch](../benchmarks/keratine/keratine-backlog.patch) exposes a backlog setting, leaving the 128 default unchanged and calling listen again only for a non-default setting. It does not modify routing, parsing, scheduling or responses; the separate 128 diagnostic takes the native bind path. The patched fixture is built with proofs enabled and its patch hash is recorded for ordinary comparisons. The latency regression and asynchronous-wait matrices preserve their existing participants and workloads.

### Dedicated Strike comparison (UNPROVED external)

The separate [Strike diagnostic](../benchmarks/strike/README.md) compares **proof-enabled Fang against UNPROVED external Strike**. Strike is not part of the four-framework routine or extended matrices. Proof-enabled compilation of upstream [Strike `1134bf2051928e75654ba325135c4c8cea69fc50`](https://github.com/leofilllium/strike/commit/1134bf2051928e75654ba325135c4c8cea69fc50) with the pinned compiler [failed at upstream crypto proof obligations](https://github.com/hvckfy/Rattle-Fang/actions/runs/51164986971/job/158019785756); this is a verification limitation, not evidence of an exploitable defect. A separately authorized diagnostic used the exact unchanged external source with proofs explicitly disabled only for the isolated Strike crate graph. Fang retained its ordinary proof-enabled O3 target.

[Run 51169219965, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51169219965/job/158034799638) at exact Fang commit [`212ce9987cb6b9f795b340d89f31a3d41cefd882`](https://github.com/hvckfy/Rattle-Fang/commit/212ce9987cb6b9f795b340d89f31a3d41cefd882) passed all 192 samples (3,145,728 validated measured requests, zero errors), after smoke verified the common effective listener backlog of 4,096, payloads, the 100-request keep-alive cap and graceful termination. Artifact [17593243736](https://github.com/hvckfy/Rattle-Fang/actions/runs/51169219965/artifacts/17593243736) contains the raw report, build provenance and isolation log; SHA-256 `fffaefd40fb1caed4b50b87bef08082382dc4640955e4fb02eaf39cc7857a772`.

The runner was Ubuntu 24.04 image `20261129.29.1`, AMD EPYC 9V74, Linux `7.0.0-1020-azure`, Go `1.26.12`. Four CPU IDs were available, either shared between server and client or split two each. Both servers used the same batch client, bodyless plaintext and static JSON, up to 16 sequential keep-alive requests per connection or new TCP for every request. There were 16,384 measured requests per sample and three rotated repetitions. The table shows selected cells; values are medians, Fang / **UNPROVED Strike**.

| CPUs | Payload | Mode | Clients | Req/s | P99 ms | Server CPU µs/request | Peak RSS MiB |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Shared 4 | Static JSON | Keep-alive | 1,024 | 109,819 / 80,070 | 36.903 / 114.948 | 12.207 / 20.142 | 3.789 / 63.922 |
| Split 2+2 | Static JSON | Keep-alive | 1,024 | 88,106 / 70,038 | 48.917 / 54.669 | 14.038 / 25.635 | 3.785 / 68.891 |
| Shared 4 | Plaintext | Keep-alive | 1,024 | 111,692 / 77,611 | 35.391 / 96.032 | 12.207 / 20.752 | 3.785 / 63.430 |
| Shared 4 | Static JSON | New TCP | 1,024 | 32,980 / 24,558 | 85.234 / 110.540 | 29.907 / 51.270 | 3.789 / 60.273 |

Across 32 matched cells (2 CPU modes × 2 payloads × 2 connection modes × 4 client counts), Fang's median throughput was higher in 31, P99 lower in 26, server CPU per request lower in all 32, and peak RSS lower in 24. Strike's peak RSS was lower in the eight 16-client cells, and its throughput was slightly higher in shared-CPU static JSON keep-alive with 16 clients (110,879 versus 108,908 req/s). Split new-TCP cases approached the load generator's own two-CPU budget (about 96–98% in several arms), so throughput does not isolate server capacity. The servers have different connection scheduling and memory allocation strategies; the measurements include loopback/client scheduling and do not imply a universal ranking, equivalent proof coverage or a security audit. Process RSS excludes kernel socket memory. This is historical evidence for the exact run above, not a result on every later master commit.

### Held event stream matrix

Select `matrix=sse` or label a pull request `benchmark-sse` to measure ordinary HTTP requests while 64 event streams have each sent an initial event and hold their producer for three seconds. The harness requires the setup to finish within two seconds, then sends 16 concurrent static JSON requests and checks both SSE events on every stream. Fang uses 64, 256 or 1,024 explicitly configured workers; Gin uses its normal runtime. Four repetitions rotate the arms. The artifact records setup time, probe latency, peak RSS, stream counts and failures. This tests blocking stream producers, not an asynchronous stream implementation.

### Worker memory matrix

Select `matrix=memory` or the `benchmark-memory` pull request label for a focused fixed-worker sweep (64, 256, 512, 768 and 1,024). It repeats static JSON keep-alive at 16 and 1,024 clients without a wait and at 1,024 clients with a 20 ms wait, using 65,536 requests and five rotated repetitions. The harness samples Linux process memory after one readiness request and after measurement, outside the timed interval: thread count, resident and virtual bytes, anonymous/file-backed residency, and proportional set size and private pages when the kernel exposes them. It retains map snapshots for the first repetition. A larger virtual stack reserve does not imply those pages are resident; the main stack's `VmStk` alone does not measure worker stacks.

## Fang-only manual benchmarks

Choose these matrices when testing Fang itself without building or running Gin,
Axum, Keratine, or any other framework. The hosted job still builds the pinned
proof-enabled O3 Fang fixture and the same Go request generator. It skips
foreign server builds and toolchain metadata, and measures every selected
Fang executable on one standard Ubuntu 24.04 runner in an isolated loopback
namespace. The ordinary comparison matrices and `benchmark-regression`
label keep their existing framework participants.

| Matrix | Clients | Requests per sample | Repetitions per cell |
| --- | --- | ---: | ---: |
| `fang-routine` | 1, 16 | 4,096 | 2, or number of arms if larger |
| `fang-extended` | 1, 16, 64, 256, 1,024 | 4,096 | 2, or number of arms if larger |
| `fang-latency` | 16, 64, 256, 1,024 | 65,536 | 6 |

All three visit plaintext/JSON and keep-alive/new-TCP cells, verify the actual
effective 4,096 listener backlog (capped by the same runner's somaxconn) before
timing, and reject mismatched or unobservable listener queues rather than
reporting unmatched runs. The listener observation is not performed during
the timed workload. In GitHub Actions,
select **Fang benchmarks → Run workflow**, choose the branch or tag whose Fang
revision should be tested and select a Fang-only matrix. Leave `revisions`
empty to measure just that selected head; no comparison percentage is
calculated. To compare it with other revisions, supply one to five distinct
full lowercase 40-character commit hashes separated by spaces. The first is
the reference; the remaining revisions and selected head are paired against
it within each repetition, rotating arm order. Do not list the selected head
again. Only revisions compatible with the pinned benchmark target and
toolchain can build. The report retains exact hashes, binary sizes and SHA-256
digests.

Equivalent remote hosted commands after the workflow is available:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref <branch-or-tag> -f matrix=fang-routine
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref <branch-or-tag> -f matrix=fang-latency -f revisions="<full-reference-commit> <optional-other-full-commit>"
```

For pull requests, opt-in label `benchmark-fang-only` selects the fast single
head routine, and `benchmark-fang-regression` selects the same routine paired
with the PR event's exact base commit. Existing specific comparison labels
take precedence over these new labels; if both new labels are present, the
paired Fang-only request wins. Unlabeled PRs and ordinary comparisons do not
switch modes. The fast paired routine is a smoke comparison; use
`fang-latency` for repeated tail/resource measurements at larger loads.

Read the linked workflow's step summary and the artifact file
`fang-routine-results.json`, `fang-extended-results.json` or
`fang-latency-results.json`. These retain per-repetition measurements,
validation errors/unattempted requests, P50/P95/P99/P99.9, CPU/request, peak
RSS and a post-measurement PSS snapshot where procfs reports it. The snapshot
is not peak PSS; unavailable values stay unavailable. Raw client and server
logs are retained. The summaries compare medians of paired per-repetition changes,
not a ratio of independent medians. A single-revision run establishes no
speedup; shared runner and load-generator limits still apply. A failed
sample fails the job and remains in the artifact.

For an actual Fang-only latency comparison crossing the original HTTP/2 listener boundary, see the [matched pre-listener evaluation and raw artifact](HTTP2_EVALUATION.md#matched-ordinary-http1-regression-pre-listener-reference). It compares exact revisions across an aggregate change history, not an isolated listener patch or a cross-framework ranking.

## Workload

- [Fang](../benchmarks/fang_server.rt), [Gin](../benchmarks/gin/main.go), [Axum](../benchmarks/axum/src/main.rs) and the [pinned Keratine fixture](../benchmarks/keratine/MODULE.bazel) register the two endpoints below with no middleware or access logging. Each request is bodyless HTTP/1.1 and expects `200`, without compression or TLS.
- All bind an OS-assigned port on `127.0.0.1`. Fang and Gin use five-second idle/read/write timeout settings, but their timeout accounting, framing, kernel socket options, and admission are not identical. Fang uses the public `App` to compile the router, plus `Server::run_concurrent` with 64 workers, 1,088 connection slots (the workers plus a `queue_capacity` of 1024) and a 100-request keep-alive cap. This is **not** the serial README example. Gin uses `gin.New` in release mode with Go `net/http` connection scheduling, not a 64-worker emulation. A Fang connection holds a worker only from the first byte of a request to the end of its response.
- Axum uses `axum::serve` with its default features and the default multi-threaded Tokio runtime, which starts one worker thread per CPU. `axum::serve` has no timeout or connection limit settings, so this server enforces none and does less work per request than the other two. It listens with a backlog of 4,096, like Fang and Gin, instead of the 1,024 that Tokio requests by default. The ordinary Keratine fixture uses the same effective backlog via the explicitly documented benchmark-only listener patch. Gin and Axum add a `Date` header to each response. Fang does not.
- The [request generator](../benchmarks/client/main.go) runs a fixed number of sequential clients with one socket each and no pipelining, retries, or redirects. New-TCP opens one connection per request and sends `Connection: close`. Keep-alive sends up to 16 sequential requests on each socket and sends `Connection: close` on the last one. Smaller final batches are allowed: at 1024 clients the measured batch is four requests. All servers get the same request sequence and reconnect pattern for a given case. The [fixed-rate matrix](#fixed-rate-matrix) uses its own schedule.
- Each sample starts a fresh process, waits for its bound port, checks one readiness request, then warms up with at least 1024 total requests and four per client. The measured phase uses 4096 requests split equally among the clients. The harness verifies the HTTP version, status, content type, length, body, expected connection policy, and request/connection counts. Closing the control pipe requests clean shutdown; a timeout or nonzero exit fails the sample.
- Builds and client tests finish before sampling. The [runner script](../benchmarks/run.py) runs the servers sequentially with the same inherited CPU affinity and orders each ordinary case Fang, Gin, Axum, Keratine, then reverses that order. Server and load generator share the runner. CPU quota, hardware, neighboring workload, and process history can vary across workflow runs. The benchmark has no performance threshold.

| Endpoint | Content-Type | Exact body (no trailing newline) |
| --- | --- | --- |
| `GET /plaintext` | `text/plain; charset=utf-8` | `Hello, World!` |
| `GET /json` | `application/json` | `{"message":"Hello, World!"}` |

JSON measures delivery of fixed bytes, not object serialization or binding. Fang validates the owned JSON response bytes on each request; Gin and Axum return the matching pre-encoded bytes. The response bytes match, but the implementations do not incur identical validation or allocation work. This is not a comparison of `Context.JSON` against a Fang object encoder. Axum also sends static bytes, without its `Json` type.

## Toolchain and provenance

These are configured inputs, not evidence that a benchmark ran.

| Input | Pin or provenance |
| --- | --- |
| Runner | GitHub-hosted `ubuntu-24.04`, Linux x86-64. The report records the runner image version, kernel, CPU model and affinity. |
| Fang and benchmark tools | Exact pull request head or selected event commit. The client and Python supervisor source are in that checkout; the runner's Python version is recorded. |
| Rattle | [`3237c1496bb7566637d2bacf51c67d8c984d4e56`](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56). The pinned [prebuilt installer](https://github.com/CS21B043/setup-rattle/blob/904e1c6fca6a3562a1964d2b281451dd12ba0316/action.yml) verifies the archive on installation, the compiler checksum, and the upstream source commit. No source bootstrap. |
| Bazel and optimization | [`9.3.1`](../benchmarks/.bazelversion); the [benchmark target](../benchmarks/BUILD.bazel) sets `o3 = True` per the [pinned Rattle guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md#setting-up-a-crate). Proofs stay enabled. |
| Go | [`1.26.12`](https://go.dev/dl/), installed by the pinned action and verified from [`go.mod`](../benchmarks/gin/go.mod). Gin and the client use normal optimized `go build -trimpath`, without cgo. |
| Gin | [`v1.12.0` at `73726dc606796a025971fe451f0aa6f1b9b847f6`](https://github.com/gin-gonic/gin/commit/73726dc606796a025971fe451f0aa6f1b9b847f6). Its [MIT-licensed source](https://github.com/gin-gonic/gin/blob/73726dc606796a025971fe451f0aa6f1b9b847f6/LICENSE) and transitive modules are benchmark-only. The [module checksums](../benchmarks/gin/go.sum) pin downloads, and the artifact records the modules linked into the executable. |
| Rust | [`1.100.1`](../benchmarks/axum/rust-toolchain.toml), installed by `rustup` with the minimal profile. The Axum server uses the default Cargo release profile. |
| Axum | [`0.8.9`](https://crates.io/crates/axum/0.8.9) with Tokio [`1.54.2`](https://crates.io/crates/tokio/1.54.2), both MIT-licensed. [`Cargo.lock`](../benchmarks/axum/Cargo.lock) pins every crate with its checksum, and all of them are benchmark-only. The artifact records the dependency tree. |

Gin and Axum are comparison targets and add no dependency to Fang itself. The load generator and runner use only their language standard libraries.

## Metrics and artifacts

`results.json` contains the exact revisions, runner metadata, execution order, per-sample metrics, and complete comparison rows. The artifact also includes build output, server stdout/stderr, and raw readiness, warm-up, and measurement records, including individual successful request latencies. The job summary presents each sample and per-framework medians for the successful matrix. A failed or incomplete matrix does not have a comparative step summary.

- **Throughput and latency:** successful requests per measured wall-clock second; each request is timed through body validation, including a TCP dial when it creates a connection. Average and nearest-rank P50/P95/P99 are calculated over successful requests within each valid sample. The comparison reports throughput and P99 medians across the samples for each target; delta is `(Fang / target - 1) × 100%`, so positive means higher throughput or higher latency, respectively.
- **Requests:** success and error counts exclude readiness and warm-up. A client stops after its first error; the report distinguishes failed and unattempted requests.
- **Server CPU and peak RSS:** CPU is the server process user+system tick delta during the load-generator process window (`100%` is one logical CPU). It excludes the client and may exceed `100%`; sub-tick deltas are unavailable. Peak RSS is Linux `VmHWM` from server startup through the end of measurement, including warm-up. It is not a measurement of client or total machine memory.
- **Executable size:** file size in bytes as built, without extra stripping; it reflects compiler, runtime, dependencies, and file-format differences.
- **Missing metrics:** JSON `null` with a status or reason, not a measured zero. Short samples are particularly sensitive to scheduler timing and CPU tick resolution.

## Structured dispatch log overhead

The [dedicated request-log diagnostic](../.github/workflows/request-log-diagnostic.yml) uses one proof-enabled O3 native server executable, the canonical Go request generator and the existing [measurement helpers](../benchmarks/run.py). It alternates disabled and enabled arms for each plaintext/JSON, keep-alive/new-TCP and 16/64/256-client cell, with four repetitions and 16,384 successful measured requests per sample. Both arms share the same runner, limits, route definitions, backlog calibration and build. The enabled arm invokes a minimal inline counting sink (one relaxed counter increment per event, plus missing-clock accounting when necessary); it performs no formatting or storage I/O. Both arms allocate its counter handles at setup to keep setup comparable. A final fixture witness checks the exact number of events including readiness and warmup and requires no missing-clock observations. This measures the cost of the selected counting sink plus observation, not an arbitrary production logger.

The retained raw samples record throughput, nearest-rank P95/P99, server CPU time per successful request, and peak RSS. The comparison pairs each arm with the same repetition; it does not claim that enabling observation is free or that a synchronous storage sink has bounded latency. The ordinary base/head regression matrix independently checks the default disabled path. No queued writer comparison is included; #138 tracks it.

Historical paired evidence on one shared four-vCPU runner, not a prediction for every machine or sink:

- [Opt-in counting sink vs. disabled, same `fdbd534a` binary](https://github.com/hvckfy/Rattle-Fang/actions/runs/51343552814): 96/96 samples, 1,572,864 measured requests, no request errors, unattempted requests or missing clocks. Across cells, paired median changes were −2.005% to +2.239% RPS, −3.947% to +4.418% P95, −8.594% to +17.443% P99, 0% to +5.296% CPU per request, and −0.466% to +0.522% peak RSS. Plaintext keep-alive at 64 clients had **+17.443% P99 and −2.005% RPS**; all four pairs moved in those directions. JSON new TCP at 64 clients had −8.594% P99 but +5.296% CPU per request. Artifact `17667107213`, archive SHA-256 `85bbb78c7a0c829eede39c0e0b9e7d551820cfcd7467d15dc27eeb6da3e066dc`.
- [Default disabled vs. base `6da37f60`](https://github.com/hvckfy/Rattle-Fang/actions/runs/51343552864): 384/384 samples, 25,165,824 measured requests, zero errors or unattempted requests. Across 16 cells, paired medians ranged from −1.723% to +1.369% RPS, −2.337% to +6.669% P95, −8.558% to +6.959% P99, −0.424% to +1.163% CPU per request and +0.102% to +0.256% peak RSS. Plaintext keep-alive at 1,024 clients had **+5.677% P99**; all six pairs were higher (+2.131% to +25.834%). This signal is not explained by the opt-in counting sink, which was disabled in both arms. Artifact `17669765217`, archive SHA-256 `a7fccacc45af7f1351f6cf8284677cdae9606ca3da23e7887449024b7049905b`.

Both runs used GitHub-hosted shared cores. They do not measure writing, formatting, or a queued sink and do not establish the performance of later source revisions.

## Worked example: reading latency and throughput together

The numbers below are illustrative, not measured Fang results. They describe the ordinary unpaced routine workload, not the [fixed-rate matrix](#fixed-rate-matrix), whose scheduled start times and reconnect policy differ. Each case uses the same plaintext response, 16 sequential clients, and 4,096 successful measured requests. Only the connection mode or the illustrated connection delay changes.

| Case | Mode | Clients | Elapsed (s) | Requests/s | P50 (ms) | P95 (ms) | P99 (ms) | Maximum (ms) | Longest dial (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A | Keep-alive | 16 | 0.054 | 75,852 | 0.12 | 0.28 | 0.55 | 0.90 | 0.30 |
| B | New TCP | 16 | 0.108 | 37,926 | 0.30 | 0.72 | 1.20 | 2.80 | 1.00 |
| C | New TCP, one delayed dial | 16 | 1.078 | 3,800 | 0.30 | 0.72 | 1.21 | 1,000 | 999.50 |

### Read sample duration and latency percentiles separately

Throughput is successful requests divided by the total measured wall-clock duration. In case B, 4,096 / 0.108 is about 37,926 requests/s. In case C, a single delayed dial extends the completion of the slowest client; 4,096 / 1.078 is about 3,800 requests/s. Other clients can continue while one is delayed, so a one-second delay does not always add one full second to the measurement.

A sample's P99 is the nearest-rank 99th percentile of successful request durations. For 4,096 requests, it is the 4,056th value in ascending order. One one-second request is only about 0.024% of the sample and cannot itself become P99; at least 41 requests would need that delay for P99 to reach one second. A single such request changes the maximum and may change total elapsed time and throughput without materially shifting P99. Read the maximum, P95/P99, total duration, success counts and repeated samples together instead of attributing a throughput drop to slow server code from one tail value.

Dial time is the time to establish a TCP connection, not the time to complete a request. The longest-dial column is an illustrative diagnostic observation, not a separate metric in the routine benchmark table. A SYN retransmission or client scheduling delay can produce a late dial. A dropped SYN sometimes leads to an initial retry around one second, but the timing and cause are not guaranteed. Inspect actual connection and namespace TCP counters, observed backlog and client/server CPU before attributing a delay to listen-queue overflow; the counters are not per-request evidence. The load generator does not perform application retries.

### Compare the connection modes separately

- **Keep-alive:** sequential requests reuse the connection for up to 16 requests. The first request on each new connection includes the TCP dial in its latency, as do the first requests after subsequent reconnects. Requests reusing an existing socket do not include a new dial.
- **New TCP:** each request opens a fresh TCP connection, so its timed duration includes the dial, request/response and body validation. Final socket close is outside the individual request latency but is part of the measured sample's total wall-clock duration.

Both modes exercise HTTP parsing, routing and response handling; new TCP additionally emphasizes connection setup and teardown. Compare like-for-like payload, client count, mode and runner conditions across repeated samples. Cases A and B therefore illustrate different modes, not a universal performance ranking. Cases B and C illustrate why one delayed connection can change total throughput without demonstrating a sustained server capacity limit.

## Reproduce on hosted Linux

The workflow runs the routine matrix on `master` pushes that match its path filter. Pull requests follow the [benchmark policy](#when-to-run-benchmarks). To rerun both modes at all five client counts on an authorized branch with the workflow available, dispatch:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref master -f matrix=extended
```

Use `matrix=routine` for the two routine client counts. Open the specified attempt in the [run history](https://github.com/hvckfy/Rattle-Fang/actions/workflows/benchmarks.yml), read its summary, and download `fang-benchmarks-<attempt>` to inspect the raw logs and `results.json`. Artifacts are retained for 30 days. When checking a result, confirm `status: passed`, the exact Fang revision and intended matrix before updating the snapshot.
