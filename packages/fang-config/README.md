# Fang Config (optional, 0.1.0 source candidate)

See the [opt-in structured profile](STRUCTURED.md) for nested tables, dotted keys and string lists in #741.

Parse a bounded **flat TOML subset** and combine explicit configuration
sources for [#465](https://github.com/hvckfy/Rattle-Fang/issues/465).
The caller supplies complete bytes, environment pairs and typed overrides.
Only an explicit secret reader callback can initiate I/O. Fang core has no
configuration dependency. This independent module uses the pinned Rattle
standard library and adds no FFI.

## Admitted syntax

One assignment per line, with optional spaces/tabs around the key,
equals sign and value. Empty lines and comments are admitted. A comment
starts with `#` outside a quoted string and lasts to the end of its
line. A final line need not have a newline. Line endings may be LF or
CRLF, not bare CR.

```toml
# ordinary synthetic settings
mode = "demo # 1"
enabled = true
count = 17
empty = ""
```

- A root key starts with one ASCII lowercase letter (a–z) followed
  by ASCII lowercase letters, decimal digits or underscores. It is
  case-sensitive, without normalization; quoted or dotted keys,
  tables/sections, hyphens and uppercase keys are intentionally outside
  this subset.
- A value is a single double-quoted UTF-8 string, exactly `true` or
  `false`, or a canonical nonnegative decimal integer in the signed
  i64 range. Empty text and zero are valid. A positive integer cannot
  start with zero; signs, digit separators, other bases, floats,
  dates, arrays and inline tables are not admitted.
- Strings cannot contain backslashes or ASCII controls (including
  tab and DEL). They have no escape processing or multiline syntax.
  Literal `#` and `=` inside a quoted string are text. Valid TOML
  escapes, single-quoted strings and multiline strings are unsupported,
  rather than silently reinterpreted. Comments and other text must
  still be valid UTF-8; a line cannot include bare CR, NUL or other
  ASCII controls except whitespace tabs outside strings.
- Every assignment key is unique; the parser refuses duplicate keys
  and all unsupported table/dotted-key forms. It never silently
  overrides, merges or returns partial configuration.

## Exact limits

| Resource | Inclusive bound |
| --- | ---: |
| Complete input, including whitespace and comments | 16,384 bytes |
| Root assignments | 64 |
| Key | 1–48 ASCII bytes |
| Quoted text | 1,024 UTF-8 bytes (empty allowed) |
| Integer | 0–9,223,372,036,854,775,807 |

Input size is checked before UTF-8 validation. After whole-document
UTF-8 admission, each line is checked and parsed in order; duplicate
keys are refused before admitting another entry. Errors are fixed
categories only: they contain no submitted key, value, offset or text.

The returned configuration owns a bounded vector of entries and borrows
key/text slices of the supplied input. No payload string copy or
normalization is needed. The limits bound logical input/entry work,
not allocator capacity or whole-process memory. This is not a secret
store or a claim about arbitrary TOML.

```rust
use fang_config::{parse, Value};

let config = parse(b"enabled=true\ncount=17").unwrap();
assert!(config.get("enabled") == Some(Value::Boolean(true)));
assert!(config.get("count") == Some(Value::Integer(17)));
```

## Explicit typed layer precedence

`fang_config::layers::merge(&[&low, &high])` takes complete, already
parsed configurations supplied by the caller in **lowest-to-highest**
precedence order. No source is discovered or read; names such as
defaults, file, environment and CLI are application decisions, not
implicit sources in this library.

- Zero through four layers are admitted. Each layer already satisfies
  the parser's 64-entry uniqueness and value limits, for at most 256
  input entries across four layers. The effective result has at most
  64 distinct keys.
- The first occurrence determines a key's output order. A value of the
  same scalar kind from a later layer replaces the earlier value in
  that slot. Absent keys do not replace anything. Empty text, `false`
  and zero are explicit values, not absence or deletion.
- Different scalar kinds for the same key refuse the complete merge,
  even if a later layer would have replaced the conflicting value.
  There is no coercion, schema validation or silent conflict handling.
  Duplicate assignments within an individual parsed layer are already
  refused by the parser; callers must preserve each parse error, not
  replace an invalid layer with an empty one.
- The result owns only a bounded vector of entries. Keys borrow the source bytes of the
  first occurrence of that particular key; values borrow the winning layer's bytes
  where applicable. Those backing bytes must stay alive, but the
  parsed layer containers need not. No strings are copied.

```rust
use fang_config::{parse, layers::merge, Value};

let low = parse(b"label=\"demo\"\ncount=17").unwrap();
let high = parse(b"label=\"\"").unwrap();
let combined = merge(&[&low, &high]).unwrap();
assert!(combined.get("label") == Some(Value::Text("")));
assert!(combined.get("count") == Some(Value::Integer(17)));
```

This precedence profile is intentionally strict and is not a full
TOML table merge or an application setting schema. The separate
production-called layer count predicate has a scalar comparison
contract, and the same effective entry cap predicate is reused.
Neither establishes a full proof of the overlay. Synthetic native
fixtures cover order, explicit empties, conflict and duplicate refusal,
exact layer/entry bounds and long borrowed values. The public consumer
also exercises the merge interface. Fresh ordinary hosted evidence
for this additive layer slice is required.

## Resolve deployment settings

Use `sources::resolve` with a closed schema. Supply the complete parsed
defaults and file, a naming policy, raw environment pairs and typed
explicit values such as already parsed CLI options. Later sources take
precedence in that order. Use `parse(b"")` for an absent document and
`&[]` for an absent list. Never replace a failed parse with an empty layer.
All schema fields are optional. An absent key has no effect, while empty
text, zero and false override an earlier value.

```rattle
use fang_config::{parse, Value};
use fang_config::sources::{EnvNames, Kind, resolve};

let schema = [("db_port", Kind::Integer), ("label", Kind::Text), ("enabled", Kind::Boolean)];
let defaults = parse(b"db_port=8000\nenabled=true").unwrap();
let file = parse(b"db_port=8001\nlabel=\"demo\"").unwrap();
let names = EnvNames { prefix: "SERVICE_", separator: "__" };
let env = [("SERVICE_DB__PORT", b"8002".as_slice()), ("SERVICE_LABEL", b"")];
let result = resolve(&schema, &defaults, &file, names, &env, &[("enabled", Value::Boolean(false))]).unwrap();
assert!(result.get("db_port") == Some(Value::Integer(8002)));
assert!(result.get("label") == Some(Value::Text("")));
assert!(result.get("enabled") == Some(Value::Boolean(false)));
```

- Declare up to 64 distinct keys using the parser's flat key grammar.
  Each must have kind `Text`, `Boolean` or `Integer`. Unknown keys, wrong
  kinds and duplicate assignments within a source fail the entire operation.
  Even an explicit override cannot hide an earlier error.
- The prefix includes its final delimiter. It starts with an uppercase
  ASCII letter and contains 1–48 uppercase ASCII letters, digits or
  underscores. The separator contains 1–4 characters drawn from `_.-`.
  Each underscore in a flat key becomes one separator. Letters become
  uppercase. This only changes environment naming. It creates no tables.
- Unrelated environment names are ignored after charging the pair.
  Names with the selected prefix must match a field exactly. Supply at
  most 64 pairs and 16,384 combined name and value bytes, including
  unrelated pairs. Prefilter a large environment in the application.
  Boolean spellings are exactly `true` and `false`. Integers follow the
  parser's decimal rules. Raw text is literal UTF-8 up to 1,024 bytes.
  Quotes and backslashes have no special meaning outside TOML.
  ASCII control bytes and DEL fail. There is no trimming.
- Supply at most 64 typed explicit values. Their 16,384-byte budget
  counts key bytes plus text bytes, eight bytes per integer and one per
  Boolean. Integers must be nonnegative. Values follow the same text
  limits as environment pairs. The effective result preserves first
  occurrence order and borrows backing bytes from the schema and sources.
- `sources::Error` contains only fixed categories and source labels.
  The library never logs input or callback diagnostics. The caller must
  bound file reads before parsing and handle missing files deliberately.

### Opt into a secret file

Call `secret_file` explicitly, then pass the returned text as an explicit
override. This gives it precedence over the environment. A second explicit
assignment to that key is a duplicate. There is no automatic file suffix,
path discovery or file-versus-CLI tie breaker. Choose one explicit source
before invoking a reader. The library never opens a path.

```rattle
use fang_config::{parse, Value};
use fang_config::sources::{EnvNames, Kind, resolve, secret_file};

let mut buffer = [0u8; 5];
let value = secret_file("/private/example", 4, &mut buffer, |_, data| {
    data[..4].copy_from_slice(b"demo");
    Ok(4)
}).unwrap();
let empty = parse(b"").unwrap();
let names = EnvNames { prefix: "SERVICE_", separator: "__" };
let config = resolve(&[("label", Kind::Text)], &empty, &empty, names, &[], &[("label", value)]).unwrap();
assert!(config.get("label") == Some(Value::Text("demo")));
```

This example supplies a synthetic reader. A real application must authorize
the path, enforce its own directory, file type, ownership, permissions and
link policy, then fill the supplied slice until EOF or capacity. Return
the total bytes read. One short read cannot prove EOF. The callback runs
once and receives only `cap + 1` bytes of caller storage. The extra byte
detects oversize input. Caps range from 1 to 1,024 bytes. Any count above
the cap fails. An empty file is present empty text. Newlines fail the raw
text rules. The result borrows the caller's buffer, which the caller must
protect and clear after use, including on failure.

Paths must be absolute, at most 4,095 UTF-8 bytes and free of empty,
`.` and `..` components, backslashes, ASCII controls and DEL. Lexical
checks do not establish filesystem confinement. Callback errors become
`SecretRead` with no embedded path or original error.

## Verification boundary

The [package workflow](../../.github/workflows/fang-config.yml) selects
the proof-enabled library, native tests and [independent public consumer](tests/consumer.rt)
on pinned Ubuntu CI. The [flat parser run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52651787565)
covers the earlier parser slice. The new source mapping, reader callback
and precedence fixtures have no hosted result yet.

Production scalar comparisons in [bounds.rt](src/bounds.rt) and
[layer_bounds.rt](src/layer_bounds.rt) cover byte and count admission.
They do not prove grammar, duplicate detection, precedence, environment
projection, callback behavior or compatibility with other TOML parsers.
The [structured profile](STRUCTURED.md) documents its separate grammar, bounds and independent oracle.
