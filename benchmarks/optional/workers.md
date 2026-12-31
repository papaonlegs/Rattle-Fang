# Worker admission and queue wait

[Hosted run 52791191127, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52791191127)
using the [recorded checkout](runs.csv)
on Ubuntu 24.04 x86-64, AMD EPYC 9V45.

The [fixture](../../packages/fang-workers/bench/main.rt) uses eight workers
and 32 waiting slots. Each client offers 256 identical jobs. Every job
sleeps one millisecond. Both arms include admission lock retries in wait
time. Each pair of figures gives local FIFO then Fang executor. Numbers are
medians over six alternating pairs. CPU includes process lifetime divided by
completed jobs. P99 measures first offer through handler entry. Throughput
includes drain. The delta is the median paired change in completed jobs per
second. Median peak RSS was 13,508 KiB for both arms in all cases.

| Clients | Load | Completed | Refused | Lock retries | Jobs/s | Paired delta | P99 µs | CPU µs/job |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | steady | 256 / 256 | 0 / 0 | 0 / 0 | 927.75 / 927.97 | 0.04% | 13.21 / 13.24 | 25.79 / 25.69 |
| 4 | steady | 1024 / 1024 | 0 / 0 | 16 / 29.5 | 3706.72 / 3696.05 | -0.46% | 14.82 / 18.74 | 22.91 / 23.62 |
| 16 | steady | 4096 / 4096 | 0 / 0 | 37 / 108.5 | 7522.83 / 7524.51 | 0.09% | 1073.35 / 1071.38 | 14.32 / 14.16 |
| 1 | saturated | 40 / 40 | 216 / 216 | 1 / 1 | 7271.74 / 7297.68 | 0.1% | 4234.18 / 4235.84 | 34.59 / 35.62 |
| 4 | saturated | 40 / 40 | 984 / 984 | 57 / 62 | 7296.35 / 7336.13 | -0.31% | 4242.56 / 4243.75 | 50.58 / 48.15 |
| 16 | saturated | 40 / 40 | 4056 / 4056 | 139 / 295 | 7381.4 / 7267.97 | -1.78% | 4234.4 / 4258.75 | 106.81 / 108.59 |

All steady offers completed. At four clients the executor's median P99
increased from 14.82 µs to 18.74 µs. At 16 saturated clients its throughput
fell in all six pairs and lock retries increased. This short burst typically
completes only 40 jobs. It measures queue saturation and drain. A sustained
saturated workload may behave differently. No HTTP, database or password
processing runs here. The local queue models the Atuin pattern.

[All 72 sample summaries](workers.csv). Per-job waits and runner metadata
are in `measurements-workers-52791191127-1`. The SHA-256 of
`samples.jsonl` is `c5c4bebd44a965932c9bad40e73694f3bc410c586cd6278c8e2b32f1fb3ae770`.
The incomplete earlier run counted contention as capacity refusal and is excluded.

## Sustained saturation and recovery

The [interval fixture](../../packages/fang-workers/bench/intervals.rt)
uses one pool throughout each trial. The local FIFO and executor have
eight workers, 32 waiting slots and the same one-millisecond handler. Each
offer costs one unit. The executor admits a combined maximum cost of 40.
The [original controls](../../packages/fang-workers/bench/main.rt) remain
available as `steady` and `saturated`. The interval trial repeats those
workloads with extra timing and accounting before the paced phases.

| Phase | Offers per trial | Pacing |
| --- | ---: | --- |
| Steady | 256 per client | Each client waits for its last completion |
| Burst | 256 per client | No pacing or wait for completion |
| Sustained | 65,536 | 4,096 waves of 16 offers every 500 µs over 2.048 s |
| Recovery | 2,048 | 128 waves of 16 offers every 8 ms over 1.024 s |

Divide each paced wave equally among 1, 4 or 16 clients. Each producer
targets the original monotonic schedule. A delayed producer catches up.
Retain late-wave counts and maximum lag to identify scheduling interference.
No new offers arrive during drain. Recovery starts on the same pool after
the last sustained job finishes. The fixture checks at least 100 complete
queue turnovers in the sustained case, at least one capacity refusal,
zero skipped jobs and full release after draining the executor.

### What changed under load

The [executor](../../packages/fang-workers/src/executor.rt) publishes when
an open queue fills its last waiting slot. A producer can then return
`Full` with the original job and charge before trying the lock. Every
successful admission still checks closure, capacity and cost under the
lock. Cancellation, dequeue and closure clear the full indication.

The [#767 comparison](https://github.com/hvckfy/Rattle-Fang/issues/767)
used one Debian 13 VM with eight logical CPUs on an AMD Ryzen 7 5825U,
Linux 6.12.121, glibc 2.41 and Rattle `3237c1496`. The two executables
below identify the run. The measurement metadata records both full source
revisions. Each executable runs both the local FIFO and the executor.

| Library | Benchmark executable SHA-256 |
| --- | --- |
| Base at `ad0d2d16` | `718f682cad7ee44824ce46891f3d00187402df96b52c628de056c18dca18ad3e` |
| With early full refusal | `371d7ae56c542ea35c7062c60642ce4f81a3357a7f000052a94799ba533fe96f` |

The [first run](worker-intervals.jsonl) and the [repeat](worker-repeat.jsonl)
keep each phase sample, medians and paired changes
for all client counts. Both omit individual job arrays. The SHA-256 of
the first full `workers-profile.jsonl` including those arrays is
`e8bdfdcdeb7f993fec3e679e9da61615fc2d0ac1e48787a586f92d42bbb07877`.

These are medians over six rounds for the three cases that test the
throughput and latency questions. Every accepted job completed. Counts can
have half units because the median averages the middle two observations.
Rates show active jobs/s followed by jobs/s including drain.

| Clients and phase | Library and queue | Completed | Refused | Retries | Retries/offer | Jobs/s | Drain ms | CPU µs/job | P99 µs | Peak KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 steady | Base FIFO | 1024 | 0 | 25.5 | 0.0249 | 3541.06 / 3541.06 | 0 | 39.44 | 44.17 | 632 |
| 4 steady | Base executor | 1024 | 0 | 61.5 | 0.0601 | 3529.22 / 3529.22 | 0 | 45.84 | 60.20 | 620 |
| 4 steady | Candidate FIFO | 1024 | 0 | 35 | 0.0342 | 3536.49 / 3536.49 | 0 | 40.56 | 43.27 | 636 |
| 4 steady | Candidate executor | 1024 | 0 | 55 | 0.0537 | 3525.78 / 3525.78 | 0 | 45.68 | 60.40 | 620 |
| 16 sustained | Base FIFO | 15253.5 | 50282.5 | 1958.5 | 0.0299 | 7429.11 / 7430.47 | 4.357 | 48.71 | 4328.26 | 1292 |
| 16 sustained | Base executor | 15172.5 | 50363.5 | 4692.5 | 0.0716 | 7391.12 / 7391.70 | 4.216 | 55.89 | 4354.37 | 1392 |
| 16 sustained | Candidate FIFO | 15247 | 50289 | 2080 | 0.0317 | 7426.22 / 7426.91 | 4.553 | 49.20 | 4326.57 | 1288 |
| 16 sustained | Candidate executor | 15197.5 | 50338.5 | 3072 | 0.0469 | 7401.04 / 7402.69 | 4.554 | 55.59 | 4348.19 | 1396 |
| 16 recovery | Base FIFO | 2048 | 0 | 96.5 | 0.0471 | 1999.82 / 1999.82 | 0 | 43.53 | 1139.28 | 1356 |
| 16 recovery | Base executor | 2048 | 0 | 491 | 0.2397 | 1999.81 / 1999.81 | 0 | 51.79 | 1165.86 | 1456 |
| 16 recovery | Candidate FIFO | 2048 | 0 | 112.5 | 0.0549 | 1999.82 / 1999.82 | 0 | 43.34 | 1136.86 | 1352 |
| 16 recovery | Candidate executor | 2048 | 0 | 480.5 | 0.2346 | 1999.81 / 1999.81 | 0 | 48.97 | 1149.57 | 1460 |

The paired changes below use the same rounds. Each comparison gives the
second arm's change relative to the first. The FIFO comparisons use the
local control in the same build. The executor comparison measures the
change across builds.

| Clients and phase | First → second | Retries/offer | Active jobs/s | Jobs/s with drain | CPU/job | P99 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 4 steady | FIFO → base executor | +116.69% | −0.37% | −0.37% | +14.71% | +36.73% |
| 4 steady | FIFO → candidate executor | +76.97% | −0.30% | −0.30% | +13.27% | +43.43% |
| 4 steady | Base → candidate executor | −13.88% | −0.07% | −0.07% | −0.89% | −2.39% |
| 16 sustained | FIFO → base executor | +134.33% | −0.48% | −0.49% | +14.47% | +0.57% |
| 16 sustained | FIFO → candidate executor | +48.86% | −0.36% | −0.35% | +11.95% | +0.44% |
| 16 sustained | Base → candidate executor | −33.47% | +0.06% | +0.09% | −0.03% | −0.17% |
| 16 recovery | FIFO → candidate executor | +336.48% | −0.0003% | −0.0003% | +13.70% | +1.04% |
| 16 recovery | Base → candidate executor | −6.69% | +0.0006% | +0.0006% | −4.15% | −1.19% |

| 16 sustained, base → candidate executor | Median paired difference | Median paired change | Pairs with increases / decreases |
| --- | ---: | ---: | ---: |
| All retries | −1599.5 | −33.47% | 0 / 6 |
| Retries on refused offers | −1297.5 | −41.94% | 0 / 6 |
| Drain time | +299.92 µs | +7.11% | 6 / 0 |

At sustained load the candidate executor needed fewer retries than the
base in every pair. Most savings came from offers that ultimately failed
on capacity. Active throughput and CPU per completion each improved in
only three pairs. Drain took longer in all six. The candidate executor
still trailed its local FIFO in active throughput in every pair. Reducing
retries alone did not remove the gap.

With four steady clients the executor's P99 exceeded the matching FIFO
in all six pairs in both builds. Comparing the two executors, P99 rose in
three pairs and fell in three. The early refusal cannot help this case
because four outstanding jobs never fill the queue. Recovery reached the
offered rate, although synchronized waves still
contended for the lock.

### Independent repeat

The same two executables ran another six balanced rounds per case on
the same VM. The full second file has SHA-256
`a3ed0b1bb2eda556f3d8046201f7352c4e3d88e793742c57d5445917ccc7a6ef`.
Both runs used Bazel 9.3.1 with the VM's eight CPUs and no additional
user-slice CPU quota. Each run contributed 288 phase samples.

At 16 sustained clients the candidate executor again reduced retries
relative to the base in every pair (median −32.22%). Active throughput
changed by +0.11% and CPU per completion by −3.29%. Drain fell by 1.00%,
with three increases and three decreases. The first run's longer drain
did not repeat. The local FIFO still delivered 0.46% more active work
per second on the paired comparison.

At four steady clients the candidate executor's p99 was 19.45% higher
than the matching FIFO in the repeat and higher in every pair. Against
the base executor its p99 fell by 6.92% in the repeat. The direction
varied in the first run. Full-queue rejection reduces retries under load
but cannot explain the four-client gap.

Use early refusal to limit wasted work under saturation. Budget separately
for drain and measure handler-entry latency with the application's actual
service times before [adopting the executor in Atuin](https://github.com/hvckfy/Fang-Atuin/issues/74).
This experiment covers neither HTTP nor database or password work.

### Reproduction

Use two clean source snapshots at the full base and candidate SHAs. In a
disposable copy of the base overlay only the candidate's worker module
`BUILD.bazel`, `bench/main.rt` and `bench/intervals.rt` to compile the
same measurement code against each library. In each `packages/fang-workers`
module run the following with the same pinned compiler and host settings.
Preserve both binaries separately.

```sh
bazel test --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:queue_test
bazel build --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:executor_bench
```

In the candidate worker module, use Python 3.10 or later on Linux and
supply the full source revisions and absolute paths to their executables.

```sh
python3 -I bench/test_intervals.py
python3 -I bench/intervals.py --baseline "$BASE_SHA" "$BASE_EXE" --candidate "$HEAD_SHA" "$HEAD_EXE" > intervals.jsonl
```

The [driver](../../packages/fang-workers/bench/intervals.py) rotates client
counts and reverses the order of the four binaries and arms in alternate
rounds. The default is six paired rounds per case. Require the final
`complete` record. Keep the entire JSONL with the runner's CPU quota and
Bazel version. Each sample records offer counts and raw successful job
IDs, waits, finish times and retries. The driver checks unique job identities
and the executor checks the sum of dropped offers and retried attempts.

- A busy lock retries the same job. A full queue ends the logical offer.
  The retries-per-offer denominator includes both accepted and refused
  jobs. P99 uses the nearest rank from first attempt through handler entry,
  including retries. The raw sample also separates retried and immediate
  admissions. A retry can coincide with scheduling delay, so an association
  between retries and tail waits cannot establish causation.
- Active throughput counts completions by the end of the producer interval.
  For paced loads this includes any overrun past the scheduled end. A short
  burst may have zero completions before drain. Use the rate including
  drain when comparing bursts. Drain time ends at the last accepted job's
  recorded completion and excludes shutdown and output formatting.
- CPU per completion covers all process threads between producer release
  and the drained marker, including synchronization. Peak RSS is the
  cumulative process high-water mark at that marker. Raw job records from
  earlier intervals remain in memory. These scopes differ from those of
  the original six burst and steady cases above.
- Each paired change uses matching rounds. Compare candidate executor to
  base executor and separately to the local control. Percentages use the
  median per-pair relative change and remain unavailable if a denominator
  is zero. Absolute differences and direction counts are always recorded.
