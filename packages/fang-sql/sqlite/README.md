# Execute a typed SQLite plan

## Unreleased changes

[Issue #391](https://github.com/hvckfy/Rattle-Fang/issues/391) adds the optional `fang_sql_sqlite` execution adapter for the [Fang SQL builder](../README.md). Rendering alone needs only `fang_sql`. SQLite execution uses the existing [SQLite driver](../../fang-sqlite/README.md), with no new foreign imports.

Start with the [independent consumer module](../tests/sqlite/MODULE.bazel). It pins `fang_sql`, `fang_sql_sqlite` and `fang_sqlite` to 0.1.0 via local path overrides. Adapt the paths and use the same Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1, [nightly channel](../tests/sqlite/.bazelrc) and [foreign-image settings](../tests/sqlite/BUILD.bazel). These are checkout-based modules.

```rattle
use fang_sql::{Column, Compare, Id, Predicate, Statement, Table, Value, render_sqlite};
use fang_sql_sqlite::{Output, execute_in};
use fang_sqlite::Connection;

let mut db = Connection::memory(100).unwrap();
db.execute("CREATE TABLE notes(body TEXT)", &[]).unwrap();
let table = Table::named(Id::new("notes").unwrap());
let body = Column::named(Id::new("body").unwrap());
let columns = [body];
let filters = [Predicate::Compare(body, Compare::Eq, Value::Text("O'Brien ?"))];
let plan = render_sqlite(&Statement::Select {
    table, columns: &columns, joins: &[], predicates: &filters, order: &[], limit: Some(5),
}).unwrap();
assert_eq!(plan.sql(), "SELECT \"body\" FROM \"notes\" WHERE \"body\" = ? LIMIT ?");
let mut tx = db.transaction().unwrap();
let result = execute_in(&mut tx, &plan).unwrap();
assert!(matches!(result, Output::Rows(rows) if rows.is_empty()));
tx.commit().unwrap();
```

## Binding and ownership

The public `SqlitePlan` owns its SQL and ordered descriptors. Borrowed text and byte values must outlive the plan. The builder emits each anonymous placeholder during traversal, once for each bound parameter. There is no conversion from PostgreSQL SQL, SQL sniffing, value interpolation or raw plan constructor. A `PostgresPlan` cannot be passed to this adapter. Handing SQL strings directly to a driver bypasses those type boundaries.

| AST value | Bound SQLite storage class |
| --- | --- |
| `Null(type)` | NULL, with the type annotation erased at binding |
| `Bool` | INTEGER 0 or 1 |
| `I32`, `I64` | Signed INTEGER |
| `Text` | UTF-8 TEXT, no embedded NUL |
| `Bytes` | BLOB, including arbitrary zero bytes |

The adapter copies variable data into owned driver values per execution. The [builder bounds](../README.md#supported-grammar-and-limits) apply before execution, including 128 slots, 32 KiB SQL and 256 KiB logical bound payload. The [driver limits](../../fang-sqlite/README.md#ownership-and-limits) also apply. Database affinity, constraints, collations, triggers and result types remain SQLite behavior. The builder does not check the schema or authorize names. In particular, keep database paths, schema identifiers, table and column choices under application control.

Use `execute(&mut connection, &plan)` for a single autocommit operation or `execute_in(&mut transaction, &plan)` to compose operations in an existing transaction. SELECT returns `Output::Rows` containing the driver's owned cells. INSERT, UPDATE and DELETE return `Output::Executed` on statement success, including when no row matches. Only the caller commits or rolls back. The driver reports storage errors directly. No implicit retries occur.

## Verification scope

The [builder tests](../src/tests.rt) cover both dialects, identifier rules, placeholder order, invalid writes, binary and text bounds and 128-slot updates. The [standalone consumer](../tests/sqlite/main.rt) uses an in-memory SQLite database, hostile-looking bound text, binary values, nullable updates, joins, constraint errors, rollback and commit. Hosted Linux targets are `//:builder_test` in the builder root, `//:fang_sql_sqlite` in this module and `//:sqlite_consumer` in the consumer root.

The existing [scalar contracts](../src/policy.rt) govern identifier characters and slot admission in both renderers. They do not prove complete SQL semantics, placeholder ordering across the whole AST or the SQLite engine. Hosted proof, runtime and dialect comparison results for this extension are pending.
