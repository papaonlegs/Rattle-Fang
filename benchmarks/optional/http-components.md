# HTTP input, stream ownership and admission measurements

These are checkpoint results from the integration branch. The [run ledger](runs.csv)
identifies the exact source trees for each profile. All measurements used
one Debian 13 VM, eight logical CPUs on an AMD Ryzen 7 5825U, Linux
6.12.121, Bazel 9.3.1 and Rattle `3237c1496`. The counters cover Rattle
heap requests in separate builds with inlining disabled. Each timing cell
is a median. Compare like trials within a profile. No application, database
or external network is involved.

## Headers and Basic authentication

The [input driver](../request-input/README.md) runs four pairs, each with
20,000 calls after parsing. Lookups have zero, one or two matching fields.
Basic fixtures 0–3 are absent, valid, repeated and malformed respectively.

Borrowed lookups and both Basic profiles made zero measured heap requests.
The vector arms requested 64 bytes when a matching field existed. Timings
include the clock and result checks. One duplicate-presence cell was much
slower on the borrowed arm. These four pairs cannot establish a general
latency improvement.

| method | fixture | arm | CPU ns/op | p99 ns | ops/s | allocs/op | B/op |
| --- | --- | --- | --- | --- | --- | --- | --- |
| basic | 0 | application | 1,137.16 | 702.00 | 878,595.37 | 0.00 | 0.00 |
| basic | 0 | git | 1,147.85 | 696.50 | 871,898.46 | 0.00 | 0.00 |
| basic | 1 | application | 1,140.60 | 721.50 | 877,629.53 | 0.00 | 0.00 |
| basic | 1 | git | 1,133.18 | 736.00 | 883,298.35 | 0.00 | 0.00 |
| basic | 2 | application | 1,139.01 | 721.00 | 878,866.77 | 0.00 | 0.00 |
| basic | 2 | git | 1,156.83 | 716.00 | 865,048.85 | 0.00 | 0.00 |
| basic | 3 | application | 1,148.37 | 711.50 | 870,519.20 | 0.00 | 0.00 |
| basic | 3 | git | 1,116.96 | 651.50 | 896,106.57 | 0.00 | 0.00 |
| first | 0 | borrowed | 1,117.10 | 736.00 | 896,169.91 | 0.00 | 0.00 |
| first | 0 | vector | 1,128.06 | 735.50 | 888,897.57 | 0.00 | 0.00 |
| first | 1 | borrowed | 1,149.64 | 726.00 | 870,691.88 | 0.00 | 0.00 |
| first | 1 | vector | 1,192.07 | 765.00 | 839,338.04 | 1.00 | 64.00 |
| first | 2 | borrowed | 1,145.27 | 688.00 | 873,618.68 | 0.00 | 0.00 |
| first | 2 | vector | 1,176.82 | 756.00 | 850,305.71 | 1.00 | 64.00 |
| has | 0 | borrowed | 1,145.89 | 726.00 | 873,140.98 | 0.00 | 0.00 |
| has | 0 | vector | 1,147.17 | 686.50 | 872,202.24 | 0.00 | 0.00 |
| has | 1 | borrowed | 1,154.55 | 726.00 | 867,109.50 | 0.00 | 0.00 |
| has | 1 | vector | 1,156.00 | 696.00 | 865,162.34 | 1.00 | 64.00 |
| has | 2 | borrowed | 1,888.98 | 2,913.50 | 619,624.27 | 0.00 | 0.00 |
| has | 2 | vector | 1,273.56 | 890.00 | 787,403.69 | 1.00 | 64.00 |
| unique | 0 | borrowed | 1,137.40 | 750.50 | 880,069.82 | 0.00 | 0.00 |
| unique | 0 | vector | 1,143.70 | 736.00 | 874,519.23 | 0.00 | 0.00 |
| unique | 1 | borrowed | 1,192.96 | 736.00 | 839,121.37 | 0.00 | 0.00 |
| unique | 1 | vector | 1,194.03 | 775.00 | 837,600.74 | 1.00 | 64.00 |
| unique | 2 | borrowed | 1,172.13 | 751.00 | 853,557.19 | 0.00 | 0.00 |
| unique | 2 | vector | 1,193.17 | 761.00 | 838,584.91 | 1.00 | 64.00 |

## Incremental multipart

The [same driver](../request-input/README.md#multipart) reuses the input
block. A zero chunk size denotes an already buffered request. For an
8 KiB block, median peak RSS was 528 KiB for 4 KiB of input and 524 KiB
for 16 MiB. The buffered reader spent less CPU on small requests. Larger
entities exceed that fixture's buffered limit.

| KiB | Chunk bytes | Reader | CPU ms/MiB | MiB/s | Peak RSS KiB |
| --- | --- | --- | --- | --- | --- |
| 4 | 0 | buffered | 2.18 | 462.12 | 550.00 |
| 4 | 512 | stream | 2.78 | 362.06 | 526.00 |
| 4 | 8192 | stream | 2.74 | 366.72 | 528.00 |
| 4 | 65536 | stream | 2.84 | 354.15 | 592.00 |
| 32 | 0 | buffered | 1.68 | 602.40 | 632.00 |
| 32 | 512 | stream | 2.46 | 408.38 | 522.00 |
| 32 | 8192 | stream | 2.40 | 417.74 | 528.00 |
| 32 | 65536 | stream | 2.56 | 391.99 | 594.00 |
| 1024 | 512 | stream | 2.45 | 409.05 | 520.00 |
| 1024 | 8192 | stream | 2.33 | 429.39 | 524.00 |
| 1024 | 65536 | stream | 2.41 | 415.91 | 590.00 |
| 16384 | 512 | stream | 2.34 | 426.95 | 522.00 |
| 16384 | 8192 | stream | 2.21 | 451.41 | 524.00 |
| 16384 | 65536 | stream | 2.16 | 463.11 | 588.00 |

## Move-only producers and byte ranges

The [stream driver](../../packages/fang-files/http/bench/README.md) pins
one CPU and runs six alternating pairs. Five complete timing runs cover
both payload sizes. The owned producer saved 24 requested bytes per call,
with the same number of allocations. Its median paired throughput change
was −0.42% at 64 bytes and −0.51% at 1 MiB, with signs varying across
runs. Transport copies and byte checks are part of each operation.

For the selector, size 0 means no range fields and 1 means a range plus
a matching strong validator. P99 for the two selector arms covers a
**batch of 64**. CPU, allocation and throughput units count single calls.
The new selector eliminated two allocations in the matching case.
Ordinary buffered dispatch never calls the selector.

| kind | size | mode | CPU ns/op | p99 ns | ops/s | allocs/op | B/op |
| --- | --- | --- | --- | --- | --- | --- | --- |
| buffered | 64 | control | 5,092.49 | 4,987.50 | 196,328.85 | 16.00 | 636.00 |
| selection | 0 | core | 25.96 | 1,099.00 | 39,779,795.45 | 0.00 | 0.00 |
| selection | 0 | legacy | 28.25 | 1,254.50 | 36,066,580.47 | 0.00 | 0.00 |
| selection | 1 | core | 55.98 | 3,183.50 | 18,031,728.31 | 0.00 | 0.00 |
| selection | 1 | legacy | 69.72 | 4,271.50 | 14,450,224.24 | 2.00 | 128.00 |
| stream | 64 | mutex | 6,861.42 | 14,938.50 | 145,792.08 | 15.00 | 532.00 |
| stream | 64 | owned | 6,909.97 | 14,849.00 | 144,785.16 | 15.00 | 508.00 |
| stream | 1048576 | mutex | 120,790.75 | 184,573.00 | 8,283.55 | 15.00 | 532.00 |
| stream | 1048576 | owned | 121,675.36 | 185,476.00 | 8,219.45 | 15.00 | 508.00 |

## Shared permits

The [permit driver](../../packages/fang-resilience/example/ADMISSION.md)
uses local controls matching the file, Git and MCP admission guards.
There were two runs with eight rounds per run. At 16 threads the shared
guard handled 4.36 million admitted and 4.49 million refused offers per
second. The control rates bracket or approach those rates. Shutdown,
fairness and resource release require separate functional checks.

The two calibrated single-thread allocation runs each covered all
four guards and both outcomes at eight and 16 offers. All 32 samples
recorded zero Rattle heap calls and zero requested bytes inside the
guard loop. Pool construction and thread startup are outside the markers.

| Threads | Outcome | Guard | CPU ns/op | p99 ns | offers/s |
| --- | --- | --- | --- | --- | --- |
| 1 | admitted | files | 1,085.31 | 671.00 | 921,646.73 |
| 1 | admitted | git | 1,086.53 | 656.00 | 920,390.48 |
| 1 | admitted | mcp | 1,095.02 | 691.00 | 913,622.24 |
| 1 | admitted | shared | 1,084.65 | 656.50 | 920,200.47 |
| 1 | refused | files | 1,078.96 | 686.00 | 927,112.29 |
| 1 | refused | git | 1,079.02 | 686.00 | 927,090.23 |
| 1 | refused | mcp | 1,078.47 | 676.00 | 927,819.60 |
| 1 | refused | shared | 1,081.56 | 677.00 | 924,641.80 |
| 4 | admitted | files | 1,180.04 | 1,104.00 | 3,367,847.24 |
| 4 | admitted | git | 1,184.44 | 1,113.50 | 3,330,916.71 |
| 4 | admitted | mcp | 1,202.05 | 1,154.00 | 3,291,860.10 |
| 4 | admitted | shared | 1,206.16 | 1,113.50 | 3,269,040.96 |
| 4 | refused | files | 1,178.95 | 957.00 | 3,348,516.22 |
| 4 | refused | git | 1,211.40 | 1,104.50 | 3,258,965.73 |
| 4 | refused | mcp | 1,184.22 | 937.00 | 3,334,481.98 |
| 4 | refused | shared | 1,169.80 | 855.50 | 3,404,476.55 |
| 16 | admitted | files | 1,373.64 | 1,203.50 | 4,239,302.23 |
| 16 | admitted | git | 1,386.88 | 1,213.50 | 4,558,401.60 |
| 16 | admitted | mcp | 1,363.27 | 1,206.00 | 4,275,675.22 |
| 16 | admitted | shared | 1,348.88 | 1,191.00 | 4,363,043.99 |
| 16 | refused | files | 1,371.42 | 1,164.00 | 4,366,961.40 |
| 16 | refused | git | 1,341.50 | 1,191.00 | 4,485,160.35 |
| 16 | refused | mcp | 1,310.87 | 1,142.00 | 4,357,154.09 |
| 16 | refused | shared | 1,348.26 | 1,163.50 | 4,490,126.51 |
