# fang_uuid_json

Use this optional module where an application already parses JSON with
Fang. The base UUID module has no JSON dependency.

```rust
use fang::{InputError, JsonTree};
use fang_uuid::Uuid;

fn read_user(doc: &JsonTree<'_>) -> Result<Uuid, InputError> {
    let node = doc.root().field("user")?;
    fang_uuid_json::read(&node)
}
```

Only canonical lowercase 8-4-4-4-12 strings are admitted. A plain token
borrows its bytes. Escaped text is decoded by Fang under a 218-byte raw
token ceiling, sufficient for 36 ASCII unicode escapes plus quotes.
There is no trimming or automatic case folding. A malformed UUID maps
to an invalid-value error at its original path. Resolve field absence via
`optional` before using `read_nullable` to admit an explicit JSON null.

Append to an existing `JsonBuffer` with `write(out, Some("user"), id)`
for an object member or `write(out, None, id)` for an array element.
The writer enforces its existing depth, structure and document byte limits.
The `//:adapter_test` scenarios are pending hosted execution.
