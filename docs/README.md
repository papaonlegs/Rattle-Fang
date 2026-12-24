# Fang documentation

Fang's current default branch implements bounded HTTP/1, routing, middleware, concurrent serving, streaming, WebSockets and optional experimental integrations. The API is unstable and the framework is not production-ready. These pages describe the current default branch; the published [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) is a source-only MVP at its own tag, not a release of all subsequent features. Version 0.1.0 is also listed in the unofficial community Rattle Registry; see [installation](GETTING_STARTED.md#installation).

The [official documentation website](https://hvckfy.github.io/Rattle-Fang/) presents these repository documents. It does not maintain a separate copy of their Markdown.

## Index

| Document | Contents |
| --- | --- |
| [README](../README.md) | What Fang is and what this repository currently contains. |
| [Code style and review](CODE_STYLE.md) | Naming, review boundaries, proof assumptions and scoped exceptions. |
| [Project plan](../PLAN.md) | MVP, framework feature-parity matrix, tasks, dependencies, and acceptance criteria. |
| [Status](STATUS.md) | Factual current state of the repository and planned work. |
| [Guarantee and evidence matrix](GUARANTEES.md) | Current functional contracts, proof-enabled safety checks, tests, assumptions and unproved guarantees. |
| [Getting started](GETTING_STARTED.md) | Run the checkout-based health endpoint example in hosted CI. |
| [Benchmarks](benchmarks.md) | Loopback comparison with Gin, Axum and Keratine: methodology, hosted reproduction, measured results and limitations. |
| [Manual batch diagnostics](../benchmarks/diagnostics.md) | Hosted diagnostic matrix and interpretation of batch and connection-lifecycle timing. |
| [JSON codec diagnostics](../benchmarks/json-codec/README.md) | Matched default codec and candidate-only large buffered HTTP/1 profiles; exact hosted evidence pending. |
| [Design direction](DESIGN.md) | Current unstable API reference, implemented features, limits, and non-goals, including the opt-in structured dispatch log sink. |
| [Choosing between HTTP statuses and application errors](ERROR_HANDLING.md) | Decision guide for typed errors, redaction and explicit 401 challenges. |
| [Versions and compatibility](VERSIONING.md) | Version numbers, what the public API covers, the toolchain of each version, and how to upgrade. |
| [Changelog](../CHANGELOG.md) | User-visible changes of each published version, and the unreleased changes on the default branch. |
| [Owned HTTP continuations](ASYNC_HANDLERS.md) | Experimental timer and readable-socket continuation contract and pinned runtime inventory. |
| [HTTP/2 and gRPC evaluation](HTTP2_EVALUATION.md) | Experimental cleartext HTTP/2 and unary gRPC pilots, stream ownership, resource limits and remaining gates. |
| [Optional HTTPS evaluation](HTTPS_EVALUATION.md) | Verified buffered/persistent HTTP/1 HTTPS, transport choices, ownership and remaining security gates. |
| [Response compression evaluation](COMPRESSION_EVALUATION.md) | Evaluated codec/proxy choices, HTTP negotiation, security and resource gates; no native implementation. |
| [URL-encoded form input](FORM_INPUT.md) | Implemented URL-encoded form-body decoding, limits and failure cases. |
| [WebSocket diagnostics](../benchmarks/websocket/README.md) | Matched echo/session measurements and limits. |
| [Redis/Valkey](../packages/fang-redis/README.md) and [TLS](../packages/fang-redis/tls/README.md) | Bounded RESP2 client, pipeline and pool; optional authenticated TLS. |
| [PostgreSQL](../packages/fang-postgres/README.md) and [secure transport](../packages/fang-postgres-secure/README.md) | Typed query and pool; optional TLS and SCRAM. |
| [MySQL / MariaDB](../packages/fang-mysql/README.md) | Experimental native prepared statements, typed values, transactions and bounded pool over mandatory verified TLS. |
| [SQLite](../packages/fang-sqlite/README.md) | Bounded typed prepared statements, transactions and explicit synchronous storage limits; conditional foreign contracts. |
| [Resilience policies](../packages/fang-resilience/README.md) | Fixed endpoint registration, circuit and bulkhead admission, deadlines, retry budget and health metrics. |
| [NATS/JetStream](../packages/fang-nats/README.md) and [TLS-first](../packages/fang-nats/tls/README.md) | Bounded messaging, durable pull and acknowledgements; optional authenticated TLS. |
| [RabbitMQ](../packages/fang-rabbitmq/README.md) and [TLS](../packages/fang-rabbitmq/tls/README.md) | Bounded AMQP 0-9-1, confirms and mandatory returns, manual acknowledgements, explicit recovery; optional authenticated TLS. |
| [Outbound HTTP client](../packages/fang-http-client/README.md) | Native bounded HTTP/1.1 streams, per-origin pool and cooperative cancellation; separate HTTPS/HTTP/2 work remains open. |
| [OpenSSL transport](../packages/fang-tls-openssl/README.md) and [HTTPS serving](../packages/fang-https-openssl/README.md) | Optional foreign contracts and bounded buffered/persistent HTTP/1 HTTPS; separate from core. |
| [Crypto provider](../packages/fang-crypto/README.md) | Optional bounded HMAC-SHA-256 key ownership, verification and independent consumer; no JWT, asymmetric or post-quantum capability yet. |
| [Opaque token primitives](../packages/fang-api-auth/README.md) | Optional fixed-profile CSPRNG issuance, canonical wire admission and keyed API-token digests; no store, session policy or authorization. |
| [Password profile](../packages/fang-password/README.md) | Fixed Argon2id password hash/verify candidate, separate admission and provider boundaries; no general historical compatibility. |
| [Protocol Buffers codec](../packages/fang-protobuf/README.md) | Independent bounded native scalar, nested and repeated wire codec; no gRPC transport. |
| [UUID values](../packages/fang-uuid/README.md) | Optional fixed 16-octet value, exact hyphenated ASCII parse/format, opt-in four-form compatibility and variant/version reporting with [hosted proof and fixture evidence](https://github.com/hvckfy/Rattle-Fang/actions/runs/51501260614/job/159160142115). |
| [Native protoc plugin](../tools/fang-protoc/README.md) | Optional deterministic proto3 generator and independent consumer fixture; no runtime generator dependency. |
| [gRPC wire helpers](../packages/fang-grpc/README.md) | Independent native protocol primitives and Protobuf consumer; no listener dependency. |
| [Unary gRPC server pilot](../packages/fang-grpc/server/README.md) | Separate experimental cleartext unary service router; independent raw-wire, curl and pinned official grpcio unary checks, cooperative callback deadlines and remaining streaming/TLS gates. |
| [Optional profiler](../tools/fang-prof/README.md) | Linux process profiling, explicit application-stage counters and an isolated bounded HTTP/1 timeline. |
| [SQL query builder](../packages/fang-sql/README.md) | Immutable parameterized CRUD and optional PostgreSQL adapter; driver and core remain independent. |
| [PostgreSQL migration tool](../tools/fang-migrate/README.md) | Standalone bounded additive manifest, read-only plan, explicit locked transaction apply and SHA-256 history checks. |
| [SQLx PostgreSQL adapter](../packages/fang-sqlx-postgres/README.md) | Separate read-only strict ledger preflight and explicitly authorized reviewed transactional apply; actual digest, held session lock, distinct acknowledged/unknown commit and timing outcomes; no startup apply. |
| [In-memory attachments](ATTACHMENT.md) | Recipe and specification for returning in-memory attachment responses. |
| [Middleware order in route groups](ROUTE_GROUPS.md) | Tracing middleware execution order and short-circuiting in route groups. |
| [Project standards](../AGENTS.md) | Engineering, review, and CI standards. |
| [Contributor guide](../CONTRIBUTING.md) | Branch, commit, pull request, and merge workflow. |

## Adding documentation

Add pages only to document implemented behavior, defined plans, or project rules. Keep Planned work separate from current behavior. Use Tutorials, Guides, Concepts, and Reference when implemented features justify those categories. Link substantive new pages from this index and do not add placeholders.
