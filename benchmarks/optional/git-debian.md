# Git process costs on Debian

Use the [run inventory](runs.csv) for the exact Git trees. The two
comparisons use a Debian 13 x86-64 VM with eight logical CPUs on an AMD
Ryzen 7 5825U, Linux 6.12.121, Git 2.47.3, CPython 3.13.5, Bazel 9.3.1,
Rattle at the inventory pin and the same rattle-process fork at
`84a64e1be1fd0897bc4f53e2bfee215a895a7823`. These local results are
separate from the [hosted measurements](git.md).

The [driver](../../packages/rattle-git/bench/compare.py) runs two rounds
of 100 alternating pairs on each of SHA-1 and SHA-256. A fresh optimized
consumer opens the repository on every invocation. Synthetic repositories
are small and the filesystem cache is warm. Both arms use the same objects.
Each write starts with a fresh copy. Setup and verification of the resulting
tree and parents fall outside the timer. Untimed checks include byte and
object comparisons. Git exec counts come from separate traced invocations.

The tables report the median of the four cell medians and the median
of their four nearest-rank p99s, in milliseconds. Delta spans the four
within-cell median ratios (second arm divided by first, minus one).
The CSV files also contain CPU time per invocation, population SD and
the peak RSS reported by wait4. That peak can include the launcher's
inherited memory and does not isolate package memory. Tail estimates
with 100 observations per cell are sensitive to individual stalls.

## Package revisions

The [48 summaries](git-cost.csv) cover 4,800 timed calls. Both builds
use the same pre-change consumer, manifests, compiler and reference code.
Only the package sources differ. The successful path batches resolution
of immutable commits, combines the patch and change summary, and reads
both direct refs together. Updating references still uses the guarded
transaction. Oversized diffs, ambiguous refs and invalid IDs can require
separate calls.

| Operation | Git execs before / after | Before | After | Delta % | Before p99 | After p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 2 / 2 | 3.55 | 3.59 | -0.83 to 1.27 | 4.50 | 4.62 |
| log-pages | 3 / 2 | 4.98 | 3.64 | -27.16 to -25.79 | 5.45 | 3.96 |
| diff | 5 / 3 | 12.25 | 8.73 | -29.61 to -28.58 | 14.73 | 10.45 |
| edit | 13 / 10 | 18.71 | 15.06 | -19.79 to -19.28 | 22.44 | 18.20 |
| ff | 14 / 6 | 19.39 | 9.49 | -51.25 to -50.84 | 31.45 | 19.98 |
| merge | 15 / 8 | 21.48 | 12.99 | -39.98 to -39.43 | 24.96 | 14.94 |

The unchanged tree operation is the control. Every changed operation
uses fewer Git processes and has a lower median in all four cells.
This result covers cold consumer launches. A long-lived application
that reuses a repository handle has a different cost profile.

## RattleForge and the updated package

The [88 summaries](git-forge.csv) cover 8,800 timed calls. RattleForge at
`4619a1422b8c93291a7da035fead59bb277fcddf` and the package share one
consumer executable and the same process library. The adapter opens a
bare repository for each package call. The reference already has the path.
The paged calls drain the result. The package checks both commit IDs and
provides a structured summary alongside a patch. Its merge operations also
check both expected tips.

| Operation | Git execs Forge / package | Forge | Package | Delta % | Forge p99 | Package p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 1 / 2 | 2.25 | 3.43 | 51.76 to 53.99 | 2.60 | 3.83 |
| tree-pages | 1 / 2 | 2.29 | 3.48 | 51.62 to 54.34 | 2.81 | 3.95 |
| log | 1 / 2 | 2.42 | 3.61 | 47.19 to 51.23 | 3.09 | 4.17 |
| log-pages | 1 / 2 | 2.41 | 3.62 | 47.68 to 51.85 | 2.79 | 4.00 |
| refs | 1 / 2 | 2.17 | 3.37 | 52.19 to 56.03 | 2.75 | 4.03 |
| blob | 2 / 3 | 4.74 | 5.94 | 24.04 to 26.73 | 5.60 | 6.77 |
| zip | 3 / 3 | 15.50 | 15.10 | -3.43 to -1.74 | 17.11 | 17.75 |
| diff | 2 / 3 | 5.90 | 8.65 | 46.24 to 47.52 | 7.41 | 11.26 |
| edit | 11 / 10 | 16.31 | 14.93 | -8.87 to -8.17 | 18.31 | 16.90 |
| ff | 4 / 6 | 7.00 | 9.42 | 34.16 to 34.93 | 8.95 | 11.23 |
| merge | 8 / 8 | 13.03 | 12.91 | -1.17 to -0.43 | 14.88 | 14.91 |

The workloads exclude the HTTP service, database, authorization and CI.
Comparing absolute times across the hosted Ubuntu and Debian runs would
mix different processors, operating systems and Git versions.

## Second pass

An additional [4,800 calls](git-cost-2.csv) used the same frozen revision
reader and the same control revision. The candidate combined both direct
ref checks with object type checks, and removed the repeated preflight
before the final ref transaction. The transaction still verifies both
reviewed IDs for a merge.

| Operation | Git execs before / after | Before | After | Delta % | Before p99 | After p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 2 / 2 | 3.93 | 3.92 | -0.94 to 0.37 | 4.54 | 4.59 |
| log-pages | 3 / 2 | 5.64 | 4.13 | -27.47 to -26.51 | 6.97 | 5.15 |
| diff | 5 / 3 | 12.75 | 9.06 | -29.41 to -28.83 | 15.59 | 10.55 |
| edit | 13 / 9 | 18.68 | 13.70 | -26.84 to -26.43 | 21.33 | 16.29 |
| ff | 14 / 4 | 19.22 | 6.78 | -64.82 to -64.16 | 32.89 | 10.31 |
| merge | 15 / 6 | 22.29 | 10.69 | -52.09 to -51.25 | 44.52 | 25.54 |

The [8,800 Forge comparison calls](git-forge-2.csv) below use the new
single-call `diff_at`. Each arm starts two Git processes for diff. Only
the package also reports per-file line counts and binary markers.
The cold consumer still opens a checked repository for each read.
See [repository reuse](git-warm.md) for a separate experiment that
measures calls inside a long-lived consumer.

| Operation | Git execs Forge / package | Forge | Package | Delta % | Forge p99 | Package p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 1 / 2 | 2.20 | 3.37 | 51.24 to 55.15 | 2.55 | 3.68 |
| tree-pages | 1 / 2 | 2.23 | 3.36 | 49.67 to 52.48 | 2.72 | 3.81 |
| log | 1 / 2 | 2.39 | 3.53 | 45.46 to 50.62 | 2.75 | 4.05 |
| log-pages | 1 / 2 | 2.52 | 3.75 | 47.07 to 51.41 | 3.18 | 4.50 |
| refs | 1 / 2 | 2.19 | 3.37 | 51.24 to 55.63 | 2.54 | 3.69 |
| blob | 2 / 3 | 4.72 | 5.86 | 23.89 to 25.14 | 5.54 | 6.71 |
| zip | 3 / 3 | 15.24 | 14.82 | -2.99 to -2.28 | 17.16 | 16.83 |
| diff | 2 / 2 | 5.84 | 7.40 | 25.21 to 27.41 | 6.93 | 8.46 |
| edit | 11 / 9 | 16.26 | 13.69 | -16.08 to -15.54 | 19.11 | 15.80 |
| ff | 4 / 4 | 6.96 | 6.75 | -3.83 to -2.88 | 8.11 | 7.68 |
| merge | 8 / 6 | 13.03 | 10.22 | -21.66 to -21.49 | 14.97 | 12.40 |

Both comparisons passed an independent replay of CSV and JSON sample
counts, order, inputs, process counts and summary statistics. Fast-forward
and two-parent merge now use four and six Git commands respectively.
Keep paired deltas within a run. Absolute times moved even for unchanged
operations between runs.

## Patch-only comparison on the integrated branch

Revision `5dc0f13` adds a patch-only request. The [96 cells](git-forge-3.csv)
cover 9,600 fresh invocations on the same VM with the same two object
formats and alternating order as above. Both patch outputs match the same
Git byte oracle. Replay verified the sample counts, order, Git calls and
summary rows. Times are milliseconds. Each time column gives the median of
the four per-round, per-format statistics. The range gives the four paired
changes in median time, relative to Forge.

| Operation | Git execs Forge / package | Forge | Package | Delta % | Forge p99 | Package p99 |
| --- | --- | --- | --- | --- | --- | --- |
| tree | 1 / 2 | 2.25 | 3.42 | 50.54 to 54.05 | 2.59 | 4.08 |
| tree-pages | 1 / 2 | 2.23 | 3.36 | 49.77 to 52.98 | 2.52 | 3.82 |
| log | 1 / 2 | 2.42 | 3.58 | 47.80 to 49.51 | 2.86 | 4.01 |
| log-pages | 1 / 2 | 2.39 | 3.62 | 49.88 to 51.43 | 2.77 | 4.26 |
| refs | 1 / 2 | 2.16 | 3.32 | 52.15 to 55.78 | 2.48 | 3.76 |
| blob | 2 / 3 | 4.78 | 5.95 | 24.41 to 24.72 | 5.65 | 6.76 |
| zip | 3 / 3 | 15.38 | 15.01 | -3.23 to -1.70 | 17.41 | 16.87 |
| diff | 2 / 2 | 5.87 | 7.42 | 26.08 to 27.66 | 6.37 | 8.56 |
| patch | 2 / 2 | 5.82 | 6.05 | 2.48 to 4.10 | 7.42 | 7.63 |
| edit | 11 / 9 | 16.34 | 13.72 | -16.43 to -15.98 | 19.33 | 16.77 |
| ff | 4 / 4 | 7.03 | 6.82 | -3.39 to -2.48 | 8.29 | 7.87 |
| merge | 8 / 6 | 13.02 | 10.26 | -21.25 to -20.89 | 15.21 | 12.06 |

Use `patch_at` when line counts and binary markers are unnecessary.
The extra median time for that call was 2.48–4.10% against Forge.
The structured `diff_at` still spent 26.08–27.66% more. On tree and log
reads, opening and validating a fresh handle still costs an extra process.
Reuse a handle only for an authorized, stable repository as described in
[the warm experiment](git-warm.md).
