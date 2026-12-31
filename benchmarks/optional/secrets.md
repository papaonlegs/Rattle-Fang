# Cost of owning a 96-byte secret

[Run 52794561580, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52794561580)
using the [recorded checkout](runs.csv)
on Ubuntu 24.04 x86-64, AMD EPYC 7763.

[Both paths](../../packages/fang-secrets/bench/storage.rt) copy synthetic input,
observe one byte and cleanse the temporary buffer on drop. Whole-process CPU
includes startup. Timing uses six alternating pairs of one million copies each.
The untimed diagnostic build observes Rattle allocator requests between
two markers after warmup. Its calibration checks exact 257, 4,096 and
513-byte allocation, zeroed allocation and reallocation requests.
No application files, passwords or credentials participate.

| Storage | Median copies/s | CPU ns/copy | Median peak RSS KiB | Calls/copy | Bytes requested/copy |
| --- | ---: | ---: | ---: | ---: | ---: |
| Local fixed array | 61,906,339 | 17.30 | 13,556 | 0 | 0 |
| Owned Secret | 17,394,537 | 58.64 | 13,556 | 1 | 97 |

| Copies | Local requests | Owned zeroed requests | Owned bytes requested |
| ---: | ---: | ---: | ---: |
| 8 | 0 | 8 | 776 |
| 16 | 0 | 16 | 1,552 |

The owned representation reserves one sentinel byte for overflow detection.
It completed fewer copies per second in all six pairs. Retain the local
array for fixed-size, request-local work when ownership transfer is
unnecessary. The throughput gap includes copying, checks and cleansing.
It cannot predict application-level latency or memory retention.
Only the Rattle heap entry points are counted. The measured byte count
excludes allocator metadata and any native library allocations.

[All timing rows](secrets.csv). The artifact
`measurements-secrets-52794561580-1` also contains raw counter values and
both binary digests. The SHA-256 of `samples.jsonl` is
`c8a5d0ce53f0e4feb7549229c6ee2d0f93ae0afc26f6156fbc6d447cc0848820`.
An earlier Memcheck run failed before calibration and contributes no data.
