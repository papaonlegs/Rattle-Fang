# fang-discovery

The optional [weighted selector](weighted/README.md) adds smooth weighted round robin for stable, application-controlled groups.

The optional [TTL cache](ttl/README.md) adds explicit refresh, stale-on-failure limits and generation-scoped health to preapproved numerical destinations in a separate target.

An independent optional static endpoint selection policy for applications using the pinned Rattle toolchain. The static target covers only explicitly configured numerical endpoints; it does not add a resolver, HTTP client, network operation or automatic behavior to Fang. There is no dependency on the Fang server or resilience packages.

## Static configuration

Use a positive explicit capacity up to 64 entries. Each endpoint has a nonzero stable local identifier, nonzero 16-bit TCP/UDP port and an IPv4 or IPv6 address expressed as network-order bytes (there is no string, hostname, DNS, service name, URL or zone parser). Successful construction validates the supported representation, not a peer's identity or permission to connect.

```rust
#![dialect(Rust)]

use fang_discovery::{Endpoint, Health, IpAddress, StaticEndpoints};

fn main() {
    let mut endpoints = StaticEndpoints::new(4).unwrap();
    let first = Endpoint::new(1, IpAddress::V4([192, 0, 2, 1]), 443).unwrap();
    let second = Endpoint::new(2, IpAddress::V4([192, 0, 2, 2]), 443).unwrap();
    endpoints.insert(first).unwrap();
    endpoints.insert(second).unwrap();

    // Explicit caller observations, never a network probe by this package.
    endpoints.set_health(1, Health::Ready);
    endpoints.set_health(2, Health::Ready);
    assert_eq!(endpoints.select().unwrap().identifier(), 1);
    assert_eq!(endpoints.select().unwrap().identifier(), 2);
}
```

The example addresses are documentation placeholders, not actual services. In a real application, obtain endpoint identities and approved numerical destinations from operator-controlled configuration, and verify any real health observations independently.

The package refuses IPv4 addresses with first octet 0 or 224–255. IPv6 rejects unspecified and IPv4-compatible forms in `::/96` except the explicit loopback `::1`, IPv4-mapped forms in `::ffff:0:0/96`, multicast `ff00::/8`, and link-local `fe80::/10` since this representation has no zone identifier. These are narrow representation checks, not full IANA classification, route validation, network reachability or subnet-scoped broadcast policy. In particular, operator-approved private, loopback and other numerically supported addresses can be useful for internal services. Do not feed addresses, identities or health classifications from an untrusted request directly into this package. This is not an SSRF filter, URL allowlist, TLS verifier, DNS-rebinding defense or proof of effective egress policy. An actual outbound adapter must enforce intended destination, route/scope, verified hostname or other authenticated peer identity, TLS policy and redirect policy independently for every connection. It must not infer authorization from a valid static endpoint.

Membership is append-only for the lifetime of an instance. `insert` checks duplicate identifier before duplicate numerical address-and-port tuple, and both before capacity. Equality distinguishes IPv4 and IPv6 address families; it does not attempt to identify the same physical host through multiple interfaces. A refusal leaves membership, health and cursor unchanged. Build a new set explicitly to reconfigure membership; there is no replacement, eviction, unregister, generation inheritance or hidden snapshot refresh. Storage is bounded to the requested number of slots and reserved on construction; this is not a guarantee of exact allocator bytes or recoverable allocation failure.

## Health and deterministic selection

- Every new entry begins `Unknown`, so it is initially ineligible.
- `set_health(id, Health::Ready)` admits it to selection; `Unknown` and `Unavailable` both remain ineligible. An unknown identifier returns false and does not modify any other entry. `health(id)` returns the last classification, if present.
- The application owns the meaning, time and freshness of these observations. There is no automatic check, timeout, failure threshold, circuit, stale-data expiration or background task. Mark stale/unverified observations Unknown or Unavailable as appropriate. These classifications are not established network facts.
- `select` starts at the saved insertion-order cursor and visits at most the current membership size. The first Ready entry is returned and moves the saved cursor to the next physical index, wrapping at the end. Nonready entries are skipped; if none is Ready (including empty), the saved cursor is unchanged and the result is None. A stable nonempty Ready set cycles in insertion order. Appending an entry does not reset or move the existing cursor; the next selection follows the new membership from that same index.
- A selected `Endpoint` is a copy of static configuration. It is not a connection, live lease, capacity reservation, successful dial, permission or retry decision. The owner has exclusive mutable access to the set; no shared lock or concurrent selection/fairness guarantee is implied. Applications that need shared access must provide their own synchronization.

No automatic retries, backoff, failover attempt, request replay or performance policy is implied. A caller may use this selector before a new operation alongside the independently configured [fang-resilience](../fang-resilience/README.md) package. Its circuit health and replay classification still concern actual operation outcomes, not this selector's static entry status. Integration into [the outbound HTTP client (#288)](https://github.com/hvckfy/Rattle-Fang/issues/288) must establish endpoint binding and authenticated destination independently, preserve the outbound adapter's deadlines and never retry an ambiguous request just because a different endpoint is available.

## Limits and verification scope

This candidate directly uses six [pure production scalar contracts](src/policy.rt): exact positive bounded capacity, exact prospective count increment/refusal, exact cursor step/wrap/refusal, nonzero identity and port, IPv4 first-octet policy, and IPv6 combined compatible/mapped and header/scope policy over the supplied projections. The full fixed-address prefix scan, the storage/uniqueness/health orchestration and the complete round-robin loop are not claimed as whole-program formal proofs. They have targeted native and independent public-API fixtures; the latter compares 4,555 ordered synthetic rows against a separate integer/address and rotating-list oracle, including each IPv4 first octet, IPv6 prefix/scope boundaries, duplicate/capacity precedence and all two-phase readiness masks for one through four entries. No external traffic or actual service data is used.

The package is pinned to Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. Before calling it verified, require the [dedicated path-scoped GitHub-hosted Ubuntu workflow](../../.github/workflows/fang-discovery.yml) for proof/native/consumer gates (both production and test theorem owners, exact no-fallback and zero-axiom verdict/publication associations, eight generated native test names and direct plain IDs, 20 targeted semantic defect refusals and equivalent/restored positives). The independent consumer is a separate module; its executable and output must be associated with that exact proof-enabled build. These exact graph and materialization checks assume a trusted, isolated CI runner and pinned toolchain; they are not adversarial filesystem confinement.

DNS A/AAAA/SRV, resolver authentication, verified endpoint identity, rendezvous selection, dynamic registration, service-mesh integration and real interoperability fixtures are not part of this static slice. Kubernetes, Consul, cloud providers and any further FFI or dependencies require separate design and approval.

Use the [separate smooth weighted selector](weighted/README.md) for application-supplied weights.
The [Debian comparison](../../benchmarks/optional/discovery.md) times both selectors
with every endpoint ready. It excludes health updates, refresh and network I/O.
