# Local staging and snapshot reads

The [driver](../../packages/fang-files/linux/tests/paired.py) ran at
`5dc0f13` on the [Debian VM](git-debian.md) with one worker, fresh
directories, three pairs per case and 1 MiB chunks. The order alternated
starting with C. The file-backed directory was on ext4. The 100 MiB
workload also ran in memory. All 18 samples checked every byte and
completed without errors. The file runs checked published size as well.
See [build inputs](runs.csv) and [sample values](files.csv).

Each column gives a median over three samples. `direct` uses C and
`benchmark` uses the Rattle package. Both call the same Linux shim for
file storage. Each memory implementation allocates its own buffer.

| Workload | Arm | Write MiB/s | Read MiB/s | CPU µs/MiB | Peak RSS KiB |
| --- | --- | --- | --- | --- | --- |
| memory 100 MiB | direct | 7120.6 | 14086.2 | 100.0 | 105660 |
| memory 100 MiB | benchmark | 7038.8 | 1582.8 | 700.0 | 106040 |
| file 100 MiB | direct | 84.9 | 2205.3 | 1200.0 | 3408 |
| file 100 MiB | benchmark | 251.2 | 1340.5 | 1400.0 | 3916 |
| file 5120 MiB | direct | 419.9 | 2887.4 | 994.1 | 3492 |
| file 5120 MiB | benchmark | 414.5 | 1572.1 | 1298.8 | 3868 |

Paired changes use the C rate as denominator. Positive values indicate
higher throughput. The write and read rates exclude process startup.
GNU time records CPU and peak RSS for the combined process including
setup and verification. The page cache remains warm for reads.

| Writes | Median % | Min % | Max % |
| --- | --- | --- | --- |
| memory 100 MiB | 2.0 | -5.7 | 5.8 |
| file 100 MiB | 73.6 | 48.2 | 302.9 |
| file 5120 MiB | -0.6 | -1.3 | 13.0 |

| Reads | Median % | Min % | Max % |
| --- | --- | --- | --- |
| memory 100 MiB | -88.8 | -88.9 | -88.6 |
| file 100 MiB | -39.2 | -47.0 | -34.0 |
| file 5120 MiB | -45.6 | -50.1 | -45.6 |

At 5 GiB the median paired change was -0.6% for writes and -45.6%
for reads. The read gap was even larger in memory (-88.8%). The measured
read includes a full [Rattle slice equality check](../../packages/fang-files/linux/tests/benchmark.rt)
or [C memcmp](../../packages/fang-files/linux/tests/direct.c) on every
chunk. Separating validation from copying would be necessary to attribute
the gap to a particular layer. The 100 MiB file write spread was especially
large. Three pairs cannot resolve storage variability or isolate the cost of
a wrapper from compiler, allocation and byte comparison differences.
Do not infer network, cold storage or multi-user throughput.
