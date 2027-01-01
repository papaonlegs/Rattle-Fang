# Fang MySQL and MariaDB package

An independently versioned optional client module for the MySQL protocol 4.1 on MySQL and MariaDB. It does not depend on Fang core or add any backend dependency to it. The current bounded driver is experimental, not production-ready or a universal database abstraction.

## Evaluation and trust boundary

The separate MIT [Keratine MySQL target](https://github.com/benelog/keratine/blob/5d84eab947e4fee822792d3d63e0abb3be192a91/keratine-mysql/BUILD.bazel) is a native driver with documented live MySQL/MariaDB tests and narrow checked frame/field/row/reply properties. It also brings its own SQL adapter, RSA, SHA and TLS targets; its documented URL, plaintext/RSA and preferred TLS modes are different from Fang's explicit verified transport policy. Adopting that graph, a maintained C connector or a Rust driver would introduce independent dependency and trust/FFI review. This package implements the bounded subset directly in Rattle from the official [MySQL protocol](https://dev.mysql.com/doc/dev/mysql-server/8.4.13/page_protocol_connection_phase.html) and [MariaDB protocol documentation](https://mariadb.com/docs/server/reference/clientserver-protocol), without copying another driver.

The only connection constructor requires explicit expected server identity and CA file and uses the existing independently reviewed [OpenSSL adapter](../fang-tls-openssl/README.md) (v0.1.0, using the [shared selected provider](../fang-openssl-backend/README.md)). A protocol SSLRequest is sent before credentials; TLS 1.2/1.3 chain and SAN identity verification are mandatory, no insecure mode or fallback. Only `caching_sha2_password` accounts are supported, using the existing adapter's SHA-256 for the [specified scramble](https://dev.mysql.com/doc/dev/mysql-server/8.4.13/page_caching_sha2_authentication_exchanges.html), fast authentication or a NUL-terminated password inside verified TLS. No RSA password exchange, native SHA-1, clear-password plugin, PARSEC or other authentication plugins. MariaDB requires an explicitly enabled [caching_sha2_password migration compatibility plugin](https://mariadb.com/docs/server/reference/plugins/authentication-plugins/authentication-plugin-caching_sha2_password) available from community 11.4.9/11.8.4/12.1; the MariaDB documentation recommends PARSEC outside migration. Do not change production account policies merely to use this experimental client. MariaDB always requires full authentication; MySQL can cache authenticated values. A greeting's native-password default does not authorize that plugin; the client announces caching SHA-2 and refuses other switch requests. Credentials are not formatted or returned in errors; owned password/scramble temporary buffers are preallocated to avoid reallocating secret bytes and receive best-effort cleansing, not a proof of erasing every copy. The caller retains responsibility for its original password buffer.

## Supported API

Applications supply trusted SQL text with server-side positional `?` placeholders. Every execution uses COM_STMT_PREPARE, COM_STMT_EXECUTE with separately encoded binary values, and COM_STMT_CLOSE. No value interpolation, statement cache, multi-statements, query attributes, server cursor, bulk data, LOCAL INFILE, retry or reconnection. Supported parameters: signed/unsigned 64-bit, UTF-8 text, binary bytes and typed NULL. Binary results support signed/unsigned integer types, UTF-8 string/blob family (binary collation is bytes) and NULL; unsupported non-null date/time, decimal, floating, JSON-specific or other wire values fail rather than guess. Select explicitly supported representations if needed. Initial session charset is utf8mb4 with utf8mb4_general_ci, re-established after reset. Application-provided SQL is trusted and must not change the session character set/collation or invoke SQL that does so; this is a caller restriction rather than an enforced invariant for arbitrary SQL. Text values must be valid UTF-8. SQL and server-specific feature parity are not claimed.

```rattle
use fang_mysql::{Config, Error, Parameter, Pool, Reply};
use std::net::SocketAddr;
use std::time::Duration;

fn example(address: SocketAddr, ca_file: &str, password: &[u8]) -> Result<Reply, Error> {
    let config = Config::new(address, "db.example", ca_file, "app", "db", password)?;
    let limit = Duration::from_secs(5);
    let pool = Pool::new(config, 4, limit)?;
    let mut lease = pool.checkout(limit)?;
    let reply = lease.execute("SELECT id, label FROM items WHERE id = ?", &[Parameter::I64(42)])?;
    lease.release()?;
    Ok(reply)
}
```

Standalone `Connection::connect(&config, startup_timeout, operation_timeout)` and `Pool::new` use monotonic absolute budgets (positive, at most 60 seconds). A checkout includes admission and new-session establishment; no mutex held during I/O. Lease ownership is exclusive; explicit release of an idle session must complete COM_RESET_CONNECTION, schema reselect and charset restoration before reuse. An unreleased lease closes without a blocking query. Active/failed/reset-failed sessions are retired; a SQL error retains only its numeric code and closes the session, invalid wire or timeout also closes. A caller must not assume a timed-out write was rolled back or retry automatically. Explicit begin/commit/rollback maintain the server transaction-status bit. Changes that disable autocommit, return additional result sets or open cursors are unsupported and close the session. Closing the socket does not guarantee server-side cancellation; no arbitrary async callback claim.

| Resource | Bound |
| --- | --- |
| Single packet payload | 1 MiB; multi-fragment packets are rejected |
| Total response payload per operation (including metadata) | 2 MiB |
| SQL / parameter value / binary or text field | 64 KiB each |
| Parameters / columns / returned rows | 64 / 64 / 256 |
| Simultaneous pool sessions and reserved attempts | 1–32 |
| Startup, operation and checkout duration | >0 to 60 s |
| User/database/password | 128 / 128 / 1,024 bytes (nonempty, no NUL) |

Declared packet length and sequence are checked before allocating; parser reads and row creation are bounded, cumulative receive budget applies to prepare and execute. These logical limits exclude allocator overhead, kernel/TLS buffers and application copies. Malformed or unsupported packet shapes, additional-result/cursor status flags, and disabled autocommit fail closed; other independent server status flags are not interpreted. No statement replay or cancellation on the server is promised.

### Retired sessions and transaction status

A SQL error, transport failure, timeout, malformed reply or unexpected transaction status during an exchange retires the session. The [connection](src/client.rt) then drops its transaction status together with its channel: `is_open` and `in_transaction` both return `false`, and `begin`, `commit`, `rollback` and `execute` with valid input return `Error::Closed`. Releasing a lease of a retired session returns `Error::Closed` too, and the pool can open a replacement.

`in_transaction` is the status that the server last confirmed on an open session. After retirement, `false` means only that this client no longer has a transaction to use. It does not say whether the server committed or rolled back. If `commit` fails, for example with `Error::Timeout` or `Error::Io`, the server can have committed; check the data over a new connection before repeating the work. The client never replays a command or reconnects by itself.

Input that the client refuses before the exchange, such as an oversized parameter, `begin` inside a transaction or `commit` outside one, keeps an open session and its transaction status.

### Parameter packets

`execute` adds up the exact size of the parameter packet before it encodes a value or sends a byte. More than 64 parameters, a value above 64 KiB or a packet above 1 MiB returns `Error::Limit`. The packet size includes 10 fixed bytes. With parameters it adds one NULL bit for each, rounded up to bytes, a flag byte, two type bytes for each, and the values: 8 bytes for an integer, none for NULL, and 1, 3 or 4 length bytes before text or binary data. The client then encodes the values once, in order, into one buffer of that size.

## Build and verification

This module uses its own MODULE.bazel, version 0.1.0, the pinned Rattle 3237c1496bb7566637d2bacf51c67d8c984d4e56 and Bazel 9.3.1. Follow [the TLS adapter build](../fang-tls-openssl/README.md) for conditional foreign verdict settings; the module is not published to a registry. An independent [Fang 0.2.1 application](consumer/fixture.rt) pins core, driver, TLS and shared provider module versions explicitly and exercises a request parameter, pool lease and prepared statement through a route. The driver itself has no core dependency. A consumer target links the explicit `fang_tls_openssl::ffi::*` contracts; neither Rattle nor Fang proves OpenSSL/C, authentication-cryptographic security, the operating system, database behavior, or complete protocol/transaction/pool invariants. No new FFI is introduced. [Two contracts](src/size.rt) prove the size of one length-encoded value and each bounded addition to the packet size, and `execute` calls both functions. They do not prove the sum over all parameters or the encoded bytes, which exact-byte tests cover. [Isolated defects](tests/check_size_proofs.py) must fail these contracts. Native parser/driver checks and finite malformed-input tests are complementary evidence, not a complete functional proof.

The [hosted workflow](../../.github/workflows/fang-mysql.yml) checks both the backend and independent consumer verdicts against the exact ten reviewed imports and runs the same [backend fixture](tests/backend.rt) against separate approved exact Linux amd64 official MySQL image tag 8.4.13.1 (server 8.4.13) and MariaDB 11.8.10 container images. Images are CI-only GPLv2 server programs; no linked server code or project/runtime dependency. Before it starts the container, each job runs a [client](tests/peer.rt) against a [scripted TLS server](tests/peer.py) that fails one step of a transaction for each session: a server error, a lost connection, no reply, a malformed reply or a contradictory transaction status. It checks the retired state, the exact requests and that the client sends nothing more. The test creates a disposable verified-CA TLS configuration and checks wrong identity/CA/password, a plaintext capability refusal with a local peer, actual TLS cipher, binary typed parameters/NULLs, transactions, error retirement, timeout, exact bounded pool behavior and reset with charset restoration, plus the independent application. The [exact hosted run 51342036249](https://github.com/hvckfy/Rattle-Fang/actions/runs/51342036249) on `79b35a10ca43b5ccdf17d1bc1d533316ad07c202` passed both [MySQL](https://github.com/hvckfy/Rattle-Fang/actions/runs/51342036249/job/158615511191) and [MariaDB](https://github.com/hvckfy/Rattle-Fang/actions/runs/51342036249/job/158615510673) jobs, including the native protocol test target, explicit conditional foreign verdict for the backend executable and separate Fang application, and actual service interactions described above. The real MySQL server reports 8.4.13 and the MariaDB server reports 11.8.10-MariaDB-ubu2404. Both jobs used the pinned security-fixed OpenSSL packages `3.0.13-0ubuntu3.18`. The images are exact amd64 digests, independently configured in each job:

- `mysql:8.4.13.1@sha256:5f6879400661ce93f2d9080c9855cb8b3e2a65b1a509986abb21e78f44268b00`
- `mariadb:11.8.10-noble@sha256:8ae188b3e7aef0a748fdaa35dbb6274e3c5ebbc0b21a33aca97077f8d52143a5`

Actual service results include wrong certificate identity/CA/password, valid authenticated connection and cipher, typed prepared parameters and NULLs, transaction commit/rollback, deadline retirement, pool exhaustion and reuse/reset including charset restoration, active transaction abandonment and the independent Fang route. These are bounded interoperability checks only, not universal compatibility or native end-to-end cryptographic proofs. Later revisions require exact-head verification.
