# Refresh approved endpoints with a bounded lifetime

## Unreleased changes

[Issue #388](https://github.com/hvckfy/Rattle-Fang/issues/388) adds a separate `@fang_discovery//ttl:fang_discovery_ttl` target. It reuses the [static endpoint policy](../README.md) for numerical address validation, uniqueness, health and round robin. It adds no network, clock or resolver dependency to the selector. The source and fixtures await hosted verification.

## Configure one cache per service

Provide an operator-approved set of 1–64 unique endpoints for one verified service identity. Only exact identifier, address family, address bytes and port matches may enter a refresh. The service identity, approved origin, TLS verification, destination authorization and resolver trust belong to the application. Keep these bindings separate per service. Never construct the approved set from request data or the same untrusted answer you want to filter. To revoke approval, retire the cache, outstanding lookups, health reports and associated connections together.

```rattle
use fang_discovery::{Endpoint, Health, IpAddress};
use fang_discovery_ttl::{Cache, Record};

let endpoint = Endpoint::new(7, IpAddress::V4([192, 0, 2, 1]), 443).unwrap();
let mut cache = Cache::new(&[endpoint], 0).unwrap();
let refresh = cache.begin(100).unwrap();
let answer = [Record { endpoint, ttl_ms: 10_000 }];
let generation = cache.publish(refresh, 125, &answer).unwrap();
assert!(cache.set_health(generation, 7, Health::Ready));
assert_eq!(cache.select(130).unwrap().unwrap().endpoint.identifier(), 7);
assert!(cache.select(10_100).unwrap().is_none());
```

All times use a single caller-supplied monotonic millisecond clock. Use the time the owner processes a result. A clock rollback refuses the operation. Successful publication starts a new generation and resets readiness to Unknown. Deliver each health observation and refresh result only to the same cache that issued its generation or ticket. Numbers are local and can coincide across independent owners. An old generation cannot update a replacement with the same endpoint ID.

## Refresh and selection

1. Start a bounded asynchronous lookup with a ticket from `begin(now_ms)`. Resolve outside the selector and outside any application lock. A newer ticket supersedes earlier tickets. The application caps concurrent work, cancels superseded queries and chooses polling, backoff and refresh scheduling. Use `expires_ms()` to schedule a lookup before expiry.
2. Publish the entire trusted numerical answer together. Ready membership rotates in answer order. Insertion checks duplicates and exact approvals before replacing the old set. A successful empty answer withdraws all endpoints. Invalid, duplicate, excessive or late records leave the existing set intact and disable any previous stale allowance. Each current ticket is consumed once. A superseded response leaves the current ticket alone.
3. For an actual lookup failure call `failed(ticket, now_ms)`. Stale selection requires both an explicit failure and nonzero configured grace. Repeated failures never extend the cutoff. Never report a policy rejection as a transient transport failure.
4. Only Ready endpoints are eligible. `select` returns the endpoint, generation and freshness, or `None` if no eligible endpoint exists. A pass visits at most 64 members. `freshness` describes membership independently of health. The returned copy provides no continuing lease or replay permission. Recheck destination policy when opening a connection.

| Limit | Behavior |
| --- | --- |
| Approved and current records | At most 64 each, one pending ticket per owner |
| Record TTL | 1–86,400,000 ms, shortest TTL governs the complete set |
| Refresh completion | Strictly before 60,000 ms and before TTL expiry, both from lookup start |
| Stale grace | 0–300,000 ms after expiry, exclusive cutoff, zero disables stale use |
| Time and generations | Checked unsigned 64-bit arithmetic, refuse overflow |

Publication conservatively charges lookup time against every TTL. Never inflate a zero TTL or cache an answer beyond its trusted remaining lifetime. Stale use can keep a previously approved destination available during a resolver outage. Disable it for services requiring immediate expiry. Storage and validation are bounded by membership. Publication can allocate a replacement set, while selection does no allocation or network operation.

## Hosted Linux fixtures

The [time contracts](src/time.rt) cover checked deadline arithmetic and the stale predicate. They do not prove external time, origin trust, health, lookup liveness or end-to-end network behavior. The [native scenarios](src/tests.rt) exercise fresh and stale boundaries, rollback, overflow, admission, supersession, empty withdrawal and old health observations. Use `//ttl:ttl_test` in the package root.

The [separate consumer](consumer/MODULE.bazel) links the existing HTTP and resilience packages only in the example. With the pinned Rattle revision and Bazel 9.3.1 its target is `//:ttl_consumer`. The [hosted service fixture](consumer/service.py) takes the built executable path. It binds an ephemeral loopback socket and models two operations. The second write reaches the service but loses its reply. The client uses `Safety::NeverReplay`, marks the endpoint unavailable and leaves no further attempt. The service counts the actual writes. The example uses synthetic time and plaintext loopback traffic, with no external DNS or probe.

DNS A/AAAA/SRV handling, automated scheduling, authenticated service discovery, weighted selection, production transport and performance evidence remain open. No build, proof verdict, runtime or interoperability result is claimed here.
