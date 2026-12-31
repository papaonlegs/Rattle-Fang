# Export request metrics to OTLP

## Unreleased changes

[Issue #387](https://github.com/hvckfy/Rattle-Fang/issues/387) adds `@fang_otel//metrics:fang_otel_metrics` within the optional [tracing package](../README.md). Select this target explicitly. It depends only on the existing Protobuf package and standard library. The HTTP client belongs to the [example application](consumer/main.rt). Fang core has no instrumentation or default enablement change.

## Record, collect and drain

One owner records each completed request once. Measure elapsed microseconds with a monotonic clock. For the boundaries, pass positive Unix nanoseconds from a reliable wall clock. Supply static operator-approved `service.name` and `service.version` strings of 1–64 ASCII letters, digits, dots, underscores or hyphens. Syntax cannot prove a value contains no secrets. Keep credentials, user data and request values out of both fields.

```rattle
use fang_otel_metrics::{Meter, Resource, Temporality};
use std::time::Duration;

let resource = Resource { service: "fixture", version: "1.2" };
let mut meter = Meter::new(resource, Temporality::Delta, 1_700_000_000_000_000_000, 2)?;
meter.observe(1_000)?;
meter.collect(1_700_000_001_000_000_000)?;
meter.observe(10_001)?;
meter.close(1_700_000_002_000_000_000)?;
while meter.queued() > 0 {
    meter.export(2, Duration::from_secs(3), |body, timeout| post(b"/v1/metrics", body, timeout))?;
}
```

The example's `post` function is for synthetic loopback traffic. In an application enforce authenticated transport, a trusted destination, the total timeout, HTTP 200, Protobuf content type and a response size cap during reads. Keep export on an application-owned worker. The callback receives uncompressed `ExportMetricsServiceRequest` bytes and returns the raw `ExportMetricsServiceResponse`. No implicit thread, timer, HTTP hook, trace propagation or per-request network operation runs.

## Aggregation and time

The [OpenTelemetry metrics model](https://opentelemetry.io/docs/specs/otel/metrics/data-model/) uses intervals open at the start and closed at the end. Every successful collection requires an end strictly after the previous end. Delta collection clears the aggregate and advances the start. Cumulative collection keeps the initial start and all observations. Start a new series on reset. Use a single writer per resource and stream.

| Stream | OTLP type | Values |
| --- | --- | --- |
| `fang.request.count` | Monotonic Sum | Signed 64-bit integer, unit `{request}` |
| `fang.request.duration` | Explicit Histogram | Microseconds, unit `us`, inclusive upper bounds 1,000 / 10,000 / 100,000 / 1,000,000 and an overflow bucket |

The five independent bucket counts sum to the request count. A count or unsigned microsecond sum overflow refuses the entire observation before mutation. The sum converts to a Protobuf double at encoding, with possible rounding above 2^53. Both metrics share the fixed instrumentation scope `fang-otel`. Match tracing by service name, scope and time. There are no dynamic labels, IDs, exemplars, paths, log fields or CPU samples. This is a fixed application metric profile and does not implement automatic HTTP semantic conventions.

## Limits and failure policy

- Keep 1–256 aggregate windows in a preallocated FIFO. A full collection leaves the aggregate and boundaries intact. Drain and collect again. Empty intervals can be collected explicitly. Close submits only pending observations and may return `Full`. After a successful close, drain until the queue is empty. Dropping the owner discards remaining data.
- Each export removes at most 1–32 windows, with two data points per window. Requests use the existing 65,531-byte Protobuf limit. An empty queue skips the callback. A positive timeout of at most 60 seconds covers the transport call. The owner checks elapsed time after return and cannot interrupt a blocking callback.
- Replies are limited to 4,096 bytes. Empty success and warning-only responses accept all points. Invalid Protobuf, duplicate acknowledgement fields and impossible rejection counts fail the batch. The implementation discards diagnostic text. Following the [OTLP partial-success contract](https://opentelemetry.io/docs/specs/otlp/), rejected points are counted without replay. A transport, clock, timeout, encoding or reply failure drops the whole batch locally, even if the collector may already have accepted some data. Later cumulative samples still include previously recorded observations.
- Saturating counters distinguish refused observations, full collection attempts, accepted and dropped data points and failed batches. Successful export returns the number of windows attempted, including partially rejected windows. Only one owner mutates the meter. Applications coordinate their own handoff and shutdown deadlines.

## Hosted Linux fixtures

Use the module's pinned Rattle revision and Bazel 9.3.1. From the package root the targets are `//metrics:fang_otel_metrics` and `//metrics:metrics_test`. The [scalar contracts](src/bounds.rt) cover chronological boundaries and checked addition. They do not establish OTLP correctness, timing, delivery or a complete queue invariant. The [native fixtures](src/tests.rt) cover boundaries, overflow, admission, closure, partial success, malformed replies, timeout and transport errors.

The [independent consumer root](consumer/MODULE.bazel) builds `//:metrics_example`. On an isolated hosted Linux runner with loopback port 14318 free, the [collector fixture](consumer/collector.py) takes paths to a separately provisioned [otelcol-contrib 0.137.0](https://github.com/open-telemetry/opentelemetry-collector-releases/releases/tag/v0.137.0) and that executable. It checks the reported version, exercises a down and malformed peer, then starts the [local pipelines](consumer/collector.yaml) in separate temporary directories for each temporality. It compares collector-emitted metric values, resource context and a synthetic trace. Provision a verified binary independently. The script does not authenticate or download it.

Builds, proof verdicts, collector interoperability and overhead measurements remain unverified. Automatic integration with [#213](https://github.com/hvckfy/Rattle-Fang/issues/213), a production authenticated exporter and matched disabled/enabled measurements are outside this source change.
