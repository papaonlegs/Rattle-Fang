# Explicit rooted HTTP routes

[Issue #123](https://github.com/hvckfy/Rattle-Fang/issues/123) covers static GET and HEAD, [#218](https://github.com/hvckfy/Rattle-Fang/issues/218) covers byte ranges and [#122](https://github.com/hvckfy/Rattle-Fang/issues/122) covers upload staging. This separate HTTP/1 module consumes [the experimental Linux adapter](../linux/README.md). Its trust assumptions and outstanding official runtime prerequisites apply. The adapter requires the Fang revision with `Status::PartialContent` and opt-in `Response::head_length`.

For immutable assets already known at build time, prefer the [embedded asset approach](../../../docs/STATIC_ASSETS_EVALUATION.md). It avoids runtime path selection, descriptor pressure, blocking reads and storage administration. Use a private publication tree for content whose lifetime is managed independently of the executable.

## Configure explicit handlers

The [complete consumer](tests/routes.rt) registers a fixed URL for each object and a separate route for each method. Its short-lived test server listens only on loopback. Apply authorization, quotas and admission in the real application before invoking the helper.

```rust
use fang::{App, Request, RequestValues};
use fang_files_http::Asset;
use fang_files_linux::Root;
use std::sync::Arc;

let root = Arc::new(Root::open("/srv/example/private").unwrap());
let mut app = App::new();
for method in [b"GET".as_slice(), b"HEAD".as_slice()] {
    let directory = root.clone();
    let asset = Asset::streamed(b"/public/manual.pdf", 42, 16 * 1024 * 1024).unwrap();
    app.route(method, b"/public/manual.pdf", move |request: &Request, _: &mut RequestValues| {
        asset.respond(&directory, request)
    })?;
}
```

- A path has 2–256 bytes and starts with a slash. Nonempty components use ASCII letters, digits, dot, underscore and hyphen. Dot and dot-dot components are excluded. Compare the original path before the query string exactly. There is no percent decoding, filename inference or request-derived storage name. The configured URL supplies the MIME hint through Fang's `mime_type_for_name`. Unknown extensions get `application/octet-stream` and the response carries `nosniff`. Publish only trusted content under active MIME types and isolate untrusted user uploads on an appropriate origin.
- Set a limit for the complete object. Missing, disallowed and oversized objects return a fixed 404 before validator or range selection, even for a small slice. This keeps the full response available whenever a stale `If-Range` requires it. Directories, paths and storage diagnostics never appear in application errors.
- `Asset::new` accepts a limit of 0–65,536 bytes. Configure Fang's response body limit to cover this amount. GET buffers only the selected bytes and releases the file before sending them. A read failure before returning the buffered response maps to a fixed error.
- `Asset::streamed` accepts a limit of 0–1 TiB on a synchronous HTTP/1.1 listener. Configure a response body limit of at least 16 KiB per write and a finite write timeout appropriate for the transfer. Full and partial GETs send an exact length, use one 16 KiB scratch buffer and close the connection. A read failure after the headers terminates delivery. File I/O is synchronous and a blocked read must return before the next deadline check.
- Every lookup acquires one pinned version for metadata and all reads. HEAD emits the equivalent full-representation length and releases the version without reading data. A streamed GET moves its descriptor into a one-shot `FnOnce` producer without a mutex. Replacement of the draft, failed headers, early termination and ordinary completion all release the descriptor.
- Assign globally unique immutable positive IDs per deployment. The strong entity tag is a quoted `object-<id>`. Never reuse a published ID for another byte sequence at the same URL, including after deletion or backup restore. Allocate a new ID and install a new mapping. This is an application-maintained version identifier. The adapter does not hash the file.

## Identity representation and range handling

Only the original, identity-coded representation is supported. Exclude these routes from compression, transcoding and any middleware that edits the payload, tag, status or length. The handler emits `Cache-Control: no-transform` and `Accept-Ranges: bytes`. It never adds a content coding. Apply earlier application preconditions before calling `respond`. A matching Fang `If-None-Match` returns 304 before range evaluation.

The [core selector](../../../src/protocol/ranges.rt) follows the GET-only scope of [RFC 9110 section 14.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-14.2). HEAD ignores Range and carries full metadata on success. A single bytes field admits an inclusive start and end, an open end or a suffix. Unknown units, multiple fields or ranges, malformed syntax and reversed bounds select the full response. Decimal overflow saturates at u64 maximum after validating all digits. A large end clips to the last byte. A large suffix covers all bytes. A start at or beyond the end, a zero suffix or a valid range on an empty object yields 416 with `Content-Range: bytes */N` and zero payload length.

A satisfiable range yields 206 with `Content-Range: bytes start-end/N` and the selected length. [If-Range](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5) requires exactly one matching strong entity tag when present. Dates, weak tags, duplicates and mismatches select the full response. Field values above 8,192 bytes are ignored or fail that comparison. The helper's current tag is at most 256 bytes of quoted printable ASCII. Fang's own wire limits apply before the handler.

### Use an in-memory representation

The [standalone example](bench/memory.rt) serves immutable bytes and
requires only Fang and the standard library. Select the representation,
apply earlier preconditions and check `request.matches_if_none_match(tag)`
before evaluating the range. On a match, return 304. Otherwise call
`request.byte_range(length, tag)` with the full byte count and the
same quoted strong tag. This replaces collecting two vectors with
`header_values` and passing them to the storage selector.

Map `ByteRange::Full` to 200, `ByteRange::Partial { start, bytes }`
to 206 and `ByteRange::Unsatisfiable` to 416. The handler sets
`Content-Range` and chooses the bytes to send. Keep the same version
for all reads. Fang computes the buffered length and suppresses a HEAD
payload. The [standalone storage API](../src/ranges.rt) remains available
without a Fang dependency.

## Upload lifecycle

The [readiness adapter](../ready/README.md) uses the same
[one-file checks](../src/single_file.rt) on a bounded worker for HTTP/1.1
and HTTPS. These synchronous handlers continue to run on their caller.

Register `App::route_with_reader` with finite `BodyLimits` for total wire payload and time. Share one `Uploads` budget for active drafts and an independent file byte cap. Call `stage_body` for raw content or `stage_part` for the supported multipart profile. Both use a fixed 8 KiB read buffer and return an unpublished sealed object only after complete input. Decide authorization and content policy again before calling `commit`. Drop or discard on any refusal. A collision, write or seal failure never overwrites an existing object. A client disconnect after successful publication can lose the acknowledgement. Reconcile through an application request identifier.

The streaming multipart helper deliberately accepts one strict spelling. Use a single `Content-Type: multipart/form-data; boundary=TOKEN` with 1–70 alphanumeric, hyphen or underscore bytes. The sole part has exactly `Content-Disposition: form-data; name="file"; filename="DISPLAY"` with optional following `Content-Type: application/octet-stream`. DISPLAY is 1–256 printable ASCII bytes excluding quotes and backslash. It is discarded. The server supplies the ID independently. Require CRLF, a final closing delimiter with CRLF and no epilogue. A second part or a delimiter prefix inside the payload with a malformed suffix aborts the upload. Quoted boundaries, alternate header spellings and general multipart forms are outside this profile.

The opening delimiter and part headers together have a 1,024-byte acceptance cap. The adapter supplies one 8 KiB block at a time to Fang's `Request::multipart_stream`. The core parser retains a boundary and up to 2,052 bytes of header storage between calls. The adapter checks the exact raw header spelling before appending file bytes. It checks interruption before reads, during delivery and after sealing. A synchronous filesystem operation already under way can block. A short request, oversized object, malformed later part or interrupted stream drops the unnamed file. The adapter requires the final CRLF and successful EOF before sealing. On success the staged object retains its upload permit through the publication decision.

## Hosted Linux consumer

The client also starts a second disposable listener with a four-byte
regular-file size limit. Both raw and multipart uploads must fail after
a real partial write, leave no visible object, then publish an exact
four-byte payload and preserve it on collision. A separate read fixture
checks the exact response limit, unknown MIME fallback, directory and
writable-file rejection, HEAD errors and substitution of a symlink
between requests. The [Linux test](../linux/tests/confinement.c) covers
substitution during descriptor selection and directory replacement.
All these checks depend on the experimental Linux contract. They cannot
establish upstream support for rooted creation or selection.

Use the [paired benchmark and memory example](bench/README.md) to compare
the original and core selectors and both producer handoffs.

Run in this directory on a disposable Linux x86-64 runner satisfying the [storage assumptions](../linux/README.md). The [independent Python client](tests/routes.py) starts the built listener on an assigned loopback port using fresh synthetic objects. It reads HEAD through socket EOF, checks the digest after resuming a 1 MiB download and switches the same URL to a second immutable ID. A stale validator must then return the complete replacement even for an unsatisfiable range. The client also checks access denial, MIME, malicious or absent paths, unsuitable inodes, limits, conditional requests, early disconnects, incomplete input, oversized uploads, multipart failure after a prefix, collision and descriptor release.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:routes
bash ../linux/check-imports.sh bazel-bin/routes.verdict.axioms
timeout 90s python3 -I tests/routes.py
```
