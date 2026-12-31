# Request input measurements

On the pinned Linux x86-64 runner, start in this directory with Python 3.12,
GDB and the configured Rattle workspace.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:request_input //:sync_allocations
python3 -IB measure.py > lookup.jsonl
```

The in-process handler receives one already parsed request. It asks for
the first value, uniqueness or presence after twelve unrelated fields.
Each fixture has zero, one or two matching fields. A comma in the first
value stays intact. The vector and borrowed methods return the same
observable answer. Four pairs alternate order for 20,000 calls per sample.
The [shared controller](../sync/measure.py) reads process CPU and peak RSS.
Time includes two clock reads and the expected-result check per call.
Process CPU also includes the two synchronization messages. Measure
ordinary end-to-end throughput and p99 separately on the HTTP workload.

The `basic` rows compare the application and Git parser profiles on
identical public synthetic input. Fixtures 0–3 are absent, valid, repeated,
and malformed after one decoded group. Both arms build and clear their
profile-sized scratch on each call and check the same outcome. The
callback checks fixture labels only. No account lookup, real credential
or HTTP challenge is included.

A separate binary with inlining disabled exposes the same two markers as
the [GDB allocation counter](../sync/allocations.py). Calibration checks
the three allocator entry points. Eight operations per cell must show
zero allocator requests for borrowed queries and misses, and at least one
request per vector hit. These are Rattle heap requests, excluding native
libraries, stack memory, request parsing and response construction. Keep
the raw JSON lines only for successful runs ending in `complete`.

## Multipart

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:multipart_input
python3 -IB multipart.py > multipart.jsonl
```

The [driver](multipart.py) starts a separate process per measurement.
Four trials alternate the order of the readers and input block sizes.
Both readers validate one file and check every payload byte. The timer
includes parser construction, parsing, delivery, validation and dropping
the result. The request, input storage and one warmup are prepared first.
No network, filesystem, HTTP decoding or application persistence is timed.

The buffered reader gets the complete entity from a parsed request for
the 4 KiB and 32 KiB cases. The incremental reader uses the request for
the media type, supplies the part head and closing delimiter separately
and reuses one 512 B, 8 KiB or 64 KiB input block, including for the 1 MiB
and 16 MiB cases. Those larger entities exceed the test exchange's body
limit and run only on the incremental reader. The sink keeps two counters.

Compare medians of `mib_per_s` and `cpu_ms_per_mib` by mode, file size
and block size. The denominator counts file bytes. For memory, compare
`peak_rss_kib` across sizes at the same block size. Linux VmHWM includes
startup, the fixture, allocator state and warmup. It cannot isolate parser
memory or resolve small differences. The core test
`parser_buffers_stay_fixed_while_the_sink_receives_a_mebibyte` also
checks the capacities of both retained byte vectors during delivery.
Per-call percentiles with very few operations are descriptive only.

The [in-memory example](../../tests/consumer/upload_example.rt) copies
borrowed data inside the callback and discards it on a rejected event or
failed `finish`. The [file adapter](../../packages/fang-files/http/src/upload.rt)
feeds newly read bytes and keeps the file private until the full form has
been accepted. The parser limits content bytes and counts by part kind.
Enforce the complete wire budget and timeout separately on the body reader.
