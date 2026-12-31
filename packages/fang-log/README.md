# Application error logging

Use the independent `fang_log` module when an application needs to send a typed diagnostic to its own writer. Importing it installs no handler. A logger takes an explicit `std::io::Write` destination, minimum severity and output format. The [consumer](consumer/src/main.rt) uses stdout. A file opened with the application's access policy, a buffer or another writer works through the same interface.

## Choose a record

Map each application error variant to a reviewed, non-sensitive catalog code such as `store.busy`. Supply the milliseconds since the Unix epoch and the severity. The logger reads no clock, request object, environment or global state. Its schema has no free-text message, untyped field map or error formatter.

| Field | Accepted value |
| --- | --- |
| `level` | `Trace`, `Debug`, `Info`, `Warn` or `Error`, in ascending order |
| `timestamp_ms`, `code` | Caller-supplied `u64` epoch milliseconds and a catalog label |
| `request_id`, `trace_id` | Optional application-approved `u64` and 16 bytes. JSON encodes IDs as a decimal string and 32 lowercase hexadecimal digits respectively. |
| `attempt`, `elapsed_ms`, `retryable` | Optional `u32`, `u64` and boolean |
| `source` | Optional logical module label and nonzero source line |
| `causes` | Up to four inner error codes with optional source, nearest cause first |

`Label::new` accepts a static string of 1–32 bytes. The first byte is a lowercase ASCII letter. Later bytes may also be digits, dots or underscores. The constructor rejects invalid input instead of truncating or rewriting it. A syntactically valid label or a numeric ID can still encode private information. Choose labels in application source, use only correlation values approved for the sink, and drop private error descriptions before constructing the event. Never use credentials, request bodies, raw URLs, request headers, file paths or customer identifiers as diagnostic values.

`Event::push_cause` returns false when full and preserves the existing chain. Omitted optional fields consume no bytes on the wire. JSON always includes a `causes` array. The text format appends one `cause=code@module:line` field per cause and omits the location suffix when absent. Both formats use a fixed field order, one LF per record, and at most 1,024 bytes including that LF.

## Deliver the record

Pass `None` to disable the logger or `Some(Level::Warn)` to admit warnings and errors. Call `enabled` before collecting expensive fields. For a filtered event, `log` returns `Ok(false)` before rendering or touching the writer. For an admitted event, it renders one bounded line and calls `write_all`. Success returns `Ok(true)`.

Logging and flushing run synchronously. An application sharing a writer between threads must serialize access to the whole logger, for example with its own mutex. A slow writer can block its caller. An I/O error can leave a partial line. The application decides whether to disable or replace the writer. Blindly retrying a failed write may duplicate a prefix. Call `flush` to check the writer's flush result before `into_inner` returns it. The logger schedules no background writes, retries or flushes.

## Interpret the source and causes

A `Source` names a location chosen by the application, for example an approved module with `line!()` at the error site. Each cause is an explicit classification supplied while handling an error. Neither one reports the runtime call stack. The [pinned Rattle backtrace implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/backtrace.rt) reports `Disabled` for `capture()` and `Unsupported` for `force_capture()`. It has no stack walker. The [pinned toolchain guide](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/GUIDE.md) documents function names without line or unwind tables and process abort on panic. This module does not recover panics or flush on abort.

Keep diagnostics private to the selected sink. A Fang handler can still return a fixed [redacted HTTP error](../../docs/ERROR_HANDLING.md). Ordinary Fang has no dependency on this module. The [request log hook](../../src/request_log.rt) records a different event. The [queued request adapter](https://github.com/hvckfy/Rattle-Fang/issues/138) owns asynchronous handoff and shutdown, and [distributed tracing](../fang-otel/README.md) owns propagation and export.

The [hosted workflow](../../.github/workflows/fang-log.yml) builds the package and separate consumer and runs the native tests and independent JSON comparison on the pinned Ubuntu toolchain. The initial exact [hosted run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52962148512) passed at PR #797 head `82bd1529`; subsequent revisions require fresh applicable checks. See [#755](https://github.com/hvckfy/Rattle-Fang/issues/755) for the remaining measurements.

## Measure caller overhead

The [separate native benchmark](consumer/src/bench.rt) invokes the production logger with a preconstructed synthetic event and a bounded counting writer. It compares an absent minimum and an enabled minimum using the same text or JSON format in the same proof-enabled optimized executable. The [Linux observer](consumer/measure.py) pins one available CPU, balances enabled/disabled order across eight paired rounds for both formats, and checks attempted/admitted records, writes and output byte counts. It measures 1,048,576 calls per throughput arm after 16,384 warmup calls, and samples 16,384 individual calls in a separate latency arm. The report retains per-round values and medians and ranges, plus paired enabled-minus-disabled differences.

The throughput metric excludes the timing of individual calls. Process CPU per attempt includes startup, warmup and final accounting; the native peak RSS is sampled from `VmHWM`, and sampled P50/P95/P99 include monotonic clock observations. The writer deliberately does not perform external I/O or retain output. The measurements do not measure HTTP requests, event construction, concurrent writers, real file/network sinks, a production latency bound or ordinary Fang performance. The package remains optional and does not change the default HTTP path. Quantitative results require the actual hosted run; the package's ordinary native and independent consumer checks remain separate.
