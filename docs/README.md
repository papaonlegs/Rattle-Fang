# Fang documentation

Start with [a health endpoint](GETTING_STARTED.md) or go straight to the [API reference](DESIGN.md#api-reference-unstable). For measured throughput and P99 latency, start with the [four-server results](benchmarks.md#latest-verified-results).

The [documentation site](https://hvckfy.github.io/Rattle-Fang/) follows `master`. Fang is experimental and the API can change. For a tagged checkout, use the docs at that tag. The latest release is the source-only [v0.2.1](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.1). The unofficial community registry lists only 0.1.0. See [installation](GETTING_STARTED.md#installation) for each channel.

## Index

### Build an application

| Document | Contents |
| --- | --- |
| [Getting started](GETTING_STARTED.md) | Installation channels and the checkout-based health endpoint example in hosted CI. |
| [Middleware order in route groups](ROUTE_GROUPS.md) | Tracing middleware execution order and short-circuiting in route groups. |
| [URL-encoded form input](FORM_INPUT.md) | Implemented URL-encoded form-body decoding, limits and failure cases. |
| [Choosing between HTTP statuses and application errors](ERROR_HANDLING.md) | Decision guide for typed errors, redaction and explicit 401 challenges. |
| [In-memory attachments](ATTACHMENT.md) | Recipe and specification for returning in-memory attachment responses. |
| [Owned HTTP continuations](ASYNC_HANDLERS.md) | Experimental timer/readable-socket continuation contract, plus the separate owned-result completion candidate and its verification boundary. |
| [Design direction](DESIGN.md) | Current unstable API reference, implemented features, limits, and non-goals, including the opt-in structured dispatch log sink. |

### Measure performance

| Document | Contents |
| --- | --- |
| [Optional package measurements](../benchmarks/optional/README.md) | Reproduce matched package comparisons and inspect the available paired observations. |
| [Benchmarks](benchmarks.md) | Compare [routine](benchmarks.md#routine-matrix) and [higher-concurrency](benchmarks.md#extended-scaling-matrix) HTTP workloads, [CPU placement](benchmarks.md#comparison-with-axum-on-a-separate-machine) and [optional packages](../benchmarks/optional/README.md#find-a-comparison). |
| [Built with Fang](BUILT_WITH_FANG.md) | Matched application workloads for RattleForge and Fang-Atuin, with exact inputs and measurement limits. |
| [Manual batch diagnostics](../benchmarks/diagnostics.md) | Hosted diagnostic matrix and interpretation of batch and connection-lifecycle timing. |
| [RSS diagnostics](../benchmarks/rss-diagnostic.md) | Candidate manual diagnostic of one recorded peak-memory difference; not a performance result or gate. |
| [Strike comparison](../benchmarks/strike/README.md) | Optional diagnostic against an external Strike build with proofs disabled; not equivalent proof coverage or a default comparator. |
| [Sync operations](../benchmarks/sync/README.md) | Compare JSON writers, HTTP completion bodies and four PostgreSQL operations. |
| [JSON string diagnostics](../benchmarks/json-strings/README.md) | CPU, latency and heap requests of unread and borrowed strings on pages of 1, 10 and 100 records. |
| [JSON codec diagnostics](../benchmarks/json-codec/README.md) | Matched default codec and candidate-only large buffered HTTP/1 profiles; exact hosted evidence pending. |
| [WebSocket diagnostics](../benchmarks/websocket/README.md) | Matched echo/session measurements and limits. |
| [Ordinary request path budget](../tools/hot-path/README.md) | Emulated count of the machine code, instructions and stack of one ordinary request. Version 1 is checked against a reviewed budget. Version 2 is a separate diagnostic without one. |
| [Optional profiler](../tools/fang-prof/README.md) | Linux process profiling, offline compiled ELF layout, explicit application-stage counters and an isolated bounded HTTP/1 timeline. |

### Check releases and guarantees

| Document | Contents |
| --- | --- |
| [README](../README.md) | What Fang is and what this repository currently contains. |
| [Status](STATUS.md) | Factual current state of the repository and planned work. |
| [Guarantee and evidence matrix](GUARANTEES.md) | Current functional contracts, proof-enabled safety checks, tests, assumptions and unproved guarantees. |
| [Versions and compatibility](VERSIONING.md) | Version numbers, what the public API covers, the toolchain of each version, and how to upgrade. |
| [Changelog](../CHANGELOG.md) | User-visible changes of each published version, and the unreleased changes on the default branch. |
| [Project plan](../PLAN.md) | MVP, framework feature-parity matrix, tasks, dependencies, and acceptance criteria. |

### Evaluate protocols and assets

| Document | Contents |
| --- | --- |
| [Optional HTTPS evaluation](HTTPS_EVALUATION.md) | HTTP/1 over TLS, streaming and persistence, transport choices, ownership and remaining security gates. |
| [HTTP/2 and gRPC evaluation](HTTP2_EVALUATION.md) | Experimental cleartext HTTP/2 and unary gRPC pilots, stream ownership, resource limits and remaining gates. |
| [Response compression evaluation](COMPRESSION_EVALUATION.md) | Evaluated codec/proxy choices, HTTP negotiation, security and resource gates; no native implementation. |
| [OpenAPI description evaluation](OPENAPI_EVALUATION.md) | External route descriptions versus co-located metadata, independent consumer checks and explicit unsupported scope. |
| [OpenAPI generator](../tools/fang-openapi-codegen/README.md) | Generate model types, literal GET/POST declarations, closed-model JSON codecs, combined declarations/codecs, optional typed conversions at the ordinary buffered server boundary including bounded scalar GET query fields, and outbound request draft (including bounded scalar GET queries)/completed fixed response conversions from bounded OpenAPI 3.2.0 JSON. |
| [Build-time static asset evaluation](STATIC_ASSETS_EVALUATION.md) | Optional generated-source consumer, bounded manifest and hosted proof/size comparison; no runtime filesystem serving. |

### Store and query data

| Document | Contents |
| --- | --- |
| [Redis/Valkey](../packages/fang-redis/README.md) and [TLS](../packages/fang-redis/tls/README.md) | Bounded RESP2 client, pipeline and pool; optional authenticated TLS. |
| [PostgreSQL](../packages/fang-postgres/README.md) and [secure transport](../packages/fang-postgres-secure/README.md) | Typed queries, [audited write leases](../packages/fang-postgres/README.md#keep-prepared-reads-across-typed-writes), [settled transactions](../packages/fang-postgres/README.md#retire-a-session-on-refusal-or-failure), [returned rows](../packages/fang-postgres/README.md#return-rows-from-a-write), exchange timing, optional TLS with SCRAM and [opt-in readiness](../packages/fang-postgres-secure/README.md#check-database-readiness-before-serving). |
| [MySQL / MariaDB](../packages/fang-mysql/README.md) | Experimental native prepared statements, typed values, transactions and bounded pool over mandatory verified TLS. |
| [Generate SQLite result-row models](../packages/fang-sqlite/tools/row-codegen/README.md) | Write an ordered result snapshot and generate a typed, strict row decoder without opening a database. |
| [SQLite](../packages/fang-sqlite/README.md) | Bounded typed prepared statements, transactions, [positional result-row decoding](../packages/fang-sqlite/README.md#decode-a-typed-result-row) and explicit synchronous storage limits; conditional foreign contracts. |
| [SQL query builder](../packages/fang-sql/README.md) | Immutable parameterized CRUD and optional PostgreSQL adapter; driver and core remain independent. |
| [PostgreSQL migration tool](../tools/fang-migrate/README.md) | Standalone bounded additive manifest, read-only plan, explicit locked transaction apply and SHA-256 history checks. |
| [SHA-384 integrity adapter](../packages/fang-sha384/README.md) | Bounded optional unkeyed digest for migration source bytes, exact 48-byte output, existing shared OpenSSL backend; both selected provider modes completed the [hosted build/tests](https://github.com/hvckfy/Rattle-Fang/actions/runs/52510027528). |
| [Fixed Atuin SQLite migration adapter](../packages/fang-sqlx-sqlite/README.md) | Dedicated optional source candidate for the fixed nine-file stock manifest, existing SQLx ledger and transactional apply; no initializer or arbitrary SQL. |
| [SQLx PostgreSQL profile](../packages/fang-sqlx-profile/README.md) | Independent pure metadata checks for SQLx 0.9.1 migrations; no database connection or SQL execution. |
| [SQLx PostgreSQL adapter](../packages/fang-sqlx-postgres/README.md) | Separate read-only strict ledger preflight and explicitly authorized reviewed transactional apply; actual digest, held session lock, distinct acknowledged/unknown commit and timing outcomes; no startup apply. |

### Connect services

| Document | Contents |
| --- | --- |
| [Outbound HTTP client](../packages/fang-http-client/README.md) | Native bounded HTTP/1.1 streams, per-origin pool, cooperative cancellation and pure bounded query-pair encoding; separate HTTPS/HTTP/2 work remains open. |
| [Resilience policies](../packages/fang-resilience/README.md) | Fixed endpoints, circuit breaking, [owned permit lifetimes](../packages/fang-resilience/ADMISSION.md), deadline and retry budgets. |
| [Application error logging](../packages/fang-log/README.md) | Caller-selected writers, level filters and bounded causal context with explicit source locations. |
| [Bounded configuration](../packages/fang-config/README.md) | Flat TOML parsing, typed defaults, file, environment and explicit overrides with an opt-in caller-supplied secret reader. |
| [Git Smart HTTP](../packages/fang-git-http/README.md) | Optional discovery, fetch and push routes with caller-owned repository resolution and access decisions. Readiness mounts accept a numeric key or an [owned lookup](../packages/fang-git-http/README.md#carry-an-owned-lookup). Hosted transport evidence pending. |
| [Process response streams](../packages/fang-process-stream/README.md) | Optional synchronous adapter for prepared child stdout with admission ownership, a deadline and total byte limits. HTTP and HTTPS qualification pending. |
| [Application job queue](../packages/fang-workers/README.md) | Owned bounded FIFO admission, logical queued-cost accounting, ownership-preserving refusal and closing/draining; separate single-owner running-accounting candidate. |
| [Static endpoint selection](../packages/fang-discovery/README.md) | Optional numerical endpoint validation, bounded unique static membership and Ready-only round robin; no DNS, identity verification or network operation. Candidate pending exact hosted checks. |
| [NATS/JetStream](../packages/fang-nats/README.md) and [TLS-first](../packages/fang-nats/tls/README.md) | Bounded messaging, durable pull and acknowledgements; optional authenticated TLS. |
| [RabbitMQ](../packages/fang-rabbitmq/README.md) and [TLS](../packages/fang-rabbitmq/tls/README.md) | Bounded AMQP 0-9-1, confirms and mandatory returns, manual acknowledgements, explicit recovery; optional authenticated TLS. |
| [OpenSSL transport](../packages/fang-tls-openssl/README.md) and [HTTPS serving](../packages/fang-https-openssl/README.md) | Optional foreign contracts, HTTP/1 persistence, admitted completions and [binary streams](DESIGN.md#nonblocking-binary-streams) over TLS. |
| [Shared OpenSSL backend](../packages/fang-openssl-backend/README.md) | Optional native provider that secure and integrity packages select: private OpenSSL 3.5.10 by default or explicit system compatibility; not a dependency of core. |

### Manage identity and sessions

| Document | Contents |
| --- | --- |
| [Crypto provider](../packages/fang-crypto/README.md) | Optional bounded HMAC-SHA-256 key ownership, verification and independent consumer; no asymmetric or post-quantum capability; JWT is a separate optional package. |
| [Bounded HS256 JWT](../packages/fang-jose/README.md) | Optional configured compact-token profile; fresh shared-backend evidence pending, no general JOSE or OAuth. |
| [Opaque token primitives](../packages/fang-api-auth/README.md) | Optional fixed-profile CSPRNG issuance, canonical wire admission and separate keyed CLI/API-token digests; no store, historical migration, session policy or authorization. |
| [Session lifecycle policy](../packages/fang-session/README.md) | Explicit bounded scalar issuance and eligibility candidate; no store, crypto, clock or authenticated identity. |
| [Session store types](../packages/fang-session-store/README.md) | Candidate digest-only store observations; no database or session implementation. |
| [PostgreSQL session authority A1](../packages/fang-session-store-postgres/README.md) | Read-only catalogue observation. The [scoped package run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51930134430) passed for [#554](https://github.com/hvckfy/Rattle-Fang/pull/554). Live session authority is not implemented. |
| [PostgreSQL session operations A2](../packages/fang-session-store-postgres-ops/README.md) | Lookup and self-revocation. The [scoped package run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51954827808) passed for [#561](https://github.com/hvckfy/Rattle-Fang/pull/561). Session issuance and HTTP authorization are not implemented. |
| [Password profile](../packages/fang-password/README.md) | Fixed Argon2id password hash/verify and dedicated bounded workers; optional prepared credential owner and consuming coordinator wait candidate, separate provider boundary; no general historical compatibility. |

### Encode messages and identifiers

| Document | Contents |
| --- | --- |
| [Protocol Buffers codec](../packages/fang-protobuf/README.md) | Independent bounded native scalar, nested and repeated wire codec; no gRPC transport. |
| [Distributed tracing](../packages/fang-otel/README.md) | Staged optional codec for explicit W3C context, bounded worker handoff, and trace request encoding. No automatic server or network exporter; fresh exact hosted verification required. |
| [Native protoc plugin](../tools/fang-protoc/README.md) | Optional deterministic proto3 generator and independent consumer fixture; no runtime generator dependency. |
| [gRPC wire helpers](../packages/fang-grpc/README.md) | Independent native protocol primitives and Protobuf consumer; no listener dependency. |
| [Unary gRPC server pilot](../packages/fang-grpc/server/README.md) | Separate experimental cleartext unary service router; independent raw-wire, curl and pinned official grpcio unary checks, cooperative callback deadlines and remaining streaming/TLS gates. |
| [UUID values](../packages/fang-uuid/README.md) | Optional fixed 16-octet value, exact ASCII parse/format, four-form compatibility and checked explicit UUIDv7 fields with [hosted proof and fixture evidence](https://github.com/hvckfy/Rattle-Fang/actions/runs/51533349361). |
| [Random UUIDv7 adapter](../packages/fang-uuid-random/README.md) | Caller-supplied timestamps, bounded batches, separate provider proofs and real failure fixtures. See the [batch measurements](../benchmarks/optional/uuid-batch.jsonl). |

### Contribute to Fang

| Document | Contents |
| --- | --- |
| [Contributor guide](../CONTRIBUTING.md) | Branch, commit, pull request, and merge workflow. |
| [Project standards](../AGENTS.md) | Engineering, review, and CI standards. |
| [Code style and review](CODE_STYLE.md) | Naming, review boundaries, proof assumptions and scoped exceptions. |
| [Fang lint checker](../tools/rattle-lint/README.md) | Experimental native naming and coverage checker for a lexical subset of Rattle; not a compiler, formatter or proof checker. |
| [Dependency-aware CI routing](CI_IMPACT.md) | Exact affected codec gates, strict fallback, existing branch checks and the staged CI measurement policy. |
| [Readiness proof CI sharding](ci-proof-sharding.md) | Independent readiness and extra-budget mutation shards, exact receipts, aggregate gate and timing acceptance. |
| [Trusted standard-proof cache pilot](ci-cache-pilot.md) | Protected-master read-only cache eligibility, cold/native proof witnesses and measured warm smoke and lint comparisons. |

## Adding documentation

Add pages only to document implemented behavior, defined plans, or project rules. Keep Planned work separate from current behavior. Use Tutorials, Guides, Concepts, and Reference when implemented features justify those categories. Link substantive new pages from this index and do not add placeholders.
