# Repository reuse

A retained `Repository` removes the measurable opening cost for repeated
reads. On this fixture the gap to RattleForge for tree, log, refs and
blob reads fell below 1% in the median of cell medians. A structured
diff still did extra work.

The [driver](../../packages/rattle-git/bench/README.md) runs one process
per object format on the same Debian VM as the [cold comparison](git-debian.md).
See [inventory](runs.csv) for the exact revision. The reference is
RattleForge `4619a1422b8c93291a7da035fead59bb277fcddf`. Each adapter
reads an identical local fixture in all six execution orders. The
[90 summaries](git-warm.csv) cover 9,000 observations. The driver
compares returned records and bytes after stopping each timer.

Each figure is in milliseconds. There are six cells per operation and
adapter, covering three rounds on each of SHA-1 and SHA-256. The table
uses the median of six medians and the median of six nearest-rank p99s.
A cell contains 100 samples. Treat small differences as noise.

| Read | Forge | Open each time | Reuse | Forge p99 | Open p99 | Reuse p99 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| tree | 1.379 | 2.525 | 1.372 | 1.570 | 2.856 | 1.598 |
| log | 1.523 | 2.683 | 1.511 | 1.720 | 2.927 | 1.704 |
| refs | 1.268 | 2.422 | 1.259 | 1.496 | 2.774 | 1.491 |
| blob | 3.505 | 4.669 | 3.475 | 3.928 | 5.478 | 3.978 |
| diff | 4.842 | 7.531 | 6.347 | 5.692 | 8.718 | 7.183 |

The package arms call the same instance methods. Opening probes the
repository and hash format. Reuse does this once before timing.
Both package diff arms check both commits and compute a per-file summary
alongside the patch. The Forge call returns the patch alone.

Open once inside the application's authorized operation when the root,
path, object format and configuration remain stable. Check visibility
at each access. Drop the handle if these assumptions change. The fixture
excludes service routing, authorization and network costs. It measures
shared-process reads with Git children and a warm filesystem cache.
