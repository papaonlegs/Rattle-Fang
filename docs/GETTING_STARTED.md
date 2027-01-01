# Serve a health endpoint

Register `GET /healthz` and return `ready` with a trailing newline. The [README example](../README.md#quick-start) listens on `127.0.0.1:8080` and serves one connection at a time.

1. Choose a [dependency source](#installation).
2. Register the [serial handler](#serial-startup) or use a [fixed worker pool](#fixed-concurrent-startup).
3. [Run the consumer test](#run-the-consumer-test) or [test a route without a socket](#test-a-route-without-a-socket).

## Serial vs. concurrent App startup

Both modes use the same compiled router and HTTP limits. Choose serial serving for one connection at a time. Choose fixed workers when requests can run independently or the application needs bounded concurrency.

### Serial startup

The [serial App example](../tests/consumer/app_example.rt) serves the health route with the default address:

```rattle
#![dialect(Rust)]

use fang::{App, Response};
use std::io;

fn main() -> io::Result<()> {
    let mut app = App::new();
    app.get(b"/healthz", |_, _| Response::text("ready\n"))?;
    app.run()
}
```

<!-- figure: health -->

`app.run()` consumes the application and blocks until the process exits or the server loop fails. An idle persistent client can occupy the serial server until its idle timeout.

- **Change limits** with `app.configure(config)` and `app.set_requests_per_connection(count)` before starting the server.
- **Choose a port** with `app.bind(address)?`. Use `local_addr()` to read the bound address, then `run(&stop)` or `run_concurrent(&stop, limits)`. See the [configuration example](../tests/consumer/app_config_example.rt).
- **Use a lower-level server** by passing `app.into_router()?` to `run_with_router` on a bound `Server`. See the [server reference](DESIGN.md#serial-standalone-server-implemented-hosted-verification-passed).

### Fixed concurrent startup

The [concurrent App example](../tests/consumer/app_concurrent_example.rt) uses a fixed worker pool and cooperative shutdown:

```rattle
#![dialect(Rust)]

use fang::{App, ApplicationError, ConcurrentConfig, Request, RequestValues, Response};
use std::io;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

fn health(_: &Request, _: &mut RequestValues) -> Result<Response, ApplicationError> {
    Response::text("ready\n")
}

fn main() -> io::Result<()> {
    let mut app = App::new();
    app.get(b"/healthz", health)?;
    let stop = AtomicBool::new(false);
    app.run_concurrent_on(
        "127.0.0.1:8081",
        &stop,
        ConcurrentConfig { workers: 4, queue_capacity: 64, drain_timeout: Duration::from_secs(5) },
    )
}
```

The call consumes the App and blocks until serving ends. It accepts:

- `address`: the listen address, here IPv4 loopback port 8081.
- `&stop`: a caller-owned atomic flag. The example initializes it to false and never changes it. In an application that needs cooperative shutdown, another thread must set it to true, for example with `stop.store(true, Ordering::Release)`. Fang does not install a signal handler.
- `workers`: the fixed number of native worker threads, from 1 to 1,024. Workers handle requests; idle HTTP connections are parked rather than retaining a worker.
- `queue_capacity`: the additional connection-slot count, from 1 to 1,024. The server admits at most `workers + queue_capacity` slot-owned connections. If all slots are occupied, the acceptor accepts and immediately closes an extra socket without parsing a request or sending a response. The kernel listen backlog is separate.
- `drain_timeout`: the duration from zero through 24 hours used to set a monotonic cutoff when admission stops. First requests on admitted connections and already-arrived follow-ups may start strictly before the cutoff; zero prevents any waiting request from starting after the drain transition. The listener closes during the stop transition. This is not a deadline for active exchanges or for the call to return: active requests retain their I/O deadlines, synchronous callbacks must return, and workers are joined before return.

See [bounded concurrent serving](DESIGN.md#bounded-concurrent-server) for admission, deadlines, resource limits and drain semantics, and the [SIGTERM recipe](#stop-a-concurrent-application-with-sigterm) for an executable process-level shutdown example.

For a deferred response in the fixed worker pool, see [owned HTTP continuations](ASYNC_HANDLERS.md). A timer or owned readable-socket wait releases its worker. On resumption, the continuation runs synchronously without arbitrary preemption. Serial, adaptive and HTTPS serving retain their synchronous contracts.

## Installation

Fang is available through three separate channels. Each one has its own version, and none of them includes the Rattle compiler.

| Channel | Version | Bazel dependency |
| --- | --- | --- |
| [Source archive](#source-archive) on GitHub, the canonical release | `v0.2.1` | `local_path_override` to the extracted archive |
| [Community registry](#community-registry), unofficial | `0.1.0` only | `bazel_dep` with the registry configuration |
| [Checkout](#checkout-of-master) of `master` | Unreleased | `local_path_override` to the checkout |

This guide describes `master`, including features added after the releases. `MODULE.bazel` on `master` can declare the same version as the latest release, so the version number alone does not identify a release. Each tag has its own copy of the documentation.

With every channel, supply the pinned Rattle module with its prebuilt compiler using `--override_module="rattle=$RATTLE_WORKSPACE"` and Bazel 9.3.1. Follow the [toolchain requirements](STATUS.md#rattle-baseline) and the [consumer build target](../tests/consumer/BUILD.bazel) for a Rattle application.

### Source archive

The [v0.2.1 release](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.1) provides `fang-v0.2.1.tar.gz` and `SHA256SUMS`, not a compiler or executable. Download both files to one directory, check the digest and extract the archive:

```sh
sha256sum --check --strict SHA256SUMS
tar -xzf fang-v0.2.1.tar.gz
```

Point your project's `MODULE.bazel` at the extracted directory:

```starlark
bazel_dep(name = "fang")
bazel_dep(name = "rattle")

local_path_override(
    module_name = "fang",
    path = "third_party/fang-v0.2.1",
)
```

The path is an example. The [release workflow](../.github/workflows/release.yml) builds and tests the consumer inside the extracted archive before publication. It does not test a separate project with this path.

### Community registry

The [unofficial community Rattle Registry](https://rattle.onle.gs/) is maintained independently of Fang's releases. Its [version list](https://rattle.onle.gs/modules/fang/metadata.json) contains only `0.1.0`; later versions are not available there. Add the registries to your project's `.bazelrc`, in this order as documented by the [registry maintainers](https://github.com/papaonlegs/rattle-registry#use-it):

```text
common --registry=https://rattle.onle.gs
common --registry=https://bcr.bazel.build
```

Declare the dependency in `MODULE.bazel`:

```starlark
bazel_dep(name = "fang", version = "0.1.0")
bazel_dep(name = "rattle")
```

The registry resolves Fang, not the Rattle toolchain itself. The published [registry source record](https://rattle.onle.gs/modules/fang/0.1.0/source.json) points to the canonical [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) archive and its SHA-256 integrity digest. This configuration is the registry-documented resolution path, not a Fang-hosted registry-consumer test result.

### Checkout of master

For the latest development behavior, use `local_path_override` with the path of a Fang checkout. See the [checkout-based consumer module](../tests/consumer/MODULE.bazel), which is the tested installation arrangement in Fang CI.

From `tests/consumer`, the hosted Linux job builds and exercises the exact README source:

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:app_example
timeout 20s python3 -I check-app-example.py
```

The harness starts the binary, sends 100 requests on one loopback connection, checks the responses and final close, then terminates the child. See the [App design](DESIGN.md#application-setup) for registration, limits, and startup errors.

## One-shot health example

The [health example](../tests/consumer/health_example.rt) registers one exact method-and-path route, `GET /healthz`. Its handler decodes the single `format=plain` query pair and returns `200 OK`, `Content-Type: text/plain`, and the six-byte body `ready\n`. It maps a decoded control byte to a fixed application `400 Bad Request`. The request metadata and response helpers are part of FANG-013 and have passed the hosted consumer checks; the API is not stable.

## Run the consumer test

Use the [consumer CI job](../.github/workflows/exchange.yml) on GitHub-hosted `ubuntu-24.04`. It selects Bazel 9.3.1 and supplies `RATTLE_WORKSPACE`, the absolute path to the pinned Rattle module with its prebuilt compiler. The [consumer module](../tests/consumer/MODULE.bazel) resolves Fang to the checkout at `../..`, not a registry package. From `tests/consumer`, the job runs:

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false --test_output=errors //:health_example_test
```

The test queues `GET /healthz?format=plain` as a bodyless HTTP/1.1 request on an ephemeral IPv4 loopback port and closes the client's write half. It calls `serve_one_with_routes` once, reads to EOF, and compares every response byte, including the content type, `Connection: close`, `Content-Length: 6`, and the body's final newline. Success means the program exits zero; it does not print the response.

The health request needs no framing fields; its handler receives an empty `Request::body()` slice. A routed client can send one decimal `Content-Length` or, in HTTP/1.1, one `Transfer-Encoding: chunked`, never both. The handler receives only complete payload bytes, at most 65,536 by default, not chunk sizes or delimiters. End chunked input with `0\r\n\r\n`; do not declare or send trailers. See [chunked request bodies](DESIGN.md#chunked-request-bodies) for framing limits, failure responses, and the distinction between decoded bytes and raw header metadata.

The listener blocks in `accept` if no client connects. Each call handles one connection, not a stream of requests. The example has no concurrency or graceful shutdown and is not a production server. See the [design](DESIGN.md) for request limits, middleware ordering, and error responses.

## Stop a concurrent application with SIGTERM

A service manager can ask an application to stop without delivering the stop signal to Fang itself. The [SIGTERM consumer](../tests/consumer/sigterm_example.rt) creates its stop flag and subscribes using the pinned [`std::signal::Signals` API](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/signal.rt). Call `Signals::new(&[Signal::Terminate])` before attempting to start **any** thread, including Fang workers. The Rattle signal subscription blocks SIGTERM so that subsequent threads inherit the mask; `signals.wait()` receives it synchronously in a dedicated application thread. Dropping the subscription does not restore the old signal mask.

The example's first SIGTERM sets an application-owned `AtomicBool` passed by reference to `BoundApp::run_concurrent`. The signal receiver remains detached and consumes later SIGTERMs without escalating. Repeated standard signals can coalesce while pending; they are not a counted queue. A service manager can enforce its own separate escalation policy if necessary. Neither a second SIGTERM in this example nor Fang's drain timeout interrupts a running handler.

On shutdown Fang closes admission and the listener, allows admitted work to follow the configured `drain_timeout`, and joins active workers. A synchronous handler must return, even after the drain period; a blocked callback can delay process exit. Keep application work bounded and resource cleanup explicit.

The [process fixture](../tests/consumer/check-sigterm.py) starts two isolated child processes and sends real SIGTERM signals to each child, not the test runner. It checks active-request completion, queued-request admission before the signal, refusal of new connections after listener closure, a second SIGTERM while a handler is held, and normal exit status 0. With a positive drain window the queued request completes; with a zero drain window it closes without entering its callback. Its test-only stdin control releases the held callback; application handlers should not depend on stdin for shutdown.

The hosted consumer and extracted-source verification build and exercise this example with:

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:sigterm_example
timeout 60s python3 -I check-sigterm.py
```

Run these commands from `tests/consumer` on the supported pinned Linux toolchain. See [server behavior](DESIGN.md#serial-standalone-server-implemented-hosted-verification-passed) for stop and drain limits. Signal handling remains outside the framework.

## Test a route without a socket

`fang::testing::exchange(&router, bytes)` passes one raw HTTP/1 request to a compiled router and returns the complete response bytes. It opens no listener and uses the same parser, router, error policies, and serializer as the server. The testing API is unstable. The snippets below are condensed from the [in-process consumer test](../tests/consumer/in_process.rt), which the hosted consumer job runs as `//:in_process_test`.

Register the route and compile the application with `into_router()`:

```rattle
use fang::{testing::exchange, App, Response};

let mut app = App::new();
app.post(b"/items/:id", |req, _| {
    assert_eq!(req.param(b"id").unwrap(), b"42");
    assert_eq!(req.raw_query().unwrap(), b"save");
    assert_eq!(req.body(), b"abc");
    Response::text("saved")
})?;
let router = app.into_router()?;
```

Write the request as it appears on the wire, including CRLF line endings, `Host` for HTTP/1.1, and framing for the body. Then compare every response byte:

```rattle
let input = b"POST /items/42?save HTTP/1.1\r\nHost:x\r\nContent-Length:3\r\n\r\nabc";
let saved = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Type: text/plain; charset=utf-8\r\nContent-Length: 5\r\n\r\nsaved";
assert_eq!(exchange(&router, input).unwrap().as_slice(), saved);
```

An HTTP error is still a complete response. This request ends its head but omits the `Host` field that HTTP/1.1 requires, so the parser rejects it with a fixed 400:

```rattle
let rejected = b"HTTP/1.0 400 Bad Request\r\nConnection: close\r\nContent-Length: 12\r\n\r\nBad Request\n";
assert_eq!(exchange(&router, b"GET / HTTP/1.1\r\n\r\n").unwrap().as_slice(), rejected);
```

An incomplete request has no response. Here the body stops one byte short of its declared length, so the result is `None` and the handler does not run:

```rattle
assert!(exchange(&router, b"POST /items/42 HTTP/1.0\r\nContent-Length:3\r\n\r\nab").is_none());
```

`None` does not always mean incomplete input: the helper also returns it when a response cannot be serialized or must stream a body. A panic, including a failed assertion in a handler, aborts the test process.

Each call handles one request, ignores bytes after it, and always closes the exchange. Use a socket test for keep-alive, timeouts, segmented or slow peers, streaming bodies, concurrency, and shutdown. See [testing support](DESIGN.md#testing-support-unstable-api) for the limits.

## Preview a label from a JSON string

The [label preview example](../tests/consumer/label_preview.rt) registers `POST /labels/preview`. Send a JSON string with `Content-Type: application/json`. The handler calls `request.json()?.decode_string()` and accepts labels from 1 through 16 decoded UTF-8 bytes. For example, `"A\u0022B"` becomes the three-byte label `A"B`; `Response::json_string` returns `"A\"B"` on the wire. The constructor limits the encoded body, quotes and escapes included, to 65,536 bytes.

Malformed input, a non-string root, the wrong media type, and an invalid label all receive the same application-defined 400 with body `"invalid label"`. A declared body above the transport cap receives 413 before the handler runs. The hosted consumer target is `//:label_preview_test`.

## Update a typed JSON record

The [task example](../tests/consumer/record_example.rt) updates a record with `PUT /tasks/:id` and reads it back with `GET`. Name each field once to decode it, and check application rules before changing state:

```rattle
let object = request.json_object()?;
let title = object.string("title")?;
let priority = object.integer("priority")?;
if priority < 0 || priority > 100 { return Err(JsonRecordError::Invalid("priority")); }
```

`JsonRecordError::response()` turns a failure into a 400 or 422 with a body such as `{"error":"missing","field":"title"}`. Build a reply with `JsonWriter` and pass it to `Response::json`. For nested objects and lists of records, use `request.json_tree()` as in the [order example](../tests/consumer/order_example.rt); its errors name the element, for example `lines[2].price`. The [record contract](DESIGN.md#typed-json-record-contract) lists field types, limits and errors. The hosted consumer target is `//:record_example_test`.

## Opt in to `nosniff`

Call `App::enable_nosniff()` before compiling the application to append `X-Content-Type-Options: nosniff` to normal and early responses from matched routes. It is off by default and does not change parser rejections, path misses, or method mismatches. If a matched response already sets the field or leaves insufficient response-metadata capacity, Fang discards that response and sends its fixed redacted `500 Internal Server Error`; the callback-error policy does not run. The [proof-enabled consumer example](../tests/consumer/nosniff_example.rt) checks the exact wire responses.

To control what browsers send in `Referer`, call `App::enable_referrer_policy(ReferrerPolicy::StrictOriginWhenCrossOrigin)` or another `ReferrerPolicy` value. The field follows the same rules as `nosniff`, including the 500 when a matched response already sets it.

## Stream an HTTP response and stop on write failure

Use a stream when a handler produces bounded pieces of output rather than assembling one complete body. For server-sent events (SSE), the [proxy fixture](../tests/consumer/proxy_fixture.rt) returns this draft from its `/events` route:

```rattle
Response::sse(|stream| {
    stream.send_data("first")?;
    thread::sleep(Duration::from_secs(1));
    stream.send_data("second")
})
```

The example imports `std::thread` and `std::time::Duration`. The two sends are synchronous; the sleep occupies the serving thread for one second. For arbitrary bytes use `Response::stream` and `stream.write(bytes)` instead. For the complete route and exact multiline event framing, see the [SSE consumer](../tests/consumer/sse_example.rt) (`//:sse_example_test` in the [hosted consumer job](https://github.com/hvckfy/Rattle-Fang/actions/runs/50828104885/job/156868034180)).

Make authorization and other decisions that determine the status before returning the streaming draft. Middleware can replace the draft before transmission; HEAD does not invoke its producer. Transmission of the response head commits the status and headers. After the head has been written, the producer receives a borrowed writer. Returning an error cannot substitute another HTTP response, even if no complete event reached the client.

- Keep work in bounded units. `response_body_limit` (65,536 bytes by default) applies to each raw write or entire encoded SSE event, not to the total stream. Reserve space for SSE field prefixes and line breaks. Fang does not bound application allocations or captured resources.
- Propagate every write or event error immediately, as the example does with `?`. A size, deadline or I/O error permanently disables that writer; retrying it cannot recover the connection. Returning normally releases producer-local resources and drops the owned callback captures; for a resource with explicit cleanup requirements, perform that cleanup before returning the error. A producer may be discarded without invocation, so never rely on code inside it to clean up resources that must be released even when it is not called. A panic or non-returning application callback is not a cleanup guarantee.
- One `write_timeout` (five seconds by default) covers the head, producer, every write and final chunk. It is not restarted per event. A slow reader can block a write while the socket has no capacity. The writer observes failures when it next checks state or attempts I/O; a reset can fail a write, but a client that half-closes its request side may still read the response. `flush()` checks the writer state and deadline only; it is not a peer-delivery acknowledgement.
- End on producer success to send the final zero chunk, provided no failure was latched and budget remains. On error, the connection closes without a replacement status or clean terminating chunk; already-written bytes may include a partial chunk. The client must handle incomplete delivery. Ordinary streams close their HTTP/1.1 connections rather than reusing them.

An active producer occupies an existing worker until it returns, including while blocked on a write. Failed I/O returns an error to that producer; it does not force the producer to return. Stop admission does not forcibly interrupt a producer or its current write. Keep computation and external waits bounded and, if your application needs earlier cooperative stop, arrange an application-owned stop signal checked between units. There is no built-in producer cancellation signal, background event queue or asynchronous delivery. Neither a write deadline nor a drain timeout guarantees shutdown at a fixed instant when arbitrary application work does not return.

The [root stream tests](../src/stream_tests.rt) and [non-reading-peer test](../src/stream.rt) cover first output before producer completion, exact chunk framing, failure latching, a reset client and a stalled write; [the hosted exchange](https://github.com/hvckfy/Rattle-Fang/actions/runs/50828104885/job/156868033966) passed these checks at the original streaming revision `854c3c6b94cdb9683eba6194dbf015c520762edd`. The [active-stream shutdown fixture](../src/server.rt) verifies graceful completion of admitted event streams in a bounded scenario ([hosted result](https://github.com/hvckfy/Rattle-Fang/actions/runs/51092932592/job/157767549004)). See [streaming and SSE](DESIGN.md#streaming-and-server-sent-events) for the API reference and exact constraints, and the next section for proxy-specific behavior.

## Run behind a reverse proxy

A reverse proxy can add TLS and HTTP/2 or HTTP/3 for clients while it talks HTTP/1.1 to Fang. That is distinct from the separate [HTTPS server](../packages/fang-https-openssl/README.md), which supports reader routes, chunked responses and SSE over HTTP/1.1. It serves one exchange by default or up to 100 with explicit reuse. The [nginx configuration](../tests/consumer/proxy-nginx.conf) shows the settings that matter:

- **Connections:** Each idle upstream connection holds one connection slot and one file descriptor of a concurrent server, but no worker; it occupies a serial server. Keep the total `keepalive` count of all nginx worker processes well below `workers + queue_capacity`. Close idle connections before Fang's five-second idle timeout, so that nginx does not reuse a connection that Fang is closing.
- **Server-sent events:** With buffering on, nginx can hold small events until more data arrives or the stream ends. Set `proxy_buffering off`, or add `X-Accel-Buffering: no` to the response with `add_header`.
- **Client address:** By default `request.client_ip()` returns the address of nginx. Let nginx append the client with `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for`, build a policy with `TrustedProxies::new().trust(b"127.0.0.1")`, where the address is the one from which nginx connects, and pass it to `App::trust_proxies(policy)`. Trust only your own proxies. The result is `None` when a trusted proxy sends an unusable field. See the [rules](DESIGN.md#client-address-and-trusted-proxies) and the [example](../tests/consumer/trusted_proxy_example.rt).
- **Slow clients:** With buffering off, a slow client can backpressure Fang through the proxy. The same write budget still applies to the Fang stream; the proxy can buffer data independently.

The hosted `consumer` check runs a [fixture](../tests/consumer/proxy_fixture.rt) directly and through nginx 1.30.9, pinned by image digest. The [check](../tests/consumer/check-proxy.py) compares status, application fields and body for GET and HEAD, and covers the client address with forged fields, connection reuse, event timing, slow and stalled readers, and client cancellation. It runs over plain loopback HTTP and does not cover TLS, HTTP/2, request bodies or performance.

The [historical proxy run](https://github.com/hvckfy/Rattle-Fang/actions/runs/51037830830/job/157578145005) at `b7dd6a579c229018b1a7631719edf714bd065dd1` observed the following timings with nginx 1.30.9 and the fixture's one-second gap between events:

| Route | First-event line (s) | Stream completion (s) | Slow-reader completion (s) | Producer failure observed after client close (s) |
| --- | ---: | ---: | ---: | ---: |
| Direct | 0.000 | 1.001 | 1.624 | 0.051 |
| nginx buffering on | 1.001 | 1.001 | 1.626 | 0.051 |
| nginx buffering off | 0.001 | 1.001 | 1.624 | 0.051 |
| nginx buffering on, response with `X-Accel-Buffering: no` | 0.001 | 1.001 | Not measured separately | Not measured separately |

The fixture reads the first event's data line, not a browser-rendered event. These are single-run loopback observations rounded to milliseconds, not a guaranteed latency or a benchmark. With buffering on, the first event may also arrive promptly depending on how nginx reads the upstream bytes. Direct and unbuffered stalled streams both reported failure by the combined observation at 5.449 seconds with a five-second write timeout; healthy requests succeeded afterward. The cancellation measurement observes the producer's failure counter, not a precise worker-release timestamp. In a deployment, measure first-event arrival and producer completion separately on the direct and proxied routes; inspect both sides of the proxy before attributing a slow downstream reader to Fang.

## Generate a response request ID

Call `App::enable_request_id()` before compiling the application. Normal and early matched-route responses then carry `X-Request-ID: 1`, `X-Request-ID: 2`, and so on from that router. Fang does not echo the client's ID or pass the generated ID to callbacks. Leave one metadata line and enough bytes for the complete field after post-handlers and any `nosniff` and `Referrer-Policy` fields; do not set `X-Request-ID` yourself when the policy is enabled. See the [consumer example](../tests/consumer/request_id_example.rt) and [policy scope and counter limits](DESIGN.md#application-setup).

## Allow cross-origin requests

Build a `Cors` policy and pass it to `App::enable_cors(policy)` before compiling the application. `Cors::new()` allows no origin; add each browser origin with `allow_origin(b"https://app.example")`, and add methods, request headers, exposed headers, credentials, and a preflight cache lifetime as needed. Each step returns `Result<Cors, RequestError>` and rejects invalid or conflicting settings, such as a wildcard origin with credentials. Fang answers preflights for routed paths itself and adds CORS fields to matched and callback-error responses. CORS does not authenticate or block requests, so keep authentication and CSRF protection on routes that change state. The [consumer example](../tests/consumer/cors_example.rt) shows a complete policy and its exact responses; see [cross-origin resource sharing](DESIGN.md#cross-origin-resource-sharing-implemented-hosted-verification-passed) for the full behavior and limits.

## Read and write metadata

In a handler, use `request.header_values(name)` for borrowed, trimmed values in wire order. An empty result means no match; a present empty value is a single empty slice. `request.raw_query()` distinguishes a missing query from an empty one. Use `request.query_pairs()` for up to 32 decoded byte pairs, including duplicates. A decoding error is not automatically a 400: choose `Status::BadRequest` to send an application response, or propagate the error for Fang's fixed 500.

For one numeric parameter, `request.query_u64(b"limit")` returns `Ok(None)` when the name is absent and an error for a repeated, empty, non-digit, or out-of-range value. Check any narrower application limit yourself, as the [query integer example](../tests/consumer/query_integer_example.rt) does. See the [decoding order and errors](DESIGN.md#routing-and-handlers-implemented-api-not-stable).

For a URL-encoded POST, the [form example](../tests/consumer/form_example.rt) calls `request.form_pairs()` and chooses a fixed 400 on error instead of echoing input. Send one `Content-Type: application/x-www-form-urlencoded` field, optionally ending in the literal `; charset=utf-8`. The helper reads fixed-length or chunked bodies up to the configured cap and returns at most 32 ordered byte pairs, not UTF-8 strings. Empty keys, malformed percent escapes and decoded C0 or DEL bytes fail. This unstable helper does not parse multipart uploads.

For a file upload, the [upload example](../tests/consumer/upload_example.rt) calls `request.multipart(&limits)` with its own field, file and size limits, and returns the bytes under a name that the application chooses. Never use the client's filename as a path. The upload stays in memory. A request can carry 64 KiB by default; for larger files raise the [body limits](DESIGN.md#body-limits) as in the [large body example](../tests/consumer/large_body_example.rt), together with the multipart limits. With large limits, also set `request_body_budget`, so that many uploads at once cannot use up the memory. To handle a large body without holding it, register a handler that [reads it in parts](DESIGN.md#reading-a-body-in-parts). See [multipart form data](DESIGN.md#multipart-form-data) for the accepted format.

Use `add_header` for an opaque printable ASCII field, `content_type` for one media type, and `set_cookie` for a cookie with fixed security attributes. Together these helpers allow 32 lines and 8 KiB of serialized metadata. These helpers do not automatically infer a content type or establish TLS. `Response::redirect` accepts a validated local location and returns an empty 302; `Response::redirect_with` sends 301, 303, 307 or 308 instead. A client that follows a 307 or 308 automatically must not change the method, while for 301 or 302 it may rewrite `POST` to `GET` or keep it. A 204, 205 or 304 requires an empty body; 204, 304 and `HEAD` omit the body and `Content-Length` but retain metadata, and a 205 to a non-`HEAD` request sends `Content-Length: 0`. `Response::html` and `Response::binary` set an explicit content type, and `Status::from_code` accepts other registered 4xx and 5xx codes that Fang does not reserve, except 511, which is for intercepting proxies. `Response::json(Status::Created, body)` returns a 201 JSON resource. For authentication middleware, return `Ok(Some(response))` with `Status::Unauthorized` and a `WWW-Authenticate` field; other failures such as `ApplicationError::Forbidden`, `Conflict`, `UnprocessableContent`, `TooManyRequests`, and `ServiceUnavailable` send fixed redacted responses. See [response metadata](DESIGN.md#response-metadata) for the accepted syntax and limits. The API is unstable: new `Status` variants can break exhaustive matches.
