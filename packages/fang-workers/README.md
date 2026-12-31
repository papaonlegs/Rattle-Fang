# Fang workers

Use the experimental [application executor](src/executor.rt) to move owned
jobs onto a fixed group of threads. The standalone module depends only on
the Rattle standard library. The single-owner [FIFO](#admission) and
[running ledger](#separate-running-accounting) remain available for custom
coordinators. The [executor and HTTP completion job](https://github.com/hvckfy/Rattle-Fang/actions/runs/52776702394/job/163354934572)
passed at `138d5383fe201a5f723e470c9daa3877cbd1a5bf` with the native
queue tests and independent completion consumer. The [worker comparison](../../benchmarks/optional/workers.md)
separates short bursts from sustained saturation and recovery.

## Submit work

Add `bazel_dep(name = "fang_workers", version = "0.1.0")` and a
`local_path_override` pointing to this directory. Use
`@fang_workers//:fang_workers` in the application target. The
[consumer module](consumer/MODULE.bazel) shows the Rattle pin and includes
Fang solely for its HTTP example.

```rust
use fang_workers::{Executor, ExecutorConfig};
use std::time::Duration;

let owner = Executor::new(
    ExecutorConfig { workers: 4, max_queued: 16, max_cost: 262144 },
    |bytes: Vec<u8>, context| {
        if context.is_cancelled() { return; }
        println!("processed {} bytes", bytes.len());
    },
).unwrap();
let producer = owner.submitter();
let bytes = vec![0u8; 1024];
let cost = bytes.capacity() as u64;
match producer.try_submit(bytes, cost, Duration::from_secs(2)) {
    Ok(ticket) => drop(ticket),
    Err(error) => {
        let unscheduled = error.into_job();
        drop(unscheduled);
    }
}
let final_counts = owner.drain();
assert_eq!(final_counts.running, 0);
```

Zero duration or a deadline outside the clock range returns
`InvalidTimeout`. An observed full queue returns `Refused(Full)` before
trying the mutex. Otherwise admission tries the mutex once. A busy lock
returns `SubmissionError::Contended`. Only the locked owner can accept a
job, after rechecking closure, queue depth and combined cost. All errors
return the original job and cost. Send an overload response or shed work
on refusal. `try_submit` does no retries, so a lightly loaded queue can
still answer `Contended`. Use a [bounded wait](#wait-for-a-busy-lock) where
that must not become an overload response.

The shared full flag is published under the mutex when an insertion fills
the last waiting slot. A dequeue, removal by ticket cancellation or closure
clears the flag under that same mutex. A full observation can race with a
worker opening a slot immediately afterwards. This snapshot permits only
refusal. It cannot grant an extra job or refund a running charge.

The [Fang loopback consumer](consumer/main.rt) sends a final HTTP response
through one owned `CompletionSender` and waits up to 500 ms for a busy lock.
A cost refusal returns the sender for a 503. The job takes the sender before publication and checks disconnects.
An expired pending job uses its destructor for a single fallback attempt.
Publication can race with disconnect and does not guarantee delivery.
Listener workers, completion memory, HTTP connection backlog and application
threads each have their own limits. This example uses the cleartext completion
API. It leaves TLS workers and the password package's memory gate unchanged.

## Wait for a busy lock

A thread that is descheduled while it holds the admission lock can make
`try_submit` return `Contended` although the queue has room. `submit_within`
retries that case and no other:

```rust
use fang_workers::AdmissionError;

let timeout = Duration::from_secs(2);
let wait = Duration::from_millis(500);
let bytes = vec![0u8; 1024];
match producer.submit_within(bytes, 1024, timeout, wait, |_| false) {
    Ok(ticket) => drop(ticket),
    Err(AdmissionError::Refused(rejected)) => println!("overloaded: {:?}", rejected.reason),
    Err(error) => drop(error.into_job()),
}
```

* The job timeout starts with the call. Time spent waiting for the lock
  counts as queue time and leaves less for the handler. The wait ends after
  `wait` or with the job timeout, whichever comes first, and returns
  `TimedOut`. A zero `wait` makes one attempt.
* A full queue, an exhausted cost budget and a closed queue return `Refused`
  at once. Retrying them would hide overload.
* The last argument is the caller's check, for example whether the client of
  the job has gone. It gets the job and runs outside the lock after each busy
  attempt. `true` ends the wait with `Cancelled`. Keep the check short.
* Every error returns the job, which was never scheduled. A job that was
  accepted is never submitted again.
* The first eight retries yield the CPU. Later ones sleep from 50 µs up to
  1 ms. A sleep can end late, so `wait` is not an exact bound. Call this
  method only on a thread that may block, never on a readiness owner.

`admission()` on the executor or a submitter counts refusals by cause:
`full`, `cost_limit`, `closed`, `contended`, `cancelled` and
`invalid_timeout`. They add up to `refused` in the snapshot. `contended` is a
single busy attempt of `try_submit` or a whole wait that ended without the
lock. `busy_attempts` counts the attempts inside waits that found the lock
busy, also when the job was accepted later. `expired` counts accepted jobs
whose deadline passed in the queue. `skipped` includes them. Fields are read
one after another, so counts of concurrent calls can differ by those calls.

## Choose budgets

Choose 1–64 physical workers according to available CPUs and the concurrency
allowed by the database or other downstream service. Keep the queue between
1 and 1,024 jobs. Estimate queue wait with the observed work duration and
the number of workers, then leave time for execution and response delivery.
For example, four workers taking 50 ms each need roughly 200 ms to complete
16 queued tasks in four waves under uniform load. Include tasks already
running when budgeting a new arrival.

The executor's `max_cost` covers pending and running jobs **together**. Charge
retained capacity, including owned buffers, or use one consistent workload
unit. With four workers, sixteen waiting jobs and 16 KiB charges, admitting
all twenty requires 320 KiB. A smaller cap rejects earlier. Zero-cost jobs
still spend a count slot. Reserve memory separately for queue entries,
threads, stack, job allocations during execution and application-held tickets.
An inaccurate estimate cannot enforce a physical memory cap.

## Cancel and stop

* Cloned producers may submit concurrently. Each accepted job has a unique
  ticket. Dropping the ticket leaves it scheduled. `ticket.cancel()` signals
  cancellation and scans the bounded queue under its mutex. It returns an
  owned pending job if still present, releasing its charge. Otherwise a
  running handler keeps its charge until it returns. Ticket IDs never wrap.
* Workers recheck expiry and cancellation after dequeue. Expired and skipped
  jobs are dropped outside the lock. Expiry alone leaves pending jobs charged
  until dequeue. Use explicit cancellation to recover a queued job sooner.
  Running work cooperates through `JobContext::is_cancelled()` and
  `deadline()`. The handler owns child-process termination, I/O deadlines,
  cancellation of external resources and any response policy.
* `owner.drain()` closes admission and joins workers after eligible jobs run.
  `owner.shutdown()` and owner drop also request cancellation, so waiting
  jobs are skipped. A partial startup failure wakes and joins started workers.
  None of these interrupt arbitrary application code. Keep the owner on a
  coordinator thread to avoid a worker joining itself.
* `snapshot()` reports depth, running count, both costs, accepted, refused,
  skipped and finished totals, plus accumulated queue and handler nanoseconds.
  Queue time includes skipped jobs. Finished counts handler returns, including
  cooperative early returns. Running includes brief disposal of skipped jobs.
  Refusal counters are independent atomics and wrap modulo 2⁶⁴. Timing
  counters saturate. No payloads are exported. There is no fairness, crash recovery or
  end-to-end exactly-once delivery guarantee.

## Admission

Choose a maximum queued count from 1 to 1,024 and a caller-defined total queued cost from zero to the maximum unsigned 64-bit value. An invalid count is refused at construction. Each submission supplies the owned job and its cost. Acceptance appends the job at the back. A refusal returns the same job, original cost and reason: `Closed`, `Full`, or `CostLimit`, checked in that order. Neither a refused submission nor an empty removal changes queued count or cost. A refusal increments one saturating counter.

A cost can express bytes, weighted logical work units, or another application-defined quantity. Keep the same definition for every job admitted to one queue. Zero-cost jobs are allowed, including in a zero-budget queue, but still spend one count slot. An underestimated cost does not bound actual job memory or CPU. A queue budget is not an allocator or process-wide memory bound. Each instance has its own budget.

```rust
use fang_workers::{Queue, Refusal};

let mut queue = Queue::new(2, 10).unwrap();
assert!(queue.try_push(String::from("report"), 8).is_ok());

let refused = queue.try_push(String::from("summary"), 4).unwrap_err();
assert_eq!(refused.reason, Refusal::CostLimit);
// Decide locally whether to discard, report overload or submit elsewhere.
assert_eq!(refused.job.as_str(), "summary");

queue.close();
let item = queue.pop().unwrap();
assert_eq!(item.job.as_str(), "report");
assert_eq!(item.cost, 8);
assert!(queue.pop().is_none());
```

Construction reserves ring space for the configured count using the pinned standard library. The count and cost checks precede insertion. Available memory and allocator behavior remain assumptions; allocation exhaustion is not a recoverable queue refusal and this package does not promise a physical memory or wall-clock bound.

## Ownership and closing

The API takes exclusive mutable access to the queue. The queue does not acquire an application queue lock, start a thread or asynchronous task, schedule a wait, read a clock, invoke a job callback or run a job handler. The caller owns any synchronization and must not invoke application work while holding its queue lock. The standard library and allocator retain their own behavior.

A successful `pop()` transfers the oldest job and its exact original cost to the caller, releasing only the queued charge. Running work is not charged to this queue, even if a popped job has not yet finished. A coordinator can use the separate running budget below to retain the declared job charge; it still owns all physical worker limits. Releasing queued cost is not cancellation, completion or a promise to execute the job.

`close()` permanently refuses new jobs without discarding existing ones. Repeated closing does nothing. The caller may continue popping all accepted jobs in FIFO order. Dropping the queue drops its remaining owned values according to normal language ownership, including any caller-defined destructors; it does not dispatch job handlers. The package does not reclaim forgotten owners or force cancellation.

`Queue::snapshot()` contains the queued depth, declared queued cost, configured caps, closed state and saturating refusal count. No job content, names or payloads are exported. The queue snapshot remains independent of running work.

## Separate running accounting

`RunningBudget::new(max_jobs, max_cost)` chooses a separate cap of 1–1,024 running charges and a caller-defined cost budget. A zero-cost job still spends one running slot. `try_reserve(cost)` returns a `RunningPermit` or `Refusal::Closed`, `Full` or `CostLimit` in that order. The caller retains all job ownership on a standalone reservation refusal. No job is executed or allocated by this helper.

Use `Queue::try_start(&running)` when moving a queued job into running accounting. It first reserves the oldest job's original cost in the running ledger and only then pops it, releasing its queued charge. An empty queue returns `Ok(None)` without attempting a running admission. If the running ledger refuses, the queue, selected job and queued charge are unchanged; only the running refusal counter increases. The FIFO does not bypass a costly head job. Choose compatible queue and running cost units and consider whether a queued job can ever fit the running cap. An application can still use the original `pop()` explicitly to take ownership of an unstartable job. Closing the queue still allows accepted jobs to drain.

```rust
use fang_workers::{Queue, Refusal, RunningBudget};

let running = RunningBudget::new(1, 8).unwrap();
let mut queue = Queue::new(2, 10).unwrap();
assert!(queue.try_push(String::from("report"), 8).is_ok());
assert!(queue.try_push(String::from("summary"), 2).is_ok());

let (item, permit) = queue.try_start(&running).unwrap().unwrap();
assert_eq!(item.job.as_str(), "report");
assert_eq!(permit.cost(), item.cost);
assert_eq!(queue.snapshot().queued_cost, 2);
assert_eq!(running.snapshot().running_cost, 8);
assert!(matches!(queue.try_start(&running), Err(Refusal::Full)));

// The local work has ended. The owner returns this running charge.
permit.finish();
let (item, permit) = queue.try_start(&running).unwrap().unwrap();
assert_eq!(item.job.as_str(), "summary");
drop(permit);
assert!(queue.try_start(&running).unwrap().is_none());
assert_eq!(running.snapshot().running_jobs, 0);
```

A permit borrows its specific ledger and is neither copyable nor cloneable. Its drop, including ordinary scope exit, releases exactly one count slot and its declared cost from that ledger. `finish()` consumes it with the same effect. The local coordinator must keep the permit until the corresponding physical work actually terminates, not merely until a cancellation request, deadline or disconnected client is observed. Forgetting a permit retains its charge for the remaining lifetime of that ledger; no other permit can release it. Do not discard the ledger while physical work remains outstanding. The helper does not enforce a job lifecycle or cancellation protocol.

`RunningBudget` uses local scalar cells and is not `Sync`; it is intended for use on one coordinator thread, with multiple outstanding permits kept by that owner. It does not create threads or locks. If a separate worker runs a job, the coordinator must keep the charge until it learns that the worker has finished. The application owns that synchronization and any work identities. A running ledger's `close()` refuses new reservations but does not release active ones. `RunningSnapshot` reports running count and declared cost, caps, closed state and saturating refusal count. Neither ledger measures physical memory, time or execution; no job content is exported.

## Verification and next steps

The independent module uses the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`, Bazel 9.3.1 and only the standard library. The [package workflow](../../.github/workflows/fang-workers.yml) builds `//:fang_workers` and runs `//:queue_test` in this standalone root with proofs enabled and native fallback disabled. The [initial queue run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52443874943) predates the executor.

Production queue and running admission and removal reuse the [three scalar contracts](src/math.rt) for count room, checked cost reservation and checked cost release. They state the numeric decisions without requiring machine-width wraparound or unchecked arithmetic. The private bookkeeping relies on stored jobs and issued permits each contributing their declared cost. An inconsistent release is an internal invariant failure. The [tests](src/tests.rt) cover invalid count, zero and maximal cost, overflow refusal, ownership on refusal, FIFO, charge recovery, closing and drain, saturation, refusal without queue mutation, independent ledger release and forgotten permits. The package job does not establish a proof of either mutable accounting invariant or provide separate negative, equivalent and restored arithmetic controls.

The [executor fixtures](src/executor.rt) exercise partial startup failure,
contention, bounded waits with a held lock, refusal causes, aggregate cost, cancellation racing dispatch, disconnection,
timeouts and both stop modes. The additional scalar contracts cover worker
count, combined cost and nonwrapping job identity. The concurrency protocol
and application callbacks have no whole-trace proof. The separate consumer
target is `//:completion` in the `consumer` workspace. It sends requests
from one and then four clients while another thread keeps taking the queue
lock, and expects no refusal and one completion per request.

The [benchmark](bench/main.rt) compares the executor with a count-only FIFO
using the [Fang-Atuin admission and wakeup pattern](https://github.com/hvckfy/Fang-Atuin/blob/ca23ff34422712debc7572da6b75ee57f863b2ef/cmd/main.rt#L253-L263).
On an approved Linux runner, build `//:executor_bench` in this module and
pass its executable to [bench/compare.py](bench/compare.py). Each of 1, 4 or
16 concurrent producers makes 256 offers to eight workers with 32 waiting
slots. Steady clients wait for each completion. Saturated clients offer
without waiting. Each handler sleeps for one millisecond. The CSV records
completed jobs per second including drain, p99 submission-to-handler wait,
whole-process CPU milliseconds, peak RSS in KiB, queue refusals and lock retries. All arms retry only
a busy admission lock, retaining the original timestamp. The `waiting` arm
retries inside `submit_within` instead of the harness. The fixture checks
that a full queue is the only cause of its refusals. No recorded result
covers this arm. Restrict the process to two CPUs with `taskset` to include
descheduled lock holders. This comparison
models the local queue mechanism without Atuin's HTTP, SQL or password work.
See [the paired worker measurements](../../benchmarks/optional/workers.md) for admission, queue waits and refusals.

Use the [interval driver](bench/intervals.py) for sustained overload. It
adds paced offers, a separate drain and a lower-rate recovery interval on
the same executor. Treat a full queue as backpressure even if a local retry
loop could raise the apparent completion count. Pass `--waiting` to add the
`waiting` arm. Before adopting this
executor, compare tail wait and CPU on the actual service's job mix,
deadlines and concurrency. The synthetic one-millisecond jobs do not model
a database, a password hash or application-level cancellation costs.
