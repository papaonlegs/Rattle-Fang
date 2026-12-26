# Fang password profile (optional, 0.1.0)

`fang_password` is a separately versioned fixed Argon2id password profile,
with a synchronous gate and an optional dedicated bounded worker owner. It uses the existing [selected OpenSSL backend](../fang-openssl-backend/README.md)
and [randomness, equality, and cleansing adapter](../fang-tls-openssl/README.md)
without adding a cryptographic implementation, a second provider family,
or a dependency to core Fang. The fixed synchronous profile was merged in [#488](https://github.com/hvckfy/Rattle-Fang/pull/488).
The dedicated worker slice of [#379](https://github.com/hvckfy/Rattle-Fang/issues/379) merged in [#515](https://github.com/hvckfy/Rattle-Fang/pull/515) at exact `e37232d116ebff0b89bc7097482b0d6652a3c6cf` after the [hosted provider/worker gate](https://github.com/hvckfy/Rattle-Fang/actions/runs/51716117743). The prepared-credential owner merged in [#519](https://github.com/hvckfy/Rattle-Fang/pull/519) after [exact hosted provider/ownership gate](https://github.com/hvckfy/Rattle-Fang/actions/runs/51734858747). The consuming coordinator wait candidate below requires fresh exact hosted verification; neither slice is authenticated serving.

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

## Dedicated bounded worker owner

`PasswordWorkers::new(WorkerConfig { workers, queue_capacity,
memory_budget_kib, credential_budget_bytes })` is separate from the
synchronous `PasswordGate`. It owns exactly 1–8 joinable CPU workers, an
explicit 1–64 FIFO of waiting jobs (including reserved future positions), at most workers + queue_capacity
allocated state/result slots, and a caller-selected aggregate initialized
credential-byte budget from 1 through 80,712 bytes. The algorithm budget
must independently cover workers × 19,456 KiB; this is not physical RSS.
A retained completion holds its finite state/result slot until consumed
or cancelled, but no password or PHC input remains in that slot.

`submit_hash(&[u8])` and `submit_verify(&[u8], &[u8])` either return a
non-cloneable `PasswordTicket` or a redacted `QueueError`. Input lengths,
queue/slot availability and aggregate input bytes are checked and charged
before copying *either* initialized input into owned buffers. A verify
submission checks the exact 97-byte length but the full canonical parser
runs on the CPU worker, before its native KDF admission. There is no
borrowed request, database lease, user callback or user-supplied executor.
The short lock may allocate/copy or cleanse bounded credential bytes; it
does not run a KDF, generate randomness, perform network I/O or wait for
work under lock. A contended submission, full queue, charged result
slots or byte exhaustion returns Busy rather than waiting.

```rattle
#![dialect(Rust)]
use fang_password::{PasswordWorkers, WorkerConfig, MEMORY_KIB};

fn main() {
    let workers = PasswordWorkers::new(WorkerConfig {
        workers: 2, queue_capacity: 16,
        memory_budget_kib: 2 * MEMORY_KIB,
        credential_budget_bytes: 16 * 1024,
    }).unwrap();
    // Submit owned copies, and poll tickets from a separate application
    // completion path. This example does not hold a request or DB lease.
    if let Ok(mut ticket) = workers.submit_hash(b"synthetic fixture") {
        ticket.cancel();
    }
    workers.shutdown();
}
```

### Prepared credential owner

For a separately decoded credential, `prepare_hash(decoded_len)` or
`prepare_verify(decoded_len)` checks the same real retained slot,
waiting/preparing queue allowance, non-wrapping generation and combined
credential-byte budget before allocating an initialized password slice
(and exactly 97 PHC bytes for verify). A non-cloneable
`PreparedPassword` owns the issuer, reservation and zero-initialized
buffers. There is no separate uncharged scratch copy. Its
`password_mut()` and `stored_mut()` borrow exactly those admitted slices.
The caller must fill the complete slices with its successfully decoded
input; on decode/error, dispose without commit. No callback under the
state lock, arbitrary Vec adoption, request borrow, database lease,
KDF or queue publication occurs during preparation.

`commit(self)` consumes the owner and moves the initialized credentials
into its already reserved queue position, without a second copy, returning
the existing one-shot ticket. Release any database lease before committing:
the provider may begin immediately. Busy/Closed consumes and disposes the
owner rather than transparently retrying. `cancel(self)` or drop wipes
and drops both initialized buffers before refunding the actual slot/byte
charge. Cleanup can briefly acquire the same scalar state lock; it does
not wait on a KDF. Closing admission (drain/shutdown) prevents late commit
but does not return the live preparation's charge until the owner actually
disposes of it. A forgotten preparation fails closed by retaining its
finite charge. This is a logical initialized byte/slot bound, not physical
memory, allocator, whole-process erasure or thread-lifetime proof.

`PasswordTicket::poll` tries a short state lock and returns Pending,
Ready(PasswordCompletion), or Gone (already consumed/cancelled/stale).
The result is taken once; a monotonically increasing, non-wrapping job
generation binds each result to its own state slot. Contention returns
Pending. Explicit cancel and ticket drop take a short state lock. Queued
cancellation removes the exact queue entry and cleanses/drops owned
credentials before refund. Running cancellation disables delivery but
does not free that slot, byte charge or the real gate permit while the
provider call is active. The owning worker cleanses and drops the job
after return, then publishes its exact result or drops it if cancelled.
No new KDF can be admitted using a running cancelled job's refund until
that actual operation has returned.

### Consuming coordinator wait (candidate)

`PasswordTicket::into_wait(self)` transfers the same unique admitted ticket
into a move-only `PasswordWait` and one move-only `PasswordCancellation`.
The latter is inert on drop; consuming its `cancel(self)` explicitly
invalidates that ticket generation and not a later slot occupant.

On a fixed bounded application coordinator thread, `wait(self)` returns
`Ok(Some(PasswordCompletion))` once, `Ok(None)` for cancelled/gone or
`Err(QueueError::Busy)` for a full waiter allowance. Busy consumes and
cancels the ticket rather than retaining unbounded stale waiters. The
shared condition variable sleeps and rechecks the exact generation under
the state lock; producer finish, cancel and owner stop broadcast only
outside that lock after their actual state transition. Waiter admission
is bounded by the existing retained slot count, even if a cancelled
waiter is not yet scheduled. Do not start a thread per ticket.

The caller's separate deadline/peer cancellation owner must invoke the
paired cancellation handle; this wait does not have an autonomous wall
clock deadline or forcibly interrupt native work. Cancellation can wake
a waiting coordinator while the running KDF still owns its real resource
charges. Never run this consuming wait on a network worker and never hold
a database lease while committing or awaiting credential work. The
condition-variable API does not wake a Fang HTTP connection directly.

Cancellation invalidates delivery only while the result is still owned by
the queue. It cannot revoke a completion already consumed by `wait(self)`.
When a deadline, peer close or cancellation races Ready, the application
must revalidate the exact live HTTP slot identity/generation, deadline and
cancellation authority before publishing a response. A successful wait
alone is not permission to publish, authenticate or write session state.
The state mutex may contend and the pinned condition-variable notice
counter wraps; this interface does not guarantee lock-free or wait-free
progress, scheduler fairness, a hard deadline, or a global process-memory
bound. Its charge is scoped to the existing owner and retained waiters.

`drain(self)` closes admission, finishes already queued and running jobs,
and joins workers; outstanding tickets may still consume their results.
Uncommitted preparations cannot commit after drain/shutdown, are not
awaited by worker joins and retain their actual charge until disposal.
`shutdown(self)` (also owner drop) closes admission, cancels queued/ready
delivery, disables running delivery and joins the actual workers.
Thread-start refusal returns WorkerStart and already started workers are
closed and joined. Shutdown/drain can block until native KDF return;
there is no forced provider abort, retry, autonomous provider deadline or panic recovery.
Do not run shutdown, drain, or wait loops on network workers, and do not
hold a DB lease while awaiting password work. HTTP late-completion wiring
is a separate #508 task.

Per-instance logical charges count initialized password and PHC input
bytes only; a finite slot bounds retained result metadata and the
97-byte generated verifier until delivered. Caller-owned copies,
allocator rounding, provider scratch/copies, thread stacks, kernel
resources, callers retaining delivered verifiers/tickets and multiple
instances are additional budgets. No whole-process erasure guarantee.
The live-buffer cleanse test checks the actual existing adapter on
initialized bytes; it cannot safely inspect freed memory. Rate limiting,
legacy PHC profiles, authenticated route integration, saturation and
actual resource/performance measurements remain open.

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
boundaries. The [queue scalar contracts](src/queue_policy.rt) specify
worker/queue slot admission, aggregate credential bounds, queue room,
exact addition/refund, combined queued/preparing positions and non-wrapping generation/equality. The [dual-owner semantic mutation gate](tests/check_queue_proofs.py) retains the original 13 named defects and adds five combined pending-count defects, with two equivalent and restored positive builds and uncached native tests. Its finite diagnostic parser rejects missing, repeated, misattributed and unrelated errors; only actual dual theorem failures count. Native
controlled-held-work tests exercise real queue state, cancellation,
slot reuse/stale completion and the gate permit; actual native worker
and independent consumer tests exercise the selected real provider. New controlled tests use the same private commit transaction under a distinct lock holder, verify that Busy leaves the exact charge live until disposal, and exercise actual owner drain/cancel joins with an outstanding preparation. Hosted compile-only external controls require the precise move/borrow/Clone-bound rejection after a positive build and restore the positive source afterwards; they are not a concurrent ownership theorem. The consuming wait candidate adds bounded waiter charging using the existing scalar contracts, exact generation rechecks, a two-waiter broadcast/cancel witness, stale cancellation and running resource retention, actual provider delivery through a coordinator and separate external move-only wait/cancel controls. Fresh exact hosted verification for this candidate is required.
No whole PHC grammar, concurrent ownership, timing, cryptographic
strength or total erasure theorem is claimed.
The [exact conditional ledger](expected-axioms.txt) extends the existing
ten adapter assumptions by one borrowed-call KDF contract; its output,
pointer lifetime and native provider behavior are trusted, not proved.

The [dedicated hosted workflow](../../.github/workflows/fang-password.yml)
pins Rattle, Bazel and the selected OpenSSL provider. The [exact graph checker](tests/check_proof_graph.py) associates each native and separate consumer source/contract/theorem/typing/body producer, the selected actual conditional image, exact eleven foreign assumptions and no fallback with the published executable bytes. Only sanitized artifact IDs, digests and fixed roles are retained; each hosted graph is independently challenged by finite malformed-analysis controls, then rechecked. It runs the native
tests and both exact conditional verdicts, a separate module consumer, and
[CI-only RustCrypto](tests/oracle/Cargo.toml) with the locked crate
checksums in [Cargo.lock](tests/oracle/Cargo.lock). The consumer retains real direct-queue execution, one-shot delivery and provider unavailability controls; all four generated synthetic rows now come from the real prepared-worker path and are independently decoded by the existing RustCrypto oracle. The prepared path also verifies the independent rows, rejects wrong passwords and exercises fail-closed provider unavailability. The two-direction
[synthetic PHC bridge](tests/cross_verify.py) uses captured pipes and
never logs passwords, hashes, salts or provider details; the four fixed
fixture inputs include empty, NUL/UTF-8 and the exact password byte cap.
All data is synthetic and discarded after the hosted job. No external
reference crate or Rust executable is a dependency of any Fang build or
runtime. Exact hosted results are required before claiming coexistence,
interoperability, supported-provider availability or proof acceptance.

No HTTP routes/late completion, users, sessions, tokens, authorization,
legacy migration, general configurable Argon2 profile, JOSE, or
post-quantum claim. Issue #379 remains open for its broader gates.
