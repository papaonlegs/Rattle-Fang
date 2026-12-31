# Inbound permit comparison

Run from `packages/fang-resilience/example` on an isolated Linux x86-64 runner with the project's pinned toolchain and GDB. Set `REVISION` to the exact checkout SHA. Keep the two JSONL files with the machine description, CPU quota, kernel, Rattle commit and Bazel version. Repeat on the same host and revision with fresh output files to check stability.

```sh
bazel build --override_module=rattle="$RATTLE_WORKSPACE" //:permit_bench //:sync_allocations
python3 -I measure.py timing bazel-bin/permit_bench --revision "$REVISION" > timing.jsonl
python3 -I measure.py allocations bazel-bin/sync_allocations --revision "$REVISION" > allocations.jsonl
```

A complete run exits successfully with a final `complete` record in each file. Preserve failed attempts separately. The [driver](measure.py) compares the public pool with [benchmark-only controls](guards.rt) matching the private borrowed MCP counter, owned file counter and owned Git counter at ad0d2d16. These model the guard paths without transport, subprocesses, router or application work. In particular Git temporarily increments then rolls back on refusal. All arms use the same dispatch and timing code.

Each timing round runs all four arms in fresh processes. Eight rounds rotate order and alternate case traversal. Each case warms 256 offers per thread and records 65,536 offers across 1, 4 or 16 threads on one gate. In the admitted case each worker has at most one charge and capacity equals worker count. In the refused case a separate owner holds the only slot throughout. Every outcome, final occupancy and subsequent reuse must match expectations. Keeping outcomes separate avoids averaging a changing admission ratio into latency. Threads contend on the shared count in the admitted case. Full CAS-based gates mostly read.

- `ops_per_s` is offers per second from the simultaneous start signal through all worker joins. The per-offer timer covers an acquisition attempt and immediate drop on success. `p99_ns` uses nearest rank within a run. Raw `latencies_ns` are grouped by worker.
- `cpu_ns_per_op` is the Linux process clock across all threads from release by the driver to the completion message, including synchronization. Sample printing, setup and warmup are excluded. Timer and synchronization costs remain. `median` aggregates per-run metrics. `paired_percent` is the median of 100 × (shared / baseline − 1) across matching rounds. Increased throughput and decreased CPU or p99 are favorable.
- The [separate allocation probe](../../../benchmarks/sync/allocations.py) uses a calibrated non-inlined binary and 8 and 16 single-threaded offers per outcome. It counts requested Rattle heap calls and bytes inside the guard loop only. `requests` holds alternating counts and requested bytes for allocate, zeroed allocate and reallocate. Gate construction, setup and thread overhead are outside the markers. These are neither RSS estimates nor concurrent allocation measurements.

These measurements serve both [the placement decision](../ADMISSION.md) and [the incoming permit](../README.md). They cannot establish HTTP throughput, fairness or cancellation latency. Avoid comparing runs on different CPU quotas or treating single-digit deltas as meaningful without repetition.
