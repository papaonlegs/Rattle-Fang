# Fang, Gin, Axum and Keratine benchmarks

The [benchmark workflow](../.github/workflows/benchmarks.yml) measures complete HTTP exchanges over loopback. Compare servers within one run. A change of processor, client or CPU placement can move both throughput and latency.

- **Four servers on hosted Linux** — [1 and 16 clients](#routine-matrix), [64 to 1,024 clients](#extended-scaling-matrix) and [resource use](#server-resources).
- **Changes to Fang** — [ten paired trials on persistent connections](#controlled-core-comparison) and [optional package comparisons](../benchmarks/optional/README.md#find-a-comparison).
- **Other experiments** — [CPU placement with Axum](#comparison-with-axum-on-a-separate-machine), [fixed request rates](#fixed-rate-results), [worker capacity](#explicit-worker-capacity-evidence), [waiting handlers](#blocking-and-asynchronous-waiting-comparison) and [sync operations](#sync-operations).
- **Reproduction** — [workload](#workload), [metrics](#metrics-and-artifacts) and [hosted runs](#reproduce-on-hosted-linux).

## Latest verified results

Both hosted runs tested [`82df164`](https://github.com/hvckfy/Rattle-Fang/commit/82df164e85b5ba38fdbbea3dfb8491f161a3c9f0) after [#783](https://github.com/hvckfy/Rattle-Fang/pull/783). The [server fixtures](#server-settings) use Fang with 64 workers, Gin 1.12.0, Axum 0.8.9 and Keratine at `5d84eab` with the benchmark backlog patch. All four request a listen backlog of 4,096. Fang and Keratine use proof-enabled O3 builds with Rattle `3237c149` and Bazel 9.3.1.

The native Linux [HTTP/1.1 client](../benchmarks/client/main.c) and each server shared four logical CPUs. Clients sent requests as soon as the preceding response arrived. Keep-alive allowed up to 16 requests per connection. New TCP opened one connection per request. With 1,024 clients each sent only four measured requests. Static JSON measures delivery of pre-encoded bytes. Fang also validates the response bytes.

Each cell shows the median of two samples in opposite server orders, with a fresh process, warm-up and 4,096 measured requests per sample. P99 is the midpoint of two per-sample percentiles. The short runs can expose large differences, but cannot resolve small gaps reliably. Higher throughput and lower P99 are preferable.

### Routine matrix

[Run 52932317189, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52932317189) used an AMD EPYC 9V74 on Ubuntu 24.04. All 64 samples passed. The servers completed **262,144 measured requests** with zero errors and zero omissions.

Fang had the highest median throughput and lowest median P99 in all eight cases in this run. At 16 keep-alive clients the throughput difference relative to Axum was +34.6% for plaintext and +28.4% for static JSON. With new connections it was +20.5% and +28.0%, respectively.

<!-- figure: routine -->

| Payload | Mode | Clients | Fang req/s | Gin req/s | Axum req/s | Keratine req/s | Fang P99 ms | Gin P99 ms | Axum P99 ms | Keratine P99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 1 | 33,009 | 19,506 | 28,046 | 29,689 | 0.070 | 0.132 | 0.092 | 0.075 |
| Plaintext | New TCP | 1 | 13,023 | 7,785 | 8,798 | 11,856 | 0.089 | 0.150 | 0.136 | 0.091 |
| Plaintext | Keep-alive | 16 | 141,785 | 81,393 | 105,368 | 100,688 | 0.335 | 1.861 | 0.671 | 0.711 |
| Plaintext | New TCP | 16 | 40,848 | 26,986 | 33,908 | 34,207 | 0.640 | 1.740 | 0.909 | 1.013 |
| Static JSON | Keep-alive | 1 | 31,746 | 19,465 | 29,339 | 30,669 | 0.069 | 0.135 | 0.092 | 0.074 |
| Static JSON | New TCP | 1 | 13,029 | 7,709 | 8,694 | 12,333 | 0.089 | 0.153 | 0.139 | 0.094 |
| Static JSON | Keep-alive | 16 | 142,236 | 84,531 | 110,816 | 97,298 | 0.321 | 1.509 | 0.659 | 0.978 |
| Static JSON | New TCP | 16 | 42,374 | 26,913 | 33,104 | 34,982 | 0.632 | 1.684 | 0.983 | 0.985 |

The two plaintext keep-alive samples at 16 clients illustrate the spread. Fang served 143,118 and 140,453 requests/s. Axum served 103,670 and 107,066. Their respective P99s were 0.340 and 0.331 ms for Fang, 0.732 and 0.611 ms for Axum. Small differences such as the single-client plaintext P99 gap between Fang and Keratine on new connections need longer runs.

### Extended scaling matrix

[Run 52942545289, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52942545289) used an AMD EPYC 9V45 on Ubuntu 24.04. It repeated the 1- and 16-client cases and added 64, 256 and 1,024 clients. All 160 samples passed with **655,360 measured requests**, zero errors and zero omissions.

Fang had the highest median throughput in all 12 cases at 64 to 1,024 clients. Latency depended on the workload. At 64 keep-alive clients with plaintext, Fang served 2.6% more requests per second than Axum, but its P99 was 47.8% higher. With 1,024 clients and new TCP connections, Fang served 19.9% more plaintext requests per second and had 31.3% lower P99.

<!-- figure: extended -->

| Payload | Mode | Clients | Fang req/s | Gin req/s | Axum req/s | Keratine req/s | Fang P99 ms | Gin P99 ms | Axum P99 ms | Keratine P99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 64 | 166,791 | 115,821 | 162,557 | 125,639 | 6.503 | 7.061 | 4.401 | 4.819 |
| Plaintext | New TCP | 64 | 55,529 | 42,644 | 50,832 | 48,739 | 4.783 | 6.313 | 4.921 | 4.137 |
| Plaintext | Keep-alive | 256 | 118,004 | 101,756 | 111,057 | 98,616 | 19.230 | 13.252 | 20.430 | 17.962 |
| Plaintext | New TCP | 256 | 51,252 | 43,310 | 46,185 | 43,964 | 15.021 | 15.549 | 23.609 | 18.267 |
| Plaintext | Keep-alive | 1,024 | 91,621 | 67,856 | 86,782 | 66,311 | 18.603 | 24.542 | 19.694 | 26.901 |
| Plaintext | New TCP | 1,024 | 50,704 | 38,958 | 42,296 | 42,668 | 22.302 | 30.357 | 32.454 | 31.033 |
| Static JSON | Keep-alive | 64 | 162,633 | 118,032 | 140,071 | 124,276 | 7.269 | 5.673 | 8.754 | 4.756 |
| Static JSON | New TCP | 64 | 57,552 | 43,886 | 52,008 | 50,370 | 4.382 | 4.910 | 4.176 | 3.526 |
| Static JSON | Keep-alive | 256 | 149,053 | 103,772 | 111,410 | 102,138 | 10.867 | 14.663 | 19.212 | 16.831 |
| Static JSON | New TCP | 256 | 49,261 | 38,938 | 43,504 | 43,350 | 17.736 | 14.543 | 19.841 | 16.582 |
| Static JSON | Keep-alive | 1,024 | 87,969 | 67,202 | 82,864 | 68,423 | 19.648 | 25.839 | 20.778 | 26.220 |
| Static JSON | New TCP | 1,024 | 45,806 | 37,015 | 40,690 | 42,010 | 25.674 | 30.586 | 34.645 | 25.983 |

**Variation between repetitions.** At 256 keep-alive clients with plaintext, Fang's P99 went from 12.348 to 26.112 ms and Axum's from 14.166 to 26.694 ms. Fang served 140,279 and 95,728 requests/s. Axum served 130,021 and 92,093. Both servers slowed in the second repetition. These samples alone cannot identify the cause.

#### Why Gin had a lower P99 at 256 plaintext clients

The client opened 256 connections and sent 16 requests on each. The [timer](https://github.com/hvckfy/Rattle-Fang/blob/82df164e85b5ba38fdbbea3dfb8491f161a3c9f0/benchmarks/client/main.c#L236-L285) starts before connecting on the first request. For both Fang and Gin, all 41 slowest requests in each repetition were first requests. In the second repetition, 61 of Fang's first requests took over 20 ms. None of Gin's did.

| Server | Repetition | All 4,096 requests, P99 ms | First request on each of 256 sockets, P99 ms | Remaining 3,840 requests, P99 ms |
| --- | ---: | ---: | ---: | ---: |
| Fang | 1 | 12.348 | 18.967 | 2.561 |
| Gin | 1 | 12.859 | 20.301 | 6.976 |
| Fang | 2 | 26.112 | 27.339 | 1.289 |
| Gin | 2 | 13.645 | 14.768 | 5.326 |

To reproduce the breakdown, read `latency_ns` in each [extended run artifact](https://github.com/hvckfy/Rattle-Fang/actions/runs/52942545289/artifacts/18323085176) sample for plaintext keep-alive at 256 clients. The [client writes values in client order](https://github.com/hvckfy/Rattle-Fang/blob/82df164e85b5ba38fdbbea3dfb8491f161a3c9f0/benchmarks/client/main.c#L487-L508). Take the first of every 16 values starting at index zero, then compute the nearest-rank P99 separately for that group and the rest. The headline includes both groups. The samples do not separate connection setup, server processing and client scheduling.

#### Lower client counts on the extended runner

Use these rows to study scaling on the same host. For example, with 16 clients and plaintext keep-alive, Fang served 202,802 requests/s here and 141,785 on the routine runner at the same revision. With one such client, Keratine had the highest throughput and lowest P99 on the extended runner.

| Payload | Mode | Clients | Fang req/s | Gin req/s | Axum req/s | Keratine req/s | Fang P99 ms | Gin P99 ms | Axum P99 ms | Keratine P99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plaintext | Keep-alive | 1 | 37,907 | 29,534 | 36,860 | 38,993 | 0.055 | 0.083 | 0.060 | 0.049 |
| Plaintext | New TCP | 1 | 16,933 | 12,562 | 12,342 | 14,629 | 0.068 | 0.095 | 0.098 | 0.238 |
| Plaintext | Keep-alive | 16 | 202,802 | 125,879 | 155,145 | 134,108 | 0.222 | 1.044 | 0.589 | 0.681 |
| Plaintext | New TCP | 16 | 57,951 | 40,860 | 48,198 | 49,996 | 0.507 | 1.053 | 0.692 | 0.648 |
| Static JSON | Keep-alive | 1 | 40,181 | 28,673 | 36,200 | 37,456 | 0.046 | 0.085 | 0.061 | 0.050 |
| Static JSON | New TCP | 1 | 17,294 | 12,537 | 13,321 | 16,253 | 0.068 | 0.095 | 0.092 | 0.072 |
| Static JSON | Keep-alive | 16 | 185,914 | 124,607 | 155,158 | 133,253 | 0.257 | 1.179 | 0.418 | 0.642 |
| Static JSON | New TCP | 16 | 54,822 | 40,405 | 46,372 | 47,292 | 0.611 | 1.157 | 0.726 | 0.805 |

### Server resources

Ranges include all samples in the named run. Server CPU is a percentage of one logical CPU during the client window. Short samples are sensitive to the clock tick. Peak RSS includes warm-up. Executable sizes matched between runs. See [metric definitions](#metrics-and-artifacts).

| Server | Routine CPU % | Extended CPU % | Routine peak RSS MiB | Extended peak RSS MiB | Executable bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fang | 36.6–184.0 | 35.2–125.8 | 1.42–3.91 | 1.43–3.92 | 672,864 |
| Gin | 99.1–201.6 | 78.8–166.4 | 14.21–15.45 | 14.77–34.42 | 20,695,375 |
| Axum | 48.7–124.7 | 36.6–157.8 | 3.62–4.44 | 3.66–19.59 | 1,887,648 |
| Keratine | 42.6–140.3 | 36.6–252.0 | 1.72–5.53 | 1.72–6.60 | 870,264 |

### Controlled core comparison

The [ten paired trials on Debian](../benchmarks/optional/mixed-http.md#persistent-connections) compare two Fang builds, `ad0d2d16` and `9fc217e`, on persistent connections. All 251,658,240 measured requests succeeded with no omissions. Two copies of each build ran on the same VM. The intervals below cover the aggregate change across trials.

| Metric | Candidate relative to baseline | 95% interval |
| --- | ---: | ---: |
| Requests per second | +0.28% | −0.48% to +1.04% |
| Server CPU per request | −0.19% | −0.84% to +0.45% |
| P99 latency | −0.17% | −2.80% to +2.54% |
| Peak RSS | 0.00% | −0.13% to +0.13% |

All four intervals include zero. The data rule out a 1% loss in aggregate throughput under these conditions. A change of that size remains possible for P99 or an individual workload.

For other workloads, see the [mixed HTTP/1.1 experiment](../benchmarks/optional/mixed-http.md), [Git operations](../benchmarks/optional/README.md#reviewed-git-operations), [file transfers](../packages/fang-files/ready/consumer/README.md#debian-comparison) and [worker saturation](../benchmarks/optional/workers.md#sustained-saturation-and-recovery).

## Comparison with Axum on a separate machine

This earlier comparison isolates CPU placement on a Debian VM at `88e46a5`. With two server CPUs and six client CPUs, Fang served 10% to 34% more keep-alive requests per second than Axum at 16, 64 and 256 clients. The throughput interval at 1,024 clients includes zero. Axum handled more requests with [two CPUs each](#where-axum-leads-two-cpus-each) and with [256 clients waiting on 64 blocking workers](#handlers-that-wait-1-ms).

The machine, client and repetition count differ from the [hosted measurements](#latest-verified-results). Compare rows within each experiment.

- **Machine:** one Debian 13 KVM virtual machine with 8 vCPUs of an AMD Ryzen 7 5825U. Server and client use loopback in their own network namespace.
- **Fang:** [`88e46a5`](https://github.com/hvckfy/Rattle-Fang/commit/88e46a5) with [#659](https://github.com/hvckfy/Rattle-Fang/pull/659), which reads the clock less often. It is an O3 build with proofs enabled and has 64 fixed workers. Later commits up to `3ff181b` change only tests under `src/`. Release `v0.2.0` does not contain this change.
- **Axum:** 0.8.9, the locked release build. The [server settings](#server-settings) differ. For example, Axum enforces no timeouts or connection limits.
- **Load:** the [Go client used for that comparison](https://github.com/hvckfy/Rattle-Fang/blob/88e46a5/benchmarks/client/main.go) sends `GET /plaintext` without pacing. A keep-alive connection carries 16 requests, a new TCP connection one.
- **CPUs:** `2+6` gives two CPUs to the server and six others to the client. `Shared 4` gives both the same four.
- **Values:** medians of four repetitions in a Williams square, the order of the [controlled comparison](#controlled-comparison). A change is the mean of the four paired log ratios against Axum, so it can differ from the ratio of the medians. Parentheses give 95% intervals. An interval that includes zero shows no clear difference.

### When the server is the limit

This table and the next one come from the first run. This one uses `2+6`. The server uses 80% to 96% of its two CPUs and the client 59% to 83% of its six.

| Mode | Clients | Fang req/s | Axum req/s | Req/s change | Server CPU per request | Fang/Axum P50 ms | Fang/Axum P99 ms | P99 change | Fang/Axum peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Keep-alive | 16 | 110,831 | 81,222 | +34% (+21 to +47) | -23% (-30 to -14) | 0.12 / 0.18 | 0.42 / 0.54 | -24% (-37 to -8) | 3.9 / 3.8 |
| Keep-alive | 64 | 110,277 | 97,692 | +12% (+5 to +20) | -11% (-17 to -4) | 0.51 / 0.59 | 2.50 / 2.25 | +13% (-5 to +34) | 3.9 / 4.8 |
| Keep-alive | 256 | 106,166 | 96,444 | +10% (+4 to +17) | -14% (-18 to -8) | 1.98 / 2.24 | 9.60 / 6.42 | +31% (-32 to +153) | 3.9 / 8.1 |
| Keep-alive | 1,024 | 94,815 | 84,676 | +10% (-2 to +25) | -14% (-22 to -5) | 8.26 / 3.86 | 32.32 / 51.50 | -36% (-58 to -1) | 3.9 / 20.3 |
| New TCP | 64 | 31,722 | 32,418 | -1% (-6 to +5) | -8% (-11 to -5) | 1.32 / 1.46 | 9.91 / 8.48 | +16% (+1 to +33) | 3.9 / 4.5 |

- **Requests per second:** Fang leads with 16, 64 and 256 keep-alive clients. With 1,024, its median is higher, but the interval includes zero.
- **P99:** lower with 16 and 1,024 keep-alive clients. With 64 and 256, the medians are higher and the intervals include zero.
- **P50 with 1,024 clients:** about twice that of Axum. A server that serves waiting connections evenly has a higher P50 and a lower P99 than one that favors a few. That fits this cell, but the run does not measure the service order.
- **New connections:** about the same requests per second. Fang uses 8% less server CPU per request, and its P99 is 16% higher.
- **Memory:** Fang stays at 3.9 MiB for every client count. Axum grows from 3.8 to 20.3 MiB.

### Other CPU placements

| CPUs | Mode | Clients | Fang req/s | Axum req/s | Req/s change | Server CPU per request | Fang/Axum P99 ms | P99 change | Fang/Axum peak RSS MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared 4 | Keep-alive | 16 | 76,854 | 63,293 | +21% (+17 to +26) | -27% (-31 to -23) | 1.00 / 0.98 | +0% (-12 to +14) | 3.9 / 4.4 |
| Shared 4 | Keep-alive | 64 | 86,850 | 76,385 | +14% (+12 to +17) | -18% (-19 to -16) | 3.75 / 3.23 | +11% (+0.5 to +24) | 3.9 / 6.2 |
| Shared 4 | Keep-alive | 256 | 82,797 | 71,888 | +14% (-13 to +49) | -23% (-42 to +3) | 14.79 / 14.54 | -4% (-43 to +63) | 3.9 / 10.5 |
| Shared 4 | Keep-alive | 1,024 | 79,394 | 70,983 | +7% (-7 to +22) | -17% (-33 to +3) | 50.59 / 49.08 | +2% (-15 to +23) | 3.9 / 25.0 |
| Shared 4 | New TCP | 16 | 19,324 | 16,821 | +16% (+4 to +28) | -26% (-32 to -19) | 2.66 / 2.77 | -6% (-26 to +19) | 3.9 / 3.9 |
| Shared 4 | New TCP | 256 | 20,793 | 19,502 | +6% (-7 to +21) | -20% (-33 to -5) | 46.13 / 50.85 | -10% (-28 to +14) | 3.9 / 7.7 |
| 4+4 | Keep-alive | 16 | 89,296 | 84,198 | +5% (-2 to +14) | -16% (-20 to -12) | 0.66 / 0.58 | +14% (+2 to +28) | 3.9 / 4.2 |
| 4+4 | Keep-alive | 64 | 105,669 | 97,882 | +8% (+1 to +15) | -17% (-24 to -11) | 3.05 / 2.57 | +17% (-15 to +59) | 3.9 / 5.8 |
| 4+4 | Keep-alive | 256 | 101,500 | 102,983 | -1% (-5 to +2) | -17% (-19 to -15) | 11.57 / 10.66 | +11% (-21 to +54) | 3.9 / 9.9 |
| 4+4 | Keep-alive | 1,024 | 90,538 | 93,839 | -3% (-11 to +6) | -23% (-30 to -16) | 44.22 / 43.02 | +3% (-38 to +70) | 3.9 / 22.7 |
| 4+4 | New TCP | 16 | 24,610 | 23,855 | +3% (-3 to +9) | -27% (-30 to -24) | 2.65 / 2.46 | +7% (+0.4 to +14) | 3.9 / 4.0 |
| 4+4 | New TCP | 256 | 22,636 | 22,837 | -1% (-5 to +3) | -27% (-29 to -24) | 40.73 / 40.97 | -2% (-12 to +9) | 3.9 / 7.3 |
| 2+2 | Keep-alive | 16 | 51,913 | 57,619 | -10% (-14 to -4) | -20% (-24 to -15) | 1.29 / 1.13 | +12% (-30 to +78) | 3.9 / 3.8 |
| 2+2 | Keep-alive | 64 | 68,559 | 72,428 | +2% (-22 to +33) | -22% (-27 to -17) | 3.24 / 3.30 | -13% (-55 to +69) | 3.9 / 5.0 |
| 2+2 | Keep-alive | 256 | 61,419 | 64,090 | -5% (-10 to +1) | -20% (-25 to -15) | 13.81 / 12.20 | +9% (-12 to +36) | 3.9 / 8.3 |
| 2+2 | Keep-alive | 1,024 | 51,136 | 50,363 | +1% (-4 to +7) | -30% (-34 to -26) | 72.01 / 81.83 | -17% (-43 to +21) | 3.9 / 22.7 |
| 2+2 | New TCP | 16 | 14,520 | 14,187 | +4% (-4 to +13) | -41% (-44 to -38) | 5.13 / 5.44 | -2% (-14 to +10) | 3.9 / 3.6 |
| 2+2 | New TCP | 256 | 14,010 | 13,839 | +1% (-2 to +4) | -39% (-43 to -36) | 40.99 / 46.21 | -9% (-19 to +3) | 3.9 / 6.4 |

- **Shared CPUs:** Fang serves 21% and 14% more keep-alive requests with 16 and 64 clients. With 256 and 1,024 the medians are higher, but the intervals include zero.
- **`4+4`:** Fang serves 8% more keep-alive requests with 64 clients. The other cells show no clear difference in requests per second.
- **New connections:** Fang serves 16% more with 16 clients on shared CPUs. The other cells show no clear difference. In `4+4` and `2+2` the client uses 89% to 94% of its CPUs, so these cells say little about what either server can do.
- **P99:** in three cells the interval lies above zero: `4+4` with 16 clients in both modes, and shared CPUs with 64 keep-alive clients. In no cell of this table does it lie below zero.
- **Server CPU per request:** 16% to 41% lower. With 256 and 1,024 keep-alive clients on shared CPUs, the interval includes zero.

### Where Axum leads: two CPUs each

A second run repeats three `2+2` keep-alive cells and adds a second copy of each binary. The difference between two copies of the same binary is noise. The load is requests per second times CPU time per request, as a share of the two CPUs.

| Clients | Server | Req/s | Req/s change | Server CPU µs/request | Client CPU µs/request | Server/client load % | Server context switches/request | P99 ms | P99 change |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 16 | Axum | 63,241 | — | 20.7 | 23.8 | 65 / 75 | 0.29 | 0.99 | — |
| 16 | Axum, second copy | 62,899 | -2% (-10 to +8) | 21.1 | 24.0 | 66 / 76 | 0.31 | 1.00 | -4% (-48 to +80) |
| 16 | Fang | 58,079 | -12% (-23 to -0.1) | 16.9 | 26.8 | 49 / 78 | 0.83 | 1.02 | +25% (-25 to +105) |
| 16 | Fang, second copy | 58,011 | -9% (-14 to -3) | 16.8 | 26.8 | 49 / 78 | 0.83 | 1.05 | -2% (-36 to +51) |
| 64 | Axum | 78,982 | — | 20.0 | 24.1 | 79 / 95 | 0.22 | 2.76 | — |
| 64 | Axum, second copy | 75,816 | -3% (-7 to +2) | 20.1 | 24.0 | 76 / 91 | 0.23 | 4.17 | +33% (+5 to +70) |
| 64 | Fang | 72,514 | -8% (-15 to +1) | 15.9 | 25.8 | 58 / 93 | 0.64 | 2.90 | +6% (-44 to +100) |
| 64 | Fang, second copy | 70,771 | -10% (-12 to -7) | 16.0 | 26.5 | 57 / 94 | 0.67 | 4.01 | +29% (-23 to +116) |
| 256 | Axum | 70,938 | — | 19.8 | 24.5 | 70 / 87 | 0.22 | 11.53 | — |
| 256 | Axum, second copy | 70,237 | -2% (-8 to +3) | 20.1 | 24.4 | 70 / 86 | 0.23 | 12.25 | +7% (-11 to +29) |
| 256 | Fang | 65,431 | -8% (-18 to +4) | 16.3 | 26.9 | 53 / 88 | 0.62 | 12.94 | +12% (-17 to +51) |
| 256 | Fang, second copy | 67,533 | -5% (-10 to +0.2) | 15.9 | 26.4 | 54 / 89 | 0.62 | 11.95 | +3% (-12 to +21) |

- **Requests per second:** Fang serves 5% to 12% fewer, although its server CPU per request is 17% to 20% lower. Three of the six intervals include zero. The first run, in the table above, shows a clear difference only with 16 clients and none with 1,024.
- **The server is not the limit:** Fang uses 49% to 58% of its two CPUs and Axum 65% to 79%.
- **The load generator is the probable limit:** a request to Fang costs the client process 7% to 16% more CPU time. The client load is nearly the same for both servers, so fewer requests fit into it. With 64 clients it is above 90%, which marks a [client-limited sample](#fixed-rate-matrix) in the fixed-rate matrix. With 16 and 256 clients it is 75% to 89%.
- **Reason:** not proven. The workers of Fang sleep more often, with 0.62 to 0.83 context switches per request against 0.22 to 0.31, so a send of the client has to wake a worker more often. [Hosted traces](https://github.com/hvckfy/Rattle-Fang/issues/425#issuecomment-8174283089) with 16 clients at a fixed rate of 65% show 0.69 such wakes per request with Fang and 0.19 with Axum, and 6.1 against 5.2 µs for the send. The client itself does not wake more often there: it sleeps 28% less often with Fang.
- **P99:** no clear difference. Every interval of Fang includes zero, and the second copy of Axum is 33% above the first with 64 clients. [Issue #425](https://github.com/hvckfy/Rattle-Fang/issues/425) tracks P99 with two CPUs each. Hosted runs at a fixed rate show a higher P99 of Fang [in the tested 65% and 80% cells](#16-clients-with-two-cpus-each).

### Handlers that wait 1 ms

Here every handler waits 1 ms before it answers 256 keep-alive clients on `4+4`. Axum awaits a Tokio timer. Fang either sleeps in the handler, which holds a worker, or parks the response with [`Response::defer_after`](ASYNC_HANDLERS.md).

| Server | Req/s | Req/s change | Server CPU µs/request | CPU change | P50 ms | P99 ms | P99 change | Peak RSS MiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Axum | 62,376 | — | 21.4 | — | 2.55 | 17.51 | — | 9.2 |
| Fang, blocking, 64 workers | 45,667 | -27% (-34 to -19) | 31.7 | +54% (+38 to +72) | 4.49 | 19.63 | +15% (-67 to +307) | 3.9 |
| Fang, blocking, 256 workers | 63,672 | +3% (-6 to +14) | 33.3 | +61% (+28 to +101) | 1.97 | 28.81 | +64% (-65 to +661) | 12.9 |
| Fang, deferred, 64 workers | 64,951 | +3% (-8 to +15) | 46.4 | +118% (+90 to +151) | 2.86 | 14.57 | -5% (-71 to +205) | 4.9 |

- **64 blocking workers are too few:** at most 64 requests wait at once, so a wait of 1 ms keeps the server below 64,000 requests per second. In the first run, the same cell gives -30% requests per second and 84% higher P99.
- With **256 workers or deferred replies**, both throughput estimates are 3% above Axum. Both intervals include zero.
- **Both have a cost:** 256 workers use 12.9 MiB instead of 3.9 MiB, and 61% more server CPU per request than Axum. The deferred reply uses 4.9 MiB, but about 2.2 times the server CPU of Axum. Each deferred wait creates its own kernel timer. [Issue #299](https://github.com/hvckfy/Rattle-Fang/issues/299) tracks this cost.
- **P99:** it varies too much between the repetitions of this run to compare the servers.
- **With 16 clients, Fang leads:** in the first run, its blocking handler serves 13,369 requests per second against 6,855. P50 is 1.18 ms against 2.45 ms. The probable reason is the [millisecond granularity](https://docs.rs/tokio/1.54.2/tokio/time/fn.sleep.html) of the Tokio timer, which matters for a wait this short. Do not expect the same lead with longer waits. New TCP connections give the same lead with 16 clients and no clear difference with 256.

To pick a method for your handler, see [how a handler waits](ASYNC_HANDLERS.md#choose-how-a-handler-waits).

### Limits of this comparison

- It covers one machine with one processor model and four repetitions per cell. About one in twenty intervals misses zero by chance.
- A 13-byte response over loopback does not show how the servers compare with large bodies, many headers or routes, TLS or a real network.
- The [report of the first run](https://github.com/hvckfy/Rattle-Fang/issues/191#issuecomment-8166281297) also lists the Fang revision before #659. The second run and the waiting handlers with 256 workers and deferred replies are reported in [#425](https://github.com/hvckfy/Rattle-Fang/issues/425#issuecomment-8170939733) and [#299](https://github.com/hvckfy/Rattle-Fang/issues/299#issuecomment-8170940133).

### An application on each framework

[Fang-Atuin](https://github.com/hvckfy/Fang-Atuin) is an experimental Atuin-compatible sync server on Fang. Its repository measures it against the original Atuin server, which is built on Axum. See its [README](https://github.com/hvckfy/Fang-Atuin#readme) for the results and conditions. That comparison covers two servers with different database access and application code. It does not compare the two frameworks.

## Historical Fang and Gin baseline

These two hosted runs at [`6cfd196`](https://github.com/hvckfy/Rattle-Fang/commit/6cfd1966e0ea8b962b177dda29c8ef8bee654af5) preserve the original two-server comparison. See the [four-server measurements](#latest-verified-results) for the newer workload. Separate experiments cover [Axum](#axum), [Keratine](#keratine-comparison) and [equal request rates](#equal-request-rates).

### Earlier routine results

**With 16 keep-alive clients, Fang handles more requests per second for both payloads, but its P99 latency is higher.** For plaintext, P99 is 1.86 ms for Fang and 1.11 ms for Gin. With a new TCP connection for every request, Gin leads on both measures at 16 clients.

The [routine run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644533668) uses an AMD EPYC 9V45. Each value is the median of two samples. Both deltas use `(Fang / Gin - 1) × 100%`. A positive P99 delta means higher latency.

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

### Earlier extended results

The [extended run](https://github.com/hvckfy/Rattle-Fang/actions/runs/50644825269) uses an Intel Xeon 6975P. This table adds 64, 256 and 1,024 clients with the same two-sample calculation. Its `results.json` also includes the 1- and 16-client cases.

**Read the 256-client plaintext result with care.** With new connections, Fang's two P99 samples span 9.40 to 1,047.78 ms. The median of these two measurements hides the difference between them.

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

#### Why the results vary

Both baseline runs passed the generator tests on `ubuntu-24.04` image `20261129.29.1`. Each measured sample completed 4,096 requests without errors. The workflow records `results.json`, server and client logs and per-request measurements. The runners use different processors. The earlier pre-poll and optimized PR runs also differ (Xeon 8573C and EPYC 7763), so these runs cannot isolate the effect of polling.

- **256 clients, plaintext, new TCP.** Fang handled roughly 3.7–3.9k req/s in both samples versus 38–39k for Gin. Fang's CPU use was 9.37% and 11.64%. Static JSON did not show the same gap.
- **1,024 clients, plaintext, new TCP.** Fang handled 3,823.63 and 34,654.20 req/s. P99 stayed near 49 ms while CPU use ranged from 9.85% to 60.77%.

[Extended run 50647136389](https://github.com/hvckfy/Rattle-Fang/actions/runs/50647136389) tested `021d9e65c01b23b82e0d33039f06f2e167510520` on a Xeon 8573C with the same Ubuntu image. Every sample completed 4,096 requests without errors. These repetitions used a different processor from the earlier extended run.

| Payload | Mode | Clients | Fang sample 1 (req/s) | Fang sample 2 (req/s) |
| --- | --- | ---: | ---: | ---: |
| Plaintext | New TCP | 256 | 3,846.66 | 36,223.41 |
| Static JSON | Keep-alive | 256 | 111,770.28 | 3,867.21 |
| Static JSON | Keep-alive | 1,024 | 66,659.48 | 4,054.37 |
| Static JSON | New TCP | 1,024 | 3,652.13 | 3,723.52 |

Some low-throughput samples had P99 near 1.05 seconds, others near 13–44 ms. Batch timing includes synchronized worker release, dials, response validation, socket close and the last worker's completion. Per-request timing excludes the final socket close. These short batches cannot establish a sustained throughput ceiling or a common cause.

#### Scope of the comparisons

Static JSON measures delivery of pre-encoded bytes. It excludes object serialization and request binding. The ordinary workflow compares four servers. Specialized matrices identify their own participants and revisions.

See [two-CPU affinity](#two-cpus-each-for-server-and-client) and [resident memory attribution](#resident-memory-attribution) for diagnostic runs. Keep [WebSocket sessions](../benchmarks/websocket/README.md) separate from HTTP measurements. The [Strike comparison](#dedicated-strike-comparison-unproved-external) uses a separate UNPROVED external build.

## When to run benchmarks

Benchmark a change that can affect work done on every request or connection.

| Trigger | Applies to |
| --- | --- |
| Automatic on pull requests | Any change under `src/`, `proofs/` or `benchmarks/`, to build files, toolchain pins, `.github/` or `scripts/`, and any path that the [classifier](../scripts/classify-ci-changes.py) does not recognize. A later push can reuse a successful run of an earlier head of the same pull request when it changes none of these. |
| Automatic on `master` | Pushes that match the path filter in the [workflow](../.github/workflows/benchmarks.yml). |
| `benchmark` label required | Changes outside the automatic paths, such as an optional package or a tool, when the pull request claims a performance effect or affects work done on each request. |
| Not needed | Documentation, tests, proofs that leave production code unchanged, and helpers that run only when a handler calls them. CI may still run the workload if the change is in an automatic path. |

The pull request author adds the label, and the reviewer checks the choice. Adding it starts the workload for the current head. Each later push runs the workload again until the label is removed. Other labels have no effect on this workload; `benchmark-controlled` starts the separate [controlled comparison](#controlled-comparison), `benchmark-controlled-new-tcp` the [controlled new-TCP profile](#controlled-new-tcp-profile), and `benchmark-http2` the [HTTP/2 comparison](#http2-comparison). On a pull request from a fork, the label takes effect on the next push; to start it sooner, a maintainer reruns all jobs of the latest **Fang benchmarks** run. If CI cannot read the labels or classify the changed paths, it runs the workload. Otherwise the required `benchmark` check is skipped, which does not block merging.

On an issue, the label means that the work is expected to provide benchmark evidence. By roadmap item:

- **FANG-030, FANG-031:** expected.
- **FANG-022:** when a policy runs on each request.
- **FANG-035:** only when production code changes.
- **FANG-024, FANG-025, FANG-034:** normally not needed.
- **FANG-010:** one manual `extended` run before a release, and one [controlled comparison](#controlled-comparison) of the release commit with the previous release. The second shows small regressions that add up over many changes. Both are for information and not a release gate.

The automatic workload compares frameworks and cannot resolve a change of about 1%. For a change to request reading, dispatch, serialization, workers or connection handling, add `benchmark-controlled` as well. An opt-in feature that touches this path needs it too, to check the cost while the feature is off.

The [ordinary request path budget](../tools/hot-path/README.md) runs for each change under `src/`. It counts the machine code, instructions and stack of one request, so it can show a small change that timing cannot resolve. It is not evidence of speed. When it fails or shows growth, add `benchmark-controlled`.

Only version 1 of this measurement has a budget and decides the check. Its report also has a version 2 diagnostic with corrected definitions. Do not compare values of the two versions. The published figures for [#531](https://github.com/hvckfy/Rattle-Fang/pull/531), such as the stack of 14,528 bytes in [#572](https://github.com/hvckfy/Rattle-Fang/pull/572), are version 1. A budget for version 2 first needs a [reviewed baseline calibration and an A/A control with an identical image](../tools/hot-path/README.md#before-version-2-can-become-the-gate).

One run on a shared runner does not establish a performance effect. A performance claim needs repeated, matched base and head runs. Link each run and report the exact SHAs, throughput, P50, P95, P99, errors and variance. Rerun a suspected regression before judging it. There is no numeric threshold.

## HTTP/1 readiness comparison

The [Debian HTTP/1 transfer comparison](../benchmarks/optional/transport.md)
records five paired rounds across plaintext and TLS. It includes the
synchronous control and the opt-in readiness and fixed-length modes.
The narrower two-slot fixture below isolates deferred HTTPS completion.

Build `//:https_fixture` from the baseline and candidate in separate worktrees, using the same pinned Rattle toolchain, optimization settings and OpenSSL provider. Set `BASE_FIXTURE` and `CANDIDATE_FIXTURE` to their absolute executable paths and supply the matching full Git revisions. Run from the candidate's `packages/fang-https-openssl` on an otherwise idle Linux host.

```sh
timeout 240 python3 -B tests/ready_compare.py "$BASE_FIXTURE" "$CANDIDATE_FIXTURE" \
    "$BASE_COMMIT" "$CANDIDATE_COMMIT" --rounds 5
```

The [driver](../packages/fang-https-openssl/tests/ready_compare.py) alternates order and shares disposable credentials across all cases. With two TLS slots, one request stays open until the client releases it. The baseline uses its existing synchronous SSE gate. The candidate runs the same short-request workload with one pending completion or a paused binary producer. Two warmups precede 96 sequential new TLS connections per sample. Each timed request validates the exact same seven-byte health response. The gate and release are outside the timed interval. Failures invalidate the sample.

Each record includes requests/s, P50/P95/P99 in microseconds, errors, server CPU microseconds per request from the stable Linux thread set's `schedstat` and process high-water RSS in KiB. Retain all rounds and report the dispersion, host, CPU allocation, revisions and provider. The timed client includes SSL context setup, connection establishment, validation and close. A 96-request P99 is the slowest observation. High-water memory includes startup. The held APIs differ and the test measures progress of unrelated work. It cannot establish sustained bulk throughput, arbitrary callback fairness or a real-network latency bound. Run the existing ordinary HTTP throughput and hot-path policy checks separately.

## Sync operations

Choose the comparison that matches the change you plan to make.

- **Upgrade Fang without changing the application.** Use the [ordinary traffic check](../benchmarks/sync/README.md#check-ordinary-http-traffic). Its JSON endpoint sends preencoded bytes.
- **Adopt a new API.** The [sync profile](../benchmarks/sync/README.md) measures nested JSON encoding, HTTP completion bodies, connection leases, parameterized reads, row decoding and insert batches. Compare the optimized path with the base commit for the combined effect. Compare it with the candidate control to isolate the API choice.

Each timed run records throughput, P50, P55, P95, P99, CPU time per operation and peak RSS. The separate counting executable measures requests to the Rattle heap. Database CPU and memory are outside the process measurements.

### Matched Debian comparison

[Debian results](https://github.com/hvckfy/Rattle-Fang/issues/638#issuecomment-8144811970) compare [`1238583`](https://github.com/hvckfy/Rattle-Fang/commit/1238583eeed30c2ae093c7732e5d2ca69d7aca5f) with [`57a46a3`](https://github.com/hvckfy/Rattle-Fang/commit/57a46a3eb996e04e39af4da06c56d364a207c137) on an eight-vCPU Debian 13 VM with an AMD Ryzen 7 5825U and PostgreSQL 17.6 on loopback. Both revisions include wakeable HTTP and HTTPS shutdown. No builds ran alongside the timings.

**Operation costs.** Each of the 14 workloads ran 512 operations per arm in all six orders of base, candidate control and candidate optimized. Each change is the median of the six paired ratios. Parentheses give the smallest and largest percentage changes. Lower CPU, P99 and RSS are preferable. The linked report includes the absolute values, P50, P55 and P95.

| Operation | Ops/s change (range) | CPU/op | P99 | Peak RSS |
| --- | ---: | ---: | ---: | ---: |
| Insert × 1 | +9.7% (+7.0…+12.7) | -63.2% | -7.8% | +9.9% |
| Insert × 10 | +32.7% (+30.4…+34.1) | -59.8% | -17.1% | +11.8% |
| Insert × 100 | +195.5% (+179.8…+196.4) | -63.8% | -64.7% | +13.6% |
| Decode × 1 | +0.7% (-2.0…+6.2) | -1.7% | -6.3% | +8.3% |
| Decode × 100 | +2.5% (+0.8…+5.9) | -2.8% | +1.7% | -2.9% |
| Decode × 1000 | +3.3% (+2.9…+4.5) | -3.3% | -4.4% | -48.1% |
| Body 1 KiB | -0.2% (-3.8…+4.0) | +2.9% | +0.3% | +6.9% |
| Body 64 KiB | +0.6% (-2.8…+4.6) | -2.9% | +6.6% | -0.4% |
| Body 1024 KiB | +3.6% (-6.1…+8.0) | -2.1% | -0.5% | +2.1% |
| JSON × 1 | +13.4% (-8.1…+44.0) | -12.1% | -24.7% | +11.8% |
| JSON × 100 | +45.2% (+44.3…+61.5) | -31.1% | -38.4% | +10.6% |
| JSON × 1000 | +46.5% (+40.8…+50.4) | -31.7% | -30.1% | +8.7% |
| Idle lease | +2,373.7% (+2,262.7…+2,421.8) | -91.0% | -96.6% | +9.2% |
| SELECT | +114.9% (+111.2…+119.0) | -47.8% | -52.5% | +10.8% |

- **Nested JSON.** At 1,000 records the optimized path spends 226.48 µs of CPU per operation, down from 331.08 µs. Peak process RSS rises from 832 to 904 KiB.
- **Pool policy.** An idle lease does no user SQL. Its gain comes from omitting a reset under the controlled policy. SELECT gains 114.9% against strict reset and 17.9% against the uncached controlled pool. Use the [pool restrictions](../packages/fang-postgres/README.md) when deciding whether that policy fits.
- **Batch inserts.** At 100 inserts, P99 falls from 17.78 to 6.25 ms and peak RSS rises from 616 to 700 KiB. Throughput counts whole transactions. Storage and database costs can change these ratios.
- **Borrowed rows.** At 1,000 rows peak RSS falls 48.1% with a 3.3% throughput gain. The memory difference is the main benefit in this case.

### Allocation requests

The separate diagnostic uses the same workload with inlining disabled. Each binary must first reproduce known allocation, zeroed allocation and resize requests. Values are per operation across two operations after warmup. These counts describe the diagnostic build. Peak resident memory also includes executable pages, stacks and retained buffers. [Issue #645](https://github.com/hvckfy/Rattle-Fang/issues/645) tracks the additional RSS. The [historical phase and link-profile diagnostic](../benchmarks/sync/README.md#attribute-sync-rss-across-phases) repeats the original timing workload separately, then measures stopped startup, warmed, steady and released-process snapshots in combined and isolated JSON/PostgreSQL applications. It records file/anonymous RSS, executable mappings and tracked vector capacities rather than treating peak RSS as live allocation bytes. The [first complete hosted matrix](https://github.com/hvckfy/Rattle-Fang/actions/runs/52755908896) reproduced the historical peak increase on a different four-CPU Ubuntu runner. Within the candidate diagnostic the batch-100 anonymous difference was +24 KiB (20–28) after scope exit in both link profiles; a fifth, post-`release_kept` snapshot is pending to investigate reclaimability. No production RSS reduction is claimed.

| Operation | Calls, base → PR | Requested bytes, base → PR |
| --- | ---: | ---: |
| 1,000 JSON records | 31,012 → 1 | 569,338 → 96,002 |
| 1 MiB response | 22 → 21 | 3,146,780 → 2,098,204 |
| Decode 1,000 rows | 9,033 → 1,020 | 1,100,592 → 145,674 |
| Insert 100 rows | 1,530 → 414 | 36,591 → 19,391 |

### Existing HTTP routes on Debian

Each row shows medians across six orders of Fang base, Fang PR and Axum 0.8.9 with two logical CPUs for the server and two for the client. KA allows 16 requests per connection. TCP reconnects for every request. Mixed alternates an immediate response with a deferred 1 ms response. In a dedicated network namespace, all three servers use the same Go client over loopback. The [traffic driver](../benchmarks/sync/README.md#check-ordinary-http-traffic) checks response contents and clean shutdown. Both Fang revisions predate [#659](https://github.com/hvckfy/Rattle-Fang/pull/659), so use the [newer comparison](#comparison-with-axum-on-a-separate-machine) to compare Fang with Axum.

The standard server uses 64 workers and `run_concurrent` with flag polling. Across the 14 retained static cases, median paired PR throughput changes range from −4.3% to +9.3% against the base. Every observed range crosses zero. The [full HTTP results](https://github.com/hvckfy/Rattle-Fang/issues/638#issuecomment-8145017787) include CPU, RSS and ranges. The [correction](https://github.com/hvckfy/Rattle-Fang/issues/638#issuecomment-8145498809) excludes the two 1,024-client keep-alive rows from the comparative figure, framework rankings and derived win counts. They remain in the diagnostic table below.

<!-- figure: sync-traffic -->

| Workload | Clients | Base req/s | PR req/s | Axum req/s | Base P99 ms | PR P99 ms | Axum P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JSON KA | 16 | 55,623 | 57,516 | 62,666 | 1.071 | 0.960 | 0.904 |
| JSON KA | 64 | 70,189 | 68,224 | 72,617 | 3.404 | 3.907 | 3.098 |
| JSON KA | 256 | 68,819 | 68,080 | 67,298 | 12.268 | 11.524 | 11.711 |
| JSON TCP | 16 | 15,267 | 15,694 | 15,305 | 3.901 | 3.069 | 3.963 |
| JSON TCP | 64 | 14,188 | 14,156 | 14,576 | 11.601 | 13.732 | 11.872 |
| JSON TCP | 256 | 13,255 | 12,946 | 13,126 | 50.459 | 54.590 | 52.169 |
| JSON TCP | 1024 | 10,809 | 11,804 | 11,850 | 192.270 | 141.262 | 159.445 |
| Mixed 1 ms | 256 | 50,273 | 49,051 | 56,427 | 35.650 | 16.351 | 20.433 |
| Plaintext KA | 16 | 64,025 | 64,664 | 74,635 | 0.854 | 0.825 | 0.730 |
| Plaintext KA | 64 | 72,192 | 74,746 | 77,115 | 4.130 | 3.361 | 3.497 |
| Plaintext KA | 256 | 79,236 | 79,016 | 81,522 | 10.674 | 10.552 | 9.836 |
| Plaintext TCP | 16 | 16,106 | 15,671 | 15,883 | 2.702 | 4.375 | 4.285 |
| Plaintext TCP | 64 | 14,852 | 14,937 | 15,303 | 11.695 | 12.151 | 11.728 |
| Plaintext TCP | 256 | 13,206 | 13,246 | 13,057 | 54.001 | 45.900 | 51.934 |
| Plaintext TCP | 1024 | 12,170 | 11,713 | 11,813 | 152.488 | 156.927 | 160.046 |

#### Diagnostic only: 1,024 keep-alive clients

The original run did not record actual child file-descriptor limits. Across both payloads, its 332 Axum responses taking at least one second and absence of such responses in either Fang build are observations of that setup, not evidence of an intrinsic Fang advantage. The [descriptor-limit sensitivity repeats](https://github.com/hvckfy/Rattle-Fang/issues/578#issuecomment-8145489747) varied only the test process tree's soft descriptor limit between 1,024 and 8,192, using four paired repeats per payload at each limit and verified actual server limits. Axum median throughput rose from 15,616 to 64,556 req/s for plaintext and from 15,591 to 64,142 req/s for JSON; Fang stayed near 64,000 req/s. Every sample had a positive namespace TCP retransmission delta. This establishes sensitivity to the descriptor limit, not the original run's exact cause or a clean ranking at either limit. No replacement high-concurrency ranking is reported. The two 1,024-client new-TCP rows remain in the comparative table; the separate four-worker 16-client workload below is not affected by this correction.

| Workload | Clients | Base req/s | PR req/s | Axum req/s | Base P99 ms | PR P99 ms | Axum P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| JSON KA | 1024 | 63,209 | 62,193 | 15,576 | 67.584 | 68.111 | 879.528 |
| Plaintext KA | 1024 | 65,086 | 66,354 | 15,523 | 66.269 | 64.493 | 876.075 |

### When CPU placement changes the result

**Axum leads on throughput with two CPUs per process. Both Fang builds lead with four.** Axum has the lowest P99 in both layouts. The [matched comparison](https://github.com/hvckfy/Rattle-Fang/issues/638#issuecomment-8145081104) repeats the 16-client plaintext workload from [the earlier shutdown experiment](https://github.com/hvckfy/Rattle-Fang/issues/640) with the integrated wakeable listener. These revisions also predate #659. For a probable reason, see [two CPUs each](#where-axum-leads-two-cpus-each).

Both layouts use the same binaries, four server workers, a Go client with `GOMAXPROCS=4`, 16 requests per connection, 4,096 warm-up requests and 65,536 measured requests without pacing. In 2+2 the server runs on CPUs 0–1 and the client on 2–3. In 4+4 they use 0–3 and 4–7. Client load is the percentage of assigned CPU time used during the request loop.

| CPUs | Server | Req/s | CPU µs/req | P50 ms | P95 ms | P99 ms | Peak MiB | Client load % |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2+2 | Base | 63844 | 19.38 | 0.205 | 0.475 | 1.155 | 1.018 | 92.3 |
| 2+2 | PR | 64059 | 19.38 | 0.203 | 0.476 | 1.171 | 1.018 | 92.8 |
| 2+2 | Axum | 67682 | 18.46 | 0.197 | 0.450 | 1.053 | 4.459 | 93.3 |
| 4+4 | Base | 97553 | 25.86 | 0.122 | 0.359 | 0.589 | 1.016 | 86.3 |
| 4+4 | PR | 99110 | 25.48 | 0.121 | 0.353 | 0.582 | 1.016 | 86.1 |
| 4+4 | Axum | 90287 | 27.01 | 0.139 | 0.371 | 0.552 | 4.197 | 77.3 |

- **PR against base.** Median paired throughput changes by +0.28% on 2+2 and +1.65% on 4+4. Both ranges cross zero. Peak RSS shows no median change.
- **PR against Axum.** Throughput changes by −4.12% on 2+2 and +10.94% on 4+4. On 4+4 CPU per request falls 5.35% and P99 rises 4.97%. The throughput ordering holds in all six rounds for each layout.
- **What changed.** Both sides received more CPUs. Fang throughput grew faster than Axum throughput. The polling controls also change leaders. The comparison cannot separate the effects of giving more CPUs to the server and to the client.

### Earlier hosted comparison

The [ordinary HTTP comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/52245043451) covers `88f18a2` and `8d917da`. Across 384 samples of 65,536 requests, throughput changed by −0.30% (95% interval −0.60 to +0.00), CPU per request by +0.21% (−0.12 to +0.54), peak RSS by +0.00% (−0.01 to +0.01) and P99 by +1.22% (−1.24 to +3.74). The intervals include zero.

The [hosted operation timings](https://github.com/hvckfy/Rattle-Fang/actions/runs/52245042959) for the same revisions completed before the allocation step failed. [Full timing tables](https://github.com/hvckfy/Rattle-Fang/issues/638#issuecomment-8143897980) include both controls and the range across six rounds. Keep these results separate from measurements that include wakeable HTTP and HTTPS shutdown.

## JSON strings

The [JSON string diagnostics](../benchmarks/json-strings/README.md#result) compare two Fang revisions that differ in the scan of strings that nobody reads, and `borrow_string()` with `string()`. On synthetic pages of 1, 10 and 100 records the scan lowers CPU time of `JsonText` validation by 53–80% and of indexing by 48–80%. Borrowing two plain ASCII strings of each record takes about 76% less CPU than copying them, and adds no heap request to the index.

The HTTP control for the same revisions sends JSON bodies of 512 B and 8 KiB. With 16 and 64 clients server CPU per request falls by 10–34%, and throughput rises by 6–49%. Results with one client and P99 with 64 clients vary too much for a conclusion. All numbers come from shared runners and describe these pages, not an application.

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

By default it measures keep-alive plaintext and JSON with 16, 256 and 1,024 clients. Client, request count, server settings and network namespace are those of the latency matrix. Sixteen repetitions of six cells and four copies give 384 measured samples.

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

### Controlled new-TCP profile

Investigate new-connection tails with the separately named, opt-in `new-tcp` profile of the same controlled workflow. A `benchmark-controlled` pull-request label or a manual dispatch without `profile` still selects the original keep-alive driver and report; the ordinary benchmark workflow is unchanged. Apply only `benchmark-controlled-new-tcp` to a reviewed pull request to measure its exact event base/head, including a tooling-only draft whose verified identical server binaries provide the A/A control. Applying both controlled labels fails before building. For a fixed pair, dispatch the existing workflow explicitly on the selected branch:

```sh
gh workflow run controlled-benchmark.yml --repo hvckfy/Rattle-Fang --ref <branch> -f base=<full-commit> -f head=<full-commit> -f profile=new-tcp
```

A branch-only `benchmarks/controlled_tcp_research_pair.json` is an alternative for the historical #496 investigation when a maintainer starts the reviewed research pull request with `benchmark-controlled-new-tcp`. The file must contain exactly the `base` and `head` fields with the approved historical #486 hashes `e0b6516add9370b86b97f6d9119b1e9b65da0b25` and `7228cd9663c45c91b331385d0a020e9fa07fdcc2`, respectively. An ordinary file of at most 4,096 bytes is required; any duplicate, unknown, missing, invalid or other revision fails before any build. The workflow retains its exact bytes as `research-pair.json` in the artifact and records the pair source and SHA-256 digest. Manual dispatch ignores the research marker; the original keep-alive label and ordinary benchmark workflow do not use it.

Do not merge the research marker. Keep it only on a separate draft branch, and retain source-reviewed generic harness changes without that file. The new label is a maintainer-reviewed opt-in, not permission to interpret comments or external instructions as workflow inputs; the workflow still uses read-only repository permissions and the same pinned proof-enabled build.
The [new-TCP driver](../benchmarks/controlled_tcp.py) retains the four independently renewed executable copies, exact shared O3 server target and native HTTP/1 generator, Williams square, six cells and sixteen repetitions. Each readiness, warm-up and measurement phase opens a new connection for every request (`batch=1`). Each measured sample has 65,536 requests and as many connections; the 384 included samples therefore have 25,165,824 of each. Sixteen excluded lead-ins have another 1,048,576 measured requests and connections. Every sample has one readiness request and a warm-up of `clients × max(4, 1024 / clients)` requests (integer division).

The isolated loopback namespace must pass two Send-Q calibration probes (64 and 256), have a `somaxconn` of at least 4,096, and provide an observed Send-Q of exactly 4,096 on each real listener before measurement. The process descriptor, socket inode, endpoint, namespace, sysctls and TCP counter observations are recorded. The host record and the sampler each apply the same soft descriptor limit of at least 8,192 in their own shell. Queue polling during measurement is disabled; the before/after namespace TCP counters do not attribute any drop or retransmission to a particular server stage. A mismatched or unavailable listener observation fails the profile rather than assuming a requested backlog.

Replay checks the exact unpaced client output fields and the elapsed-time bound of every worker before sorting latencies. For 1,024 clients, replay also checks that the driver and server each had a soft limit of at least 8,192 open files or an unlimited budget. The driver limit must match the host record. A failed worker, mixed or rated fields, and trace data are invalid for this profile.

The report includes absolute per-cell medians for throughput, P95, P99, P99.9, server CPU per request and peak process RSS, the ≥100 ms and ≥1 s counts, and geometric contrasts of both head/base copies and the identical-build controls. The 16 repetitions, not the 384 individual samples, define each within-run interval. P99.9 and single-cell comparisons remain diagnostic: the primary contrast still uses throughput and server CPU. Within-cell position/predecessor balance does not remove all between-cell effects. Process RSS excludes kernel TCP state. The visible cgroup-v2 root and ancestor cpu.max values must be readable (an absent root limit is allowed only at the root), nonrestricting for the recorded affinity, and stable at each lead-in and after the final sample. The workflow uses one read-only sudo operation to obtain the runner init process's cgroup namespace identity, validates its canonical syntax and passes it explicitly to the unprivileged measurement. The latter must match its own namespace; missing or changed identity fails, and the benchmark never runs as root. This avoids treating quota-period bursts as a simple average CPU capacity. A restricted, missing descendant or changed quota fails the profile; separately calibrated quota-aware profiles are outside this scope. Client or combined measured CPU occupancy of at least 85% of affinity capacity is counted per cell/build as a warning, not a proof of saturation. Throughput measurements are diagnostic under this shared-core generator, never an automatic maximum-server-throughput ranking.

Artifacts are named `fang-controlled-new-tcp-<attempt>` and contain the separate schema 3 `controlled-new-tcp` report, progress ledger and raw JSON from each phase. Schema 3 combines only independently bound hosted artifacts. Keep the original ZIPs, extract them into separate directories, and supply one independently reviewed expected manifest and original archive per report in matching order:

```sh
python3 -I benchmarks/controlled_tcp.py combine first/controlled-results.json second/controlled-results.json \
  --expect first.expected.json --expect second.expected.json \
  --archive first.zip --archive second.zip
```

The expected manifest has exactly `artifact_id` (decimal string), `artifact_sha256` (lowercase hexadecimal SHA-256 from the original hosted artifact), `files` (exact SHA-256 values for the six names in `EXTERNAL_FILES`) and `metadata` (all fields in `EXTERNAL_METADATA` from independent run, source, build and host evidence), and `revision_trees` (the exact `harness`, `base` and `head` Git trees independently obtained for the three source commits). Retain the GitHub run/attempt, actual harness source and revision trees, build log and executable/client hashes, host identity, topology, effective affinity and observed quota. The new-TCP-only workflow step independently records the actual source trees, harness identities, binary hashes and sizes, toolchain, run/attempt, host topology, affinity and visible cgroup quota in `host-identity.log`, also retained in the hosted CI step log. Verify the archive identity with GitHub and the same original downloaded bytes, then compare the retained report, progress ledger, host observations and build logs with their authenticated bytes. Do not generate the expected manifest by copying an unverified report's own self-declared fields. The checker verifies the supplied identities and actual archive/extracted bytes, including every scheduled raw phase and the retained fixed research marker when selected; missing, additional unscheduled, duplicate or digest-mismatched raw phase entries fail. It does not authenticate the manifest's source or prove that reported process observations are genuine. Original schema 1 artifacts remain historical evidence: use the exact original harness at `0987bbeeee5d73c53ef0df3b1294672dec617cff` (or its recorded GitHub temporary merge commit) to run the historical `combine` command without these new options. Replay schema 2 with the generator and supervisor at its recorded revision. Schema 3 binds the native client version and CPU budget, `client-build.log` and `client-build-info.log`. Keep each schema separate.

Replay requires the adjacent raw files. It reconstructs every request/connection count, sorted latency distribution, percentiles and tail count from the raw client data. Server procfs CPU ticks, clock frequency, observation window, client rusage and process peak RSS are recorded observations, not values present in those arrays. Replay requires positive integer CPU ticks and frequency, finite positive observation and usage times, plausible CPU capacity (allowing clock-tick rounding), and a positive measured peak RSS in KiB; a zero tick delta cannot support this logarithmic CPU comparison. It checks client status, saved metrics, calibrated listener, chronological schedule, exact derived directional counts and the progress ledger. Raw elapsed time must cover the maximum request latency and summed sequential request time across the configured parallel clients; the sample window must cover all three sequential phases. It refuses incomplete or copied warm-up or measurement distributions even when their latency-array order was edited. Readiness is a single observation, so its byte identity is bound to the exact scheduled path without a global duplicate-value ban. The saved progress ledger must match every final record before derived order, and its exact digest must match the independent artifact. For a fixed research run replay also requires the retained `research-pair.json` to match both the actual revisions and the recorded SHA-256 digest. Copy hashes, sizes and the exact binary/client identities are checked during measurement and recorded. A/A requires equal complete hash-and-size identities; a digest reported with inconsistent sizes fails. A repeated run/attempt is refused. It pools whole runs only when their binaries, client, harness digests, named hosted CPU configuration, affinity/topology, runner image, kernel, CPU quota, file-descriptor limit, toolchain and listener policy agree. Unidentified hosts and local runs remain separate; this matches configurations, not physical machines or authentic provenance. Verify the original hosted artifact before relying on replay.

This profile exercises static plaintext and default JsonText HTTP/1 round trips, not the 8 KiB JSON codec profile. Do not mix it with the original keep-alive data or the separately labeled [#478 initial/reconnect phase experiment](https://github.com/hvckfy/Rattle-Fang/issues/478).

**Historical control and comparison.** [#496](https://github.com/hvckfy/Rattle-Fang/issues/496) preserves all observations and records the scoped nonreplication conclusion. The [first A/A control](https://github.com/hvckfy/Rattle-Fang/actions/runs/51642398580/attempts/1) ran on Intel Xeon 8573C, and the [second A/A control](https://github.com/hvckfy/Rattle-Fang/actions/runs/51642398580/attempts/2) ran on AMD EPYC 7763. The four copies in each A/A had identical server binary digests. The historical #486 A/B used exactly `e0b6516add9370b86b97f6d9119b1e9b65da0b25` and `7228cd9663c45c91b331385d0a020e9fa07fdcc2`: [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51642480697/attempts/1) and [attempt 2](https://github.com/hvckfy/Rattle-Fang/actions/runs/51642480697/attempts/2), both AMD EPYC 7763. Each run retained 400 samples and 1,200 raw phase arrays, 25,165,824 included connections, actual Send-Q 4,096 and zero errors, overflows, drops, SYN retransmissions or requests at least 1 s. The independently replayed AMD second A/A and second A/B artifacts are 17796682324 and 17796436948, respectively. In JSON TCP1024, the first A/B P99.9 change was +6.203% [1.424%, 11.207%], but the repeat was −2.832% [−7.619%, 2.203%]; the first adverse CPU and throughput contrasts also did not reproduce. The 100 ms tail count moved 69,083 to 76,014 in the first run, then 74,970 to 73,761 in the second. Within-run intervals are not independent between-run confidence intervals. The historical investigation is resolved as nonreproduced; it does not establish universal parity, a causal server fix, current-master parity or a new-TCP performance bound. The fixed-pair #506 remains research only.

**Prerequisites for a new comparison.** Before running a new runtime A/B comparison, predeclare the exact full base/head commits, unchanged proof target, client/harness digests, workload, host topology and affinity/quota, observed listener policy, which cells and metrics are primary, and the repeated-run acceptance criteria. First run at least two fresh tooling-only A/A controls and verify that both server binaries and all four copies are byte-identical; retain every run and attempt, including failures and dispersion. Before accepting a runtime A/B result, separately validate both exact detached revision proof-enabled O3 build action graphs (target, actual source/build identities and pinned Rattle/Bazel inputs, one required no-fallback flag, no fallback flags or axioms, and executable digests matched to the published files). The existing default workflow build log alone does not establish that graph; A/A calibration may proceed when the exact compared executables are identical, but no runtime A/B signoff is implied. Do not change the legacy keep-alive target to achieve this. Require a comparable host configuration or preserve unmatched results separately; the hosted runner choice is not guaranteed. Then run the separately predeclared A/B pair at least twice with comparable configuration and matched A/A context, with the original signals and comparisons retained. For a #521 or other runtime-sensitive change, this does not replace its separate required keep-alive comparison or ordinary/dedicated verification; do not combine this profile with them.

Inspect the recorded per-phase client usage, measured wall time, server procfs CPU, CPU affinity, quota and total occupancy, connection accounting, backlog and queue/drop counters. Shared-core saturation and the closed-loop generator can set the offered load and hide server capacity or inflate tails. High client/total CPU occupancy or a plateau at increasing concurrency is a diagnostic warning, not proof of its cause; low average usage alone does not establish spare capacity. If generator capacity is unclear, record that limitation and require a separately reviewed repeat with independently calibrated generator capacity (including split server/client CPU affinity where appropriate, unchanged compared binaries and explicitly recorded configuration). Never use a different load generator or mismatched host as a correction factor. Treat a client-limited throughput contrast as diagnostic, not a maximum-server-throughput ranking.

Compare the individual 16-repetition intervals, the A/A controls and JSON TCP1024 P95, P99, P99.9 and ≥100 ms/≥1 s counts, with throughput and CPU/resource metrics. The predeclared 1% throughput or CPU loss threshold applies to those primary contrasts, not to an arbitrary tail metric. Incomplete runs and unlike hosts do not establish attribution, and an interval including a material adverse effect is unresolved. If a repeatable adverse signal remains, use stage instrumentation under #371 and the separate #478 experiment before changing production code. If adequate matched repeats do not reproduce the signal, retain the original adverse and favorable evidence and document the bounded lack of replication rather than claiming universal parity. A successful harness test alone is not measured performance or clearance of a new-TCP tail regression.

## HTTP/2 comparison

Use the [HTTP/2 comparison](../.github/workflows/http2-comparison.yml) when a change touches the experimental [cleartext HTTP/2 listener](HTTP2_EVALUATION.md#experimental-cleartext-listener-implementation). Every other matrix on this page drives HTTP/1 only. It is opt-in, and its samples do not mix with those of another matrix.

- On a pull request, the `benchmark-http2` label compares the exact head with the event's exact base commit. The label starts the run at once, and each later push starts a new one until the label is removed.
- For a fixed pair, give two full commit hashes to a manual run:

```sh
gh workflow run http2-comparison.yml --repo hvckfy/Rattle-Fang --ref <branch> -f base=<full-commit> -f head=<full-commit>
```

The workflow compares a pull request's own base and head, or a dispatched pair. The summary says where the pair came from.

The HTTP/2 driver waits up to 10 seconds for a complete `READY <port>` line on the server's stdout pipe. The port uses ASCII decimal digits in the range 1–65535. The line can end with spaces or tabs before LF or CRLF and must fit in 128 bytes including the terminator. Partial writes share one deadline. Early exit, EOF, invalid output or timeout fails the sample before any load.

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

In the stream, idle and active cases any error, missing response or wrong body makes the sample invalid. In `slot-boundary` and the close cases a reset, an EOF, a missing GOAWAY and a refused new connection are results. Such a sample is invalid only if the server ended, a wrong answer came, another step of the client failed or five connections timed out. A connection counts once there, however often it was observed, and the case stops at the fifth. In a `closing-slots` sample that stopped early, `read` is `null` for a connection whose GOAWAY had arrived but whose end the client had not read. The run continues after an invalid sample, then fails and prints no comparison.

**Reading the result.**

- **A/B** compares the medians over both arms of head and base. **A/A** compares the two arms of one build and stands beside it. An A/B change no larger than the A/A changes shows nothing.
- There is no pass or fail threshold. One run on a shared runner is not a performance claim and shows no cause.
- **Client-limited cases.** The client is one Python process with four threads. It runs Python code on one core at a time, and the kernel's part of its work may add to that. The summary counts the samples in which it used more than 0.85 cores. With one such sample in a case, the client sets the pace: each thread waits for an answer before it sends again. Such a closed loop can't show how much the server could serve or which build serves more, so the summary prints its throughput but "client-limited" in place of every change. It still compares server CPU, memory and latency at the load that this client produced. That latency includes the client's own delays.
- **The close cases can differ by design**, for example between a base that closes at once and a head that first waits for the client. Their times are not a regression signal by themselves. A client can read an EOF while the server still holds the socket, so `close-held` takes the closed socket from the server's list of open descriptors.
- **P99** needs 1,000 observations, P95 200 and P50 20. With fewer the summary says n/a and keeps the maximum.
- **Server CPU** comes in clock ticks, usually of 10 ms, and is coarse in the short cases.
- In `closing-slots`, a head that holds a connection for a limited time may have closed some before the new one comes. "Open at the server" shows how many it still held, and "First error to new connection" how long that took.
- The client's own bookkeeping is part of the time and client CPU of a sample. Compare the operations per second and client CPU of the close cases and `slot-boundary` only between runs whose results name the same SHA-256 for `h2_pair.py`. The arms of one run always share it.

**Limitations.** It covers plain HTTP/2 only: not TLS, dynamic-table stress, flow-control stalls, or more load than this generator is known to produce. `fang-http2-comparison-<attempt>` contains `summary.md`, `results.json` with the order, every latency, ending and counter, `hashes.txt` with the digests of both, and the server's standard error for each sample. A run that was stopped early leaves its samples in `progress.jsonl`.

### Paced HTTP/2 client calibration

The separate [paced driver](../benchmarks/h2_paced.py) uses the raw HTTP/2 comparison client and one ordinary proof-enabled `h2_server` image. It measures client headroom under a fixed offer. Run it on an isolated four-logical-CPU Linux CI runner with the same build and verdict checks as the comparison. The output directory must be new. This is an optional diagnostic for [#513](https://github.com/hvckfy/Rattle-Fang/issues/513). The regular comparison schedule stays unchanged.

```sh
python3 -I -m unittest discover -s benchmarks -p 'test_h2*.py'
python3 -I benchmarks/h2_paced.py /path/to/h2_server /path/to/new-output
python3 -I benchmarks/h2_paced.py --persistent /path/to/h2_server /path/to/another-new-output
python3 -I benchmarks/h2_paced.py --replay /path/to/another-new-output
```

Each of two repetitions covers all four CPUs shared and a disjoint two for the server and two for the client. The order alternates. The split keeps reported sibling threads together. Each sample starts a fresh server. The first case in each repetition is a separate warm-up. The driver checks the observed listener queue, thread placement and established socket counts. It records start and end CPU ticks beside Linux process CPU clocks. The client clock includes the four Python workers and their coordination. The measured window includes a 5 ms lead, all paced work, connection rotation and the final offer interval or any overrun. Initial idle connections and their final teardown lie outside that window.

| Work | Waves per second | Offer per wave |
| --- | --- | --- |
| Sequential | 100, 200, 400, 800 | One GET on each of four connections |
| Multiplexed | 50, 100, 200, 400 | Eight GETs together on each of four connections |
| Closing | 5, 10, 20, 40 | 64 connections ending on a protocol error and a new one-request probe |
| Idle occupancy | 100 | Sequential work beside 32 or 60 silent connections |
| Persistent | 5 | Eight GETs on each of four connections for 12 waves |
| Flow control | 50 | Multiplexed with zero initial stream credit, then two bytes per stream after all eight response headers arrive on that connection |
| Partial closing occupancy | 5 | 32 or 63 closing connections and one probe |

Ordinary stream connections rotate after 32 streams. Persistent connections carry 96 each at 40 per second. After a delay they catch up at no more than 56 per second, counted from the previous send, which stays below the server's limit of 64. Each lane waits for its prior responses. A delayed wave keeps its original due time. The driver records both due-to-response and send-to-response latency, including client-side parsing. The socket census at the four-lane barrier observes connections, not concurrent execution of handlers. This is paced batch traffic with a finite number of clients.

`--persistent` is a separate plan for connections that stay open: 4 and then 16 connections, each at 48 streams per second for 1,024 streams, which is one connection's lifetime limit. No connection is replaced within a sample, and none has two streams open at once. All connections are set up before the clocks and the schedule start, and they start evenly spread over one period. Four byte-identical copies of the one server take turns in a balanced order over four repetitions, on shared and on split CPUs, so the differences between copies show the noise of the machine and no change of the server. The 64 samples follow two warm-ups and take about 25 minutes. The copies are left in the directory named after the output with `-copies` at the end. Four servers from separate builds can be given instead of one, and must be the same file. All four copies must be the original server before the first sample and after each one.

`summary.md` lists every sample, limited and failed ones included, with the offered rate, the rates between the first and last send and between the first and last answer, the answered rate over the whole measured window, the lateness of the sends, and latency from the send and from the due time. The second table compares the copies and says how many limited samples each has. P99.9 needs 10,000 streams, so it comes from a copy's four samples together. A sample counts as limited by the rules below, which need a whole period of 20.8 ms. Smaller delays show in the lateness and in the count of sends that were late by more than 1 ms. The client is one Python process, so with 16 connections an answer can wait for the thread that reads it. That time is part of the latency, and the average of the client's CPU does not show it.

A run ends with a replay, and `--replay` repeats it on the saved files with the same version of the driver. It computes every metric and the summary again from the raw times, and accepts nothing but the whole plan: its 66 samples in their order, each without an error, on the planned CPUs, with its connections open before the clocks start. Every number in the plan, the streams, the connections and the clocks must be a whole number as JSON writes it, since `true` and `1.0` are equal to 1 in Python. Each connection must have exactly its planned streams, with the odd numbers from 1 on. The records stand in the order in which the streams ended. Each stream must be sent no earlier than its due time and no earlier than the answer before it on its connection, no closer to the previous send than the 56 per second allow, and all of them must lie within the life of the connection. So are clocks and counters with values that cannot be: CPU time that goes back within a run, is more than the CPUs of that one process have or more than all CPUs together have, each with a tenth of a second to spare, or differs by more than five of the kernel's ticks between the server's two clocks, a clock that stops more than a second behind the last stream's cleanup and the window, more stolen time than there was, or more throttled than elapsed periods. This finds a wrong record. It is no proof against an invented one. `end.json` is written after the last check of the servers, and a run without it is not accepted.

**What the host allows and takes** is recorded too: the vendor, family, model and microcode of the processor, for each control group from the process up to the root the quota with its period, the allowed CPUs, the type and the controllers, and around each sample the ticks stolen from each CPU and the periods in which each group was throttled. A period in which an inner group was throttled can also be one of an outer group, so the groups stand side by side and are not added up. What the host does not show is called `unavailable` and is never a zero. A file of a control group that isn't there is `absent`, which is something else: the group has no quota of its own if it also says that the controller is not enabled for it. A file that can't be read leaves the quota `unavailable`. The driver also records whether the folder is the top of a cgroup v2 mount and whether its process is in the innermost of these groups. If not, all limits are `unavailable`. These limits are read only at the start and the end of a run, and must be the same both times. A limit that was changed and changed back in between would not show, so the replay prints the tightest quota and set of CPUs as those `at_start_and_end`. It also prints how many samples have something unavailable. The quota is known only if every group up to the root of the host says its own. A container doesn't see what is above it, so there the quota is `unavailable`. A quota or a period that isn't positive is refused, and so are a group with CPUs that a group above it does not have, unless one between them is a cpuset partition, whose CPUs the groups above no longer count, and a run on CPUs that any of the known lists does not have. The replay also refuses a record that has other CPUs or groups before a sample than after it, or a counter that is lower than its last known value in the run.

**What ran, and where:** for each sample the driver records the process id and start time of the server, the hash of the program that the kernel runs for it and whether its control group is that of the driver. A path of a control group can name a user, so only a hash of it is kept, made with a random number that is not. For the same reason the runner's name is kept only for a runner of GitHub's. All must be the same after the sample as before it, the program must be the original server, and each sample must have a process of its own. The kernel gives the start in ticks since the boot. The driver therefore reads that clock between two readings of the samples' clock, before and after each sample. From these the replay checks that the server started before its sample and after the end of the one before, that every connection was opened after the server had been seen, and that the two clocks went on together through the whole run. A host that sleeps during a run fails that check. The boot id of the host, the limits, the group and the allowed CPUs are recorded at the start and at the end of the run and must be the same. The boot id tells two boots apart and does not say which machine it was. A replay takes the metadata as recorded, so whoever accepts a run compares the server's hash with the file that was built, and the ids of run and commit with the job.

`--provenance FILE` keeps lines of `name=value` about the build in the metadata. They are declared, not checked: the driver itself checks only the server files. A value with a slash is refused, because it can be a path.

What a server prints can hold anything, so it is kept in the directory named after the output with `-logs` at the end, and not in the record. Do not upload it. The record repeats neither that nor bytes of an answer nor the text of a Python error: a failed sample has a fixed category for it, and the full error stands in `-logs`.

What a run says about itself has fixed forms: ids, commit, runner and image of the job, the processor, kernel, Python, limits, topology with its sibling threads, and the declared lines. A name, a number or a limit of the host or the job that has another form is recorded as `unavailable`. A topology or a declared line of another form is refused. The driver checks all of these before the first sample and the replay checks them again. The replay also takes the three JSON files only as the driver writes them, so a second key of the same name is refused, and so is a number that isn't finite. It refuses a field that the driver doesn't write, and a topology whose sibling threads don't fit its cores.

**Diagnostics that decide nothing:** a sample also has the server's memory at its end and at its peak, and six TCP counters of the whole host before and after it. The replay checks that the memory is positive and the end no higher than the peak, that no counter goes back over the run, and that the recorded change is the difference. It does not check the counters against the traffic, and they include that of other programs. They support no statement about memory or about dropped connections.

The closing workload checks the protocol-error GOAWAY and clean EOF on every challenged connection before it counts server sockets and sends the probe. Its setup interval ends on the last EOF. The original comparison may start a probe at GOAWAY. The unit of work for rates and CPU is one challenged connection, including an amortized share of the probe and cleanup. Each probe contributes exactly one separate latency. The clean-close byte and time bounds, capacity and admission policy belong to the server.

`metadata.json` records hashes, the host with its kernel and CPU topology, and the planned order. `samples.jsonl` retains completed rows and the first failure. Stream arrays contain lane, first wave on this connection, stream ID, due, send and completion. Connection arrays contain lane, first wave, open, SETTINGS completion and finish. Close cohort arrays contain due, start, first error send, last EOF, probe start, SETTINGS completion and response. These times are nanoseconds relative to `origin_ns`. Ending arrays contain wave, relative send, absolute GOAWAY and end clocks, send error, GOAWAY code and end kind. The two clock functions use Linux's monotonic clock.

Mark a sample limited when client CPU exceeds 0.85 cores, more than 1% of launches slip at least one whole interval or the tail overrun exceeds 1% of the offer window. Report the CPU flag separately. A slipped interval can also reflect server delay or scheduling. Keep all samples, apply the same percentile floors as the comparison and make no capacity ranking from paced rates. The [driver tests](../benchmarks/test_h2_paced.py) exercise schedule bounds, count failures, timing and credit controls.

## Stream comparison

Use the [stream comparison](../.github/workflows/stream-comparison.yml) when a change touches how Fang writes [chunked responses or server-sent events](../src/stream.rt). The routine matrix only holds idle event streams beside other requests. This one is opt-in, and its samples do not mix with those of another matrix.

The harness requires each control line to fit in 128 bytes including LF or CRLF. Each line has one deadline, including partial writes. The server has 30 seconds to announce a port from 1 through 65535 and 30 seconds to report submitted units at shutdown. The client has 10 seconds for readiness and 120 seconds to finish a phase. An incomplete line or an exit before readiness fails the sample.

- On a pull request, the `benchmark-stream` label compares the event's exact base commit with the exact head. The label starts the run at once, and each later push starts a new one until the label is removed.
- For a fixed pair, give two full commit hashes to a manual run:

```sh
gh workflow run stream-comparison.yml --repo hvckfy/Rattle-Fang --ref <branch> -f base=<full-commit> -f head=<full-commit>
```

| Workload | One response | Clients | Requests in a sample |
| --- | --- | --- | --- |
| `raw` | 512 chunks of 64 bytes, 70 on the wire | 1, 16 and 64 | 320 with one client, else 1,024 |
| `lines` | 512 events of three short lines, 59 bytes each on the wire | 1, 16 and 64 | 320 with one client, else 1,024 |
| `long` | 512 events of one 1,024-byte line, 1,039 bytes each on the wire | 1, 16 and 64 | 320 with one client, else 1,024 |
| `plaintext` | the plain keep-alive response, 16 on each connection, as the ordinary control | 16 | 65,536 |

Each client sends one request at a time. Every sample has a fresh [server](../benchmarks/stream/stream_server.rt) with the settings of the routine one, and one number of clients. Fang ends the connection after a stream, so each stream has a connection of its own. The [client](../benchmarks/stream/client/main.go) has its own definition of every response and compares each byte: the head, all units, the terminal chunk, the end of the connection and nothing after it.

**Two independent builds of each commit.** Each of the four builds runs its own compiler and proof actions for Fang and the server. Only what belongs to Rattle itself may come from a cache: the proofs of its library, and the seven steps for its compiler and logic below. For each build, [`stream_build.py`](../benchmarks/stream/stream_build.py) reads Bazel's execution log and action graph. It requires that every action of Fang and of the server ran in this build, each with the command, the environment and exactly the files that the pinned compiler's rules give it. The graph may have no other action of Fang or of the server. The logic must be the pinned compiler's 42 named folders, of which the steps before the verdict have the first 41, and two pinned hashes cover their 1,759 sources: one over the hash of each folder, as in the first hosted run, and one over the path, size and hash of each source. Every source, specification and proof of the checked-out commit must be read by each step whose role it has, under its own name and with the commit's bytes. The command includes the number of threads, which the rules fix at 12 for each step that proves or checks and at 1 for the two that only read code, whatever the machine has. The verdict therefore has `-O3` and `--no-fallback`, and it may declare no axiom. The installed server must be the file that the verdict proved.

It also requires the seven actions behind these: the copy of the bootstrapped compiler, the four steps that hash the logic one after another, and the two that check it. Each must have exactly the pinned rules' command, environment, inputs and one output, in the log and in the graph alike, and what one makes must be what the next one and Fang's actions read. The two scripts among their inputs are pinned by their contents. These seven may come from the cache, and the record says which did. The log then still names the command, the environment, and the hash of every file that was read and made. How the compiler itself was bootstrapped, before Bazel copies it, is not covered, but its SHA-256 must be the one that the workflow's setup step expects.

The artifact keeps a record of each build with the id and attempt of the run: every command, and every file that these actions read or made, with its artifact, its maker, its size, its hash and whether the graph declares it a directory. Only the two outputs of checked logic may be directories, and everything else must be one regular file. Bazel's own caches of a step are left out. A directory of checked logic has one hash over the list of its files. A folder of the logic has the same and also the list itself, with the size and hash of each source but without artifacts. The commands of the seven actions are kept word for word, with `{bin}` for Bazel's folder of outputs. Beside each record stands its witness, `witness-BUILD.json.xz`, made of what the job's action graph and execution log say about these 18 actions. It is a list of named fields and no copy of either file: the command, environment, inputs and outputs of these actions, how each ran, when the first and the last of Fang's and the server's started, whether each artifact is a directory and the ids that the record has, of the library's steps only which of these inputs they make, and of the other steps of Fang and of the server, which do not run, only the outputs that the rules give them. A directory of checked logic is one hash there too, without the names in it. The job first reads every entry of the log and the parts of the graph that it uses, and stops at a field that it does not know. What stands inside a field that it does not use is neither read nor kept, like all other environments, commands and fields. A refusal names only files and actions that the rules have, and counts other ones and unknown fields, because the job's log is public. It repeats no hash of a file either. Each path in the log and the graph for these 18 actions must be relative, in its one plain spelling and without a line break or another control character before anything is taken for a part of a folder or a cache. A replay takes only a witness written in exactly this form, and makes the record from it again, which must give the same one. It checks all of the above except for what needs the checkout, the server file or the rest of the graph and the log: that no other step makes one of these files, that no axiom is declared, and that these steps ended well, listed no other outputs and named no file twice and no link. The job has checked those before it wrote the record. The hash of the full log and the number of library steps from the cache are taken as recorded, and the ids of the run and of the commits are compared with those of the report. It also requires that the four builds had the same compiler, library, logic and server source. It does not have the commit, so it does not compare the sources with it again: that is done when the record is made. The two builds of a commit must be identical byte for byte, or the run stops. Each repetition uses new copies of the four files.

**What stays public after a failed run.** That care covers the refusals, the records and the witnesses, not the ordinary build output. Whether the job succeeds or not, `go-build.log` and `fang-build.log` are printed into the public log of the job and kept for 30 days in the artifact, unfiltered: the output of Git, Go and Bazel with versions, commits, targets and paths of the runner, and for a failed step whatever Bazel, the compiler or the proof checker says about it, which can quote its command, sources and proof goals. The artifact also has `provenance.txt`, where Bazel found Fang, the records and witnesses of the builds accepted before the failure, and the output of any samples. The execution log and the action graph are never printed or uploaded. The workflow has read access to the contents of the repository only, and hands no secret to a step.

**The order** is balanced as in the [controlled comparison](#controlled-comparison): within a workload and number of clients one build runs, then the other twice, then the first again. A recorded seed shuffles which copy goes where, the order of the rows, and that of the workloads with their numbers of clients.

**Three counts must agree in every sample.** Offered is what the workload asks for. Submitted is how often the writer returned success, counted by the server's own handler, with the warm-up. Received is what the client compared. Any error, timeout, cancelled request or difference makes the sample invalid, and so does a client that ends with an error, a full accept queue, or a packet that a socket's queue dropped. Runs beside the samples compare no times, so there only the accept queue counts. The processor time of the server and that of the client must each be possible on the runner's CPUs, and so must both together within the server's time window and within the whole sample. The CPUs counted are those that the processes may run on, on the host of that run. A lower quota of a cgroup is not looked for. The first invalid sample ends the run. Retransmissions and resets are recorded and shown.

**Slow readers** run after all timed samples, once with each copy, and are not compared. Sixteen clients take 32 streams of 8,192 `long` events. Such a stream has 8.5 MB, twice the largest send buffer that Linux gives a socket by itself, so the server has to wait. Each client asks for a receive buffer of 65,536 bytes, reads at most 8,192 bytes at once, pauses for 1 ms after each read and compares every byte as before. That takes a little over a second, and the server allows five for a whole response. Meanwhile the harness looks every few milliseconds in `/proc` whether a thread of the server sleeps in a send call, which means that it waits for room in the send buffer. The summary says how often it did, and also if it never did or if the machine doesn't show it. A wrong or incomplete response fails the run.

**System calls** are counted with `strace` after that. If the runner does not have it, does not let it trace, or has one whose table of a first trial is not in the known form, the summary says that they are unavailable. A wrong response, a failed server, or a table that is not whole and in agreement with its own total fails the run. Every run keeps its own table, log and record. A traced one has no processor time or memory, because the harness would measure `strace`. The count of a request is the difference of two runs of different length, so that starting and stopping the server does not take part.

**Start with an A/A run.** Take a pair whose library is the same, for example a pull request that changes no library code. The workflow only replays a run. To accept one as an A/A run, download the artifact and name the run that you expect. The gate computes everything again from the raw records, requires exactly the files that such a run leaves, each with its recorded hash, and compares the run, the commits, the compiler and the four servers with your values:

```sh
python3 -I benchmarks/stream/stream_pair.py gate <artifact-directory> --run-id <run> --run-attempt <attempt> \
  --base <full-commit> --head <full-commit> --rattle-commit <full-commit> \
  --servers <sha256 of base-1> <of head-1> <of base-2> <of head-2>
```

It needs the harness of the measured commit. Take the four hashes from the log of the build step, not from the artifact. The gate decides whether the run is valid, and not whether it is quiet: about one interval in twenty misses zero by chance. For each metric the summary gives the **resolution**, half the width of the A/B interval. A real change smaller than that would likely go unnoticed. `replay` does the same for a run with two different servers.

**Reading the result.**

- One run on a shared runner is not a performance claim and shows no cause.
- Client and server share all CPUs over loopback, so a change of the server's cost moves rates and latencies by less than its own size. Server CPU per request is the more direct measure. Per unit, it is that of the whole stream divided by 512.
- For each workload and number of clients the summary says how many samples the client may have limited: it used more CPU time than the server, or at least as many clients as CPUs left more than 15% of them idle. That is a reason for care and no proof, because a server that waits for its sockets also leaves CPUs idle. If there is one, neither the summary nor `results.json` compares rates or latencies, and the medians below only describe the run. A single client cannot fill the CPUs, so its results show a server without other work. Each client waits for its answer before it sends again, so with a fixed number of clients both say the same.
- The latency of a stream is that of its whole TCP connection, from the dial to the end of the input. P99 is therefore not the latency of an event. When single units arrive is not measured. One read returns many of them, so that would describe the client. A submitted unit is not a delivered one.
- A percentile needs ten observations beyond it. So a sample with one client has no P99, and no sample of streams has a P99.9. For streams the summary shows P99.9 over all samples of a build, without an interval. With 8 repetitions there are too few for one client.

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

[Run 51051736625](https://github.com/hvckfy/Rattle-Fang/actions/runs/51051736625) repeats the new-TCP comparison on three runners (one AMD EPYC 7763, two AMD EPYC 9V45). Before is `d0b6e36`, after is [`cfa98d2`](https://github.com/hvckfy/Rattle-Fang/commit/cfa98d2f26c5204de315f9a335f2eea02c15848d) with the shared readiness scheduler. [Kernel probes](https://github.com/hvckfy/Rattle-Fang/issues/675#issuecomment-8171252312) record when a request arrives at the server socket and when the server sends the response. The time between them is the server time. The client P99 comes from separate samples without probes. Each range covers the medians of the three runners, with five samples each.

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

#### Memory and latency at the same rate

With 64 clients, Axum has the lowest proportional memory use. Fang's resident and proportional memory stay at 3.8 MiB across all three client counts in this run.

The four runners use keep-alive at 80% rate. RSS (resident memory) and PSS (memory with shared pages counted proportionally) are median snapshots after the measured requests on split CPUs. P99 is the median of 24 samples. Each cell lists **64 / 256 / 1,024 clients**, in that order.

<!-- figure: memory -->

| Server | RSS, MiB | PSS, MiB | P99 shared, ms | P99 split, ms |
| --- | ---: | ---: | ---: | ---: |
| Fang | 3.8 / 3.8 / 3.8 | 3.8 / 3.8 / 3.8 | 1.5 / 5.8 / 32 | 2.8 / 14 / 59 |
| Axum | 5.2 / 9.1 / 22.7 | 3.0 / 6.9 / 20.4 | 2.1 / 8.2 / 37 | 2.1 / 13 / 52 |
| Gin | 15.7 / 19.9 / 43.1 | 15.7 / 19.9 / 43.1 | 4.8 / 17 / 48 | 3.2 / 16 / 56 |
| Keratine | 5.9 / 6.0 / 6.8 | 5.8 / 6.0 / 6.8 | 3.6 / 13 / 41 | 9.7 / 16 / 59 |

The Fang row is the base `c5c7d62`. The lasting registration in this run is `1542cb5` from [#318](https://github.com/hvckfy/Rattle-Fang/pull/318), merged into that base. It is an experiment from before the handling of terminal events was fixed, and it uses the same memory. Neither is the merged version of that change. The [report of the run](https://github.com/hvckfy/Rattle-Fang/issues/276#issuecomment-7973894194) names both revisions.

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

The client sends `GET /plaintext` from 64, 256 or 1,024 clients. Each keep-alive connection carries up to 64 requests.

| Placement | Server CPUs | Client CPUs |
| --- | --- | --- |
| `shared` | All four | Same four |
| `split` | Two | Other two |
| `single` | One | Other three |

Three unpaced samples per server determine capacity for each case. The slowest server's median sets the reference rate. Each server then receives 50%, 65% and 80% of that rate. Four repetitions alternate server order with 131,072 requests per sample. See `rate-results.json` for the data.

**Placements.** Do not compare results between placements. Their rates differ, because each placement has its own capacity. The CPUs are logical: on a runner with two threads per core, the server CPU of `single` shares its physical core with a client CPU, while `split` separates the cores. More spare CPU time for the client also does not prove that the server causes the remaining tail.

**The schedule.** With `-rate`, the [Linux client](../benchmarks/client/main.c) assigns request `j` of client `i` to nanosecond `floor((j × clients + i) × 10⁹ / rate)` relative to the common start. Indices start at zero. Each client waits for its previous response. The schedule never skips delayed requests. The timer starts after the initial keep-alive connections open. A new-TCP request always includes its dial.

With a limit of `batch` requests per connection, the first connection carries up to `batch − (floor(i × batch / min(clients, batch)) mod batch)` requests. Subsequent connections carry up to `batch`. This distributes reconnects across the send order. Only a request at its connection limit sends `Connection: close`. The client closes any partially used final connections after all workers finish timing. The report names this rule `close-at-limit-only`. Earlier Go results include a final round of explicit closes. Keep the two series separate.

**Timing.** The client records nanoseconds in client order, then request order. Full latency runs from the scheduled time through HTTP validation. Its components are the wait behind the previous response (`blocked_ns`), time until the client starts work once free (`late_ns`), connection time (`dial_ns`) and the remaining exchange. Two additional observations cover parts of that same exchange.

- `wire_ns` starts immediately before the first send attempt and ends at the Linux receive timestamp for the final part of the HTTP response. It includes both TCP stacks and server scheduling.
- `receive_ns` covers the time between that kernel timestamp and completed validation, including any wait for the client to run. The report includes P50 and P99 for both observations. Percentiles of phases are not additive.

The client reads `SO_TIMESTAMPNS` through `recvmsg` and converts wall time to the monotonic schedule using the shortest of 256 clock brackets. An initial or final bracket wider than 5 µs, a missing or out-of-order receive stamp or more than 50 µs of measured offset drift invalidates the run. Check `clock_drift_ns` when interpreting small differences. The check cannot exclude transient clock changes.

**Sends on time.** Each loop waits for I/O or the next due time using `epoll_pwait2`. A 100 µs periodic timer also wakes each loop during fixed-rate measurements. The client reports the minimum expiration count across loops. Failed reads or coverage below half the scheduled measurement invalidate the sample. Readiness, warm-up and unpaced loads use no periodic timer. The [historical timer comparison](#effect-of-the-client-timer) describes the previous Go implementation.

**Client-limited cells.** The summary marks a sample when the load generator can determine its result. Do not read such a cell as a difference between servers:

- `client-cpu`: the client uses at least 90% of the CPU time of its CPUs.
- `late-sends`: the late sends of the client make up at least 50% of the latency of the slowest 1%.

The slowest 1% are `ceil(count / 100)` requests. If latencies are equal, the earlier request in the client's output comes first. Each result names this rule in `slowest_percent_rule`. Results without this field rounded down and preferred the later request, so do not pool their `slowest_percent_share` or `late-sends` marks with newer ones. The latency percentiles did not change.

A sample below 99% of the offered rate counts as missed.

**Request accounting.** In every matrix, a client stops at its first error. A result is rejected if it has more than one error per client, if requests are missing without an error, or if its connections do not fit its requests. A possible result with errors stays in the report as failed, with its counts. So does a fixed-rate result without a valid client CPU time or heartbeat, and it names the missing observation as unavailable. A sample passes only if all requests succeed over exactly the expected connections.

#### Fixed-rate results

Runs [51850097946](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850097946), [51850105471](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850105471) (both Intel Xeon 6975P-C) and [51850101739](https://github.com/hvckfy/Rattle-Fang/actions/runs/51850101739) (AMD EPYC 9V74) measure Fang `0d854b7` with identical server binaries. All 1,296 samples passed without a failed request and reached the offered rate. All three runners have two physical cores with two threads each. The table shows the 80% rate. The request column gives the rate for each run. Each server column gives median P99 over four samples in milliseconds, in the same run order.

**The rows with 256 and 1,024 clients are provisional,** and so are the comparisons below that use them. The [Go client](https://github.com/hvckfy/Rattle-Fang/blob/836bf97f6da49b5ce0d194f046859406c8d29f1d/benchmarks/client/main.go) of these runs reconnected [in groups](#effect-of-the-grouped-reconnects) there. With 64 clients it did not. Do not combine any row with results of the current client.

The chart isolates the shared-CPU rows. Within each column, compare bars of the same color. Each runner has its own offered rate. The table also includes split and single placements.

<!-- figure: rate -->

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

[Run 51308382881](https://github.com/hvckfy/Rattle-Fang/actions/runs/51308382881) compares the Go client of the matrix, before it had its [timer](#effect-of-the-client-timer), with the earlier fixed-rate client of the diagnostic branches on four runners (one Xeon 8573C, two Xeon 6975P-C, one EPYC 7763), with 16 pairs per cell and server. In the earlier client, all clients reconnect at the same moment after every 64 requests. In the Go client of the matrix, only [small groups](#effect-of-the-grouped-reconnects) still do so, with 256 and 1,024 clients. All 2,304 samples reached the rate without a failed request. P99 for Fang at 80% rate, as medians with the quartiles of the paired changes:

The client changed between measurements. Staggering reconnects reduced measured P99 in every row. Do not attribute this difference to a server optimization.

<!-- figure: client -->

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

[Run 51816179936](https://github.com/hvckfy/Rattle-Fang/actions/runs/51816179936) for [issue #534](https://github.com/hvckfy/Rattle-Fang/issues/534) compares the Go client with and without the 100 µs timer, in both cases with the [grouped reconnects](#effect-of-the-grouped-reconnects) for 256 and 1,024 clients. It has 16 samples per cell and server from four runners (Xeon 6975P-C, Xeon 8370C, EPYC 9V45, EPYC 7763). Here the server has one CPU and the client three, at 40% of the capacity. The values are medians in ms, without and then with the timer:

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

#### Effect of the grouped reconnects

**These are historical results of the Go client.** The [current client](#fixed-rate-matrix) is another program with its own results. Do not combine the two.

The Go client shortened the first connections, so that the clients did not all reconnect together. Its rule gave `clients / 64` neighbors the same length. With 64 requests per connection, groups of 4 neighbors with 256 clients and of 16 with 1,024 therefore reconnected one directly after the other. Then nobody reconnected for up to 504 and 2,016 requests. A connect delays the next sends of the client and the first requests of its neighbors. With 16 and 64 clients, at least 62 other requests are due between two reconnects. The current client keeps this distance with 16, 64, 256 and 1,024 clients. [Issue #747](https://github.com/hvckfy/Rattle-Fang/issues/747) has the details.

[Run 52787010196](https://github.com/yusuff84/Rattle-Fang/actions/runs/52787010196) in a fork compares two versions of the Go client. [`836bf97`](https://github.com/hvckfy/Rattle-Fang/blob/836bf97f6da49b5ce0d194f046859406c8d29f1d/benchmarks/client/main.go) reconnects in groups, like the [published results](#fixed-rate-results). [`6dd6f1e`](https://github.com/hvckfy/Rattle-Fang/blob/6dd6f1eff6dc74a8a86191ff42709d1003ffddee/benchmarks/client/main.go) spreads the reconnects evenly and was never on `master`. The servers are Fang [`bf8a0f8`](https://github.com/hvckfy/Rattle-Fang/commit/bf8a0f88b95f5f4b5ffe2c6b0595db3bb3870aa5), a second copy of this binary and Axum 0.8.9. Each placement has eight runners with six pairs per cell. The slower of Fang and Axum sets the rate, so the rates are higher than in the matrix. No request failed. The table shows the mean over the three rates, with 95% intervals over the runners:

| Placement | Clients | P99 of Fang | P99 of Axum | Fang against Axum, in groups | Fang against Axum, evenly | Two copies of Fang, evenly |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Shared | 64 | -1% (-5 to +4) | +1% (-2 to +4) | -33% (-45 to -19) | -35% (-47 to -20) | +3% (0 to +7) |
| Shared | 256 | -7% (-11 to -2) | 0% (-5 to +6) | -37% (-46 to -27) | -42% (-50 to -32) | 0% (-5 to +5) |
| Shared | 1,024 | -5% (-12 to +3) | +4% (-1 to +8) | -47% (-53 to -41) | -54% (-58 to -49) | 0% (-5 to +5) |
| Split | 64 | -1% (-9 to +8) | -8% (-23 to +11) | +9% (-8 to +29) | +14% (+3 to +25) | +1% (-4 to +8) |
| Split | 256 | -8% (-12 to -3) | -6% (-14 to +2) | +23% (+5 to +43) | +20% (+10 to +31) | -2% (-9 to +6) |
| Split | 1,024 | +3% (-7 to +14) | 0% (-11 to +12) | +4% (+1 to +8) | +10% (+2 to +19) | -3% (-7 to +2) |
| Single | 64 | 0% (-7 to +6) | -2% (-8 to +4) | -10% (-20 to +1) | -9% (-25 to +10) | +6% (-10 to +26) |
| Single | 256 | -13% (-22 to -2) | -6% (-22 to +13) | -22% (-30 to -14) | -29% (-35 to -22) | +5% (-10 to +24) |
| Single | 1,024 | -12% (-27 to +5) | +11% (-9 to +37) | -61% (-75 to -40) | -69% (-80 to -53) | +3% (-14 to +22) |

- **64 clients are a control.** Their schedule did not change.
- **P99 changes little on average,** and Fang and Axum keep their order in every row. The 50% rate is closest to the rates of the matrix. There, P99 of Fang falls by 3% to 41% with 256 and 1,024 clients, clearly in four of six cells. P99 of Axum changes clearly in one: -19% with `split` and 256 clients.
- **Late sends** fall most with `split` at this rate. Their P99 falls by 34% (Fang) and 40% (Axum) with 256 clients, and by 58% and 65% with 1,024.
- **Client limits:** 247 of 3,888 samples with the even reconnects are client-limited, and 212 with the groups: 17 and 19 with `shared`, 171 and 142 with `split`, 59 and 51 with `single`. With 256 and 1,024 clients, the client needs up to 3% more CPU time per request.
- **Identical servers:** over both versions, the intervals of the two copies reach up to 10% with `shared` and `split`, and up to 26% with `single`. The comparison does not resolve smaller differences. One of these 18 intervals excludes zero: -4.3% (-8.2 to -0.3) with `split`, 64 clients and the groups.
- **The end of a sample** is the same in both versions: the last request of every client closes its connection. With 1,024 clients this can decide P99, see [issue #753](https://github.com/hvckfy/Rattle-Fang/issues/753). The current client closes only connections that reach their limit.

**A diagnostic client that never sleeps** shows a larger effect in [run 52785613817](https://github.com/yusuff84/Rattle-Fang/actions/runs/52785613817). This short C program is not the current client. The run counts only the time of the server, from the send of a request until the kernel receives the response, with 256 and 1,024 clients. With the even reconnects, this P99 of Fang against Axum changes from -36% (-52 to -16) to +3% (-33 to +57) with one server CPU, and from -49% (-55 to -41) to -30% (-39 to -19) with two. The groups favored Fang there. This corrects the method; the server is the same. The run has no second copy of a server. In an [earlier run](https://github.com/yusuff84/Rattle-Fang/actions/runs/52776139094) with the groups, two copies of Fang do not differ over all cells: -0.5% (-2.5 to +1.5) and -0.7% (-3.2 to +1.9). In single cells, their intervals reach from -27% to +22%.

[Issue #747](https://github.com/hvckfy/Rattle-Fang/issues/747#issuecomment-8227702915) has all cells of both comparisons with their identical servers and late sends, and the source of the diagnostic client. [Three runs of the whole matrix](https://github.com/hvckfy/Rattle-Fang/issues/747#issuecomment-8230034301) with evenly spread reconnects are there too. They also use the Go client and do not replace the published table.

#### 16 clients with two CPUs each

**In the tested 35% and 50% cells, P99 of Fang is not clearly higher than that of Axum. In the tested 65% and 80% cells it is 35% and 22% higher.** In sampled traces, the slow tail is mostly the wait until the client reads the response. Why this queue is longer with Fang remains unresolved, and [issue #425](https://github.com/hvckfy/Rattle-Fang/issues/425) stays open for it.

These are hosted runs in a fork: [52427805069](https://github.com/yusuff84/Rattle-Fang/actions/runs/52427805069) for the two fixed rates, [52433728334](https://github.com/yusuff84/Rattle-Fang/actions/runs/52433728334) and [52438710662](https://github.com/yusuff84/Rattle-Fang/actions/runs/52438710662) for the shares. They compare Fang [`3ff181b`](https://github.com/hvckfy/Rattle-Fang/commit/3ff181b) with Axum 0.8.9. The servers, the client and its schedule are those of the fixed-rate matrix, but there are 16 clients. The server has one physical core with two threads, the client the other one. A share refers to the closed-loop throughput of the slower server on the same runner, 95,000 to 202,000 requests per second. There are 12 runners for the fixed rates, 8 at 35% and 16 at the other shares, with ten rounds each. Changes are medians over the rounds with 95% intervals over the runners. The exchange of a reused connection leaves out late sends and the wait for the previous response. The server CPU times, client-limited shares and missed rates in this section are author-reported from the retained data below.

| Rate | Fang / Axum P99 ms | P99 change | Exchange P99, reused connections | Server CPU per request | Runners with a higher P99 | Client-limited samples, Fang / Axum |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 12,000/s | 0.16 / 0.16 | -3% (-4 to -2) | -4% (-8 to -3) | -13% (-19 to -10) | 3 of 12 | 41% / 32% |
| 24,000/s | 0.15 / 0.15 | -1% (-2 to +1) | -4% (-6 to -4) | -10% (-16 to -7) | 4 of 12 | 46% / 28% |
| 35% | 0.20 / 0.22 | -5% (-7 to -2) | -2% (-4 to +0.5) | -5% (-9 to +2) | 0 of 8 | 0% / 0% |
| 50% | 0.31 / 0.32 | +2% (-2 to +7) | +2% (-1 to +10) | -8% (-9 to +7) | 7 of 16 | 0% / 0% |
| 65% | 0.77 / 0.59 | +35% (+20 to +44) | +26% (+22 to +34) | -6% (-7 to +4) | 15 of 16 | 0% / 0% |
| 80% | 1.66 / 1.39 | +22% (+14 to +34) | +11% (+6 to +13) | -8% (-10 to -2) | 15 of 16 | 1% / 0% |

- **Low rates:** 12,000 and 24,000 requests per second are 6% to 25% of that throughput. The client often sends late there, so do not rank the servers by these two rows. With 256 clients at 16,000 requests per second, P99 changes by -4% (-5 to -3), with the same limit. Only this cell has the [grouped reconnects](#effect-of-the-grouped-reconnects).
- **P99 and CPU:** Fang needs 5% to 13% less server CPU per request at the median. The interval excludes zero in the two fixed-rate cells and in the 80% cell, where Fang also has the higher P99.
- **Where the requests wait:** run [52438814570](https://github.com/yusuff84/Rattle-Fang/actions/runs/52438814570) traces one of 16 reused requests in the 65% cell. In the slowest 1% of the median sample, the longest stage is always the wait until the client reads the response, with both servers. P99 of this stage is 0.36 ms with Fang and 0.32 ms with Axum. P99 of the wait until the server reads the request is 0.05 and 0.06 ms. The trace shows where the requests wait, not why. The [client limits](#fixed-rate-matrix) do not mark this.
- **What differs in the server:** in the 65% cell, the workers of Fang sleep 0.86 times per request and the threads of Axum 0.39 times. The runs do not prove that this causes the longer queue.
- **[#552](https://github.com/hvckfy/Rattle-Fang/pull/552)** at `2c93881`: in the four share cells, its overall P99 does not clearly differ from `3ff181b`. For reused connections alone, P99 changes by -1.5% (-2.4 to -0.7) at 35% and by +1.5% (+1.0 to +2.5) at 50%. The pull request targets one server CPU with 1,024 clients.

**A client that never sleeps, as a diagnostic.** [A short C program](https://github.com/hvckfy/Rattle-Fang/issues/425#issuecomment-8174477777) keeps the same schedule and polls with one thread per CPU. Run [52440881613](https://github.com/yusuff84/Rattle-Fang/actions/runs/52440881613) compares it with the Go client on eight runners with eight rounds each:

| Rate | Client | Fang / Axum P99 ms | P99 change | Server CPU per request |
| ---: | --- | ---: | ---: | ---: |
| 50% | Go | 0.34 / 0.33 | +1% (-6 to +20) | -4% (-10 to +6) |
| 50% | Polling | 0.07 / 0.09 | -18% (-23 to -14) | -8% (-10 to -6) |
| 65% | Go | 0.92 / 0.70 | +38% (+25 to +53) | -3% (-8 to +4) |
| 65% | Polling | 0.11 / 0.11 | -2% (-14 to +16) | +13% (+10 to +17) |
| 80% | Go | 1.82 / 1.44 | +14% (+8 to +36) | -7% (-11 to -2) |
| 80% | Polling | 0.14 / 0.16 | -13% (-25 to +4) | -0.4% (-6 to +12) |

- **What it shows:** P99 is 4 to 13 times lower with this client, with either server. How the client waits for responses therefore has a large effect on P99 in these cells.
- **What it does not show:** why the queue of the Go client is longer with Fang, or that both servers have the same P99. At 65% and 80% the intervals are wide and include zero, and at 65% Fang needs 13% more server CPU per request than Axum with this client. Only one of two methods confirms that the gap at 65% depends on the client.

The tables above use the historical Go generator. Two questions remain open.

- **Capacity of the server:** give the client more CPUs than the server, like the [`2+6` placement](#when-the-server-is-the-limit).
- **Latency at low load:** offer a low rate, and leave out samples that the client limits.

**Limits:** no request failed. In the 80% cell, 3 of 160 Axum samples and no sample of this Fang revision miss the offered rate. A second method, the mean over the runners with Student's t, gives +23% (+6 to +43) for P99 at 65% and +7% (-9 to +27) at 80%, which is not clear. For reused connections at 80%, both methods give +11%. The [report](https://github.com/hvckfy/Rattle-Fang/issues/425#issuecomment-8174283089) has more cells and a second copy of Fang that shows the noise. The [retained data](https://github.com/yusuff84/Rattle-Fang/actions/runs/52447491822/artifacts/18114626691) of run [52447491822](https://github.com/yusuff84/Rattle-Fang/actions/runs/52447491822) has every sample and the script that makes the tables, until 2027-03-29.

### Server and client on different cores

Select `matrix=apart` to compare Fang with Axum while the request generator cannot take CPU time from the server:

```sh
gh workflow run benchmarks.yml --repo hvckfy/Rattle-Fang --ref <branch> -f matrix=apart
```

**CPUs.** The server and the client get different physical cores. The hosted runners have two cores of two threads:

| Server CPUs | Server | Client | Load |
| ---: | --- | --- | --- |
| 1 | One thread of a core; the other thread stays idle | Both threads of the other core | 50%, 65% and 80% |
| 2 | Both threads of a core | Both threads of the other core | 50% and 65% |

The `single` placement of the [fixed-rate matrix](#fixed-rate-matrix) also has one server CPU, but there the client uses the other thread of the server's core. The harness keeps itself, the server and the client off the idle thread. Other processes of the runner can still use it, so each sample records how long it was busy.

**Load.** 16, 64, 256 and 1,024 clients send `GET /plaintext` at a share of the unpaced throughput of the slower server. The schedule is that of the fixed-rate matrix. Twelve repetitions run Fang, a second copy of the same Fang binary and Axum in each of the six orders twice. A pause of the virtual machine can multiply P99 of a single sample, so each runner counts with the median of its paired changes. The summary then gives the mean over the runners with a 95% interval.

**The client.** This comparison runs the common [Linux client](../benchmarks/client/main.c) with `-spin`. Its loops then poll their sockets without sleeping, so the server does not pay for waking them, as with a client on another machine. The client always uses all CPU time of its core. Its schedule, reconnects and checks are those of the fixed-rate matrix.

**What it measures.** Over loopback, the kernel takes the [receive time](#fixed-rate-matrix) of a response when the send of the server reaches the device, just before it puts the response into the socket of the client. Each sample has three latencies:

- **Server time:** `wire_ns`, from the send of a request until this receive time. It leaves out late sends and the wait until the client reads the response.
- **Scheduled:** from the due time, for a client without any delay of its own. A slow response also delays the next request of its client here, which the server time alone would hide. The connect counts too.
- **Whole:** from the due time until the client has read the response, like the latency of the fixed-rate matrix.

**When to trust it.** One run is one runner. Download `fang-apart-results-<attempt>` of 8 to 16 runs of the same commit and pool them:

```sh
python3 -I benchmarks/apart.py pool --output summary.md run-*/apart-results.json
```

The summary has one table for each number of server CPUs and states whether these checks pass. Do not use a table if one of its checks does not:

| Check | Limit |
| --- | --- |
| The client is not the limit | At most 5% of the samples of a cell fail, miss the rate or have the `late-sends` mark of the fixed-rate matrix. P99 of the late sends does not differ between Fang and Axum by more than 10% and half of the time between two requests, with an interval that excludes zero. |
| Two copies of one binary do not differ | The change of P99 of the server time is at most 5% as the mean over all cells. In each cell, the half-width of its interval is at most 10 percentage points. |
| The result repeats | 8 to 16 runners with at least two CPU models. Where the interval of Fang against Axum excludes zero, at least three quarters of the runners agree on the direction. |
| A known loss is visible | The [control server](../benchmarks/slow_server.rt) loses 10 µs on each request, or 200 µs on every 50th. The first must raise P50 by 9 to 13 µs. The second must put P99 195 to 240 µs above the P50 without a loss. |

The last check runs with one server CPU and counts for both tables.

The client always asks for receive times at a fixed rate. In a [trial with an earlier client that never sleeps](https://github.com/hvckfy/Rattle-Fang/actions/runs/52781973708), they changed P50 of the whole latency by -0.2% and P99 by -6.8%.

**Limits.** The order of the servers can differ between one and two server CPUs, and neither shows how they scale over more. The time of a real network is not included.

### Axum

For more recent comparisons, see [all four servers on hosted Linux](#latest-verified-results) and the [CPU placement experiment on a separate machine](#comparison-with-axum-on-a-separate-machine).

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

These requests are small and the handlers return at once. The results do not show how the servers compare with large bodies, many headers or routes, or handlers that wait. A handler that waits holds a Fang worker, and there are 64 workers. Axum handlers can wait without a thread. A later run measures [handlers that wait 1 ms](#handlers-that-wait-1-ms).

### Waiting handler matrix

Select `matrix=waiting` to compare synchronous waiting handlers at different worker counts. A pull request with the `benchmark-waiting` label selects this matrix instead of the routine workload. The diagnostic uses the same fixed responses and validates the same bytes as the latency matrix.

- Fang starts 64, 256 or 1,024 explicitly configured workers with the same 1,024 extra connection slots. Gin uses its normal runtime. No Axum sample is included in this diagnostic.
- The zero-delay cells use both payloads and connection modes at 16, 64, 256 and 1,024 clients with 65,536 requests. The waiting cells use static JSON and keep-alive at 64, 256 and 1,024 clients with 4,096 requests, sleeping 1, 20 or 100 ms inside each handler.
- Four repetitions rotate the four arms. The report retains every sample, including errors and thread-start failures, and summarizes successful samples only. It reports throughput, P99, CPU time, context switches and peak RSS. The runner's PID limit is recorded where available.

A sleep is a controlled surrogate for a blocking operation, not a database or asynchronous-handler benchmark. This matrix does not measure long-lived SSE or establish any worker-count recommendation. Compare the ordinary 64-worker results separately against the base latency matrix before judging a change.

### Explicit worker capacity evidence

The [waiting runs](https://github.com/hvckfy/Rattle-Fang/actions/runs/51070446356) at `9006195` passed 800 of 800 samples over two attempts on Xeon 6975P-C runners. In attempt 1 at 1,024 clients with a 20 ms requested delay, Fang with 64 workers delivered 3,092 req/s (P99 324 ms), Fang with 1,024 delivered 30,481 req/s (56.5 ms, peak RSS 48.9 MiB), and Gin delivered 29,359 req/s (57.6 ms, 56.8 MiB). Attempt 2 put Fang with 1,024 at 29,521 req/s, P99 59.6 ms, and peak RSS 48.9 MiB, versus Gin at 30,563 req/s, 54.9 ms, 52.5 MiB. Increasing workers does not remove the native-thread cost or establish a universal win.

The [worker memory run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51078542982/attempts/1) at `a0c1b3e` passed 75 of 75 samples on Xeon 8573C. With 1,024 clients and a 20 ms requested delay (65,536 measured requests per sample), more workers increase throughput and peak RSS. The lowest median P99 in the table occurs at 768 workers.

<!-- figure: workers -->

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
proof-enabled O3 Fang fixture and the same native HTTP/1 generator. It skips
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

The ordinary HTTP matrices run one server at a time. Each sample starts from a fresh process. Warm-up requests fall outside the measured batch.

<!-- figure: sample -->

### Server settings

- [Fang](../benchmarks/fang_server.rt), [Gin](../benchmarks/gin/main.go), [Axum](../benchmarks/axum/src/main.rs) and the [pinned Keratine fixture](../benchmarks/keratine/MODULE.bazel) register the two endpoints below with no middleware or access logging. Each request is bodyless HTTP/1.1 and expects `200`, without compression or TLS.
- All bind an OS-assigned port on `127.0.0.1`. Fang and Gin use five-second idle/read/write timeout settings, but their timeout accounting, framing, kernel socket options, and admission are not identical. Fang uses the public `App` to compile the router, plus `Server::run_concurrent` with 64 workers, 1,088 connection slots (the workers plus a `queue_capacity` of 1024) and a 100-request keep-alive cap. This is **not** the serial README example. Gin uses `gin.New` in release mode with Go `net/http` connection scheduling, not a 64-worker emulation. A Fang connection holds a worker only from the first byte of a request to the end of its response.
- Axum uses `axum::serve` with its default features and the multi-threaded Tokio runtime, which starts one worker thread per CPU. This fixture enforces no timeout or connection limit. It requests a backlog of 4,096, matching Fang and Gin. Tokio defaults to 1,024. The ordinary Keratine fixture requests the same 4,096 via a [benchmark-only listener patch](../benchmarks/keratine/keratine-backlog.patch). Gin and Axum add a `Date` header to each response. Fang does not.

### Client and sample lifecycle

- The [shared runner](../benchmarks/run.py) waits up to 10 seconds for a complete `READY <port>` line on server stdout. The port uses ASCII decimal digits in the range 1–65535. The 128-byte limit includes LF or CRLF. Unrelated diagnostics are skipped. A malformed or oversized `READY ` line, server exit before readiness or timeout fails startup before any load. Partial writes do not restart the deadline. The SSE, request-log and JSON codec runners use the same reader. Historical comparisons keep their pinned harness.
- [Build and test the C11 generator](../benchmarks/client/build.sh) with `bash benchmarks/client/build.sh /tmp/fang-http-client` on Linux. It uses glibc 2.35 or later and Linux 5.11 or later for `epoll_pwait2`. The build uses `cc -O3` and POSIX threads. The version and compiler are recorded in `client-build-info.log`. One thread per available CPU, up to the number of clients, owns its nonblocking sockets. It uses only CPUs in the inherited affinity mask. The client prebuilds request bytes, validates fixed-length HTTP/1.1 responses with a header limit of 8,192 bytes and allows eight seconds per connection attempt and per exchange.
- The [request generator](../benchmarks/client/main.c) runs a fixed number of sequential clients with one socket each and no pipelining, retries, or redirects. New-TCP opens one connection per request and sends `Connection: close`. Keep-alive sends up to 16 sequential requests on each socket and sends `Connection: close` on the last one. Smaller final batches are allowed: at 1024 clients the measured batch is four requests. All servers get the same request sequence and reconnect pattern for a given case. The [fixed-rate matrix](#fixed-rate-matrix) uses its own schedule.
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
| Go | [`1.26.12`](https://go.dev/dl/), installed by the pinned action and verified from [`go.mod`](../benchmarks/gin/go.mod). Gin uses optimized `go build -trimpath`, without cgo. |
| Gin | [`v1.12.0` at `73726dc606796a025971fe451f0aa6f1b9b847f6`](https://github.com/gin-gonic/gin/commit/73726dc606796a025971fe451f0aa6f1b9b847f6). Its [MIT-licensed source](https://github.com/gin-gonic/gin/blob/73726dc606796a025971fe451f0aa6f1b9b847f6/LICENSE) and transitive modules are benchmark-only. The [module checksums](../benchmarks/gin/go.sum) pin downloads, and the artifact records the modules linked into the executable. |
| Rust | [`1.100.1`](../benchmarks/axum/rust-toolchain.toml), installed by `rustup` with the minimal profile. The Axum server uses the default Cargo release profile. |
| Axum | [`0.8.9`](https://crates.io/crates/axum/0.8.9) with Tokio [`1.54.2`](https://crates.io/crates/tokio/1.54.2), both MIT-licensed. [`Cargo.lock`](../benchmarks/axum/Cargo.lock) pins every crate with its checksum, and all of them are benchmark-only. The artifact records the dependency tree. |
| Keratine | The [separate module](../benchmarks/keratine/MODULE.bazel) pins [`5d84eab`](https://github.com/benelog/keratine/commit/5d84eab947e4fee822792d3d63e0abb3be192a91). The ordinary matrix uses the patched listener. The [dedicated comparison](#keratine-comparison) documents its own setup. |

Gin, Axum and Keratine add no dependency to Fang itself. The generator uses Linux socket, timer and event APIs. The supervisor uses the Python standard library.

## Metrics and artifacts

`results.json` contains the exact revisions, runner metadata, execution order, per-sample metrics, and complete comparison rows. The artifact also includes build output, server stdout/stderr, and raw readiness, warm-up, and measurement records, including individual successful request latencies. The job summary presents each sample and per-framework medians for the successful matrix. A failed or incomplete matrix does not have a comparative step summary.

For a successful ordinary routine comparison on a push to `master`, the existing benchmark job also attempts a separate `fang-routine-numeric-<attempt>` artifact. It copies only the generated `summary.md` and the 64 measured client `measurement.json` files for the fixed 1/16-client plaintext/JSON keep-alive/new-TCP matrix. Each retained measurement has 4,096 successful-request latency entries, elapsed time, connection count and an empty error list. The routine summary adds the observed CPU model and affinity, server process CPU ticks and tick rate, CPU microseconds per successful request, and peak RSS bytes from the same existing observations. Metrics below the CPU tick resolution or otherwise unavailable remain `n/a`; CPU time includes the server process over the client subprocess window, not exclusive handler instructions. No build logs, server output, listener/process identity, readiness/warm-up data or full `results.json` are included.

The numeric export is diagnostic and does not change benchmark admission or measurements. The original mixed artifact is uploaded first. Ordinary staging or upload errors are advisory and do not change the completed matrix's result, but the existing overall job timeout and runner cancellation still apply, including during the additional export steps. If the numeric artifact is absent, use no numeric result attributed to that export. The separate artifact is not available retroactively for runs before its introduction.

- **Throughput and latency:** successful requests per measured wall-clock second; each request is timed through body validation, including a TCP dial when it creates a connection. Average and nearest-rank P50/P95/P99 are calculated over successful requests within each valid sample. The comparison reports throughput and P99 medians across the samples for each target; delta is `(Fang / target - 1) × 100%`, so positive means higher throughput or higher latency, respectively.
- **Requests:** success and error counts exclude readiness and warm-up. A client stops after its first error; the report distinguishes failed and unattempted requests.
- **Server CPU and peak RSS:** CPU is the server process user+system tick delta during the load-generator process window (`100%` is one logical CPU). It excludes the client and may exceed `100%`; sub-tick deltas are unavailable. Peak RSS is Linux `VmHWM` from server startup through the end of measurement, including warm-up. It is not a measurement of client or total machine memory.
- **Executable size:** file size in bytes as built, without extra stripping; it reflects compiler, runtime, dependencies, and file-format differences.
- **Missing metrics:** JSON `null` with a status or reason, not a measured zero. Short samples are particularly sensitive to scheduler timing and CPU tick resolution.

## Isolating connection timing

The [JSON connection phase diagnostic](../benchmarks/diagnostics.md#json-connection-phases) separates initial socket opening from reconnect timing for the two original #462 images. Its raw pairs include same-image controls and counts above a common threshold. Read these alongside the original full latency matrix. The diagnostic leaves the default client and workload intact.

## Structured dispatch log overhead

The [dedicated request-log diagnostic](../.github/workflows/request-log-diagnostic.yml) uses one proof-enabled O3 native server executable, the common native HTTP/1 generator and the existing [measurement helpers](../benchmarks/run.py). It alternates disabled and enabled arms for each plaintext/JSON, keep-alive/new-TCP and 16/64/256-client cell, with four repetitions and 16,384 successful measured requests per sample. Both arms share the same runner, limits, route definitions, backlog calibration and build. The enabled arm invokes a minimal inline counting sink (one relaxed counter increment per event, plus missing-clock accounting when necessary); it performs no formatting or storage I/O. Both arms allocate its counter handles at setup to keep setup comparable. A final fixture witness checks the exact number of events including readiness and warmup and requires no missing-clock observations. This measures the cost of the selected counting sink plus observation, not an arbitrary production logger.

The retained raw samples record throughput, nearest-rank P95/P99, server CPU time per successful request, and peak RSS. The comparison pairs each arm with the same repetition; it does not claim that enabling observation is free or that a synchronous storage sink has bounded latency. The ordinary base/head regression matrix independently checks the default disabled path. No queued writer comparison is included; #138 tracks it.

The same workflow runs a second matrix with the same executable, client and cells, in which the other arm has a [CORS policy](../src/cors.rt) that allows any origin and no log sink. Before each sample, one request checks that the response has `Access-Control-Allow-Origin: *` in that arm only. The client sends no `Origin`, so this measures the lookup of that field and the added response field. It does not measure a listed origin, credentials or a preflight.

Both matrices of this workflow run in a separate network namespace. The new-TCP cells open several hundred thousand connections within a minute, and the connection tracking of a runner can drop new ones once its table is full.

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

Use `matrix=routine` for the two routine client counts. To refresh the published results across all four servers, use this procedure.

1. Choose a completed attempt in the [run history](https://github.com/hvckfy/Rattle-Fang/actions/workflows/benchmarks.yml). Check that **Benchmark workload** passed. Download `fang-benchmarks-<attempt>` within the 30-day retention period.
2. In `results.json`, check `status`, `matrix`, `metadata.fang_commit`, `run_id` and `run_attempt` against the workflow. Confirm both repetitions of every workload, mode, client count and server. Check successes, errors and unattempted requests in every measurement.
3. Use the throughput and P99 medians in `comparisons` for each target. Inspect both raw samples before describing a gap. Keep each table on one run and cite its revision, hardware and client. The documentation site draws each figure from the table immediately below its marker.
4. Update the [overview](../README.md#performance) and [status](STATUS.md) with the same evidence. Keep separate experiments identifiable when moving older results into the historical sections.
