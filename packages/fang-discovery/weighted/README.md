# Weighted numerical endpoint selection

[Issue #742](https://github.com/hvckfy/Rattle-Fang/issues/742) adds an optional smooth weighted round-robin selector in `@fang_discovery//weighted:fang_discovery_weighted`. Depend also on `@fang_discovery//:fang_discovery` for the static types. The original round-robin selector and TTL cache remain independent.

```rust
use fang_discovery::{Endpoint, Health, IpAddress};
use fang_discovery_weighted::WeightedEndpoints;

let a = Endpoint::new(1, IpAddress::V4([192, 0, 2, 1]), 443).unwrap();
let b = Endpoint::new(2, IpAddress::V4([192, 0, 2, 2]), 443).unwrap();
let mut group = WeightedEndpoints::new(&[(a, 2), (b, 1)]).unwrap();
assert!(group.select().is_none());
group.set_health(1, Health::Ready);
group.set_health(2, Health::Ready);
for id in [1, 2, 1] {
    assert_eq!(group.select().unwrap().identifier(), id);
}
```

Construction takes 1–64 approved numerical endpoints in stable caller order. Every weight must be 1–256. The static selector checks duplicate identifiers and sockets. Build a fresh group on removal, insertion or a weight change, then supply fresh observations. Never apply delayed reports from a previous group to its replacement. All members start Unknown.

Each decision adds every Ready member's weight to its score, selects the highest score with ties resolved in constructor order, and subtracts the total Ready weight from the winner. The sum returns to zero. Unknown and Unavailable entries cannot win. An empty Ready set returns `None`. Entering or leaving the Ready set resets all scores. Repeated reports, transitions between two ineligible states and unrecognized identifiers preserve progress. Frequent readiness changes can favor early or high-weight members. Choose a stable snapshot where long-run shares matter. This algorithm supplies neither per-key affinity nor a guarantee about work duration or concurrent load.

Construction checks duplicates in quadratic time across at most 64 entries. Storage is linear with no expanded weight table. Every choice scans the group once with no allocation. Equal weights follow caller order. The existing round robin can stop at the first ready entry. The scalar proof concerns accepted weights only. Distribution, churn and ordering have separate native tests.

The [static destination rules](../README.md) apply. The caller owns endpoint approval, identity, synchronization and classification freshness. There is no resolver, transport, probe, retry, deadline or circuit update here. Apply [resilience policy](../../fang-resilience/README.md) independently and preserve the [outbound client's](../../fang-http-client/README.md) authenticated destination and replay rules for each permitted request.

## Linux measurements

From the `fang-discovery` module, use the pinned toolchain.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" //weighted:weighted_test
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //weighted/bench:selection
./bazel-bin/weighted/bench/selection > selection.csv
```

The benchmark uses documentation addresses and all members Ready for every size 1–64. Weights repeat 1, 2, 3, 4. Each of four paired rounds alternates the order of the two timers and prints total nanoseconds for 32,768 decisions per method plus identifier sums. Divide each time by the reported count for nanoseconds per selection. Exclude construction and observation updates. Preserve each pair, compiler flags, runner and revision. The comparison covers application-side selection only.
