# Protected digest-only session-store observations

**Candidate source slice for #386; not a released package or a
database/session implementation.** This module uses the generic
`fang_session` lifecycle package merged in #540 and the existing
`fang_api_auth` typed digests and `fang_postgres` counted operation types.
The [dependency roster](ci/dependency-roster.json) pins the merged lifecycle
and provider inputs from `f70b6f570f7e798e04aa18d544b4a60d7c736b43`,
the TLS client from `553336e5154ebbeecfcc51225a39e95b9e5cbbf0` and the
PostgreSQL driver from `836bf97f6da49b5ce0d194f046859406c8d29f1d`. The default
Fang runtime, root module, package inventory and release gates are unchanged.

## Boundary

The first candidate backend projection is deliberately narrow: one explicitly
configured stable authoritative key ID per profile, positive numeric
PostgreSQL bigint tenant/account IDs, nonnegative signed epoch and verifier
revision, signed absolute time/count bounds, and a full typed keyed digest
for one of the existing canonical issuance profiles. The profile type and
domain sit in the existing token package, not in a raw byte-array trait.

`DigestSelector::api` requires a borrowed `TokenDigest`;
`DigestSelector::legacy_cli` requires a borrowed `LegacyCliTokenDigest`.
Neither accepts a raw `ApiToken`, raw `LegacyCliToken`, raw bytes, nor the
other profile's digest. This matters because the canonical CLI bearer and its
full digest are both 32 bytes. There is no constructor from stored bytes, no
provider key import, no raw-token recovery, no arbitrary digest trait, no
implicit historic parsing, and no Debug/Display of the selector. The
application keeps its fresh raw token separately and never passes it here.
The key ID is a nonsecret configuration label; caller-owned configuration
must bind the actual authoritative dedicated high-entropy key and profile.
No multi-key search, rotation, cross-profile fallback, or key material is
implemented here.

The projection's typed PostgreSQL parameter arrays are the only explicit
digest byte boundary. They permit a later concrete adapter to bind exactly
one typed digest (not a raw bearer) plus explicit numeric metadata without
interpolating it into SQL. A caller can inspect its own parameter arrays; do
not misrepresent this as secrecy from the caller or an authorization to run
arbitrary statements. No SQL statement is executed by this package.

- `AccountScope`, `CredentialStamp`, `RetainedCounts` and
  `ClockObservation` are caller-supplied scalar snapshots, not proof of
  their database/clock/credential provenance. A stamp carries both epoch and
  separate exact verifier revision; the code compares both and the scope.
  An actual password-verification completion is established externally by
  the credential coordinator. A count and time observation also carry scope
  to reject accidental cross-account composition.
- `PgSessionPolicy` wraps the existing lifecycle `SessionPolicy` and uses
  its prospective reserve/expiry plan. Signed range conversion is checked;
  a lifetime that fits unsigned arithmetic but exceeds PostgreSQL bigint
  refuses rather than silently narrowing. A `ProspectiveIssue`
  contains only a borrowed typed digest and prospective nonsecret metadata.
  The proposed binding must match the explicitly supplied current profile
  and configured key ID; this is still an application observation, not proof
  of the actual provider-key/configuration provenance.
  It cannot be made from raw bytes or constructed directly by a consumer.
  It is not a reservation, durable receipt, authentication, user principal
  or permission to respond. Existing lifecycle predicates are not copied.
- A `ClockObservation` refuses a negative stored floor, backwards sample
  or out-of-bigint sample. This is only a comparison and proposed new floor,
  not a clock read or persisted watermark. A concrete adapter has to persist
  the actual same-account floor under its lock, including an expired
  matched session denial, so a later clock rollback cannot revive it.
- `CleanupPlan` accepts only positive explicit bounded selection under
  consistent retained counts (selected <= batch <= 1024, selected <= account
  <= total). The existing `DmlPolicy::Delete` gets exactly the selected count
  as minimum and maximum. After an in-transaction exact `DmlResult`, it
  reports a prospective count update in that same transaction; it never
  publishes/refunds capacity. Logical revoke, client disconnect, rollback
  or uncertain commit cannot free a charge.
- `matches_insert_observation` requires exactly one reported row plus
  InTransaction. The existing InsertOne grammar admits zero; zero is not
  successful issue. `matches_commit_observation` checks only the exact
  COMMIT tag and Idle state. A publicly constructible driver observation
  can be fabricated. These functions deliberately do not create an
  authoritative receipt from such values. Concrete secure session leases,
  strict counted DML and the strict actual COMMIT command with expected tag
  and state are required in the next implementation lane.

## Explicit row projection

This is a fixed candidate SELECT **projection**, not a database schema,
migration, or an Atuin-specific table. The later reviewed SQL may choose its
own schema but must expose these exact ordered aliases/OIDs:

| alias | PostgreSQL type | OID |
|---|---|---:|
| session_profile | int4 | 23 |
| key_id | int8 | 20 |
| token_digest | bytea | 17 |
| tenant_id | int8 | 20 |
| account_id | int8 | 20 |
| issued_at_seconds | int8 | 20 |
| expires_at_seconds | int8 | 20 |
| issued_limit_seconds | int8 | 20 |
| credential_epoch | int8 | 20 |
| revoked | bool | 16 |

The parameter discriminator is 1 for API V1 and 2 for canonical CLI V1
within this candidate projection only, not a released on-disk contract.
Lookup bindings are exactly profile, numeric key ID, full digest.
Prospective insert bindings extend those three with tenant, account, issued,
expiry, retained issuance bound, epoch and revoked=false. They are
borrowed driver parameter values, never SQL or a committed receipt.

`decode_projected_session` refuses mismatched aliases/OIDs, wrong
CommandComplete tag, duplicate/extra/truncated rows, nulls or wrong
field kinds, negative time/identity/key/epoch, invalid retained issuance
window, wrong profile/key/scope, wrong digest length or wrong digest.
SELECT 0 with the exact projection is the only empty result.
The full equal-length digest match uses the existing OpenSSL constant-time
provider function, not an invented crypto implementation. The returned
observation retains only scope and the existing lifecycle metadata, not
digest bytes. There is no raw bearer/key argument.

The expected scope must be obtained from the independently chosen actual
locked account and authoritative final re-read, never inferred from an
unlocked hint. The driver query result is a publicly constructible
observation, not a cryptographic receipt. Eligibility checks the explicitly supplied active profile/key configuration,
scope and clock observation, then delegates epoch/revocation/time-window eligibility
to `fang_session`. It grants no principal. The adapter must independently
bind actual selected metadata, key configuration, existing clock floor
and validated identity in the transaction; any sensitive write must
revalidate scope, digest and epoch in the same actual transaction.

## Next concrete store implementation (separate review)

No connections, transaction driver calls, database credential storage,
DDL, automatic migration, Atuin schema, HTTP/cookie/session middleware,
raw-token store, Redis authority/cache, or default dependency is added here.
This package contains no new FFI symbols. Its optional runtime dependencies
are the existing reviewed token/lifecycle/driver/provider modules. The
conditional hosted native/consumer binaries must retain exactly the
existing ten Fang TLS/OpenSSL imports and axioms of the token profile,
with explicit no-fallback and no additional trust.

A later fixed schema and concrete secure PostgreSQL session lease must
perform actual scoped issuance, lookup, revoke, cleanup, and password
change atomic with all affected revocations. It must choose and review a
real trusted clock and durable watermark, strict catalog identity, unique
profile/key/digest index and account/tenant relationship, charge budget
and exact row counts. Global retained capacity before account before session
locks is the order for issuance/physical refund. A password/revocation
transaction that marks only must never take global after account; physical
refund instead follows the same global-before-account order. Verify the
credential outside the DB lease, then lock and re-read exact revision/epoch
and scope; no blind retry or raw token response after unknown commit.
Revoke/expire/undelivered/unknown rows remain charged until a confirmed
scoped physical cleanup. No independent postcommit Redis invalidate,
same-token reuse, raw bearer recovery, stock schema reinterpretation, or
forced eviction. Signed epoch exhaustion refuses, never wraps or resets.

## Evidence required before publishing

This candidate source has seven scalar contracts with production-called
relations (signed representability, retained consistency, scope, credential
version, clock, exact row count, prospective refund). Native and consumer
orchestration is not proved as a transaction, concurrency, clock,
authentication, crypto, or complete lifecycle theorem.

Eleven native tests and an independent 905-row fixed synthetic consumer
oracle exercise range/shape/scope/digest/eligibility and counted command
observations. The negative compile-only fixtures check typed digest
boundaries, nonfabricatable observation/issue fields and borrow lifetime.
The source mutation manifest has 20 distinct semantic variants and two
equivalent rewrites for future actual dual-owner proof rejection/acceptance.

These are unexecuted fixtures. The dedicated path-scoped hosted workflow
and source checkers are pinned to the actual merged lifecycle and await
independent review and fresh hosted results. The historical native test
identifier mentioning V7 retains the same lifecycle semantics; the merged
#540 scalar policy differs from that reviewed semantic source only in its
AnTT contract layout. The live conditional proof graph, strict diagnostic
parser, exact native verdict/publication/image and test-list binding,
independent oracle and original artifacts must all succeed before any
published implementation or merge claim. See [CI acceptance](ci/ACCEPTANCE.md).
No local build/test/benchmark, no hosted proof claim, and no claim that #386
or the broader session/password change/Atuin path is complete.
