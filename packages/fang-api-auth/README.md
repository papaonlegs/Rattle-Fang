# Fang opaque API authentication primitives (optional, 0.1.0)

This independent module provides two distinct canonical wire profiles and separate full keyed lookup digests over the existing [optional crypto provider](../fang-crypto/README.md). Fang core has no dependency on it. It introduces no cryptographic algorithm, foreign declaration, HTTP middleware, session store or authorization decision.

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

## Explicit canonical CLI issuance and digest-only lookup profile

`LegacyCliToken::generate()` emits 24 provider-generated random bytes encoded as exactly 32 URL-safe Base64 symbols without padding or a prefix. It matches the **new** OSS Atuin CLI issuance spelling at the pinned [v18.29.0 source](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/handlers/user.rs) and [encoding helper](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-common/src/utils.rs). `parse_generated` checks only that canonical newly issued spelling. It is not an admission policy for all historical tokens, and parsing alone does not establish a stored session, identity or authorization. No complete compatibility with stored legacy tokens or Hub credentials is claimed.

The separate `LegacyCliTokenKey` accepts this canonical type only, exposing a distinct `LegacyCliTokenDigest` and full 32-byte HMAC-SHA-256 verification. Its fixed message is the exact 28-byte domain `fang-api-auth:legacy-cli:v1\0` followed by the exact 32-byte wire spelling (60 bytes), **not** the decoded random bytes. It neither consumes the prefix used by `ApiToken` nor reuses that digest domain. The existing `TokenKey` behavior and API-token framing remain unchanged.

```rattle
use fang_api_auth::{Error, LegacyCliToken, LegacyCliTokenDigest, LegacyCliTokenKey};

fn issue_canonical_cli(key: &LegacyCliTokenKey) -> Result<(LegacyCliToken, LegacyCliTokenDigest), Error> {
    let token = LegacyCliToken::generate()?;
    let digest = key.digest(&token)?;
    Ok((token, digest))
}
```

The example is a primitive: do not disclose the raw token until the application has atomically committed the digest and its owner/scope/expiry metadata. Do not retain token bytes for later recovery. Import a dedicated high-entropy 32–1,024-byte stable key outside the token database; generated keys are ephemeral. Key identifiers, stable availability, uniqueness, atomic lookup, revocation and rotation are application responsibilities, not a feature supplied by this package. The legacy key, CLI message and token arrays use the previously approved provider key owner and buffer cleansing. Provider failures or malformed tags must not authorize; the whole application still needs bounded admission and exact fail-closed policy.

In that upstream profile the [server extractor](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/router.rs) expects the exact `Token` scheme and performs an opaque raw-token lookup, not a 32-byte grammar check. The [database queries](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/db/mod.rs) and [PostgreSQL schema](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/db/postgres/migrations/20210425153800_create_sessions.sql) retain a recoverable unique token (VARCHAR(128)). Registration creates user and token atomically; password-authenticated login returns the existing stored token. A one-way HMAC cannot reconstruct that value. The canonical CLI digest profile supports a proposed new digest-only issuance and lookup policy; **it does not recreate stock same-token re-login**, admit the entire upstream opaque historical grammar, or migrate an existing raw-token database. Do not silently substitute either digest profile or a digest-as-raw-token for stock wire/storage behavior. Rotation on re-login would be a behavior change that requires an explicit compatibility/security decision. Existing historical credential migration and any recoverable-token policy require separate owner approval; the approved synthetic CI-only witness is not production policy. Neither typed token can be passed to the other's key operations, and no store, route, recovery, migration or authorization adapter is provided.

## Verification scope

The five production-used [scalar contracts](src/policy.rt) specify exact profile lengths, exact RFC 4648 symbol/ordinal mappings and bounded canonical CLI MAC wire offsets following the fixed domain. They do not prove the full codec loop or framing identity, provider entropy, cryptographic behavior, authorization, store semantics or timing; native and independent synthetic fixtures cover the actual fixed frame bytes and HMACs. The [pinned hosted-only workflow](../../.github/workflows/fang-api-auth.yml) checks those contracts, ten named targeted mutation proofs, both original and frame-offset equivalent and restored positive controls, synthetic exhaustive 256-byte alphabet cases, finite encoding and invalid-wire cases, provider generation, fixed CLI frame-offset and full-digest/cross-domain negative cases and a separately built [module consumer](consumer/MODULE.bazel). An independent standard-library Python oracle consumes synthetic binary frames without echoing them, checks canonical Base64 and independently recomputes both domain-separated full HMAC profiles for fixed and generated synthetic tokens. The existing fixed API digest is retained as a regression witness. No new external oracle dependency or default Fang dependency is added. Native and consumer ledgers must exactly match the ten existing approved adapter imports; configured provider graph and consumer dynamic linkage are retained separately in both isolated and system modes. No provider or global system policy is changed. Hosted verification of this candidate remains required before integration.

[#377](https://github.com/hvckfy/Rattle-Fang/issues/377) remains open for storage/identity/expiry/scope/revocation/rotation and the distinct signed-webhook canonical framing/replay boundary. No full auth or Atuin protocol implementation is claimed.
