# fang-files

Experimental staging and snapshot lifetimes for application-owned storage.
The [standalone consumer](consumer/src/main.rt) replaces an in-memory object
and reads it back. It has no SQL, Git, HTTP or digest dependency.

Share one `Uploads` per budget. Choose 1–1,024 active objects and a per-object
byte cap. An opener runs only after admission. The permit stays charged through
discard or publication, including application decision time. A failed opener
must release its own partial allocation. No queued wait or worker is implicit.

1. Select the destination from trusted application state. Reserve quota separately.
2. Call `begin(expected, (), open)` with a known length or `None`. Supply a
   `Digest` adapter instead of `()` to collect a 32-byte digest. The provider
   receives each accepted nonempty chunk once, even on partial writes.
3. Feed chunks up to 1 MiB via `upload = upload.append(chunk)?`. Drop on input
   failure, timeout, cancellation or invalid later parts. Only complete framing
   permits `finish()`, which checks the length and seals the object.
4. Inspect `ready.info()`, validate the digest and recheck authorization.
   Call `discard()` or `commit()` once. Publish metadata only after commit.
   A later metadata failure requires application reconciliation.

A backend must own its exclusive unpublished object, surface delayed errors
before publication, atomically preserve any prior version on failure, and
clean up its own staging object on discard. The guard calls discard once
on ordinary failure or drop. Backend cleanup failures require independent
recovery. Process termination can skip destructors. Operations are synchronous,
so cancellation during blocking storage I/O depends on the adapter.

Use one pinned immutable `Snapshot` for metadata and every read. Supply a
caller-resolved window only for known lengths. The byte limit applies to the
selected response. HEAD returns its length without reading. GET uses caller
storage and a 1 MiB chunk ceiling. At an unknown-length cap the next read
probes one byte for overflow. Abort the transport on any read error.
The HTTP layer owns validators, range parsing and response status.

## Byte ranges and rooted storage

The [readiness adapter](ready/README.md) connects private transfers to
Fang's HTTP/1.1 and HTTPS readiness drivers with bounded off-loop workers.
It shares the [single-file profile](src/single_file.rt) with the synchronous
HTTP helper. The [consumer](ready/consumer/README.md) exercises the in-memory
and Linux backends. Its [loopback results](ready/consumer/README.md#debian-comparison)
compare synchronous and readiness downloads alongside ordinary requests.
The [local storage results](../../benchmarks/optional/files.md) measure
staging and reads without HTTP.

The [single-range policy](src/ranges.rt) chooses a full response, one window or an unsatisfiable request for a known length. The [HTTP adapter](http/README.md) supplies strong validators, metadata, explicit literal routes and bounded streaming upload handlers. The [Linux adapter](linux/README.md) isolates the foreign filesystem assumptions, native scenarios and optional paired measurements. Each is a separate Bazel root. The host-independent transfer tests include the range decisions.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:transfer_test
```

## Platform boundary

The original consumer uses memory. The experimental Linux module relies on explicit foreign contracts. No filesystem is certified.
Rooted reads and exclusive creation require runtime contracts in
[#110](https://github.com/hvckfy/Rattle-Fang/issues/110) and
[#122](https://github.com/hvckfy/Rattle-Fang/issues/122). Never derive a path
from a client filename or reopen a validated path by name. The
[foreign contract boundary](linux/README.md#boundary-at-the-pinned-revision)
applies even when deployment-specific integration scenarios succeed.
