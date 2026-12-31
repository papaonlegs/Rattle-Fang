# Bind UUIDs in SQLite

## Unreleased changes

[Issue #464](https://github.com/hvckfy/Rattle-Fang/issues/464) adds the optional `fang_uuid_sqlite` module. It converts [UUID values](../README.md) to bound parameters and reads UUIDs from [SQLite rows](../../fang-sqlite/README.md#decode-a-typed-result-row). The pure UUID library and SQLite driver remain independently usable.

Choose one mode for each column and reuse it for writes, filters and reads.

| Mode | SQLite storage class | Required representation |
| --- | --- | --- |
| `Storage::Text` | TEXT | 36 bytes of lower-case hyphenated ASCII |
| `Storage::Blob` | BLOB | Exactly 16 network-order octets, including nil, maximum and legacy values |

For a legacy SQLx binary UUID in a non-strict column declared TEXT, choose **`Storage::Blob`**. The declared affinity alone cannot identify the stored representation. Binding the formatted text in a predicate can miss the original binary row. Use a schema that permits the selected storage class. A STRICT TEXT column cannot hold a UUID BLOB. For mixed historical data, inspect actual storage classes and choose an explicit migration policy before rewriting any row.

```rattle
use fang_sqlite::{Connection, Row};
use fang_uuid::Uuid;
use fang_uuid_sqlite::Storage;

let mut db = Connection::memory(100).unwrap();
db.execute("CREATE TABLE notes(id TEXT)", &[]).unwrap();
let id = Uuid::parse_str("00112233-4455-6677-8899-aabbccddeeff").unwrap();
let mode = Storage::Blob;
db.execute("INSERT INTO notes(id) VALUES(?)", &[mode.bind(id).unwrap()]).unwrap();
let rows = db.query("SELECT id FROM notes WHERE id=?", &[mode.bind(id).unwrap()]).unwrap();
let row = Row::new(&rows[0], 1).unwrap();
assert_eq!(mode.read(&row, 0), Ok(id));
```

## Conversion and error handling

- `bind` creates an owned driver value of 16 or 36 payload bytes. Supply it to the driver's anonymous placeholders. The caller owns SQL templates, transaction control, connections and timeouts. Bind SQL NULL separately with `fang_sqlite::Value::Null`.
- `read` and `read_nullable` borrow a materialized row and use zero-based column positions. Both require an exact storage class. Only `read_nullable` maps SQL NULL to `None`. A nil UUID remains a present value.
- `Error::Row` preserves missing-column, null and storage-class errors from the driver. `Error::Uuid` preserves length, syntax and noncanonical spelling errors. `Error::Encoding` guards UTF-8 conversion of the formatter output. Errors carry no SQL or input values. Conversion never trims, swaps bytes, guesses a representation or falls back to another parser.
- The adapter copies no arbitrary-length input before checking the UUID width. The driver has already materialized the result. Bound query projections and row counts under the [driver's limits](../../fang-sqlite/README.md#ownership-and-limits).

## Setup and fixtures

Use the [standalone module](MODULE.bazel) and [nightly channel](.bazelrc) with Bazel 9.3.1 and Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. A consuming root must provide local overrides for `fang_uuid_sqlite`, `fang_uuid` and `fang_sqlite`, each at 0.1.0, adapting checkout paths. The [binary settings](BUILD.bazel) reuse the SQLite driver's ten foreign assumptions and selected toolchain.

Hosted Linux targets are `//:fang_uuid_sqlite` and `//:roundtrip`. The [standalone consumer](tests/roundtrip.rt) uses the pinned SQLite engine in memory. It covers canonical text, direct binary storage, binary values in TEXT-affinity columns, parameter equality, wrong-mode reads, rollback, nil and maximum values, malformed cells and nullable accessors. Compilation, proof verdicts and real engine outcomes for this adapter remain unverified. The existing codec contracts do not prove schema compatibility, engine behavior or data migration safety.
