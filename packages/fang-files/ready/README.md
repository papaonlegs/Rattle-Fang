# Readiness transfers for private objects

[Issue #769](https://github.com/hvckfy/Rattle-Fang/issues/769) covers this optional
HTTP/1.1 adapter. It uses Fang's [binary routes](../../../docs/DESIGN.md#nonblocking-binary-streams),
a [fixed executor](../../fang-workers/README.md), an [owned permit](../../fang-resilience/ADMISSION.md)
and [unpublished objects and snapshots](../README.md). The library has no
filesystem or TLS imports. The [consumer](consumer/main.rt) selects either
an in-memory backend or the [Linux adapter](../linux/README.md) and runs on
plain loopback TCP or server-authenticated TLS. The Linux adapter still
depends on explicit foreign contracts.

## Application boundary

The [complete executable](consumer/main.rt) checks a single synthetic
access field and maps exact private URLs to its own `Key`. The client
cannot supply a path or storage ID. Replace the fixture's access check,
fixed IDs and control routes with application authorization. Restrict key
types to small, owned, copyable identifiers. Keep credentials, database
handles and backend resources in the worker's application context.
Authorization requiring a blocking query belongs on that worker.

1. At startup choose `Limits`, create a `PermitPool` and construct
   `Workers::new(limits, permits.clone(), handler)`. Inject
   `workers.files()` into the router. Keep `Workers` with the listener
   owner. Clone the handles across GET, HEAD, PUT and POST handlers.
   Use the same pool for transfers sharing a file budget. Health checks
   use ordinary routes outside the pool.
2. On each explicit binary route authorize and select the key, then call
   `files.upload(key, request, signal, Body::Raw)`,
   `files.upload(key, request, signal, Body::SingleFile)` or
   `files.download(key, request, signal)`. The route must have positive
   `BodyLimits`. Configure `enable_nosniff` and `enable_referrer_policy`
   once on the router. A full pool or failed nonblocking submission
   returns `ServiceUnavailable` before opening storage.
3. The [application worker](consumer/storage.rt) checks the slow grant.
   It can return an application error before opening storage. Check
   `work.is_cancelled()` again after a slow decision. An upload begins
   only after the backend has prepared the draft. Until then the owner
   parks admission, retains an already received prefix and sends no
   `100 Continue`. Successful admission lets Fang handle any interim
   response and all body framing.
4. Stop the listeners before calling `workers.shutdown()` off the I/O
   thread. Shutdown joins the workers. A blocked system call or an
   application callback that never returns can prevent shutdown.
   Scope each backend to the worker call and return its outcome directly.

### Upload

Pass the caller's expected **payload** length and incremental `Digest`
implementation to `Uploads::begin` or `Root::begin`. Pass the resulting
upload, expected digest and authorization callback to `Work::receive`.
The digest sees only successfully appended file bytes, in order, once.
The [test witness](consumer/storage.rt) checks chunk independence with
a deterministic accumulator. Applications must supply their own trusted
digest provider and expected value for content verification.

The [strict form profile](../src/single_file.rt) matches the [synchronous
helper](../http/README.md#upload-lifecycle). It accepts one file, checks
the raw headers and requires the final CRLF. Filenames never name a
destination. The route wire limit includes multipart framing. Set it
above the permitted file size by the allowed framing overhead. A request
may also use HTTP chunking, which Fang decodes before delivery.

Body EOF, multipart completion, expected length, seal and digest verification
precede the final callback. A required digest missing from the provider
also fails. Recheck the grant and use `Decision::Commit` to publish (201 by
default) or `Decision::Discard` to discard the complete object (204). An error,
timeout, cancellation or loss of the owner observed before publication
drops the staged object. Draft creation, writes, digest updates, seal,
publication, discard and backend destructors all run on the worker.

Cancellation is cooperative. A peer can leave after the final check or
during an irreversible publication. A successful link persists even if
the response is lost. Reconcile the application request ID with storage
before retrying. Neither a connection close nor a missing success status
proves that publication failed. No adapter transaction spans a database.

### Download

Call `Work::send` with a single immutable known-size `Snapshot` and
the `Representation` for exactly that version. A transfer validates the
whole-object ceiling before disclosing metadata, including on partial
requests. The core `admit_request` hook selects on the original request
after the worker supplies the length and strong ETag. It evaluates
If-None-Match before [the GET range decision](../../../docs/DESIGN.md#select-a-single-byte-range).
No filesystem operation runs in this hook.

HEAD uses the stream length, including above 64 MiB. It never schedules a
body read. The same holds for 304 and 416. Full and partial GET responses
use the original pinned handle, even after the public mapping changes.
Premature EOF terminates the stream. A storage error
after the head cannot produce another HTTP status.

Supply a strong quoted ASCII tag of 2–256 bytes and a valid media type up
to 256 bytes. Optional attachment basenames contain 1–128 alphanumeric,
dot, underscore or hyphen bytes and exclude dot and dot-dot. The optional
checksum is the application's 64 lowercase hex digits for the **whole**
object. This metadata does not hash the selected interval.
The adapter emits one `private, no-store, no-transform` cache policy, ETag,
Accept-Ranges and any applicable Content-Range, attachment and checksum.
The router supplies its own security fields.

### Keep an existing transfer protocol

A `Files` handle sends 201 after a commit and names the checksum
`X-Checksum-SHA256`. Configure another handle at startup for routes whose
clients expect an empty 204 or a different field name.

```rust
let policy = ResponsePolicy::default().empty_commit().checksum_field(b"X-Object-SHA256")?;
let compatible = workers.files().with_responses(policy);
```

Both handles share the workers, permits and limits. Clone each one into its
own routes.

- `empty_commit` changes only the reply to a successful `Decision::Commit`.
  A failed publication keeps its error status. `Decision::Discard` also
  sends 204 and never publishes, so do not select it to obtain that status.
- `checksum_field` renames the field on 200, HEAD, 206, 304 and 416. The value
  remains the digest from `Representation`. The adapter does not hash a
  download. The name is a token of 1–64 bytes. Construction fails for framing,
  cookie, authentication, CORS, WebSocket, security and request ID fields, for
  the fields that this adapter sends and for every `Content-` field.
- A digest passed to `Work::receive` rejects a mismatch with 400, like
  malformed input. To send 422 instead, pass `None`, compare `info.digest`
  in the decision callback and return `ApplicationError::UnprocessableContent`.
  Malformed framing and a wrong length still fail with 400 before the callback.

The [fixture](consumer/storage.rt) maps `X-RF-SHA256` in both directions and
stores the digest of its single upload pass for later responses.

## Budgets and ownership

- The pool admits 1–64 simultaneous leases, bounded by the fixed worker
  count. The executor has the same number of queue cells as workers and a
  combined queued/running cost of one per worker. The queue is a handoff,
  with no extra transfer capacity. A worker can wait for a slow client.
  The HTTP readiness owner remains available to other routes.
- Each lease owns **one** payload vector, up to 16 KiB for incoming bytes
  or 256 KiB for outgoing bytes. A worker and I/O owner exchange that
  vector via a single slot. The owner uses a try-lock, never waits for a
  condition variable and retains the input span until acknowledgement.
  The worker waits between units, waking on a handoff and checking
  cancellation at most every 20 ms while idle.
- With pool capacity N, payload vectors account for at most N × 256 KiB.
  Add one bounded multipart parser on each form upload, metadata,
  application keys, the socket owner's own buffers, worker stacks, TLS,
  allocator overhead and backend resources. This is a payload bound,
  not an RSS ceiling. Storage quotas, inodes and descriptors need
  independent application limits.
- The same permit remains charged until **both** the transfer owner and
  worker have finished. The link carries only buffers, metadata, signal
  and coordination state. It cannot run a storage destructor. A stalled
  worker keeps its slot even after its peer has gone away.
- The absolute worker lifetime starts at submission. Admission and final
  upload work each get their own positive work timeout. BodyLimits controls
  incoming bytes and time. Response stream options specify the same
  lifetime duration for total writes and a separate write idle deadline.
  Durations are at most 24 hours. The complete object limit is 1 byte
  through 1 TiB and admits empty objects. Use an independent `Uploads`
  ceiling when a backend requires a lower upload cap.

The fixture uses one worker, one shared permit, a 65,536-byte wire body
limit, 32,771 upload bytes, 2 seconds per work phase, a 10-second body
deadline, 10 seconds between download writes and 300 seconds overall
for a worker. It allows known-size downloads through 5 GiB. See the
[executable scenarios and measurement instructions](consumer/README.md).

## Library checks

Use the pinned Linux toolchain from this directory. The native tests
cover bounds, aggregate permit identity and rejection of invalid metadata.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:ready_test
```
