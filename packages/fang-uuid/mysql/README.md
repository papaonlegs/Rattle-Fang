# Store UUIDs in MySQL BINARY(16)

`fang_uuid_mysql` 0.1.0 is a separate experimental adapter for
[fang_uuid](../README.md) and [fang_mysql](../../fang-mysql/README.md)
0.1.0. Use the same checkout of both modules. This target adds no driver
dependency to the UUID codec or to Fang's default build.

Choose a `BINARY(16)` column with unswapped network-order octets. Bind a
borrowed UUID to a prepared statement. For a database connection `db`
and a table `items(id BINARY(16))`, a round trip looks like this.

```rattle
use fang_mysql::{Connection, Error, Reply};
use fang_uuid::Uuid;
use fang_uuid_mysql::{bind, decode};

fn roundtrip(db: &mut Connection, id: &Uuid) -> Result<(), Error> {
    db.execute("INSERT INTO items (id) VALUES (?)", &[bind(id)])?;
    let result = db.execute("SELECT id FROM items WHERE id = ?", &[bind(id)])?;
    let Reply::Rows(set) = result else { return Err(Error::Protocol); };
    if set.rows.len() != 1 { return Err(Error::Protocol); }
    let stored = decode(&set.columns[0], &set.rows[0][0]).map_err(|_| Error::Protocol)?;
    if stored != Some(*id) { return Err(Error::Protocol); }
    Ok(())
}
```

- `bind(&id)` and `bind_optional(Some(&id))` borrow exactly 16 bytes
  until execution. `bind_optional(None)` sends a typed binary NULL.
  Every bit pattern, including nil, maximum, legacy variants and embedded
  zero bytes, is preserved. No text conversion or field swapping occurs.
- Pair `Column` and `Value` from the same result index. `decode` requires
  a fixed string wire type (254), binary collation (63) and no unsigned flag.
  It accepts SQL NULL or exactly 16 binary bytes and returns an owned
  `Option<Uuid>`. Errors distinguish column metadata, value representation
  and byte length without carrying query text or data.
- The driver discards declared column width. Verify the schema separately.
  In particular, NULL carries no payload width, and a 16-byte stored value
  cannot reveal whether another writer originally supplied fewer bytes.
  Require all writers to supply the full unswapped layout. Avoid casts,
  swapped UUID functions and projections that hide original storage.
  Text, BLOB and VARBINARY fields are outside this adapter.

## Build and evidence

Use the [module overrides](MODULE.bazel) for this checkout, Bazel 9.3.1
and Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. The library
target is `//:fang_uuid_mysql`. The standalone test and consumer retain
the [driver's existing TLS imports](../../fang-mysql/ci/check-verdict.sh).
The two scalar contracts cover the wire type and collation comparisons.
They do not prove the schema, connection, storage or end-to-end round trip.

`//:adapter_test` covers binary identity, typed NULL and malformed fields.
The [backend consumer](tests/backend.rt) targets the driver's disposable
verified-TLS MySQL 8.4.13 and MariaDB 11.8.10 fixtures. For an approved
remote run, build `//:backend_test` and pass the fixture password file,
CA file and expected server version prefix, in that order. It uses
`127.0.0.1:13306`, verifies the identity `localhost`, and uses the
`fang` user and database. It requires temporary table permission. It
compares stored hexadecimal bytes against independent literals and
exercises wrong widths, text, variable binary fields and NULL.
This adapter has no hosted verdict or backend result yet.
