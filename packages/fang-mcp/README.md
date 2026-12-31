# Optional MCP server

This checkout-only module implements a bounded stateless JSON subset of
[MCP over HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http).
See the [read-only example](../../tools/fang-dev-mcp/main.rt) and its
[separate transport client](../../tools/fang-dev-mcp/client.py).
The ordinary Fang target has no MCP dependency.

## Serve a catalog

Implement `Application` with a live principal lookup, a permission decision
per entry, and an invocation callback. Build `Server::new` once and mount
`server.post(request, &cancelled)` at a single `App::post` path. Share that
server across calls. Only return a principal for a currently valid grant.
The server rechecks the principal and every disclosed entry before it returns
a response, including all descriptors in a filtered list. A changed principal
receives a fresh 401 challenge. A withdrawn grant discards the response and
returns 403. Lookup and grant callbacks may run more than once. Keep them
bounded and free of side effects. These sequential checks cannot close races
after the last observation. Enforce authorization again at the actual side effect.
Never replay a mutation solely because a client lost the response.

The caller supplies one trusted HTTPS origin using Fang's serialized origin
grammar (lowercase DNS-style host and optional canonical port, no path).
Configuration uses the existing Cors validator without mounting CORS middleware.
A present Origin must match exactly once. An empty configured origin allows
clients without an Origin header only. Query parameters and repeated
Authorization headers are rejected before principal lookup. The hosting application supplies TLS, token
verification, cancellation and credential rotation. Never put secrets in
descriptions or exception strings. The public example exposes fixed, public
data over loopback and accepts no credentials.

## Default profile

- Modern clients use `server/discover` with 2026-07-28 protocol, method and
  entry headers and per-request metadata. The
  [2025-11-25 handshake](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle)
  requires an explicit protocol header on subsequent calls. No persistent sessions.
- Ping, tool, resource and prompt listing, tool calls, text resource reads
  and prompt retrieval return a single JSON response. Acknowledged legacy
  initialization notifications have an empty 202 response. Their optional
  params and metadata must be objects and cannot select a modern version.
  Malformed notification parameters receive an empty 400. No streaming,
  batch, subscription, sampling, extension or arbitrary schema support.
- Up to 16 static entries. Plain portable ASCII names or ASCII resource
  URIs, fixed text results and at most one required string named `input`.
  Resource keys require a scheme, `://` and a nonempty suffix with complete
  percent escapes. The server compares keys literally. It does not resolve
  URIs or validate scheme-specific rules.
  Unused arguments never reach callbacks. Inputs are capped at 4,096 UTF-8
  bytes and outputs at 8,192 before JSON escaping. The application must
  bound work and allocation while producing the result. The request and
  response use the standard Fang JSON byte and depth limits.
- A server admits 1–256 concurrent requests. Excess requests receive 429.
  Timeouts up to 60 seconds and external cancellation are cooperative.
  Poll `Budget::stopped` during long work. It also checks Fang's request
  interruption signal and fails closed on clock errors. Socket hangup
  detection depends on the hosting transport. A one-way FIN alone is
  insufficient. A blocking callback cannot be forcibly interrupted. The permit
  stays charged until return, even after cancellation. A late result is
  discarded and receives 503 if the connection still permits a response.

This is an experimental profile. The native tests and HTTP fixtures check
specific cases. No interoperability certification or proof of arbitrary
application authorization is claimed.

## Refusals and Linux fixtures

The profile accepts one application/json document of at most 65,536 encoded
bytes and 32 container levels. Fang field lookups inspect at most 32 members
per accessed object. Request IDs are string tokens or signed i64 integers,
with at most 512 encoded bytes including string quotes. The tool schema's
character count is an upper bound. The server independently checks decoded
UTF-8 byte length. It forwards only the declared input to the callback.

- Unsupported request media type returns 415. Malformed JSON returns 400 with
  `-32700`. Invalid envelopes and ambiguous ID or method fields produce a
  fixed `-32600` error with a null ID. JSON replies carry `Cache-Control: no-store`.
- Invalid client metadata or malformed call arguments return `-32602`.
  Denied and unknown entries share the same response and never run a callback.
- Tool errors and oversized tool output produce fixed `isError` content.
  Resource and prompt execution failures produce `-32603`. Exception details
  and application output are omitted on failure.

The [native route scenarios](src/tests.rt) exercise synthetic principals,
list and call authorization, cancellation during a blocked callback,
concurrent excess admission, a real elapsed deadline, recovery of permits
and payload boundaries. The [loopback client](../../tools/fang-dev-mcp/client.py)
checks actual HTTP headers, JSON-RPC errors, IDs and encoded input boundaries.
Use the pinned Linux toolchain from the respective module directories.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:mcp_test
cd ../../tools/fang-dev-mcp
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:dev_mcp
timeout 90s python3 -I client.py ./bazel-bin/dev_mcp
```

## Tools-only application profile

Use [`tools::Server`](src/tools.rt) at a separate endpoint for the 2025-03-26,
2025-06-18 and 2025-11-25 clients. The [loopback example](tests/forge.rt)
runs on four bounded concurrent HTTP workers. A slow operation occupies a
worker until it returns, so check `Budget::stopped` between bounded steps.
Do not call blocking tools on the readiness thread.

```rust
use fang_mcp::tools::{Field, Tool, Type};
const ISSUE: Tool = Tool {
    name: "issue", description: "Read a visible issue", read_only: true,
    fields: &[
        Field { name: "owner", kind: Type::Text, required: true },
        Field { name: "repo", kind: Type::Text, required: true },
        Field { name: "number", kind: Type::Integer(1), required: true },
        Field { name: "page", kind: Type::Integer(0), required: false },
    ],
};
```

- Supply a fixed identity, public instructions (up to 4,096 UTF-8 bytes),
  at most 64 tools with 32 named arguments each and up to 64 separate
  manual-only actions. The application defines the guidance. Unknown and
  denied names get the same generic message. A manual-only action never
  appears in the list or invokes a callback.
- Return a `Grant { viewer, credential }` from `verify` and check both IDs in
  `allows`. The same check filters descriptors and calls. The server verifies
  the credential and each disclosed tool again before returning. A changed
  grant yields 401 and lost permission yields 403. The application must
  authorize the write at commit time. A lost response cannot undo a write.
  Read the current state before retrying. There is no automatic replay.
- The server accepts one object per POST and optional protocol headers.
  It recognizes initialize, notifications/initialized, ping, tools/list and
  tools/call. All replies carry `Cache-Control: private, no-store`. String
  and signed integer IDs fit in 512 encoded bytes. Calls require a closed
  argument object, which can be omitted when all fields are optional.
  `args.text("owner")` and `args.integer("number")` require no conversion.
  Duplicate decoded keys, undeclared members, null and wrong types fail
  before invocation. The index covers 8,192 values within 64 KiB.
- Successful content includes `isError: false`. Use `Failure::Public`
  only for reviewed, user-facing text of at most 2,048 bytes. Internal
  failures, oversized errors and oversized results get a fixed message
  with `isError: true`. The server validates the JSON envelope after escaping.
- Configure `value_bytes` (1–65,536 decoded bytes per input string) and
  `response_bytes` (1,024–1,048,576 encoded bytes). Match the listener's
  response limit. Large values increase peak memory per active worker.
  A result string, its quoted text, the envelope and the transport buffer
  can coexist. Bound result construction in the application as well.
  The server caches only static descriptors. Listings filter them afresh.

Run the independent [HTTP checks](tests/forge.py) from this module.
The client also starts a fresh fixture for the
[RattleForge MCP sequence](https://github.com/hvckfy/RattleForge/blob/4619a1422b8c93291a7da035fead59bb277fcddf/tests/smoke.py#L719-L801).
It sends the same MCP requests without a version header, checks 30 read
tools and 55 total, withdraws project membership, rotates the owner token
and checks six manual-only actions. The fixture keeps avatar, pin and
attachment changes in memory and counts attempted and applied writes.
Loopback controls stand in for the account settings UI. Only the calls in
this sequence have application behavior. No Forge checkout is required.

The optional measurement uses separate synthetic catalogs of eight and
55 tools and alternates their order across four pairs.
It records the raw latencies of 1,500 loopback requests per process after
50 warm-ups, checks each response and reports server CPU, p99 and peak RSS.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:forge_fixture
python3 -IB tests/forge.py ./bazel-bin/forge_fixture
python3 -IB tests/forge.py ./bazel-bin/forge_fixture --measure > "$RUNNER_TEMP/tools.jsonl"
```

### Cost of the tool catalog

[All 24,000 timed requests](../../benchmarks/optional/mcp-tools.jsonl)
ran against the tools fixture on one Debian 13 VM with eight logical
CPUs on a Ryzen 7 5825U. Each pair alternated order on a private loopback
network. Server CPU comes from process ticks and excludes the Python
client. Peak RSS covers each process lifetime. The table gives medians
over four runs for each cell. Each p99 is the nearest rank within 1,500
samples. Response bytes count the JSON body.

| Method | Tools | Bytes | Server CPU µs/request | p99 µs | Peak RSS KiB |
| --- | ---: | ---: | ---: | ---: | ---: |
| tools/list | 8 | 1,623 | 126.67 | 381.69 | 1,332 |
| tools/list | 55 | 10,140 | 280.00 | 595.86 | 1,566 |
| tools/call | 8 | 108 | 106.67 | 343.32 | 1,280 |
| tools/call | 55 | 108 | 106.67 | 337.84 | 1,310 |

The larger listing returns more data and performs more permission checks.
The matched call returned the same body in both configurations and
showed no difference at the available CPU resolution. The synthetic
callback excludes storage and application work.
