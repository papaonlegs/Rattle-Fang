# Optional UUIDv4 and UUIDv7 generation

This optional module is a follow-up to the pure `fang_uuid` value
package. It depends only on that package, the already-available
`fang_tls_openssl` public `random_fill` API, and its existing
canonical OpenSSL backend/toolchain selection. It adds no production FFI or new
provider. Do not select it in default Fang builds.

## Generate UUIDv4

Call `fang_uuid_random::generate_v4()` for a random identifier with no
clock input. One successful provider fill supplies 16 octets. The layout
sets version 4 and the RFC variant while preserving 122 random bits.
Failure returns `Error::EntropyUnavailable` without a partial value or a
fallback. Enforce uniqueness at the storage boundary where necessary.
UUIDs carry no access rights. The [UUID package job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934613)
on `138d5383fe201a5f723e470c9daa3877cbd1a5bf` exercised the native target.
The [projection controls](tests/check_projection_proofs.py) run separately.

## UUIDv7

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
module.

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
artifacts in both provider modes. Each of eight isolated source mutations
must fail the projection proof for both production and test theorem owners.
The equivalent implementation and restored original must each prove and
run all ten named native tests in system mode, including both UUIDv4 tests.
The checker also rejects corrupted copies of each actual positive transcript.

### Bounded batches

`generate_batch_at(timestamps: &[u64]) -> Result<Vec<Uuid>, BatchError>`
generates one value for each caller-owned timestamp, in the same order.
Timestamps may repeat or decrease; application timestamp acquisition and
database collision handling remain outside this package. The public
`generate_at` behavior and `Error` enum are unchanged.

```rattle
use fang_uuid_random::generate_batch_at;

let timestamps = [1_645_557_742_000u64, 1_645_557_742_001];
let ids = generate_batch_at(&timestamps).unwrap();
assert!(ids[0].v7_timestamp_ms() == Some(timestamps[0]));
assert!(ids[1].v7_timestamp_ms() == Some(timestamps[1]));
```

- The public `MAX_BATCH_UUIDS` is 104,857, bounded by the existing
  1,048,576-byte provider limit and ten entropy bytes per UUID, independent
  of any smaller application request cap. Oversize input is rejected with
  `BatchTooLarge` before allocation or provider access.
- Every timestamp must be at most `V7_MAX_UNIX_MS`. Validate all timestamps
  before any draw, including the last record. Empty input returns an empty
  vector with zero draws. One successful provider fill of exactly ten
  bytes per value is required for a nonempty accepted batch.
- The admission scan combines timestamp bits with OR. Since the limit
  has precisely its low 48 bits set, any invalid timestamp sets a high
  bit in the result. A bad first timestamp still costs one bounded full
  scan. The checked layout and the proved field projection stay in use.
- Batches through 128 IDs use a fixed 1,280-byte local array. The provider
  still receives only the used prefix. Larger requests use a separate
  temporary vector of 10 × count bytes. The owned result carries 16 × count
  payload bytes. The caller owns the timestamp slice. A short batch trades
  stack space for one fewer allocation. These are logical storage sizes.
  Stack frames, compiler temporaries, allocator overhead and RSS can differ.
  At the ceiling the entropy and result payload sum to 2,726,282 bytes.
- A provider refusal, including a partial fill, returns
  `EntropyUnavailable` without any published UUIDs. A checked-layout
  refusal returns `Layout` and drops any internal partial vector.
  No retry, truncation or fallback. Allocator exhaustion retains the
  existing allocation-failure behavior; the cap is not a memory quota.
  No provider/test entropy access or raw error details are exported.
- Existing retained-bit projection and provider trust assumptions remain
  the same. The native tests also check exactly one fill via a private
  one-shot callback, deterministic per-record mapping, empty and
  excessive inputs, timestamp limits, late invalid timestamp and
  partial-fill failure, plus real provider results and the exact cap.
  The local and heap paths both exercise every input bit against the
  single-value projection. Sizes 127, 128 and 129 cover the transition.
  Both independent consumers exercise the new API; the disposable
  provider-failure consumer also checks a nonempty batch refusal and
  zero/invalid inputs. Existing single-value assertions remain.

### Batch comparison

The private strict optimized `batch_benchmark` target is built in the
existing pinned system-provider job. `consumer/bench_batch.py` measures
six balanced process orders per size (1, 100, 128 IDs) and arm:
repeated single-value generation, the fixed 128-record stack draw and
projection from [Atuin's pinned generation kernel](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/cmd/store.rt#L8-L23)
and its [bounded fill](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/cmd/store.rt#L60-L67),
and the new API. The reference reproduces only this generation kernel
with the same supplied timestamps as the other arms; application clocks,
database/HTTP I/O, and record preparation are intentionally not timed.
Each sample uses at least 1,048,500 IDs with common field-validation
and result cleanup. CPU is child-process user plus system time divided by
the actual identifier count; wall time and per-sample values are kept
separately. The report lists source-level provider-call counts and logical
temporary/result bytes, not instrumented production counts or measured
RSS. No random identifiers are recorded. The pinned hosted artifact
contains the exact head, compiler, binary digest, runner and individual
sample results. The [paired driver](consumer/compare_batch.py) adds
allocation counts, IDs per second and matched base/candidate samples for
[#766](https://github.com/hvckfy/Rattle-Fang/issues/766).

### Reproduce a paired batch comparison

Use the same pinned system provider, CPU allocation, host and Rattle
revision. Build in `packages/fang-uuid-random/consumer`. For the baseline
use a disposable base checkout and overlay only this consumer's
`BUILD.bazel`, `benchmark.rt`, `kernels.rt` and `counted.rt`. Preserve
the executables from each checkout in separate directories.

```sh
bazel build --override_module=rattle="$RATTLE_WORKSPACE" --@fang_openssl_backend//:mode=system --sandbox_default_allow_network=false --strip=never //:batch_benchmark //:sync_allocations
```

In the candidate consumer use the two full source SHAs and corresponding
binary directories. Keep the unabridged JSONL outputs. Require a final
`complete` record with unchanged executable digests.

```sh
python3 -I compare_batch.py diagnose --baseline "$BASE_SHA" "$BASE_BIN" > diagnostic.jsonl
python3 -I compare_batch.py compare --baseline "$BASE_SHA" "$BASE_BIN" --candidate "$HEAD_SHA" "$HEAD_BIN" > comparison.jsonl
```

The diagnostic uses matched variants of the reference. It changes either
the storage for the provider draw or a ten-byte copy before projection.
Compiler optimization can change or eliminate a copy. These controls
estimate sensitivity, not a decomposition of total cost. The main run
uses the original three arms and six permutations at each size. Each
sample starts a fresh process. Base and candidate alternate first position
for matching arm and size. Report the median of the six paired percentage
changes as well as CPU per identifier and identifiers per second.

The separate Linux x86-64 GDB probe calibrates allocate, zeroed allocate
and reallocate with [the existing counter](../../benchmarks/sync/allocations.py).
It counts requested Rattle heap bytes and calls in four and eight warmed
batches of each size and arm. It checks proportionality and the expected
minimum result payload. This non-inlined probe excludes startup, timestamp
preparation, OpenSSL's internal allocations and the timed optimized build.
Neither test measures application throughput. Migration remains in
[Fang-Atuin #74](https://github.com/hvckfy/Fang-Atuin/issues/74).

### Cost of the entropy buffer

The Debian diagnostic for `ad0d2d16` compared a stack reference with
otherwise matched heap and ten-byte copy controls. Each cell below is the
median paired change in CPU per identifier across six permutations.

| IDs | Heap instead of fixed draw | Extra ten-byte copy | Original batch versus Atuin |
| ---: | ---: | ---: | ---: |
| 1 | +1.61% | +0.72% | +2.96% |
| 100 | +0.85% | +4.98% | +22.58% |
| 128 | −0.02% | +4.83% | +28.41% |

The extra per-record copy was the larger measured cost at 100 and 128.
Moving the provider draw alone did little there. Both effects together
leave part of the gap unexplained. Avoiding the indexed copy and using
a bounded local draw reduced the measured Rattle heap
requests from two per batch to one at all three sizes. Requested bytes
fell from 26 to 16 per ID. Each reference used one allocation per batch
and 16 bytes per ID. The local draw reserves 1,280 stack bytes even for
a single ID. The heap observation covers neither that space nor the
provider's internal storage.

The [paired measurements](../../benchmarks/optional/uuid-batch.jsonl)
and [diagnostic controls](../../benchmarks/optional/uuid-controls.jsonl)
used the same Debian 13 VM, eight logical CPUs on an AMD Ryzen 7 5825U,
glibc 2.41, Bazel 9.3.1, system OpenSSL 3.5.10 and Rattle `3237c1496`.
The candidate uses one aggregate high-bit check of the timestamps before
the provider call. Both records include the complete source revisions and
binary SHA-256 digests. The main run contains 108 timed samples and 36
allocation measurements.

| IDs | Arm | CPU ns/ID, base → candidate | IDs/s, base → candidate |
| ---: | --- | ---: | ---: |
| 1 | Repeated | 720.94 → 726.10 | 1,386,183 → 1,376,466 |
| 1 | Atuin | 750.06 → 738.12 | 1,332,417 → 1,353,937 |
| 1 | Batch | 755.62 → 771.37 | 1,322,682 → 1,295,757 |
| 100 | Repeated | 708.52 → 720.64 | 1,410,697 → 1,386,855 |
| 100 | Atuin | 19.38 → 19.33 | 51,062,295 → 51,287,833 |
| 100 | Batch | 23.75 → 20.67 | 41,834,598 → 47,989,203 |
| 128 | Repeated | 703.30 → 701.43 | 1,420,959 → 1,424,895 |
| 128 | Atuin | 17.16 → 17.00 | 57,608,041 → 58,273,488 |
| 128 | Batch | 21.80 → 18.60 | 45,549,491 → 53,145,028 |

Each percentage is the median of six paired changes. The two references
use the candidate executable. The base column compares batch implementations.

| IDs | CPU/ID vs base | IDs/s vs base | CPU/ID vs Atuin | IDs/s vs Atuin | CPU/ID vs repeated |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | +2.75% | −2.67% | +4.97% | −4.72% | +4.40% |
| 100 | −14.03% | +16.24% | +7.14% | −6.76% | −97.13% |
| 128 | −15.09% | +17.38% | +8.27% | −7.87% | −97.37% |

At 100 and 128 IDs the candidate used less CPU than the base in every
pair. The specialized reference still used less CPU in five of six
100-ID pairs and all six 128-ID pairs. One-ID batches used more CPU
than the base in four of six pairs. Prefer `generate_at` for one timestamp.
The general batch still validates every timestamp and performs the
checked projection. The comparison cannot isolate each remaining cost.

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

### Verification by revision

| Merge date (UTC) | Checked revision | Scope |
| --- | --- | --- |
| 2026-12-25 [#494](https://github.com/hvckfy/Rattle-Fang/pull/494) for [#470](https://github.com/hvckfy/Rattle-Fang/issues/470) | `28da402ea56c4d2ad1637ba5e277a3d7ffc8e6e1` | [Both providers and the projection job passed](https://github.com/hvckfy/Rattle-Fang/actions/runs/51750344485) for the single-value API. |
| 2026-12-30 [#721](https://github.com/hvckfy/Rattle-Fang/pull/721) for [#673](https://github.com/hvckfy/Rattle-Fang/issues/673) | `871d4dd1221b7dbc85902078bb47b72a14745f8c` | [Both provider jobs and projection controls passed](https://github.com/hvckfy/Rattle-Fang/actions/runs/52739235560) with the then-current eight native tests. See the [54-sample comparison and limits](https://github.com/hvckfy/Rattle-Fang/issues/673#issuecomment-8220252499). |
| 2026-12-30 [#721](https://github.com/hvckfy/Rattle-Fang/pull/721) merge | `5dda3d83ea31ba8ca150cfa540ba0cb2329b5133` | [Isolated provider](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745319303/job/163248510385) and [system provider with a separate batch comparison](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745319303/job/163248510570) passed. The [projection job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52745319303/job/163248512213) was skipped on push. |

These runs predate the ten-test projection roster. For a new revision
retain both provider results and the two positive transcripts from
`python3 -I tests/check_projection_proofs.py` alongside the eight
dual-owner rejection results. The [workflow](../../.github/workflows/fang-uuid-random.yml)
requires a pull request or manual run for the projection job.
