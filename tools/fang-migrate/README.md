# Fang migration tool

`fang_migrate` is a standalone, optional Rattle tool. No part of it is built or executed by Fang applications by default. The first dialect is PostgreSQL. It accepts a bounded **additive DDL manifest**, not a directory of arbitrary SQL scripts or a general migration engine. The CLI currently requires explicit loopback trust for a controlled local database. Use the library with an existing authenticated driver session if you supply its transport. Neither variant stores credentials.

## Manifest

```text
fang-migrate-v1
1 create Books id i32
2 add Books title text
```

Files must be ASCII with LF, one space between tokens and a final newline. The header records the grammar version. Each line contains its consecutive, one-based ordinal, operation, table, column and column type. Limits are 64 KiB, 64 operations and 63 bytes per identifier. Identifiers start with an ASCII letter or underscore and may then contain digits. Each component is quoted separately and bound to the explicit `public` schema. The internal history table name is reserved. Valid types are `bool`, `i32`, `i64`, `text`, and `bytes`.

- `create` creates a table with the named nullable column. It does not infer a key, index, or column constraint.
- `add` appends one nullable column once. It does not overwrite or drop a column.
- No raw statements, data changes, destructive operations, nontransactional operations, automatic down migrations or other dialects. This is not a schema diff or a schema-drift detector.

## Run on a disposable test database

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:migrate
./bazel-bin/migrate plan --loopback-trust 15432 fang fang manifest.txt
./bazel-bin/migrate apply --loopback-trust 15432 fang fang manifest.txt
```

Run these commands from this package directory. The CLI has no implicit database or default apply mode. `plan` takes a read-only repeatable snapshot, checks history, and reports pending ordinals. It does not create metadata, apply DDL, or reserve the result. `apply` requires an idle driver session. In one transaction it acquires a nonblocking, database-scoped advisory lock, reads the committed ordered history, validates its entire prefix, runs pending DDL, and inserts records. A second cooperative writer gets `Busy`. An acknowledged commit completes the batch. A failed operation rolls back the batch; if a connection is lost at commit, reconnect and plan rather than assuming success or rollback.

The tool reconstructs a digest for each row as PostgreSQL's native SHA-256 over `fang-migrate-v1\n<exact row>\n`, sent as a typed byte parameter. It compares all 32 bytes and the ordinal against the ordered prefix in `public.__fang_migrations`. Changing a historical row, truncating the supplied manifest or corrupting a stored digest is rejected. This checksum is not a signature: an actor able to rewrite both the manifest and trusted database history is out of scope. Use a dedicated migration role and restrict table ownership; the cooperative lock is not access control. A pre-existing or changed physical schema without matching managed history can still cause DDL to fail.

## Verification

The [production policy](src/policy.rt) specifies the exact accepted next ordinal and the identifier length bound. It is not a proof of transaction isolation, SQL semantics, SHA-256, full parsing, or the database. The [fixture](tests/postgres.rt) and [hosted workflow](../../.github/workflows/fang-migrate.yml) run against isolated, digest-pinned PostgreSQL 17.6 and test repeat apply, read-only plan, history drift, contention and real DDL rollback; a separate database exercises the executable and independently compares its stored checksum. No new digest library, database extension or Fang dependency is needed.

The [hosted job](https://github.com/hvckfy/Rattle-Fang/actions/runs/51352334307/job/158650920201) passed at `f720688cb61404c10491d5217ab48535d9b3fdd3` with the tightened explicit read-committed writer isolation. The fixture starts from a repeatable-read session default.
