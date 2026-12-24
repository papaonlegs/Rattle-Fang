# JSON codec HTTP/1 profile

This is a dedicated hosted diagnostic for [#484](https://github.com/hvckfy/Rattle-Fang/issues/484). It neither changes the ordinary benchmark workload nor adds a runtime dependency. No result is claimed until the exact hosted run and raw artifacts have been reviewed.

## Scope and reproducibility

The [JSON codec workflow](../../.github/workflows/json-codec-profile.yml) runs only on its own files or an explicit dispatch. For a pull request it compares the exact current event base and head. For a manual run, use an unchanged candidate branch and the exact full ancestor commit:

```sh
gh workflow run json-codec-profile.yml --repo hvckfy/Rattle-Fang --ref <candidate-branch> -f reference=<full-base-sha>
```

Record the resulting run/attempt and actual candidate SHA. A stale base or head is not a merge gate. The source pair must have identical existing Go client and Python benchmark tooling. The workflow compiles the *identical* `default.rt` independent consumer against both commits in the same workspace and with the same pinned Rattle/Bazel and `o3 = True`. The two default images and the candidate-only `large.rt` image each have a native proof verdict. The actual analyzed verdict command must use checked logic and no axioms; a missing ledger alone is not proof evidence.

The shared Go generator is not changed. A diagnostic-only copy extends its existing connection lifecycle, validation and timing with a bounded POST body and expected response file. All anchors must match the checked-in source exactly, and the original generator tests and POST positive/incorrect-body controls run on the generated copy before measuring. The same client image serves every arm. Python's existing benchmark helpers supply readiness, process CPU counters, high-water memory and runner metadata. The valid printable and escaped request bytes are independently checked using Python's standard JSON decoder/encoder, not a new library or an oracle for malformed input policy.

## Matched default small JSON

The default fixture accepts actual JSON POST requests, reads and writes JSON, and returns validated JSON. `/record` uses the ordinary indexed request tree, reads one string field, writes it through the ordinary writer, and validates the finished response. `/string` decodes one ordinary JSON string and quotes the response. Both use the old 64 KiB HTTP and JSON defaults. No new API exists in this matched fixture.

- Encoded body lengths 512 B and 8 KiB; printable or quote/backslash/C0 escape-heavy content.
- 1, 16 and 64 sequential keep-alive clients; server uses 64 workers, queue 1,024, connection cap/batch 100, both arms identical.
- Warmup 512 requests; 16,384 measured requests per small 512 B sample and 4,096 per 8 KiB sample, divided evenly across clients. Six repetitions, alternating adjacent base/head order and reversing cell order on alternate repetitions. 288 measured samples if all complete.
- Each request includes initial or periodic connection establishment when needed, actual response-body receipt and exact byte comparison. Status, media type, length, close policy, count and expected connection count are checked. No redirects, retries or pipelining.

This supplements, not replaces, the regular [latency matrix](../../docs/benchmarks.md#latency-matrix) with `benchmark-regression`, which also covers default static JSON validation and plaintext dispatch. The ordinary matrix's static payload is not object construction/request binding. Inspect paired per-cell P99/RPS/CPU/RSS variations from both runs; repeat suspected material or consistent regressions on an exact pair.

## Candidate-only large JSON

The old default codec rejects these inputs. Never report these results as superiority over base. The dedicated large fixture uses an explicit 1 MiB encoded codec ceiling in both directions, HTTP/1 request/response caps of 1 MiB, eight workers and an aggregate buffered request reservation of 8 MiB. The timed clients are 1, 2, 4 and 8, so their declared bodies fit the configured request budget. The separate `check-body-budget.py --json` fixture tests overload/recovery; the timed profile does not induce deliberate overload.

At each concurrency, run the two record/string round-trip paths with compact printable and escape-heavy canonical 1 MiB documents, and a distinct array of 8,191 zero-valued elements (plus its root index node) padded to 1 MiB with JSON whitespace. The latter validates the full index and every integer, returning a small count rather than the original bytes. Do not compare it as equivalent work to the round-trip routes. This is a bounded first large profile, not a size sweep to 8 or 64 MiB. The independent index/depth bounds stay unchanged.

Warmup 32 requests, 512 measured per sample, six repetitions, reversed cell order on alternate repetitions. 120 candidate-only measured samples if all complete. The 8 MiB request body aggregate is not an allocation quota for indexes, decoded values, writer buffers or responses.

## Retained metrics and interpretation

Each sample starts a fresh process. RPS and nearest-rank P50/P95/P99 include the same client loop and exact response validation. Server CPU per request comes from procfs user+system ticks bracketing the measured client subprocess (including its startup/output); client CPU uses the generator's process CPU measured around its worker schedule. Peak RSS is process VmHWM, including warmup; report warmed HWM and growth separately. Server and client share the observed runner affinity, not separate pinned cores. CPU resolution, CPU and build metadata, SHA-256 source/fixture/client/server identity, connection and error/unattempted counts, raw client timings, build logs, and per-sample server logs are retained in `fang-json-codec-profile-<attempt>`.

Missing/zero-resolution CPU counters, unexpected byte/connection policy, failures, timeouts, missing requests or invalid accounting fail the sample; an incomplete run is not performance evidence. A valid comparison has all six exact paired changes per cell, not a single lucky run. The profile does not prove a global memory bound, specify HTTP/2 behavior, establish 64 MiB throughput, or attribute a latency change to a particular helper without additional evidence.

## Historical #484 candidate and quote-loop isolation

These are two different exact comparisons; do not combine their percentages or treat either as current-base approval.

- The original [candidate profile](https://github.com/hvckfy/Rattle-Fang/actions/runs/51576341672) compared base `efcdb409dd625e8351643fdde5b3cd250988e638` with `f42cd1f4203c5d4f419d6b30d6837521f7a6a7a7` on an AMD EPYC 9V74 runner. All 408 samples completed without request errors or unattempted requests (artifact [17764986676](https://github.com/hvckfy/Rattle-Fang/actions/runs/51576341672/artifacts/17764986676), SHA-256 `1d6f30c345f3a8f563f87f8fa9af8588351aa02878dab8fd3d933c89c5fd8f36`). In the 24 matched small cells RPS decreased in 19 and CPU per request increased in 18. At 8 KiB printable string/1 client the median paired RPS was 6.09% lower, CPU per request 8.08% higher and P99 8.41% higher, all six pairs adverse; printable record/1 client RPS was 5.81% lower. Escaped record/64 clients P99 was 22.56% higher in all six pairs. This is adverse historical evidence, not an accepted regression.
- The [isolated quote-loop diagnostic](https://github.com/hvckfy/Rattle-Fang/actions/runs/51582750188) compared that exact older candidate with its quote-only descendant `2adb04e8711fe6f6c290e78680774b3266d1c57b` (the additional commit only enables the dedicated diagnostic workflow, not a production change). All 408 samples and 3,010,560 measured requests completed with zero errors or unattempted requests (artifact [17768658114](https://github.com/hvckfy/Rattle-Fang/actions/runs/51582750188/artifacts/17768658114), SHA-256 `a06672a5ecd2f8928c9339770021c81f93ad879e76ccae9aee7257ea4b8d08ed`). Median paired RPS increased in 22 of 24 matched small cells. At 8 KiB printable string/1 client RPS increased 7.37%, CPU per request decreased 7.41% and P99 decreased 12.32%; printable record/1 client RPS increased 6.14% and CPU per request decreased 7.25%. Each of these throughput and CPU changes had the same sign in all six pairs. Escaped record/64 clients P99 remained uncertain: median paired change +1.06%, range −14.22% to +25.56%. The change retains a checked byte budget and the final quoted delimiter; the measured improvement supports retaining the optimized loop but does not establish a general model of latency causes.

The older original candidate and the quote-only isolation ran as separate hosted experiments. The optimized feature still needs the ordinary paired HTTP regression and full matched codec profile against the exact synchronized base. Do not claim original-base parity, a global zero-regression result, or larger HTTP/2 support.
