# JSON page measurements

See the [fresh borrowed page comparison](../json-page/BORROWED.md) for the later `JsonBuffer::write_array` and `JsonStringRef` measurements. The original profiles below use different inputs and builds.

[Timing run 52787448966, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52787448966)
using the [recorded checkout](runs.csv)
on Ubuntu 24.04 x86-64, AMD EPYC 9V74. The JSON profile completed.
Other profiles in the same workflow are independent.
A [separate Linux job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52795147349)
successfully [replayed](../json-page/replay.py) 25 byte receipts, all 234 samples
and 119,808 operation timings. The allocation job in that workflow was
superseded. Timings and allocation evidence are separate.

The [fixture](../json-page/README.md) checks fresh output against identical
synthetic pages. Nested uses JsonWriter and JsonArray. Buffer uses one
JsonBuffer. Fixed models a dedicated field layout with classification on
every invocation. The fixture does not run Fang-Atuin, a database or HTTP.
Keep application field order, identifiers and business rules in the consumer.

## Fresh output

Each cell gives a median across six orders. CPU includes the output
comparison and disposal. Percentiles summarize individual sample percentiles.
An empty page shares one control between the two profiles.

| Payload | Rows | Writer | Documents/s | P50 ns | P99 ns | CPU ns/document | Peak RSS KiB |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| plain | 0 | nested | 16600340.21 | 30 | 31 | 81.82 | 406 |
| plain | 0 | buffer | 11426204.91 | 60 | 61 | 109.27 | 408 |
| plain | 0 | fixed | 16875698.54 | 30 | 31 | 80.97 | 408 |
| plain | 1 | nested | 876804.87 | 1056.5 | 1472 | 1164.08 | 448 |
| plain | 1 | buffer | 1061113.91 | 902 | 956.5 | 966.12 | 450 |
| plain | 1 | fixed | 1237781.2 | 771 | 816 | 830.33 | 448 |
| escaped | 1 | nested | 437057.14 | 2203.5 | 2424 | 2314.25 | 472 |
| escaped | 1 | buffer | 499561.45 | 1932.5 | 2093 | 2025.3 | 476 |
| escaped | 1 | fixed | 366257.78 | 2669 | 2944.5 | 2753.46 | 474 |
| plain | 100 | nested | 9326.82 | 105831.5 | 121780 | 107256.01 | 844 |
| plain | 100 | buffer | 11594.54 | 85281 | 102517 | 86267.23 | 842 |
| plain | 100 | fixed | 13153.37 | 75196 | 86778.5 | 76048.25 | 840 |
| escaped | 100 | nested | 4359 | 220546 | 274340.5 | 229434.09 | 1268 |
| escaped | 100 | buffer | 5230.28 | 188779 | 210911.5 | 191225.89 | 1572 |
| escaped | 100 | fixed | 3724.17 | 266704.5 | 295131 | 268532.53 | 1576 |

## Paired CPU changes

Each change is a percentage of the corresponding buffer measurement in
that pair. Negative values mean lower CPU. The four buffer A/A repeats
give a same-arm noise reference.

| Payload | Rows | Fixed median % | Six fixed changes % | Fixed range % | Four A/A changes % |
| --- | ---: | ---: | --- | --- | --- |
| plain | 0 | -26.31 | -26.18, -27.34, -27.17, -26.43, -24.19, -25.88 | -27.34 to -24.19 | -4.51, 1.34, 0.16, -1.01 |
| plain | 1 | -14.08 | -12.04, -17.01, -14.62, -17.17, -13.54, -8.82 | -17.17 to -8.82 | 3.34, -6.39, 3.19, -2.5 |
| escaped | 1 | 36.19 | 38.98, 36.15, 38.49, 32.6, 36.23, 34.65 | 32.6 to 38.98 | -3.21, 1.1, 0.38, -4.19 |
| plain | 100 | -11.83 | -11.99, -11.56, -11.66, -12.84, -12.31, -11.52 | -12.84 to -11.52 | -1.43, -0.45, -0.13, 0.65 |
| escaped | 100 | 41.18 | 34.97, 40.03, 42.34, 44.79, 35.06, 45.78 | 34.97 to 45.78 | 4.32, -0.76, 0.45, 12.3 |

For 100 plain records the fixed layout cost 11.83% less CPU per page.
With escaped text it cost 41.18% more. The direction is consistent in
each of the six orders for these two workloads. A single ranking would
hide the difference. Keep the general writer available for varied text.
Use a dedicated layout only with a byte oracle and representative data.

## Rattle allocation requests

[Hosted diagnostic](https://github.com/hvckfy/Rattle-Fang/actions/runs/52795818266/job/163420527128)
on a [separate checkout](runs.csv), Ubuntu 24.04 x86-64, GDB 15.1.
Each cell gives calls / requested bytes for one document. The
[raw records](allocations.jsonl) cover 35 distinct observations.
The [calibration](../json-page/ALLOCATIONS.md) before and after the
matrix observed each expected request once. Borrow and copy are controls.

| Payload | Rows | Borrow | Copy | Nested | Buffer | Fixed | Buffer grow | Fixed grow |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| plain | 0 | 0 / 0 | 1 / 2 | 2 / 9 | 1 / 2 | 1 / 2 | 1 / 2 | 1 / 2 |
| plain | 1 | 0 / 0 | 1 / 947 | 20 / 8339 | 1 / 1026 | 1 / 1026 | 8 / 3010 | 8 / 3010 |
| escaped | 1 | 0 / 0 | 1 / 2244 | 27 / 22308 | 3 / 7182 | 15 / 11764 | 10 / 5110 | 21 / 11368 |
| plain | 100 | 0 / 0 | 1 / 95361 | 1749 / 805671 | 1 / 102402 | 1 / 102402 | 14 / 229810 | 14 / 229810 |
| escaped | 100 | 0 / 0 | 1 / 225061 | 2409 / 2132046 | 3 / 716814 | 1203 / 1131214 | 17 / 655350 | 1215 / 975520 |

Both flat writers requested one allocation for 100 plain rows with the
usual capacity hint. The escaped case needed 1,203 calls for fixed and
three for buffer. This supports investigating temporary encoded fields
in the fixed implementation. Reallocation counts include the full new
request size. The totals cannot establish live memory, bytes copied or
allocation counts in the optimized timing binary. Inlining is disabled
for this diagnostic. There is only one measurement per cell.

## Growth and isolated operations

Starting with capacity two instead of the usual hint changes CPU as follows.
Component timings each cover their own checked operation on the given rows.
They overlap the page work and cannot be summed to infer a page cost.

| Payload | Rows | Writer | Median change % | Four changes % |
| --- | ---: | --- | ---: | --- |
| plain | 1 | buffer | 6.78 | 12.57, 6.64, 6.91, 2.41 |
| plain | 1 | fixed | 8.03 | 4.44, 11.33, 4.74, 17.41 |
| escaped | 1 | buffer | 10.22 | 4.57, 10.94, 9.51, 13.28 |
| escaped | 1 | fixed | -1.76 | -2.34, -1.17, -4.14, -0.4 |
| plain | 100 | buffer | 2.94 | 2.99, 2.9, 3.59, 2.45 |
| plain | 100 | fixed | 2.75 | 2.74, 3.03, 2.55, 2.76 |
| escaped | 100 | buffer | -0.31 | -0.06, 4.8, -1.43, -0.57 |
| escaped | 100 | fixed | -0.66 | -0.93, -0.38, -0.15, -1.2 |

| Component | Rows | Operations/s | P50 ns | P99 ns | CPU ns/op | Peak RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| classify-plain | 1 | 1423499.91 | 671 | 671 | 727.41 | 412 |
| classify-plain | 100 | 15267.72 | 64815 | 76557.5 | 65506.95 | 484 |
| classify-escaped | 1 | 1067343.57 | 892 | 902 | 964.19 | 408 |
| classify-escaped | 100 | 11270.37 | 87829.5 | 100838.5 | 88745.12 | 482 |
| quote-plain | 1 | 1435559.04 | 661 | 721 | 724.79 | 424 |
| quote-plain | 100 | 15258.32 | 64330 | 83408 | 65550.62 | 688 |
| quote-escaped | 1 | 580476.58 | 1637 | 1873 | 1753.02 | 444 |
| quote-escaped | 100 | 5886.97 | 169630 | 192384.5 | 169885.98 | 760 |
| decimal | 1 | 11432371.96 | 60 | 70 | 112.16 | 412 |
| decimal | 100 | 264875.03 | 3695.5 | 4151.5 | 3798.62 | 482 |

For repeated values, [prepare the escaped string once](../json-page/QUOTED.md)
and pass it to the destination buffer. For one-off fields use ordinary
`string`. This original timing binary predates the new reuse path.
[All sample summaries](json.csv) retain the phase and pair number.

| Identity | Value |
| --- | --- |
| Artifact | `measurements-json-52787448966-1` |
| Samples SHA-256 | `14fa32eb9b265b11dc8aecbcf38a79d610d5096b3b3cd591144089ec7fac3066` |
| Binary SHA-256 | `9df0b7752e3e1d5f3e5d4ef956e4b930d5273d4156c6f26798b22bdd5a0da199` |

The runner retains per-operation JSONL for 30 days.
