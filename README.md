# Fang

[Documentation website](https://hvckfy.github.io/Rattle-Fang/) · [Source release v0.2.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.0) · [Roadmap](PLAN.md)

Fang is an experimental HTTP framework for [Rattle](https://github.com/anthropics/rattle), an experimental language with machine-checked contracts and proofs. Fang implements bounded HTTP/1 serving and application development helpers, with explicit resource limits and a proof-enabled hosted Linux build. Fang is not production-ready and its API is unstable; Rattle itself warns against production use. The [guarantee and evidence matrix](docs/GUARANTEES.md) separates machine-checked contracts, tested behavior and trusted assumptions; see also [status](docs/STATUS.md) and the [design reference](docs/DESIGN.md).

The descriptions below cover `master`. Download the `v0.2.0` source archive and SHA-256 manifest from the release page. [Release status](docs/STATUS.md#release-and-installation) distinguishes publication from independent reproduction. The [community registry example](docs/GETTING_STARTED.md#installation) uses `v0.1.0`. [Versions and compatibility](docs/VERSIONING.md) defines what a version promises, and the [changelog](CHANGELOG.md) lists what changed in each version and what is unreleased.

## Current capabilities on master

- HTTP/1.0 and HTTP/1.1 bounded framing; fixed-length and bounded chunked requests, configurable body limits and shared allocation budget, opt-in persistence and in-order pipelining.
- Owned `App`, exact and compiled method/path routing, raw path captures, nested groups, route modules (`Routes`) mounted below a prefix with `App::mount` or nested with `Routes::mount`, synchronous scoped middleware, request-local typed values, configurable application errors and response policies.
- Headers, query parameters, cookies, URL-encoded and multipart input, typed text/integer/Boolean input, bounded JSON text, nested JSON objects and arrays, JSON writers (64 KiB by default, explicit codec ceilings up to 64 MiB and matching buffered HTTP/1 helpers), response metadata, in-memory attachments and HTML text escaping. `Status` names common REST statuses, including 205 and 304 with their empty-body framing, and `Status::from_code` accepts other registered 4xx/5xx codes that Fang does not reserve; `Response::redirect_with` chooses 301, 302, 303, 307 or 308 for a validated local `Location`, and `Response::html`/`Response::binary` send owned bytes with an explicit content type.
- Configurable serial or bounded concurrent serving, cooperative stop, fixed or [adaptive workers](docs/DESIGN.md#adaptive-worker-pool), parked idle connections, route-specific body reading, chunked response streams and server-sent events.
- Cooperative cancellation for synchronous handlers: `Request::interruption()` reports a concurrent server stop, the opt-in `ServerConfig::handler_timeout` deadline (also returned by `Request::deadline()`), or a reset client, without reading from the socket. Fang never preempts a handler; streams, WebSocket callbacks and deferred continuations get no report, and HTTP/2 handlers use `Request::http2_context()` instead.
- Opt-in [owned HTTP continuations](docs/ASYNC_HANDLERS.md) park a response on a one-shot timer or owned readable TCP stream without retaining a worker in the fixed concurrent server. Serial/adaptive serving and buffered HTTPS do not support deferred drafts; this is not a general Future executor or asynchronous DB driver.
- Explicit concurrent [WebSocket sessions](docs/DESIGN.md#websocket-upgrades) with bounded frames/messages, origin policy, admission and backpressure; idle sessions are parked. Selected independent Autobahn conformance checks passed.
- Opt-in CORS, request IDs, `nosniff`, Referrer-Policy and trusted proxy client-address handling. These are not authentication, sessions or a complete security policy.
- Opt-in [structured dispatch log sink](docs/DESIGN.md#structured-dispatch-logging) with registered route labels, draft status and elapsed time. The caller chooses storage; no raw request data or wire-completion claim.
- Separate [optional buffered HTTPS module](packages/fang-https-openssl/README.md): one HTTP/1 exchange by default, opt-in 2–100 sequential exchanges per TLS connection, credential reload and cooperative stop. Idle TLS sessions occupy caller workers. No TLS dependency is added to ordinary Fang; WSS, TLS streaming, parked TLS I/O, encrypted HTTP/2 and HTTP/3 serving remain unsupported.
- Separate experimental cleartext HTTP/2 prior-knowledge listener with bounded buffered requests and responses. The [hosted pilot](https://github.com/hvckfy/Rattle-Fang/actions/runs/51193351938) at `9a072a68` passed ten raw-wire cases and an independent curl HTTP/2 exchange. The [buffered trailer and cooperative callback-context check](https://github.com/hvckfy/Rattle-Fang/actions/runs/51206618238) at `5af9ea50` passed twelve raw-wire cases and actual curl HTTP/2 trailer exchange from a proof-enabled separate consumer. The listener does not negotiate HTTP/1 Upgrade or TLS, or switch ordinary HTTP/1 serving. The [targeted historical/modern conformance gate](https://github.com/hvckfy/Rattle-Fang/actions/runs/51306860418) passed all 12 modern controls; the unmodified historical suites retained eight errors each and zero skips. The [matched pre-listener HTTP/1 comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51312588019) passed all 192 samples with zero request errors; no broad repeatable ordinary-path regression was established across this aggregate comparison. #200 is complete for the tested cleartext subset, not full RFC conformance or encrypted HTTP/2. The trailer stage passed a [matched post-listener HTTP/1 regression comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51206618319). See the [transport evaluation](docs/HTTP2_EVALUATION.md).

## Optional packages and developer tools

The [build-time embedded static asset evaluation](docs/STATIC_ASSETS_EVALUATION.md) is an opt-in generated-source consumer example, not a Fang runtime feature, default build step or package dependency. Its hosted proof-cost and executable-size measurements require independent review.

The independent experimental modules below are available from the default-branch checkout, not bundled dependencies of the core or separately published registry releases. Their package documentation specifies compatible toolchains, limits, and verified scope.

| Module | Scope |
| --- | --- |
| [Redis / Valkey](packages/fang-redis/README.md) and [TLS](packages/fang-redis/tls/README.md) | Bounded RESP2 commands, authentication, pipeline, connection pool; optional authenticated TLS. |
| [PostgreSQL](packages/fang-postgres/README.md) and [secure transport](packages/fang-postgres-secure/README.md) | Typed binary parameters/results, scoped session/lease operations, optional counted DML acknowledgement and lazy pooling (1–32 original, explicit 1–128); optional TLS and SCRAM-SHA-256. |
| [MySQL / MariaDB](packages/fang-mysql/README.md) | Bounded server-prepared binary values/NULLs, transactions and pool; verified TLS required, caching_sha2_password only (MariaDB compatibility plugin opt-in). |
| [SQLite](packages/fang-sqlite/README.md) | Bounded synchronous typed parameter binding and transactions over a pinned optional SQLite C engine; conditional FFI, no core dependency. |
| [Resilience policies](packages/fang-resilience/README.md) | Opt-in synchronous circuit breaker, bounded concurrency and idempotent retry admission. The application owns the transport, cancellation and backoff. |
| [Static endpoint selection](packages/fang-discovery/README.md) | Optional bounded trusted numerical configuration and explicit-health round robin candidate; no resolver, transport, SSRF policy or default runtime integration. Hosted verification required. |
| [NATS / JetStream](packages/fang-nats/README.md) and [TLS-first](packages/fang-nats/tls/README.md) | Synchronous publish/subscribe, request/reply, bounded subscriptions, durable pull ACK/NAK and redelivery; optional authenticated TLS-first, not exactly-once. |
| [RabbitMQ](packages/fang-rabbitmq/README.md) and [TLS](packages/fang-rabbitmq/tls/README.md) | Bounded AMQP 0-9-1, publisher confirms and mandatory returns, manual ACK/NACK, prefetch=1; verified TLS is a separate module. No exactly-once claim. |
| [Outbound HTTP client](packages/fang-http-client/README.md) | Independent experimental native HTTP/1.1 request/response streaming, bounded per-origin pool and synchronous deadlines; HTTPS and HTTP/2 outbound stages remain planned. |
| [OpenSSL adapter](packages/fang-tls-openssl/README.md) and [HTTPS serving](packages/fang-https-openssl/README.md) | Optional foreign transport and cryptographic contracts; external OpenSSL code and trust configuration remain assumptions, not proved cryptography. |
| [Crypto provider](packages/fang-crypto/README.md) | Optional owned bounded HMAC-SHA-256 keys, full-length MAC verification and conditional OpenSSL trust boundary; no asymmetric provider; see the separate HS256 profile. |
| [HS256 JWT profile](packages/fang-jose/README.md) | Optional compact-token signing and verification for one configured key, issuer, type and audience; shared-backend verification pending on this candidate. No key discovery, OAuth, arbitrary claims or other algorithms. |
| [Opaque token primitives](packages/fang-api-auth/README.md) | Optional fixed-profile CSPRNG issuance, canonical wire admission and separate keyed CLI/API-token digests; no store, historical migration, session policy or authorization. |
| [Session lifecycle policy](packages/fang-session/README.md) | Optional pure explicit cap, expiry, revocation/credential-epoch and nonwrapping issuance planning candidate; exact hosted verification required. No store, token, identity or authorization. |
| [Password profile](packages/fang-password/README.md) | Optional fixed Argon2id PHC profile with bounded synchronous gate and dedicated CPU-worker owner; optional prepared credential admission; consuming coordinator wait candidate requires fresh hosted verification; no login/session or HTTP completion integration. |
| [Shared OpenSSL backend](packages/fang-openssl-backend/README.md) | Optional native provider used only by the secure packages: source-pinned private 3.5.10 by default, explicit system compatibility; one build selection per supported process. Ordinary TLS stays classical. |
| [Protocol Buffers](packages/fang-protobuf/README.md) | Bounded native scalar, nested and repeated wire codec; independently verified, no HTTP/2 or gRPC serving. |
| [UUID values](packages/fang-uuid/README.md) | Optional native fixed-octet value and exact ASCII codec with explicit legacy spellings; checked UUIDv7 layout and timestamp extraction for supplied fields are separately [verified](https://github.com/hvckfy/Rattle-Fang/actions/runs/51533349361). No clock or entropy dependency in this value module. |
| [Random UUIDv7 adapter](packages/fang-uuid-random/README.md) | Separate optional generator using one existing provider fill and a caller-supplied timestamp; no default Fang dependency, fallback or monotonicity guarantee. Dedicated proof/dual-provider consumer and real-failure CI checks remain pending. |
| [Fang protoc](tools/fang-protoc/README.md) | Optional native developer tool generating bounded proto3 codecs and RPC metadata; no generator or gRPC transport in runtime. |
| [gRPC wire helpers](packages/fang-grpc/README.md) | Independent bounded unary framing, status, timeout and metadata helpers; no listener dependency. |
| [Unary gRPC server pilot](packages/fang-grpc/server/README.md) | Separate experimental cleartext HTTP/2 unary router, bounded messages, metadata, status trailers and cooperative callback deadlines. [Independent raw-wire, curl and pinned official grpcio client checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/51304117850/job/158486354472) passed for the unary subset; streaming, TLS and hard wire deadlines are not claimed. |
| [Profiler](tools/fang-prof/README.md) | Independent Linux process measurements, application-stage counters and an isolated bounded HTTP/1 timeline. |
| [SQL query builder](packages/fang-sql/README.md) | Bounded parameterized CRUD, optional PostgreSQL session adapter; no dependency in Fang core. |
| [PostgreSQL migration tool](tools/fang-migrate/README.md) | Explicit snapshot plan or locked, transactional apply of bounded additive DDL. No application startup migration or arbitrary SQL. |
| [SQLx PostgreSQL migration profile](packages/fang-sqlx-profile/README.md) | Bounded SQLx advisory lock ID, digest/manifest/span admission and exact clean ledger-prefix metadata checks; caller-supplied digest provider, no database execution or startup apply. |
| [SQLx PostgreSQL backend preflight](packages/fang-sqlx-postgres/README.md) | Explicitly owned read-only PostgreSQL session, native digest and strict existing-ledger checks under nonblocking held SQLx lock; no SQL execution or initialization. |
| [Explicit SQLx PostgreSQL apply](packages/fang-sqlx-postgres/README.md#explicit-trusted-transactional-apply) | Separate caller-reviewed immutable DDL, required historical-schema admission, one transaction per file and strict command acknowledgement with no automatic migration or replay. |

## Performance

[Fang, Gin, Axum and Keratine comparisons](docs/benchmarks.md) cover matched HTTP loopback workloads and specialized diagnostics, including [blocking and owned-continuation waiting comparisons](docs/ASYNC_HANDLERS.md#hosted-evaluation-results), [CPU affinity](docs/benchmarks.md#two-cpus-each-for-server-and-client) and memory. [WebSocket diagnostics](benchmarks/websocket/README.md) are separate. Results are linked to exact revisions/runs; shared runners, client contention and different scheduling/resource policies limit general conclusions. These are not claims of universal performance superiority.

## Quick start

To depend on published `v0.1.0`, use `bazel_dep(name = "fang", version = "0.1.0")` with the [community registry configuration](docs/GETTING_STARTED.md#installation). The entry points to the immutable source archive; the pinned Rattle module and prebuilt compiler still require the [documented toolchain override](docs/STATUS.md#rattle-baseline). For current development, use a Fang checkout through Bazel's `local_path_override`, as in the [hosted consumer module](tests/consumer/MODULE.bazel). That checkout-based build, not a registry-resolved build, is the verified CI path.

The [App example](tests/consumer/app_example.rt) registers `GET /healthz` and serves it on `127.0.0.1:8080`:

```rattle
#![dialect(Rust)]

use fang::{App, Response};
use std::io;

fn main() -> io::Result<()> {
    let mut app = App::new();
    app.get(b"/healthz", |_, _| Response::text("ready\n"))?;
    app.run()
}
```

`run()` blocks and serves connections serially. `run_on(address)` selects a different address; `into_router()` compiles without opening a socket. The [getting-started guide](docs/GETTING_STARTED.md) covers the verified App example, bounded concurrent configuration, application testing and input helpers.

## Development and license

Want to contribute? [Check open issues](https://github.com/hvckfy/Rattle-Fang/issues) and [claim a task](CONTRIBUTING.md#claim-a-task) before starting. If your change has no issue yet, open one first.

See the [project plan](PLAN.md) for milestones and sequenced roadmap, the [documentation index](docs/README.md) for current guides, and [CONTRIBUTING](CONTRIBUTING.md) for hosted verification and documentation requirements.

Fang is licensed under [Apache License 2.0](LICENSE).
