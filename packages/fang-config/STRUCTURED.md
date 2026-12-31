# Structured application settings

[Issue #741](https://github.com/hvckfy/Rattle-Fang/issues/741) adds an explicit `structured::parse` entry point. The [flat parser, layer merger and source resolver](README.md) keep their original contracts.

The [Atuin server settings](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/settings.rs) include metrics, database settings and a list of trusted proxy networks expressed as strings. The [Fang-Atuin synthetic client](https://github.com/hvckfy/Fang-Atuin/blob/master/fixtures/upstream-client-reference/oracle.py) uses meta, sync and daemon sections. [RattleForge](https://github.com/hvckfy/RattleForge/blob/4619a1422b8c93291a7da035fead59bb277fcddf/src/main.rt) reads explicit environment variables and validates deployment settings itself. These examples motivate named sections and string lists. Network validation, secret handling, application-specific defaults and deployment discovery stay with the caller. No application was migrated.

## Adoption

```rust
use fang_config::{structured, Value};
use fang_config::sources::{resolve, EnvNames, Kind};
use fang_config::structured::Setting;

let defaults = structured::parse(b"port=8888\nmetrics.enabled=false").unwrap();
let file = structured::parse(b"port=8000\ntrusted_proxies=[]\n[metrics]\nenabled=true").unwrap();
let combined = structured::merge(&[&defaults, &file]).unwrap();
assert!(combined.get("metrics.enabled") == Some(&Setting::Scalar(Value::Boolean(true))));
assert!(combined.get("trusted_proxies") == Some(&Setting::Strings(vec![])));

let low = defaults.root_scalars();
let high = file.root_scalars();
let names = EnvNames { prefix: "APP_", separator: "__" };
let settings = resolve(&[("port", Kind::Integer)], &low, &high, names,
    &[("APP_PORT", b"8001".as_slice())], &[]).unwrap();
assert!(settings.get("port") == Some(Value::Integer(8001)));
```

Validate all allowed paths, types and domain rules for each input first. The projection deliberately includes only root scalars, borrowing their names from the document. Resolve these in the existing defaults, file, environment, explicit order. The structured result supplies the remaining sections and lists. No automatic mapping of dots to underscores or environment names occurs.

## Grammar and bounds

- The flat UTF-8 document, comment, control byte, line ending and scalar rules apply. One header or assignment fits on one physical line. Each layer admits at most 16,384 input bytes including comments.
- A path uses one to four flat key segments, each 1–48 lowercase ASCII key bytes under the flat grammar. Dots have no surrounding whitespace. Paths include the leaf, at most 195 bytes with dots. An absolute table header uses one to three segments enclosed in square brackets. Spaces and tabs immediately inside brackets are allowed. Dotted assignments are relative to the most recent header.
- A string list contains zero to 32 double-quoted UTF-8 strings separated by commas in square brackets. Spaces, tabs and one trailing comma after a value are allowed. Each scalar string or list item is limited to 1,024 bytes. Order, duplicates and empty strings survive. The only array type is a list of strings. Quoted keys, escapes, inline tables, arrays of tables, nested lists, floats, dates, signed numbers and other TOML grammar remain unsupported.
- Each document or merge result contains at most 64 leaves plus 64 distinct named tables, including implicit parents and empty tables. A parent implied by a child header can later receive its own header once. A table established by a dotted key cannot be redeclared with a header. Leaves cannot double as tables. Repeated headers, repeated leaves, invalid types, invalid paths or excess counts reject the complete operation.
- Parse errors retain the flat error category under `Error::Parse`. Unsupported non-string array elements return `Parse(UnsupportedValue)`. Separate errors identify depth, table, item and layer limits, table redefinition, shape and type conflicts. No input text appears in diagnostics.
- Merge zero to four layers in ascending precedence. Preserve first occurrence order of leaves. Replace an existing leaf only with the same kind. A later list replaces the whole earlier list, including replacement with an empty list. Missing leaves and empty sections preserve previous values. Any conflict fails even when a later layer would overwrite it. Paths and list containers are owned. Text borrows the supplied inputs.

## Independent hosted fixture

Use Ubuntu 24.04 with the pinned module toolchain and the system CPython 3.12.3 standard-library TOML implementation. The [oracle](tests/structured.py) checks the interpreter version and compares paths, typed values and ordered list items on 41 synthetic documents. Run from this package directory.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" //:config_test
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:config_consumer //:structured_consumer
./bazel-bin/config_consumer
/usr/bin/python3 -I tests/structured.py
```

The fixture passes synthetic data as process arguments and prints test values internally. Keep real deployment data out of it. Native tests cover invalid inputs and bounds. Passing these fixtures establishes only the documented cases.
