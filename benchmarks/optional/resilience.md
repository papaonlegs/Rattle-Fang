# Healthy call overhead

The [benchmark](../../packages/fang-resilience/example/overhead.rt) at
`324f949` ran on the [Debian VM](git-debian.md) with the Rattle revision
in the [inventory](runs.csv). The counter is a static relaxed atomic.
Each non-inlined increment returns its previous value, checked on every
iteration in both arms. One warmup per arm precedes [ten alternating
pairs](resilience.csv) of 100,000 calls each. A final snapshot checks
zero outstanding work and 1,100,000 successes including the warmup.

The direct call took a median 1.36 ns per increment. The configured
bulkhead and circuit breaker took 1,411.80 ns per successful operation
including permit acquisition, time checks and completion. Paired
differences ranged from 1,398.78 to 1,442.84 ns with a median of
1,410.43 ns per call. These are batch wall times divided by call counts.
The samples give no per-call tail or allocation estimate. A single thread
exercises the healthy path without network activity, overload or retries.
The [policy tests](../../packages/fang-resilience/README.md) cover failure
behavior separately.
