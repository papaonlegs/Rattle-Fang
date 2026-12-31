# Git Smart HTTP under concurrent probes

The [runner](../../packages/fang-git-http/README.md#compare-synchronous-and-readiness-servers)
completed 32 mirror clones on a single Debian 13 VM. Each row has four
alternating pairs with the same 12 MiB synthetic object, stored pack size
and refs. Every mirror passed a strict Git object check. The HTTP client
used Git 2.47.3 and the system TLS provider. Only the loopback interface
was available during the run.

Values list the synchronous fixture first and the readiness fixture second.
Each value is the median across those four fresh servers. CPU columns
are seconds per clone for the server and its waited children. Child RSS
is a sampled peak for the process tree. p99 values are medians of the
within-clone percentiles for simultaneous health requests and scheduled
heartbeats.

| Backend | Transport | MiB/s | Server CPU s | Child CPU s | Server KiB | Child KiB | Small p99 ms | Heartbeat p99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| direct | http | 27.77 / 28.24 | 0.030 / 0.040 | 0.315 / 0.300 | 5582 / 5356 | 34026 / 33994 | 0.855 / 0.847 | 1.034 / 0.880 |
| direct | https | 23.35 / 23.55 | 0.160 / 0.160 | 0.315 / 0.300 | 10220 / 10238 | 33956 / 33938 | 11.635 / 3.901 | 9.853 / 3.449 |
| cgi | http | 27.16 / 27.02 | 0.030 / 0.050 | 0.315 / 0.320 | 5616 / 5534 | 40700 / 40670 | 0.939 / 0.993 | 1.169 / 0.879 |
| cgi | https | 23.13 / 22.40 | 0.165 / 0.170 | 0.330 / 0.325 | 11260 / 10274 | 40822 / 40752 | 9.373 / 3.844 | 8.080 / 4.409 |

The HTTPS fixtures allow two simultaneous sessions in the synchronous
server and sixteen in the readiness server. A clone and two overlapping
probes can exceed the first limit. The comparison measures both layouts
together with their capacity settings.

The largest difference was in HTTPS health requests. Their p99 fell
from 11.6 to 3.9 ms during direct clones and from 9.4 to 3.8 ms during
CGI clones. CGI over HTTPS also had lower median throughput in the
readiness fixture. The HTTP results went in both directions. Server
CPU includes the concurrent probes and is quantized in 10 ms ticks.
A clone lasts less than a second here. Few probes land in each interval,
so an individual scheduling delay can dominate its p99.

See `git-ready` in the [run ledger](runs.csv) for the source tree and
Rattle revision. The [raw observations](git-ready.jsonl) include the
fixture and binary digests, the per-clone samples and paired differences.
These are two Fang configurations on a local VM. The
[RattleForge adapter comparison](git-http.md) measures a different workload.
