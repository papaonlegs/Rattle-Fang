# Fang resilience policies (experimental)

An independent, opt-in Rattle package for incoming transfer limits and application-owned outbound calls. Its only library dependency is the Rattle standard library. The application owns the transport, scheduling and mapping of overload to an HTTP response. Nothing is enabled in the ordinary framework.

## Incoming transfers

Construct a `PermitPool` once for a budget and clone its handle into the participating routes. Keep unrelated work on separate pools. This [placement decision](ADMISSION.md) compares six consumers.

```rust
use fang_resilience::PermitPool;

let git = PermitPool::new(1).unwrap();
let archive = git.clone();
let files = PermitPool::new(1).unwrap();
let rpc = git.try_acquire().unwrap();
assert!(archive.try_acquire().is_none());
let upload = files.try_acquire().unwrap();
drop(rpc);
assert_eq!(archive.active(), 0);
assert_eq!(files.active(), 1);
drop(upload);
```

`new` accepts capacities from 1 through `u32::MAX`. Each pool owns one reference-counted atomic counter and an immutable limit. `active()` is a snapshot, unsuitable for a check followed by a reservation. Call `try_acquire()` directly. A full observation returns `None` immediately. An atomic update lost to another thread is retried. There is no queue, sleep, fairness or bounded-step guarantee. A service can map refusal to 503 for shared capacity or 429 for a caller-specific limit.

Move the non-cloneable `OwnedPermit` with its protected resources. It is `Send + 'static` and survives the issuing handles. Reserve once before setup. On successful handoff the response or cleanup owner takes that same permit. On refusal clean up any returned resources before dropping the permit. A deadline, cancellation signal or closed client socket does not release it. Arrange for child reaping, descriptor closure and any deferred work to finish before destruction. Forgetting the permit leaks capacity. A lease timer cannot safely reclaim it.

The [independent process consumer](transfer/README.md) demonstrates this lifetime on loopback. The [inbound benchmark](example/ADMISSION.md) covers successful and refused work separately. The pool makes no outbound retry, circuit or health decisions. The outbound attempt below borrows its operation and must remain within that lifetime.

## Build and use

Use the repository's pinned Rattle revision and Bazel 9.3.1 on an approved Linux runner. The [package workflow](../../.github/workflows/fang-resilience.yml) builds the independent package, proof-enabled tests, and a separate consumer workspace. The consumer uses an independent loopback peer written with Python's standard library.

```rust
use fang_resilience::{Config, PolicySet, Safety, Health, Replay, Decision};

let policies = PolicySet::new(&[Config::bulkhead(8)]).unwrap();
let endpoint = policies.endpoint(0).unwrap();
let mut operation = endpoint.operation(1000, Safety::NeverReplay).unwrap();
let permit = operation.try_start().unwrap();
// Recompute permit.remaining() for each caller-owned blocking transport step.
// Perform the actual call; retain permit until the local physical attempt ends.
let decision = permit.finish(Health::Success, Replay::Permanent, 0);
assert_eq!(decision, Decision::Finished);
```

The example illustrates lifetime and classification, not a network call. The [independent consumer](example/main.rt) drives actual TCP calls. The caller constructs one fixed table of 1–64 endpoint configurations and associates its own stable endpoint identities with indices; there is no request-keyed dynamic map or endpoint eviction. A different endpoint index has a separate circuit, bulkhead, retry budget and counters. Multiple tables are independent, so the caller is responsible for a process-wide bound on table instances.

## Circuit and admission

`Config::bulkhead(capacity)` is the minimum configuration: no circuit and no retries. Capacity is 1–1,024 concurrent physical local attempts for that endpoint. Admission returns immediately: no queue, no hidden blocking sleep, no thread or socket allocation. The state mutex is held only over bounded bookkeeping and monotonic clock reads, never over the caller's I/O. Lock contention still exists; admission is not a wait-free synchronization primitive.

Optionally supply a `CircuitConfig` with a failure threshold, open duration and half-open probe-window duration (1–3,600,000 ms); probe concurrency and recovery success target (1–1,024, concurrency no larger than endpoint capacity or target). These are consecutive **classified failures**, not a latency percentile or time-window failure rate. Completion-order success clears the closed-state failure streak; neutral results neither clear nor increment it. Threshold opens the circuit. After cooldown, the next capacity/budget-eligible admission starts a bounded half-open window. No more than the recovery target's outstanding successful-or-in-flight probe slots can be admitted, and the concurrency and bulkhead caps still apply. The configured number of successful probes closes the circuit; a classified failure or elapsed probe window reopens it. Neutral/drop releases a probe slot without counting success. Timers advance on actual state operations, not in a background task; snapshots are passive and may retain the last observed phase.

Generation changes separate closed/open/half-open epochs. A prior epoch's late completion releases its physical slot but cannot change current circuit health. A new half-open phase cannot manufacture capacity by forgetting old in-flight attempts. A clock failure, backward observation or epoch/deadline overflow fails closed, without wraparound or automatic recovery; discard the affected endpoint table and construct a new one only after the caller has resolved the failure and outstanding work. No forced cancellation of running work occurs.

An `Operation` has one monotonic local deadline (1–3,600,000 ms), including admission, backoff and attempts after the first clock sample. That sample is taken after the initial state mutex is acquired, so contention while creating the operation is outside its deadline. `try_start` yields one noncopyable permit borrowing that operation mutably. Its `remaining()` reports the budget for configuring caller-owned transport deadlines. Recompute it before each blocking I/O step, cap that step's timeout, and recheck after progress; OS scheduling and timeout granularity can still delay return. An expired deadline never automatically releases a physical permit. Retain the permit until the local attempt actually terminates or the caller has discarded its local resources; do not drop merely because a different thread reported timeout while physical local I/O continues. The permit is consumed by `finish` or returned exactly once by drop; an abandoned operation becomes terminal and counts neutral. Intentionally forgetting the guard instead of running its destructor retains the physical slot and prevents another attempt on that operation; no automatic reclamation is claimed. Remote work may continue after a socket timeout, disconnect or local cancellation. There is no remote cancellation claim, exactly-once effect, or interruption of an already running callback.

## Explicit retries

Supply a `RetryConfig` to opt in: at most 2–8 physical attempts per operation, 1–1,024 endpoint retry tokens, one token refilled per 1–3,600,000 ms, and a positive capped backoff range no larger than 60,000 ms. The disabled default allows one attempt with no retry tokens. The first attempt is not charged to retry tokens; each actual retry admission charges one token atomically under the same lock as bulkhead and circuit admission. Rejected starts do not consume a token. The bucket is initially full, retains fractional refill time and never exceeds its capacity. This is a local token-bucket budget, not a fleet-wide rate limit.

Retry requires both a classified failure and caller-declared safe operation semantics:

| Operation safety | Failure known before sending / definitive retryable reply | Ambiguous transport result |
| --- | --- | --- |
| `NeverReplay` (explicit no replay) | Never | Never |
| `ReadOnlyIdempotent` (duplicate read explicitly safe) | May retry | May retry |
| `IdempotentNonAmbiguousOnly` | May retry | Never |

Permanent failure, success and neutral completion do not retry. A caller must classify a definitive retryable reply only when its operation contract permits replay; transport timeout/reset after possibly sending a write is ambiguous even if the caller thinks the write is idempotent. Never classify such a write as pre-send/definitive. The package cannot infer method semantics, server deduplication or whether a request was processed remotely.

`finish` can return a bounded `RetryAfter` suggestion using capped exponential equal jitter, in the upper half of the backoff interval (rounded up). The caller supplies entropy, not a cryptographic RNG; deterministic entropy produces deterministic suggestions. The operation remembers the actual earliest retry time and refuses an early start. It never schedules a sleep or starts a new call. A suggestion consumes no retry token yet and can still be denied by circuit, capacity, budget, or expired deadline when the caller tries it. No retry may start at/after the deadline, and a delay that leaves no time for an attempt terminates the operation. Clock failures are explicit. Do not retry failed admission in a busy loop; propagate overload/backpressure or use the application's scheduler.

The caller supplies circuit-health classification separately from replay status. Use `Health::Failure` for downstream conditions chosen by the application (including actual transport failures or local timeout), `Health::Success` for a healthy completed operation, and `Health::Neutral` where no health sample should be recorded. No status/code/exception automatically classifies a downstream service. A result observed after the operation's deadline cannot lead to another attempt; the explicit observed health classification still informs the circuit if that generation is current.

## Metrics, verification and limits

A passive `snapshot()` returns current observed circuit state, physical in-flight count, observed retry tokens and bounded saturating endpoint counters. It retains no request paths, endpoint names, payloads, exception strings or user labels, and invokes no application callbacks under the mutex. Applications may export these counters separately. The counters are not an atomic global snapshot across multiple endpoint indices.

`PolicySet::visit_metrics` copies one snapshot per endpoint, releases the
mutex and calls the exporter in ascending index order. The visitor runs
synchronously on the calling thread. Keep export work bounded. For example,
sum the current number of physical attempts across at most 64 endpoints.

```rust
let mut active = 0u64;
policies.visit_metrics(|_, sample| {
    active += sample.in_flight as u64;
});
```

The [timer, replay and retry-time contracts](src/math.rt) distinguish an
expired probe window from an expired cooldown, specify every combination
of operation safety, observed health and replay classification, and admit
a retry start only strictly before the deadline. The [loopback example](example/main.rt)
holds a real connection across an outage and starts recovery on another
thread. A delayed success from the previous generation releases its slot.
The next caller must still be refused until the single live probe finishes.
The independent [peer](tests/peer.py) expects exactly nine requests,
including one ambiguous write. The metrics visitor checks the same total
and zero outstanding permits.

Production code calls small total Rattle scalar transitions for capacity reservation/release, capped addition, probe quota, nonnegative remaining time and checked absolute deadline arithmetic. Two further contracts cover the actual guard that excludes stale tickets from circuit-state changes and the threshold decision used for opening and recovery. They specify those decisions, not the entire mutable state machine. The pure state machine's deterministic fixtures cover threshold/reset, stale completion, half-open probes and expiry, token refill/bounds, clock failure and replay/jitter rules. The separately linked consumer and real loopback peer check actual downstream EOF, timeout, circuit state/recovery, exact wire request counts, bounded replay and a coordinated concurrent bulkhead. Proof-enabled builds and the demonstrated scalar contracts do not prove the entire state machine, mutex/OS behavior, remote execution, fairness, transport deadlines or a no-overhead claim for an enabled policy. There are no changes to Fang's default runtime path or mandatory dependencies. Exact hosted results must be reviewed before claiming verification.

## Measure healthy-call overhead

On the pinned GitHub Ubuntu runner, from `example`, use

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:policy_overhead
timeout 60s ./bazel-bin/policy_overhead > "$RUNNER_TEMP/policy-overhead.csv"
```

The [paired measurement](example/overhead.rt) runs one warmup then ten
alternating pairs in one optimized binary. Each arm performs 100,000
calls to the same non-inlined atomic increment on a single thread. Both arms check each returned counter value. The enabled arm wraps each increment
in a fresh five-second operation with bulkhead, circuit and successful
completion, without retries. The disabled arm bypasses policy calls.
Divide elapsed nanoseconds by operations for each row and retain the
individual pairs with the runner image and commit. Network, contention,
service latency and retry costs are outside this measurement.
The [Debian comparison](../../benchmarks/optional/resilience.md) reports paired elapsed time for this local operation.
