# Cold Git adapters

For the updated package and the same-host before/after comparison,
see the [Debian measurements](git-debian.md).

[Hosted observations](https://github.com/hvckfy/Rattle-Fang/actions/runs/52791191127/job/163404586231)
on the [recorded Fang checkout](runs.csv),
RattleForge `4619a1422b8c93291a7da035fead59bb277fcddf`,
rattle-process `84a64e1be1fd0897bc4f53e2bfee215a895a7823`,
Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Git 2.56.1.
GitHub Ubuntu 24.04 image 20261129.29.1, x86-64, four logical CPUs.

Each cell has two rounds of 100 alternating pairs on each of SHA-1 and
SHA-256. Ranges cover all four format/round combinations. Delta is the
within-round package median divided by the Forge median, minus one.
[All 88 summaries](git.csv) include CPU per invocation, population SD,
nearest-rank p99 and the largest process RSS. For individual samples see
`measurements-git-52791191127-1/pairs.csv` while the artifact is retained.

| Operation | Git execs Forge / package | Forge median ms | Package median ms | Delta % |
| --- | --- | --- | --- | --- |
| tree | 1 / 2 | 1.31 to 1.31 | 1.89 to 1.91 | 44.97 to 45.74 |
| tree-pages | 1 / 2 | 1.30 to 1.31 | 1.90 to 1.90 | 45.17 to 45.77 |
| log | 1 / 2 | 1.39 to 1.39 | 1.98 to 1.98 | 42.28 to 42.60 |
| log-pages | 1 / 3 | 1.39 to 1.39 | 2.64 to 2.65 | 90.31 to 90.75 |
| refs | 1 / 2 | 1.25 to 1.25 | 1.83 to 1.84 | 46.52 to 46.94 |
| blob | 2 / 3 | 2.63 to 2.65 | 3.20 to 3.22 | 21.80 to 22.09 |
| zip | 3 / 3 | 9.01 to 9.04 | 8.87 to 8.89 | -1.70 to -1.56 |
| diff | 2 / 5 | 3.30 to 3.31 | 6.67 to 6.70 | 101.87 to 102.73 |
| edit | 11 / 13 | 8.23 to 8.28 | 9.42 to 9.46 | 14.19 to 14.38 |
| ff | 4 / 14 | 3.60 to 3.62 | 9.64 to 9.69 | 167.14 to 167.94 |
| merge | 8 / 15 | 6.59 to 6.65 | 10.69 to 10.80 | 62.16 to 62.68 |

All 8,800 timed invocations completed. The [driver](../../packages/rattle-git/bench/compare.py)
uses fresh consumer processes. Git execs come from separate traced calls.
This first run checked read sizes or row counts and independent write tree
and parent results. A matching length alone cannot establish equal content.

The package opens and checks the bare repository on every invocation here.
A consumer that already holds an open Repository can reuse it for reads
under the documented trust and lifetime conditions. The paged cases
drain the result and compare it with a single Forge listing. The package
also verifies both diff endpoints as commits and produces a structured
change summary in addition to the patch. Merge and edit have additional
preconditions. These differences in work limit comparisons. Preserve the
checks when evaluating process reuse. The small ZIP difference alone
does not establish an advantage on large archives. No network, server or
application throughput is measured.
