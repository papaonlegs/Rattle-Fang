# HTTP admission, typed downloads and delayed responses

The [mixed workload](../../packages/fang-https-openssl/bench/mixed/README.md)
completed 134,144 requests across 120 samples with zero wire errors on
Debian 13, Linux 6.12.121, eight virtual CPUs on a Ryzen 7 5825U and
system OpenSSL 3.5.10. The clients used fresh loopback connections in a
private network namespace. The [four-round summary](mixed-http.json)
records both control binaries, their revisions, the harness digests,
dispersion and paired percentages. The [run ledger](runs.csv) records the
candidate as `mixed-http`. Use the default four rounds, both transports,
`OPENSSL_MODE=system` and the clean baseline listed in the JSON file.

- A rejected 256 KiB upload sent only the 118-byte HTTP head in the TCP
  admission probe. The sink consumed zero bytes on both transports. A
  successful request delivered exactly 262,144 bytes, including when a
  client sent 173 bytes before the interim reply. TLS socket bytes are
  unavailable. Worker occupancy includes the synthetic wait.
- Both download arms return the same 1 MiB body. Adding typed metadata
  reduced median TCP throughput from 511.60 to 500.35 MiB/s. The TLS
  medians were 67.03 and 67.12 MiB/s. The four pairs do not establish an
  improvement.
- Login exercises a 303 response with a cookie. The delayed arm includes
  a 4 ms sleep. Each group waits for its longer request, so aggregate RPS
  includes that delay. Compare the health latency columns to see the
  effect on short requests.
- In the short ordinary TCP control, CPU per request increased in four
  of four pairs. An earlier four-pair check using identical control
  digests gave changes of −0.19%, −3.87%, +14.91% and −10.91%.
  These samples each last about 0.2 s. The separate persistent-connection
  comparison uses a different client and connection policy.

## Follow-up on short requests

The TCP health control was repeated alone in [64 alternating pairs](ordinary-health.jsonl)
with identical server digests, 1,024 requests per arm and no errors across
131,072 requests. The candidate consumed more CPU per request in 25 of
64 pairs. The four-pair increase did not persist consistently.

| Metric | Candidate relative to baseline | 95% interval |
| --- | ---: | ---: |
| Server CPU per request | +0.30% | −2.87% to +3.57% |
| Requests per second | −0.66% | −3.40% to +2.16% |
| Health p99 | +1.69% | −3.28% to +6.91% |
| Peak RSS | +2.64% | −1.44% to +6.89% |

Each estimate is the geometric mean of paired ratios. Intervals use
Student’s t on the log ratios with 63 degrees of freedom. Small losses
remain compatible with these measurements. To repeat, use the same
control binaries and `sample` from `bench/mixed/measure.py` with TCP,
`health` and the baseline directory. Alternate which server goes first.
These additional observations are separate from the mixed run above.

## Persistent connections

A separate [controlled comparison](../controlled.py) used the same Debian
VM and private loopback. It paired `ad0d2d16` with `9fc217e`. The latter
has the same root server sources as the mixed run. Each of ten trials
used two copies of each build, sixteen repetitions and six workload
cells. Excluding lead-ins, all 251,658,240 requests succeeded with no
omissions. The final two trials wrote client reports to temporary memory
storage after a disk reserve check. The client, servers and request
counts were identical across all ten trials.

| Metric | Candidate relative to baseline | 95% interval |
| --- | ---: | ---: |
| Requests per second | +0.28% | −0.48% to +1.04% |
| Server CPU per request | −0.19% | −0.84% to +0.45% |
| p99 | −0.17% | −2.80% to +2.54% |
| Peak RSS | 0.00% | −0.13% to +0.13% |

The intervals across runs exclude a 1% loss in aggregate throughput and
CPU efficiency. They still allow a change of that size in p99 or in
individual workloads. In particular, after five trials CPU per request
rose 1.62% for plaintext at 256 connections. After ten it was +0.56%
(−1.15% to +2.29%). Neither the base nor the candidate A/A comparisons
excluded zero in the aggregate for these metrics.

## Mixed workload medians

Each cell gives the left and right arms in order. All latency columns
are in microseconds. Overlap counts health requests that intersect a
concurrent operation. Other p99 covers the concurrent operation itself.
A dash identifies a metric outside that arm's instrumentation.

| Protocol | Pair | Arms | RPS | CPU µs/req | Health p99 | Health p99.9 | Overlap p99 | Other p99 | KiB RSS | MiB/s | Worker % | Read B/job | Sink B/job |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| tcp | ordinary | baseline-health / control-health | 5325.95 / 5047.46 | 63.32 / 69.04 | 270.52 / 308.28 | 327.11 / 501.17 | — | — | 756.00 / 758.00 | — | — | — | — |
| tcp | fixed-health | control-health / fixed-health | 5253.92 / 5163.28 | 64.73 / 69.29 | 281.21 / 286.21 | 458.03 / 396.54 | — | — | 760.00 / 922.00 | — | — | — | — |
| tcp | fixed-login | fixed-inline / fixed-delayed | 5004.10 / 1960.85 | 74.25 / 88.90 | 411.56 / 409.65 | 633.54 / 551.33 | 463.65 / 409.65 | 640.67 / 4829.00 | 934.00 / 972.00 | — | — | — | — |
| tcp | ready-health | bare-health / ready-health | 5210.65 / 5155.45 | 73.28 / 70.40 | 333.71 / 371.19 | 406.05 / 738.56 | — | — | 932.00 / 1992.00 | — | — | — | — |
| tcp | ready-login | ready-inline / ready-delayed | 5332.28 / 1975.84 | 71.55 / 87.29 | 416.61 / 390.30 | 616.30 / 532.29 | 500.90 / 390.30 | 526.41 / 4843.51 | 1020.00 / 2040.00 | — | — | — | — |
| tcp | download | ready-default / ready-typed | 4604.36 / 4503.13 | 163.25 / 166.72 | 421.35 / 411.10 | 834.15 / 822.71 | 428.61 / 412.71 | 2667.93 / 2348.47 | 1028.00 / 1030.00 | 511.60 / 500.35 | — | — | — |
| tcp | continue | ready-refuse / ready-accept | 1979.17 / 1684.82 | 82.76 / 159.52 | 416.73 / 377.08 | 479.18 / 462.16 | 416.73 / 377.08 | 4854.04 / 5719.65 | 1020.00 / 1008.00 | 0.00 / 46.80 | — | — | — |
| tcp | admission-probe | probe-refuse / probe-accept | 1979.42 / 1620.77 | 81.82 / 181.49 | 393.83 / 540.56 | 499.31 / 864.94 | 393.83 / 540.56 | 4818.03 / 6436.43 | 1020.00 / 1008.00 | 0.00 / 45.02 | 90.16 / 74.04 | 118.00 / 262262.00 | 0.00 / 262144.00 |
| tcp | prefix-probe | probe-no-expect / probe-prefix | 1707.85 / 1688.94 | 157.62 / 151.47 | 464.92 / 352.02 | 608.47 / 401.22 | 464.92 / 352.02 | 6082.75 / 5643.14 | 1006.00 / 1008.00 | 47.44 / 46.91 | 77.73 / 76.94 | 262240.00 / 262262.00 | 262144.00 / 262144.00 |
| tls | ready-health | bare-health / ready-health | 572.86 / 550.04 | 1040.97 / 1086.41 | 2204.83 / 2604.61 | 2687.13 / 3021.53 | — | — | 9132.00 / 10192.00 | — | — | — | — |
| tls | ready-login | ready-inline / ready-delayed | 587.38 / 619.59 | 1085.65 / 1043.23 | 3530.23 / 2689.93 | 4286.18 / 3008.20 | 4062.19 / 2756.88 | 5527.59 / 8907.92 | 9230.00 / 9352.00 | — | — | — | — |
| tls | download | ready-default / ready-typed | 603.30 / 604.06 | 1181.34 / 1181.66 | 2778.42 / 2886.56 | 3202.62 / 3211.38 | 2950.41 / 3165.76 | 8265.38 / 7938.98 | 9332.00 / 9414.00 | 67.03 / 67.12 | — | — | — |
| tls | continue | ready-refuse / ready-accept | 625.74 / 615.64 | 1031.57 / 1111.20 | 2923.58 / 2703.72 | 3188.54 / 3191.37 | 2977.46 / 2800.57 | 9009.98 / 10571.64 | 9362.00 / 9342.00 | 0.00 / 17.10 | — | — | — |
| tls | admission-probe | probe-refuse / probe-accept | 619.44 / 572.65 | 1044.11 / 1186.52 | 2783.04 / 3289.06 | 3020.86 / 4268.58 | 2840.35 / 3347.21 | 8981.16 / 11872.85 | 9338.00 / 9292.00 | 0.00 / 15.91 | 28.14 / 26.04 | — | 0.00 / 262144.00 |
| tls | prefix-probe | probe-no-expect / probe-prefix | 578.35 / 560.15 | 1167.49 / 1218.59 | 2974.91 / 3235.32 | 4139.45 / 3878.16 | 3286.35 / 3417.92 | 11316.18 / 11278.80 | 9394.00 / 9354.00 | 16.07 / 15.56 | 26.32 / 25.49 | — | 262144.00 / 262144.00 |
