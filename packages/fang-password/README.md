# Fang password profile (optional, 0.1.0)

`fang_password` is a separately versioned synchronous, fixed Argon2id
password profile. It uses the existing [selected OpenSSL backend](../fang-openssl-backend/README.md)
and [randomness, equality, and cleansing adapter](../fang-tls-openssl/README.md)
without adding a cryptographic implementation, a second provider family,
or a dependency to core Fang. This first candidate slice of [#379](https://github.com/hvckfy/Rattle-Fang/issues/379)
requires exact hosted proof and compatibility verification before merge.

## Supported profile

The new-hash defaults match the pinned stock [Atuin v18.29.0 password implementation](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-server/src/db/models.rs)
and [RustCrypto Argon2 0.5.3 parameters](https://github.com/RustCrypto/password-hashes/blob/argon2-v0.5.3/argon2/src/params.rs):
[RFC 9106](https://www.rfc-editor.org/rfc/rfc9106.html) Argon2id version 0x13,
19,456 KiB (19 MiB), two passes, one lane, one execution thread, fresh
16-byte random salt and a full 32-byte digest. The public hash format is the
exact 97-byte canonical ASCII PHC form with prefix
`$argon2id$v=19$m=19456,t=2,p=1$`, 22 unpadded standard Base64 salt
characters, a separator `$`, and 43 unpadded digest characters.
The parser requires the exact prefix, count, alphabet, and zero unused
Base64 bits. It rejects all other algorithms, versions, cost values,
parametric spellings and lengths before KDF admission. No optional pepper,
associated data or algorithm selection is exposed.

This is a fixed new-hash profile, **not compatibility with an arbitrary
historical password database**. Stock Atuin verification parses the stored
algorithm/version/parameters; it is broader than its generation profile.
An operator must inventory only aggregate profile metadata without exposing
verifiers or account identities, approve bounded additional profiles if
required, and independently validate each admitted combination before any
migration. No legacy verification, automatic rehash, downgrade, or reset
policy is implemented here.

`PasswordGate::hash` generates a fresh salt and returns an owned
`PasswordHash` with `as_bytes()` for application-controlled storage.
`PasswordGate::verify` returns `Ok(true)` only when the parsed fixed
profile derives successfully and the existing OpenSSL constant-time
equality primitive matches the full digest. A wrong password returns
`Ok(false)`; malformed/unsupported input or unavailable/failed provider
returns a redacted error. The application must map these to non-enumerating
authentication responses; no exception is a successful login.

Both methods accept exact byte sequences of 0 through 1,024 bytes (including
embedded NUL and non-ASCII UTF-8 bytes); a caller's password creation and
legacy admission policy is separate. This initial byte cap is not a claim
that every historic Atuin password meets it. No plaintext or verifier is
formatted/logged by the API. The caller retains its password buffer and is
responsible for its copies, memory and erasure. Owned tags and generated
verifiers are cleansed on drop; the C shim cleanses its stack copies and
output on admitted failures. The provider may retain copies or allocate
internally; panic/process termination, allocators, caller storage and
foreign behavior prevent a whole-process zeroization claim.

## Independent admission

Create one shared gate with 1 through 8 active operations and a logical
KDF-memory budget in KiB. For example, 2 requires at least 38,912 KiB of
algorithm scratch memory:

```rattle
#![dialect(Rust)]
use fang_password::{PasswordGate, MEMORY_KIB};

fn verify_on_cpu_worker(gate: &PasswordGate, password: &[u8], stored: &[u8]) -> bool {
    gate.verify(password, stored).unwrap_or(false)
}

fn main() {
    let gate = PasswordGate::new(2, 2 * MEMORY_KIB).unwrap();
    // Share this gate among separately managed, bounded CPU workers.
}
```

The gate admits only if a slot is free. It holds a mutex for scalar
acquire/release only, not during randomness, KDF or comparison.
The private permit lives through the blocking operation and releases on
return, including error. Dropping an external waiter cannot free a slot
before the actual operation returns. Capacity exhaustion returns
`Busy`; there is no internal waiting queue, scheduler, worker pool or
hard cancellation of an active OpenSSL call. Share one gate rather than
create an unbounded number of instances. Admission is per gate, not a
process-global guarantee. The logical algorithm allotment is not process
RSS, provider allocation instrumentation or an absolute time bound.

Use an independent, finite application CPU-worker queue with request,
byte, admission, cancellation and rate-limiting policy before serving a
public login route. Do not retain Fang network workers or PostgreSQL
leases while waiting for hashing. A currently running cancelled job must
retain its permit until return; a queued cancelled job must dispose of
its owned password without invoking the provider. A full worker/queue
owner and saturation/cancellation/resource measurements remain explicit
open acceptance gates, not silently supplied by this synchronous API.

## Provider and build boundary

The public module has a direct dependency on the same canonical
`fang_openssl_backend` as all optional secure packages. A separate
external root must select the same backend identity and version once,
with the matching source overrides (see [independent consumer](consumer/MODULE.bazel)).
Default core builds do not compile or link this package. The private
pinned signed-source 3.5.10 mode is the proposed positive provider;
system OpenSSL 3.0 has no Argon2 KDF. The shim uses
[EVP_KDF Argon2id](https://docs.openssl.org/3.5/man7/EVP_KDF-ARGON2/)
with the default library context/properties and explicit parameters,
including single-thread and early cleansing. It never mutates
global thread limits or properties, loads another provider, clears
administrator policy, selects an alternate algorithm, or falls back.
Missing header support or an unavailable fetch yields `Unavailable`
on verification; new-hash randomness failure can independently yield
`Backend`. Both decline authentication. The pinned 3.0 and strict
system-policy negative fixtures do not certify FIPS or prove behavior
of every newer system provider. Inherited system policy is never bypassed.

The [native scalar contracts](src/policy.rt) specify input size,
exact PHC length, cost/active admission, reserve/release and unused
Base64-bit conditions and the Base64 alphabet mapping. [Targeted mutation probes](tests/check_policy_proofs.py)
require an accepted equivalent guard, each named semantic rejection
(not syntax or infrastructure failures), and restored positive build.
The finite codec tests exercise the production parser and encoding
boundaries; no whole PHC grammar, concurrent ownership, timing,
cryptographic strength or total erasure theorem is claimed.
The [exact conditional ledger](expected-axioms.txt) extends the existing
ten adapter assumptions by one borrowed-call KDF contract; its output,
pointer lifetime and native provider behavior are trusted, not proved.

The [dedicated hosted workflow](../../.github/workflows/fang-password.yml)
pins Rattle, Bazel and the selected OpenSSL provider. It runs the native
tests and both exact conditional verdicts, a separate module consumer, and
[CI-only RustCrypto](tests/oracle/Cargo.toml) with the locked crate
checksums in [Cargo.lock](tests/oracle/Cargo.lock). The two-direction
[synthetic PHC bridge](tests/cross_verify.py) uses captured pipes and
never logs passwords, hashes, salts or provider details; the four fixed
fixture inputs include empty, NUL/UTF-8 and the exact password byte cap.
All data is synthetic and discarded after the hosted job. No external
reference crate or Rust executable is a dependency of any Fang build or
runtime. Exact hosted results are required before claiming coexistence,
interoperability, supported-provider availability or proof acceptance.

No HTTP routes, users, sessions, tokens, authorization, KDF-worker queue,
legacy migration, general configurable Argon2 profile, JOSE, or
post-quantum claim. Issue #379 remains open for its broader gates.
