# SQLite job coordination

[Hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52794907345/job/163417410078)
on the [recorded checkout](runs.csv), Ubuntu 24.04 image
20261129.29.1, Linux 7.0.0-1020-azure x86-64, four logical CPUs,
Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`.
The [raw observations](jobs.jsonl) cover 36 successful timed runs,
36,864 claims, 36,864 renewals and no unrecovered failures. The earlier
attempt that stopped on a busy commit is excluded.

The [fixture](../../packages/fang-jobs/examples/reports/benchmark.rt)
starts on a fresh local database with the same application index and 1,024
jobs of 64 bytes. One claim and one renewal per job share the timed phase.
A busy start, operation or commit retries after cleanup and a 250 µs delay
on either path. Latencies include retries. Recovery measures reopening
and reconciling 1,024 expired leases separately. CPU and peak RSS include
process setup and recovery. Each row gives medians of three observations,
including the median of the three per-run p99 values.

| Queue | Workers | Strategy | Claims/s | Claim p99 ms | Renew p99 ms | Busy retries | Recovery ms | CPU µs/job | RSS KiB |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| homogeneous | 1 | fifo | 545 | 2.01 | 2.69 | 0 | 4.41 | 673.83 | 4576 |
| homogeneous | 1 | eligible | 526 | 2.44 | 2.5 | 0 | 4.3 | 771.48 | 4500 |
| homogeneous | 4 | fifo | 509 | 56.55 | 77.02 | 17534 | 4.32 | 1015.63 | 5316 |
| homogeneous | 4 | eligible | 491 | 61.69 | 66.78 | 18074 | 4.49 | 1142.58 | 5236 |
| homogeneous | 16 | fifo | 455 | 176 | 183.04 | 91345 | 4.33 | 2089.84 | 10156 |
| homogeneous | 16 | eligible | 421 | 194.04 | 189.99 | 100486 | 4.48 | 2353.52 | 10224 |
| mixed | 1 | fifo | 571 | 2.94 | 2.35 | 0 | 4.37 | 673.83 | 4432 |
| mixed | 1 | eligible | 526 | 3.19 | 2.38 | 0 | 4.29 | 761.72 | 4404 |
| mixed | 4 | fifo | 514 | 59.99 | 57.77 | 17350 | 4.44 | 1005.86 | 5292 |
| mixed | 4 | eligible | 470 | 64.73 | 76.62 | 18361 | 4.11 | 1132.81 | 5304 |
| mixed | 16 | fifo | 460 | 192.45 | 186.77 | 93009 | 4.28 | 2080.08 | 9976 |
| mixed | 16 | eligible | 440 | 213.24 | 165.5 | 97240 | 4.57 | 2275.39 | 10176 |

## Paired changes in claims per second

Each difference subtracts FIFO from the eligible path on the same pair.
The [driver](../../packages/fang-jobs/examples/reports/paired.py) alternates order.

| Queue | Workers | Minimum | Median | Maximum |
| --- | ---: | ---: | ---: | ---: |
| homogeneous | 1 | -44 | -42 | 15 |
| mixed | 1 | -262 | -62 | -19 |
| homogeneous | 4 | -20 | -18 | -17 |
| mixed | 4 | -64 | -30 | -14 |
| homogeneous | 16 | -43 | -34 | -21 |
| mixed | 16 | -30 | -20 | -19 |

The application query chooses an eligible job and checks the expected
attempt before leasing it. FIFO ignores labels. On mixed queues its cost
is only a reference for an unfiltered operation. The single-worker mixed
cell is especially noisy. With sixteen workers both strategies spend
substantial time waiting for the writer. Compare worker counts before
adopting a high-concurrency configuration. These results cover the SQLite
coordinator alone. They exclude worker execution and RattleForge policy.
