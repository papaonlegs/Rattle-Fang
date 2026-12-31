# Incremental SHA-256

Depend explicitly on `@fang_crypto//sha256:fang_sha256`. The original
one-shot `sha256` remains available for inputs up to 1 MiB. For streaming,
set a total budget, feed a chunk after each successful read, and call
`finish` only after a clean EOF. For a known length compare `bytes()`
with the expected length first. Drop on cancellation or truncated input.

```rust
use fang_sha256::{Error, Sha256};

fn digest(chunks: &[&[u8]]) -> Result<[u8; 32], Error> {
    let mut state = Sha256::new(5 * 1024 * 1024 * 1024u64)?;
    for chunk in chunks { state.update(chunk)?; }
    state.finish()
}
```

The upper bound is 2^61 − 1 bytes, with up to 1 MiB per update. A zero
budget admits the empty message. Empty updates are valid until closure.
Only successful updates advance the counter. Finishing, a size error
or a provider failure closes the state. Later operations return `Closed`.
The unkeyed result is 32 binary bytes. Use a trusted reference digest.
Authentication, key management and signatures are outside this API.

## Provider boundary

The opt-in bridge uses the pinned [OpenSSL EVP digest API](https://docs.openssl.org/3.5/man3/EVP_DigestInit/).
The registry has 256 generation-checked slots per linked provider instance.
An exhausted registry or failed context allocation returns `Provider`.
Each context has one owner. A mutex serializes registry metadata only.
No input pointers survive a call. No full-message buffer is retained.
Finalization consumes the context and initializes exactly one digest on
success. Drop releases an abandoned context. On process termination the
destructor may never run.

The [foreign imports](expected-axioms.txt) include four additional functions
for this target alone. Provider, registry, ABI and cleanup remain assumptions.
Maintainer review and hosted verification are pending. The separate
`//sha256:sha256_test` target includes empty, abc, million-a, provider parity,
chunk partition, rejection and stale-handle cases. No timing claims.
