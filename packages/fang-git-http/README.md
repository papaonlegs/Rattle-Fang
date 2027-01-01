# Serve a private bare repository over Git Smart HTTP

`fang_git_http` 0.1.0 is a checkout-only experimental module. It mounts Git Smart HTTP discovery, clone, fetch and push on Fang 0.2.1. Its target environment is x86-64 Linux, glibc 2.34+, system Git 2.31+ at `/usr/bin/git` with `git http-backend`, Bazel 9.3.1 and Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56`. These versions and HTTP/1.1 over plaintext or authenticated TLS still need hosted verification. Fang's default build has no Git, process or TLS dependency.

Initialize [rattle_process 0.2.0](../../README.md#optional-external-process-library-checkout).
Use the same checkout of [fang_process_stream](../fang-process-stream/README.md)
and Fang. In the consuming Bazel root, supply local overrides for the adapter,
Fang, the process stream and rattle_process, plus the Rattle pin and foreign
image toolchain in [MODULE.bazel](MODULE.bazel). Reference
`@fang_git_http//:fang_git_http` and account for `rattle_process::ffi::*`
on the final executable. The fixture binaries add their own authentication,
TLS and scheduling dependencies.

| Transport | Registration | Execution |
| --- | --- | --- |
| Synchronous HTTP/1.1 or HTTPS | `fang_git_http::mount` on `App` | A request worker receives input, waits for Git and writes the response. |
| HTTP/1.1 readiness, including TLS | `fang_git_http::ready::mount` on `RouterBuilder` | The application schedules each admitted `Task` on a bounded worker. Fang drives socket I/O. |

Use the [synchronous fixture](tests/fixture.rt) with a worker-based listener
and the [readiness fixture](tests/ready.rt) with `run_ready_http1` or
`HttpsServer::run_ready`. Each mount installs routes at the same paths.
Choose one mount for a given router.

## Map names to storage

Create an owner-only directory `/srv/git` and initialize `/srv/git/42.git` as a bare repository. This example exposes read-only loopback access to it at `http://127.0.0.1:8080/team/demo.git`. It allows every local reader. Replace the authorization method before sharing a listener. The [test consumer](tests/fixture.rt) demonstrates write grants and revocation with local-only test controls.

```rattle
#![dialect(Rust)]

use fang::{App, Request, RequestError, ServerConfig};
use fang_git_http::{Access, CONTROL_BYTES, Denial, Limits, Repositories, mount};
use std::time::Duration;

struct Local;

impl Repositories for Local {
    fn resolve(&self, owner: &str, project: &str) -> Result<String, Denial> {
        if owner == "team" && project == "demo" { return Ok("42.git".to_string()); }
        Err(Denial::NotFound)
    }

    fn authorize(&self, _: &Request, _: &str, access: Access) -> Result<String, Denial> {
        match access {
            Access::Read => Ok("local".to_string()),
            Access::Write => Err(Denial::Forbidden),
        }
    }

    fn post_push(&self, _: &str, _: &str, _: &[u8]) -> Result<(), RequestError> { Ok(()) }
}

fn main() -> std::io::Result<()> {
    let mut app = App::new();
    let timeout = Duration::from_secs(60);
    app.configure(ServerConfig {
        response_body_limit: CONTROL_BYTES, write_timeout: timeout, ..ServerConfig::default()
    });
    mount(&mut app, "/srv/git", Local, Limits {
        max_active: 1, max_push_bytes: 16777216, max_download_bytes: 268435456, timeout,
    })?;
    app.run()
}
```

## Mount on a readiness driver

The [binary routes](src/ready.rt) register Git discovery, upload-pack and
receive-pack. Pass `true` for the archive option to also serve
`GET /:owner/:project.git/archive`. That route authorizes read access and
streams `git archive --format=zip HEAD` as `application/zip`. It uses the
same transfer budget and download limit as Git. It accepts no query or
revision. HEAD is resolved when Git runs. Enable this endpoint only when
read access includes the current HEAD.

The example below uses [fang-workers](../fang-workers/README.md) and
[fang-resilience](../fang-resilience/README.md) in the application.
The adapter works with any bounded submitter. Keep the executor alive
through listener shutdown. The complete [server example](tests/ready.rt)
creates two workers, a two-slot shared permit pool and both listeners.

```rattle
use fang::{RequestError, RouterBuilder};
use fang_git_http::Limits;
use fang_git_http::ready::{Identify, Repositories, Task, mount};
use fang_resilience::{OwnedPermit, PermitPool};
use fang_workers::Submitter;
use std::time::Duration;

fn install(builder: &mut RouterBuilder, root: &str, identify: Identify,
    pool: PermitPool, jobs: Submitter<(Task, OwnedPermit)>) -> Result<(), RequestError> {
    let limits = Limits { max_active: 2, max_push_bytes: 16777216,
        max_download_bytes: 16777216, timeout: Duration::from_secs(20) };
    mount(builder, root, limits, "Git review", identify, true, move |task| {
        let Some(permit) = pool.try_acquire() else { return false; };
        jobs.try_submit((task, permit), 1, Duration::from_secs(65)).is_ok()
    })
}

fn execute<C, R: Repositories<C>>(app: &R, job: (Task, OwnedPermit)) {
    let (task, permit) = job;
    task.run(app);
    drop(permit);
}
```

Reserve capacity without waiting on the readiness thread. Return `true`
only after handing off the task exactly once. On refusal drop the task
and return `false`. Overload yields 503. If registration fails, discard
the builder because earlier routes may already have been added. A worker
must keep its permit through `Task::run`, including the last callback,
pipe closure and child reaping. Clone the same pool into other producers
to limit combined load. The mount also enforces its own `max_active`.
For another binary stream using the same transport, see the
[process producer example](../fang-process-stream/README.md#binary-http1-routes).

### Authorization and push reporting

1. Supply `Identify`, a fast nonblocking function from `&Request` to
   `Result<u64, Denial>`. Return a non-secret lookup key. The fixture uses
   [`with_basic`](../fang-auth/README.md#extract-basic-credentials-before-a-transfer)
   with `BasicProfile::Git` and fixed public test labels. Avoid storage
   I/O or password hashing on this thread. Never queue plaintext secrets.
   The challenge realm accepts 1–96 ASCII letters, digits, spaces,
   periods, underscores and hyphens. If a number cannot name the
   credential, [carry an owned lookup](#carry-an-owned-lookup).
2. Implement `ready::Repositories<C>::authorize` on the worker. Validate
   the key and rights for the owner, project and requested access. Return
   the storage basename and stable actor. A refused admission can send
   a final response before the request body or a 100 Continue. After a
   complete POST, Fang calls `Identify` again and the worker reauthorizes.
   The key, repository and actor must still match.
3. Before a non-probe receive-pack, `begin_push` returns `Push<C>`.
   Use `context` for a bounded snapshot of relevant refs and a unique
   per-RPC identifier. The committer fields set `GIT_COMMITTER_NAME` and
   `GIT_COMMITTER_EMAIL`. Use an unambiguous unique address per request.
   The name accepts 1–128 ASCII letters, digits, spaces and `._+-`.
   The email accepts up to 254 bytes from that set excluding spaces,
   with exactly one interior `@`. Git also receives `receive.maxInputSize`
   from the push limit and `receive.fsckObjects` and `receive.autoGC` from
   `check_objects` and `auto_gc`. The application controls repository
   policy, ref protection, reflog configuration and retention.
4. On successful Git exit with a valid CGI reply, `report` receives the
   owned context and a borrowed result body. Empty input and exactly
   `0000` skip both push callbacks. A valid reply can contain only
   rejections or a mix of accepted and rejected refs. Reconcile per-ref
   results against the snapshot and the corresponding reflog identity.
   Bare repositories may have reflogs disabled. The fixture explicitly
   enables branch reflogs. Neither the authenticated actor nor status 200
   suffices to attribute an update.

The adapter never retries receive-pack. A reporting error cannot change
the Git reply. The context can be dropped without a report after an
invalid configuration, spawn failure, cancellation, timeout or malformed
backend reply. Reconcile unknown outcomes before retrying or recording
activity. Keep callbacks bounded and make persistence idempotent.

### Carry an owned lookup

One number cannot tell apart two tokens of the same account that can be
revoked separately. `mount_with_lookup` takes a closure with the state of
its mount. The closure returns any owned type that implements `Lookup`:

```rattle
use fang::{Request, RequestError, RouterBuilder};
use fang_git_http::{Denial, Limits};
use fang_git_http::ready::{Lookup, Task, mount_with_lookup};

#[derive(Clone, PartialEq, Eq)]
struct Credential { login: String, digest: [u8; 32] }

impl Lookup for Credential {
    fn heap_bytes(&self) -> usize { self.login.capacity() }
}

fn install<I, F>(builder: &mut RouterBuilder, root: &str, limits: Limits, identify: I, submit: F)
    -> Result<(), RequestError>
where I: Fn(&Request) -> Result<Credential, Denial> + Send + Sync + 'static,
    F: Fn(Task<Credential>) -> bool + Send + Sync + 'static {
    mount_with_lookup(builder, root, limits, "Git review", identify, true, submit)
}
```

Implement `ready::Repositories<C, Credential>` for the worker. Its
`authorize` receives the owned `Credential` in place of the number. `mount`,
`Task` and `Repositories<C>` keep the `u64` key. The responses, the
challenge and the two checks are the same for both. The
[lookup fixture](tests/lookup.rt) runs two mounts with different digest
keys, grants and repositories.

- **Threads.** The closure runs on the readiness thread before the task is
  scheduled and again after a complete POST. Derive the digest there and
  drop the plaintext. Query storage in `authorize`, on the worker.
- **Second check.** The second lookup must equal the first one, otherwise
  the reply is 403. `authorize` then runs again and must return the same
  repository and actor. Compare every digest byte in `PartialEq`.
- **Size.** `MAX_LOOKUP_BYTES` is 1,024 bytes. It covers the inline size of
  the type plus `heap_bytes`. A larger value yields 503 before the task is
  scheduled, or before the second check. A type with a larger inline size
  fails registration. Fang cannot measure heap memory itself, so count
  every allocation that the value owns, or use only inline fields.
- **Ownership.** An active task keeps one lookup, and a second one during a
  check. Fang drops them with the task: when `submit` refuses it, when the
  worker stops after a disconnect or cancellation, or when `Task::run`
  returns. A task in the application's queue keeps its lookup until the
  executor takes it out. A destructor can run on the readiness thread.
- **Git.** Git receives the repository path and the actor, never the lookup.
  This package writes no log. Do not derive the actor from the digest.

The database schema, the digest derivation and the access policy stay in
the application.

## Application responsibilities

- Serve authenticated traffic over TLS. In the synchronous API, `resolve` runs before `authorize` receives the full request, resolved repository and required `Access`. Decide which repository names may be disclosed. In readiness mode use the two-step check above. Never return credentials. `Denial::Unauthorized` produces a Basic challenge. Use `Forbidden`, `NotFound` or `Unavailable` for the other failure cases.
- Supply a stable bare repository basename ending in `.git`. Owner, project, storage stem and actor are 1–128 ASCII bytes starting with a letter or digit. Later bytes may also contain dots, underscores or hyphens. Consecutive dots are rejected. The adapter checks root components and the selected repository directory for links. Use a private absolute root up to 3,800 bytes, no group or other permissions, with trusted ancestors. Keep the directory tree, configuration, object alternates and helpers under service control. Metadata checks cannot prevent concurrent local replacements.
- Enforce account policy and any repository-wide restrictions. Write access allows Git's ordinary receive-pack operations under the repository configuration. Hooks are disabled, and branch-specific policy is outside the adapter. Do not grant writes when policy requires a missing pre-receive decision. Repository configuration must stay stable during a request.
- The adapter resolves and authorizes again after receiving the entire POST and requires the same storage basename and actor before launching Git. A later revocation cannot roll back an already running Git operation. Keep callbacks bounded and release database leases before returning.
- Synchronous `post_push` receives the raw, bounded Git result after a successful non-probe receive-pack exchange. Its return value never changes the reply. Verify actual ref changes independently before recording activity. Both APIs provide best-effort reporting with no durable or exactly-once guarantee.

## Limits and failure semantics

| Limit | Scope |
| --- | --- |
| 1–64 active slots | Shared by discovery, both RPCs and optional ZIP per mount. A streaming transfer retains its slot through child cleanup. Excess callers receive 503. |
| 1 byte–1 TiB | Separate required push and download limits. Upload-pack negotiation and buffered control replies have a fixed 8 MiB cap. Set Fang's response body limit to at least 8 MiB. |
| 4 KiB | An input at or below this size uses a prefilled pipe, or null stdin for empty input. Larger bodies require Linux `O_TMPFILE` support on the private root filesystem. Each active upload can consume its full byte limit on disk. Set a filesystem quota. A storage error can return 507, or 503 if a binary body callback fails while waiting for an acknowledgement. |
| 1 KiB | One [owned lookup](#carry-an-owned-lookup), inline and heap bytes together. |
| 64 KiB | Maximum upload span pending acknowledgement from a readiness worker. Fetch and ZIP use one demand-driven process buffer up to 64 KiB, plus the bounded CGI prefix and transport buffers. |
| 16 KiB | CGI header cap. The adapter accepts Git's content type, status, optional exact length and known cache fields. It discards CGI metadata and reconstructs the HTTP response. |
| Positive through 24 hours | Body and child timeouts apply separately. Fang's upload idle timeout still applies. Readiness admission, work and streaming have separate budgets, each based on `Limits::timeout`. |

The readiness driver leaves a pending input span in place until the
worker acknowledges staging it. A blocked download stops requesting
child output. Git may still fill its kernel pipes. Workers can wait for
the peer or child while the HTTP loop serves unrelated routes. The
application must bound both its worker queue and active transfers. The
driver and worker sample cancellation, so scheduling, blocking filesystem
operations and cleanup can extend elapsed time. The configured timeout
does not give a single end-to-end deadline. In synchronous mode reserve
HTTP workers for unrelated routes too.

Only the exact upload-pack and receive-pack service queries are accepted. RPCs require their Git request media type, identity encoding and no query. A single optional `Git-Protocol` header can select version 0, 1 or 2. Adapter-generated responses carry `Cache-Control: private, no-store`. Fang handles malformed, oversized or interrupted bodies directly. No dumb HTTP, HTTP/2 streaming, SSH, Git LFS or shell dispatch is included.

Discovery and receive-pack always use CGI. Only a byte-for-byte default bare Git configuration enables direct stateless upload-pack. Custom configuration, including `http.uploadpack`, uses CGI and validates the prelude before the response head. Both fetch paths share [bounded process streaming](../fang-process-stream/README.md#ownership-and-limits). The process environment is explicit, stderr goes to null, and no credentials are forwarded. After the head, timeout, malformed output, excess bytes or process failure close the transfer without a terminal chunk. A peer lost while a child is silent may only be detected on a later write or deadline.

## Hosted integration and measurement

On an approved x86-64 Linux runner, run these from the package directory.
Use the pinned Rattle workspace, system Git, Python 3.12, OpenSSL CLI,
`strace`, readable Linux `/proc` and a temporary directory on a filesystem
supporting `O_TMPFILE`. The fixtures bind loopback only. HTTPS clients
verify an ephemeral certificate for 127.0.0.1.

```sh
bazel build --override_module=rattle="$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:git_http_fixture //:ready_fixture
bazel test --override_module=rattle="$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:git_http_test
timeout 5m python3 -IB ready-tests/exercise.py bazel-bin/ready_fixture
timeout 15m python3 -IB ready-tests/paired.py \
  bazel-bin/git_http_fixture bazel-bin/ready_fixture --pairs 4 > ready-pairs.jsonl
```

The [readiness client](ready-tests/exercise.py) runs both transports by
default. Select `--transport http` or `--transport https` and optionally
one `--case` to isolate a failure.

| Case | What the client checks |
| --- | --- |
| `transfer` | Header-only denial with and without Expect, protocol versions 0–2, direct and CGI pack bytes, clone, fetch, push, a paused pack beside ZIP, permit exhaustion, abandoned transfers, a response exceeding 16 MiB and revocation before the last staged byte |
| `lookup` | Two mounts in one process map the same label to different digests and repositories. While a push waits for its last byte, the client revokes only its grant, then reads refs and pushes with the other grant of the account. A digest that differs only in its last byte gets 401, and 403 if it changes during an upload. Refused scheduling, a disconnect and a listener stop release every lookup and permit. The complete arguments and environment of a real Git child contain no lookup. |
| `shutdown` and `timeout` | A FIFO holds a real Git child silent. Health requests continue past the ordinary idle timeout. Shutdown or the child deadline must release it. |
| `receive` | A separate traced server handles a reporting failure. The client counts the outgoing POST and successful receive-pack executions, excluding discovery. |

Two writers share the same actor. The fixture pauses the first push until
the second reaches `begin_push`. The client compares callback IDs with
actual branch reflogs, checks a protected ref, a mixed result and a
flush-only probe, then checks a reporting failure. Never expose the test
control routes on a public listener.

### Compare synchronous and readiness servers

The [paired client](ready-tests/paired.py) reuses the same disposable
SHA-1 repository, fixed 12 MiB blob and annotated tag. It launches fresh
servers and mirrors for each side, alternating order across 2, 4, 6 or
8 pairs. Each pair uses Git protocol v2, identical refs, the same pack
size and a strict object check. The default four pairs cover HTTP and
HTTPS with both the default direct path and forced CGI, for 32 clones.
Use results only when the JSONL ends with a `complete` event. The
[Debian run](../../benchmarks/optional/git-ready.md) includes all four
pairs for each path and transport.

Throughput uses stored pack bytes over mirror clone time. Client startup
is included. Mirror validation follows timing. Server CPU and waited-child
CPU use Linux clock ticks and include concurrent probe traffic and the last
polling interval. Server `VmHWM` covers the lifetime of that fresh process.
The client samples recursive child RSS roughly every 3 ms. Brief peaks can
be missed and shared pages can count in several processes. Null means no
resident child was sampled.

Two independent clients use the same small `GET /health` request on fresh
connections. One measures service time and waits 10 ms after each reply.
The other schedules heartbeats every 10 ms, measures through reply from
the scheduled time and skips missed periods. Heartbeat delay includes
client scheduling. It cannot isolate event-loop latency. Inspect raw
latencies and sample counts alongside nearest-rank p99. For short runs
the p99 can equal the maximum. The harness reports paired differences
and medians. These are fixture-level comparisons. The synchronous fixture
has one transfer slot and the readiness fixture has two. Both run one
clone at a time, with different worker models and timeout settings. The
HTTPS session limits also differ. A clone and two simultaneous probes can
exceed the synchronous limit of two sessions. The readiness limit is 16.

### Other comparison tools

The [paired Linux harness](bench/README.md) runs fresh mirror clones against
both the pinned reference and this package using the same Git objects and
one Rattle binary. It reports direct upload-pack and CGI separately. Use the
standalone client below for externally provisioned servers or TLS.

The standalone remote Linux targets are `//:fang_git_http`, `//:git_http_test` and `//:git_http_fixture`. With Git, Python 3 and the OpenSSL CLI installed, `python3 tests/integration.py bazel-bin/git_http_fixture` exercises both loopback transports against disposable repositories. Cases include empty and annotated refs, Git protocol negotiation, read-only and revoked access, interrupted requests, failed reporting, broken configuration and an 11 MiB clone through CGI. Test roles and control routes belong only to the fixture.

For [#732](https://github.com/hvckfy/Rattle-Fang/issues/732), provision isolated [RattleForge](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git_http) and adapter servers with identical refs, objects, limits, transports and worker counts. Run `python3 tests/benchmark.py --before PID URL HEALTH_URL GIT_CONFIG --after PID URL HEALTH_URL GIT_CONFIG` with a disposable client configuration for each server and optional `--ca FILE`. Use fresh processes and repeat for default and custom Git configuration. The driver requires matching ref digests and nonempty pack sizes. Throughput counts locally stored pack bytes per clone second. It reports server and waited-child CPU time, server lifetime peak RSS, sampled direct-child RSS and p99 for concurrent small requests. Short-lived children and grandchildren can escape RSS sampling.

The [Debian RattleForge comparison](../../benchmarks/optional/git-http.md)
uses the paired Linux harness over cleartext loopback. In both clone cases
the throughput difference changed direction across pairs. This run covers
neither TLS nor push.
