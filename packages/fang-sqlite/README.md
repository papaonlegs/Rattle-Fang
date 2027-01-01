# Fang SQLite (optional, 0.1.0)

`fang_sqlite` is a standalone, synchronous Rattle adapter over the official SQLite C engine. It does not depend on Fang core and Fang core does not link SQLite. An application can own a database connection alongside its routes; blocking disk and lock waits should not be mistaken for asynchronous request parking.

## Use

Add a `bazel_dep(name = "fang_sqlite", version = "0.1.0")` with a local override to this directory in a checkout, until a registry release exists. The consuming root must choose Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, and the same foreign-image nightly toolchain from this package's MODULE.bazel and .bazelrc. The [hosted workflow](../../.github/workflows/sqlite.yml) shows the exact `--override_module=rattle=$RATTLE_WORKSPACE` invocation and the [independent Fang consumer](tests/fang-consumer/MODULE.bazel) pins Fang 0.2.1 via local override. Link the explicit conditional foreign-contract boundary:

```starlark
rattle_binary(
    name = "app",
    deps = ["@fang_sqlite//:fang_sqlite", "@rattle//library/std"],
    cc_deps = [],
    axioms = ["fang_sqlite::ffi::*"],
    foreign_stack = 524288,
    fallback = False,
)
```

```rattle
use fang_sqlite::{Connection, Value};

let mut db = Connection::file("/trusted/application/data.db", 100)?;
db.execute("CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY, body TEXT)", &[])?;
let mut tx = db.transaction()?;
tx.execute("INSERT INTO notes(body) VALUES(?)", &[Value::Text(String::from("hello"))])?;
tx.commit()?;
let rows = db.query("SELECT id, body FROM notes WHERE body=?", &[Value::Text(String::from("hello"))])?;
```

Use `Connection::memory(busy_ms)` for a separate, ephemeral in-memory DB. The caller must trust the application SQL templates and database path, including parent directories and database contents. Do not generate SQL by interpolating user-controlled input; bind values instead. Only one statement is accepted, with optional trailing whitespace, and only anonymous `?` parameters, bound in index order. `execute` refuses result-producing statements, including RETURNING. `query` materializes rows of typed Null/Integer/Real/Text/Blob values and rejects non-read-only statements, invalid UTF-8 and over-limit results without returning partial rows. Non-finite real bind values are rejected. SQLite comparisons, affinity, collation, journaling and SQL semantics are those of SQLite, not application-level guarantees.

## Decode a typed result row

Name each column in the SELECT in the order the application expects. Wrap each returned row, not the result set. This example borrows the body from the driver's owned cells; it does not allocate another string.

```rattle
use fang_sqlite::{Row, RowError, Value};

struct Note<'a> {
    id: i64,
    body: Option<&'a str>,
}

fn read_note(cells: &[Value]) -> Result<Note<'_>, RowError> {
    let row = Row::new(cells, 2)?;
    Ok(Note { id: row.integer(0)?, body: row.nullable_text(1)? })
}
```

`Row::new` requires exactly the expected width (1 to 64 inclusive). Column indexes start at zero. Use `integer`, `real`, `text` or `blob` for a required `i64`, `f64`, `&str` or `&[u8]`; `nullable_integer`, `nullable_real`, `nullable_text` and `nullable_blob` return `Option` of the same type. Only SQL NULL becomes `None`; empty text and blobs remain present. A missing index, wrong storage class or unexpected NULL returns a `RowError`; the error carries no cell values. There is no numeric widening, text parsing or affinity conversion in the decoder. Check every row: SQLite expressions in one result column can yield different storage classes.

Use the same mapper for rows from `Connection::query` and `Transaction::query`. It changes neither parameter binding nor transaction state. The decoder sees only returned cells: it cannot check column names, an empty result's shape, swapped columns of the same class, a SQL template or an offline schema. The [package probe](tests/probe.rt) uses bound data and maps a mixed-type result within a transaction.

For repeatable mappings, the optional [row snapshot generator](tools/row-codegen/README.md) emits a typed model and decoder from a versioned, ordered list of result columns. It uses the same public accessors; it does not verify or execute SQL.

## Ownership and limits

Each connection owns one validated, non-reused numeric foreign handle (64 fixed slots process-wide, with non-wrapping generations; allocation can also fail when slots are busy). Separate connections have separate operation locks; no shared global database connection. Statement lifetime is private to one mutable borrow, all statements finalize on every return path, and closing an owned connection releases its database. Bind data is copied by SQLite; result bytes are copied into owned Rattle values before stepping. No foreign pointer or retained caller slice is exposed. A transaction exclusively borrows its connection, uses BEGIN IMMEDIATE, rolls back on drop, and commits explicitly. A failed rollback poisons the connection; closing it remains possible. SQLite automatic rollback never converts a subsequent guard operation into an autocommit write. No nested transactions, statement cache, generic SQL dialect rewriting, pooling or async API yet.

Limits: SQL 64 KiB, 128 anonymous parameters, 4 MiB aggregate bound input payload per statement, 64 result columns, 1 MiB per value (SQLite's engine length limit also bounds its encoded rows), 4096 result rows, and 4 MiB logical result charge (32 bytes per row + 48 per cell + payload bytes; not an exact allocator/RSS measurement). The SQLite VM has bounded expression/compound/trigger depth and VDBE allocation limits; each statement gets 1000 progress callbacks at intervals of 1000 VM instructions, including prepare/reprepare where SQLite invokes the callback. SQLite busy timeout is explicit, 0..5000 ms, not an absolute end-to-end wall-clock deadline. OS file I/O, lock scheduling, SQLite C allocations and database disk growth are not strictly bounded by this wrapper; do not present it as a sandbox or resource quota for arbitrary SQL or untrusted database files. Applications should impose disk quotas, permission and request admission limits separately. File opens require a writable main database; SQLite's historical read-only fallback is rejected. Path max 4095 bytes, no NUL or URI-style file: prefix, final-component symlinks rejected by SQLite's open flags; parent paths are trusted, no directory confinement claim. ATTACH, DETACH, PRAGMA, virtual table creation/removal and explicit transaction/savepoint SQL are denied; extension loading is compiled out. Defensive mode, trusted-schema off, foreign keys default on, no shared cache or double-quoted SQL string compatibility. No optional SQLite extensions enabled by this package.

## Schema changes by other sessions

SQLite prepares a statement from the schema that its connection has cached. If another connection or process changed that schema, SQLite recompiles the statement inside its first step, so `SELECT *` can return more or fewer columns than it had after prepare. This also happens when the change finished before `query` was called. See SQLite's reference for [prepared statements](https://www.sqlite.org/c3ref/prepare.html).

- `query` reads the column count when the first row is available, before it charges or allocates that row. The rows have the actual shape, and the charge covers every returned cell. The limit of 64 columns is still checked at prepare, before the first step.
- If the new shape has more than 64 columns or the table is gone, `query` returns `Error::InvalidInput`. If another session holds the lock, it returns `Error::Busy`. No rows are returned with an error.
- After the first step, `query` also refuses a width of 0 or more than 64 with `Error::InvalidData`. This check is preventive: in the tests the engine refuses such a statement before it returns a row.
- Every row has the width of the first one. The shim reads the column count again on each step and refuses a row with a different width with `Error::InvalidData`. This check is preventive too: SQLite documents [isolation](https://www.sqlite.org/isolation.html) of a started read from other connections, but not a stable column count, and no test has seen the engine change it. In the tests, a change that another session makes between two rows is refused as busy with a rollback journal, and applies to the next query in WAL mode.
- The adapter does not report that the schema changed. Name the columns in the SQL if the application depends on their number or order.

## Provenance and guarantee boundary

SQLite 3.55.0 is [public domain](https://sqlite.org/copyright.html). Upstream [release](https://sqlite.org/releaselog/3_55_0.html) and [download](https://sqlite.org/download.html) identify the exact amalgamation; no checked-in generated C source or alternate download mirror. The official archive URL is `https://sqlite.org/2026/sqlite-amalgamation-3550000.zip`, published SHA3-256 `d1ae05ff834bde94ce8d795034d3727ea12fae09711b96703539ba580b824214`; independently verified SHA256 `c3408626159420e3096ff78825648787eb92e3e1250ecbae1ea096cfeb1fd782` is enforced by Bazel. The downloaded `sqlite3.c` SHA256 is `d16663a4682aed21b2e595c68d94758b94c1efba655636093cf18f12b4c1df5a` and `sqlite3.h` SHA256 is `40f64c4288bb9ec835d5f8926bfcbb610e715af625d4041a4d82beaaa3945ed6`.

Rattle proof-enabled hosted builds use the pinned toolchain and a conditional verdict accepting exactly `fang_sqlite::ffi::*`, with fallback disabled. The C shim's numeric handle validation, slice/output discipline, safe shutdown, mutex state and SQLite's correctness are trusted assumptions at this boundary, backed by actual C and Rattle integration tests, not machine-checked SQLite theorems. SQLite, libc, pthreads, runtime/linker and OS file/lock behavior remain trusted. No claims of fully verified storage, guaranteed SQL safety for arbitrary SQL, or total time/memory bounds follow from the verdict.

The [charge arithmetic](src/charge.rt) that `query` calls for each row and value has machine-checked contracts: the exact sum within 4 MiB, at most 64 columns and at most 1 MiB per value, or a refusal. They do not prove that the column count or the value length that SQLite reports is true, or how `query` combines the steps. [Planted defects](tests/check_defects.py) in the arithmetic must make the proof fail, and a column count read before the first step must make the integration probe fail.

Dedicated Ubuntu 24.04 CI builds this isolated package, checks a real conditional verdict, runs C shim invalid/stale-handle and resource slot controls, checks [automatic recompilation](tests/reprepare_test.c) with separate sessions on one file, counts the [engine and lock calls per value](tests/cell_calls_test.c), and exercises actual SQLite database files from the proved Rattle wrapper (parameter/typing/injection, bounds, interruption, lock contention, rollback, persistence and close/reopen). A separately version-pinned Fang application consumer fixture proves and exercises a request capture bound to SQL through an owned connection, without changing ordinary Fang builds. CI also runs on relevant shared Fang API and proof changes. The [exact hosted job 158620642065](https://github.com/hvckfy/Rattle-Fang/actions/runs/51343531865/job/158620642065) on `a94255bdbd88426b2385fa1cd390a462de77166b` passed the real SQLite probe, C shim tests, and the independent Fang route consumer. Both compiled executables' actual verdicts listed all ten approved private SQLite FFI imports; the C engine, OS and file/storage correctness remain assumptions. This is historical evidence for that exact revision. The ordinary Fang build never requires SQLite.
