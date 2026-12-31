# HTTP archive and clone measurements

The [four-pair comparison](../../packages/fang-git-http/bench/README.md)
at `5dc0f13` on the [Debian VM](git-debian.md) used the isolated
OpenSSL provider for both arms, Git 2.47.3 and process pin
`1d1ea2f641ecc63ecd9c342c7a3858265c6695aa`.
The [RattleForge reference](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf)
and the package ran on the same Fang checkout over cleartext loopback.
Each served a fixed 12 MiB synthetic repository using four workers
and one transfer slot. All 32 [samples](git-http.csv) passed the ZIP
or mirror validation with equal byte counts in every pair. See the
[revision inventory](runs.csv).

Each value is the median of the available samples. A parenthesized
count indicates fewer than four observations. A dash means no sample.
The nearest-rank p99 refers to concurrent health probes. Short transfers
yield few probes. CPU covers server and reaped child time including
the final poll, at the resolution of the Linux scheduler clock. The
child RSS column is the sampled peak of direct children. Short-lived
processes can be missed.

| Case | Arm | MiB/s | Probe p99 ms | CPU s | Server peak KiB | Child peak KiB |
| --- | --- | --- | --- | --- | --- | --- |
| zip | forge | 46.97 | 0.552 | 0.250 | 5446 | 29098 |
| zip | fang | 46.72 | 0.562 | 0.245 | 4344 | 29086 |
| zip-paced | forge | 8.00 | 0.663 | 0.240 | 5384 | 29104 |
| zip-paced | fang | 8.00 | 0.599 | 0.245 | 4414 | 29188 |
| clone-direct | forge | 20.22 | 1.173 | 0.320 | 4676 | 4312 |
| clone-direct | fang | 23.43 | 1.207 | 0.305 | 4592 | 4310 |
| clone-cgi | forge | 22.62 | 1.262 | 0.320 | 4614 | 3688 |
| clone-cgi | fang | 23.04 | 1.094 | 0.325 | 4570 | 3630 |

Paired throughput changes use Forge as denominator. ZIP counts received
bytes and clone counts stored pack bytes. The paced client limits ZIP
reads to 8 MiB/s.

| Case | Median % | Min % | Max % |
| --- | --- | --- | --- |
| zip | -0.8 | -1.8 | 0.5 |
| zip-paced | 0.0 | 0.0 | 0.0 |
| clone-direct | 8.8 | -21.9 | 109.6 |
| clone-cgi | 1.4 | -32.7 | 42.7 |

The direct-clone median change was +8.8%, with a range from -21.9% to
+109.6%. Both clone comparisons changed direction, so a repeatable speed
advantage is unresolved. The unpaced ZIP comparison stayed within 2%.
These small paired samples measure specific routes with a warm page
cache. They exclude a real application database, user authentication,
push, TLS transfers and deployment effects.
