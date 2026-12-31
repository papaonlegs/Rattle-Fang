# MySQL and MariaDB statement plans

[Issue #743](https://github.com/hvckfy/Rattle-Fang/issues/743) adds `render_mysql` to the [driver-free builder](../README.md) and `fang_sql_mysql::execute` to this optional module. Depend on the builder, adapter and [existing verified-TLS driver](../../fang-mysql/README.md) in a consuming application. See [MODULE.bazel](MODULE.bazel) and [BUILD.bazel](BUILD.bazel) for local overrides, the pinned toolchain and the driver's ten OpenSSL imports.

```rust
use fang_sql::{Column, Compare, Id, Predicate, Statement, Table, Value, render_mysql};

let table = Table::named(Id::new("plans")?);
let id = Column::named(Id::new("id")?);
let columns = [id];
let predicates = [Predicate::Compare(id, Compare::Eq, Value::I64(5))];
let plan = render_mysql(&Statement::Select {
    table, columns: &columns, joins: &[], predicates: &predicates,
    order: &[], limit: Some(1),
})?;
assert_eq!(plan.sql(), "SELECT `id` FROM `plans` WHERE `id` = ? LIMIT ?");
assert!(plan.parameters() == &[Value::I64(5), Value::I64(1)]);
```

With a caller-owned connection, pass `&plan` to `fang_sql_mysql::execute(&mut db, &plan)`. This accepts only `MysqlPlan`. It returns the driver's ordinary `Reply` or `Error` and leaves transaction decisions to the application. Each call prepares, binds, executes and closes the statement through that driver. A reusable plan does not cache a server handle.

## Shared grammar and dialect limits

The borrowed immutable AST supports explicit projections, inner equijoins, AND-combined predicates, ordering, a bound limit, single-row inserts and guarded updates and deletes. Predicate comparisons with SQL NULL fail with `NullComparison`. Use `IsNull` or `IsNotNull`. Empty projections, empty assignment lists and unguarded updates or deletes return `InvalidShape`. Raw fragments, expressions, DDL, RETURNING, multi-row writes, upserts and arbitrary data types have no AST variant.

| Feature | MySQL and MariaDB | SQLite | PostgreSQL |
| --- | --- | --- | --- |
| Identifier delimiters | backticks | double quotes | double quotes |
| Qualified tables | database and table | main or temp and table | schema and table |
| Bind markers | anonymous `?` | anonymous `?` | numbered `$1`, `$2`, … |
| Maximum slots | 64 | 128 | 128 |
| Duplicate assignment names | ASCII case insensitive | ASCII case insensitive | exact |

Each identifier component follows the same 1–63 byte ASCII grammar. Database and table name resolution can depend on server configuration. Application authorization and schema validation remain necessary. All other [builder limits](../README.md#supported-grammar-and-limits) apply. The 65th bound value, including a final LIMIT, returns `Limit` before execution. Joins and NULL tests consume no parameters. Binding follows insert order, then update assignments before filters, or select filters before LIMIT.

Signed i64 passes directly. Booleans map to signed 0 or 1 and signed i32 widens to i64. Text and bytes borrow the original values and keep distinct wire types. Typed nulls retain the corresponding wire kind, including i64 for booleans and both integer widths. The ordinary driver owns result decoding, connection state and retirement on errors. Choose compatible column types and enforce application domain rules. Driver limits include 256 returned rows and 2 MiB of result data. There is no unsigned AST value, row mapping, migration or ORM policy in this module.

## Disposable Linux consumer

Use a fresh Linux amd64 runner with Docker, OpenSSL development headers, Bash, sudo and Python 3. No production service or supplied credentials are used. From the `fang-sql` module run the following.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:builder_test
cd mysql
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --@fang_openssl_backend//:mode=system //:adapter_test
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --@fang_openssl_backend//:mode=system //:backend_test
bash ../../fang-mysql/ci/check-verdict.sh bazel-bin/backend_test.verdict.axioms
bash tests/backend.sh
```

The [fixture](tests/backend.sh) starts the package suite's digest-pinned MySQL 8.4.13 and MariaDB 11.8.10 sequentially on loopback port 13306. It creates a private CA, short-lived accounts and isolated storage. The [consumer](tests/backend.rt) checks the authenticated server version and TLS cipher, exercises CRUD on an InnoDB temporary table, round-trips UTF-8, binary, booleans, integers and typed nulls, and checks commit and rollback. Fixture DDL uses the ordinary driver.

For a separate manual comparison run `bash tests/backend.sh --bench`. Each engine prints four paired rounds with alternating order. Render time covers 8,192 iterations of rendering an existing AST or constructing the equivalent owned SQL and descriptor vector from a fixed manual statement. Both timings include the same non-inlined check of the full SQL and ordered typed parameters and one atomic increment per iteration. The fixture checks the final count outside the timer. The compiler may still optimize construction of constant data.

Execute time covers 32 calls using a pre-rendered plan with adapter binding or the identical manually authored SQL with directly supplied typed parameters. Both use the same verified connection, server preparation, bound ID, bound limit, result and row checks. Execution excludes rendering. Divide each total nanoseconds field by its count and retain all rounds, engine versions, source SHA, flags and runner details. Loopback and TLS time can dominate. These samples cover one query shape.
