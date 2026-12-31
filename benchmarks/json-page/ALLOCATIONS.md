# JSON page allocation diagnostic

This separate [#672](https://github.com/hvckfy/Rattle-Fang/issues/672) experiment
counts Rattle allocator requests between two markers with the existing
[sync GDB counters](../sync/allocations.py). It requires an ordinary GitHub
Ubuntu 24.04 x86-64 runner with GDB and its Python support, Python 3.12,
Bazel 9.3.1 and setup-rattle sources at
`3237c1496bb7566637d2bacf51c67d8c984d4e56`.

## Reproduce

Use the same reviewed checkout and pinned toolchain as the timing run.
In the JSON page workspace build the **diagnostic** target.

```sh
set -eu
cd benchmarks/json-page
python3 -I -B test_allocations.py
bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
  --sandbox_default_allow_network=false //:sync_allocations
sha256sum bazel-bin/sync_allocations
timeout --kill-after=15s 30m python3 -I -B allocations.py > "$RUNNER_TEMP/allocations.jsonl"
```

The counter script expects exactly `sync_allocations::snapshot`. The two
benchmark workspaces have independent Bazel outputs. The JSON target uses
`fuel = 0` and the proof settings of the sync diagnostic. A Bazel action
copies the timing source, renames its entry point to `timing_main` and
appends [counted.rt](counted.rt). The ordinary `json_page_profile` build
still takes only `main.rt` and has no marker or debugger dependency.
Keep the allocation JSONL separate from optimized timing observations.

The driver takes no arguments. It allows up to 180 seconds per debugger
process and 25 minutes for the whole plan. The format test uses synthetic
debugger output only. Preserve the runner, toolchain, build and proof
identity, raw artifact, GDB version and process exit status.

## What the counters cover

Each fresh process builds the fixture, a complete `nested` page and a
retained copy before the first marker. Writers run once beforehand to
check their output. Inside the markers one operation creates a fresh
page, checks all bytes against `nested` and drops the result. The driver
checks the full reference page after the markers against the independent
Python byte oracle. The marker count must equal two.

The five cells cover an empty page and plain and escaped pages with one
and 100 records. Each cell has the five writer arms and two controls,
for 35 single-operation windows. The borrowed control must report zero
calls. The copy control must perform exactly one ordinary allocation of the
encoded byte length. It copies into a fresh vector, checks it and drops it
inside the window. Controls and writers use fixed-width arguments.

Before and after the matrix a calibration process must report all six
values in the exact order used by the shared script.

| Rattle entry point | x86-64 size register | Calls | Requested bytes |
| --- | --- | ---: | ---: |
| `allocate` | `rdi` | 1 | 257 |
| `allocate_zeroed` | `rdi` | 1 | 4096 |
| `reallocate` | `rdx` | 1 | 513 |

## Evidence and limits

The [hosted observations](../optional/json.md#rattle-allocation-requests)
include both calibrations and the complete matrix.

Require one `allocation_manifest`, both `allocation_calibration` rows, 35
distinct `allocation_raw` rows, a final `allocation_complete`, unchanged
measurement inputs and successful exit. Failed controls, missing counters,
a debugger error or incomplete runs leave the metric unavailable. Retain
partial records for diagnostics only.

Each raw row contains the original six `requests` values in the table's
order, the sum of call counts, the sum of requested sizes, argument codes,
encoded length and SHA-256. A reallocation contributes its requested new
size. These counters do not observe frees, net growth, peak live bytes,
allocator metadata or physical memory. The explicit drops bound ownership
inside the window. A single diagnostic operation cannot establish sampling
variation or exact allocation behavior of the optimized binary. Never use
debugger wall time for throughput or latency.
