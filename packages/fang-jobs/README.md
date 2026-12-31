# Durable jobs with leased attempts

## Unreleased changes

[Issue #745](https://github.com/hvckfy/Rattle-Fang/issues/745) adds guarded leasing by ID for an application-selected job. The existing FIFO operation remains available.

[Issue #734](https://github.com/hvckfy/Rattle-Fang/issues/734) adds the experimental `fang_jobs` types and optional `fang_jobs_sqlite` coordinator. The source includes a [report worker](examples/reports/reports.rt) and failure fixtures. The [hosted SQLite measurements](../../benchmarks/optional/jobs.md) compare FIFO and application-selected leases under contention. They exclude worker execution and RattleForge policy.

Use one coordinator with a trusted local SQLite file. Remote workers communicate with the consuming application. It authenticates workers, binds their stable positive integer IDs, authorizes operations and supplies a bounded transport. A worker can depend on the [types alone](MODULE.bazel). The queue has no dependency on HTTP, Fang core or the [local executor](../fang-workers/README.md). Neither package launches jobs or manages remote processes.

## Set up the coordinator

Use the [independent reports module](examples/reports/MODULE.bazel) for local overrides, the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and the foreign-image toolchain. Copy the dependency declarations, adapting paths to your checkout, and the [binary settings](examples/reports/BUILD.bazel). Use the same [nightly selection](examples/reports/.bazelrc). The foreign assumptions cover the ten existing [SQLite imports](../fang-sqlite/README.md#provenance-and-guarantee-boundary). The engine, filesystem, locks and coordinator clock remain trusted.

Open the file with a finite busy timeout. On every startup, call `install` and commit before serving requests. All connections to that database share the saved policy. A different configuration returns `Error::ConfigMismatch`. Reserve the `fang_jobs` and `fang_jobs_policy` tables and index names for the adapter. Keep application records in separate tables in this database.

```rattle
use fang_jobs::Config;
use fang_jobs_sqlite::{enqueue, install};
use fang_sqlite::Connection;

let mut db = Connection::file("/trusted/reports.db", 100)?;
let mut tx = db.transaction()?;
install(&mut tx, Config { capacity: 128, lease_seconds: 90, max_attempts: 3 })?;
let id = enqueue(&mut tx, b"one\ntwo\n")?;
tx.commit()?;
```

Every operation takes an existing `&mut fang_sqlite::Transaction`. Its `BEGIN IMMEDIATE` serializes writers, including competing claims, capacity checks and cancellations. Use short transactions. On any failure propagate the error and drop the guard to roll back. Never publish IDs, leases, results or acknowledgements before a successful commit. Rolled-back IDs and attempts can be reused. For an ambiguous response after commit, look up the status using the application’s durable request key before resubmitting. A repeated enqueue creates a distinct job.

## Lifecycle

```text
enqueue -> queued --claim--> leased --complete(Succeeded)--> succeeded
             ^                 |  |
             |     renew ------+  +--complete(Failed)------> failed
             |                 |                              |
             +--- expiry ------+--expiry at attempt limit---->|
             +--------------------retry with budget-----------+

queued or leased --cancel--> cancelled
succeeded, failed or cancelled --forget--> removed
```

- Claim selects the smallest queued ID, increments the attempt number and assigns the authenticated worker. A retry retains the original ID and place in this order. A leased job never blocks selection of another queued job. `Ok(None)` means no ready job at selection time.
- Ownership requires the committed tuple of database, job ID, attempt number and worker ID, a leased state and a live deadline. The coordinator uses SQLite `unixepoch()` in whole seconds. A lease is invalid at its deadline, even before a sweep. Renewal resets the deadline from the current second. Renew early to account for rounding, network and lock waits. Wall-clock jumps can shorten or extend outstanding leases. Operate with a reliable nondecreasing clock and isolate restored backups from earlier workers.
- Startup, FIFO claim, status and explicit `recover` reconcile expired leases in the caller's transaction. Worker loss spends one attempt. On expiry the job returns to the queue immediately if another attempt is available, otherwise it fails. No background timer runs. Call `recover` periodically if an idle queue needs prompt reconciliation.
- Explicit failure stays failed until an authorized application calls `retry(tx, id, observed_attempt)` with attempts remaining. The application chooses backoff. A stale retry cannot retry a newer failure. Success and cancellation are final. A cancellation that commits after a claim revokes that lease. The worker may still be running.
- `Error::Conflict` covers missing rows, stale workers or attempts, duplicate completion, exhausted retry and illegal transitions. Invalid arguments return `Invalid`. Unexpected row shapes return `InvalidData`. `Storage` wraps redacted driver errors. Bound retries on lock contention and account for possible commit ambiguity separately.

### Oldest eligible job

Keep permissions, trusted labels and capacity in the application. In the [selection example](examples/reports/eligibility.rt), the application writes a targets row alongside each enqueue. Index `targets(platform,job_id)` so the engine can seek to the label and consider IDs in order, looking up queue rows by primary key. Include any project or scope equality keys before the ordering key. Remove metadata with `forget`. Ineligible or already leased rows can still require index visits. Only one candidate reaches the caller.

```sql
SELECT q.id,q.attempt FROM targets t JOIN fang_jobs q ON q.id=t.job_id
WHERE t.platform=? AND q.state='queued' ORDER BY t.job_id LIMIT 1
```

[The consumer](examples/reports/platforms.rt) authenticates workers outside the example and uses a unique worker slot as a capacity limit. Use a single transaction for the whole decision.

```rattle
let mut tx = db.transaction()?;
// take calls recover, binds the platform to the query above and passes the
// observed pair to claim_by_id(&mut tx, worker, id, observed_attempt).
let lease = eligibility::take(&mut tx, worker, "linux")?;
if let Some(selected) = &lease {
    tx.execute("INSERT INTO slots(worker,job,attempt) VALUES(?,?,?)",
        &[Integer(worker), Integer(selected.attempt.job_id), Integer(selected.attempt.number)])?;
}
tx.commit()?;
Ok(lease)
```

Recover once **before** selecting. Unlike FIFO, `claim_by_id` only examines the specified job. The observed count starts at zero. A missing row, wrong count, cancellation, lease or terminal state returns `Ok(None)`. Commit recovery alone on an empty or stale selection, then repeat selection on a later request. Never fall back to a possibly ineligible FIFO head. If the slot insert fails, propagating the error drops the transaction and rolls back both changes. Release reservations on completion or cancellation and reconcile them with live attempts after recovery in the same transaction. The example stops after demonstrating reservation and rollback.

### Execution and side effects

This is bounded redelivery. A worker may crash before starting or after performing a side effect. A replacement can overlap it. Even with retries, every attempt can expire before work finishes. **Callers must make side effects idempotent.** Use a stable application key across attempts, for example a unique report ID. For external systems, use their idempotency support or a transactional outbox with deduplication. Never use an attempt number alone as the effect key.

The [report example](examples/reports/reports.rt) claims and commits, renews and commits, counts lines outside the transaction, then writes the report and completes the lease together. A stale result cannot reach the reports table. The example uses scoped threads and two connections to model competing requests without a network or enrollment protocol.

## Capacity

| Limit | Range |
| --- | --- |
| Retained jobs per database | 1–1,024 |
| Payload per job | 0–16,384 opaque bytes |
| Lease duration | 1–86,400 whole seconds |
| Attempts including the initial claim | 1–64 |

All states count against capacity. `enqueue` returns `Full` without eviction. Archive results and call `forget` on terminal jobs to free slots. Removing a failed job also gives up its remaining retries. Committed IDs are never recycled within the database. Integer exhaustion returns a storage error. SQLite pages, journals, application metadata, physical execution, CPU time and external storage require separate limits. Follow the [driver's ownership and limits](../fang-sqlite/README.md#ownership-and-limits).

## Hosted Linux fixtures

Each directory is a standalone Bazel root. Use the pinned Rattle checkout with `--override_module=rattle=$RATTLE_WORKSPACE` on approved hosted Linux runners.

| Root | Target | Coverage |
| --- | --- | --- |
| This directory | `//:jobs_test` | Model and policy bounds without storage |
| [sqlite](sqlite/BUILD.bazel) | `//:queue_test` | Admission, retention, FIFO, expiry, retry exhaustion, stale attempts, metadata rollback |
| [examples/reports](examples/reports/BUILD.bazel) | `//:reports` | Fresh file path argument, competing FIFO and Linux-only claims, slot rollback, cancellation, worker loss, restart and duplicate delivery |
| [examples/reports](examples/reports/BUILD.bazel) | `//:queue_benchmark` | Fresh path, worker count, strategy and queue shape |

The [benchmark](examples/reports/benchmark.rt) preloads 1,024 jobs of 64 bytes on a fresh local file. Run separately with 1, 4 and 16 workers. Each connection uses zero busy timeout, retries a busy start, operation or commit with a 250 µs delay and stops on prolonged contention. The timed phase includes one committed claim and one committed renewal per job. It reports claims per second over that mix, nearest-rank p99 in nanoseconds for each operation including retries, and busy retries by phase. See the [hosted results](../../benchmarks/optional/jobs.md). Recovery times file reopen, install, reconciliation and commit for 1,024 forced expirations.

Run the [paired Linux harness](examples/reports/paired.py) after building the binary in the reports module. Use a disposable file-backed directory on the same filesystem for all runs. Record the host, storage, Bazel flags and inputs alongside the JSON lines.

```sh
cd packages/fang-jobs/examples/reports
bazel build --override_module="rattle=$RATTLE_WORKSPACE" //:queue_benchmark
python3 paired.py --revision "$(git rev-parse HEAD)" --pairs 3
```

The optional third and fourth binary arguments default to `fifo homogeneous`. Both strategies preload identical payloads and an application index. Homogeneous requests all target Windows. Mixed fixtures alternate Windows and Linux jobs, with balanced synthetic requests on every connection. FIFO ignores labels, so its mixed result measures the cost of the unfiltered operation, without any guarantee of correct placement. The eligible path includes recovery and the indexed application query. Neither path reserves an application slot or performs worker execution.

The manual harness alternates pair order, allows 1–5 pairs per configuration and bounds each process with GNU timeout. It prints raw samples, errors and the median and range of within-pair differences separately for each configuration. One pair is useful only for smoke testing. GNU time measures whole-process CPU per job and peak RSS, including setup and recovery, at its reporting precision. These metrics are null when unavailable. The measurements concern a SQLite coordinator only. Compare a local executor separately. Keep noisy results and report all errors.

For the pending [RattleForge comparison](https://github.com/hvckfy/RattleForge/issues/18), hold the host, filesystem, compiler, worker counts, payload size and renewal ratio fixed. Record both revisions, contention policy and application-specific work. The fixture measures this adapter only. No throughput or equivalence claim follows from it.
