# Weighted selection cost

The [selector benchmark](../../packages/fang-discovery/weighted/README.md)
ran on the Debian 13 VM listed in the [inventory](runs.csv). The build
used the package's default Bazel target with proofs enabled. The timed
run used the same executable again after all other builds stopped.
The [256 pairs](discovery.csv) cover all group sizes from 1 to 64.
All endpoints were ready. Weights repeat 1, 2, 3 and 4.

Each cell shows median elapsed ns per selection across four rounds of
32,768 picks. The order alternated between rounds. Totals include reading
the selected identifier and adding it to a checksum.

| Members | Round robin | Smooth weighted |
| ---: | ---: | ---: |
| 1 | 3.32 | 4.63 |
| 4 | 2.73 | 6.13 |
| 8 | 2.79 | 11.10 |
| 16 | 2.83 | 18.11 |
| 32 | 2.77 | 45.35 |
| 64 | 2.93 | 82.07 |

The all-ready round-robin selector can stop at the next member. Weighted
selection visits each member to adjust scores. It costs about 79 ns more
per decision at 64 members in this fixture. Use the ordinary selector
for equal shares. These numbers exclude membership changes, health
updates, connection pooling and network I/O.
