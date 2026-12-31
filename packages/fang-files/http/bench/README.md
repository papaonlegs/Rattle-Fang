# Measure synchronous response ownership and range selection

Run on an approved Linux x86-64 runner with the pinned Rattle toolchain,
Python 3 and GDB. Start in the [file HTTP module](../README.md) with a
clean checkout and new output paths. Record the runner and compiler
identity alongside both outputs.

```sh
bazel build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //bench:profiles //bench:sync_allocations //bench:memory
timeout 30s python3 -IB bench/memory.py
timeout 10m python3 -IB bench/paired.py > timings.jsonl
timeout 20m python3 -IB bench/paired.py --allocations > allocations.jsonl
```

The [memory example](memory.rt) and [independent client](memory.py)
check the range API over loopback including requests with identical
duplicate fields. This example depends only on Fang and the standard
library. It never opens a storage root.

## Stream handoff

The [consumer](workload.rt) sends a fresh synthetic HTTP/1.1 GET through
the public synchronous transport for each operation. Each stream has a
fixed length and one move-only source over identical shared immutable
bytes. The mutex arm reproduces the old handoff and takes that source
before the first write. The owned arm moves it into the producer. Both
run in the same current binary. This isolates the adapter handoff from
changes in the compiler and Fang revision. Payloads are 64 bytes or 1 MiB,
written in units of at most 16 KiB. Each exchange checks all header and
payload bytes in a reusable memory sink. There is no disk, Git, child
process or network in the timed handler.

The [driver](paired.py) pins itself and its children to the first allowed
CPU and records its number. It runs six alternating pairs after 16 untimed
warmup intervals per process. Each arm records 8,192 small or 128 large exchanges,
server process CPU per operation, checked exchanges per second, raw
latencies in nanoseconds, nearest-rank p99 and process peak RSS. Compare
the two modes within the same pair and size. The ordinary buffered
64-byte route supplies a separate control. Use the repository's ordinary
path check for a cross-revision comparison. Transport copies and byte
checks can dominate large payloads.

## Selector

The `selection` cells use one parsed GET per process. Size 0 has no
range headers. Size 1 has one open-ended range and one matching strong
validator. Both modes select from the same fields 32,768 times per
timed sample, varying the representation length and checking every
window. The legacy mode includes both `header_values` calls and the
standalone `fang_files::ranges::select` used by the earlier handler.
The core mode uses `Request::byte_range`. Each timed interval covers 64
checked selections so fast operations can be measured on coarse clocks.
The driver keeps all 512 raw batch durations, rejects nonpositive
durations and reports batch percentiles in the `batch_*` fields. CPU
and throughput use the number of individual selections. The allocation
probe still counts individual calls. Parsing and response rendering stay
outside the intervals.
The buffered control never requests selection. No unconditional
range scan is added to parsing or dispatch.

## Allocations

The separate diagnostic turns off inlining and uses the existing
[calibrated counters](../../../../benchmarks/sync/allocations.py).
It counts Rattle heap requests and requested bytes for 8 and 16 exchanges
per cell. Its selector intervals require zero allocations for the core
mode and either mode with absent fields. The legacy mode with fields
must allocate. Reallocation counts the entire new request. These observations
exclude the fixture buffers allocated before the measurement window
and cannot establish live memory or optimized allocation counts.
Require successful exit and a final complete record in each output.
