# Fang PostgreSQL package

An optional independently versioned PostgreSQL protocol 3.0 client. The package does not depend on Fang core or add any backend dependency to it. An application can own a connection independently of its HTTP framework. This **experimental development slice** is not a production database driver.

## Current transport and limitations

The only built-in transport in this independent module is explicitly named `Connection::connect_loopback_trust`. It connects solely to 127.0.0.1, accepts only the server's AuthenticationOk response, and never handles a password. Use only a disposable local trust-authenticated server such as the hosted CI fixture. It refuses password authentication instead of silently downgrading. Do not configure production PostgreSQL for trust authentication to use this package.

The ordinary query API executes one extended-query statement with typed binary parameters, including typed NULL. Result fields recognize Boolean, int4, int8, text/varchar, bytea and UUID; unrecognized binary types remain raw bytes annotated by the column OID. Applications supply trusted SQL text and never interpolate untrusted values into it. Provide each value separately using PostgreSQL placeholders.

Transactions expose explicit begin, commit and rollback methods. ReadyForQuery reports whether the session is idle, active or failed. A SQL error retains only its SQLSTATE; a synchronized session can still be used. Invalid wire messages, limits, timeout or transport failure drop the socket. There is no automatic statement retry or reconnection; timeout or a disconnect can leave the database outcome unknown. Closing the socket is not a server-side cancellation guarantee. A bounded lazy `Pool` admits up to 32 simultaneous sessions or connection attempts through the original constructors, or up to 128 through an [explicit opt-in profile](#explicit-larger-pool-profile). `checkout` waits on a condition variable under a monotonic deadline; it never holds the mutex during network I/O. A lease is exclusive and offers the same query and transaction operations without exposing the underlying socket or session ownership. By default, `Lease::release` returns only an idle session after `DISCARD ALL` succeeds. The [controlled read policy](#controlled-reads-and-prepared-statements) is opt-in. An unreleased lease closes its socket without performing a blocking query. Active or failed sessions and reset failures are discarded. No statement is retried. A `Session<T>` accepts an independently established transport and explicit authentication state machine; these are trusted extension boundaries, not a way to silently enable plaintext remote connections. `SessionPool<T>` accepts a caller-owned connector for that transport. Only the bounded insert batch groups multiple executions. General pipelining, COPY, notifications and remote plaintext connections are unsupported. The independent [secure PostgreSQL adapter](../fang-postgres-secure/README.md) provides authenticated TLS and SCRAM-SHA-256; it does not change this native loopback-only transport. [#261](https://github.com/hvckfy/Rattle-Fang/issues/261) is complete for its scoped driver acceptance.

## Read rows without retaining a page

Use `query_each(sql, parameters, timeout, visit)` on a session or lease. The callback receives columns and a slice of `FieldRef` values for one validated row. Text, bytea and unknown types borrow the current frame. Use `into_owned()` only for fields you need to keep. The decoder reuses frame storage and stages borrowed fields on the stack. It uses eight slots for narrow rows and up to 128 for wider rows. It checks every field and the end of the frame before calling the visitor. The existing `query` API still owns all rows.

Treat callbacks as provisional. Publish the page only after success, since an error can follow the last row. A callback error closes the transport. The timeout includes callbacks but cannot interrupt them. Up to 16 callbacks for received rows can run after it expires. The call then fails with `Error::Timeout`. Success returns columns and a command tag with an empty `rows` vector. The usual 1,024-row, 128-column and 4 MiB response limits still apply.

Binary UUID uses OID 2950 and exactly 16 bytes. Pass `Parameter::Uuid(id.into_bytes())` or `Parameter::Null(Type::Uuid)`. Convert `Field::Uuid(bytes)` or `FieldRef::Uuid(bytes)` with [`Uuid::from_bytes(bytes)`](../fang-uuid/README.md). Code matching `Type`, `Parameter` or `Field` exhaustively needs a UUID arm. UUID results previously arrived as `Raw`.

## Insert a batch

Use `execute_many(sql, rows, timeout)` on an idle session or lease with 1–100 parameter slices of identical types and arity. Supply one trusted single-row `INSERT ` template without semicolons or `RETURNING`. The prefix check cannot validate SQL semantics. The driver builds the entire request within 2 MiB before sending it. One Parse and repeated Bind, Describe and Execute messages share a [single Sync](https://www.postgresql.org/docs/17/protocol-flow.html#PROTOCOL-FLOW-EXT-QUERY), deadline and response budget.

Success returns one count per input in order, either 1 or 0 for a skipped insert. A server rejection rolls back the implicit transaction. The driver returns no partial counts and waits for idle synchronization before reusing a connection. A timeout, malformed reply or disconnect can leave the outcome unknown. Never assume a retry is safe.

Use `execute_many_in_transaction(sql, rows, timeout)` after `begin()` on a session or lease. The same limits and ordered counts apply. One Sync ends the batch while the transaction remains open. Commit explicitly after validating every result. An ordinary SQL error must synchronize in the failed state and requires an explicit rollback. Incomplete counts or an unexpected final state close the transport. The convenience `commit()` requires the exact COMMIT tag and idle state and retires the transport on a failed acknowledgement.

## Settle one lease

The experimental [transaction helper](src/transaction.rt) takes an idle
lease by value and calls the application at most once. The callback borrows
only `select`, counted `execute`, batched `execute_many` and
`execute_returning`. Keep authorization, trusted single-statement SQL,
application refusals and conflict handling in the application. An ordinary
write uses the strict reset policy.

```rust
use fang_postgres::{Decision, DmlPolicy, Parameter, TransactionMode, TransactionOutcome};
use std::sync::atomic::AtomicBool;
use std::time::Duration;

const INSERT: &str = "INSERT INTO public.items VALUES ($1) ON CONFLICT DO NOTHING";
const COUNT: &str = "SELECT count(*) FROM public.items";
let wait = Duration::from_secs(2);
let stop = AtomicBool::new(false);
let lease = pool.checkout(wait)?;
let report = lease.transaction(TransactionMode::ReadCommittedWrite, wait, &stop, |tx| {
    let rows = tx.execute(INSERT, &[Parameter::I32(42)], DmlPolicy::InsertOne)?;
    if rows == 0 { return Ok(Decision::Refuse("duplicate")); }
    Ok(Decision::Commit(rows))
});
```

For cached reads, configure a dedicated pool of fresh sessions for a single
principal. Audit every template, trigger and function for session side
effects before registration. The scoped mode requires exact matching and the
existing typed write profile. It rejects unregistered templates and DELETE.

```rust
let scoped = dedicated_pool.with_controlled_reads(&[COUNT], 1)?
    .with_scoped_inserts(&[INSERT])?;
let lease = scoped.checkout(wait)?;
let report = lease.transaction(TransactionMode::ScopedReadCommittedWrite, wait, &stop, |tx| {
    let row = &[Parameter::I32(43)];
    let counts = tx.execute_many(INSERT, &[row])?;
    if counts[0] == 0 { return Ok(Decision::Refuse("duplicate")); }
    Ok(Decision::Commit(tx.select(COUNT, &[])?.rows))
});
```

* `ReadCommittedWrite`, `ReadCommittedReadOnly`, `RepeatableReadOnly` and
  `SerializableWrite` select strict mode even on a scoped pool. Only
  `ScopedReadCommittedWrite` can keep audited statements after a transaction.
  Supply uppercase SELECT, INSERT or DELETE templates with a space after the
  keyword and no semicolons. SQL prefix checks cannot enforce authorization.
* Work from BEGIN through COMMIT uses one positive timeout of at most 60
  seconds. Each exchange also observes the pool operation limit. At most
  1,024 executions are admitted, counting each row of a batch. Cancellation
  is cooperative between exchanges and before commit. Neither a blocked
  callback nor a command already in flight is interrupted. Rollback and
  reset each get a fresh pool operation timeout.
* Inspect `report.outcome` first. Only `Committed(value)` acknowledges a
  commit. `Refused(reason)`, `Cancelled` and `Failed(error)` cause rollback
  when the session is synchronized and active or failed. The first statement
  failure prevents commit even if the callback catches it. A failed declared
  commit yields `CommitUnknown(error)` and retires the transport. Reconcile
  the operation independently. Never replay it automatically.
* `report.release` separately reports cleanup or reset failure. A failed
  reset after commit does not undo that commit. `report.stats` holds final
  cumulative physical-session counters when available, including attempted
  resets. Never release a consumed lease again. An initial active lease is
  rejected and discarded without running the callback or opening a nested
  transaction. Existing lower-level methods remain available.

### Return rows from a write

`select` admits only reads, and `execute` and `execute_many` return counts.
Use `execute_returning` in a write transaction for an INSERT, UPDATE or
DELETE with `RETURNING`, or for a `WITH` whose data-modifying statements a
final SELECT reads. The policy declares the only acceptable result.

```rust
use fang_postgres::{ReturningPolicy, Type, WriteCommand};

const REAP: &str = "WITH expired AS (DELETE FROM public.sessions WHERE user_id = $1 AND NOT live
    RETURNING user_id) SELECT count(*) FROM expired";
const ADD: &str = "INSERT INTO public.sessions(user_id, digest) VALUES ($1, $2)
    ON CONFLICT DO NOTHING RETURNING id";
let report = lease.transaction(TransactionMode::ReadCommittedWrite, wait, &stop, |tx| {
    tx.execute_returning(REAP, &[Parameter::I64(user)], ReturningPolicy {
        command: WriteCommand::WithSelect, columns: &[Type::I64], minimum: 1, maximum: 1 })?;
    let added = tx.execute_returning(ADD, &[Parameter::I64(user), Parameter::Bytes(&digest)], ReturningPolicy {
        command: WriteCommand::Insert, columns: &[Type::I64], minimum: 0, maximum: 1 })?;
    if added.rows.is_empty() { return Ok(Decision::Refuse("duplicate")); }
    Ok(Decision::Commit(added.rows))
});
```

* The SQL starts with the declared uppercase keyword and a space, and has no
  semicolon. `WithSelect` also needs an uppercase INSERT, UPDATE or DELETE
  directly after an opening parenthesis. These checks catch mistakes. They
  do not parse or authorize SQL.
* `columns` lists 1–128 types in order. Cast other types in the SQL. A value
  can still be `Field::Null`. A different column count or type, or a
  command tag that does not name the command and count the received rows,
  fails with `Error::Protocol` and closes the transport.
* `minimum` and `maximum` bound the returned rows, up to 1,024. A number
  outside the range fails with `Error::Limit` after synchronization. Declare
  a minimum of zero if the application decides what a missing row means.
* Each call spends one execution of the transaction. As with every other
  failed statement, the callback cannot commit after an error.
* A read-only mode refuses the call before it sends SQL. So does
  `ScopedReadCommittedWrite`, unless the exact INSERT is registered with
  `with_scoped_inserts`. The insert then runs as an unnamed statement. It
  does not enter the read cache or make other writes eligible.

### Retire a session on refusal or failure

`transaction` returns the session to the pool after every confirmed rollback.
Use `settle_transaction` if a failure, a cancellation or a particular refusal
must also close the physical session. It takes the same arguments and sends
the same statements. The callback returns a `Settlement`.

```rust
use fang_postgres::{Disposition, Settlement};

let report = pool.checkout(wait)?.settle_transaction(TransactionMode::ReadCommittedWrite, wait, &stop, |tx| {
    let policy = tx.select("SELECT current_setting('row_security')", &[])?;
    if policy.rows != vec![vec![Field::Text(b"on".to_vec())]] { return Ok(Settlement::Retire("policy")); }
    let rows = tx.execute(INSERT, &[Parameter::I32(44)], DmlPolicy::InsertOne)?;
    if rows == 0 { return Ok(Settlement::Refuse("duplicate")); }
    Ok(Settlement::Commit(rows))
});
if report.disposition == Disposition::Retired { /* count or log it */ }
```

On a scoped pool, pass `TransactionMode::ScopedReadCommittedWrite` and use
registered templates only. The retirement rules are the same.

| End of the work | `outcome` | Rollback | Session |
| --- | --- | --- | --- |
| Acknowledged commit | `Committed` | none | returned |
| `Refuse`, no failed statement | `Refused` | yes | returned |
| `Retire` | `Refused` | yes | retired |
| `Refuse` after a failed statement | `Refused` | if synchronized | retired |
| Driver error, expired deadline | `Failed` | if synchronized | retired |
| Cancellation | `Cancelled` | if synchronized | retired |
| COMMIT without acknowledgement | `CommitUnknown` | never | retired |
| Failed rollback or reset | unchanged | not repeated | retired |

* `failure` holds the first error of BEGIN, a statement or the deadline, or
  the cancellation. A statement that the driver refuses locally counts too.
  A refusal that the callback derives from a failed statement stays in
  `outcome`. The deadline and the cancellation count when they stop a
  statement or the commit, not when a refusal follows them.
* `cleanup` is `Ok` if no transaction of this lease is left open and the
  reset, if one was due, succeeded. `Err(Error::Closed)` means that the
  transport closed before a rollback could be confirmed.
* A returned session follows the mode: `DISCARD ALL` after a strict
  transaction, no reset after a scoped one. A retired session is closed
  without a reset. Its slot is free before the call returns.
* One lease, at most one BEGIN, one callback and one COMMIT. Nothing is
  replayed. The commit path has the same exchanges and resets as `transaction`.

The [backend](tests/backend.rt) and [peer](tests/peer.rt) fixtures include
refusal with same-PID reuse and missing final synchronization. The
[comparison](tests/transaction_bench.py) takes the built
`//:transaction_bench` executable on an isolated Linux runner with over 100
available backend slots. It holds waves of 1 or 100 leases and executes
them serially. Each mode warms one wave and records 1,000 transactions.
P99 spans BEGIN through release. Client CPU includes setup, checkout, warmup
and output, excluding the server. The [PostgreSQL package job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934517)
passed at `138d5383fe201a5f723e470c9daa3877cbd1a5bf`. The separate
[paired measurements](../../benchmarks/optional/postgres.md) report
six rounds of direct and managed transactions per case on PostgreSQL 17.6.
Even the 100-connection case has only one active client.

### Start a transaction with its first read

A scoped transaction that begins with a registered read can send both in one
exchange. This opt-in saves one round trip. No measurement supports a gain in
latency or CPU yet. `settle_transaction` stays the default and the control.

```rust
let report = scoped.checkout(wait)?.settle_transaction_with_read(COUNT, &[], wait, &stop, |tx, first| {
    if first.rows != vec![vec![Field::I64(0)]] { return Ok(Settlement::Refuse("not empty")); }
    Ok(Settlement::Commit(tx.execute(INSERT, &[Parameter::I32(45)], DmlPolicy::InsertOne)?))
});
```

* The request holds the fixed BEGIN of `ScopedReadCommittedWrite`, then the
  read, then one Sync. These are two separate extended-protocol statements.
  PostgreSQL skips everything up to Sync after an error, so a failed BEGIN
  never runs the read outside a transaction.
* The callback receives the rows only after both command tags, the row count
  and the final transaction state are valid. No write is sent before that.
* The read uses the prepared reads and spends one of the 1,024 executions.
  BEGIN and the read share one operation limit and the transaction deadline.
* An error in BEGIN or in the read, a partial reply, a changed setting or an
  expired deadline closes the session. PostgreSQL then rolls back. `cleanup` is
  `Err(Error::Closed)`. Nothing is replayed.
* A cancellation during the exchange takes effect after the complete reply:
  the driver rolls back and retires the session.
* A pool without `with_scoped_inserts`, a lease that ran a strict statement
  and an unregistered read fail with `Error::InvalidInput` before any SQL.
  The rest follows the [retirement policy](#retire-a-session-on-refusal-or-failure).

[`transaction_bench.py`](tests/transaction_bench.py) compares both paths with
the arguments `pipelined mixed mixed-batch` after the executable. The
[secure probe](../fang-postgres-secure/README.md#measure-synchronization) has
the modes `managed-write` and `pipelined-write`.

## Session synchronization

Startup accepts AuthenticationOk only when its body is exactly four zero bytes and the authenticator reports completion. ParameterStatus and the optional eight-byte BackendKeyData require authentication. A second key fails. The session starts only at an idle ReadyForQuery. The caller still owns security policy and mechanism-specific stage checks.

The [driver](src/connection.rt) builds one request before taking the transport. Rejected local inputs leave the previous status and stream intact. Once sent, a normal response needs ParseComplete, BindComplete, a portal description and completion. Only RowDescription admits rows, even when it describes zero columns. Only NoData permits an empty query response. Notices and parameter updates are checked without advancing the statement. A nonfatal ErrorResponse discards the result and waits for synchronization. This can happen even after CommandComplete when a deferred constraint fails at [Sync](https://www.postgresql.org/docs/17/protocol-flow.html#PROTOCOL-FLOW-EXT-QUERY).

Only a complete ReadyForQuery with exactly one byte (`I`, `T` or `E`) permits reuse and delivery of a query SQLSTATE. A repeated error, an unexpected response after an error, or an invalid ReadyForQuery closes the session. An [ErrorResponse](https://www.postgresql.org/docs/17/protocol-error-fields.html) must include a severity (S), a five-byte SQLSTATE (C) and a nonempty UTF-8 message (M). Each field may appear only once. S must be nonempty UTF-8. With the untranslated V present, the driver classifies by V and accepts translated S. It rejects a known English severity that contradicts V, a notice level in either field, and any V outside `ERROR`, `FATAL` and `PANIC`. Without V the same three literals are the only supported S values. Only `ERROR` permits recovery. Diagnostic text is discarded. A well-formed startup error can report a SQLSTATE but never returns a session.

The [phase contracts](src/protocol.rt) check the [ordinary response table](specs/Lib.antt), startup actions, the exact severity decision, error transition, terminal outcome, and restoration of the supplied stream and status into an empty slot. [Accounting](src/accounting.rt) checks positive progress within the offered suffix, the frame and message charges, row admission and the exact remaining duration. For nondecreasing readings from one monotonic origin the remaining budget cannot increase. Interrupted calls retain the cursor. Zero counts fail with `Io`, excess counts with `Protocol`. A final time check catches late successful calls.

The [evidence matrix](../../docs/GUARANTEES.md) separates these contracts from the peer and backend checks. The driver must dispatch the actual tags and validated fields, pass the measured elapsed time from the same clock and send each request once. The transport must honor buffer and count semantics and return control. A timeout cannot interrupt arbitrary code or guarantee server cancellation.

## Strict command acknowledgements

Applications that must distinguish a synchronized command from an empty row result can opt into `Session::query_command_with_timeout(sql, parameters, expected_tag, expected_status, timeout)`. Use a trusted single SQL statement with typed Bind parameters, and the complete expected PostgreSQL command tag, including any numeric count. For example, on an authenticated idle session:

```rust
use fang_postgres::TransactionStatus;
use std::time::Duration;

let timeout = Duration::from_secs(2);
let begin = session.query_command_with_timeout(
    "BEGIN", &[], b"BEGIN", TransactionStatus::InTransaction, timeout)?;
assert_eq!(begin.command.as_slice(), b"BEGIN");
assert_eq!(begin.status, TransactionStatus::InTransaction);
let end = session.query_command_with_timeout(
    "ROLLBACK", &[], b"ROLLBACK", TransactionStatus::Idle, timeout)?;
assert_eq!(end.command.as_slice(), b"ROLLBACK");
```

The expected tag is nonempty, at most 63 bytes (the PostgreSQL 17 [completion tag buffer](https://github.com/postgres/postgres/blob/REL_17_6/src/include/tcop/cmdtag.h) includes its final NUL), starts with an uppercase ASCII letter and contains only uppercase ASCII letters, decimal digits and single internal spaces. This is a bounded token policy, not a catalog of SQL commands or SQL authorization. The requested successful ReadyForQuery state must be Idle or InTransaction; a failed transaction is reported only through the error path. Invalid local arguments are rejected without sending a request. There is no inferred command tag, SQL interpolation, automatic retry or change to ordinary `query`, `QueryResult`, `begin`, `commit`, `rollback` or pool reset behavior. The [scoped lease method](#scoped-typed-session-operations) is an additive adapter with conservative failed-COMMIT retirement.

The opt-in path uses the same protected extended-query phase decoder and deadline. It rejects RowDescription (including zero columns), DataRow, EmptyQueryResponse, a malformed or mismatched CommandComplete and extra ordinary messages before the first valid ReadyForQuery. A successful `CommandResult` contains the exact received command tag and synchronized transaction state. The terminal NoData discriminator is checked, not inferred from empty vectors. A malformed response, wrong tag or wrong successful ReadyForQuery closes the session; no replay or recovery query is sent. The method does not attempt to predict or read arbitrary bytes arriving after ReadyForQuery, which is the protocol synchronization boundary. Notices and ParameterStatus retain their ordinary validated handling.

A nonfatal ErrorResponse followed by valid ReadyForQuery can return `Error::Database` with the actual Idle, InTransaction or Failed state, including a deferred error after CommandComplete. This is not a successful command result. Inspect `transaction_status()` and explicitly roll back when appropriate. For a COMMIT without a successful acknowledgement, discard the session and resolve the outcome independently before any further application action; never infer commit, automatically retry or replay the transaction. A timeout, partial read/write, malformed/fatal response, transport failure or deadline violation retires the stream. Closing the transport does not guarantee server-side cancellation or rollback, and a caller-supplied transport must actually return control and close on drop.

`Session::query_command` and [`Session::query_dml`](#counted-dml-acknowledgements) are the same checked calls with the session's configured timeout. `Session::retire` closes the transport and sends nothing, for a caller that only borrows the session and may not use it after an unacknowledged COMMIT. It neither cancels nor rolls back work on the server. A retired session has no transaction status and sends no further PostgreSQL command. A valid call returns `Error::Closed`; local validation errors still apply.

The source adds scalar contracts for permitted response tags, tag length/equality, admissible success state and terminal acknowledgement, and a session publication/retirement contract for the checked result. They reuse the existing phase, stream and deadline contracts. The exact native [PostgreSQL package run 51709230796](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230796) and [both secure providers 51709230548](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230548) passed on the later merged #512 head `5090e84f` (master `19312757`), covering the existing command and scoped lease behavior. This is historical exact-head evidence, not fresh counted-DML or SQLx migration verification. Tracked by [#490](https://github.com/hvckfy/Rattle-Fang/issues/490), prerequisite of [#385](https://github.com/hvckfy/Rattle-Fang/issues/385).

## Scoped typed session operations

A repository that needs typed query/command work can be generic over `SessionOperations` and borrow its caller's session or exclusive lease. The interface exposes `transaction_status`, `query`, `query_with_timeout`, `query_command_with_timeout`, `begin` and `rollback`. It returns owned results; it does not expose a session reference, transport, pool slot token, ownership transfer, or a callback that can capture a session borrow. An application can choose its own implementation, but that is a trusted application boundary, not a proof of authentication or backend behavior. For example:

```rust
use fang_postgres::{Error, Parameter, QueryResult, SessionOperations};

fn find_name<S: SessionOperations>(db: &mut S, name: &str) -> Result<QueryResult, Error> {
    db.query("SELECT $1::text", &[Parameter::Text(name)])
}

// The owner controls checkout, return or disposal.
let mut lease = pool.checkout(timeout)?;
let answer = find_name(&mut lease, "hello")?;
lease.release()?;
// answer owns its result bytes, so it remains usable here.
```

The same `find_name` accepts a caller-owned `Session<T>`. The two implementations delegate directly to the existing session and lease operations. The underlying `Session<T>` remains private within `SessionLease`: an unrestricted mutable reference would permit replacement or swapping of the owned session, not merely a scoped query. No such reference is exported. A repository takes `&mut S` for the duration of synchronous work only. It must not keep the outer lease across unrelated CPU-intensive or asynchronous work. There is no API to close a pool during an operation or to cancel a server statement preemptively.

For writes use the strict command method and declare `b"COMMIT"` with expected `TransactionStatus::Idle`; the legacy inherent `commit()` convenience method is intentionally absent from the trait. The ordinary `Session` implementation retains a synchronized SQLSTATE and the caller disposes of a session after a failed COMMIT. The new `SessionLease::query_command_with_timeout` is more conservative: **any** error for the exact declared COMMIT tag closes the transport, even if PostgreSQL returned a synchronized SQLSTATE with Idle ReadyForQuery or local validation prevented a send. The lease object retains its slot charge until outer release/drop; it cannot publish that session as idle. No automatic rollback, retry or reconnect is performed. Errors for other strict commands retain normal synchronization semantics (e.g. a failed transaction is still eligible for explicit rollback). The declaration is not SQL parsing or authorization. Applications must use trusted SQL, the exact expected command tag and state, and discard the lease on any independently uncertain transaction outcome. A bare CommandComplete without ReadyForQuery is never a successful COMMIT acknowledgement.

The new [session contract](src/connection.rt) requires actual failed-declared-COMMIT retirement and unchanged session state in the other two cases. [Existing slot contracts](src/slots.rt) remain unchanged. The separate [ownership/proof gate](../../.github/workflows/fang-postgres-lease.yml) checks the real library theorem and external native verdict (actual production theorem/typing producers and inputs, exact external program theorem, checked Linux logic/hash identity, no fallback, no unproved module or declared axiom), three named production proof mutations rejected at both library and test theorem owners and equivalent/restored positives, and external compiler rejection of private session access, moving/copying, double release, use after release, release during a borrow, overlapping mutable borrows, loans and callback escape. [Native backend](tests/backend.rt), [peer](tests/peer.rt), [Fang consumer](tests/fang-consumer/app_example.rt) and [secure backend](../fang-postgres-secure/tests/backend.rt) fixtures exercise actual generic operations, strict rollback/commit, result ownership after release, failed/deferred COMMIT, no replay after incomplete acknowledgement, closed-but-charged saturation, reset and replacement. The native and both existing secure-provider jobs retain scrubbed association artifacts with exact proof producer/argument relationships; the conditional verdict retains only the ten previously approved TLS/crypto foreign imports, and evidence-checker negative controls reject detached/forged producers, inputs and proof flags. No full action environment or raw parameter file is published. These pre-counted-DML checks passed on #512 head `5090e84f`, including [native/external lease controls 51709230794](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230794), [native real backend 51709230796](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230796) and [both secure providers 51709230548](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230548). Fresh exact checks remain required after changes; these tests and scalar contracts are not a full proof of all application lifetimes, physical socket ownership, database transaction outcome or asynchronous cancellation. Tracked by [#509](https://github.com/hvckfy/Rattle-Fang/issues/509). No dependency, FFI or legacy capacity change.

## Counted DML acknowledgements

Use the strict counted extension for a trusted single INSERT or DELETE when a successful row count is not known before execution. The existing `SessionOperations` trait is unchanged. The additive `CountedSessionOperations: SessionOperations` capability is implemented by existing `Session<T>` and exclusive `SessionLease<'_, T>`, with matching inherent methods. An application-provided implementation must implement the new capability explicitly; no fallback to `query` or inferred SQL policy.

New optional package API inventory:

- `DmlPolicy::InsertOne` accepts only byte-exact `INSERT 0 0` or `INSERT 0 1`.
- `DmlPolicy::Delete { minimum: u64, maximum: u64 }` accepts only `DELETE <count>`, where the count is one to twenty ASCII decimal digits, no sign, no leading zero except the single digit zero, every prefix within `u64`, and the final count in the declared inclusive range.
- `DmlResult { affected_rows: u64, status: TransactionStatus }` owns the acknowledged count and synchronized state.
- `query_dml_with_timeout(&mut self, sql: &str, parameters: &[Parameter<'_>], policy: DmlPolicy, expected_status: TransactionStatus, timeout: Duration) -> Result<DmlResult, Error>` is the new method on the capability and both concrete owners. All original signatures, exact-tag APIs, and pool behavior remain unchanged. The root Fang API manifest intentionally excludes optional packages; this is the package's additive surface, not a root API transition.

For example, after beginning a transaction with the strict command method:

```rust
use fang_postgres::{CountedSessionOperations, DmlPolicy, DmlResult, Error, Parameter, TransactionStatus};
use std::time::Duration;

fn insert_once<S: CountedSessionOperations>(db: &mut S, id: i32) -> Result<DmlResult, Error> {
    db.query_dml_with_timeout(
        "INSERT INTO items VALUES($1) ON CONFLICT DO NOTHING",
        &[Parameter::I32(id)],
        DmlPolicy::InsertOne,
        TransactionStatus::InTransaction,
        Duration::from_secs(2),
    )
}
```

A positive result of zero indicates the admitted no-op command tag, not a database authorization or existence check. A DELETE can declare zero through `u64::MAX` or a narrower trusted range. This policy does not inspect or rewrite SQL; the application must choose the actual statement and its allowed range. No preflight count is treated as an exact DML acknowledgement. Local reversed range, Failed expected success, invalid request or timeout are rejected before sending. All successful results require genuine NoData, one canonical CommandComplete, matching ReadyForQuery (Idle or InTransaction) and the existing deadline. A zero-column RowDescription, DataRow, empty query, extra CommandComplete, malformed tag, overflow, or mismatched count or terminal state closes the session; an invalid tag is rejected before a following ordinary SQLSTATE could restore it. A genuine ordinary synchronized SQLSTATE still returns an error and may permit explicit rollback. The caller must inspect synchronized state and handle failure. A closed lease retains its real slot until disposal. An unknown outcome is never retried automatically, including in autocommit. The count does not establish that an explicit transaction committed: use the existing exact COMMIT tag with Idle. A lost or failed COMMIT is not success and must not be replayed.

The candidate supplies [pure grammar and scalar contracts](src/dml.rt) and [terminal publication contracts](src/connection.rt), with the existing phase/discriminator, stream and deadline contracts. The proposed [checked decimal fold invariant](proofs/Invariants.antt) relates the accumulated prefix value and remaining iterator to the original validated decimal count; fresh hosted proof is required. The new [hosted gate](../../.github/workflows/fang-postgres-dml.yml) requires exact configured source/contract/theorem/typing/logic/compiler/native verdict and published executable producer associations, no fallback or declared axioms, 59 malformed actual-graph controls, including correlated omissions and relabeling of pinned standard source and proof inventories and full checked-logic shell/argument identity, 28 named semantic defects rejected by both production and test theorem owners, 20 corrupt actual-log controls, both combined equivalent guards and pristine-restored uncached native tests, and byte-identical actual publication versus native verdict for all three executables. Existing session and lease controls are preserved. [Fragmented peer](tests/peer.rt) tests cover exact one-byte I/O, positive and malformed tags, genuine descriptor refusal, error at Sync and a counted command followed by lost COMMIT. The existing [real PG17.6 fixture](tests/backend.rt) and independent [Fang application](tests/fang-consumer/app_example.rt) use both direct and exclusive owners, conflict/no-op, zero/multiple deletion, rollback, strict COMMIT, reset/reuse and retirement. Fresh exact hosted results are required; the pure grammar and terminal contracts are not proofs of SQL, database effects, authentication, kernel I/O, whole wire traces or transaction durability. No new dependency or FFI, no Atuin integration or database deployment. Tracked by [#520](https://github.com/hvckfy/Rattle-Fang/issues/520).

## Pool accounting and reset

The [mutex-protected state](src/slots.rt) holds the idle sessions. Its live count is the length of that list plus leases plus outstanding connection attempts. A checkout either takes the last idle session, reserves one of the configured slots (1–32 originally, 1–128 explicitly) or waits. The same checkout deadline covers every wait, connection startup and the decision to grant the lease. The configured operation timeout can shorten the connector budget. The pool does not hold the mutex across connector calls or queries.

Each explicit release has one operation deadline covering reset I/O and return to the pool. Only a synchronized idle session can start reset. When reset is required, the [extended-query exchange](src/connection.rt) must complete with NoData, the exact [`DISCARD ALL` command tag](https://github.com/postgres/postgres/blob/REL_17_6/src/include/tcop/cmdtaglist.h#L132) and idle ReadyForQuery. An empty query response, a different command or even a zero-column row description is insufficient. Failed, late or invalid sessions close before their slot is freed. Drop sends no SQL. A lock failure fails closed. A deadline prevents late publication but cannot preempt a blocking connector, destructor or mutex acquisition.

Each reservation or lease carries a private, noncopyable permit. The [contracts and evidence](../../docs/GUARANTEES.md) cover the joint permit and slot transitions. A successful publication, refund, recycle or retirement disables its input permit. A second use leaves the counts unchanged, even if another owner still holds a slot. The Rust-dialect [wrapper](src/pool.rt) must supply the actual session state and deadline observations, return the matching permit to the same pool on every ordinary exit, and run normal destructors. The connector and authenticator are trusted to establish the session. No claim covers panic unwinding, physical socket lifetime, fairness, exact scheduling or the database's handling of a reset.

## Controlled reads and prepared statements

Keep the default strict reset for shared or unaudited workloads. Use `pool.with_controlled_reads(templates, cache_slots)` only for fresh sessions dedicated to one database principal. Register 1–64 exact static SQL strings starting with `SELECT ` and containing no semicolon. Audit the SQL, invoked functions, views and dependencies for session effects, including advisory locks and settings. The driver cannot infer safety from the prefix.

A lease that only runs registered queries through `query`, `query_with_timeout` or `query_each` may return idle without reset. Ordinary `begin()` and unregistered SQL switch to strict reset for the rest of that lease. A controlled read requires a row description, matching SELECT count and the same transaction state. A reported setting change, server error or invalid response retires the connection. No operation is replayed.

Set `cache_slots` to zero to keep unnamed statements. Values 1–16 enable a per-connection LRU keyed by SQL and ordered parameter types, including typed nulls. Hits skip Parse and still describe the portal. Eviction closes the old server statement before reusing its name. A strict reset clears the cache. PostgreSQL handles replanning. If a changed result type invalidates a prepared statement, the caller receives the error and the next checkout opens or reuses another session. Drain and recreate the pool when migrating dependencies that change the audit assumptions.

### Audited transactions

Call `lease.begin_controlled()` on a clean controlled lease. By default this sends `BEGIN READ ONLY`. Only exact registered reads may run until `lease.commit()` or `lease.rollback()`. Unregistered SQL and the generic command interfaces fail locally. A valid boundary requires its exact command tag, no rows and the expected ReadyForQuery state. A missing or ambiguous acknowledgement retires the session. Releasing an open transaction closes it.

For a dedicated writer pool, chain `with_controlled_inserts(templates)` after `with_controlled_reads`. This enables plain BEGIN and admits only 1–64 exact audited INSERT templates through `execute_many_in_transaction`. Audit triggers, defaults and functions too. The pool preserves prepared reads across a confirmed commit or rollback. The protocol cannot detect all session-local effects. Keep strict reset when these assumptions cannot be met.

### Keep prepared reads across typed writes

For repositories using `SessionOperations` and `CountedSessionOperations`, choose `with_scoped_inserts(inserts)` **instead of** `with_controlled_inserts(inserts)` after `with_controlled_reads(reads, slots)`. The dedicated pool, exact registration and audit requirements above still apply. The generic traits and the default pool keep their existing signatures.

1. Start on a clean lease with `query_command_with_timeout`. Send exactly `BEGIN ISOLATION LEVEL READ COMMITTED, READ WRITE`, no parameters, tag `BEGIN`, expected state `InTransaction`. Ordinary `begin()` still selects strict reset.
2. Run only registered reads and inserts. For one counted insert, use `query_dml_with_timeout` with `DmlPolicy::InsertOne` and `InTransaction`. Check the provisional count, including zero on a conflict. The caller still owns authorization, collision checks, cancellation and transaction-local settings. By default, only reads stay prepared.
3. Finish with the exact `COMMIT` or `ROLLBACK` command, matching tag, no parameters and expected state `Idle`. A synchronized failed insert requires rollback. A failed declared commit retires the transport even on local validation failure. Never replay a write with an unknown outcome.
4. Release only after confirmation. A lease left in a transaction closes on release or drop. Unregistered reads and writes inside a scoped transaction fail locally. An earlier strict operation makes the entire lease strict.

### Keep registered inserts prepared

A scoped pool parses every insert as an unnamed statement. Call `with_prepared_inserts(slots)` after `with_scoped_inserts` to keep 1–16 of them prepared on each connection. This opt-in applies to `execute_many`, `execute` and `query_dml_with_timeout` with a registered insert. The number of exchanges and all results stay the same. No measurement supports a gain yet. Compare both settings on your workload.

```rust
let scoped = dedicated_pool.with_controlled_reads(&[COUNT], 1)?
    .with_scoped_inserts(&[INSERT])?
    .with_prepared_inserts(1)?;
```

* The key is the exact template and the ordered parameter types, including those of typed nulls. The inserts have their own LRU and names, so they do not evict a prepared read.
* A miss closes the name, then parses it. An entry stays only after its whole batch succeeds. After an error, the next use parses again.
* A confirmed rollback keeps the entries. A strict reset clears them, and a new connection starts without any. As for prepared reads, drain and recreate the pool for a migration that changes the audited assumptions.
* `execute_returning` always parses an unnamed statement.
* `lease.insert_stats()` returns the parses, the hits and the request bytes of registered inserts for this physical session, also without this opt-in. `SettlementReport::inserts` holds the final values. Read hits stay in `SessionStats::cache_hits`.

[`transaction_bench.py`](tests/transaction_bench.py) compares the two settings with the arguments `prepared single batch mixed` after the executable. The [secure probe](../fang-postgres-secure/README.md) has the mode `prepared-write`, with `scoped-write` as its control. Both print the insert counters to standard error.

See the [typed write test](tests/backend.rt) for a commit, rollback, duplicate insert and the strict fallback. [The peer test](tests/peer.rt) drops the final ready message after a counted insert and COMMIT.

### Measure one lease

Capture `lease.stats()` after checkout and subtract its counters from the result of `lease.release_with_stats()?`. The final snapshot includes a strict reset before the connection becomes available to another caller. The counters saturate per physical session. Never subtract snapshots from unrelated checkouts.

| Counter | Scope |
| --- | --- |
| `exchanges` | Query and batch attempts after local validation, including resets and transaction boundaries |
| `exchange_ns` | Wall time in the driver from writing a request through processing the response, including row callbacks and failed exchanges |
| `cache_hits` | Binds that reuse a named statement |
| `resets` | DISCARD ALL attempts |
| `tls_reads` | Secure transport reads including startup, zero on plaintext |

Exchange time excludes checkout and request encoding. It includes client work, transport and server time. It cannot isolate PostgreSQL execution or disk latency. Adding `exchange_ns` to `SessionStats` requires updating exhaustive struct patterns and literals.

See the [backend examples](tests/backend.rt) and [paired measurements](../../benchmarks/sync/README.md).

## Explicit larger pool profile

The original `MAX_CONNECTIONS = 32`, `SessionPool::with_connector`, `Pool::loopback_trust` and secure adapter's `pool` continue to accept only capacities 1–32. There is no implicit increase in a default or existing application. The native `MAX_EXTENDED_CONNECTIONS = 128` and opt-in `SessionPool::with_extended_connector`, `Pool::loopback_trust_extended` and [secure `pool_extended`](../fang-postgres-secure/README.md) accept an explicit 1–128 capacity, including 100. The extended trust constructor is still restricted to controlled loopback; real deployments need a reviewed authenticated transport.

Both profiles initialize the same empty `Slots<T>` state, including `Vec::new()`, without pre-allocating one session per slot or establishing sockets. Checkout, admission/reservation, explicit reset, failure and normal drop use the same path. The idle vector can allocate as actual sessions are returned and retain allocation on reuse. For the reviewed TCP/TLS connector there is one connection socket for each live connected session; in-progress attempts count against the same capacity. A custom connector's extra resources, or a separately opened session, are outside that accounting. A closed session held by its lease keeps its charge until drop. The pool does not guarantee server-side cancellation, preemption, waiter fairness, a global multi-pool budget, an automatic idle eviction/reaper or a database-wide connection limit. No server setting is modified.

`Session<T>` stores an optional transport, transaction status and operation timeout. The mutex-protected idle vector stores sessions, not full result buffers. The configured cap bounds the count, not total process RSS: frame admission is 1 MiB, encoded request admission is 2 MiB and per-exchange result-byte admission is 4 MiB (also 1024 rows and 128 columns). At 128 simultaneously executing leases, the admitted result-byte budgets alone can total 512 MiB; frame/request storage, decoded values, caller-retained results, allocation overhead, TLS state, kernel buffers, other descriptors and database-worker memory are additional. Provision the process descriptor limit, database `max_connections` less reserved/admin/other application sessions, and memory for the actual workload. Size each pool across all service replicas, not merely one process.

The new [constructor contracts](src/slots.rt) preserve distinct exact legacy and extended acceptance bounds, zero initial charges and the shared live-sum invariant. Every existing transition theorem still preserves capacity, with the type ceiling generalized to 128 for the explicit profile. [Named controls](tests/check_pool_proofs.py) test legacy expansion, extended upper/old bound and zero admission, equivalent and restored source. Native fixture cases cover capacity boundaries, lazy construction, full reservation/lease/recycle/refund/retire at 32/100/128, and the same ordinary dial, late result and drop races at capacities 2/100. The [secure fixture](../fang-postgres-secure/tests/backend.rt) is designed to independently observe 100 and 128 distinct held authenticated PostgreSQL 17.6 sessions, exact capacity exhaustion, idle reset, rejection/retirement of transactions, a timed-out closed lease and eventual cleanup. Its isolated TLS service explicitly admits 140 connections with three reserved superuser slots; the test uses the existing synthetic bootstrap role, not a least-privilege production role. Both existing secure modes passed the real disposable 100/128 held-lease and cleanup fixture on [exact #512 head 5090e84f, run 51709230548](https://github.com/hvckfy/Rattle-Fang/actions/runs/51709230548). No memory ceiling, throughput or latency claim is made.

Future [#463](https://github.com/hvckfy/Rattle-Fang/issues/463) benchmark acceptance: compare 1/8/16/32/64/100/128 configured capacity on matched pinned database/server/client revisions, identical server connection/reserved limits and dataset, with admission/active/idle/reserved counts measured rather than assuming capacity means utilization. Separate cold dial/authentication from prewarmed steady-state; use identical read/write/transaction scenarios and offered concurrency at, below and above each cap, record checkout-wait and query P50/P95/P99, throughput, timeout/errors, peak actual connections and descriptors, process/client/database RSS and CPU, and repeat samples on the same host/workload. Include saturation, connection refusal and recovery without replay. Report capacity and resource costs for each profile; do not treat a sequentially acquired simultaneous-lease test as a throughput benchmark or change production database settings. Broader driver capacity and comparative benchmark work remain open.

## Using a pool in Fang

The [independent Fang application consumer](tests/fang-consumer/app_example.rt) builds the two separate modules and captures an owned pool in a handler. The handler checks out a session, uses a request-path capture as a typed Bind parameter, returns only a fixed application error if the database fails, and releases/reset the session. It is exercised against the disposable backend by the hosted workflow. A real application must use a reviewed authenticated transport rather than the test-only trust constructor.

## Limits

| Resource | Bound |
| --- | ---: |
| Incoming frame length, including its length word | 1 MiB |
| Admitted startup frames | 64 messages within 1 MiB |
| Admitted query frames | 1,152 messages within 4 MiB |
| Result rows | 1024 |
| Columns and parameters | 128 |
| SQL bytes | 64 KiB |
| Opt-in command tag | 1–63 bytes, bounded uppercase ASCII token |
| Startup identity string | 63 bytes |
| Operation and checkout timeouts | greater than zero, at most 60 s |
| Pool slots | 1–32 original constructors; 1–128 explicit extended profile |

The deadline covers all partial I/O in one operation. The driver checks it at each read or write that can wait, after every 16 rows and once more before it reports success. Bytes that the transport has already received (`Transport::read_buffered`) are taken without a check. Message admission precedes the header read. Each admitted frame is charged for its tag, length word and body before allocating the body. Rejecting a frame can cost one more five-byte header. The byte cap does not bound allocator overhead. Execute requests 1,025 rows so the client can detect a result larger than 1,024 rows.

## Build and verification

The hosted PostgreSQL package job has a 60-minute budget for cold verification, including the final core-independence build; this is an upper limit, not a measured completion time.

This module declares version 0.1.0 independently of Fang. The hosted workflow uses the official prebuilt Rattle compiler at `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, and standard Ubuntu 24.04. It validates protocol boundaries, exercises [malformed peers and deadlines](tests/peer.rt), and runs the [executable integration](tests/backend.rt) against disposable PostgreSQL 17.6 services on loopback, with the workflow pinning the observed image digest. The earlier pool results below cover a separate revision. Wider server compatibility and production readiness remain unverified.

At `906a3b28fe6330e66318fe5b3cf2025b838dbf67`, [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281851/attempts/1) checked `//:fang_postgres` and passed `//:protocol_test`. The [native job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281851/job/159107480320) accepted equivalent guards and rejected all 38 [session defects](tests/check_session_proofs.py) at their intended methods, all 14 pool defects and a missing invariant proof. The peer and backend binaries retained their verdicts. The peer checked localized errors, conflicts, invalid fields, truncation and late I/O. The server fixture returned SQLSTATE 23505 at Sync, reached idle and accepted the next query. The independent application and core build passed. The [secure adapter](https://github.com/hvckfy/Rattle-Fang/actions/runs/51485281748/attempts/1) passed with both OpenSSL providers under its existing foreign contracts.

At `a1d5cf6d176d3a1dc23d1e68b7e315f3ca6f7cf1`, the [PostgreSQL job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503339/job/159031110796) in [attempt 1](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503339/attempts/1) checked `//:fang_postgres` and passed `//:protocol_test`. Both integration binaries retained their verdict actions. The [negative controls](tests/check_pool_proofs.py) accepted an equivalent guard and rejected fourteen defects and a missing parametricity proof. The peer, real PostgreSQL 17.6 backend and independent `//:app_example` ran successfully. The [secure adapter](https://github.com/hvckfy/Rattle-Fang/actions/runs/51462503484/attempts/1) passed with both OpenSSL providers under the existing foreign-function assumptions.

The Rattle Rust dialect uses bounds checks and the proof-enabled build checks its memory-safety obligations, not a handwritten functional correctness theorem for PostgreSQL, server semantics, absence of every runtime panic, side-channel guarantees or production security. There is no foreign cryptographic dependency in this slice.

Protocol definitions come from the official [message formats](https://www.postgresql.org/docs/17/protocol-message-formats.html) and [message flow](https://www.postgresql.org/docs/17/protocol-flow.html).

The package is part of the repository's [Apache-2.0 licensed source](../../LICENSE).
