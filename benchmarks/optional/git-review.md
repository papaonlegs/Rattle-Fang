# Reviewed Git operations

The [consumer](../../packages/rattle-git/bench/review.rt) links both adapters
in one optimized executable. The [runner](../../packages/rattle-git/bench/review.py)
alternates the order in each of 100 pairs per row. It checks matching tag
objects and peeled commits, NUL-separated paths, resulting edit trees and
unchanged refs on a rejected precondition. Process counts come from a
separate untimed trace. The [2,800 raw samples](git-review.csv) include
consumer startup and exit. Each x8 sample measures eight calls with one
repository setup, including that setup.

Every pair of values lists RattleForge first and rattle-git second.
CPU is mean user plus system time per sample. Elapsed times include the
median and nearest-rank p99 in milliseconds. One unusually slow pair can
noticeably affect a p99 with only 100 observations per arm.

| Format | Case | Git execs | CPU ms | CPU change | Median ms | P99 ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| sha1 | tag | 2 / 2 | 3.76 / 3.63 | -3.6% | 3.70 / 3.57 | 5.09 / 4.51 |
| sha1 | files | 1 / 2 | 2.67 / 4.23 | +58.4% | 2.61 / 4.13 | 3.73 / 5.64 |
| sha1 | edit | 11 / 8 | 19.95 / 14.93 | -25.2% | 18.89 / 14.48 | 42.25 / 17.90 |
| sha1 | stale | 1 / 2 | 2.69 / 4.54 | +68.6% | 2.77 / 4.45 | 3.49 / 5.87 |
| sha1 | tag-x8 | 16 / 9 | 27.63 / 16.12 | -41.7% | 25.51 / 14.88 | 36.14 / 23.80 |
| sha1 | files-x8 | 8 / 9 | 16.29 / 17.99 | +10.5% | 15.73 / 17.45 | 19.85 / 22.45 |
| sha1 | stale-x8 | 8 / 9 | 14.16 / 16.11 | +13.8% | 13.56 / 15.42 | 17.92 / 19.56 |
| sha256 | tag | 2 / 2 | 4.69 / 4.57 | -2.5% | 4.41 / 4.40 | 7.12 / 6.56 |
| sha256 | files | 1 / 2 | 2.68 / 4.40 | +63.9% | 2.63 / 4.26 | 3.38 / 5.54 |
| sha256 | edit | 11 / 8 | 22.42 / 15.80 | -29.5% | 19.69 / 14.78 | 192.67 / 37.77 |
| sha256 | stale | 1 / 2 | 2.96 / 4.74 | +59.9% | 2.85 / 4.49 | 4.17 / 7.12 |
| sha256 | tag-x8 | 16 / 9 | 27.45 / 16.23 | -40.9% | 26.65 / 15.90 | 32.86 / 19.39 |
| sha256 | files-x8 | 8 / 9 | 15.56 / 16.64 | +7.0% | 15.01 / 16.10 | 22.82 / 20.52 |
| sha256 | stale-x8 | 8 / 9 | 14.11 / 15.79 | +11.9% | 13.80 / 15.16 | 18.07 / 20.10 |

Preparing and publishing the edit saves three Git launches. Reading a
single annotated tag has equal launch counts, while repeated reads reuse
the package's repository observation. For a recursive listing or a stale
edit the package spends one extra launch checking the repository. This
cost is largest on a single call and still visible over eight operations.
The stale case measures a conflict before publication. No failed push
or recovery after an uncertain publication is simulated here.

Peak RSS from Linux `wait4` reached 25,360 KiB for each arm in every row.
This high-water mark includes process startup and cannot isolate the
adapter's live allocations.

## Reproduction

Use Debian 13 x86-64, Git 2.47.3 and the [pinned Rattle setup](runs.csv)
for the `git-review` row. Use RattleForge
`4619a1422b8c93291a7da035fead59bb277fcddf` and rattle-process
`1d1ea2f641ecc63ecd9c342c7a3858265c6695aa`. The measured binary's SHA-256
was `d2e232c6c00ef42ae98792d6034b87647af0c97265e536ecad8a9abd44926b64`.

```sh
python3 -IB packages/rattle-git/bench/review.py "$FORGE" \
  --process "$PROCESS" --reuse --samples 100 --raw git-review.csv
```
