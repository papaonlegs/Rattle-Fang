# HTTP/1 transfer results on Debian 13

The [measurement driver](../../packages/fang-https-openssl/bench/measure.py)
used a private Linux VM with eight logical CPUs and the
[recorded compiler](runs.csv). The [build procedure](../../.github/package-suite/transport-measure.sh)
uses the same isolated OpenSSL sources, source verifier and process pin
in both arms. Five rounds alternate revision order on loopback.
The subsequent merge of #749 changed documentation only. The source
tree under `src/` matches the measured revision in each arm.

[Per-sample statistics](transport.csv) include observed latency, CPU,
memory, request counts and errors. The full local run also retained
the individual latencies. These results describe the synthetic
benchmarks. They do not measure production traffic or HTTP/2.

## Why the stream writer changed

The initial version read the clock after every positive partial write,
then checked it again before the next write. With the default timeout,
idle expiry cannot precede total expiry. In all five paired plaintext
downloads the synchronous candidate served fewer bytes per second and
used more CPU per request. Median paired changes were -13.7% in throughput,
+15.8% in CPU per request and +10.6% in p99. The optional fixed-size and
readiness modes exercised different paths.

The follow-up retains the post-write sample for shorter idle timeouts
and cancellation. Otherwise the next write or the check before handing
control back to the producer observes the same total deadline. The table
below records the **initial** revision to keep that regression visible.

## HTTP/1 transport measurements

The [run inventory](runs.csv) records the first transport sample set as attempt 1 against base `4d66fbbd91c2432525e75173d8f07b8dca652f25`.

5 paired rounds per workload on one Linux loopback runner. All 250 timed samples completed with validated responses and no errors. Each row compares the candidate mode with the synchronous baseline for the same workload.

Cells show the baseline median → candidate median. The final column shows the range of paired changes in server CPU per request. Full sample distributions and paired differences are in the local raw archive.

| Protocol | Workload | Mode | Requests/s | P99 µs | CPU µs/request | Peak KiB | Payload MiB/s | CPU range |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| http | health | sync | 6388.5 → 6306.5 | 218.7 → 199.0 | 48.6 → 52.8 | 4064.0 → 4272.0 | — | +0.1% … +9.1% |
| http | health | ready | 6388.5 → 7030.3 | 218.7 → 192.7 | 48.6 → 50.7 | 4064.0 → 4052.0 | — | -14.4% … +5.9% |
| http | idle | sync | 6170.4 → 6356.9 | 218.0 → 192.9 | 56.2 → 49.5 | 4012.0 → 4184.0 | — | -22.4% … +0.2% |
| http | idle | ready | 6170.4 → 6953.2 | 218.0 → 200.0 | 56.2 → 53.2 | 4012.0 → 4064.0 | — | -19.2% … +11.0% |
| http | hold | sync | 6242.4 → 6380.5 | 218.9 → 222.5 | 57.6 → 52.0 | 3992.0 → 4136.0 | — | -20.0% … +18.1% |
| http | hold | ready | 6242.4 → 6824.2 | 218.9 → 207.4 | 57.6 → 57.9 | 3992.0 → 4116.0 | — | -17.9% … +11.1% |
| http | events | sync | 6066.5 → 6190.1 | 213.4 → 219.8 | 62.0 → 52.8 | 4044.0 → 4136.0 | — | -20.0% … -0.5% |
| http | wait | sync | 6315.3 → 6354.3 | 228.8 → 220.1 | 51.9 → 53.9 | 4060.0 → 4252.0 | — | -6.8% … +18.3% |
| http | wait | ready | 6315.3 → 6844.3 | 228.8 → 196.3 | 51.9 → 55.8 | 4060.0 → 4256.0 | — | -3.4% … +11.2% |
| http | process-hold | sync | 6334.0 → 6327.8 | 208.9 → 214.1 | 53.3 → 52.6 | 4268.0 → 4292.0 | — | -12.9% … +8.7% |
| http | download | sync | 171.4 → 147.9 | 6437.5 → 7255.3 | 5715.6 → 6617.1 | 4004.0 → 4108.0 | 1371.3 → 1183.5 | +8.1% … +33.3% |
| http | download | ready | 171.4 → 201.6 | 6437.5 → 5357.6 | 5715.6 → 4866.5 | 4004.0 → 4216.0 | 1371.3 → 1612.7 | -44.1% … -11.4% |
| http | download | fixed | 171.4 → 272.0 | 6437.5 → 4069.5 | 5715.6 → 3578.3 | 4004.0 → 4124.0 | 1371.3 → 2175.8 | -63.2% … -28.2% |
| http | upload | sync | 74.6 → 75.8 | 13992.2 → 13810.3 | 13592.7 → 13302.9 | 4032.0 → 4164.0 | 596.5 → 606.1 | -6.6% … +0.7% |
| http | upload | ready | 74.6 → 179.9 | 13992.2 → 5825.9 | 13592.7 → 5347.5 | 4032.0 → 4096.0 | 596.5 → 1439.5 | -62.2% … -59.6% |
| http | process | sync | 170.2 → 162.0 | 6555.7 → 7883.7 | 4933.9 → 5075.4 | 4204.0 → 4280.0 | 1361.5 → 1296.1 | -4.0% … +20.6% |
| https | health | sync | 22.3 → 22.3 | 48252.7 → 48261.4 | 1311.7 → 1320.9 | 8364.0 → 8792.0 | — | -0.9% … +1.1% |
| https | health | ready | 22.3 → 22.6 | 48252.7 → 48153.7 | 1311.7 → 1235.4 | 8364.0 → 8528.0 | — | -7.5% … -2.9% |
| https | idle | sync | 22.6 → 22.6 | 48292.0 → 48217.3 | 1255.1 → 1260.8 | 8268.0 → 8672.0 | — | -2.4% … +4.1% |
| https | idle | ready | 22.6 → 22.6 | 48292.0 → 48254.8 | 1255.1 → 1241.3 | 8268.0 → 8540.0 | — | -2.3% … +4.1% |
| https | hold | sync | 22.6 → 22.6 | 48106.6 → 48061.9 | 1697.8 → 1706.1 | 8388.0 → 8652.0 | — | -1.4% … +5.7% |
| https | hold | ready | 22.6 → 22.6 | 48106.6 → 48236.1 | 1697.8 → 1244.9 | 8388.0 → 8660.0 | — | -27.4% … -22.5% |
| https | events | sync | 22.6 → 22.6 | 48103.5 → 48126.4 | 1689.7 → 1697.6 | 8396.0 → 8720.0 | — | -1.8% … +1.0% |
| https | wait | sync | 22.6 → 22.6 | 48076.6 → 48091.9 | 1688.9 → 1683.7 | 8396.0 → 8640.0 | — | -3.4% … +3.1% |
| https | wait | ready | 22.6 → 22.6 | 48076.6 → 47996.1 | 1688.9 → 1249.0 | 8396.0 → 8656.0 | — | -28.5% … -22.9% |
| https | process-hold | sync | 22.6 → 22.6 | 48141.4 → 48051.6 | 1222.0 → 1253.7 | 8540.0 → 8772.0 | — | -0.3% … +3.1% |
| https | download | sync | 17.7 → 17.5 | 59456.3 → 60090.1 | 11263.6 → 11983.6 | 8508.0 → 8580.0 | 141.7 → 140.4 | +5.8% … +7.9% |
| https | download | ready | 17.7 → 18.1 | 59456.3 → 56914.0 | 11263.6 → 11770.9 | 8508.0 → 8528.0 | 141.7 → 144.9 | +0.9% … +7.4% |
| https | download | fixed | 17.7 → 19.3 | 59456.3 → 53632.9 | 11263.6 → 7519.4 | 8508.0 → 8628.0 | 141.7 → 154.5 | -34.7% … -31.7% |
| https | upload | sync | 57.6 → 58.2 | 17877.4 → 17588.6 | 16557.3 → 16361.0 | 8364.0 → 8628.0 | 460.6 → 466.0 | -1.6% … +1.0% |
| https | upload | ready | 57.6 → 100.7 | 17877.4 → 10407.6 | 16557.3 → 9074.1 | 8364.0 → 8584.0 | 460.6 → 805.9 | -46.0% … -43.1% |
| https | process | sync | 18.0 → 17.6 | 60392.4 → 60523.2 | 11137.7 → 11231.6 | 8568.0 → 8840.0 | 143.7 → 140.6 | -3.2% … +7.5% |

Each short sample contains 128 new connections. Bulk samples contain eight 8 MiB transfers, so bulk P99 is the slowest transfer. TLS includes its handshake. The events case uses synchronous SSE on both revisions. The hold and wait cases time unrelated health requests while one producer or handler is paused. The process cases include the real process adapter. Server CPU excludes child CPU, which is recorded separately at Linux tick resolution for completed downloads. No cross-workload aggregate is calculated.

## Follow-up after removing duplicate clock reads

The repeat uses [the same driver](../../packages/fang-https-openssl/bench/measure.py)
on the same VM with `CASES = ("download", "process", "events")`,
`READY = ("download",)` and `ROUNDS = 10`. The two source builds
ran in parallel and completed before timing began. The binaries ran
one at a time. The order reversed on alternating rounds. The baseline includes the
documentation-only #749. Both arms use the isolated provider.
The [second set of samples](transport-recheck.csv) covers the affected
synchronous streams, the fixed-length variant and the readiness
download. The other scenarios above describe the initial build.

Across the ten pairs, median changes in synchronous HTTP downloads
were +0.7% in throughput, +0.8% in p99 and -0.6% in CPU per request.
For HTTPS they were +0.1%, approximately zero and -0.2%. The previous
consistent slowdown did not recur. Synchronous HTTP process transfers
showed -1.1% throughput, +1.9% p99 and +0.5% CPU at the median. Treat
small changes as observations on this host. These paired medians can
differ from ratios of the separate medians in the table.

### Ten-round comparison

The [run inventory](runs.csv) records the repeat as transport attempt 2 against base `11a24a55428a13116573a63f849cbd68b8ca3dc5`.

10 paired rounds per workload on one Linux loopback runner. All 160 timed samples completed with validated responses and no errors. Each row compares the candidate mode with the synchronous baseline for the same workload.

Cells show the baseline median → candidate median. The final column shows the range of paired changes in server CPU per request. Full sample distributions and paired differences are in the local raw archive.

| Protocol | Workload | Mode | Requests/s | P99 µs | CPU µs/request | Peak KiB | Payload MiB/s | CPU range |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| http | download | sync | 173.1 → 174.8 | 6073.3 → 6114.0 | 5664.9 → 5612.7 | 4044.0 → 4098.0 | 1384.7 → 1398.2 | -4.2% … +9.5% |
| http | download | ready | 173.1 → 202.8 | 6073.3 → 5186.6 | 5664.9 → 4833.9 | 4044.0 → 4204.0 | 1384.7 → 1622.6 | -17.4% … -0.9% |
| http | download | fixed | 173.1 → 307.5 | 6073.3 → 3708.7 | 5664.9 → 3146.4 | 4044.0 → 4174.0 | 1384.7 → 2460.1 | -46.4% … -32.3% |
| http | process | sync | 176.9 → 177.2 | 6254.5 → 6559.2 | 4927.3 → 4887.8 | 4194.0 → 4308.0 | 1414.9 → 1417.3 | -7.6% … +5.8% |
| http | events | sync | 6334.4 → 6373.7 | 214.0 → 224.4 | 53.1 → 50.2 | 4064.0 → 4096.0 | — | -12.2% … +21.7% |
| https | download | sync | 17.5 → 17.5 | 59912.2 → 59960.5 | 11162.3 → 11187.4 | 8560.0 → 8708.0 | 140.3 → 140.2 | -20.9% … +2.2% |
| https | download | ready | 17.5 → 18.3 | 59912.2 → 56606.3 | 11162.3 → 11690.2 | 8560.0 → 8594.0 | 140.3 → 146.0 | -18.3% … +42.1% |
| https | download | fixed | 17.5 → 19.0 | 59912.2 → 55965.8 | 11162.3 → 7492.8 | 8560.0 → 8688.0 | 140.3 → 151.7 | -48.2% … -13.0% |
| https | process | sync | 17.7 → 17.9 | 60103.2 → 59972.5 | 10922.2 → 11000.6 | 8794.0 → 8776.0 | 141.4 → 142.9 | -16.8% … +13.8% |
| https | events | sync | 22.6 → 22.6 | 48140.5 → 48119.8 | 1693.4 → 1692.6 | 8464.0 → 8702.0 | — | -2.0% … +2.2% |

Each short sample contains 128 new connections. Bulk samples contain eight 8 MiB transfers, so bulk P99 is the slowest transfer. TLS includes its handshake. The events case uses synchronous SSE on both revisions. The process cases include the real process adapter. Server CPU excludes child CPU, which is recorded separately at Linux tick resolution for completed downloads. No cross-workload aggregate is calculated.
