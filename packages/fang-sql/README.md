# Fang SQL builder

`fang_sql` is an optional, independently versioned Bazel module. It renders a borrowed, immutable statement description into a PostgreSQL, SQLite or MySQL plan with SQL and a separate, ordered typed parameter list. It does not open a connection. Neither this package nor a database driver is required to build Fang. The separate `fang_sql_postgres` and [`fang_sql_sqlite`](sqlite/README.md) modules execute their respective plan types using the existing [PostgreSQL](../fang-postgres/README.md) and [SQLite](../fang-sqlite/README.md) drivers.

```rust
use fang_sql::{Column, Compare, Id, Predicate, Statement, Table, Value, render_postgres};

let people = Table::named(Id::new("people")?);
let name = Column::named(Id::new("name")?);
let columns = [name];
let predicates = [Predicate::Compare(name, Compare::Eq, Value::Text("O'Brien"))];
let plan = render_postgres(&Statement::Select {
    table: people, columns: &columns, joins: &[], predicates: &predicates,
    order: &[], limit: Some(5),
})?;
assert_eq!(plan.sql(), "SELECT \"name\" FROM \"people\" WHERE \"name\" = $1 LIMIT $2");
assert!(plan.parameters() == &[Value::Text("O'Brien"), Value::I64(5)]);
```

With a database session, use `fang_sql_postgres::execute(&mut session, &plan)`. The adapter borrows variable-length data, forwards typed NULL, boolean, i32, i64, text and byte parameters, and returns the driver's result without changing transaction state itself. A plan owns its SQL and parameter descriptors; borrowed values must outlive the plan. Transactions and transport policy belong to the caller. This is query construction, not schema-level type checking.

## MySQL and MariaDB

[Issue #743](https://github.com/hvckfy/Rattle-Fang/issues/743) adds a separate `MysqlPlan` through `render_mysql`. The [optional adapter, supported types and disposable comparison](mysql/README.md) use the ordinary `fang_mysql` driver. The renderer uses backticks and up to 64 anonymous bind slots. The driver-free module keeps its original dependency graph.

## SQLite support

[Issue #391](https://github.com/hvckfy/Rattle-Fang/issues/391) adds `render_sqlite` alongside `render_postgres`. Both render the same immutable statement directly. The renderer emits anonymous `?` slots for `SqlitePlan` or numbered `$1`, `$2` slots for `PostgresPlan`. An adapter accepts only its own plan type. The [SQLite example](tests/sqlite/main.rt) uses bound parameters, joins, commit and rollback through the driver. Hosted verification remains pending.

## Supported grammar and limits

- SELECT has explicit projection, optional equi-inner joins, AND-combined value comparisons or null tests, order columns and a bound unsigned row limit.
- INSERT supports one row. UPDATE and DELETE require a nonempty predicate list; this does not guarantee that only one row matches. Duplicate assignment columns are rejected. Compare SQL NULL with `IsNull` or `IsNotNull`.
- Identifier components contain 1–63 ASCII bytes, start with a letter or underscore, and continue with letters, digits or underscore. Pass schema/table or table/column components separately. PostgreSQL and SQLite double-quote each component. MySQL uses backticks. SQLite accepts only the main and temp schema names and rejects assignment column duplicates across ASCII case variants. Identifier validation does not authorize table access.
- Bound values are never concatenated into SQL. Traversal order assigns one-based slots: insert values; update assignments then filters; select filters then limit. Null tests add no slots. No untyped NULL, raw SQL fragments or arbitrary operator text.
- Per statement: 64 projection/assignment columns, 64 predicates, eight joins, eight order keys, 128 bind slots (64 for MySQL), 32 KiB rendered SQL, 64 KiB per variable value and 256 KiB combined bound payload. Text rejects NUL; binary accepts it. Limits return errors; partial plans are not returned.
- The builder has no DDL, migrations, row decoding, associations, schema inference or outer joins. This package's `0.1.0` module version does not imply a registry release.

## Verification

The [production policy](src/policy.rt) carries exact scalar contracts for identifier byte length, initial/continuation bytes and the next positional slot or exhaustion. They do not prove the entire renderer or database engine. Unit fixtures check rendered text, parameter identity/order, invalid shapes and limits. The independent [PostgreSQL consumer](tests/postgres/main.rt) uses the published module boundaries, a real digest-pinned PostgreSQL 17.6 CI service, bound text/bytes, NULL, joins, commit and rollback. See the [package workflow](../../.github/workflows/fang-sql.yml) for targets and service isolation; isolated loopback trust is a test arrangement, not a deployment default.

The [hosted job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51349917751/job/158642622978) passed these checks at `7b5dde7b34517c32cd4de3f2f152199534673a7c`. It is evidence for that revision, not a proof of dialect portability.
