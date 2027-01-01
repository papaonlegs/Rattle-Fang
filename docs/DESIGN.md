# Design direction

## Status

This reference follows `master`. Fang's API is experimental. Check [release status](STATUS.md#release-and-installation) for tagged versions and the [project plan](../PLAN.md) for planned capabilities.

## API reference (unstable)

- **Build a service** — [application setup](#application-setup), [routing and handlers](#routing-and-handlers-implemented-api-not-stable), [middleware and errors](#middleware-and-error-handling-implemented-api-not-stable).
- **Read a request** — [client address](#client-address-and-trusted-proxies) and [request bodies](#chunked-request-bodies).
- **Send a response** — [metadata](#response-metadata) and [cross-origin resource sharing](#cross-origin-resource-sharing-implemented-hosted-verification-passed).
- **Run and test** — [server behavior](#serial-standalone-server-implemented-hosted-verification-passed) and [testing support](#testing-support-unstable-api).

## Purpose

Fang aims to be a lightweight, high-performance HTTP web framework for Rattle. Take inspiration from Gin's simplicity and developer experience without copying its internals. Design the request and response model around verified Rattle capabilities, not Rust compatibility.

## Target qualities (Planned)

- Correctness before breadth or speed. Keep the public surface small and test observable behavior on remote Linux CI.
- Readable applications. Make a minimal application easy to understand without framework internals.
- Composition and clear boundaries. Keep transport, routing, and shared request processing separate in responsibility without committing to a module layout.
- Predictable failures. Make errors explicit, document limits, and omit sensitive details from default responses.
- Measured performance. Profile before complex optimizations and substantiate claims with benchmarks.

## Feature areas

### Core HTTP exchange (Implemented)

The baseline single-exchange API uses blocking `std::net` TCP sockets and accepts one connection per `serve_one` call. Accept can block while idle. No ready-made general network reactor/executor was established at the selected upstream revision; that one-shot API does not provide cancellation, graceful shutdown, or concurrent handling; separate server entry points below provide bounded concurrent admission and cooperative stop. Socket operations and socket drops require unconfined code. The baseline workflow runs the pinned upstream TCP loopback test as a toolchain capability check; it does not establish Fang HTTP behavior or resource bounds.

`serve_one` accepts only `GET`; the routed entry point accepts method tokens as described below. Both accept one request per connection using HTTP/1.0 or HTTP/1.1 and an origin-form target. They require exactly three request-line tokens separated by single spaces; the version token is case-sensitive and must be exactly `HTTP/1.0` or `HTTP/1.1`. The target begins `/`. In the path, Fang accepts RFC 3986 [`pchar`](https://www.rfc-editor.org/rfc/rfc3986#section-3.3) and `/`; in the optional query, `pchar`, `/`, and `?`. A percent sign must begin a valid `%HH` triplet. Fragments, raw whitespace, controls, and non-ASCII bytes are rejected. Fang preserves target bytes without decoding or normalization and never maps them to a filesystem path.

Field names are HTTP token bytes with no whitespace before the colon and are compared case-insensitively. Field values allow SP, HTAB, and visible ASCII; other controls, DEL, non-ASCII bytes, and obsolete folding are rejected. HTTP/1.1 requires exactly one non-empty `Host`; HTTP/1.0 permits zero or one, but any present Host must be non-empty after trimming surrounding spaces and tabs. Host values must use an ASCII DNS-style name up to 253 bytes with labels of 1–63 letters, digits, or interior hyphens, optionally followed by a decimal port from 0 through 65535. Bracketed IP literals are unsupported. Host values are not resolved or canonicalized.

Without `Content-Length` or `Transfer-Encoding`, the body is empty. Fang accepts one decimal length of 0 through the configured body limit inclusive. Leading zeros and surrounding spaces or tabs are allowed; duplicates, lists and signs are rejected. Ordinary listeners reject `Expect` and `Upgrade`. See [binary preflight](#nonblocking-binary-streams) for the opt-in exception. Only routed HTTP/1.1 exchanges support [chunked request bodies](#chunked-request-bodies).

- Head lines require CRLF. A leading empty line causes a 400 and closes the connection, including before a subsequent request on a persistent connection. [RFC 9112 §2.2](https://www.rfc-editor.org/rfc/rfc9112#section-2.2) recommends ignoring at least one such line.
- The request line is at most 2 KiB including CRLF. The entire head is at most 8 KiB, counted from the first request-line byte through the final CRLF of the terminating empty line. The limit includes delimiters and permits at most 32 fields, excluding the terminating empty line.
- `serve_one` success uses the fixed body `OK\n`; response bodies are limited to 64 KiB.
- A single five-second monotonic read budget starts when `accept` returns and is shared by the head and declared body. Before each blocking read, Fang sets the socket timeout to the remaining budget; after the request is complete, it checks the clock again and discards a late result before dispatch. A scheduler pause can delay a blocking call's return, so this is not a guarantee of prompt thread scheduling. A separate five-second response-write budget starts when the send buffer does not take the whole ready response. Neither budget covers `accept` or handler execution.
- `serve_one` returns `200 OK` in the request version on success and rejects non-`GET` methods. Malformed heads, unsupported framing, and heads exceeding the line, field-count, or total head limit receive fixed `HTTP/1.0 400 Bad Request` with body `Bad Request\n`. An otherwise valid, complete head declaring more than 65,536 bytes receives `HTTP/1.0 413 Content Too Large` with body `Content Too Large\n`, without waiting for a body. Neither rejection reflects input. All responses include `Connection: close`. A recognized `HEAD` or a 204 receives neither a body nor `Content-Length`; other responses include exact `Content-Length`.
- Fang consumes exactly the declared body, including any body bytes buffered with the head. In close-after-one mode extra bytes are neither dispatched nor drained; closing with unread data may reset TCP. EOF before the complete head or body, timeout, or read failure closes without a response. A write failure can leave a truncated response.

The APIs are not stable. Upstream Rattle does not guarantee that programs terminate or stay within resource bounds.

### Chunked request bodies

All routed entry points, including one-shot, serial, concurrent and persistent serving, accept one HTTP/1.1 `Transfer-Encoding` field containing only `chunked` (case-insensitive, with optional surrounding whitespace). This does not enable reuse. The unrouted `serve_one` rejects transfer coding. Duplicate transfer fields, a transfer field with `Content-Length` in either order, coding parameters on `chunked`, and non-final `chunked` are malformed. A valid coding list without final `chunked` receives a fixed `400 Bad Request`. An unsupported coding preceding final `chunked` receives a fixed `501 Not Implemented`; Fang does not attempt to decode it.

Chunk sizes are hexadecimal. Each size line, including extensions and CRLF, costs at most 1,024 wire bytes. Fang validates and ignores token or quoted-string extensions. Total framing overhead (all size lines, data delimiters, and the final CRLF, excluding payload) is limited to 65,536 bytes per request, or to one sixteenth of `ServerConfig.request_body_limit` if that is more. `request_body_limit` separately bounds the sum of decoded chunk sizes; see [body limits](#body-limits). A zero-size chunk must be followed by an empty line. Any `Trailer` declaration or nonempty trailer section is rejected, not merged into headers.

Malformed framing receives 400; exceeding a size-line, framing-overhead or decoded-body limit receives 413. These errors and 501 use HTTP/1.0, fixed redacted bodies, and `Connection: close`; recognized `HEAD` errors omit both body and length. Incomplete EOF, idle timeout, read failure or exhaustion of the absolute request read budget closes without dispatch or a response. Chunk progress does not restart this budget; writes retain their separate budget. A valid chunked body ends at the final LF: only on successful reuse can later bytes start another request.

Once a size line is accepted, the decoder takes the part of the current input that fits in that chunk. It leaves the following CRLF to the framing parser. A buffered request also stops at the current reservation boundary. When an append needs more capacity, the reader rounds the new length up to a power of two and caps it at the reserved size. This keeps a partial first read from setting the growth pattern for the whole body. Fang checks the reservation again before consuming the next byte, even if it is framing. A streaming reader copies directly into the caller's remaining space and returns available data before waiting for a refill.

`Request::body()` contains the decoded bytes. `header_values(b"Transfer-Encoding")` still exposes the trimmed original value; no `Content-Length` is synthesized. The headers and decoded body are not a normalized message for forwarding.

### Body limits

`ServerConfig.request_body_limit` and `response_body_limit` default to 65,536 bytes each and accept 1 byte to 67,108,864 bytes (64 MiB). The one-shot functions and `testing::exchange` use the defaults. To raise a limit, pass a `ServerConfig` to `App::configure()` or to `Server`. The [large body example](../tests/consumer/large_body_example.rt) shows the effect on both framings.

- **Requests:** A body is complete in memory before middleware and the handler run. A longer declared length or chunk gets a 413 before Fang reads the excess. A body that ends early, is late or stops arriving closes the connection without a response and without a call to the handler.
- **Time:** The head and the complete body must arrive within `read_timeout`, five seconds by default, and the response must leave within `write_timeout`. Raise them for large bodies and slow clients.
- **Memory:** Fang reserves at most 65,536 bytes when a client declares a length, and adds memory as the bytes arrive. Only a worker holds a body; waiting connections hold none. So bodies in memory are bounded by the worker count times the limits. While a body grows, its old and new buffers exist together and can take up to three times `request_body_limit`. A buffered response exists twice, as the body and as the bytes to send. Copies that a handler or `multipart()` makes come on top. `request_body_budget` sets a lower bound for request bodies.
- **Budget:** `ServerConfig.request_body_budget` limits the request body bytes that all connections of a concurrent server hold together. The default, `None`, sets no such limit. The budget must be at least `request_body_limit`. A fixed-length body takes its declared length before Fang reads it. A chunked body takes 1,024 bytes and doubles its share when it needs more, up to the body limit. A request that does not fit gets a fixed `HTTP/1.0 503 Service Unavailable`, and its connection closes; it does not wait for room. Requests without a body are never refused. A request returns its share when the handler has returned or the request has failed, before Fang writes the response. The budget counts body bytes, not the extra memory of a growing body, `multipart()` copies or responses. A client can hold a share without sending the body until `idle_timeout` or `read_timeout` ends its request. The arithmetic of the shares is checked: whatever requests do, the shares and what is left add up to the budget ([GUARANTEES.md](GUARANTEES.md#shared-body-budget)).
- **Workers:** A client that sends a large body slowly occupies a worker until its body is complete or late.

Some helpers have their own limits, whatever the server allows:

| Helper | Limit |
| --- | --- |
| `Request::json()`, `json_object()`, `JsonText`, `Response::json()`, `JsonWriter` | 65,536 bytes by default; explicit JSON byte ceilings up to 64 MiB subject to HTTP/1 transport caps. Flat field access scans the document again for each lookup. |
| `escape_html_text` | 65,536 bytes of input and of output. |
| `Request::form_pairs()` | The body limit, and 32 pairs. |
| `Request::multipart()` | The caller's `MultipartLimits`, whose defaults stay at 65,536 bytes of content. |
| `Response::new()`, `text()`, `attachment()`, `set_body()` | 64 MiB. The server then answers a body above its own `response_body_limit` with the fixed 500. |

Read larger bodies [in parts](#reading-a-body-in-parts), and send large responses as a [stream](#streaming-and-server-sent-events).

### Reading a body in parts

`App::route_with_reader(method, pattern, limits, handler)` registers a handler that also receives a `BodyReader`. `route_with_reader_in` registers it in a group. `RouterBuilder` has `add_pattern_with_reader` and `add_group_pattern_with_reader`. The [body reader example](../tests/consumer/body_reader_example.rt) shows complete, partial and failed reads.

- **Limits:** `BodyLimits` belongs to the route. `bytes` accepts up to 1 TiB, and `time` up to 24 hours. They replace `request_body_limit` and `read_timeout` for the body, so the server can keep low limits for other routes. The head follows the ordinary [request-read policy](#persistent-connections), and each wait for body bytes is limited by `idle_timeout`. Independently of when the ordinary follow-up read budget starts, `time` starts with the body and includes the time that the handler takes between reads. A fresh nonempty read of an unfinished wire body checks that same budget before consuming input. A chunked read that starts with buffered input checks once at entry; if it first needs a refill, the existing refill check supplies the admission observation. Each later refill still checks the remaining budget. For a caller-owned streaming transport, a successful receive must also finish within that same total body budget; Fang samples the deadline once after the receive, before accepting its count or refilling the chunk decoder. These observations are at read and receive boundaries, not at every buffered byte. They do not impose a new hard deadline on the transport callback.
- **Reading:** For a nonempty destination, `read(buffer)` waits for body progress or completion and returns the number of bytes copied. Zero then means the end of the body. An empty destination returns zero without advancing the body, unless a previous error was latched. After an error, every further call, including one with an empty destination, returns that same error. Fang reads from the socket only when the handler asks, so a slow handler slows the client down. Fang itself holds at most the 1,024 bytes of its input buffer. `Request::body()` is empty, and `json()`, `form_pairs()` and `multipart()` see no body. The body does not count against `request_body_budget`.
- **Order:** Middleware and the handler start after the head, before the body has arrived. A declared length above `bytes` gets a 413 before either runs.
- **Reuse:** A connection can serve another request only after the reader reaches the end of the body and the usual response and admission policy permit reuse. For a fixed length, reading the last byte is enough. For a chunked body, the terminating framing must also be consumed. No additional read returning zero is required once the reader is complete. If the reader is incomplete, an ordinary response carries `Connection: close`, and Fang discards the rest within its usual limits. Unread bytes are never parsed as a request.
- **Errors:** `BodyError::Malformed` leads to the fixed 400 and `TooLarge` to the fixed 413, even if the handler has already read a part. `Interrupted` means that the client closed or was late; the connection closes without a response. In all three cases Fang ignores the response of the handler. The handler must undo its own side effects.
- **Workers:** The handler occupies its worker for the whole upload. A stop of the server does not interrupt it; `time` and `idle_timeout` bound the wait for a client.

`testing::exchange` supplies a body that has already been received in memory, so it still allows at most 65,536 bytes. The in-memory reader reaches its end when those bytes have been consumed, or immediately for an empty body.

### Routing and handlers (Implemented; API not stable)

`Route::new(method, path, handler)` copies the registration bytes and stores a function pointer of type `fn(&Request) -> Result<Response, RequestError>`. It returns `None` unless the method is a nonempty HTTP token, the path is valid under the target grammar with no literal `?`, and both fit in one request line.

`serve_one_with_routes(listener, routes)` borrows an ordered slice of routes for one exchange. It accepts any valid method token except `CONNECT` and supports [chunked request bodies](#chunked-request-bodies). Only after the head passes validation and the body is complete does routing begin. An empty table or no match yields `404 Not Found` in the request version with body `Not Found\n`; for `HEAD`, both the response body and `Content-Length` are omitted.

The handler borrows a read-only request. `method()` and `target()` expose the original bytes; `path()` stops before the first literal `?`. `body()` borrows the exact request-owned payload as bytes, without text decoding. Matching compares both method and path byte for byte: case, trailing slashes, dot segments, and percent escapes are significant. The query never participates. Fang does not dispatch by prefix or decode the path.

`peer_addr()` returns the address and port of the connection's peer, as the listener reported them when it accepted the connection. Every request on a persistent connection returns the same value. Behind a reverse proxy it is the proxy's address, not the client's. `X-Forwarded-For`, `Forwarded` and other fields never change it. Requests from `testing::exchange` have no connection, so the result is `None`. `client_ip()` returns the address of the client, for which an application can [trust its proxies](#client-address-and-trusted-proxies).

Request header lookups ignore ASCII name case and borrow bytes from the request. HTTP/1 parsing trims surrounding spaces and tabs. HTTP/2 lookups see the mapped initial fields, including normalized Host and Cookie, without pseudo-fields or trailers. A missing or invalid name has no matches. An empty value is still present. Lookups preserve commas and interior whitespace.

- `header(name)` returns the first matching value as `Option<&[u8]>`. Use it when later occurrences can be ignored.
- `has_header(name)` reports presence, including empty and repeated fields.
- `unique_header(name)` returns `Ok(None)` for absence, `Ok(Some(value))` for exactly one occurrence and `Err("repeated header")` for two or more, even when the values agree.
- These three methods scan existing fields without allocating. `header_values(name)` collects every matching slice into a vector in request order.

For a required singleton, handle duplicates and absence separately before interpreting the bytes. The [input example](../tests/consumer/input_example.rt) maps these cases to field errors.

```rust
let tenant = match request.unique_header(b"X-Tenant") {
    Ok(Some(value)) => value,
    Ok(None) => return Err(InputError::new(InputErrorKind::Missing, b"X-Tenant".to_vec())),
    Err(_) => return Err(InputError::new(InputErrorKind::Duplicate, b"X-Tenant".to_vec())),
};
```

Uniqueness says nothing about a field's grammar. For Basic credentials, the optional [fang-auth extractor](../packages/fang-auth/README.md#extract-basic-credentials-before-a-transfer) checks a single Authorization field, decodes into bounded caller storage and lends the result to the application's verifier.

`cookies()` borrows name and value pairs from every `Cookie` field in wire order. It splits each field on `;`, trims spaces and tabs around each pair, and splits at the first `=`. A name must be a nonempty HTTP token and is case-sensitive. A value is raw: it can be empty, contain further `=` bytes, or keep surrounding quotes, and it is never percent-decoded. Because `;` always separates pairs, a quoted value cannot contain it. Repeated names stay in order; a client can send the same name for several paths or domains, so an application that expects one cookie should reject a repeat. No `Cookie` field yields no pairs. An empty field, an empty segment such as a trailing `;`, a pair without `=`, an invalid name, or more than 64 pairs in total yields `"invalid cookie"` with no partial result. Cookies are untrusted client input.

`raw_query()` borrows everything after the first literal `?`, distinguishing `None` from `Some` with zero bytes. `query_pairs()` returns owned byte pairs in wire order, including duplicates. It splits on literal `&` and the first literal `=` before decoding. Empty segments are skipped; a bare key has an empty value. `%HH` decodes once, `+` becomes space, and `%2B` remains a literal plus. Decoded high bytes need not be UTF-8. An empty key, invalid escape, decoded C0 or DEL, or more than 32 pairs yields a fixed error label and no partial result. The request-line cap bounds decoded size. Invalid wire escapes already fail head validation.

`Request::query_u64(name) -> Result<Option<u64>, QueryIntegerError>` converts the only value of one query name to an integer from 0 to 18,446,744,073,709,551,615. It works in a fixed order:

1. Split and decode the entire query with the `query_pairs()` rules. Any failure, including one in an unrelated pair or a 33rd pair, returns `InvalidQuery`.
2. Compare decoded names byte for byte. No match returns `Ok(None)`; more than one match returns `Repeated`, whatever the values are.
3. Check the decoded value. A bare name or a name with nothing after `=` returns `Empty`. Any byte other than an ASCII digit returns `NotInteger`, even when the digits before it would overflow.
4. Convert the digits. A value above the maximum returns `OutOfRange`; it never wraps or saturates.

Percent-encoded digits are accepted because decoding comes first: `%31` is `1`, while `%2531` decodes once to `%31` and is `NotInteger`. A literal `+` decodes to a space, so `+1`, `%2B1`, and `-1` are all `NotInteger`. Leading zeros are allowed, and only the request-line cap limits their number. Errors carry no submitted bytes, and the handler chooses the response. An incomplete or non-hexadecimal escape never reaches a handler: head validation rejects it with the fixed 400. An escape such as `%00` passes head validation and returns `InvalidQuery`. Each call decodes the query again, one component at a time in a reused buffer; use `query_pairs()` directly to read several values or repeated names. The [consumer example](../tests/consumer/query_integer_example.rt) maps each outcome to a response.

`Request::form_pairs() -> Result<Vec<(Vec<u8>, Vec<u8>)>, RequestError>` applies the same pair rules to `body()`, not the query. It requires exactly one `Content-Type` field: after trimming field-edge spaces and tabs, the media type must match `application/x-www-form-urlencoded` case-insensitively, with no suffix except the literal `; charset=utf-8`. A missing or duplicate field, comma list, other type or parameter, or invalid pair returns `"invalid form"` with no partial result. The suffix does not validate UTF-8. With a matching type, an absent or empty body returns zero pairs.

`Request::multipart(&limits)` reads a `multipart/form-data` body into owned parts; see [multipart form data](#multipart-form-data).

The transport enforces its configured [body limit](#body-limits) before dispatch for both fixed-length and chunked requests. Pair decoding cannot increase the byte count. The helper sends no response: handlers can choose a 400 or map failure to Fang’s fixed 500. Filesystem uploads remain Planned.

`Response::new(status, body)` takes ownership of at most 64 MiB (67,108,864 bytes). When sending, the server enforces its own `response_body_limit` (65,536 bytes by default) and answers a longer body with the fixed 500, as [body limits](#body-limits) describe. `Status` selects one of 200 `Ok`, 201 `Created`, 202 `Accepted`, 204 `NoContent`, 205 `ResetContent`, 206 `PartialContent`, 304 `NotModified`, 400 `BadRequest`, 401 `Unauthorized`, 403 `Forbidden`, 404 `NotFound`, 406 `NotAcceptable`, 409 `Conflict`, 410 `Gone`, 412 `PreconditionFailed`, 415 `UnsupportedMediaType`, 422 `UnprocessableContent`, 429 `TooManyRequests`, 500 `InternalServerError`, 502 `BadGateway`, or 503 `ServiceUnavailable`, or `Other` from `Status::from_code(code)`. Construction returns `None` above the body cap or for a nonempty 204, 205 or 304. Fang does not add status-specific metadata: a 401 must carry an application-chosen `WWW-Authenticate` challenge added with `add_header`, `Retry-After` for 429 or 503 is optional, and a 304 should repeat the validators, such as `ETag`, that the 200 would carry. Fang does not automatically evaluate conditional request fields; the explicit `Request::matches_if_none_match` query below helps the application decide when a 304 applies. Status 405 and redirects are available only through the router, `Response::redirect` and `Response::redirect_with`, which add `Allow` and `Location`. A handler can send 500 with its own body through `Status::InternalServerError`, or return `ApplicationError::Internal` for the fixed redacted 500. Adding variants to this unstable public enum can break exhaustive matches. `HEAD` handlers run normally; metadata is sent, but neither a payload nor `Content-Length` is sent for `HEAD`, 204 or 304. A 205 never carries a payload; its response to a non-`HEAD` request carries `Content-Length: 0`, and its response to `HEAD` omits the length like any other.

`Status::from_code(code)` checks a numeric status and returns `Some(Status::Other(_))` only for a registered 4xx or 5xx code that Fang does not reserve: 400–404, 406, 409, 410, 412, 415, 416, 421–425, 428, 429, 451, 500, 502–504 and 506–508. It returns `None` for informational, success and redirection codes, for unregistered codes and 418, for 511, which [RFC 6585 §6](https://www.rfc-editor.org/rfc/rfc6585#section-6) reserves for intercepting proxies rather than origin servers, and for the statuses that describe Fang's own framing and connection handling: 405, 407, 408, 411, 413, 414, 417, 426, 431, 501 and 505. The status line uses the registered reason phrase. It always returns `Other`, even for a code that also has a named variant; both send the same status line. Fang writes application responses in the request version. Method tokens are routing keys, not full HTTP method implementations; Fang does not tunnel for `CONNECT`. Handler execution is not subject to either I/O deadline.

### Conditional response selection

`Request::matches_if_none_match(entity_tag: &[u8]) -> Result<bool, RequestError>` ([#108](https://github.com/hvckfy/Rattle-Fang/issues/108)) is an explicit, read-only query for an **existing selected representation** on GET and HEAD. Call it after selecting the representation and evaluating any earlier applicable preconditions. Pass the application's current entity tag, including the quotes and optional case-sensitive `W/` marker. The selected tag must be valid in Fang's printable-ASCII response-field subset; an invalid or overlong application tag returns the fixed error `"invalid entity tag"` on GET/HEAD. Other methods return false without evaluating the condition or application tag. The query does not generate an entity tag, set a header, mutate the representation, or select a response status.

The [bounded parser](../src/protocol/validators.rt) validates an incoming list across all matching fields in wire order, including their implicit separators. It borrows bytes, scans the request fields once without collecting a vector, and checks each quoted tag and the complete list before returning a match. Its independent ceilings are 32 field values, 8,192 aggregate field-value bytes and 2,048 bytes per field value or application tag; the existing transport limits still apply. In an incoming opaque tag, commas and backslashes are literal bytes, not list separators or escapes. The incoming grammar includes non-ASCII opaque bytes; the application's currently emit-able tag subset remains printable ASCII. Weak comparison ignores the weak marker but preserves exact opaque bytes. See [RFC 9110 §§8.8.3 and 13.1.2](https://www.rfc-editor.org/rfc/rfc9110.html#section-8.8.3).

For the [status consumer](../tests/consumer/status_example.rt), `GET /cached` and `HEAD /cached` select the existing representation tagged `"v1"`. Both 200 and 304 responses include `ETag: "v1"`. A 200 GET sends `Content-Length: 3` and the bytes `v1\n`. HEAD and 304 responses omit both the body and `Content-Length`.

| If-None-Match value after request parsing | Query result | GET | HEAD |
| --- | --- | --- | --- |
| Absent, empty list, or no weak match (e.g. `"V1"`) | `Ok(false)` | 200 | 200 |
| Sole wildcard `*` | `Ok(true)` | 304 | 304 |
| Matching strong tag `"v1"` or weak match in a valid list such as `"other", W/"v1"` | `Ok(true)` | 304 | 304 |
| Invalid or over-cap list, including `*, "v1"` or `"v1", not-a-tag` | `Ok(false)` | 200 | 200 |

An invalid application tag instead returns `Err("invalid entity tag")` before evaluating the header. The example uses a fixed valid tag and maps query errors to `ApplicationError::Internal`.

Handlers opt in explicitly. The application chooses the representation, supplies its tag and controls cache policy and authorization. The query leaves other preconditions, date validators and their precedence to the caller.

### Select a single byte range

Call `Request::byte_range(length: u64, strong_etag: &[u8]) -> ByteRange`
after authorization, representation selection and earlier preconditions.
Pass the full length and the quoted strong tag for the same immutable
bytes. For example, the [in-memory handler](../packages/fang-files/http/bench/memory.rt)
returns 304 immediately when `matches_if_none_match` succeeds. Otherwise
it selects a window and sets the status and headers itself. The
[loopback client](../packages/fang-files/http/bench/memory.py) exercises
the handler without a filesystem or storage package.

| Result | Response for a selected GET representation |
| --- | --- |
| `ByteRange::Full` | Send 200 and all bytes. Omit Content-Range. |
| `ByteRange::Partial { start, bytes }` | Send `Status::PartialContent` (206) and exactly `bytes` bytes starting at `start`. Set `Content-Range: bytes start-last/length` with inclusive `last = start + (bytes - 1)`. |
| `ByteRange::Unsatisfiable` | Send 416 with `Content-Range: bytes */length`. The example sends an empty body. |

Only GET selects a range. A single `bytes=first-last`, `bytes=first-`
or `bytes=-suffix` can select a nonempty interval. End positions and
suffix lengths clip to the representation. A start at or beyond the
length, a zero suffix or a valid range on an empty object is
unsatisfiable. The selector checks every digit and caps overflowing
decimal numbers at `u64::MAX` before comparing the endpoints. If both
endpoints overflow, the capped start is already outside the object and
the result is 416. Missing, malformed, reversed, repeated or multiple
ranges and unknown units select the full representation.

With If-Range, selection requires one exact match to a valid strong
application tag of at most 256 bytes. A weak tag, date, mismatch,
malformed tag or repeated condition selects the full representation
even for an otherwise unsatisfiable range. The [selector](../src/protocol/ranges.rt)
borrows both fields in one pass without collecting `header_values`.
Each field value has an 8,192-byte ceiling. Larger values select the
full representation if admitted by the transport. Requests that skip
this method incur no range scan.

The [file route](../packages/fang-files/http/src/lib.rt) uses the same
decision with a retained snapshot. It checks the complete object's
limit before selection so a failed If-Range can safely fall back to
200. Do not transform or compress a different representation after
selecting offsets. Consumers without Fang can still call the
[standalone selector](../packages/fang-files/src/ranges.rt).

HEAD ignores Range. For an empty buffered 200 or 206 draft, call `Response::head_length(bytes)` once to declare the length of the corresponding GET without reading its payload. The limit is 64 MiB. A rejected call leaves the draft unchanged. `set_body` clears the hint. GET and other methods always use the actual buffered length. Without an explicit hint, ordinary HTTP/1 HEAD omits Content-Length and HTTP/2 keeps its buffered-length behavior. Streaming responses use their separate length option.

### Multipart form data

`Request::multipart(&limits) -> Result<Vec<MultipartPart>, MultipartError>` copies the parts of a complete `multipart/form-data` body into memory in wire order. `Request::multipart_stream(&limits) -> Result<MultipartStream, MultipartError>` reads the request's content type and copies the boundary and limits. It leaves reading the body to the caller. Both parsers work on decoded body bytes, after HTTP framing. Neither opens files. The [upload example](../tests/consumer/upload_example.rt) handles the same text field and file with both APIs.

Each buffered `MultipartPart` owns its `name`, optional `filename`, optional `content_type` and `data`. A part with a filename is a file even if the filename is empty. Control names can repeat. Treat all values as untrusted. A filename is display text that can contain `../`, separators or a drive letter and must never select a path. Fang does not compare the declared media type with the content.

`MultipartLimits` sets inclusive limits for the number of fields and files, the content bytes of each field and file, and the total content bytes. Defaults are 32 fields of 16,384 bytes, 8 files of 65,536 bytes and 65,536 bytes in total. The [buffered body limit](#body-limits) also counts delimiters and part headers, so one default buffered request cannot carry a 65,536-byte file. On a reader route, set `BodyLimits` for the whole body including that overhead and for elapsed time. Raise `file_bytes` and `total_bytes` separately for larger uploads.

- **Boundary:** The request needs exactly one `Content-Type` field with one `boundary` parameter. Parameters can appear in any order; their names and the media type ignore ASCII case, and whitespace is allowed only around `;`. The value is a token or a quoted string of 1–70 characters from the RFC 2046 boundary set and cannot end with a space. Other well-formed parameters are ignored, with at most 8 in total and no repeated name.
- **Framing:** The first delimiter starts the body, and only an optional CRLF can follow the closing delimiter. A preamble, an epilogue, whitespace padding, bare LF line endings, and any other bytes after a complete delimiter are errors. Content that only resembles a delimiter is preserved. A closing delimiter without parts yields no parts.
- **Part headers:** A header block has at most 2,048 bytes and 8 fields, without line folding. It needs one `Content-Disposition: form-data` field with one nonempty `name`; `name` and `filename` are limited to 256 bytes each. Repeated parameters and extended ones such as `filename*` are errors. In quoted values `\"` and `\\` are escapes and any other backslash is literal; percent sequences such as `%22` are not decoded. `Content-Type` can appear once and is returned as sent. `Content-Transfer-Encoding` can appear once and must be `7bit`, `8bit` or `binary`. Other fields are ignored.

`MediaType` reports an unusable request type or boundary, `Malformed` reports invalid or truncated framing and metadata, and `Limit` reports an exceeded caller limit or part header bound. These errors carry no input. The first failing part determines the error. Its delimiter must complete before a header or content error takes precedence. An invalid or truncated delimiter therefore gives `Malformed` even after excess content. The streaming parser stops forwarding excess bytes immediately and waits for that delimiter to determine the error. The buffered parser discards all parts on failure. The handler chooses the HTTP status.

Feed only new bytes to `parser.push(block, &mut sink)`. A block can end anywhere, even inside a delimiter or a part header. The synchronous sink receives a `MultipartEvent::Begin { name, filename, content_type, headers }`, zero or more nonempty `Data(bytes)` slices and an `End` for each successful part. The raw `headers` exclude the terminating CRLF pair. All slices are borrowed only during that callback. The [in-memory sink](../tests/consumer/upload_example.rt) copies just the selected file bytes and remembers whether the title had content. The input buffer can be reused after each call.

`End` completes one part. Publish staged output only after reaching body EOF and calling `parser.finish()` successfully. A stricter profile can check `parser.has_final_crlf()` before consuming the parser. A failed push ends delivery with `MultipartStreamError::Input(MultipartError)` or `MultipartStreamError::Sink(E)`. Returning `Err(E)` from the sink stops the call immediately. On a read error, cancellation or parse failure, drop the parser and discard all staged output. The [file adapter](../packages/fang-files/http/README.md#upload-lifecycle) keeps an anonymous file private through those checks.

The streaming parser retains counters, a delimiter of at most 74 bytes and up to 2,052 bytes of header storage including the terminator. It holds no file contents between calls. Temporary parsed metadata, the input block, sink storage and allocator overhead are separate costs. The buffered parser copies accepted contents once, up to `total_bytes` in addition to the request body and metadata. Neither API interprets nested multipart bodies or accepts `multipart/mixed` as the request type.

### In-memory attachments

`Response::attachment(filename: &[u8], body: Vec<u8>) -> Result<Response, ApplicationError>` takes ownership of at most 64 MiB of application-supplied bytes and returns a 200 response with `Content-Type: application/octet-stream` and one `Content-Disposition: attachment; filename="..."` field. The filename must be 1–128 ASCII bytes, start with a letter or digit, and otherwise contain only letters, digits, `.`, `_`, or `-`. Invalid names and oversized bodies return `ApplicationError::Internal`; Fang never rewrites the name. The configured server response cap still applies: an oversized response becomes the existing redacted 500, without attachment metadata. HEAD retains both fields but omits the body and `Content-Length`.

The filename is an advisory label, not a local path. The constructor does not consult the request, open files, infer MIME types, process ranges, or stream the body. Root containment, symlink handling, static-file serving, and templates remain Planned; the filename grammar provides no filesystem guarantees.

### MIME types by name

`mime_type_for_name(name: &[u8]) -> &'static [u8]` chooses a media type from an application-provided name. Pass the result to `content_type(value)`; no response constructor calls it.

| Extension | Media type |
| --- | --- |
| `css` | `text/css` |
| `csv` | `text/csv` |
| `gif` | `image/gif` |
| `htm`, `html` | `text/html` |
| `jpeg`, `jpg` | `image/jpeg` |
| `js` | `text/javascript` |
| `json` | `application/json` |
| `pdf` | `application/pdf` |
| `png` | `image/png` |
| `svg` | `image/svg+xml` |
| `txt` | `text/plain` |
| `webp` | `image/webp` |
| `woff2` | `font/woff2` |

The extension is every byte after the last `.`. It must equal a listed entry, ignoring ASCII letter case only. Earlier dots have no effect: `page.html.png` is `image/png` and `page.html.gz` is unknown. A leading dot counts, so `.html` is `text/html`. An empty name, a name without a dot, a trailing dot, and any other extension, including one with spaces, control bytes, path separators or non-ASCII bytes, yield `application/octet-stream`.

The name is opaque bytes. Fang does not validate it, decode percent escapes, split it into path components, or require UTF-8; bytes before the last dot never affect the result. A match says nothing about the content: Fang neither opens files nor inspects the body. Browsers can execute scripts in `text/html` and `image/svg+xml`, so do not derive the type of untrusted content from an untrusted name.

The result never includes a charset because a name does not establish the text encoding. For known UTF-8 text, pass an explicit value such as `text/html; charset=utf-8` to `content_type` instead.

### Compiled pattern routing (implemented; hosted verification passed)

`RouterBuilder::new(middleware)` starts a table separate from legacy `Route` slices. Register `add_pattern(method, pattern, handler, middleware)`, then consume the builder with `build()`. `serve_one_with_router(listener, router)` borrows the resulting reusable router for one synchronous exchange. It uses the same parser, deadlines, callback results, error redaction, and response framing as exact routing.

Patterns use the existing origin-form path and method limits. A literal segment compares raw bytes. A whole `:name` segment matches one nonempty segment; a terminal `*name` matches the remaining nonempty suffix, including slashes. For example, `/file/*rest` matches `/file//` with `rest` equal to `/`, but not `/file/`. Names start with an ASCII letter or underscore and continue with ASCII letters, digits or underscores. Empty names, embedded markers, duplicate names, and more than 16 captures are errors. The query never participates. Slash runs, trailing slashes, case and percent-escape spelling are significant.

`RouteGroup::new(prefix, middleware)` and `group.nested(prefix, middleware)` own their literal prefixes and callback lists. `builder.add_group_pattern(group, method, pattern, handler, middleware)` concatenates the prefixes and local pattern exactly as supplied: `/api` plus `/` is `/api/`, not `/api` or a prefix match for `/apix`. Registration copies its inputs. An invalid registration returns an error without adding a route. After composition, two patterns for the same method cannot have identical literal segments and capture kinds in the same positions, even with different capture names.

Dispatch scans the flat route table. Among **complete** matches for the requested method it compares segment kinds left to right: literal before parameter before wildcard. Registration order does not break ties. Before the first callback, only the winner's capture names and byte ranges are stored on the request. `request.param(name)` borrows the corresponding raw bytes from `request.path()` or returns `None`. Middleware runs router-wide, outer group, inner group, then route-local, in insertion order at each level. The first early response or error skips the rest, including the handler.

A path miss returns the fixed 404. A matching path without the requested method returns 405 with `Allow` containing every explicitly registered method matching the complete path, even on less specific patterns. The list is byte-sorted, case-sensitive, deduplicated and separated by `, `. `build()` rejects a table if **all** distinct methods, including separators, would exceed 2048 bytes. No `HEAD` or `OPTIONS` is inferred. Neither misses nor 405 responses enter middleware; the usual `HEAD` body and length suppression applies. Legacy exact routes still use first registration and return 404 for wrong methods.

The [nested group consumer example](../tests/consumer/group_example.rt) checks captures, short circuits and exact HTTP/1.0 and HTTP/1.1 wire responses on loopback. Its hosted Bazel target is `//:group_example_test` in `tests/consumer`.

### Serial standalone server (implemented; hosted verification passed)

`Server::bind(address, config)` validates the settings, binds one owned TCP listener, and returns startup/listener errors directly. Use an explicit address such as `127.0.0.1:0`; `local_addr()` reports the assigned port. The listener is nonblocking so `run(routes, middleware, stop)` or `run_with_router(router, stop)` can observe a one-way `AtomicBool` stop flag while idle. The serial loop polls at approximately 10 ms, subject to scheduler delays. It creates no worker threads and serves one close-after-one request per accepted connection.

`ServerConfig.listen_backlog` selects the requested Linux listen queue limit, separately from the connection slots of the concurrent server. The default is 4,096, which Linux caps at `net.core.somaxconn`. A burst of new connections that overflows the queue makes the kernel drop SYN packets, and each affected client retries after about one second; the [backlog comparison](../benchmarks/diagnostics.md#fang-listen-backlog-comparison) measures this at 128. Time in the kernel queue does not count against Fang's read timeout, which starts at accept. Select a smaller value to bound that wait. Both bind methods reject values outside `1..=2147483647` with `InvalidInput` before resolving the address. Callers that enumerate every `ServerConfig` field must supply the new field; callers using `..ServerConfig::default()` retain the default.

On the official pinned Rattle toolchain, `TcpListener::bind` first opens the listener with backlog 128. Fang immediately calls `listen` again on that same owned socket, before nonblocking setup or reporting readiness. There is a small initial window at the upstream default. Linux can cap either request at `net.core.somaxconn`. A negative descriptor produces `EBADF`; a Linux errno from `listen` propagates, and an unexpected return produces `InvalidData`. On setup error the listener is dropped, not returned. The [upstream initial-backlog API](https://github.com/anthropics/rattle/pull/1439) is a proposal, not a dependency. When an official pinned revision supports the initial parameter, replace the second call after parity checks and proof-enabled CI.

`ServerConfig` defaults both request and application response body caps to 65,536 bytes and idle, total-read, and total-write timeouts to five seconds. Each cap must be in `1..=67108864`, as [body limits](#body-limits) describe; each timeout must be positive and no longer than 24 hours. This conservative maximum keeps the per-call socket timeout finite on the supported Linux runner. The request cap is enforced after validating the head and before reading the body; an over-cap declaration receives the fixed 413. The response cap applies only to callback responses; an over-cap response becomes the fixed redacted 500. Protocol-generated responses are not constrained by the lower application response cap. The request line, request head, field count, response metadata, and JSON limits remain unchanged.

When the process or the system runs out of file descriptors (`EMFILE`, `ENFILE`) or lacks memory for a socket (`ENOBUFS`, `ENOMEM`), the serial and concurrent servers keep running. They stop admitting and try `accept` again about every 10 ms, so new connections wait in the listen queue. Accepted connections continue, and a stop is still observed. [Descriptor limits](#descriptor-limits) lists what a concurrent server needs. Fang does not log or report the shortage. Errors of one pending connection are retried at once, and every other accept error is fatal.

On an accepted connection, idle timeout bounds one receive inactivity interval, while the read timeout is one monotonic total from accept through complete request head and body. Each blocking receive uses the smaller remaining total budget and idle interval; receiving progress does not restart the total. The write timeout is a separate monotonic total that begins after application response preparation, at the first wait for the client. A response that the send buffer takes at once does not spend this buffered-response write budget. Neither timeout interrupts middleware or handler execution; a handler can check its own [deadline and connection](#deadlines-and-lost-clients). A timed-out connection closes; a write timeout may leave a partial response.

Stop is cooperative. A stop racing with admission may permit one exchange, and an active synchronous callback must return before `run` can stop. No handler interruption, hard shutdown deadline, or queued-connection drain is promised. A polling interval and operating-system scheduling mean idle stop has no strict real-time bound. The proof-enabled downstream [`//:standalone_server_test`](../tests/consumer/BUILD.bazel) and extracted-archive reproduction target verify this behavior on the pinned Linux runner. The tests do not claim kernel write-backpressure coverage.

### Bounded concurrent server

The default `Server::bind` policy remains close-after-one for serial and concurrent servers. Both support the opt-in [persistent connection policy](#persistent-connections).

`Server::run_concurrent(router, stop, limits)` opts a compiled router into concurrent dispatch. `ConcurrentConfig` requires a fixed worker count (1–1024), queue capacity (1–1024), and drain timeout (zero through 24 hours). Invalid limits return `InvalidInput` before any worker starts. An operating-system thread limit may prevent a valid configuration from starting; a spawn failure is returned after joining any workers already started. Increasing the configured count does not make callbacks asynchronous. These limits do not apply to serial serving.

Each accepted connection holds one of `workers + queue_capacity` slots until its last response. It holds a worker only from the first byte of a request to the end of the response, so connections that wait for a request leave the workers free. One acceptor owns the nonblocking listener. It timestamps each accepted socket and gives it a slot, or closes it immediately when every slot is in use, without parsing or sending a 503. At most one extra socket is being admitted beyond the slots; the kernel listen backlog is separate. A slot becomes free only after the last response is sent, so a client that reconnects at once can be refused while every slot is in use. The pinned [accept implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/net/socket.rt) requests close-on-exec, not nonblocking mode, for accepted sockets.

The workers share one `epoll` instance. At most two of them wait for reports at a time, and the others rest. A worker that takes a report calls a resting one first if no other worker waits, so a report never waits for a handler while a worker rests. A worker that finds two others waiting first takes a report that is ready, and rests only if there is none. While more workers are busy than there are CPUs, a worker whose turn has lasted 100 microseconds, including its wait for a report, lets other threads run before it takes its next report, so the kernel rarely stops it in the middle of a request. A fixed pool with no surplus workers skips both the turn clock and the crowding check. Adaptive pools keep both checks because the worker count can change. A handler that computes for longer than a scheduler time slice can still be stopped. Calls to resting workers follow one another: in a burst, each further report waits until the called worker has woken. Each HTTP socket keeps one edge-triggered registration, which reports new bytes or a close to one worker. Arrivals that come before a worker takes the report can share it, so nothing depends on the number of reports. The worker that takes the connection from its slot owns the socket and answers every request that it has read, then closes the socket or returns it to its slot. A report that comes while a worker owns the connection serves nothing and leaves a mark in the slot. When the connection returns, the worker arms the registration again only if that mark is set, if its last receive filled the buffer, or if the report said that the peer has closed or the socket has failed. Arming reports everything that is still unread, so no request or close is lost. In all other cases a later arrival makes a new report, and the return needs no system call. Upgraded sessions and [owned continuations](ASYNC_HANDLERS.md) use one-shot registrations. A waiting connection has no buffered bytes, except for the unread suffix that a waiting continuation keeps. A report names the slot and its turn; a worker ignores a report whose turn has passed, so a late report cannot reach the next connection of a slot. The pinned [`epoll` contracts](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L2020-L2237) do not relate a report to the token of a registration; Fang relies on Linux for that. Ready requests start in the order in which they become readable, not in the order in which connections were accepted. Requests on one connection never overlap, but different workers can serve them.

Partially received requests, synchronous callbacks and blocked writes still occupy workers. The time from accept to the first byte, including any wait for a worker, counts against the first request's read budget. The flag-based acceptor checks the deadlines of waiting connections about every 10 ms. With wakeable shutdown the acceptor can arm a timer for a quiet connection’s next deadline. A connection that sends nothing within the idle timeout closes, even while every worker is busy. Each socket closes by dropping its [owned descriptor](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/os/fd/owned.rt). A registered socket leaves `epoll` first. Otherwise the kernel, if it is looking at the socket for a worker that waits for reports, would close it only when that worker returns, and the client would wait for the end of the connection meanwhile.

With `run_concurrent`, set the one-way stop flag to end admission. The idle acceptor polls about every 10 ms. Admission racing with either kind of stop can add one more socket. At the transition to draining, the acceptor lets no waiting request start, closes the listener and publishes a monotonic cutoff. Strictly before the cutoff, workers can start first requests and the follow-ups that have already arrived. Connections whose request has not started by then close without waiting for active handlers. A connection that is still silent after accept can therefore delay the return until the cutoff or its idle timeout; one that is silent after a response closes at once. Scheduling may delay disposal. Zero drain time permits no waiting request after the transition. A fatal accept excludes waiting requests before releasing the listener. Accept, `epoll` wait and worker startup failures skip drain, wake started workers, wait for them, and return the error. If the kernel refuses to watch an accepted connection, only that connection closes, without a response.

The cutoff is **not** a deadline for returning from `run_concurrent`. An exchange already taken by a worker keeps its I/O deadlines, and synchronous callbacks must return before shutdown completes. A panic aborts the process. Fang installs no signal handler and does not change the process signal mask. Applications using Rattle's `Signals::new` must register before the first thread spawn attempt, including any call that starts Fang workers.

#### Descriptor limits

A concurrent server can hold `workers + queue_capacity + 1` sockets, plus the listener and two descriptors for worker readiness. With [wakeable shutdown](#wakeable-shutdown), also budget four descriptors per fixed pool and one per shared control. A fixed server can also hold descriptors for [owned waits](ASYNC_HANDLERS.md):

| Wait | Descriptor | Open until |
| --- | --- | --- |
| `Response::defer_after` | one timer (`timerfd`) | its callback has returned, or the wait is cancelled. A wait lasts at most its delay (up to 60 seconds) plus `read_timeout`, of which at most 60 seconds count |
| Owned-result completion | one event counter (`eventfd`) | its last owner is dropped. The connection waits at most `read_timeout` or a shorter `handler_timeout`, but a `CompletionSender` that the application keeps has no time limit and can outlive the server |
| `Response::defer_readable` | none; it takes over a socket that the application opened, so count that one with the application's descriptors | |
| WebSocket session | none besides its socket | |

These waits [share one count](ASYNC_HANDLERS.md), `queue_capacity` or the `extra_count` of a completion listener. A timer leaves the count before its callback runs, and each worker runs one callback at a time. So timers and event counters add at most that count plus `workers`.

Set the descriptor limit (`ulimit -n`) above the total, with room for standard streams and every file or socket that the application opens. The total is not a limit for the whole process. The largest configuration needs more than 1,024 descriptors, a common soft limit. Fang does not change the limit, and handlers must expect their own calls to fail during a shortage. If a timer or an event counter cannot be created, the request gets a 503.

#### Wakeable shutdown

Use `let shutdown = fang::Shutdown::new()?` for a fixed HTTP/1 pool on Linux. Compile the application with `app.into_router()?`, bind a `Server` with the desired configuration and call `server.run_concurrent_with_shutdown(&router, &shutdown, limits)`. Keep a shared reference in the controlling thread and call `shutdown.stop()?` to end admission. The listener follows the same capacity and drain rules as `run_concurrent`. The current release archives predate this entry point.

A control owns one nonblocking `eventfd`. A successful stop wakes all listeners sharing it, including a listener entering its wait concurrently. The flag stays set and the event stays readable. Use a new control for the next run. Check `is_stopped()` to observe the flag. If notification fails, the flag stays set and the caller can retry `stop()`. For a caller-owned nonblocking listener, `shutdown.wait(&listener)?` returns a readiness hint. Check the flag again before attempting to accept and handle a competing acceptor or an interrupted wait.

During traffic, admission keeps the short listener poll. Once activity subsides, an empty pool arms a one-shot hint so a worker can wake alongside the acceptor. Only the acceptor takes sockets. For parked HTTP connections the acceptor schedules the next idle or read deadline. A worker publishing a new deadline can wake it to recompute the timer. Deferred, upgraded and closing connections can still require short checks. The first request after a pause can take longer. See [the measured trade-offs](https://github.com/hvckfy/Rattle-Fang/issues/640).

Each such pool adds an admission `epoll` descriptor, a local failure bell, a rescheduling event and a `timerfd`. Setup errors propagate to the caller. A worker failure wakes its own acceptor without stopping unrelated listeners. Existing `AtomicBool` entry points retain periodic checks because storing a flag cannot wake a blocked kernel wait. The adaptive and owned-completion entry points keep their existing controls.

#### Adaptive worker pool

`Server::run_adaptive(router, stop, limits)` and `App::run_adaptive_on(address, stop, limits)` opt into adaptive workers. `AdaptiveConfig` requires at least two workers, an explicit maximum up to 1,024, an extra connection-slot count from 1 through 1,024, a positive quiet interval and a drain timeout. The slot budget is maximum workers plus extra slots. Fixed and serial servers retain their previous configuration.

The acceptor observes ready parked HTTP sockets without consuming their readiness reports when no worker is resting. It does not treat backpressured or upgraded-session sockets as pending HTTP demand. It starts growth only when ready work exceeds the readiness watchers' capacity. It starts at the configured minimum and can reserve a batch no larger than observed unmet ready demand, the current worker count or the remaining maximum; the reservation rechecks watcher and resting capacity. A refused initial spawn fails startup; a refused growth batch releases its unstarted reservations and delays retries for one second while started workers continue serving. Finished handles are joined before new reservations.

If no saturation is observed for the configured quiet interval, the acceptor may retire uncalled resting workers without reducing the pool below its minimum. It checks the current watch counters before notifying them. It never interrupts a running handler or retires a readiness watcher. This is bounded thread scaling, not asynchronous application I/O; callbacks still hold workers, and idle connections still hold allocated slots. Stop closes admission and prevents further growth; active callbacks must return before shutdown completes. Adaptive serving is opt-in and trades cold-burst latency for idle memory savings: after worker retirement, another sudden burst must create workers again. Choose the fixed path when predictable immediate burst capacity matters; see the [measured comparison](benchmarks.md#adaptive-worker-lifecycle-matrix).

#### Deadlines and lost clients

Fang never interrupts or preempts a handler; cancellation is cooperative. A synchronous handler that does expensive work can check whether its request has ended and stop early. `Request::interruption()` returns `None` or the first of these that applies:

- `Interruption::Stopping`: a fixed or adaptive concurrent server has ended admission, either because its acceptor observed the stop flag or because the server failed. While idle, a flag-based acceptor checks the flag about every 10 ms, scheduler permitting. A wakeable listener can receive a stop event directly. Neither mechanism bounds the time until a handler sees the report. A serial server runs the handler on the thread that watches the flag and never reports it.
- `Interruption::Deadline`: the opt-in `ServerConfig::handler_timeout` is set and has passed since the initial synchronous dispatch of the request. `Request::deadline()` returns that instant, or `None` when no timeout is set. The timeout must be positive and at most 24 hours; the default is `None`. It is independent of the read and write timeouts, and it does not apply to a [deferred continuation](ASYNC_HANDLERS.md) that resumes later.
- `Interruption::ClientGone`: the connection was reset or failed, so no response can reach the client.

A client that closes only its sending side still waits for the response, and Fang cannot tell a full close from that before it writes, so a received FIN alone is not `ClientGone`. A client that closes with unread data, or a peer or proxy that resets the connection, is reported. The check is one nonblocking `poll` with no requested events; it reads nothing, so body bytes and pipelined requests behind the current one stay where they are. The stop and deadline checks are an atomic load and a clock read. A handler that does not call `interruption` pays only for recording the socket, the stop flag and, when a timeout is set, one clock read at dispatch.

A handler that stops early returns a normal result, which Fang treats like any other. `ApplicationError::ServiceUnavailable`, for example, sends the fixed 503 unless a configured [error policy](#scoped-middleware-and-configurable-errors-implemented-hosted-verification-passed) customizes it. After a stop, the response closes the connection. After a lost client, writing the response fails and the connection closes. Requests from `testing::exchange` have no connection or server and are never interrupted. `serve_buffered_http1` reports only `Deadline`, because its caller-owned transport need not be a plain socket and it has no stop flag. Only the request passed to synchronous middleware and handlers can be checked. Stream producers, WebSocket event callbacks and deferred continuations do not receive the request and get no interruption report; producers and sessions keep their own [disconnect handling](#streaming-and-server-sent-events). Requests served by `Http2Server` carry no signal either, and `handler_timeout`, a `ServerConfig` field, does not apply to it; an HTTP/2 handler checks `request.http2_context()` instead, as the [HTTP/2 listener](#experimental-cleartext-http2-listener) describes. Adding `handler_timeout` to the public `ServerConfig` breaks struct literals that name every field; literals that end with `..ServerConfig::default()` are unaffected. The [interruption consumer](../tests/consumer/interruption_example.rt) covers a reset client, a half-closed client that still receives its response, a pipelined request behind a checked one and a deadline on serial, fixed and adaptive servers, and a stop on fixed and adaptive servers.

#### WebSocket upgrades

A compiled router opts a GET pattern into WebSocket using `App::websocket` or `RouterBuilder::add_websocket_with_context`. Only fixed or adaptive concurrent serving enables upgrades. A normal HTTP request does not dispatch the WebSocket handler; an upgrade to an ordinary route is rejected without invoking its callbacks. All other upgrade protocols remain unsupported.

An opted-in handler returns `Response::websocket(expected_origin, handler)` to accept a session, or an ordinary error response to refuse it. The origin policy is explicit: an exact byte value requires that single Origin, and `None` accepts only clients without an Origin. Fang validates the HTTP/1.1 GET handshake, forbids request bodies and conflicting Connection options, checks the single canonical version-13 key, and generates the required nonce response. It selects no extensions or subprotocol. It does not expose a general-purpose SHA-1 API. Cookies and security metadata can accompany the upgrade without overriding the reserved handshake fields.

A connection holds its existing slot and the upgraded state. Up to the configured extra slot count (`queue_capacity`) can be upgraded concurrently. On fixed servers [deferred responses and completions share this count](ASYNC_HANDLERS.md), and a completion listener limits it to `extra_count`. This leaves the configured fixed or maximum worker-count slots available for ordinary HTTP admission. The worker sends 101 only after reserving that capacity. Unread bytes from the HTTP buffer transfer exactly once; close or admission failure releases the slot. Partial headers, frame payloads, and fragmented messages retain only received bytes. Server output is unmasked; client input must be masked. A frame or complete message is bounded to 64 KiB, and the serialized send queue holds at most 64 KiB plus ten bytes. The queue releases its allocation when emptied. Kernel socket buffers and application captures are outside those bounds.

The session invokes the owned callback with `WebSocketEvent::Open`, a complete text or binary message, or the peer's close. `WebSocketWriter` is borrowed for the callback and enqueues text, binary, ping or close; there is no external background sender. Ping and pong handling, fragmentation and UTF-8 validation are internal. A worker processes at most one bounded input buffer per readiness turn and attempts nonblocking output. An idle or backpressured session parks in the shared readiness set with read or write interest; it does not retain a worker. Synchronous user callbacks can still block. Idle, read and write budgets use the server settings; a partial message cannot reset its read budget through incremental input. On stop, failure or expiration, the session releases its slot; a close is attempted when it can be written without interrupting an already-sent frame. TLS (`wss`) is not supplied by this transport.

The [hosted WebSocket checks](../.github/workflows/websocket.yml) use the proof-enabled [echo fixture](../tests/consumer/websocket_fixture.rt). The [diagnostic client](../tests/consumer/check-websocket.py) measures 64, 256 and 1,024 idle sessions, normal HTTP, active echo exchanges and shutdown. It separately runs the independent Autobahn test suite pinned to the amd64 image digest for version 25.10.1, with protocol categories 1–7 (framing, control, fragmentation, UTF-8 and close). Compression, performance cases and outgoing auto-fragmentation are outside this selected suite. Non-strict or failed cases remain visible in the report; a selected-case result is not a claim about unsupported extensions or unselected tests.

The [independent hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51096996107) at `a8a7f94e3e2e3c4070b61cc85b71b53f907aea4e` passed all 246 selected cases: 243 OK and 3 informational (`7.1.6`, `7.13.1`, `7.13.2`) in both behavior and close behavior, zero non-strict or failed outcomes. The scale sample with 1,024 upgraded sessions retained 66 process threads: 1.59 MiB idle RSS, 1.93 MiB after the active echo batch, 47,861 echo exchanges/s in that batch, ordinary HTTP probe P99 2.37 ms, and all 1,024 shutdown close frames. The 64- and 256-session samples also passed; see the artifact for raw timings and memory snapshots. A blocking-session model occupies one native worker per open connection, so 64 open sessions exhaust 64 workers; the parked implementation demonstrates 1,024 opened sessions and continued HTTP on the same worker budget. No numeric throughput comparison against a separately built synchronous WebSocket reference is inferred. RSS is process residency, not kernel socket buffers or a bound on application memory.

## Persistent connections

`Server::bind_with_keep_alive(address, config, max_requests)` opts into reuse for either run mode. The cap must be 2–100 inclusive; invalid settings fail before bind. A serial server remains occupied while its connection waits for another request. On a concurrent server the waiting connection occupies [a slot, not a worker](#bounded-concurrent-server). All `serve_one*` functions and `Server::bind` retain close-after-one behavior.

HTTP/1.1 permits reuse by default. HTTP/1.0 requires an explicit `keep-alive` token in `Connection`. All field lines contribute comma-separated, case-insensitive tokens; `close` wins. Malformed tokens disable reuse. `Proxy-Connection` does not participate. For a reusable response Fang omits `Connection` in HTTP/1.1 and sends `Connection: keep-alive` in HTTP/1.0. The final permitted response sends `Connection: close`.

The connection retains at most 1,024 bytes of read-ahead. Fang consumes exactly the declared length or the complete bounded chunk framing. It finishes writing that response before parsing or dispatching buffered bytes as a new request. Each message has fresh request, routing, and callback state. HEAD, 204, 205 and 304 never contribute payload bytes. Parse and body errors, callback errors (even with a customized error response), invalid drafts, and I/O failures end reuse. Already-written bytes cannot be retracted.

Request one spends its read budget from accept, including any wait for a worker. After a response, the idle timeout bounds waiting for the first bytes of the next message. On a concurrent server, a follow-up that arrives in time can then wait for a worker for one more read timeout. Its ordinary read budget starts at the first wait for more of its bytes, so a follow-up that is already complete needs none; each subsequent read also has an inactivity bound. This does not change the independent [route body budget](#reading-a-body-in-parts) for streaming readers. Read and write progress do not reset total budgets. Each buffered response starts its own write budget when it has to wait for the client. A stop or fatal admission transition prevents new follow-up admissions but does not interrupt an admitted callback or blocking read. On a concurrent server, a follow-up that is still incomplete when the drain ends, or after a fatal error, closes without dispatch once its read returns. There, a follow-up that has already arrived and waits for a worker still belongs to the [drain](#bounded-concurrent-server).

When a persistent connection ends after any completed response write, Fang shuts down the write side and discards, without parsing, up to 64 KiB of unread socket data. If the final write completes after its deadline, the response is complete but the connection cannot be reused. Cancellation and failures while receiving a follow-up also take this close path. Discard stops at peer EOF, a read failure, or a total budget of 100 ms (less if the idle timeout is shorter). This gives a peer a chance to receive the final response and FIN without leaving a serial server indefinitely draining input; it does not guarantee delivery after a transport failure or an unbounded pipeline. On a concurrent server the acceptor discards the data, so no worker waits. These answered connections never outnumber the free slots: a new connection takes the place of the oldest one if necessary. Fang discards its data once more before closing, but a peer that is still sending can then lose the response.

A request with a `close` token in `Connection` is the last one that its client sends. After a complete buffered response to it, either server closes the socket at once unless more bytes have already arrived. Closing with unread bytes would reset the connection and could discard the response.

### Response metadata

Fang emits fields in insertion order. Across all helpers, metadata is limited to 32 lines and 8,192 bytes, counting each `name: value` and CRLF but not the status line or framing. Failed additions leave the response unchanged.

- `add_header(name, value)` accepts a nonempty HTTP token and an opaque printable ASCII value. Empty is valid; leading or trailing space, tabs, controls, DEL, and non-ASCII are not. Names are unique ignoring ASCII case. `Content-Type`, `Location`, and `Set-Cookie` require their own helpers. `Connection`, `Content-Length`, `Transfer-Encoding`, `Trailer`, `Upgrade`, `TE`, `Keep-Alive`, and `Proxy-Connection` cannot be set.
- `content_type(value)` adds one `type/subtype`, optionally followed by exactly `; charset=utf-8`. Each component is 1–127 bytes, starts with an ASCII letter or digit and otherwise allows only ASCII letters, digits and `!#$&-^_.+`. There is no implicit media type.
- `Response::redirect(location)` returns an empty 302 with one `Location`, or `None`. `Response::redirect_with(status, location)` applies the same checks and lets the application choose `Redirect::MovedPermanently` (301), `Found` (302), `SeeOther` (303), `TemporaryRedirect` (307) or `PermanentRedirect` (308). A client that follows a 307 or 308 automatically must not change the method or drop the body. For 301 and 302 it may rewrite a `POST` to `GET` and drop the body, or keep them, and it follows a 303 with `GET` or `HEAD`. A redirect carries `Content-Length: 0` and no payload; `HEAD` omits the length. The path must be `/` or start with a single `/` and contain nonempty ASCII unreserved segments (letters, digits, `-._~`); a trailing slash is allowed, but `.` and `..` segments are not. The optional query uses the request-target query grammar and excludes percent-encoded C0 and DEL bytes. No absolute or network-path URLs, fragments, backslashes, or path escapes are accepted. The response does not control how a client follows a redirect or what a destination handler does.
- `set_cookie(name, value)` emits a separate `Set-Cookie` line for each distinct case-sensitive token name. Values can be empty or contain unquoted RFC cookie-octets: printable ASCII other than space, `"`, comma, semicolon, or backslash. Each cookie has exactly `Path=/; Secure; HttpOnly; SameSite=Lax`. Fang emits the header; the cookie helper does not establish TLS or guarantee that a browser accepts the cookie.

Fixed parser rejections carry no application metadata. A matched [completion route](ASYNC_HANDLERS.md#route-owned-application-fields) can attach protected fields even on a dispatch error.

### Streaming and server-sent events

`Response::stream(producer)` creates a 200 draft. `Response::sse(producer)` also sets `Content-Type: text/event-stream`. Both constructors and `Response::stream_with` accept `FnOnce(&mut StreamWriter) -> Result<(), RequestError> + Send + Sync + 'static`. Existing `Fn` producers still work. A handler can move a resource directly into the closure and consume it on its only invocation.

The draft owns the producer until dispatch. Middleware can finish editing the draft before transmission. Replacing the draft, successfully calling `set_body`, suppressing the body for HEAD or failing to write the head drops the producer without invoking it. Keep cleanup in the captured owner's destructor so it also runs on these paths. The [process adapter](../packages/fang-process-stream/src/lib.rt) retains its permit through child cleanup. The [file adapter](../packages/fang-files/http/src/lib.rt) moves the selected reader into the GET producer and releases it immediately on HEAD once the length is known.

HTTP/1.1 streams always close the connection, including when another request is waiting. By default the finalized head has `Transfer-Encoding: chunked` and no `Content-Length`. On either version, HEAD retains application metadata, omits chunk framing and never calls the producer. Non-HEAD HTTP/1.0 receives a fixed terminal 500 instead.

`Response::stream_with(status, options, producer)` accepts a payload-bearing `Status`, including the registered codes accepted by `Status::from_code`. Construction rejects 204, 205 and 304 even for an empty stream. No range is selected automatically. For a known size, supply `Some(bytes)` between 0 and 1 TiB inclusive. Fang sends `Content-Length` instead of chunk framing, including on HEAD. Unknown-size HEAD has neither field. Middleware cannot set the framing fields.

```rust
use fang::{RequestError, Response, Status, StreamOptions, StreamWriter};
use std::time::Duration;

fn download() -> Result<Response, RequestError> {
    let options = StreamOptions {
        content_length: Some(5),
        idle_timeout: Some(Duration::from_secs(3)),
        total_timeout: Some(Duration::from_secs(60)),
        ..StreamOptions::default()
    };
    let chunks = vec![b"ab".as_slice(), b"cde".as_slice()];
    Response::stream_with(Status::Ok, options, move |writer: &mut StreamWriter| {
        for bytes in chunks { writer.write(bytes)?; }
        Ok(())
    })
}
```

Fixed-length writes count raw bytes or the encoded SSE event. A unit larger than the remaining length fails before its first byte. Returning early leaves the body incomplete. Once all declared bytes have arrived, a client has a complete HTTP message even if production subsequently fails. With zero length that point is the end of the head. All producer, deadline, cancellation and write failures end the exchange and suppress the next request, including after this point. No padding or second status is sent.

The total clock starts before the head. Each positive transport write renews only the idle clock, including partial writes. An empty write and `flush` check both clocks without extending either. Each override must be positive and at most one day. Total defaults to `ServerConfig.write_timeout` and idle defaults to total. The earlier expiry applies. Set a supplied `Arc<AtomicBool>` to true to cancel cooperatively. A synchronous producer or transport call must return before cancellation can be observed.

The caller-owned `serve_streaming_http1_repeated` driver, used by the optional HTTPS listener, follows this same stream and SSE policy. The two buffered-only drivers never invoke a stream or SSE producer: non-HEAD HTTP/1.0 reaches the native 500 response before transport selection, while HTTP/1.1 stream drafts and HEAD stream drafts on either version receive fixed HTTP/1.0 501 instead. Both buffered-only drivers suppress the payload and `Content-Length` on a recognized HEAD. Ordinary buffered GET and HEAD responses retain their request version in all three drivers.

After writing the complete head and checking the deadline and cancellation, the exchange worker takes the producer and calls it once with a borrowed `StreamWriter`. It never retries the callback after a partial write, failure, cancellation or timeout. `write(bytes)` sends one nonempty unit. An empty write only checks state. `send_data(text)` sends one UTF-8 SSE event per unit. It normalizes CR, LF and CRLF to line breaks, prefixes every line (including empty and trailing lines) with `data: ` and appends a blank line. The configured `response_body_limit` bounds **each** raw write or entire encoded event, excluding HTTP chunk framing. Fang checks the size before sending any bytes of that unit, scans borrowed input and uses fixed-size chunk framing scratch. The sum of units may exceed the cap. Producer captures, producer allocations and kernel buffers are outside it.

There is no asynchronous queue or compression. Writes block on the socket; `flush()` just checks state and deadline, not packet delivery. The monotonic total budget covers the head, synchronous production, every short write and the final chunk. A producer that does not return cannot be interrupted. After producer success in chunked mode Fang writes `0\r\n\r\n` only if no writer error was latched and budget remains. A size error, expired budget, producer error or failed write closes without attempting another status or a clean terminator. A transport failure can leave a partial chunk. Writes can detect a disconnected peer but not necessarily immediately; a client that closes only its write half can still read the stream. An active stream occupies an existing worker; stopping admission does not interrupt the producer or a blocked write, or establish a hard shutdown deadline.

### Parked event streams

For mostly idle HTTP/1.1 connections use `ReadyEvents::new` inside
`RouterBuilder::add_pattern_with_binary`. Register GET and HEAD explicitly.
[The TCP fixture](../src/sse/tests.rt) passes a single `EventSender` to a
coordinator. [The TLS fixture](../packages/fang-https-openssl/tests/fixture.rt)
runs on the optional HTTPS readiness driver. Do not retain borrowed request
data or block during subscription. HEAD sends the media type without opening
a subscription. A positive Content-Length within the route limit fails with
400 before any 100 Continue. Larger declared bodies already fail with 413.
For chunked input, the decoded size is unknown at admission. A valid
expectation can receive 100. The first decoded payload span fails with 400
unless the decoder has already rejected the framing or size. None of these
failures registers a publisher. HTTP/1.0 receives 501 on binary
routes without Expect. Synchronous `Response::sse` retains its existing policy.

Each listener slot holds one FIFO. Choose 1–256 pending events, 8–16,384
encoded bytes per event and a product at most 1 MiB. The budget counts
any ID line, `data: ` prefixes, line normalization and final LFs. Provision
space for metadata, the producer's one temporary frame and the transport
buffers as well. One event can span several HTTP chunks. `send_data` and
`send_event` never wait for queue capacity or network I/O.
`Busy` and `Full` leave the event with the caller. Reschedule it through
bounded application logic or discard it according to the event policy.
`TooLarge` requires a smaller event. `Closed` is terminal. A notification
can fail after the FIFO has accepted the event. Fang retries an interrupted
wake once without enqueueing again. A persistent failure requests
cancellation, which the owner also checks between polling turns. The
event may already be on the wire. Neither success nor failure confirms
peer delivery.

The reader parks between events without reserving a worker. Set both an
idle write deadline and a total lifetime, each positive and at most one day.
Both start before the first response head write. Only positive transport
writes renew the idle deadline. Publishing an event renews neither deadline.
Choose an idle interval longer than the application heartbeat period.
Fang never inserts heartbeats or replays events. Dropping the sender asks
the owner to drain the FIFO and finish. Cancellation, a detected disconnect,
expiry and shutdown stop further delivery and can leave a partial chunk.
The owner never starts the terminal zero-size chunk after observing such a failure.
A TCP FIN alone can leave a parked stream waiting for an event or deadline.
Sender handles keep a weak reference to the queue and cannot publish to a
later request.

#### Resume after a disconnect

`send_event(id, text)` writes one `id: ` line before the same data lines.
A browser stores the ID when the final blank line arrives and returns it in
`Last-Event-ID` when it reconnects. `send_data` writes no ID and leaves the
stored one unchanged. Text that looks like an `id:` line stays data.

`EventId::new` accepts 1–256 printable ASCII bytes without an edge space. It
returns `None` for CR, LF and NUL, which would break the field, and for other
bytes that Fang refuses or trims in the returned request field. It also
returns `None` for an empty ID. An empty `id` field makes a browser forget its
position and omit `Last-Event-ID`, so Fang offers no way to send one.

Read the cursor in the route callback, before subscribing:

```rust
builder.add_pattern_with_binary(b"GET", b"/jobs/:job/log", body, move |request, _, signal| {
    let cursor = request.unique_header(b"Last-Event-ID").map_err(|_| ApplicationError::BadRequest)?;
    let next = logs.position_after(request, cursor)?;
    let logs = logs.clone();
    ReadyEvents::new(request, signal, limits, move |sender| logs.subscribe(next, sender))
}, &[])?;
```

The coordinator behind `subscribe` publishes the stored events from that
position:

```rust
let id = EventId::new(&entry.id).ok_or(ApplicationError::Internal)?;
sender.send_event(id, &entry.text)
```

`logs` is application code. The application stores and expires the events,
interprets the cursor and authorizes every reconnect. Treat the cursor as
untrusted input. Fang keeps no event after its queue is gone, so publish again
everything after the cursor, including events that an earlier queue accepted.
A browser reconnects after the stream ends or breaks. A reply other than a 200
with this media type, such as a 400 for an unknown cursor, ends its automatic
reconnection. The [TLS fixture](../packages/fang-https-openssl/tests/fixture.rt)
contains a complete log route.

### Nonblocking binary streams

Register a dedicated HTTP/1.1 method and pattern with `RouterBuilder::add_pattern_with_binary`. The usual winning route supplies captures. Its global and local pre middleware run before the factory receives the parsed head, an empty body, request values and a `BinarySignal`. A response from a pre callback ends the exchange without calling the factory. Entered contextual post hooks prevent admission. This profile applies the router's security fields, CORS and request ID on a successful reply. Pre-head callback errors follow the route error policy described below. The profile emits no synchronous dispatch-log event.

```rust
use fang::{ApplicationError, BinaryHeaders, BinaryProgress, BinaryReply, BinaryStream,
    BodyLimits, ReadyHttpConfig, Response, RouterBuilder, ServerConfig, Status,
    StreamOptions, run_ready_http1};
use std::net::TcpListener;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

struct Count { bytes: usize }

impl BinaryStream for Count {
    fn consume(&mut self, data: &[u8]) -> Result<BinaryProgress, ApplicationError> {
        self.bytes += data.len();
        Ok(BinaryProgress::Bytes(data.len()))
    }

    fn reply(&mut self) -> Result<BinaryReply, ApplicationError> {
        Ok(BinaryReply::Buffered(Response::text(&self.bytes.to_string())?))
    }

    fn produce(&mut self, _: &mut [u8]) -> Result<BinaryProgress, ApplicationError> {
        Ok(BinaryProgress::Bytes(0))
    }
}

const NOTES: &[u8] = b"Release notes\n";

struct Download { sent: usize }

impl BinaryStream for Download {
    fn consume(&mut self, _: &[u8]) -> Result<BinaryProgress, ApplicationError> {
        Err(ApplicationError::BadRequest)
    }

    fn reply(&mut self) -> Result<BinaryReply, ApplicationError> {
        let options = StreamOptions { content_length: Some(NOTES.len()), ..StreamOptions::default() };
        Ok(BinaryReply::Stream(Status::Ok, options))
    }

    fn headers(&mut self, fields: &mut BinaryHeaders) -> Result<(), ApplicationError> {
        fields.content_type(b"text/plain; charset=utf-8").map_err(|_| ApplicationError::Internal)?;
        fields.add_header(b"Cache-Control", b"private, no-store").map_err(|_| ApplicationError::Internal)?;
        fields.add_header(b"Content-Disposition", b"attachment; filename=\"notes.txt\"")
            .map_err(|_| ApplicationError::Internal)
    }

    fn produce(&mut self, output: &mut [u8]) -> Result<BinaryProgress, ApplicationError> {
        let count = output.len().min(NOTES.len() - self.sent);
        output[..count].copy_from_slice(&NOTES[self.sent..self.sent + count]);
        self.sent += count;
        Ok(BinaryProgress::Bytes(count))
    }
}

fn serve(listener: &TcpListener, stop: &AtomicBool) -> std::io::Result<()> {
    let mut routes = RouterBuilder::new(&[]);
    routes.enable_nosniff();
    let body = BodyLimits { bytes: 536870912, time: Duration::from_secs(60) };
    routes.add_pattern_with_binary(b"POST", b"/count", body,
        |_, _, _| Ok(Count { bytes: 0 }), &[]).unwrap();
    let empty = BodyLimits { bytes: 1, time: Duration::from_secs(1) };
    for method in [b"GET".as_slice(), b"HEAD".as_slice()] {
        routes.add_pattern_with_binary(method, b"/notes", empty, |request, _, _| {
            if request.has_header(b"Transfer-Encoding")
                || request.header(b"Content-Length").map_or(false, |value| value != b"0") {
                return Err(ApplicationError::BadRequest);
            }
            Ok(Download { sent: 0 })
        }, &[]).unwrap();
    }
    let router = routes.build().unwrap();
    let limits = ReadyHttpConfig { connections: 16, max_requests: 20,
        handshake_timeout: Duration::from_secs(3), completion: None };
    run_ready_http1(listener, &router, stop, &ServerConfig::default(), limits, |stream| Ok(stream))
}
```

The `/notes` example serves the full embedded text with a fixed download name.
It accepts an absent Content-Length or a single zero and rejects chunked input.
The route limit must be positive, so the factory enforces the empty-body rule.
GET returns zero bytes from the final producer call to signal EOF. HEAD keeps
the same metadata and length without calling `produce`. The router supplies
nosniff and the transport writes Content-Length. This example omits access
checks, validators and range selection. For a private, versioned object see
the [file transfer consumer](../packages/fang-files/ready/consumer/main.rt).

For HTTPS, pass the same router to [`HttpsServer::run_ready`](../packages/fang-https-openssl/README.md#readiness-and-completion). All inline methods must return promptly, including disposal. Use a separate bounded coordinator for work that might block. The ordinary worker APIs never invoke binary handlers.

- `consume` accepts a positive prefix of the borrowed decoded input, at most 16 KiB. A short acceptance preserves the suffix. While a span is pending, the owner reads no further socket bytes. Both fixed and chunked input use `BodyLimits` up to 1 TiB and one day. The server idle budget covers pauses between reads or positive consumption. Invalid framing and oversized bodies end in 400 or 413.
- `admit` runs before `consume`, including on empty requests. The default accepts immediately. Return `BinaryAdmission::Pending` to wait for a signal without reading more bytes or advancing the saved prefix. A refusal uses `Refuse(Response)`, so a 401 can include a challenge and a 503 can include retry information. The connection closes after a refusal.
- A single case-insensitive `Expect: 100-continue` on HTTP/1.1 with a positive length or chunked body receives one interim reply after successful admission, including when a prefix arrived with the head. Duplicate or unsupported expectations and unsuitable routes receive a final 417 and close. A known oversized length receives 413 before the factory runs. Chunked excess can be known only after the interim reply. Ordinary listeners retain their 400 behavior.
- `admit_request` and `reply_request` borrow the request head on their respective polls. Their defaults call `admit` and `reply`. A [Git transfer](../packages/fang-git-http/src/ready.rt) can therefore parse credentials again after staging without retaining the decoded bytes. Offload authorization lookups to an application worker.
- After the complete body, `reply` returns a buffered response eligible for reuse, or `BinaryReply::Stream(status, options)` for a terminal stream. By default pending decisions spend the original total and idle budgets. Return a positive `work_timeout` of at most one day to give admission and post-upload work separate absolute deadlines. Repeated wakes never renew them. The original socket deadlines still apply to actual payload I/O. A peer can half-close its writing side while awaiting a response. A pending owner detects a reset or full hangup, and a silent half-close can retain the slot until the deadline.
- The [typed download example](../packages/fang-https-openssl/tests/fixture.rt) implements `headers` on the same stream. Set a media type with `BinaryHeaders::content_type` and use `add_header` for ETag, Content-Range, private caching, disposition and checksums. All fields share the ordinary 32-line, 8,192-byte limit with router policy. Duplicate names, controls, reserved fields and conflicting framing invalidate the draft before transmission. For a typed 206 the single byte window must agree with the exact length and total. Send 416 with `bytes */length` and use buffered replies for authentication challenges. With no supplied fields, streams retain their octet-stream default. HEAD suppresses production. The [status and length rules](#streaming-and-server-sent-events) apply.
- When a binary callback returns an application error before the response head, Fang runs the selected route's error policy and CORS decoration once and closes after the final response. A rejected header draft gets a fixed 500. Cancellation or an expired deadline discards a late result, including one returned by the error policy. After streaming starts, a failure ends the connection.
- `produce` writes into one borrowed buffer of at most `min(response_body_limit, 16384)` bytes. `Bytes(0)` declares EOF even after filling an exact known length. Fang requests another unit only after all previous bytes are written. A producer error, an out-of-range count or a deadline ends delivery. No clean terminal chunk follows a failed unknown-length producer.
- `Pending` from any method parks the connection. Publish state before calling `signal.notify()`. A notification can arrive before parking, and multiple signals can coalesce. Recheck actual availability on every callback. `cancel` requests terminal disposal. `is_cancelled` and `is_closed` let an external producer release resources. After retirement, a retained handle keeps no event descriptor. User code owns all queue and work limits.
- A dedicated nonblocking listener has 1–64 slots and serves 1–100 sequential requests per socket. Each binary transfer uses its slot's 16 KiB input, one bounded header and at most one output unit plus eight framing bytes, one eventfd and the callback's state. Input payload size does not determine Fang's buffer capacity. Kernel buffers, TLS state and application allocations are additional. Stop and deadlines are checked between turns with a maximum epoll wait of 10 ms. A TCP reset cancels a parked producer. A peer that stops sending can still read output, so a FIN alone does not cancel it.

The [independent client](../packages/fang-https-openssl/tests/https_integration.py) drives the [same router](../packages/fang-https-openssl/tests/fixture.rt) over TCP and TLS, including controlled pauses, late wake attempts, cancellation, large binary payloads, pipelining, and ordinary requests alongside a stalled reader. The [comparison procedure](benchmarks.md#http1-readiness-comparison) measures a separate held-work scenario.

### Bounded JSON (implemented; hosted verification passed)

`JsonText::parse(bytes)` borrows one complete UTF-8 JSON document up to 65,536 bytes, including surrounding JSON whitespace. `as_bytes()` returns the original slice. Arrays and objects may nest up to 32 levels; scalars do not count as a level. The validator uses a fixed stack, accepts every JSON root type, and rejects trailing data, a byte-order mark, unescaped controls, invalid UTF-8 and unpaired surrogate escapes. It validates number syntax without converting numbers. Parsing accepts repeated object names and does not apply schema validation.

`Request::json()` checks for exactly one `Content-Type` before validating the body. `application/json` is ASCII case-insensitive; the only optional suffix is the literal `; charset=utf-8`. HTTP field-edge whitespace is already trimmed. Missing fields, duplicates, comma lists, other types and other parameters fail. `Response::json(status, body)` takes ownership of the validated bytes and sets one `Content-Type: application/json`. It rejects `Status::NoContent`, `ResetContent` and `NotModified`; HEAD retains the media type but omits the body and length.

`JsonText::decode_string()` decodes only a string root into owned UTF-8 bytes. `quote_json_string(bytes)` returns an owned quoted document. It preserves non-ASCII UTF-8, escapes quote and backslash, and writes C0 controls as `\u00xx`. The output limit includes quotes and expansion. Decoded strings can contain NUL and other controls; they are not validated HTTP fields or HTML. The helpers do not promise recovery from allocation failure.

For repeated values, prepare `JsonQuoted::new(bytes, limits)` once. The result owns exactly one escaped UTF-8 string with its quotes. `JsonBuffer::quoted(Some("name"), &prepared)` appends an object member. Pass `None` for an array item. Field names still use ordinary quoting. Each append checks key placement, separators and the destination budget including reserved closing delimiters. A quoted string cannot supply an object, an arbitrary JSON fragment or a caller-declared escape flag. Applications bound cache size and invalidate entries when data changes. For one-off strings, use `JsonBuffer::string` to avoid retaining an extra buffer.

The standalone codecs also accept an explicit immutable `JsonLimits`: `JsonLimits::new(max_bytes)` returns `Some` for ceilings from 2 through 67,108,864 encoded bytes, inclusive, and `None` otherwise. `JsonLimits::standard()` selects the existing 65,536-byte default. `JsonText::parse_with_limits(bytes, limits)`, `JsonTree::parse_with_limits(bytes, limits)`, and `quote_json_string_with_limits(bytes, limits)` use that explicit encoded-document ceiling. All old entry points retain their 64 KiB limit; depth, indexed value count, root field lookup, grammar, UTF-8 and duplicate policy are unchanged. The tree uses the same one-pass document index. A validated child slice cannot exceed its original document, but accessing or decoding it is not an allocation reservation. The HTTP helpers `Request::json_with_limits(limits)`, `Request::json_object_with_limits(limits)` and `Request::json_tree_with_limits(limits)` perform the same media check and apply an explicit document ceiling to an already admitted buffered request. `Response::json_with_limits(status, body, limits)` validates owned JSON bytes without reformatting, and `Response::json_string_with_limits(status, value, limits)` checks the same ceiling after quoting. Both retain the same forbidden-content statuses and media type. Set the HTTP/1 listener's `request_body_limit` and `response_body_limit` to cover the intended codec ceiling; transport still enforces the request cap before dispatch and the response cap on callback output. A lower codec limit rejects a document even when the transport permits it. The optional concurrent `request_body_budget` limits held request body reservations, not JSON indexes, decoded values, paths, writers or responses. A larger codec ceiling does not configure the server automatically. The cleartext HTTP/2 pilot retains its existing 64 KiB body limits; its aggregate reservation and unavailable reader-route behavior are unchanged. No larger HTTP/2 or streaming JSON support is implied. Application quotas and available memory remain necessary.

For an application that needs distinct rejection categories, use
`request.indexed_json(limits)`. Match `JsonIndexError::Document(error)` to
propagate the original `JsonError` for media type, size, UTF-8, syntax or
depth. Map `JsonIndexError::IndexFull` to the application record limit.
The parser stops appending nodes at 8,192 values and finishes validating
the suffix in the same pass. Invalid tails keep their document error.
Only a complete index reaches application code. Field lookup, duplicate
detection and application alias precedence remain separate. Existing
`json_tree_with_limits` keeps its generic document error and early exit.

For output, use `JsonWriter` for flat records and `JsonBuffer` for nested
pages and envelopes. Both validate strings. Retain the application's own
schema, record count limits and field ordering during migration.

`JsonError` carries no input. `MediaType` means the request field check failed; `Invalid` means malformed JSON or UTF-8; `TooLarge` and `TooDeep` report the byte and container limits; `NotString` and `NoContent` report the string-root restriction and a status that cannot carry content (204, 205 or 304). A handler can explicitly return `Status::BadRequest` for rejected input or map an error to a static `RequestError` for Fang's fixed 500. These helpers do not send responses themselves. The transport still rejects oversized declared bodies before dispatch with 413.

### JSON string responses

`Response::json_string(status, value)` borrows UTF-8 bytes and returns an owned JSON string response. It rejects `NoContent` before inspecting the value, then quotes the value and revalidates the resulting document through `Response::json`. The 65,536-byte cap includes the enclosing quotes and every escape. A lower configured response cap still applies when serving. The [label preview example](../tests/consumer/label_preview.rt) decodes and validates a string explicitly.

### JSON object field access (hosted verification passed)

`JsonText::field(name)` returns `Ok(None)` for an absent root member and `Ok(Some(value))` for a unique match, including JSON `null`. The value borrows the original bytes without surrounding whitespace; number spelling, string escapes and internal whitespace are preserved. Names compare after JSON escape decoding, without case folding or Unicode normalization. An empty name is valid.

`JsonFieldError::NotObject` means the root is not an object. `TooManyFields` means it contains more than 32 member occurrences, regardless of earlier matches or duplicates. Nested members do not count. Within the limit, `DuplicateField` means the requested decoded name occurs more than once; duplicates of other names do not affect lookup. `Invalid` is reserved for an inconsistent scanner result or range. Malformed input and invalid UTF-8 are rejected by `parse`, not by field lookup.

Each call scans the document again in linear time with a fixed delimiter stack and no heap allocation. It does not copy or revalidate the returned slice. Handlers choose which fields to require, how to check their types and values, and what to return on failure. [Typed records](#typed-json-record-contract) build on this lookup.

`JsonText::field_i64(name)` applies the same lookup and converts the value to `i64`, from -9,223,372,036,854,775,808 through 9,223,372,036,854,775,807. An absent member returns `Ok(None)`; JSON `null` does not. Only an optional minus sign followed by digits is an integer. Any fraction or exponent is rejected, even when the number is whole, so `1.0` and `1e3` fail and nothing is rounded. `-0` returns 0.

`JsonIntegerError` carries no input. `Lookup` wraps any `JsonFieldError`, including duplicates, and takes precedence over the value's type. `NotNumber` means the value is a string, boolean, `null`, array or object. `NotInteger` means a number has a fraction or exponent; it takes precedence over `OutOfRange`, however many digits come first. Conversion rescans the value in linear time without heap allocation.

### REST consumer example

The [label example](../tests/consumer/rest_example.rt) accepts `POST /api/labels/main` with a JSON string containing one to eight lowercase ASCII letters. The request body, including quotes and escapes, must fit in ten bytes. The handler replaces the shared label under a mutex and returns the previous label as a validated JSON string. Global and group middleware pass the label policy through request-local values. It uses a JSON string root; the [task example](../tests/consumer/record_example.rt) updates a typed record.

Run the loopback example from `tests/consumer` on the pinned hosted Linux toolchain:

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false --test_output=errors //:rest_example_test
```

### Typed JSON record contract

`Request::json_object()` returns a `JsonObject` that reads one flat object into owned values. `JsonWriter` writes one object, and `JsonRecordError` reports why input is not a valid record. This API is implemented but not stable. The [pinned Rattle guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md) states that the language has no procedural macros, so a codec cannot be derived from a struct; each record names its fields explicitly. The [label record example](../tests/consumer/label_preview.rt) shows a small codec, and the [task example](../tests/consumer/record_example.rt) adds validation, a stored update and a read-back.

| Field | Required | Optional | Written with |
| --- | --- | --- | --- |
| String | `string` | `optional_string` | `string` |
| Integer, full `i64` range | `integer` | `optional_integer` | `integer` |
| Boolean | `boolean` | `optional_boolean` | `boolean` |

- **Ownership:** `JsonObject` borrows the request body. Every returned value is owned, so a record can outlive the request. The writer copies its input.
- **Scalars:** Strings are UTF-8 bytes. There is no coercion: `"true"`, `1` and `null` are not Booleans. Integers follow [`field_i64()`](#json-object-field-access-hosted-verification-passed). [Nested JSON](#nested-json) covers fractional numbers, arrays and nested objects.
- **Missing and null:** A required field rejects absence as missing and `null` as a wrong type. An optional field returns `None` for both, and `JsonWriter::null` writes `null`. A record that must tell them apart, such as a partial update, can use [`JsonTree`](#nested-json).
- **Unknown fields:** They are ignored, even when repeated, and cannot be detected.
- **Duplicates:** A repeated record field is an error, even if the values are equal. Names compare after escape decoding. The writer does not detect names that the application repeats.
- **Bounds:** Input can have 32 levels and 32 root members, and unknown members count toward the last. The byte limits of input and of the complete written document are 65,536 by default. `json_object_with_limits(limits)` and `JsonWriter::with_limits(limits)` select [another ceiling](#bounded-json-implemented-hosted-verification-passed) from 2 bytes through 64 MiB; the other limits stay. Each field call scans the document again. The writer quotes a string directly into the document and stops when the space that is left is used up.
- **Encoding order:** Fields appear in call order without extra whitespace. A failed call consumes the writer, so a partial document cannot be sent. `Response::json` validates the finished document again.

Calls run in the order the application makes them, so the first failure is the one reported. Errors contain only field names chosen by the application, never submitted bytes. `JsonRecordError::response()` maps them to a JSON body such as `{"error":"missing","field":"title"}`:

| Failure | Status and `error` value |
| --- | --- |
| Transport rejection, such as an oversized declared body | Fang's fixed response, before the handler runs |
| `Document`: wrong media type, malformed JSON, or a document limit | 400 `invalid_document`, without `field` |
| `NotObject`, `TooManyFields` | 400 `not_an_object`, `too_many_fields`, without `field` |
| `Missing`, `Duplicate`, `WrongType`, `OutOfRange` | 400 `missing`, `duplicate`, `wrong_type`, `out_of_range` |
| `Invalid`: the application rejects a decoded value | 422 `invalid` |
| `Internal`, or an encoding failure mapped by the handler | Fixed redacted 500 |

Fang has no declarative validation. The handler checks lengths and ranges and returns `JsonRecordError::Invalid` with the field name.

### Nested JSON

`Request::json_tree()` parses the body once and returns a `JsonTree` with an index of its values. `root()` returns a `JsonValue`, and explicit calls read objects, arrays and scalars from there. The [order example](../tests/consumer/order_example.rt) decodes a nested object and a list of records, checks them, and writes a nested reply. This API is implemented but not stable.

| Read with | Result |
| --- | --- |
| `field(name)` | A required object member; absence is `Missing` |
| `optional(name)` | `None` only for an absent member |
| `nullable()` | `None` only for `null` |
| `items()` | The elements of an array, in order |
| `string()`, `integer()`, `boolean()` | The conversions of [typed records](#typed-json-record-contract) |
| `borrow_string()` | The bytes of a string without a copy, or `None` for a string that is written with an escape |
| `number()` | The nearest `f64` |
| `text()` | The original spelling as a `JsonText` |

- **One parse:** A field or element is found through the index. `field()` compares the names of one object and skips the contents of its members. `string()`, `borrow_string()` and `number()` scan only their own value. The parser passes text that nobody asked for with a [proven byte scan](GUARANTEES.md#json-strings-that-nobody-reads) and decodes nothing.
- **Strings without a copy:** `borrow_string()` returns the same bytes as `string()`, borrowed from the parsed document. Text outside ASCII needs no escape, so it is borrowed as well. One escape anywhere in the string, such as `\n` or a surrogate pair, returns `None`, and `string()` then decodes the value. The bytes cannot outlive the parsed body, so copy what a longer-lived record keeps.
- **Bounds:** Input can have 65,536 bytes by default, 32 levels and 8,192 values. `json_tree_with_limits(limits)` changes only the byte limit, to [a ceiling](#bounded-json-implemented-hosted-verification-passed) from 2 bytes through 64 MiB, and the server must admit a body of that size. For example, the [large body example](../tests/consumer/large_body_example.rt) refuses a document above 64 KiB with the default call and reads and writes it with explicit limits. Every object, array and scalar counts, unknown members included. An object can have any number of members within that. The index takes 40 bytes per value on a 64-bit system, so at most 320 KiB, plus the spare capacity of a growing vector.
- **Numbers:** `number()` rounds to the nearest `f64`, and a tie goes to the value with an even last bit. A number beyond the finite range is `OutOfRange`. A number too close to zero becomes zero. `integer()` still rejects `1.0` and `1e3`. An `f64` cannot hold most decimal fractions exactly; for money, send an integer of the smallest unit or convert the digits from `text()`.
- **Errors:** `InputError` has a `kind()` and a `path()` such as `lines[2].price`. The path is empty only for the whole document. An empty name at the start of a path is written as `[""]`, so `{"":{"x":1}}` has the paths `[""]` and `[""].x`; a later empty name leaves nothing between its dots, as in `a..b`. The path contains only names that the application asked for and element positions, never submitted values. The index stores each position, so building a path takes no longer for a late element than for the first one. A name that contains `.` or `[` is not escaped. `invalid()` creates the error for a broken application rule. `response()` uses the body format and statuses of `JsonRecordError`, with the path in `field`. Every failure of `json_tree()` itself is `Document`.
- **Writing:** `JsonWriter::object` and `JsonWriter::array` put a finished `JsonWriter` or `JsonArray` into an object, and `JsonArray` has the same calls without names. A nested value is always complete, so the document is always valid JSON. The default limits are 65,536 bytes and 32 levels for the complete document. `JsonWriter::with_limits(limits)` and `JsonArray::with_limits(limits)` opt into a different complete-document byte ceiling. Every appended child, key, escaped value, colon, comma and closing delimiter must fit the receiving container's limit, even if the child has a larger independent limit. Each level copies its contents once more. A writer escapes keys and strings into its output and can hold a completed child alongside it. Capacity growth, those simultaneous allocations and independent writers are not a single memory quota. The indexed tree's 8,192-value limit is distinct from the writer's encoded-byte and depth bounds. Use the matching explicit response helper and HTTP/1 server caps for larger finished documents; the old response constructors retain the default 64 KiB admission.
- **Written numbers:** `number()` writes the shortest decimal that reads back as the same `f64`. It has no exponent, so `1e21` is written with 22 digits, and a whole number has no fraction. Infinities and NaN are `JsonError::Invalid`.

### Write nested JSON in one buffer

Start with `JsonBuffer::with_capacity(limits, bytes)`. Open the root with `object(None)` or `array(None)`. Pass `Some(name)` for object members and `None` for array items. Write scalars with `string`, `integer`, `number`, `boolean` or `null`. Call `end()` once per container. Only `finish()` on a single closed root returns bytes. Every failed step consumes the writer, so a partially escaped string or incomplete object cannot be published.

The writer reserves space for every pending delimiter and checks UTF-8, the complete encoded byte limit and the 32-level depth limit. The initial reservation is a hint. Vector capacity may exceed encoded length. To reuse storage you still own, pass `JsonBuffer::reuse(limits, bytes, retain)`. This clears the length and drops storage whose capacity exceeds either the retention cap or the document limit. Clearing a vector does not erase its memory.

When the row count is known, `JsonBuffer::write_array(limits, capacity, rows, append)` returns a complete root array. For zero rows it returns the two bytes `[]` without reserving the capacity hint or invoking the callback. Otherwise the callback receives the writer and each zero-based row index in order. It must append content and return the open root array with the same limit. An unfinished child, closing the root, changing the limit or returning an unchanged writer fails with `JsonError::Invalid`. The row count controls callback invocations. The application is responsible for writing one item per invocation. Use the incremental API when the final count is unknown.

Choose the string operation based on when validation happens.

- Use `string` when writing raw bytes directly. Fang checks plain ASCII in groups of eight bytes and validates UTF-8 before escaping other input.
- When validating a row before writing it, call `JsonStringRef::new(bytes, limits)` and pass the result to `string_ref`. The constructor bounds the scan by the raw length plus two quotes and rejects invalid UTF-8. It borrows the original bytes. Each append checks the actual destination limit, including escape expansion, names, separators and pending delimiters. A successful constructor alone cannot guarantee that a document fits.
- For the same value across many documents, `JsonQuoted` owns the encoded string, including all escapes. This trades an allocation and retained storage for avoiding repeated escape work.

The [borrowed page example](../benchmarks/json-page/parity.rt) keeps the record policy in the caller. An application that excludes NUL can skip its NUL scan when `is_plain_ascii()` is true. This predicate accepts DEL and excludes control bytes below 32, double quotes, backslashes and non-ASCII bytes. It does not enforce a printable-only policy. The application still chooses field order, validates identifiers and numeric ranges, and maps errors to its wire protocol.

For independently constructed children, `JsonWriter::with_capacity(bytes)` and `JsonArray::with_capacity(bytes)` keep the default 64 KiB document limit. See the [paired writers](../benchmarks/sync/main.rt) and [completion body rules](ASYNC_HANDLERS.md#owned-result-completion).

### Request input

Path, query, form, header and JSON values can share one error type, `InputError`. Each field gets a plain function that returns `Result<T, InputError>`, and `InputErrors` collects the failures of several fields. The [input example](../tests/consumer/input_example.rt) reads one record from four sources. This API is implemented but not stable.

| Source | Read with | Absent | Unreadable as a whole |
| --- | --- | --- | --- |
| Path capture | `param_value(name)` | `Missing` | — |
| Query | `query_values()`, then `field`, `optional` or `all` | `Missing`, `None` or empty | `Document` |
| Form | `form_values()`, then the same calls | `Missing`, `None` or empty | `Document` |
| JSON | [`json_tree()`](#nested-json) | `Missing` or `None` | `Document` |
| Header or another source | `TextValue::new(name, bytes)` | The application decides | — |

- **Path values:** `param_value` percent-decodes the captured bytes once. `+` stays a plus. `%2F` becomes a slash in the value, also in a `:name` capture, so do not use the value as a file path without a check. A decoded C0 control such as NUL, or DEL, is `WrongType`. A malformed escape gets the fixed 400 before routing. Routes compare the raw path before this, so decoding never selects a route, and `param()` still returns the raw bytes.
- **Conversions:** `string()` requires UTF-8, and `as_bytes()` returns the decoded bytes without that check. `unsigned()` accepts ASCII digits in the full `u64` range, with the rules of `query_u64`. `boolean()` accepts `true` and `false`. An empty value is only a string. For other types, convert `as_bytes()` and return `invalid()`.
- **Repeated names:** `field` and `optional` return `Duplicate`; `all` returns every value in wire order. `header_values` returns every matching field, so an application that needs exactly one reports `Missing` for none and `Duplicate` for several, as `tenant` in the example does.
- **Cost:** `query_values()` and `form_values()` decode all pairs, so call each once per request and pass the result on when several functions need it.
- **Application rules:** `invalid()` rejects a value that was read. For a rule about several fields, choose the field to name, or use `InputError::new`.
- **Several errors:** `InputErrors::keep(result)` returns the value as `Some`, or records the error. `response()` builds `{"errors":[{"error":"missing","field":"limit"}]}` with the objects of a single error, in call order. The status is 422 if every error is `Invalid` and 400 otherwise. It keeps the first 32 errors. Paths can be long enough that even these exceed the 65,536 bytes of a response. The list then ends before the first error that does not fit, and `"truncated":true` follows it. The status still covers every kept error.
- **Names:** The error names the field and not its source, so give the values of one endpoint different names.

Fang has no trait for this. Without procedural macros, an implementation would still name and convert each field, and the trait would only shorten the call that starts the conversion.

### Bounded HTML text escaping (implemented; hosted verification passed)

`escape_html_text(bytes)` validates UTF-8 and returns owned bytes for ordinary HTML text. It escapes exactly `&` as `&amp;`, `<` as `&lt;`, `>` as `&gt;`, `"` as `&quot;`, and `'` as `&#x27;`. Other bytes, including non-ASCII UTF-8, are copied unchanged, and existing entity spellings such as `&amp;` are escaped literally.

The input may be at most 65,536 bytes, and the escaped output is capped at 65,536 bytes. Length is checked before copying each byte or entity; invalid UTF-8 or overflow returns `ApplicationError::BadRequest` without partial output. The helper does not promise recovery from allocation failure.

This helper is not safe for element attributes, URLs, scripts, styles, comments, raw-text elements, or use as a full template engine. It does not produce an HTTP response or a complete HTML document.

### Middleware and error handling (Implemented; API not stable)

`serve_one_with_middleware(listener, routes, middleware)` borrows both slices for one exchange. A malformed request or route miss never enters middleware. After the first route matches, Fang calls each `Middleware` function with the same read-only request, in slice order. `Ok(None)` continues to the next function, or to the handler at the end of the chain. `Ok(Some(response))` sends that response without calling later middleware or the handler. `serve_one_with_routes` uses an empty chain.

`Err(label)` from middleware or the handler ends dispatch. `RequestError` is a static string label; Fang does not send the label, the request target, or diagnostics. It sends `500 Internal Server Error` in the request version with `Connection: close` and body `Internal Server Error\n` (`Content-Length: 22`). For `HEAD`, it omits both body and `Content-Length`. Middleware and handlers run synchronously outside the I/O deadlines. A panic aborts the process; it does not produce a recoverable error or a 500 response.

### Contextual dispatch (Implemented; hosted verification passed)

`Route::with_context(method, path, handler, pre)` uses the same keys and first-match precedence as `Route::new`. `RouterBuilder::add_pattern_with_context` and `add_group_pattern_with_context` use the corresponding pattern registration rules. Each owns a reusable `Fn(&Request, &mut RequestValues) -> Result<Response, ApplicationError> + Send + Sync + 'static`. A move closure can retain owned application state after registration; it cannot retain short-lived registration borrows. These bounds do not introduce concurrency.

Existing middleware runs first, including inherited group callbacks. Only if it continues on a matched contextual route does dispatch create a `RequestValues`. Each `ContextMiddleware` in the copied `pre` list receives the same request and mutable store, in order. `Ok(None)` continues. `Ok(Some(response))` or `Err(error)` ends the chain without invoking later callbacks. Otherwise the handler receives that store. Its values are dropped before the response is serialized, including on early return and recoverable error. A subsequent dispatch starts empty.

`insert<T>` owns a value, replacing any previous value of exactly that type. `get<T>` and `get_mut<T>` borrow it only from this store and return `None` for an absent type. Up to 32 distinct types fit; replacing a value at capacity succeeds, while adding a different type returns `RequestValuesError::Full` without changing the slots. This bounds entries, not the memory owned by a value. `T` must satisfy `Any + Drop + 'static`. The [pinned Any implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/core/src/any.rt) has narrower proof support than arbitrary owned types: use a non-generic struct to hold application data such as a `Vec<u8>`.

`ApplicationError::{BadRequest, Forbidden, NotFound, Conflict, UnprocessableContent, TooManyRequests, Internal, ServiceUnavailable}` map to fixed 400, 403, 404, 409, 422, 429, 500 and 503 responses in the parsed request version. Each body is the reason phrase followed by a newline. There is no fixed 401 because HTTP requires a challenge that Fang cannot choose; return an early `Status::Unauthorized` response with `WWW-Authenticate` instead. They carry no label, request data, headers or diagnostic. A `HEAD` response omits both body and `Content-Length`. The configured response cap applies to ordinary and early responses; fixed error templates are exempt. Parser rejections retain their separate 400/413/501 framing. Legacy `RequestError` still maps only to 500. A panic aborts the process without unwinding; it is not an application error.

### Scoped middleware and configurable errors (Implemented; hosted verification passed)

FANG-018 adds contextual layers to the compiled router. Router-wide layers run only after a route matches, not on all requests. The pre-order is router-wide callbacks, outer-to-inner group callbacks, route-local callbacks, then the existing contextual route pre-handlers. Within each scope, legacy pre-handlers precede contextual layers. All contextual callbacks for a matched request share one fresh `RequestValues` store.

Each layer is entered before its pre-handler runs. Successful handler responses and early responses unwind entered posts in reverse order, including the layer that produced an early response. A pre-handler or handler error skips posts. A post error discards the draft and skips remaining posts. Request-local values are dropped before error policy dispatch or response serialization. The exact-route API is unchanged.

The compiled router can independently configure path-miss, method-miss, and callback-error policies. A path miss uses a stock 404; a path matched by other methods uses a stock 405 with the existing sorted, deduplicated `Allow`. Typed callback errors retain their fixed status classification, while legacy failures are classified without retaining their diagnostic label. The not-found and method-not-allowed policies do not run route middleware or receive route captures. A typed `NotFound` is a callback error, not a route miss.

A policy may edit the stock response draft and accept it, or decline and preserve the stock response. Accepted drafts preserve the stock status and `Allow` and fit the configured response-body cap, including for `HEAD`. Invalid or oversized drafts become a fixed redacted 500 without another policy call. A matched response that exceeds the cap after post-handlers also becomes a fixed 500; post-added metadata is discarded and the error policy is not called. Defaults and fallbacks do not include request data or diagnostics. Application-authored policy content is the application's responsibility. Parser 400/413 responses, I/O failures, and panics bypass these policies. `Response::set_body` preserves existing headers, so applications must ensure metadata such as `Content-Type` still describes a replacement body.

### Cross-origin resource sharing (implemented; hosted verification passed)

`App::enable_cors(policy)` or `RouterBuilder::enable_cors(policy)` attaches one owned `Cors` policy to the compiled router; a later call replaces it. CORS is off by default, and exact routes never apply it. The policy only controls whether a browser exposes a response to a cross-origin script. It does not authenticate or block requests: a simple cross-origin request reaches its handler whatever the policy says, and `Origin` is client-supplied. Protect state-changing routes with authentication and CSRF defenses.

`Cors::new()` allows no origin. It permits the CORS-safelisted methods `GET`, `HEAD`, and `POST`, no request headers beyond the browser's safelisted ones, exposes no response headers, sends no credentials, and sets no preflight cache lifetime. Each builder step consumes the policy and returns `Result<Cors, RequestError>`; a rejected step drops the policy, so an invalid or conflicting policy never reaches a router.

- `allow_origin(origin)` adds one serialized origin, `scheme://host` or `scheme://host:port`, in lowercase ASCII as browsers send it. The scheme starts with a letter and contains letters, digits, `+`, `-`, or `.`; the host follows the `Host` field's DNS-label rules; the port has no leading zero and is at most 65535. Paths, trailing slashes, user information, bracketed IP literals, `null`, `*`, and duplicates are rejected. A policy holds at most 64 origins of at most 512 bytes each.
- `allow_any_origin()` answers with `Access-Control-Allow-Origin: *`. It fails after `allow_origin` or `allow_credentials`, and those fail after it.
- `allow_method(method)` permits one more case-sensitive token for preflights; `CONNECT`, `*`, and duplicates fail.
- `allow_header(name)` and `expose_header(name)` add one field-name token. `*` and duplicates (ignoring case) fail; names are sent as configured.
- `allow_credentials()` sends `Access-Control-Allow-Credentials: true` with each echoed origin.
- `max_age(seconds)` accepts 0 to 86,400 and sets `Access-Control-Max-Age` on accepted preflights.

Each method, header, and exposed-header list's comma-separated value is at most 1,024 bytes, so the largest accepted preflight, including `nosniff`, fits the [response metadata limits](#response-metadata).

A request's origin is allowed when it has exactly one `Origin` field whose bytes equal a listed origin, or, under `allow_any_origin`, always, including an absent or `null` origin. The choice between echoing the origin, sending `*`, and sending nothing has a checked contract, as do the stored lists and the comparison of requested methods and header names; see the [guarantee matrix](GUARANTEES.md#cors-policy) for its limits.

A preflight is an `OPTIONS` request with at least one `Origin` and one `Access-Control-Request-Method` field whose path matches a route of any method. Fang answers it with a 204 without entering middleware or a handler, including a registered `OPTIONS` route for that path. The response always carries `Vary: Origin, Access-Control-Request-Method, Access-Control-Request-Headers`. It also carries `Access-Control-Allow-Origin`, `Access-Control-Allow-Credentials` when enabled, `Access-Control-Allow-Methods` with every permitted method, `Access-Control-Allow-Headers` when any header is permitted, and `Access-Control-Max-Age` when set, but only if the origin is allowed, there is exactly one requested method and it is permitted, and every nonempty item of every `Access-Control-Request-Headers` field names a permitted header, ignoring case. Otherwise the 204 carries only `Vary` and the browser blocks the request. A preflight to an unrouted path gets the normal 404; an `OPTIONS` request without `Access-Control-Request-Method` is routed normally.

Normal and early matched-route responses and callback-error responses get CORS fields after post-handlers and the callback-error policy, before `nosniff`. For an allowed origin these are `Access-Control-Allow-Origin`, `Access-Control-Allow-Credentials` when enabled, and `Access-Control-Expose-Headers` when any header is exposed. A listed-origin policy, including the default, also merges `Origin` into `Vary` on every such response, with or without an `Origin` field, so shared caches keep variants apart; an existing `Vary` that lists `Origin` or `*` is unchanged. A wildcard policy sends `*` on every such response and does not add `Vary`. Path misses, method mismatches, parser rejections, and fixed 500 fallbacks carry no CORS fields, so a browser reports them to cross-origin scripts as network errors. If a response already sets one of these CORS fields or lacks metadata room, Fang discards it, sends the fixed redacted 500, and closes the connection without invoking the callback-error policy.

There is one router-wide policy. Per-route policies, pattern or suffix origin matching, wildcard method and header lists, and `Access-Control-Allow-Private-Network` are not supported. The [consumer example](../tests/consumer/cors_example.rt) checks exact wire responses for listed, wildcard, and default policies, including preflights, early and error responses, and a field collision.

### Client address and trusted proxies

Any client can send `X-Forwarded-For`, so Fang ignores it by default and `Request::client_ip()` returns the address of the connection's peer. `App::trust_proxies(policy)` or `RouterBuilder::trust_proxies(policy)` attaches one owned `TrustedProxies` policy to the compiled router; a later call replaces it. Exact routes never use one.

`TrustedProxies::new()` trusts nobody. `trust(network)` adds one IPv4 or IPv6 address, or a CIDR network such as `10.0.0.0/8`, and fails for anything else. It also rejects a zero prefix, which would trust every host, address bits after the prefix, IPv4 addresses in their IPv6-mapped form, and more than 64 entries.

Fang decides before any middleware, handler or error policy runs. It starts at the peer. While the current address is a trusted proxy, it takes the next entry of `X-Forwarded-For`, from right to left, because each proxy appends the address that it saw. The first address that is not trusted is the client. Entries before it are the client's own claim, and Fang does not read them. Repeated fields form one list in wire order.

| Peer | `X-Forwarded-For` | `client_ip()` |
| --- | --- | --- |
| No policy, or not trusted | Anything | The peer |
| Trusted | Absent | The peer |
| Trusted | Contains an untrusted address | The rightmost untrusted address |
| Trusted | Only trusted addresses | The leftmost address |
| Trusted | An empty or malformed entry before an untrusted address is found | `None` |
| None, in `testing::exchange` | Anything | `None` |

An entry is a plain IPv4 or IPv6 address. A port, brackets, a zone, `unknown` and an empty entry are malformed. `None` keeps an application from mistaking the proxy for the client, so do not replace it with the peer when the address decides about access. An IPv6-mapped IPv4 address counts as the IPv4 address, both in the comparison and in the result.

The result is only as good as the proxy. It must append the address of its own peer or replace the field. If a trusted proxy forwards the field unchanged, a client can choose its address. Do not trust a network from which clients connect directly. Fang does not read `Forwarded`, `X-Real-IP`, `X-Forwarded-Proto` or `X-Forwarded-Host`. The [consumer example](../tests/consumer/trusted_proxy_example.rt) covers the policy over sockets.

### Testing support (unstable API)

`fang::testing::exchange(&Router, &[u8]) -> Option<Vec<u8>>` runs one request without a socket. Compile an `App` with `into_router()` and pass raw HTTP/1 bytes to the helper, as in the [consumer test](../tests/consumer/in_process.rt). It uses the production HTTP/1 parser, compiled router with its error policies, and response serializer. Request and response **body** limits are 65,536 bytes each; the usual head and chunk-framing limits also apply.

The request has no connection, so `Request::peer_addr()` and `Request::client_ip()` return `None`. The result contains the full response bytes with `Connection: close`. Parser rejections return the same fixed wire errors as a one-shot server. If input ends before the parser decides, or serialization cannot produce a response, the result is `None`. Bytes after the first completed message are ignored. A panic or heap exhaustion aborts the process.

Use socket tests for streaming bodies, peer behavior, timing and deadlines, persistent connections, real segmentation and backpressure, concurrency, admission, and shutdown. The helper never invokes stream producers: it returns the finalized head for HEAD and `None` when the response requires streaming a body.

The [application loopback consumer](../tests/consumer/app_loopback.rt) sends the same raw requests to `testing::exchange` and `serve_one_with_router` on a real loopback socket. It compares each complete response against independent expected wire bytes, including the status line, headers and body. Cases include path captures, a method miss with `Allow`, an early middleware response that skips the handler, and a redacted application error. Both paths use one-shot close framing, so `Connection: close` is compared rather than ignored. These parity cases do not depend on the peer address, transport timing or connection reuse; those require separate socket tests.

### Examples and guides (Verified)

The [getting-started guide](GETTING_STARTED.md) uses a one-shot loopback example from a separate consumer module. The proof-enabled [consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50560839371/job/156010804541) executes the example and checks the exact response. The guide documents the verified setup and one-shot limitations; the API is not stable.

## Owned HTTP continuations (experimental)

The fixed concurrent server offers opt-in `Response::defer_after` and `Response::defer_readable`, parking an owned bounded response on an actual one-shot timer or readable TCP descriptor and releasing its worker until readiness. Admission shares the WebSocket parking allowance; expired/stopped pending drafts are dropped and generation-tagged registrations prevent stale wakeups. The [contract and matched verification](ASYNC_HANDLERS.md) document limits, nonblocking owned TCP requirements and one-shot callbacks. Serial, adaptive and HTTPS paths do not support deferred responses. This is not a general Future executor, async database driver or hard cancellation guarantee for an active callback.

## Optional package boundaries

The default Fang target has no dependency on the independent [Redis/Valkey](../packages/fang-redis/README.md), [PostgreSQL](../packages/fang-postgres/README.md), or [NATS/JetStream](../packages/fang-nats/README.md) modules. Their public APIs are bounded synchronous clients, not general asynchronous HTTP handlers. Optional authenticated transports use the separately versioned [OpenSSL adapter](../packages/fang-tls-openssl/README.md) and explicit foreign assumptions. The [HTTPS module](../packages/fang-https-openssl/README.md) provides bounded HTTP/1 persistence, cooperative stop and [synchronous streaming](../packages/fang-https-openssl/README.md#streaming-over-https). It adds no TLS dependency to native Fang. Parked TLS I/O, encrypted HTTP/2 and WSS remain unsupported. See [status](STATUS.md#verified-current-features-on-master) and each package for exact verified scope.

## Constraints

- The mandatory Rattle CI baseline runs on approved remote Linux runners only. See the [project standards](../AGENTS.md) for the platform rule and security requirements.
- Production-quality open source is a goal, not a current claim. Upstream Rattle warns against production use. Document upstream limitations and do not imply that Rattle's guarantees secure a deployment.

## Non-goals

- Production support guarantees.
- Rust API compatibility or reuse of Rust web framework crates.
- Desktop, mobile, or graphical interfaces.
- Deployment, hosting, or orchestration tooling.
- Public API stability before an explicit stability milestone. The published experimental MVP does not stabilize APIs.
- macOS build support.

## Application setup

`App::new()` owns an empty `RouterBuilder`; it does not bind or allocate a listener. `get`, `post`, `put`, `patch`, `delete`, `head`, and `options` register explicit methods. `route(method, pattern, handler)` takes case-sensitive method bytes; `route_in(&group, method, pattern, handler)` uses an existing `RouteGroup`, including its prefix and inherited middleware. There is no implicit HEAD or OPTIONS route. Handlers receive `&Request` and `&mut RequestValues` and return `Result<Response, ApplicationError>`; captured state must be owned (`'static`), `Send`, and `Sync`.

`use_middleware(pre)` and `layer(ContextLayer)` append router-wide steps in call order, even after route registration. Only matched routes enter them. The compiled router controls group order, reverse response finalization, and typed errors; the facade does not dispatch requests itself. `Response::text(&str)` checks the 64 MiB cap before copying, returns 200 with `text/plain; charset=utf-8`, and reports oversized application output as `ApplicationError::Internal`. `Response::no_content()` returns an empty 204. `Response::html(status, body)` takes owned UTF-8 bytes and sets `text/html; charset=utf-8`; it does not escape or check the markup, so escape untrusted text with [`escape_html_text`](#bounded-html-text-escaping-implemented-hosted-verification-passed). `Response::binary(status, content_type, body)` takes owned bytes and one media type with the `content_type` grammar. Both return `ApplicationError::Internal` for invalid UTF-8 or media type, a body above 64 MiB, or a 204, 205 or 304. These helpers use the normal response serializer. The [status consumer](../tests/consumer/status_example.rt) checks their exact `GET` and `HEAD` wire bytes with the new statuses and redirects.

`App::enable_nosniff()` opts into appending `X-Content-Type-Options: nosniff` after post-handlers on normal and early matched-route responses, including 204. The compiled router policy is off by default. It does not add the header to parser rejections, path misses, method mismatches, or callback-error responses. If the draft already contains that field (regardless of name case) or lacks room under the [response metadata limits](#response-metadata), Fang discards the draft, sends the fixed redacted 500, and closes the connection without invoking the callback-error policy. The [consumer loopback test](../tests/consumer/nosniff_example.rt) checks the policy's exact wire responses.

`App::enable_referrer_policy(policy)` opts into appending one `Referrer-Policy` field after `nosniff` on the same responses, and on CORS preflights. `ReferrerPolicy` is a closed enum of the eight W3C tokens, from `NoReferrer` (`no-referrer`) to `UnsafeUrl` (`unsafe-url`), so the field value is always one valid token; a later call replaces the policy. It is off by default and has the same exclusions and failure behavior as `nosniff`: a response that already sets `Referrer-Policy` (regardless of name case) or lacks metadata room becomes the fixed redacted 500 without invoking the callback-error policy. A handler cannot override the router policy for one route. The [consumer example](../tests/consumer/referrer_policy_example.rt) checks the disabled case, normal and early responses, ordering, collisions, and the line and byte capacity boundaries.

`App::enable_request_id()` or `RouterBuilder::enable_request_id()` independently enables a server-generated `X-Request-ID` response field. Like `nosniff`, it is off by default and applies only after post-handlers on normal and early matched responses. `X-Request-ID` follows any `nosniff` and `Referrer-Policy` fields regardless of setup order. CORS preflights, parser rejections, 404/405 route misses, callback-error responses, and redacted fallbacks get no generated ID. A case-insensitive collision with a draft header or insufficient metadata capacity discards the entire draft and sends the same fixed redacted 500.

The value is a decimal counter starting at 1 per compiled router, assigned atomically across its workers. The policy ignores inbound `X-Request-ID` and does not expose the generated value to handlers. Values can have gaps on failure or arrive out of order under concurrency. They can repeat across routers, restarts, or after counter wrap; they are not secrets or globally unique identifiers. See the [request ID consumer example](../tests/consumer/request_id_example.rt).

`into_router()` consumes the App and compiles the table. Both invalid registrations and an invalid combined method list return `io::ErrorKind::InvalidInput`. `run_on(address)` compiles before binding, propagates server errors, and serves serially. `run()` uses `127.0.0.1:8080`. Neither short method exposes a stop handle or bounds handler execution.

An `App` starts with `ServerConfig::default()` (65,536-byte request and response caps; five-second idle, read, and write budgets) and at most 100 requests per connection. `configure(config)` replaces the first, and `set_requests_per_connection(count)` sets the second to 1–100. Every method that binds uses them. An invalid value returns `InvalidInput` from that method, after the routes have compiled and before the listener opens. `into_router()` drops both, because a `Router` has no server.

`bind(address)` opens the listener and returns a `BoundApp`. `local_addr()` then gives the actual port when the address uses port zero. `run(&stop)` serves serially with a stop flag, and `run_concurrent(&stop, limits)` serves on bounded workers. Clients can connect once `bind` returns, but wait until one of them runs. The [configuration example](../tests/consumer/app_config_example.rt) covers these options and their errors.

`App` also passes `set_error_handlers`, CORS, security-field, request-ID and proxy policies to the router. Legacy middleware and callbacks for one route are available only on `RouterBuilder`; with `App`, put the route into a [group with layers](#scoped-middleware-and-configurable-errors-implemented-hosted-verification-passed) or use `RouterBuilder` and `Server`.

`run_concurrent_on(address, &stop, limits)` consumes the App and uses the same compile and bind steps and server options. After binding it delegates to the [bounded concurrent server](#bounded-concurrent-server), which validates `ConcurrentConfig` before starting workers. Set the caller-owned `AtomicBool` to true to stop admission; the call waits for active handlers to return. `Server::bind` and `serve_one*` retain their close-after-one semantics.

### Composing an application from modules

A `Routes` value holds routes that a function or module defines without an `App`. It has the same registration methods as `App` (`route`, `route_in`, the method helpers, `route_with_reader`, `route_with_reader_in` and `websocket`), plus `layer` and `use_middleware` for layers that apply to every route of the module, and `set_error_policy` for its callback errors. `App::mount(prefix, layers, routes)` adds the module's routes below a literal prefix, and `Routes::mount` nests one module in another the same way. The prefix follows the `RouteGroup` rules and keeps every slash: `/api` plus `/` is `/api/`. An empty prefix adds the routes at the root.

Mounting gives the same table as registering each route flat at its full path in a group with the mount and module layers. Precedence, captures, 404, 405 and `Allow` therefore follow the [compiled pattern routing](#compiled-pattern-routing-implemented-hosted-verification-passed) rules unchanged. Conflicts use the same duplicate-shape rule: `mount` rejects the whole module if any of its routes conflicts with a route already registered, and a later registration that conflicts with a mounted route fails as usual. A rejected mount leaves the application unchanged. `into_router()` still rejects a combined method list above 2048 bytes.

A mounted route enters the application's router-wide middleware and layers, then the `layers` passed to `mount`, then the module's layers, then the module's groups and route callbacks. Posts finalize in reverse. Nested modules repeat this order from the outside in. A module's error policy handles callback errors of its routes and of any module nested in it that sets none; otherwise the application's `on_error` applies. The choice depends only on the matched route: once a request matches a mounted route, its module's policy handles a failure in any callback of that request, including the application's router-wide middleware and layers (pre or post), the mount layers, the module's layers, groups and route middleware, and the handler. A failure outside the callbacks, such as a response above the server's limit or a failed CORS or security field, still gets Fang's fixed response, as without modules. The [composition consumer](../tests/consumer/compose_example.rt) checks that failures of the application's pre and post layers and of a mount layer use the module's policy on its routes and the application's elsewhere. Path misses and 405 responses belong to the application, so only its `not_found` and `method_not_allowed` policies apply. CORS, security fields, request IDs and trusted proxies are router-wide and always come from the application.

`Routes::into_router()` compiles a module alone, with its layers as router-wide layers and its error policy as the router's callback-error policy, so it can be tested with [`testing::exchange`](#testing-support-unstable-api) without the application. The [composition consumer](../tests/consumer/compose_example.rt) tests a module alone, compares every response of mounted and flat registrations over a grid of methods and paths, and checks layer order, error policies and conflicts, including body-reader routes with their limits. Mounted WebSocket and body-reader routes keep their upgrade rules and body limits. A body that exceeds the route's limit or is malformed still gets the fixed 413 or 400, not the module's error policy. The [serving composition consumer](../tests/consumer/compose_serving.rt) compares mounted and flat upgrade and body-reader routes on fixed and adaptive servers, and checks a module's layers, error policy and body limits on them.

## Structured dispatch logging

Register an application-owned sink with `App::set_request_log_sink` or `RouterBuilder::set_request_log_sink`. The sink is off by default. It runs synchronously, inline after one compiled-router dispatch, before the response is serialized, handed to a transport or resumed. The same sink can run concurrently on multiple workers; choose a fast, thread-safe sink, and copy any data that must outlive the borrowed event. Fang does not format, store or write the record, allocate a queue, control sink latency or recover from a panicking sink. Do not block or panic in a sink; a panic aborts the process. A subsequent registration replaces the sink.

`RequestLogEvent` contains only the registered method and fully mounted route pattern for a matched route, or a fixed `NotFound`, `MethodNotAllowed`, `CorsPreflight` or `InvalidUpgrade` label. The pattern bytes are bounded by the existing registration limit and originate in application configuration. Do not embed secrets in route definitions. Raw URLs, captures, arbitrary client method tokens on misses, queries, peer/client addresses, header values, bodies and credentials are not exposed. The compiled router retains pattern storage only when observation is enabled, outside the ordinary entry layout.

The optional status is the routed **response draft** HTTP status (a typed router rejection maps to its fixed status); `RequestLogDraft` distinguishes a buffered draft, stream, upgrade, deferred draft or rejected dispatch. The timer starts immediately before enabled label lookup and ends after the matched middleware, handler, post-handlers and error/response policies return. It uses monotonic elapsed time, excluding sink time; a clock failure yields `None`, not a fabricated zero. It does not measure TCP admission, initial body collection, serialization, write completion, full stream or WebSocket lifetime, or deferred resume. An unread/malformed streamed body, unsupported draft, handshake failure, transport reset or write failure can prevent or change the eventual response. This event is not a wire status, delivery confirmation, transport analytics, or access log of every HTTP exchange. Requests rejected before compiled-router dispatch and legacy exact-route serving do not produce this event; the synthetic `testing::exchange` path may produce it. The HTTP/1 consumer verifies the scope; this does not establish protocol-specific TLS or HTTP/2 lifecycle observability.

The disabled path does not construct an event, retain pattern copies, read an extra clock, invoke a sink, synchronize a counter or do I/O. See the [request log consumer](../tests/consumer/request_log_example.rt) for concurrent invocation, registered labels, early/errors, misses, preflight and disabled behavior. An asynchronous bounded log writer remains separate (#138); server metrics are tracked in #213 and tracing in #289.

## Experimental cleartext HTTP/2 listener

The separate `Http2Server` owns one nonblocking I/O scheduler and bounded scoped worker mailbox. `Http2Config` permits 1–64 sockets, 1–16 workers and a bounded socket drain. Request/response buffers are limited to 64 KiB each with 16 MiB aggregate logical message reservations, 16 streams per connection, a fixed 32-task waiting mailbox and reserved completion positions. The listener accepts prior knowledge only on explicitly configured trusted cleartext networks. When Fang ends a connection, after GOAWAY or a protocol error, it ends its write side and then drops, without parsing, up to 64 KiB that the peer still sends. This stops when the peer closes, when the owner loop sees that 100 ms have passed, when a new connection takes the slot, or at the end of the server's drain. The loop compares the time at points where it samples the clock, so 100 ms is not a hard wall-clock bound. This avoids a reset from unread bytes when the peer's remaining bytes fit these limits. Fang can still close with bytes unread, and so reset the connection, at the byte or time limit, for a new connection or at the end of the drain. A closing connection keeps its socket slot, but no session or request reservation, and at the connection limit the oldest one gives way to a new connection. Fang still closes at once when the peer has closed or stalls beyond a deadline. See the [HTTP/2 evaluation](HTTP2_EVALUATION.md) for precise protocol limits, ownership, deadlines, [hosted pilot evidence](https://github.com/hvckfy/Rattle-Fang/actions/runs/51193351938) and remaining verification gates. Buffered HTTP/2 callback context and response trailers are experimental, [verified in the hosted separate consumer pilot](https://github.com/hvckfy/Rattle-Fang/actions/runs/51206618238). A handler can check the absolute monotonic `request.http2_context()` deadline and cancellation signal; `response.add_http2_trailer(request, name, value)` adds bounded metadata sent after body DATA or after initial HEADERS when no DATA is present. HTTP/1/TLS response trailers and encrypted HTTP/2/ALPN are not supplied by this pilot. HTTP/1 uses its unchanged server.

`Request::http2_headers()` borrows the validated initial HTTP/2 header pairs available to the callback, excluding pseudo-fields and trailers, with normalized Host/Cookie; HTTP/1 returns `None`. `Http2Context::admitted_at()` records the first admitted initial HEADERS time, before body collection and mailbox wait, and `initial_header_bytes()` reports the original decoded header-list charge including pseudo-fields and per-field overhead, before Host/Cookie normalization. These support the separate [experimental unary gRPC server](../packages/fang-grpc/server/README.md), not an automatic protocol switch. Its shorter RPC deadline is checked by the wrapper, not propagated to the owner after response-draft completion. See the [evaluation](HTTP2_EVALUATION.md) for precise lifetime and transport exclusions.
