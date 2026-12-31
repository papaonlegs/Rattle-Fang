# Fang PostgreSQL secure transport

This independent optional module adds verified TLS and SCRAM-SHA-256 to [fang-postgres](../fang-postgres/README.md), using the separately reviewed [OpenSSL adapter](../fang-tls-openssl/README.md). PostgreSQL protocol framing, typed queries, connection state and pool remain in native Rattle. Nothing is added to Fang core or to the default PostgreSQL module's dependencies.

## Install from source

This package declares version 0.1.0. It is not a published registry release. Use the checked-out, independently versioned `fang_postgres_secure`, `fang_postgres`, `fang_tls_openssl` and `fang_openssl_backend` modules together (the module file uses explicit local overrides within the repository). The [shared backend](../fang-openssl-backend/README.md) defaults to a private 3.5.10 source build; a consuming root may explicitly select system mode for its entire OpenSSL graph. Hosted checks use Rattle commit `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. A separate application supplies its own module overrides for the same reviewed revisions.

An [executable integration](tests/backend.rt) constructs the configuration, runs typed queries on an authenticated session and reuses a reset pool lease. A CA file and expected peer identity are required, not optional verification switches.

## TLS read-ahead

Each connection allocates an 8 KiB input buffer by default, including during authentication. PostgreSQL collects a result in 8 KiB before it sends a TLS record, so one read usually takes a whole record. A longer row can arrive in a larger record and needs more reads. The extended pool adds at most 1 MiB of buffer payload at 128 live connections. Use `config.with_read_ahead(false)` before `connect`, `pool` or `pool_extended` to skip this allocation and read directly into the caller's slice.

The transport drains any pending plaintext first, without reading the clock. With an empty buffer it makes at most one TLS read and bypasses the buffer for requests of 8 KiB or more. Partial reads retain the original session deadline. The buffer is cleansed on drop. `Transport::tls_reads` counts calls to `TlsStream::read_with_timeout` over the connection lifetime, including authentication, EOF and errors. The counter saturates at the maximum `u64` value. Empty requests and buffered hits add zero. A TLS read can involve multiple kernel operations.

## Measure synchronization

Build `//:sync_probe` with the same provider as the secure backend test. Use the disposable TLS fixture on loopback port 15434. Pass the password file and CA file as paths. Select one operation and one reader per process.

```sh
for mode in strict controlled strict-write scoped-write prepared-write managed-write pipelined-write single batch; do
  for reader in direct buffered; do
    ./bazel-bin/sync_probe "$password_file" "$ca_file" "$mode" "$reader"
  done
done
```

Each invocation checks ten transactions on a single connection after authentication. Output columns are mode, buffering flag, exchanges, cache hits, resets, TLS reads, total elapsed microseconds and driver exchange nanoseconds. Compare like modes across readers. TLS read counts are calls into the TLS library.

| Modes | Work per transaction |
| --- | --- |
| `strict`, `controlled` | Stream and validate 100 integers with `query_each` |
| `strict-write`, `scoped-write` | Insert a typed value, verify the count and commit through the same command interface |
| `prepared-write` | `scoped-write` with one prepared insert per connection |
| `single`, `batch` | Insert 100 rows individually or in a batch with the same temporary table, validation, commit and strict reset |
| `managed-write`, `pipelined-write` | Read a count, insert a value and commit through `settle_transaction`, with BEGIN and the read in two exchanges or in one |

The scoped modes also print the parses, hits and request bytes of their registered insert to standard error.

Use only the disposable database. The typed write modes create and drop `public.fang_scoped_probe` outside the timed interval. Run one probe at a time. The [Linux workflow](../../.github/workflows/fang-postgres-secure.yml) reverses reader order in the second round and saves `sync-probe.txt` for each OpenSSL provider. Use the paired counters for diagnostics. Shared runners and a single connection cannot establish application throughput.

Run `strace -qq -c -e trace=read,write,recvfrom,sendto,recvmsg,sendmsg,poll,ppoll,setsockopt` on a separate invocation to count kernel calls. Process-wide counts include startup and teardown. Keep traced timings out of performance comparisons.

## Check database readiness before serving

Call the explicit `readiness::probe` on an existing secure pool when the application needs a startup observation. The following example, also exercised in the [disposable PostgreSQL fixture](tests/backend.rt), expects a direct login named `fang_probe` in database `fang`, owned by the separate role `fang`. Choose your own database and role names; never provision a service login using a test password.

```rust
use fang_postgres_secure::Pool;
use fang_postgres_secure::readiness::{Expectations, ProbeError, Report, TlsEvidence, probe};
use std::sync::atomic::AtomicBool;
use std::time::Duration;

fn check_database(pool: &Pool, cancelled: &AtomicBool) -> Result<Report, ProbeError> {
    let expected = Expectations::new("fang", "fang_probe", "fang_probe", TlsEvidence::Required)?
        .with_dedicated_login("fang")?;
    probe(pool, &expected, Duration::from_secs(5), cancelled)
}
```

The expected database, session role and effective role are mandatory, exact case-sensitive names of 1–63 UTF-8 bytes without NUL. The optional `with_dedicated_login` requires equal session and effective identities, an independently named database owner, a login role that is not the database owner, no superuser, CREATEROLE, CREATEDB, replication or BYPASSRLS attributes, and no direct role memberships. It does not evaluate arbitrary object ownership, object grants, application roles or application-schema privileges.

The fixed, read-only catalogue query selects the database and role identities, database owner, role predicate, positive backend PID and TLS observation for that same PID. It validates one `SELECT 1` command, exactly seven named and typed columns, one row and a synchronized idle session before and after the query. No expected value is interpolated into SQL. The PID is the server's own catalogue observation; the current driver does not expose an independent startup BackendKeyData PID for cross-checking. The connection must already have passed mandatory TLS verification and SCRAM authentication.

The role needs `SELECT` on `pg_catalog.pg_database`, `pg_catalog.pg_roles`, `pg_catalog.pg_auth_members` and `pg_catalog.pg_stat_ssl`, plus execution of `pg_catalog.current_database()`, `pg_catalog.pg_backend_pid()` and the built-in operators and casts in the query. PostgreSQL normally permits these read-only observations, including the login's own TLS state. A permission error is a refusal, not evidence of an acceptable role. `TlsEvidence::Required` refuses missing or false server-side TLS evidence. `NotRequired` allows a false observation but still queries `pg_stat_ssl` and requires catalogue access. Neither option relaxes client-side TLS verification.

The timeout, 1 nanosecond to 60 seconds, is a single monotonic budget shared by admission, secure connection startup (if needed), result query and final observation. Cancellation is cooperative at phase boundaries; it cannot interrupt a blocking checkout, TLS/SCRAM operation or query, and may not be observed before the original timeout or non-interruptible cleanup finishes. Every acquired lease is retired, including a successful one, so no additional reset query or independent reset deadline is required. Failed checkout reservations follow the existing pool refund path. The probe does not retry, warm the pool, create tables, change roles, run migrations or automatically open a listener. A `ProbeError` contains only sanitized refusal categories, not SQLSTATE, database names, role names, credentials or received rows.

### Keep the observed session

`probe` is a one-shot startup check. It takes its own checkout and retires the session on every exit. Use `readiness::verify_lease` when the application needs the checked session itself, for example to hold a known number of verified backends. It consumes a lease that you already hold, makes the same observation on it, and returns the same lease with its `Report`.

```rust
use fang_postgres_secure::Lease;
use fang_postgres_secure::readiness::verify_lease;

fn checkout_verified<'a>(pool: &'a Pool, expected: &Expectations<'_>, cancelled: &AtomicBool)
    -> Result<(Lease<'a>, Report), ProbeError> {
    let timeout = Duration::from_secs(5);
    let lease = pool.checkout(timeout).map_err(|_| ProbeError::Checkout)?;
    verify_lease(lease, expected, timeout, cancelled)
}
```

The lease must be idle. Its timeout covers the observation and starts with this call. The caller sets the checkout timeout separately. Expectations, TLS evidence, cancellation and errors are those of `probe`. Every error, including an invalid timeout, drops the lease. This closes the session and frees the slot without a reset or another checkout.

A successful lease stays exclusive and keeps its slot. `release` resets the session and returns the same backend to the pool. A drop closes it, and the next checkout opens another backend. The observation is not a [controlled read](../fang-postgres/README.md#controlled-reads-and-prepared-statements), so this lease can no longer start a scoped transaction, and its release always sends `DISCARD ALL`. The report covers this checkout only. Verify again after the next one if the policy requires it.

The application owns the serving decision and must separately check its schema, migrations, grants and policies. A successful `Report` describes only one observed session, not all other connections, future sessions, a hard real-time deadline or protection against concurrent catalogue changes.

### Measure readiness startup

The existing [secure backend workflow](../../.github/workflows/fang-postgres-secure.yml) exercises the opt-in call against a nonprivileged disposable PostgreSQL role and a single-slot TLS pool under both configured OpenSSL providers. The fixture prints five `Readiness sample=` lines per provider: disabled checkout/retirement time and exchanges, enabled checkout/probe/retirement time and exchanges, in microseconds and logical driver query exchanges respectively. The expected counts are zero and one; a separate ordinary checkout plus explicit SELECT checks that no readiness query is added automatically. These are cold-start diagnostics, not network packet counts, a throughput benchmark or a confidence interval. There is no new query on ordinary paths when the caller does not invoke the probe. Both provider jobs passed in [run 52745827855](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745827855) on exact candidate `b3a2f5ffb4dd89a9fe13864867a84512eb83af90` with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and PostgreSQL 17.6. The native tests, conditional producer and ledger checks, one-slot refusal/recovery, cancellation and transport fixtures passed. All ten startup pairs recorded zero query exchanges when disabled and one when enabled; the ordinary explicit SELECT check recorded one exchange. The table gives microsecond medians and ranges from five cold pairs per provider, with the paired enabled-minus-disabled difference.

| OpenSSL mode | Disabled (median, range) | Enabled (median, range) | Paired additional time (median, range) |
| --- | ---: | ---: | ---: |
| [System](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745827855/job/163250184567) | 4783 (4634–5086) | 6287 (5945–6894) | 1452 (1183–2100) |
| [Isolated](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745827855/job/163250185029) | 4532 (4147–6016) | 5797 (5468–6280) | 1307 (−219–2133) |

These are observed checkout/probe/retirement durations, not isolated query cost, cross-provider comparisons, statistical confidence intervals or HTTP measurements. The negative individual delta is sample variation. Both retained proof archives (`18239900697` system and `18240305086` isolated) identify the exact head, compiler and provider, with unchanged conditional imports. The results describe this candidate, not an arbitrary later revision.

## Security policy

The caller supplies a resolved socket address, expected certificate identity, trusted CA file, database, user and password. There is no plaintext fallback: the driver requires the PostgreSQL SSLRequest acceptance byte, then verifies TLS through the OpenSSL adapter, then requires a complete mutually verified SCRAM-SHA-256 exchange. A trust authentication success in place of SCRAM is rejected. Password bytes are never sent directly or included in errors.

This experimental implementation supports SCRAM-SHA-256 without channel binding, only printable ASCII usernames/passwords (to avoid incomplete SASLprep), server salt length 8–64 bytes, and iterations 4096–200000. SCRAM-SHA-256-PLUS, Unicode SASLprep, client certificates and other authentication mechanisms are not supported. The implementation uses OpenSSL's CSPRNG, SHA-256, HMAC, PBKDF2 and constant-time equality through the reviewed shared adapter; the wire state machine and base64 formatting are native Rattle. It does not claim cryptographic security or end-to-end proofs of OpenSSL. A bounded PBKDF2 call cannot be interrupted mid-call, even though its completion is checked against the startup deadline. Credentials have no Debug representation. Owned password and temporary key buffers are cleansed through OpenSSL on drop, but Rattle cannot guarantee erasure of every stack, heap or register copy; the caller retains responsibility for its own original password buffer.

`Config::new` constructs an owned configuration. `connect` starts one secure session with independent startup and operation timeouts (each 1 nanosecond to 60 seconds). `pool` owns the configuration and builds the same bounded native session pool, which verifies startup for every new connection and resets idle sessions by default. See the [audited write policy](../fang-postgres/README.md#keep-prepared-reads-across-typed-writes) for explicit exceptions. Closed or unhealthy sessions are discarded; no statement is automatically retried. The existing `pool` accepts 1–32 slots. The new explicit `pool_extended(config, capacity, operation_timeout)` accepts 1–128 (including 100) and invokes the same TLS/SCRAM connection factory and native pool transitions. It stays lazy and performs no automatic server reconfiguration; see the [capacity and resource policy](../fang-postgres/README.md#explicit-larger-pool-profile). The expanded hosted fixture is designed to hold 100 and 128 distinct verified TLS/SCRAM sessions against the disposable PostgreSQL 17.6 TLS service with 140 configured connections, observe the actual count and check saturation, reset, timeout and cleanup. The fixture uses the existing synthetic bootstrap role, not production credentials or a least-privilege claim. Hosted evidence is pending; this is a capacity test, not a latency or throughput benchmark. See the native package for query and cancellation limitations.

Secure callers can also use the native package's [scoped typed session operation interface](../fang-postgres/README.md#scoped-typed-session-operations) over either the authenticated session or its exclusive lease. The operation surface does not expose the TLS transport or transfer connection ownership. The lease closes the transport after any failed declared COMMIT and retains its charged slot until disposal. The proposed real TLS/SCRAM fixture checks the same generic repository over both owners, exact strict rollback/commit and owned result/reset/retirement behavior. Fresh hosted verification under both existing providers is required. The conditional graph checks the actual driver and own theorem/typing producers and exact linked inputs, checked Linux logic/hash identity, no fallback or unproved module, and the same ten approved foreign imports. Only scrubbed proof associations are retained in CI artifacts before fixture credentials are created. No new foreign import or authentication mechanism.

The proof-enabled build verifies Rattle code subject to the explicitly documented shared adapter's foreign-code assumptions. The hosted checks use the same pinned Rattle toolchain and a disposable PostgreSQL 17.6 service, test the published SCRAM-SHA-256 example from [RFC 7677](https://www.rfc-editor.org/rfc/rfc7677.html), malformed authentication messages, verified TLS with a test CA, wrong identity/CA/password and refusal of a server without TLS. The [exact hosted run 51143413559](https://github.com/hvckfy/Rattle-Fang/actions/runs/51143413559) at `aebda9e0892f08efb17fb5e95ff6a983b797cdd8` passed the conditional foreign verdict, SCRAM tests, real PostgreSQL 17.6 TLS/SCRAM connection and pool with security-fixed OpenSSL packages `3.0.13-0ubuntu3.18`. No production-readiness guarantee is made.

Protocol sources: [PostgreSQL SASL authentication](https://www.postgresql.org/docs/17/sasl-authentication.html), [PostgreSQL protocol message formats](https://www.postgresql.org/docs/17/protocol-message-formats.html), [RFC 5802](https://www.rfc-editor.org/rfc/rfc5802.html), [RFC 7677](https://www.rfc-editor.org/rfc/rfc7677.html).

The package is part of the repository's [Apache-2.0 licensed source](../../LICENSE).
