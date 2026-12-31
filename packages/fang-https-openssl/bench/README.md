# Compare HTTP/1 transports on one hosted Linux runner

For admission, response metadata and delayed redirects alongside short
requests, use the [mixed TCP and TLS profile](mixed/README.md).

Use the [transport profile](../../../.github/package-suite/transport-measure.sh) from the root of a full checkout on GitHub-hosted Ubuntu 24.04 x86-64 after the repository's pinned `setup-rattle` step. Supply the reviewed, full 40-character base commit and an absolute artifact directory. The candidate is the workflow's exact `GITHUB_SHA`. The base must be an ancestor with the same pinned upstream process dependency and provider source.

```sh
bash .github/package-suite/transport-measure.sh "$BASE_SHA" "$RUNNER_TEMP/measurements"
```

The driver checks that the two OpenSSL backend trees match except for
the README and public key verification script. It records both script
identities and uses the candidate verifier in both builds. This keeps
source authentication independent of a signing agent's socket path.

This is a manual measurement profile for [#690](https://github.com/hvckfy/Rattle-Fang/issues/690), [#691](https://github.com/hvckfy/Rattle-Fang/issues/691), [#633](https://github.com/hvckfy/Rattle-Fang/issues/633) and the [process stream](../../fang-process-stream/README.md) portion of [#744](https://github.com/hvckfy/Rattle-Fang/issues/744). It makes no production requests. All client traffic goes to disposable loopback ports. Build inputs can require downloads.

## What runs

The script extracts both revisions into temporary directories. The existing `fang-process-stream` module in each tree supplies the exact local Fang, HTTPS and process adapter libraries. The script resolves the `rattle-process` gitlink in both trees and uses a single matching archived source, fetching the exact upstream SHA if the checkout lacks it. It appends [one manual consumer target](target.bazel) to each disposable BUILD file and joins [the common server](common.rt) with either [baseline](base.rt) or [candidate](candidate.rt) entry points. Production sources and the runner checkout stay unchanged. These consumer binaries include both optional libraries even for ordinary HTTP cases.

The build uses Bazel 9.3.1, the repository's pinned Rattle toolchain, `o3` on the consumer and the isolated OpenSSL provider. Both conditional verdicts must include the process and HTTPS foreign assumptions. Builds finish before timing. The Python client uses the system TLS library, a fresh local CA and the same disposable server certificate in every sample. It verifies the hostname, TLS 1.3 and HTTP/1.1 ALPN. Every request uses a fresh TCP connection and expects a terminal response. The client checks status, headers, framing, payload and EOF. A failed gate, mismatched response, unexpected thread-set change or incomplete process run fails the profile.

Each workload runs five times per transport. Within a round the driver runs the baseline and relevant candidate modes consecutively, reversing order on alternate rounds. Every timed sample starts a fresh server and makes eight untimed health requests. Both synchronous variants run two workers. Plaintext also has two queue slots. The readiness variant uses one I/O owner, two connection slots and one 16,520-byte completion allowance for a four-byte result. The driver uses at most two simultaneous connections. These are service configurations with the same offered workload and different thread counts.

| Case | Timed work per sample | Modes and controls |
| --- | --- | --- |
| `health` | 128 serial GETs with a seven-byte reply | Both synchronous revisions and candidate readiness |
| `idle` | Same 128 GETs with a second connected but idle peer | The idle client makes a successful request after timing |
| `hold` | Same 128 GETs after the peer receives two binary bytes | Baseline and candidate synchronous producer wait on a gate. Candidate readiness returns `Pending` and wakes via `BinarySignal`. The client releases and verifies the last byte and terminal chunk after timing. |
| `events` | Same 128 GETs between two acknowledged SSE events | Both synchronous revisions use `Response::sse`. This measures interference from one open stream. It provides no evidence about asynchronous SSE or event throughput. |
| `wait` | Same 128 GETs before the pending handler may send its response | A synchronous application wait on each revision and an admitted `CompletionSender` on the candidate. A control request releases the four-byte result. |
| `download` | Eight 8 MiB responses built from 16 KiB units containing every byte value | Both synchronous revisions and candidate readiness use identical HTTP chunk framing. Candidate `fixed` changes only the synchronous response framing to an exact `Content-Length`. The baseline has no fixed producer API. |
| `upload` | Eight 8 MiB fixed uploads and a six-byte acknowledgement each | The synchronous body reader and readiness consumer verify every byte in order. |
| `process` | Eight full 8 MiB downloads from `/usr/bin/head -c 8388608 /dev/zero` | Both revisions use the actual synchronous `ProcessStream` adapter, one isolated process group per transfer and identical child arguments. The reader validates all zero bytes and the terminal chunk. |
| `process-hold` | 128 health GETs while a second client stops reading an 8 MiB process response after the head | Both synchronous revisions use a 64 KiB requested receive buffer. After a 50 ms settling interval the same child must remain present throughout the timed burst. The client drains the response and checks reaping afterwards. |

The held-work gate, wake, final bytes and cleanup fall outside timed short requests. The synchronous gates sleep in 1 ms increments. Bulk payload throughput counts one direction only. Binary callback copies, socket behavior and TLS work are included. A readiness comparison changes both scheduling and callback APIs. It does not isolate a single code change. The profile does not measure Git repositories, file storage, RattleForge, unbounded fan-out or child-to-readiness adaptation.

## Evidence and limits

- `samples.jsonl` contains the commit, round, order, variant, transport, workload and every request duration in nanoseconds. A failed sample records its error and prevents a successful summary.
- `summary.json` reports medians, sample standard deviations, minima, maxima and paired percentage differences for each metric and scenario. The comparison uses the corresponding synchronous baseline in the same round. A zero denominator leaves percentage differences unavailable. `summary.md` gives a compact table and the range of paired server CPU changes. There is no aggregate winner.
- `transport-inputs.txt`, hashes, provider pins and conditional ledgers record runner and input identity. The two build hashes include the assembled benchmark source. Temporary credentials are outside the artifacts.
- End-to-end latency includes connection setup, TLS when enabled, payload generation or validation and client close. P50, P95 and P99 use nearest rank. Bulk P99 is the slowest of only eight transfers. Loopback client scheduling can limit throughput.
- Server CPU sums Linux per-thread `schedstat` execution time across a stable thread set. It excludes clients and children. Completed process downloads report separately the reaped children's CPU at Linux clock-tick resolution. Short-lived work can round to zero. No per-child CPU or RSS is attributed to the blocked child in the held interval. Memory is the server process high-water RSS through the end of timing, including startup and warm-up.
- The profile supplements the existing proof, wire and ordinary hot-path checks. Hosted scheduling and processor variation require repeated matched results before drawing conclusions. Publish the exact base and candidate revisions, run link, configuration and observed variation with any result.
