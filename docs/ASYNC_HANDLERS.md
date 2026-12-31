# Owned HTTP continuations (experimental)

The fixed concurrent server can park an opt-in HTTP response while an owned
one-shot Linux timer or TCP readiness source waits. The worker is released;
the connection stays in the server's bounded slot pool. On readiness, a worker
executes the continuation at most once and writes its bounded response. The
ordinary synchronous handler interface stays unchanged.

```rust
app.get(b"/delay", |_, _| {
    Response::defer_after(Duration::from_millis(20), || Ok(b"done".to_vec()))
})?;
```

The continuation owns everything it needs and returns only a body; set headers
on the response draft in the initial handler. The middleware and response
policies run before suspension, not again when the body arrives. The optional
[isolated profiler](../tools/fang-prof/README.md#deferred-lifecycle-and-logical-suffix-sizes) separates the initial `handler`, userspace parked wait, actual `deferred_callback`, and wider `resume` elapsed scopes. A wait ending at resume entry does not guarantee callback execution; a terminal wait ends at disposal. Logical buffered suffix copy/restore sizes are not allocator accounting; process totals include all these phases. Errors during
continuation execution use the fixed application-error response. The deferred
body is subject to the configured response-body limit.

`Response::defer_readable` takes ownership of an already-open TCP stream;
the continuation receives it in nonblocking mode and must handle readiness,
EOF, WouldBlock and errors without blocking. This is not an asynchronous
connect, write, general Future executor or database driver. Captured state
is owned by the closure; applications remain responsible for bounding it.
Nonblocking mode affects other handles to the same socket description; a caller
should not use those handles concurrently. Socket wait registrations are explicitly
removed before ownership leaves the pool, including cancellation.
The server retains only the bounded unread receive-buffer suffix, response
metadata, one wait descriptor and the continuation. A pending wait takes one
place of an allowance that it shares with WebSocket sessions; without a free
place the client gets a 503. The serial and adaptive servers do not support
this experimental API.

The allowance depends on the listener:

| Listener | Places | Shared by |
| --- | --- | --- |
| `run_concurrent` | `queue_capacity` | deferred responses, WebSocket sessions |
| `run_concurrent_with_completion` | `extra_count`, at most `queue_capacity` | deferred responses, WebSocket sessions, [completions](#owned-result-completion) |

With `queue_capacity` 2 and `extra_count` 1, one held completion therefore
refuses the next deferred response, even while a connection slot is free. A
deferred response returns its place before its callback runs, a session when it
ends, and a completion when its last owner is dropped. The places do not limit
running callbacks. [Descriptor limits](DESIGN.md#descriptor-limits) lists the
descriptors that these waits need.

Waits must be nonzero and at most 60 seconds. A timer has additional bounded
scheduling grace of at most the configured read timeout and 60 seconds. Socket
waits expire at their supplied deadline. Stop, timeout and HUP/error on the client connection cancel pending continuations by dropping their owned state. HUP/error on the owned readable TCP source resumes its continuation; the callback handles EOF or error without blocking. An orderly peer
half-close is not treated as cancellation; a peer FIN alone can be ambiguous,
so a disconnected peer may retain a slot until readiness or deadline.
A continuation already running is not preempted. `ServerConfig::handler_timeout` and
`Request::interruption()` apply to the initial synchronous dispatch only; the
resumed continuation does not receive the request, so it gets no deadline or
interruption report and must bound its own work. Generation-tagged one-shot
reports prevent stale wakeups from claiming a later parked connection.

## Choose how a handler waits

A synchronous handler that blocks holds its worker until it returns. To estimate
how many workers wait at once, multiply the requests per second by the wait in
seconds: 10,000 requests per second that each wait 1 ms keep about 10 workers
busy. While the result stays well below `ConcurrentConfig::workers`, a blocking
handler is fine. If it comes close to that number, choose one of these:

- **Defer the reply** when the handler waits for a delay or for an owned TCP
  stream to become readable. The wait holds no worker and needs little memory,
  so it suits long waits and many clients. Pending waits share the
  `queue_capacity` allowance, and the server answers 503 beyond it. Each timer
  wait creates its own kernel timer, and for short waits this method costs the
  most CPU per request.
- **Raise the number of workers** when the wait is inside a blocking call, such
  as a database query, or when waits are short and CPU matters more than memory.
  Each worker is a native thread, and peak memory grows with their number.

In the [VM comparison at `88e46a5`](benchmarks.md#handlers-that-wait-1-ms),
256 clients waited 1 ms per request. With 64 blocking workers, Fang served
27% fewer requests per second than Axum. With 256 workers or deferred replies,
the throughput intervals against Axum included zero. The 256 workers used
12.9 MiB and 33 µs of server CPU per request. Deferred replies used
4.9 MiB and 46 µs.

The [hosted evaluation](#hosted-evaluation-results) used a 20 ms wait
and 1,024 clients. Deferred replies used less memory and slightly less
CPU than 1,024 blocking workers in that workload.
[Issue #299](https://github.com/hvckfy/Rattle-Fang/issues/299) tracks the CPU
cost of deferred replies.

## Pinned toolchain inventory

Rattle revision [3237c1496bb7566637d2bacf51c67d8c984d4e56](https://github.com/anthropics/rattle/tree/3237c1496bb7566637d2bacf51c67d8c984d4e56)
defines [Future::poll](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/future.rt),
[Context and Waker](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/task.rt),
and [Arc Wake](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/task.rt).
The finish contract on a poll is not a guarantee of eventual readiness.
The pinned [Linux wrappers](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt)
expose epoll and timerfd operations. This prototype uses those owned
descriptors and the existing shared readiness set, not a no-op waker polling
loop, sleeping handler or unbounded additional worker pool. No ready-made
general reactor/executor was established by this inventory.

## Hosted comparison

The waiting-async matrix includes the existing blocking Fang worker counts,
Gin and Axum, and one 64-worker Fang deferred arm. All arms use the same
request counts at delays of 1, 20 and 100 ms and 64, 256 and 1024 clients.
At 20 ms and 1024 clients, a separate mixed cell alternates immediate plaintext
and delayed JSON on every connection, starting in opposite phases on alternate
clients. The retained per-class P99 separates ordinary traffic from deliberate
waits. These are closed-loop loopback workloads; reported elapsed delay and
latency include scheduler, client, and response-processing costs. The actual
hosted artifact, rather than the specified delay, determines the results.

## Hosted evaluation results

[Run 51148501469](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148501469),
[raw artifact 17588541494](https://github.com/hvckfy/Rattle-Fang/actions/runs/51148501469/artifacts/17588541494),
head `e2f57015669a43b3e16614254d83cc7bce64b974`, pinned compiler, proof-enabled O3.
Runner Ubuntu 24.04, AMD EPYC 7763, four shared CPUs (server and driver compete
for CPU), Go 1.26.12/Gin 1.12.0, Axum 0.8.9/Tokio 1.54.2. All 300 samples
passed; 4,915,200 validated measurement requests, zero errors and unattempted
requests. Cells below show medians from five repetitions. Each tuple is
**req/s / P99 ms / P99.9 ms / server CPU µs per request / peak process RSS MiB**.
The artifact includes all blocking-worker arms (64, 256, 1024), client CPU,
context switches, wall time and raw requests.

| Delay ms | Clients | Payload | Fang deferred (64) | Gin | Axum |
| ---: | ---: | --- | --- | --- | --- |
| 1 | 64 | json | 45,011 / 2.76 / 5.11 / 39.1 / 5.1 | 30,926 / 3.79 / 4.80 / 42.7 / 16.6 | 22,954 / 4.00 / 6.69 / 25.6 / 5.6 |
| 1 | 256 | json | 56,803 / 11.97 / 17.62 / 36.6 / 5.3 | 55,132 / 12.33 / 16.31 / 37.8 / 24.2 | 60,102 / 10.34 / 18.67 / 22.0 / 10.4 |
| 1 | 1024 | json | 54,437 / 58.41 / 86.67 / 37.2 / 5.3 | 54,188 / 72.01 / 93.83 / 39.7 / 51.2 | 71,287 / 52.73 / 64.43 / 22.0 / 25.0 |
| 20 | 64 | json | 3,176 / 20.57 / 21.61 / 54.3 / 4.8 | 3,063 / 22.27 / 23.35 / 56.8 / 16.8 | 2,987 / 22.59 / 23.67 / 39.1 / 5.3 |
| 20 | 256 | json | 12,394 / 26.34 / 32.86 / 48.2 / 5.2 | 12,004 / 25.88 / 34.99 / 48.2 / 24.8 | 11,563 / 25.31 / 33.03 / 28.1 / 9.5 |
| 20 | 1024 | json | 40,500 / 51.56 / 63.48 / 38.5 / 6.5 | 35,606 / 58.46 / 70.11 / 44.6 / 58.7 | 37,672 / 60.44 / 71.74 / 24.4 / 24.3 |
| 100 | 64 | json | 638 / 101.68 / 102.98 / 57.4 / 5.0 | 634 / 102.48 / 103.66 / 61.0 / 16.8 | 631 / 102.63 / 103.72 / 45.8 / 5.4 |
| 100 | 256 | json | 2,545 / 103.50 / 110.44 / 50.0 / 5.3 | 2,525 / 104.58 / 110.71 / 53.7 / 25.3 | 2,509 / 105.42 / 112.73 / 32.3 / 9.4 |
| 100 | 1024 | json | 9,761 / 135.23 / 143.01 / 45.2 / 6.4 | 9,657 / 139.92 / 156.31 / 48.2 / 56.8 | 9,665 / 135.58 / 144.79 / 26.9 / 25.0 |
| 20 | 1024 | mixed | 56,467 / 50.88 / 62.60 / 27.5 / 5.9 | 46,651 / 62.49 / 80.47 / 40.3 / 56.7 | 58,415 / 57.96 / 67.85 / 22.0 / 23.2 |

At 1024 clients with 20 ms wait, blocking Fang (1024 workers) used 49.1 MiB,
38,641 req/s, P99 55.28 ms and 40.3 µs CPU/req; deferred Fang used 6.5 MiB,
40,500 req/s, P99 51.56 ms and 38.5 µs CPU/req. Fang deferred reduced process
RSS by about 87% versus blocking Fang and 73% versus Axum, while improving
throughput and P99 over both in this cell. At 100 ms/1024, throughput and tail
were close with Axum, but Fang still used about 74% less process RSS.
At 1 ms/1024, deferred Fang lost throughput and tails to Axum and to the
best blocking Fang arm; Axum used less server CPU per request in every
measured cell. A timerfd per request is not free, and RSS does not count
kernel descriptor or socket storage. Client and server CPU are shared;
closed-loop results should not be read as isolated server capacity.

In the 20 ms/1024 mixed cell, fast plaintext P99 was 39.59 ms for deferred
Fang, 46.15 for Gin and 46.86 for Axum. Delayed JSON P99 was 55.84, 66.93
and 64.31 ms respectively. This is an opt-in resource/latency trade-off, not
a universal speed or CPU win. The comparison measures this exact revision,
not subsequent source revisions or arbitrary database/future workloads.

## Final ordinary HTTP regression

The final synchronized merged implementation `61ab3eefdb29440b0cf43b5f8881880663234225` is compared with base `1e34c56cc68cf96c482f8d3a55b8c2d5c244d103` in [run 51157463293](https://github.com/hvckfy/Rattle-Fang/actions/runs/51157463293), with [raw artifact](https://github.com/hvckfy/Rattle-Fang/actions/runs/51157463293/artifacts/17591435705). All 384 matched samples and 25,165,824 measured requests passed with zero errors or unattempted requests. Geometric means of the 16 paired cell medians changed throughput −0.322%, P99 +0.339%, CPU/request +0.233% and RSS +0.837% (approximately 32 KiB). Cell medians varied. This matched runner did not establish a material ordinary default-path slowdown. The earlier 300-sample waiting/mixed result remains scoped to its exact recorded revision, not this later regression run. The ordinary synchronous API and defaults are unchanged.


## Owned result completion

The separate [#508](https://github.com/hvckfy/Rattle-Fang/issues/508) source
candidate adds an explicitly configured fixed-concurrent HTTP/1 listener, not
another kind of synchronous deferred callback. Fresh hosted verification of
this exact source, proofs, native wire/ownership cases and matched performance
is required before release. It does not activate on ordinary fixed, adaptive,
serial, HTTP/2 or synchronous HTTPS serving. The optional
[HTTPS readiness owner](../packages/fang-https-openssl/README.md#readiness-and-completion)
uses the same issuer, receiver, route policy and final serializer. Its completion
count cannot exceed the listener connection capacity. An application can
reserve room for short requests by choosing a smaller count. The old
timer/readable continuation API is unchanged.

Register a buffered-request route with
`RouterBuilder::add_pattern_with_completion(method, pattern, body_cap, handler, layers)`.
The actual compiled winning route executes its global and route pre middleware
first. An early response is ordinary and never receives a completion producer.
When no early response exists, any entered contextual post callback rejects
this profile before admission. The framework does not run posts on a pretend
response or re-run request authorization at resume.

Use `Server::run_concurrent_with_completion(router, stop, limits, completion)`
with the existing `ConcurrentConfig` and an explicit `CompletionConfig`.
`extra_count` is 1–1,024 and cannot exceed the queue capacity. It is the one
shared count for legacy suspended, upgraded and completion owners;
`initialized_bytes` bounds the sum of completion reservations. A route body
ceiling B (0–64 MiB, also within the actual listener response limit) charges
2×B + 16,512 logical initialized bytes before copying protected response
fields or allocating a wake source. The reservation accounts for response
body, combined metadata and eventual serialized wire; it is not a bound on
allocator capacity, RSS, kernel buffers, borrowed request bytes or independently
retained application allocations. Refusal issues no external producer.

The listener returns `InvalidInput` before any worker starts if a completion
route could never be admitted: B is above `response_body_limit`, or its charge is
above `initialized_bytes`. A ceiling of 3 bytes needs a response limit of at
least 3 and 16,518 initialized bytes. Without this check such a route would
answer every request with a 503 that no retry can resolve. A 503 for a place or
bytes that another owner holds is temporary. Other listeners do not check the
routes, because they never admit a completion.

The selected handler receives a borrowed request, request-local values and one
owned `CompletionSender`. It must do only short admission/handoff work and
return; the application must own a separately bounded coordinator. Copy only
explicitly necessary inputs under that coordinator's admission policy. No
request object, raw descriptor, credentials, database session, or callback
is retained by the framework producer. A database lease must be released
before a coordinator invokes or waits for a password KDF; reacquire a scoped
lease only for the later transactional work. The core itself never invokes
a database or cryptographic provider.

A coordinator chooses a named status once with `set_status(Status)`. It can
instead call `see_other(b"/projects")` for a 303 with a validated local
destination. Both choices reject a second status. After either choice,
`set_cookie(name, value)` uses the ordinary cookie grammar, a root path,
Secure, HttpOnly and SameSite=Lax. Check each result before publishing.
The application supplies the value and controls the redirect. Secure cookies
require HTTPS on the browser side, including behind a terminating proxy.
`append(&[u8])` checks the already charged body limit before copying, and 204,
205 and 304 reject nonempty bodies.

For a finished `Vec<u8>`, call `set_body_owned(bytes)` after status selection
while the draft body is empty. The sender checks cancellation, status,
length and **capacity** against the admitted body cap, including for HEAD.
Refusal returns `false`, consumes the input and preserves the draft. Success
moves the allocation into the draft. Check `publish()` separately because
cancellation can still win. The HTTP serializer can still copy bytes into
its wire buffer. Use `append` for borrowed or over-reserved input.

`add_header` accepts the ordinary ASCII
field grammar but rejects case-fold duplicates, framing/helper fields,
Access-Control and Sec-WebSocket prefixes, Vary, fixed policy fields,
standard cookies, Location and authorization/authentication/challenge fields
(including Authorization, Authentication-Info, Proxy-Authentication-Info,
WWW-Authenticate, Cookie, Set-Cookie and their standardized variants).
Application body and custom-field confidentiality remain the application's
responsibility; generic custom fields are not an authentication guarantee.
Use `content_type` for the media type. A final 401 gets the route's selected
challenge. The `retry_after` helper only
accepts typed 0–86,400 seconds on 429/503. Combined app and protected policy
metadata is at most 32 fields and 8,192 initialized bytes. The actual matched
CORS, nosniff, Referrer-Policy and request ID are captured during the admitted
dispatch, not supplied by the coordinator. App fields precede protected fields
in the real response. HEAD validates the body cap and uses the existing
serializer's no-content wire behavior.

`publish(self)` consumes the producer and returns whether its private result
was published, not whether a peer received it. There is only one matching
eventfd, one actual slot generation and one private issuer nonce. A ready
publication before epoll ADD stays observable. The worker takes only the
matching source; short mailbox contention rearms without draining or creating
another grant. The exact source is removed before ownership transfer/closure,
and an uncertain removal permanently retires the slot. The final status and
body travel through the ordinary bounded HTTP/1 serializer/write owner, with
no earlier 200, no external callback on a resumed network worker, no second
dispatch log and no reuse before the final response. The actual consumed
result retains the charge through the wire's disposal. The dispatch log uses
Deferred with no invented status, not a notification of final wire delivery.

The pending deadline starts at dispatch and is the earlier of read_timeout
and the configured handler_timeout, if present. Stop, expiration or an observed
terminal socket event invalidates delivery; a read-half close alone does not.
A producer can inspect `is_cancelled()`, but this is not interruption of a
running KDF/DB call and it cannot revoke an already consumed application
result. Dropping an unpublished producer invalidates delivery and wakes the
owner. A discarded connection can leave an external producer alive, so the
shared count and bytes remain charged until the last real owner disposes its
payload and notification resource. Short mutex operations can contend;
the wait never holds a network worker waiting for the producer. Sampling and
scheduler delays mean there is no hard real-time deadline or fairness promise.

The production ledger checks widened count, byte, nonwrapping nonce and
initialized append relations in Rattle. Those scalar proofs, the independent
actual-source graph, native wire/ownership tests and mutation controls do not
prove all mutex interleavings, destructor/unwind execution, epoll delivery,
physical allocation, external coordinator safety, authentication or an entire
application. Ordinary matched HTTP and separate configured completion
performance must be evaluated independently. The maintainer accepted the
known resource tradeoff for integration of this narrow opt-in slice, not a
claim that it is performance-neutral. [#553](https://github.com/hvckfy/Rattle-Fang/issues/553)
must be addressed before v1.0.0.

Historical configured-path evidence: [run 51879508036](https://github.com/hvckfy/Rattle-Fang/actions/runs/51879508036)
compared base `fc496a7f` and candidate `a0f1d3e3` on a controlled
mixed-completion research workload. The independent raw replay covered
128 samples and 2,097,152 requests without errors. The following are
paired A/B changes from that run, not measurements on this repin:

| Configured workload | CPU/request change (95% interval) | Peak RSS change (95% interval) |
| --- | ---: | ---: |
| 20 ms mixed, 1,000 RPS | +5.40% [+1.10%, +9.88%] | +3.54% [+2.66%, +4.44%] |
| 20 ms mixed, 4,000 RPS | +1.86% [-1.80%, +5.65%] | +9.66% [+8.27%, +11.06%] |
| Fast-only configured listener | -0.23% [-2.87%, +2.48%] | +8.75% [+1.37%, +16.67%] (wide A/A) |

The mixed-zero cell failed its predeclared late-send validity gate; its
ordinary JSON bypass versus immediate owned publication is not an
equivalent completion-path comparison. All samples are retained under
#553. These results do not measure Axum, establish a universal scheduler
ranking or justify relaxing a performance gate. Separately, the ordinary
disabled-path historical comparison [run 51821707142](https://github.com/hvckfy/Rattle-Fang/actions/runs/51821707142)
reported peak RSS 3.824219 to 4.121094 MiB (+0.296875 MiB) while its
predeclared aggregate 1% RPS/CPU gates passed. Most of that
cost is removed: two later comparisons with the revision before this feature
measured +1.33% and +1.34%, about 50 KiB
([#536](https://github.com/hvckfy/Rattle-Fang/issues/536)). Fresh exact current-base ordinary proof-enabled paired performance
checks remain required before integration. Ordinary serving semantics
remain unchanged, not necessarily its resource footprint.

### Route-owned application fields

`add_pattern_with_completion` defaults to Bearer. Select
`CompletionChallenge::Token` with `add_pattern_with_completion_challenge`
or supply the challenge and a slice of name/value pairs with
`add_pattern_with_completion_policy`. Registration copies bounded printable
fields and refuses duplicates and reserved fields. The route selected by
the compiled matcher owns these values. They apply to its admitted result,
early middleware reply and dispatch error. For an early 401 the router checks
the response after the last post-handler. It adds a missing challenge, keeps
one matching scheme (case insensitive), and rejects any other value with an
internal error. CORS preflight still precedes route selection. Request parsing
failures and unrelated routes receive no such fields.

The [independent consumer](../tests/consumer/completion_example.rt) checks
Atuin-Version and X-Clacks-Overhead on the wire and tries to override them.
The [composed listener fixture](../packages/fang-https-openssl/tests/https_integration.py)
checks delayed browser redirects, heartbeat progress and binary admission.
The [stock CLI fixture](../tests/completion-atuin/README.md) exercises the
version and challenge fields with an unmodified Atuin 18.29.0 client.
These cover HTTP behavior. Database leases, authentication and the complete
Atuin client protocol remain the application's responsibility.

The native pool controls use real epoll ADD and MOD failures, a real TCP reset after an unread response, a read-half close that still receives its answer, and stop before a blocked, parked-Ready or already-claimed publication can reach the wire. They check retained producer charge and source removal separately from socket-slot release. Exact hosted execution of these new controls is pending.

The independent [public API consumer fixture](../tests/consumer/completion_example.rt) exercises the actual opt-in listener, a result published before source registration and the exact final status/field/body wire, with the original no-fallback consumer test profile.
