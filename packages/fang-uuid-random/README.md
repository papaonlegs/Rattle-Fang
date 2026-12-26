# Optional random UUIDv7 adapter

This optional module is a follow-up to the pure `fang_uuid` value
package. It depends only on that package, the already-available
`fang_tls_openssl` public `random_fill` API, and its existing
canonical OpenSSL backend/toolchain selection. It adds no production FFI or new
provider. Do not select it in default Fang builds.

The reusable pure UUID value codec is merged via [#474](https://github.com/hvckfy/Rattle-Fang/pull/474)
at `e2577c1e10220dd829b68f4d5c889ea4f6fe5eea`.
The explicit pure UUIDv7 layout was merged in [#482](https://github.com/hvckfy/Rattle-Fang/pull/482)
at `0e77ecb4f1a8e188b51df8637f2ac56166e602f5`. The
[exact pure candidate checks](https://github.com/hvckfy/Rattle-Fang/actions/runs/51533349361)
passed for head `92f883be101bed9b5637e6db2892a43f353ee46a`
against base `0fbff190e7d5467b26b9a2769f5cf5106a9a9961`:
ten native groups, 381 independent UUIDv7 field/timestamp cases,
12 old and 12 new semantic defect rejections with both equivalent and
restored-original controls. That is evidence for the pure value
prerequisite only, not for this adapter's new obligations.

The separate adapter module reuses the existing canonical backend and
pinned Rust toolchain, including the existing nightly-channel build
setting. Consumers select `isolated` (the established default provider
selection) or `system` explicitly as a consuming-root build setting,
never both. There is no implicit provider dependency in the pure value
module and no v4 generation here.

Use the separate `fang_uuid_random` 0.1.0 module only where generation is
needed. It is an unreleased checkout-based package, not a bundled Fang
or registry dependency. For an external consuming root, follow the
[standalone example module](consumer/MODULE.bazel) and [nightly setting](consumer/.bazelrc):
pin the adapter, `fang_uuid`, `fang_tls_openssl` and canonical backend at
the same compatible Fang revision and select one backend. The root
controls overrides and the pinned Rattle/toolchain versions. The
optional CI-only fault target is private to the separate consumer
workspace; normal users do not build or link it.

`generate_at(unix_ms)` requires a caller-supplied unsigned Unix millisecond
clock sample. A caller must reject negative, unavailable, invalid or
overflowed time instead of clamping, wrapping or substituting the current
time. The function checks the maximum timestamp before invoking entropy,
requires one successful provider fill of ten octets, retains the low four
bits of the first octet and low six bits of the third along with every
other bit, and calls the checked pure layout. For an ideal uniform
independent 80-bit sample, this fixed projection retains 74 uniform
independent bits; entropy quality and real provider operation are trusted
external properties, not proven by Rattle. No random bytes or provider
diagnostics are logged. Failed provider calls expose no UUID, including
a partial-fill failure, and do not fall back, retry silently or fabricate
randomness.

This is random UUIDv7, not a monotonic generator, clock policy service or
credential. It does not imply collision-freedom, uniqueness across clocks
or processes, secure authorization, nor a globally sorted identifier
sequence.

The production projection candidate specifies the exact retained field
bits and their bounds. Native fixtures cover actual provider successes
(structural fields only), a private injected partial-fill failure and a
rejection-before-provider-access control, a deterministic RFC A.6 projection,
and all 80 input bit positions (74 retained, six discarded). The independent
consumer exercises the public generation path at zero, interior and
maximum timestamps and an invalid timestamp. The path-scoped hosted
workflow requires the existing ten imported foreign axioms exactly, on
the native test harness and both independent consumers. The hosted
[proof-chain checker](ci/check-verdict.py) binds the production projection
and test contracts, theorem, linked theorem/typing and verdict producers
and actual artifact inputs, including the complete postorder verdict theorem
and bodies producers, all declared nested logical source identities and
the exact four-stage hash-maker chain (494/1511/1749/1759 cumulative
sources), both checked-logic actions and exact ten full foreign
type/signature ledger records. The seven standard crate source
inventories are checked against the pinned source trees and compared
across each selected interface, body, contracts and theorem face. It refuses
fallback, unproved/sliced package selection, malformed ledgers and detached
or omitted producer inputs. The pinned standard library's seven sliced
theorem faces and its exact pre-existing unproved-module selections remain
explicit upstream assumptions; this is not a new whole-standard-library
proof. It also checks the configured single-provider graph, foreign link
actions and ELF
artifacts in both provider modes. The same eight isolated source mutations
target exact projection math and field ordering and must reject both
actual production and test theorem owners; equivalent and restored-original
sources must prove and execute all four native groups in system mode.

### Real provider failure in CI only

A separate private, manual failure consumer runs in a fresh process in
each of the two approved provider modes, after normal-provider success
checks in other processes. Its test-only native initializer calls the
existing upstream `RAND_set_DRBG_type` API before the process's first
DRBG use, selecting a deliberately nonexistent algorithm. OpenSSL
[3.0.13](https://github.com/openssl/openssl/blob/openssl-3.0.13/doc/man3/RAND_set_DRBG_type.pod)
and [3.5.10](https://github.com/openssl/openssl/blob/openssl-3.5.10/doc/man3/RAND_set_DRBG_type.pod)
document this pre-instantiation constraint and fetch behavior. The
initializer must observe an actual `RAND_bytes` failure with the specific
DRBG-fetch error on a valid ten-byte output, then the original production
`fang_crypto_random_fill` return false with the same error and a
nonzero canary completely cleansed. The public `generate_at` call then
runs in that same faulted process and must return the redacted
`EntropyUnavailable` without any UUID. The unchanged production wrapper
contains one fill, no fallback or retry. This fixture does not measure a
call count, simulate OS entropy exhaustion or replace the provider's
random function.

The native initializer is outside Rattle's proof boundary, is linked only
in this separate failure consumer, introduces no Rattle FFI declaration,
and uses the same canonical provider selection. Its conditional verdict
must still have the exact existing ten-import ledger, not a new
axiom or symbol. The graph/link check additionally requires evidence that the fault
initializer is absent from both ordinary positive binaries. The process
exits without restoring the deliberately invalid DRBG; no ambient
configuration, provider build or other process changes. The independent
injected partial-fill test remains separate wrapper evidence, not proof
that a real provider call failed.

For each mode a narrow review artifact retains the actual sorted axiom
names, full-ledger digest and exact full-signature validation result,
configured graphs, scrubbed proof-producer/input records with
argument counts and digests, static foreign-link facts and their checked
output digest, ELF/symbol checks and exact head/mode/target/compiler
metadata for all three binaries. The full graph, command, argument file
and link output are checked only inside the disposable job, not uploaded.
Checker-copy controls reject detached/incorrect producers, coherent omission
of verdict proof or body faces, contract/source/logic selection, conditional
scope and fallback flags. The actual RattlePublish copy must consume this
verdict and produce the exact published executable; both real regular,
non-symlink executable files are compared byte for byte and their common
digest is retained. The graph controls also reject a detached or altered
publish and coherent omission of a nested hash input or standard source.
Full-ledger corrupt-copy controls reject changed
headers, types, declarations, disclaimers, additional logic axioms and
duplicate/missing records; equivalent graph ordering, argument expansion
and ledger record ordering remain accepted. For the fault consumer the artifact
additionally retains only two exact verified static success markers and
its initializer symbol evidence. It captures no generated identifiers,
random bytes, environment dump or secrets.

The earlier separate [provider run 51614048674](https://github.com/hvckfy/Rattle-Fang/actions/runs/51614048674)
on `00bee0f6c16150fdaf1b74ef12e2dd857e1dd251` passed both provider jobs
and the earlier projection rejection job. That historical evidence does
not establish this stronger dual-owner, native-positive and producer-chain
gate on the synchronized candidate. Fresh exact hosted verification of
all three conditional binaries, both modes and the strengthened controls
remains required.

Before closing [#470](https://github.com/hvckfy/Rattle-Fang/issues/470),
obtain independent hosted evidence for both provider modes, the exact
projection proof and negative controls, and the real ten-byte failure
consumer. Any unavailable test-only fault setup or unmet gate remains
a blocker; do not extend production FFI or change provider policy to
force a pass. This candidate does not change database, HTTP or default
Fang semantics; application clock and internal-ID wiring remain separate
integrations.
