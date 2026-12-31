# Fang

[Documentation website](https://hvckfy.github.io/Rattle-Fang/) · [Source release v0.2.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.0) · [Roadmap](PLAN.md)

Fang is an experimental HTTP framework for [Rattle](https://github.com/anthropics/rattle) with explicit resource limits. It serves HTTP/1 requests and includes routing, middleware and application helpers. The API is unstable. Fang and Rattle are unsuitable for production use.

These docs follow `master`. For `v0.2.0`, download the source archive and SHA-256 manifest from the release page. Check [release status](docs/STATUS.md#release-and-installation) for independent reproduction, [compatibility](docs/VERSIONING.md) for version guarantees and the [changelog](CHANGELOG.md) for unreleased changes.

## Quick start

Choose one [installation channel](docs/GETTING_STARTED.md#installation):

- **Source archive `v0.2.0`**, the latest release: extract the archive and use Bazel's `local_path_override`.
- **Community registry `0.1.0`**, an older version: use `bazel_dep(name = "fang", version = "0.1.0")` with the unofficial registry.
- **Checkout of `master`**, unreleased development: use `local_path_override`, as in the [hosted consumer module](tests/consumer/MODULE.bazel). Fang CI verifies this arrangement, not a registry-resolved build.

Every channel needs the pinned Rattle module and prebuilt compiler from the [toolchain override](docs/STATUS.md#rattle-baseline).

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

## Performance

With 16 concurrent clients on [`82df164`](https://github.com/hvckfy/Rattle-Fang/commit/82df164e85b5ba38fdbbea3dfb8491f161a3c9f0), Fang served 34.6% more plaintext requests per second than Axum with keep-alive. Its P99 was 0.335 ms against 0.671 ms. With a new connection per request Fang served 40,848 requests/s. In the [extended run](docs/benchmarks.md#extended-scaling-matrix) at 64 keep-alive clients, Fang led Axum by 2.6% in plaintext throughput but had 47.8% higher P99.

| Server | Plaintext req/s | Plaintext P99 ms | Static JSON req/s | JSON P99 ms |
| --- | ---: | ---: | ---: | ---: |
| Fang | 141,785 | 0.335 | 142,236 | 0.321 |
| Gin | 81,393 | 1.861 | 84,531 | 1.509 |
| Axum | 105,368 | 0.671 | 110,816 | 0.659 |
| Keratine | 100,688 | 0.711 | 97,298 | 0.978 |

The table shows **16 keep-alive clients** in [hosted run 52932317189, attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/52932317189). Server and client shared four logical CPUs on an AMD EPYC 9V74 over loopback. Each value is the median of two samples of 4,096 requests. Static JSON measures pre-encoded responses. Short runs give limited evidence about tail latency.

- See [all four servers](docs/benchmarks.md#latest-verified-results), [64 to 1,024 clients](docs/benchmarks.md#extended-scaling-matrix) and [CPU and memory use](docs/benchmarks.md#server-resources).
- For changes to Fang itself, see [ten paired trials](docs/benchmarks.md#controlled-core-comparison). An earlier [VM comparison with Axum](docs/benchmarks.md#comparison-with-axum-on-a-separate-machine) shows how CPU placement and waiting handlers affect throughput.
- Separate reports cover [optional packages](benchmarks/optional/README.md#find-a-comparison), [deferred replies](docs/ASYNC_HANDLERS.md#hosted-evaluation-results), [WebSockets](benchmarks/websocket/README.md#verified-matched-result) and [sync operations](benchmarks/sync/README.md).

## Built with Fang

- [RattleForge](docs/BUILT_WITH_FANG.md#rattleforge) — a Git forge compared with Forgejo on a mixed application workload.
- [Fang-Atuin](docs/BUILT_WITH_FANG.md#fang-atuin) — selected encrypted record-synchronization workloads compared with the original Atuin.

See [application comparisons](docs/BUILT_WITH_FANG.md) for exact revisions, measurements and limitations. These comparisons do not establish production readiness.

## Current capabilities on master

The hosted Linux build checks Rattle contracts and proofs. The [evidence matrix](docs/GUARANTEES.md) separates machine-checked contracts, tested behavior and trusted assumptions. See [status](docs/STATUS.md) for verified scope and [design](docs/DESIGN.md) for the API.

### Requests and responses

- Use `Request::unique_header` for singleton fields, `header` for the first value and `has_header` for presence. These queries borrow request data. The [event parser](docs/DESIGN.md#multipart-form-data) delivers file parts incrementally. [Byte ranges](docs/DESIGN.md#select-a-single-byte-range) operate on a supplied representation length and strong validator.
- [Binary routes](docs/DESIGN.md#nonblocking-binary-streams) can decide admission before accepting payload, answer `100-continue` and attach validated stream metadata. [Completion routes](docs/ASYNC_HANDLERS.md#route-owned-application-fields) can choose a local 303 and set cookies after background work.

- HTTP/1.0 and HTTP/1.1 bounded framing; fixed-length and bounded chunked requests, configurable body limits and shared allocation budget, opt-in persistence and in-order pipelining.
- Owned `App`, exact and compiled method/path routing, raw path captures, nested groups, route modules (`Routes`) mounted below a prefix with `App::mount` or nested with `Routes::mount`, synchronous scoped middleware, request-local typed values, configurable application errors and response policies.
- [`JsonBuffer`](docs/DESIGN.md#write-nested-json-in-one-buffer) writes nested objects and arrays directly into one vector. Use `JsonStringRef` to borrow checked UTF-8 or `JsonQuoted` to reuse an owned encoding. [`CompletionSender::set_body_owned`](docs/ASYNC_HANDLERS.md#owned-result-completion) accepts a finished vector within the route cap.
- Headers, query parameters, cookies, URL-encoded and multipart input, typed text/integer/Boolean input, bounded JSON text, nested JSON objects and arrays, JSON writers (64 KiB by default, explicit codec ceilings up to 64 MiB and matching buffered HTTP/1 helpers), response metadata, in-memory attachments and HTML text escaping. `Status` names common REST statuses, including 205 and 304 with their empty-body framing, and `Status::from_code` accepts other registered 4xx/5xx codes that Fang does not reserve; `Response::redirect_with` chooses 301, 302, 303, 307 or 308 for a validated local `Location`, and `Response::html`/`Response::binary` send owned bytes with an explicit content type. The proposed [conditional GET/HEAD query](docs/DESIGN.md#conditional-response-selection) is an explicit application opt-in to compare the selected representation's entity tag; it chooses no response status or metadata automatically.

### Concurrency and cancellation

- For fixed HTTP/1 workers on Linux, [wakeable shutdown](docs/DESIGN.md#wakeable-shutdown) lets a quiet listener wait for activity or cancellation. Use `Server::run_concurrent_with_shutdown` with a shared `Shutdown`. Flag-based calls retain periodic polling.
- Configurable serial or bounded concurrent serving, cooperative stop, fixed or [adaptive workers](docs/DESIGN.md#adaptive-worker-pool), parked idle connections, route-specific body reading, [fixed-length or chunked response streams](docs/DESIGN.md#streaming-and-server-sent-events) and server-sent events.
- [Parked server-sent events](docs/DESIGN.md#parked-event-streams) share a readiness listener with ordinary HTTP/1.1 routes. Each publisher has a bounded queue and independent deadlines.
- [Nonblocking binary streams](docs/DESIGN.md#nonblocking-binary-streams) over HTTP/1.1 and optional HTTPS. A bounded readiness owner can pause upload consumption or response production while other requests progress.
- Cooperative cancellation for synchronous handlers: `Request::interruption()` reports a concurrent server stop, the opt-in `ServerConfig::handler_timeout` deadline (also returned by `Request::deadline()`), or a reset client, without reading from the socket. Fang never preempts a handler; streams, WebSocket callbacks and deferred continuations get no report, and HTTP/2 handlers use `Request::http2_context()` instead.
- Opt-in [owned HTTP continuations](docs/ASYNC_HANDLERS.md) park a response on a one-shot timer or owned readable TCP stream without retaining a worker in the fixed concurrent server. Serial/adaptive serving and HTTPS do not support deferred drafts; this is not a general Future executor or asynchronous DB driver.
- Experimental [owned result completion](docs/ASYNC_HANDLERS.md#owned-result-completion) candidate (#508): an explicit fixed HTTP/1 listener and compiled route can issue a move-only producer to an independently bounded external coordinator. The response has no preliminary status and its actual charge survives cancellation until last-owner disposal. Fresh hosted proof, native and performance verification is required; no new runtime dependency or general async executor.

### Connections and middleware

- Explicit concurrent [WebSocket sessions](docs/DESIGN.md#websocket-upgrades) with bounded frames/messages, origin policy, admission and backpressure; idle sessions are parked. Selected independent Autobahn conformance checks passed.
- Opt-in CORS, request IDs, `nosniff`, Referrer-Policy and trusted proxy client-address handling. These are not authentication, sessions or a complete security policy.
- Opt-in [structured dispatch log sink](docs/DESIGN.md#structured-dispatch-logging) with registered route labels, draft status and elapsed time. The caller chooses storage; no raw request data or wire-completion claim.

### Optional transports

- Separate [optional HTTPS module](packages/fang-https-openssl/README.md): one HTTP/1 exchange by default, opt-in 2–100 sequential exchanges per TLS connection, credential reload and cooperative stop. [Reader routes, fixed-length or chunked streams and SSE](packages/fang-https-openssl/README.md#streaming-over-https) run synchronously. An [opt-in readiness owner](packages/fang-https-openssl/README.md#readiness-and-completion) parks TLS I/O, binary streams, event subscriptions and admitted completions. Native Fang remains TLS-free. WSS, encrypted HTTP/2 and HTTP/3 serving remain unsupported.
- Separate experimental cleartext HTTP/2 prior-knowledge listener with bounded buffered requests and responses. The [hosted pilot](https://github.com/hvckfy/Rattle-Fang/actions/runs/51193351938) at `9a072a68` passed ten raw-wire cases and an independent curl HTTP/2 exchange. The [buffered trailer and cooperative callback-context check](https://github.com/hvckfy/Rattle-Fang/actions/runs/51206618238) at `5af9ea50` passed twelve raw-wire cases and actual curl HTTP/2 trailer exchange from a proof-enabled separate consumer. The listener does not negotiate HTTP/1 Upgrade or TLS, or switch ordinary HTTP/1 serving. The [targeted historical/modern conformance gate](https://github.com/hvckfy/Rattle-Fang/actions/runs/51306860418) passed all 12 modern controls; the unmodified historical suites retained eight errors each and zero skips. The [matched pre-listener HTTP/1 comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51312588019) passed all 192 samples with zero request errors; no broad repeatable ordinary-path regression was established across this aggregate comparison. #200 is complete for the tested cleartext subset, not full RFC conformance or encrypted HTTP/2. The trailer stage passed a [matched post-listener HTTP/1 regression comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/51206618319). See the [transport evaluation](docs/HTTP2_EVALUATION.md).

## Optional packages and developer tools

The [build-time embedded static asset evaluation](docs/STATIC_ASSETS_EVALUATION.md) is an opt-in generated-source consumer example, not a Fang runtime feature, default build step or package dependency. Its hosted proof-cost and executable-size measurements require independent review.

The independent experimental modules below are available from the default-branch checkout, not bundled dependencies of the core or separately published registry releases. Their package documentation specifies compatible toolchains, limits, and verified scope.

### Data stores

| Module | Scope |
| --- | --- |
| [Redis / Valkey](packages/fang-redis/README.md) and [TLS](packages/fang-redis/tls/README.md) | Bounded RESP2 commands, authentication, pipeline, connection pool; optional authenticated TLS. |
| [PostgreSQL](packages/fang-postgres/README.md) and [secure transport](packages/fang-postgres-secure/README.md) | Binary UUID, owned or borrowed rows, counted DML, transaction-scoped insert batches, audited typed writes, exchange timing, TLS buffering and lazy pooling (1–32 original, explicit 1–128); optional TLS and SCRAM-SHA-256 with [explicit startup readiness](packages/fang-postgres-secure/README.md#check-database-readiness-before-serving). |
| [MySQL statement plans](packages/fang-sql/mysql/README.md) | Typed binding for the supported common SQL builder operations on MySQL and MariaDB. |
| [MySQL / MariaDB](packages/fang-mysql/README.md) | Bounded server-prepared binary values/NULLs, transactions and pool; verified TLS required, caching_sha2_password only (MariaDB compatibility plugin opt-in). |
| [SQLite row model generator](packages/fang-sqlite/tools/row-codegen/README.md) | Offline model and positional decoder generation from a versioned result-column snapshot; no queries or live schema access. |
| [SQLite](packages/fang-sqlite/README.md) | Bounded synchronous parameter binding, transactions and [typed result-row decoding](packages/fang-sqlite/README.md#decode-a-typed-result-row) over a pinned optional SQLite C engine; conditional FFI, no core dependency. |

### Services and messaging

| Module | Scope |
| --- | --- |
| [HTTP authentication](packages/fang-auth/README.md) | Basic and Bearer parsing, challenges and roles. Applications verify credentials and choose access policy. |
| [MCP](packages/fang-mcp/README.md) and [developer catalog](tools/fang-dev-mcp/README.md) | Stateless JSON over HTTP with a fixed set of tools, resources and prompts. The public loopback example exposes read-only metadata. |
| [Linux storage](packages/fang-files/linux/README.md) and [HTTP file routes](packages/fang-files/http/README.md) | Optional native adapter with strict directory ownership, numerical IDs, explicit publication, GET, HEAD and single byte ranges. |
| [Repository operations](packages/rattle-git/README.md) | Bounded Git CLI pagination, first pages of longer histories, diffs, conditional writes and merges. Applications own authorization and branch policy. |
| [SQLite job leases](packages/fang-jobs/README.md) | Conditional claim by ID and expected attempt in the caller's transaction. |
| [Resilience policies](packages/fang-resilience/README.md) | Opt-in synchronous circuit breaker, [owned count permits](packages/fang-resilience/ADMISSION.md) and idempotent retry admission. The application owns the transport, cancellation and backoff. |
| [Application error logging](packages/fang-log/README.md) | Caller-selected writers, level filters and bounded causal context with explicit source locations. |
| [Bounded configuration](packages/fang-config/README.md) | Flat and [structured TOML](packages/fang-config/STRUCTURED.md) parsing, typed defaults, file, environment and explicit overrides with an opt-in caller-supplied secret reader. |
| [Git Smart HTTP](packages/fang-git-http/README.md) | Optional discovery, fetch and push routes with caller-owned repository resolution and access decisions. [HTTP and HTTPS checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934802). |
| [Process response streams](packages/fang-process-stream/README.md) | Optional synchronous adapter for prepared child stdout with admission ownership, a deadline and total byte limits. [HTTP and HTTPS checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934639). |
| [Application job queue](packages/fang-workers/README.md) | Optional owned FIFO admission by count and declared cost; returns refused jobs and supports closing/draining. A separate local running-budget candidate retains charges until caller-owned permits are released; no worker execution. |
| [Static endpoint selection](packages/fang-discovery/README.md) | Optional bounded trusted numerical configuration and explicit-health round robin and separate [weighted selection](packages/fang-discovery/weighted/README.md); no resolver, transport, SSRF policy or default runtime integration. Hosted verification required. |
| [NATS / JetStream](packages/fang-nats/README.md) and [TLS-first](packages/fang-nats/tls/README.md) | Synchronous publish/subscribe, request/reply, bounded subscriptions, durable pull ACK/NAK and redelivery; optional authenticated TLS-first, not exactly-once. |
| [RabbitMQ](packages/fang-rabbitmq/README.md) and [TLS](packages/fang-rabbitmq/tls/README.md) | Bounded AMQP 0-9-1, publisher confirms and mandatory returns, manual ACK/NACK, prefetch=1; verified TLS is a separate module. No exactly-once claim. |
| [Outbound HTTP client](packages/fang-http-client/README.md) | Independent experimental native HTTP/1.1 request/response streaming, bounded per-origin pool, synchronous deadlines and an opt-in pure bounded query-pair encoder; HTTPS and HTTP/2 outbound stages remain planned. |
| [OpenSSL adapter](packages/fang-tls-openssl/README.md) and [HTTPS serving](packages/fang-https-openssl/README.md) | Optional foreign transport and cryptographic contracts; external OpenSSL code and trust configuration remain assumptions, not proved cryptography. |

### Identity and security

| Module | Scope |
| --- | --- |
| [Crypto provider](packages/fang-crypto/README.md) | Optional owned bounded HMAC-SHA-256 keys, full-length MAC verification and conditional OpenSSL trust boundary; no asymmetric provider; see the separate HS256 profile. |
| [HS256 JWT profile](packages/fang-jose/README.md) | Optional compact-token signing and verification for one configured key, issuer, type and audience; shared-backend verification pending on this candidate. No key discovery, OAuth, arbitrary claims or other algorithms. |
| [Opaque token primitives](packages/fang-api-auth/README.md) | Optional fixed-profile CSPRNG issuance, canonical wire admission and separate keyed CLI/API-token digests; no store, historical migration, session policy or authorization. |
| [Session lifecycle policy](packages/fang-session/README.md) | Optional pure explicit cap, expiry, revocation/credential-epoch and nonwrapping issuance planning candidate; exact hosted verification required. No store, token, identity or authorization. |
| [Password profile](packages/fang-password/README.md) | Optional fixed Argon2id PHC profile with bounded synchronous gate and dedicated CPU-worker owner; optional prepared credential admission; consuming coordinator wait candidate requires fresh hosted verification; no login/session or HTTP completion integration. |
| [Shared OpenSSL backend](packages/fang-openssl-backend/README.md) | Optional native provider used by opt-in secure and integrity packages: source-pinned private 3.5.10 by default, explicit system compatibility; one build selection per supported process. Ordinary TLS stays classical. |

### Codecs and RPC

| Module | Scope |
| --- | --- |
| [Protocol Buffers](packages/fang-protobuf/README.md) | Bounded native scalar, nested and repeated wire codec; independently verified, no HTTP/2 or gRPC serving. |
| [Distributed tracing primitives](packages/fang-otel/README.md) | Staged optional codec for explicit W3C propagation, bounded trace queue and OTLP protobuf encoding; no automatic instrumentation or collector transport; fresh exact hosted verification required. |
| [UUID values](packages/fang-uuid/README.md) | Optional native fixed-octet value and exact ASCII codec with explicit legacy spellings; checked UUIDv7 layout and timestamp extraction for supplied fields are separately [verified](https://github.com/hvckfy/Rattle-Fang/actions/runs/51533349361). No clock or entropy dependency in this value module. |
| [Random UUIDv7 adapter](packages/fang-uuid-random/README.md) | Separate optional generator using one existing provider fill and a caller-supplied timestamp; no default Fang dependency, fallback or monotonicity guarantee. Dedicated proof/dual-provider consumer and real-failure CI checks remain pending. |
| [Fang protoc](tools/fang-protoc/README.md) | Optional native developer tool generating bounded proto3 codecs and RPC metadata; no generator or gRPC transport in runtime. |
| [OpenAPI generator](tools/fang-openapi-codegen/README.md) | Optional native developer tool for bounded OpenAPI 3.2.0 model types and opt-in request/response declarations for up to eight literal GET or POST operations in single-method or mixed profiles. Closed-model JSON codec generation supports scalar fields, acyclic local model references and bounded one-dimensional arrays of either using Fang JSON APIs; an opt-in combined mode emits both operation declarations and model codecs. The separate buffered server adapter modes convert existing Fang requests into typed declarations and typed success models into ordinary 200 JSON responses; an opt-in extension reads bounded required or optional scalar query parameters on fixed GET paths, and a separate server-only profile converts required typed whole-segment path captures already bound by Fang. Opt-in outbound adapter modes prepare fixed HTTP client request drafts (including a bounded scalar GET query profile and a separate fixed-template GET/POST path-value profile) and decode already supplied, fully consumed fixed-length 200 JSON responses. The shared buffered-operation family combines bounded GET path and query scalar fields, the existing POST path/body contract (including bounded bare arrays of existing closed object models as request bodies), and explicit empty or JSON 200 responses (including bounded bare arrays of existing closed object models) in one schema with explicit server or client output. No generated route registration, network execution or runtime generator dependency. |
| [gRPC wire helpers](packages/fang-grpc/README.md) | Independent bounded unary framing, status, timeout and metadata helpers; no listener dependency. |
| [Unary gRPC server pilot](packages/fang-grpc/server/README.md) | Separate experimental cleartext HTTP/2 unary router, bounded messages, metadata, status trailers and cooperative callback deadlines. [Independent raw-wire, curl and pinned official grpcio client checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/51304117850/job/158486354472) passed for the unary subset; streaming, TLS and hard wire deadlines are not claimed. |

### Development and database tools

| Module | Scope |
| --- | --- |
| [Profiler](tools/fang-prof/README.md) | Independent Linux process measurements, application-stage counters and an isolated bounded HTTP/1 timeline. |
| [SQL query builder](packages/fang-sql/README.md) | Bounded parameterized CRUD, optional PostgreSQL session adapter; no dependency in Fang core. |
| [PostgreSQL migration tool](tools/fang-migrate/README.md) | Explicit snapshot plan or locked, transactional apply of bounded additive DDL. No application startup migration or arbitrary SQL. |
| [SHA-384 integrity adapter](packages/fang-sha384/README.md) | Optional bounded unkeyed digest for reviewed migration source bytes; existing OpenSSL provider, no core or default SQLite dependency. Both selected provider modes completed the [hosted build/tests](https://github.com/hvckfy/Rattle-Fang/actions/runs/52510027528). |
| [Fixed Atuin SQLite migrations](packages/fang-sqlx-sqlite/README.md) | Explicit existing-ledger apply for the immutable nine-file stock Atuin SQLite profile; actual hosted stock/native acceptance pending. |
| [SQLx PostgreSQL migration profile](packages/fang-sqlx-profile/README.md) | Bounded SQLx advisory lock ID, digest/manifest/span admission and exact clean ledger-prefix metadata checks; caller-supplied digest provider, no database execution or startup apply. |
| [SQLx PostgreSQL backend preflight](packages/fang-sqlx-postgres/README.md) | Explicitly owned read-only PostgreSQL session, native digest and strict existing-ledger checks under nonblocking held SQLx lock; no SQL execution or initialization. |
| [Explicit SQLx PostgreSQL apply](packages/fang-sqlx-postgres/README.md#explicit-trusted-transactional-apply) | Separate caller-reviewed immutable DDL, required historical-schema admission, one transaction per file and strict command acknowledgement with no automatic migration or replay. |

### Optional external process library checkout

The independently maintained [rattle_process 0.2.0](https://github.com/papaonlegs/rattle-process/tree/1d1ea2f641ecc63ecd9c342c7a3858265c6695aa) (MIT) is a Git submodule at `packages/rattle-process`, pinned to commit `1d1ea2f641ecc63ecd9c342c7a3858265c6695aa` from the original upstream repository. The version is the upstream module version. It is not a dependency of Fang's core or default build, and the Fang proof and test workflows do not build it. Its own platform and proof scope are documented upstream.

A normal Fang clone remains sufficient. In an existing clone, synchronize the recorded URL with `git submodule sync -- packages/rattle-process`, then fetch the optional checkout with `git submodule update --init -- packages/rattle-process`. A new clone can opt in with `git clone --recurse-submodules https://github.com/hvckfy/Rattle-Fang.git`. Both use the recorded commit, not a moving upstream branch. The canonical Fang source archive contains the submodule URL and this documented pin, not the submodule's source contents; obtain the independent checkout at this commit if you need it.

## Development and license

Want to contribute? [Check open issues](https://github.com/hvckfy/Rattle-Fang/issues) and [claim a task](CONTRIBUTING.md#claim-a-task) before starting. If your change has no issue yet, open one first.

See the [project plan](PLAN.md) for milestones and sequenced roadmap, the [documentation index](docs/README.md) for current guides, and [CONTRIBUTING](CONTRIBUTING.md) for hosted verification and documentation requirements.

Fang is licensed under [Apache License 2.0](LICENSE).
