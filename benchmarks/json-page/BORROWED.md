# Fresh JSON pages on Debian

[Issue #672](https://github.com/hvckfy/Rattle-Fang/issues/672) compares a generic writer with the [fixed Atuin layout](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/packages/atuin-record-codec/src/lib.rt#L257-L355). Use the [migration example](parity.rt) for a known number of rows. The caller retains the field order, application limits, NUL checks, ID conversion and error mapping. Both writers take the same preformatted UUIDs and fresh byte slices. The fixed arm uses the current Fang fallback for escaped strings. The results describe validation, serialization, byte equality and disposal. They exclude UUID formatting, database access and HTTP.

## Method

The [measured checkout](https://github.com/hvckfy/Rattle-Fang/pull/758/commits/016e777e643d17a92555e1b9ea11d08d7eec7be4) ran on Debian 13.8, Linux 6.12.121, an eight-vCPU KVM guest on an AMD Ryzen 7 5825U. Bazel 9.3.1 built the proof-enabled optimized profile using Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. Use the [profile procedure](README.md#hosted-verification) with `taskset -c 3 python3 -IB parity.py` for each of three independent runs on this guest.

Each run checks 18 documents against the oracle and measures every ordering of all three arms. Each size and payload thus has 18 paired observations across three runs. [Raw sample metrics](borrowed-debian.csv) include process CPU, throughput and latency summaries for all 324 samples. Each sample has 16 warmup operations and 512 timed operations. Replay checked 165,888 individual latencies before aggregation.

Single short timings sometimes returned zero on the virtual clock. We excluded incomplete runs and kept the positive-duration check. In the reported series a timed operation writes 256 empty pages, 16 single-record pages or one 100-record page. The CSV records CPU and rate per operation. Divide CPU by `documents_per_operation` and multiply rate by that count to obtain per-document values. P99 remains the latency of the entire operation. The two empty controls both encode `[]`.

## Results

The table shows median CPU time per document in nanoseconds. The last three columns use the median of the paired percentage changes of buffer relative to fixed. Each pair uses the same run, payload, row count and order index. Negative CPU and P99 changes and positive rate changes favor the buffer.

| Payload | Rows | Nested | Fixed | Buffer | CPU | Documents/s | Operation P99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plain | 0 | 16.07 | 12.54 | 12.59 | −0.26% | +0.24% | −2.06% |
| Plain | 1 | 1,423.58 | 805.51 | 701.72 | −12.61% | +14.53% | −6.15% |
| Plain | 100 | 135,302.52 | 73,693.82 | 61,771.53 | −15.34% | +18.15% | −10.81% |
| Escaped | 0 | 16.20 | 12.78 | 12.52 | −1.83% | +2.19% | 0.00% |
| Escaped | 1 | 3,333.80 | 2,857.24 | 2,170.93 | −24.00% | +31.79% | −24.48% |
| Escaped | 100 | 336,407.01 | 286,248.42 | 212,092.58 | −26.09% | +35.34% | −22.75% |

On nonempty pages the buffer used less CPU in all 72 pairs. At 100 rows it had a lower P99 in 16 of 18 plain pairs and 17 of 18 escaped pairs. Median P99 per 100-row document was 100.04 µs vs 113.54 µs for plain data and 275.57 µs vs 364.01 µs for escaped data. Empty controls were close. The plain empty arm used less CPU in only 9 of 18 pairs. The median of paired changes can have a different sign from the difference of the two separate medians.

In the [earlier build](https://github.com/hvckfy/Rattle-Fang/pull/758/commits/c5c228d62d1e05607ac6e73037ebbbcdb4852b68) the optimized buffer entry point reserved a 1.5 KiB stack frame even for empty arrays. After moving the nonempty loop to a separate function the entry point uses an 88-byte frame. The empty controls previously cost about 7% more process CPU than fixed. These are separate runs on a VM. They do not establish an application-wide speedup or a guarantee for other hardware.

The [earlier calibrated allocation counts](../optional/json.md) cover a separate diagnostic binary with the original fixture. This run measures no allocator calls. Peak RSS includes the process and fixture.

## Run identities

- Binary SHA-256 `344bb943082d6eca57903a476bb3e26cea66318ede1d4a225559c801afecc2c8`
- Run 1 JSONL SHA-256 `323faff36455a58b1fcb2324375ae4c8c56c2c0f005e4007d679205f10d2285c`
- Run 2 JSONL SHA-256 `56d10de5e988a07f0d89c3ccd85b2f93176bbee3a8429d676a80dbfcd64aea39`
- Run 3 JSONL SHA-256 `8a1af5f46a49981e64308da4cd092f936ac2f70b85b560a8d6a84ae3bc1c4fa0`
