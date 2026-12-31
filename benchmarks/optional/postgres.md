# PostgreSQL transaction cost

[Hosted run 52787448966, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52787448966) on the [recorded checkout](runs.csv).
Only the successful PostgreSQL job supplies these results. The [fixture](../../packages/fang-postgres/tests/transaction_bench.rt)
ran on one Ubuntu 24.04 x86-64 VM with an AMD EPYC 7763 and a disposable
PostgreSQL 17.6 container. [Runner and database configuration](run.sh).
The two arms use the same optimized binary and the same SQL.
Direct executes the transaction commands explicitly. Managed uses the lease helper.
Each process opens all leases in waves, discards the first wave, then measures
1,000 transactions serially. A pool of 100 exercises 100 connections with
one active client. Single inserts one row, batch inserts 100, mixed adds
a read before one insert.

## Paired observations

Each cell gives the direct then managed median across six alternating pairs.
The delta is the median of the six within-pair throughput changes. Wins count
pairs with higher managed throughput. E/R/H counts exchanges, resets and cache
hits per transaction. These matched within every pair. P99 is the median
of per-process 99th percentiles. CPU includes process startup, setup,
checkout, warmup and cleanup, excludes PostgreSQL and divides by measured
operations. Throughput uses summed operation times. RSS is client peak memory.

| Pool | Policy | Work | E/R/H | Tx/s | Paired delta | Wins | P99 µs | CPU µs/tx | RSS KiB |
| ---: | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | scoped | batch | 3/0/0 | 648.82 / 641.86 | -1.28% | 2/6 | 3120.38 / 3409.07 | 684.68 / 684.36 | 13088 / 13088 |
| 1 | scoped | mixed | 4/0/1 | 1454.38 / 1456.22 | -1.05% | 2/6 | 1086.23 / 1019.01 | 155.25 / 155.88 | 13088 / 13088 |
| 1 | scoped | single | 3/0/0 | 1804.56 / 1836.71 | 2.07% | 4/6 | 807.06 / 751.88 | 115.07 / 115.2 | 13088 / 13088 |
| 1 | strict | batch | 4/1/0 | 595.21 / 595.85 | 0.29% | 4/6 | 3521.62 / 3066.33 | 725.68 / 720.14 | 13088 / 13088 |
| 1 | strict | mixed | 5/1/0 | 1203.27 / 1200.37 | -1.12% | 3/6 | 1148.67 / 1267.17 | 189.83 / 197.2 | 13088 / 13088 |
| 1 | strict | single | 4/1/0 | 1487.05 / 1472.05 | -1.96% | 2/6 | 918.07 / 916.2 | 148.1 / 152.75 | 13088 / 13088 |
| 100 | scoped | batch | 3/0/0 | 619.29 / 619.49 | 0.42% | 4/6 | 3353.18 / 3211.77 | 775.18 / 769.28 | 13152 / 13152 |
| 100 | scoped | mixed | 4/0/1 | 1314.69 / 1333.44 | 0.62% | 3/6 | 1294.29 / 1261.92 | 193.21 / 192.23 | 13152 / 13152 |
| 100 | scoped | single | 3/0/0 | 1624.95 / 1622.02 | -0.08% | 3/6 | 957.46 / 1021.81 | 146.84 / 146.56 | 13152 / 13152 |
| 100 | strict | batch | 4/1/0 | 561.03 / 570.89 | 0.68% | 4/6 | 3783.51 / 3418.09 | 816.96 / 812.89 | 13152 / 13152 |
| 100 | strict | mixed | 5/1/0 | 1123.05 / 1111.11 | -1.64% | 1/6 | 1123.8 / 1235.61 | 223.44 / 229.72 | 13152 / 13152 |
| 100 | strict | single | 4/1/0 | 1302.13 / 1316.83 | 0.88% | 5/6 | 1084.18 / 1048.76 | 183.03 / 188.29 | 13152 / 13152 |

All 144,000 timed transactions completed. The paired throughput effect
ranges from −1.96% to +2.07%. Neither API consistently wins across these
workloads. Strict resets connections after each transaction. The scoped
policy saves one exchange for these predeclared operations. Changing policy
has different reuse requirements and does not measure the helper's overhead.

[All 144 sample summaries](postgres.csv) retain the original pairing.
The artifact `measurements-postgres-52787448966-1` contains per-transaction
latencies, runner inputs and binary hash. SHA-256 of `samples.jsonl` is
`024e7ee9361f8923b01349b3855d2c2f9ce5b9b1295b8a709694bc79b1690ae3`.
Hosted artifacts expire after 30 days.

## Opt-in variants

The `postgres-variants` profile measures the two opt-ins of
[#809](https://github.com/hvckfy/Rattle-Fang/issues/809) separately. There is
no result yet. The baseline is the managed scoped transaction. One arm adds
[prepared inserts](../../packages/fang-postgres/README.md#keep-registered-inserts-prepared),
the other sends
[BEGIN with the first read](../../packages/fang-postgres/README.md#start-a-transaction-with-its-first-read).
A control repeats the baseline in both arms. Six pairs alternate the order for
pools of 1 and 100. The driver checks the exchanges, resets, read hits, insert
parses and insert reuses of every sample. It records each latency, the CPU time
of the client and of the whole PostgreSQL container, the request bytes of the
inserts and the peak client memory.

The rule is fixed before the first run. An opt-in **gains** in a cell if
throughput rises, or client and server CPU together fall, in all six pairs with
a median beyond the largest change of the control. It **regresses** if
throughput falls or P99 rises by more than 3% in the median and in at least
five pairs, again beyond the control. An opt-in without a gain in any cell
is removed. A combined arm follows only if both gain. The
[TLS probe](../../packages/fang-postgres-secure/README.md#measure-synchronization)
counts TLS reads for the same variants on a real server.
