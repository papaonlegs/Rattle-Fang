# Fang opaque API authentication primitives (optional, 0.1.0)

This independent module provides two distinct wire profiles and a keyed lookup digest over the existing [optional crypto provider](../fang-crypto/README.md). Fang core has no dependency on it. It introduces no cryptographic algorithm, foreign declaration, HTTP middleware, session store or authorization decision.

## New token issuance

`ApiToken::generate()` uses the approved OpenSSL CSPRNG for 24 random octets (192 independent random bits if the provider meets its assumption), encoded as 32 RFC 4648 URL-safe Base64 bytes without padding and prefixed by `fat1_`. `ApiToken::parse` admits exactly those 37 bytes: correct prefix, 32 URL-safe symbols, no whitespace, standard Base64 aliases, padding, truncation or case folding. A syntactically valid token is not known to be random, issued, authenticated or authorized.

```rattle
use fang_api_auth::{ApiToken, Error, TokenDigest, TokenKey};

fn issue(key: &TokenKey) -> Result<(ApiToken, TokenDigest), Error> {
    let token = ApiToken::generate()?;
    let digest = key.digest(&token)?;
    Ok((token, digest))
}
```

Generate or import a dedicated `TokenKey` (32 to 1,024 bytes from a trusted high-entropy source; length alone does not establish entropy). The generated key is ephemeral, so persistent storage requires a caller-managed stable secret, separate from the database, JWT and webhook keys. The full 32-byte HMAC-SHA-256 digest is over the literal 24-byte domain `fang-api-auth:opaque:v1\0` followed by the exact 37-byte token spelling. This is a fixed protocol, not an algorithm selector or a password hash. Store the digest rather than the recoverable token; deliver the token to its client through a protected channel once, only after successful storage. `TokenKey::verify` uses the existing provider's full tag verification and rejects malformed digest lengths. Errors, unavailable keys or stores are not approvals. The application still needs an atomic storage/lookup and unique-digest policy, token identities, scope, expiry, user/tenant binding, revocation, key rotation and bounded rate/admission controls. There is no store in this package.

Token objects have explicit byte access but no Clone, Debug or Display. Their owned byte arrays, temporary random buffer and MAC message buffer are cleansed on drop; caller copies, compiler/allocator/provider copies and process termination prevent whole-process erasure guarantees. Do not put tokens in URLs, diagnostics, or logs. Neither a whole-call constant-time guarantee nor a cryptographic theorem is claimed.

## Explicit compatibility generation only

`LegacyCliToken::generate()` emits 24 provider-generated random bytes encoded as exactly 32 URL-safe Base64 symbols without padding or a prefix. It matches the **new** OSS Atuin CLI issuance spelling at the pinned [v18.29.0 source](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/handlers/user.rs) and [encoding helper](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-common/src/utils.rs). `parse_generated` checks only that canonical newly issued spelling; it is not an admission policy for all historical tokens or a lookup method. No complete compatibility with stored legacy tokens or Hub credentials is claimed.

In that upstream profile the [server extractor](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/router.rs) expects the exact `Token` scheme and performs an opaque raw-token lookup, not a 32-byte grammar check. The [database queries](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/db/mod.rs) and [PostgreSQL schema](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/db/postgres/migrations/20210425153800_create_sessions.sql) retain a recoverable unique token (VARCHAR(128)). Registration creates user and token atomically; password-authenticated login returns the existing stored token. A one-way HMAC cannot reconstruct that value. Do not substitute generic digest storage or the new API-token grammar for the legacy database or extractor without an explicit compatibility/security decision. A compatibility adapter preserving existing opaque lookup and recoverable storage versus a migration to new issuance/rotation on login is separate work. The two token types cannot be interchanged in this module and no database adapter or recoverable storage is provided.

## Verification scope

The four production-used [scalar contracts](src/policy.rt) specify exact profile lengths and exact RFC 4648 symbol/ordinal mappings. They do not prove the full codec loop, provider entropy, cryptographic behavior, authorization, store semantics or timing. The [pinned hosted-only workflow](../../.github/workflows/fang-api-auth.yml) checks those contracts, eight named targeted negative proofs, equivalent and restored positive controls, synthetic exhaustive 256-byte alphabet cases, finite encoding and invalid-wire cases, provider generation, full-digest negative cases and a separately built [module consumer](consumer/MODULE.bazel). An independent standard-library Python oracle consumes synthetic binary frames without echoing them, checks canonical Base64 and recomputes full HMACs. No new external oracle dependency or default Fang dependency is added. Native and consumer ledgers must exactly match the ten existing approved adapter imports; configured provider graph and consumer dynamic linkage are retained separately in both isolated and system modes. No provider or global system policy is changed. Hosted verification of this candidate remains required before integration.

[#377](https://github.com/hvckfy/Rattle-Fang/issues/377) remains open for storage/identity/expiry/scope/revocation/rotation and the distinct signed-webhook canonical framing/replay boundary. No full auth or Atuin protocol implementation is claimed.
