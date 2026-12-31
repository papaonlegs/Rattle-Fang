# Measure short requests during transfers and late responses

Use the [driver](run.sh) on one x86-64 Linux runner with the pinned
`setup-rattle` environment, Bazel 9.3.1, Python 3 and the OpenSSL command
line tools. Start at the repository root. Supply a fresh absolute output
path. For a matched ordinary HTTP comparison, also supply a clean checkout
of the reviewed earlier Fang revision with the same Rattle pin.

```sh
bash packages/fang-https-openssl/bench/mixed/run.sh "$RUNNER_TEMP/mixed" "$BASE_CHECKOUT"
```

Omit the second argument for comparisons within one revision. The default
runs four rounds on both listeners. `ROUNDS` accepts even values from 2 to
12. `TRANSPORT=tcp` runs the plaintext profiles without a TLS build.
`TRANSPORT=tls` runs only the TLS profiles and takes no earlier checkout.
The [provider](../../../fang-openssl-backend/README.md) defaults to
`isolated`. Set `OPENSSL_MODE=system` explicitly to use the installed
OpenSSL 3 development package. Keep provider choice fixed across a run.

The [three manual targets](BUILD.bazel) use the ordinary proof-enabled
toolchain, optimized consumers and no fallback. The [fixed-pool
control](control.rt) has a single route, one network worker and four
queue slots. The driver builds the identical control source against
each explicitly selected Fang tree. Both plaintext executables require
an empty foreign assumption set. The direct TLS executable requires
exactly the eight existing HTTPS imports. Check the build action graph
and proof evidence separately before attributing results to a revision.

## Workloads

Each arm starts a fresh server. After eight warm-up health checks, the
[independent client](peer.py) sends 1,024 requests for a seven-byte reply.
Mixed samples run 128 groups. One client starts a longer request while a
second client starts eight successive health checks. Both must finish
before the next group. This holds request counts fixed across arms. Every
request uses a fresh HTTP/1.1 connection. TLS uses a disposable local CA,
hostname validation, TLS 1.3 and HTTP/1.1 ALPN. Every response must match
its expected status, headers without duplicates, body and EOF.

Every mixed-profile client socket enables and checks `TCP_NODELAY`, including
the warmup and baseline arms. This prevents a small request following the
client's TLS Finished record from waiting for a delayed acknowledgement.
The inputs record this setting. Compare only runs with the same client
setting. The separate bulk transfer benchmark retains its original default.

| Pair | Left arm | Right arm |
| --- | --- | --- |
| `ordinary` (optional TCP) | Earlier Fang, standalone control | Current Fang, standalone control |
| `fixed-health` (TCP) | Standalone control | Same network limits with completion configured |
| `fixed-login` (TCP) | Immediate completion | Off-worker completion after a 4 ms sleep |
| `ready-health` | Ordinary route alone | Mixed router with idle application worker |
| `ready-login` | Immediate completion | Off-loop completion after a 4 ms sleep |
| `download` | Default media type | Validated media type and five application fields |
| `continue` | Final 401 and Token challenge | Exactly one 100, payload and final 200 |
| `admission-probe` | Instrumented refusal | Instrumented acceptance |
| `prefix-probe` | Immediate body without Expect | First 173 bytes sent with Expect before reading 100 |

Both [readiness listeners](runner.rt) use four slots. The [mixed
router](routes.rt) registers the ordinary route, two binary routes and a
completion route. All paths check nosniff and Referrer-Policy. Both login
arms finish with a 303 to a local destination and the same fixture cookie.
The zero-body completion reserves one owner and 16,512 initialized bytes.
Admission and delayed login use one scoped application worker with one
pending slot. The driver offers only one long request at a time. The
worker sleeps for 4 ms per job to model waiting. No credentials, real
authentication, file storage, database or Git process enter this workload.

The [metadata pair](https://github.com/hvckfy/Rattle-Fang/issues/765)
uses the same 1 MiB synthetic binary response, 16 KiB units and fixed
length in both arms. The typed arm adds private caching, attachment
disposition, ETag, Accept-Ranges and a fixture checksum field. The media
type and checksum are test values. Every payload block must match the
client's independent pattern. The [admission pairs](https://github.com/hvckfy/Rattle-Fang/issues/140)
declare 256 KiB. A refusal sends no 100 and a waiting client sends no body.
An accepted upload must deliver each byte to the sink in order.

## Interpret the results

- `host.txt` and `results/inputs.json` identify the checkout, local changes,
  environment, harness hashes, binaries and provider. Use clean checkouts
  for published results. The driver retains the conditional TLS ledger
  when applicable. It keeps temporary credentials outside the output.
- `results/samples.jsonl` retains per-request monotonic intervals, per-thread
  CPU time and sample metrics. A wire failure or missing overlap aborts
  the run. The [summary](measure.py) requires every arm in every round,
  reverses order on alternate rounds and reports medians, standard
  deviations, ranges and within-round percentages in `results/summary.json`.
  Zero denominators omit percentages. `results/summary.md` lists medians.
- Latencies include client work, connection setup, any TLS handshake,
  verification and close. Nearest-rank p99 and p99.9 apply separately to
  health and background traffic. Overlap includes only health intervals
  that intersect the other client request in their group. Consult the
  overlap count. With 128 background requests, p99.9 is the maximum.
  These intervals show client concurrency. They cannot establish that an
  individual request ran while a specific server callback was pending.
- Throughput divides all completed requests or transferred payload MiB by
  the sample wall time, including frame checks and waits between groups.
  Peak RSS is server VmHWM in KiB including startup. CPU sums Linux
  per-thread schedstat execution time across a stable server thread set.
  Client CPU is excluded. Loopback scheduling can limit throughput.
- Only the probe arms count bytes and worker occupancy. A TCP wrapper
  counts actual reads. Subtracting known warm-up and health requests gives
  upload bytes including heads. Both transports count bytes consumed by
  the application. The TLS adapter keeps encrypted socket reads private.
  Occupancy is wall time from worker pickup through notification divided
  by sample wall time. It includes sleep and excludes queue time, socket
  ownership and sink processing.
- The [completion comparison](https://github.com/hvckfy/Rattle-Fang/issues/508)
  measures a delayed response beside short traffic. Its scope excludes
  application deployment, saturation, proof mutation tests and broad
  throughput claims. Keep the project's ordinary benchmark and wire
  fixtures separate. Publish the exact revisions, build evidence, runner,
  counts and repeated variation with any results.
