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

[#809](https://github.com/hvckfy/Rattle-Fang/issues/809) asked for a separate
measurement of two opt-ins of the managed scoped transaction:

- **Pipelined.** [BEGIN with the first read](../../packages/fang-postgres/README.md#start-a-transaction-with-its-first-read)
  in one exchange.
- **Prepared.** Registered inserts that stay prepared on each connection.

A control repeats the baseline in both arms. Six pairs alternate the order for
pools of 1 and 100. The driver checks the exchanges, resets and read hits of
every sample. It records each latency, the CPU time of the client and of the
whole PostgreSQL container and the peak client memory.

The rule was fixed before the run. An opt-in **gains** in a cell if
throughput rises, or client and server CPU together fall, in all six pairs with
a median beyond the largest change of the control. It **regresses** if
throughput falls or P99 rises by more than 3% in the median and in at least
five pairs, again beyond the control. An opt-in without a gain in any cell
is removed. A combined arm follows only if both gain.

[Hosted run 53000698267, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/53000698267)
measured the [recorded checkout](runs.csv) on one Ubuntu 24.04 VM with four
CPUs of an Intel Xeon Platinum 8573C. All 168 samples with 168,000 timed
transactions completed. Each change is the median of six paired changes. CPU
adds the client and the PostgreSQL container.

| Pool | Change | Work | Tx/s before / after | Tx/s | Pairs up | CPU | Pairs down | P50 | P99 |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | control | single | 2,564 / 2,574 | +1.0% | 3/6 | −1.6% | 4/6 | −1.4% | +1.5% |
| 1 | control | mixed | 2,109 / 2,138 | +0.9% | 3/6 | −1.1% | 4/6 | +0.1% | −0.9% |
| 1 | prepared | single | 2,591 / 2,637 | +2.6% | 5/6 | −8.6% | 5/6 | −3.5% | −3.8% |
| 1 | prepared | batch | 1,160 / 1,183 | +0.8% | 4/6 | −0.5% | 4/6 | −1.5% | −2.9% |
| 1 | prepared | mixed | 2,236 / 2,157 | −2.7% | 2/6 | +7.3% | 2/6 | +4.1% | −3.8% |
| 1 | pipelined | mixed | 2,097 / 2,569 | **+24.1%** | 6/6 | −21.8% | 6/6 | −19.2% | −16.3% |
| 1 | pipelined | mixed-batch | 1,036 / 1,093 | +9.4% | 5/6 | +10.0% | 3/6 | −6.8% | −6.2% |
| 100 | control | single | 2,422 / 2,384 | −2.1% | 2/6 | +24.9% | 0/6 | +2.5% | +1.2% |
| 100 | control | mixed | 1,996 / 1,986 | −1.0% | 2/6 | +1.1% | 2/6 | +1.5% | +2.9% |
| 100 | prepared | single | 2,417 / 2,476 | +1.7% | 4/6 | −0.1% | 3/6 | −1.4% | −5.7% |
| 100 | prepared | batch | 1,078 / 1,079 | +1.9% | 3/6 | −3.3% | 6/6 | −3.7% | −2.8% |
| 100 | prepared | mixed | 1,955 / 2,038 | +4.8% | 6/6 | −4.6% | 4/6 | −4.8% | −2.3% |
| 100 | pipelined | mixed | 1,966 / 2,303 | **+17.4%** | 6/6 | −4.5% | 6/6 | −15.2% | −14.0% |
| 100 | pipelined | mixed-batch | 944 / 1,029 | +9.0% | 5/6 | −1.0% | 4/6 | −5.8% | −6.6% |

- **Pipelined gains** for a read and one insert at both pool sizes: three
  exchanges instead of four, and throughput up in all six pairs. Before a batch
  of 100 rows throughput rose in five pairs, which is no gain under the rule.
- **Prepared gains nowhere,** so the driver no longer has it. It saved up to
  51% of the request bytes of a single insert, but the exchanges stay the same.
  The closest cell is mixed work with a pool of 100. Its median of +4.80% is
  just below the largest change of the mixed control, 4.84%.
- Neither meets the rule for a regression. Peak client memory did not change.
- The control moves by up to 9.9% in throughput and 53% in CPU within one pair.
  Only one client is active, and the database runs on the same four CPUs.
  Treat the size of the effect as a value for this runner.

The profile now measures the pipelined opt-in with a control for the same work.
On a real server with TLS the [probe](../../packages/fang-postgres-secure/README.md#measure-synchronization)
counted 40 TLS reads for ten managed transactions and 30 for ten pipelined
ones, both with the buffered reader and with
[either OpenSSL provider](https://github.com/hvckfy/Rattle-Fang/actions/runs/53000734318).

[All 168 sample summaries](postgres-variants.csv) retain the pairing. The
artifact `measurements-postgres-variants-53000698267-1` has each latency.
SHA-256 of its `samples.jsonl` is
`8bb1c80ae818b27ac0784a48d491d4f2d666cd3e4f31bcfd1fcce5ec882e70c6`.
