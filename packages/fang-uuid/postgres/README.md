# Bind UUIDs to PostgreSQL

The experimental `fang_uuid_postgres` module connects the [UUID value](../README.md)
and [PostgreSQL driver](../../fang-postgres/README.md). It adds no transport,
entropy provider, HTTP or SQL builder. The application owns the connection,
authentication, SQL, deadlines and transaction policy.

## Use from a Rattle application

Keep the Rattle override from [MODULE.bazel](MODULE.bazel) and resolve all
three modules from the same checkout.

```starlark
bazel_dep(name = "fang_uuid", version = "0.1.0")
local_path_override(module_name = "fang_uuid", path = "path/to/packages/fang-uuid")
bazel_dep(name = "fang_postgres", version = "0.1.0")
local_path_override(module_name = "fang_postgres", path = "path/to/packages/fang-postgres")
bazel_dep(name = "fang_uuid_postgres", version = "0.1.0")
local_path_override(module_name = "fang_uuid_postgres", path = "path/to/packages/fang-uuid/postgres")
```

Add the three corresponding library labels to the application, as in the
[backend target](BUILD.bazel). On an established session, this fixed query
returns one UUID and one typed SQL NULL.

```rust
use fang_uuid::Uuid;
use fang_uuid_postgres::{bind, bind_optional, decode};

let id = Uuid::parse_str("00112233-4455-6677-8899-aabbccddeeff").unwrap();
let result = db.query("SELECT $1, $2", &[bind(id), bind_optional(None)])?;
assert_eq!(decode(&result.columns[0], &result.rows[0][0]), Ok(Some(id)));
assert_eq!(decode(&result.columns[1], &result.rows[0][1]), Ok(None));
```

The driver binds UUID parameters as OID 2950 with exactly 16 octets in
network order. All bits survive, including nil, maximum and legacy variants.
Use `bind_optional(None)` for a typed null. The nil UUID remains a value.

Pass metadata and data from the same column index. `decode` consumes neither
the column nor its owned field. `decode_ref` accepts a borrowed streaming
field during `query_each`. Both return an owned UUID, or `None` for SQL NULL.
Check row and column counts before indexing variable query results.

An unexpected OID yields `UnexpectedOid`, even for NULL. Non-UUID fields
under UUID metadata yield `UnexpectedField`, including text and 16-byte
bytea values. No fallback parsing, byte swapping or diagnostic payload is
provided. The driver rejects malformed binary widths before adapter dispatch.
The adapter performs constant-size value conversions without copying dynamic
column names or unrecognized payloads. Normal driver limits still apply.

## Verification scope

The [OID predicate](src/oid.rt) specifies exact type admission. The
`//:adapter_test` fixtures cover value identity, typed nulls, mismatched OIDs
and rejected conversions. The [backend example](tests/backend.rt), target
`//:backend_test`, uses the PostgreSQL 17.6 disposable loopback trust fixture
on port 15432. It compares binary values against server text and
`uuid_send` output and exercises streaming reads. Use only the isolated
test service on an approved Linux runner. These cases await hosted checks.
No adapter or database roundtrip theorem is claimed.
