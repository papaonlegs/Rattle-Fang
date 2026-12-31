# Reproduce optional-package measurements

## Find a comparison

Follow the report links for measurements, reproduction steps and limits.
The [run ledger](runs.csv) records source revisions, Git trees and Rattle
pins. Numeric run IDs identify hosted runs. Keep those results separate
from the Debian 13 VM measurements. Some reports use standalone drivers
outside the [workflow profiles](#workflow-profiles).

| Workload | Results and scope |
| --- | --- |
| HTTP/1 | [Component costs](#http-components) cover parsed headers, multipart data, ranges and handoffs. [Transport comparisons](#http1-transport) separate fresh connections from persistent ones. |
| JSON | [Fresh pages](../json-page/BORROWED.md) measure encoding across three trials. [Prepared strings](../json-page/QUOTED.md) separate preparation and reuse. |
| PostgreSQL | [Transaction commands and lease helpers](postgres.md) use the same SQL and a single active client. |
| SQLite | [Job coordination](jobs.md) measures lease contention with up to 16 workers. |
| Git | [Repository operations and Smart HTTP](#reviewed-git-operations) use different controls for adapter cost and server scheduling. |
| Files | [Local storage](files.md) uses a warm page cache. [HTTP and HTTPS downloads](../../packages/fang-files/ready/consumer/README.md#debian-comparison) use sparse files and concurrent probes, with two pairs per case. |
| MCP | [Tool catalogs](../../packages/fang-mcp/README.md#cost-of-the-tool-catalog) compare listings and calls with 8 and 55 tools. The synthetic callback excludes application work. |
| Workers | [Sustained overload and recovery](workers.md#sustained-saturation-and-recovery) separate lock retries, capacity refusals and drain. The [short burst](workers.md) uses different timing and CPU accounting. |
| UUIDv7 | [Batch generation](../../packages/fang-uuid-random/README.md#cost-of-the-entropy-buffer) uses supplied timestamps. The Atuin reference covers only the generation kernel. |
| Secrets | [Copy and cleanse costs](secrets.md) use synthetic buffers. [Docker and systemd results](../../packages/fang-secrets/README.md#deployment-results-on-debian-13) check file policy separately. |
| SQL | [MySQL and MariaDB](mysql.md) use a standalone fixture with `--bench`. The driver times rendering separately from executing a previously rendered plan. |
| Discovery | [Weighted selection](discovery.md) times the standalone selector with all endpoints ready. It excludes health updates and network I/O. |

## Workflow profiles

Use [Optional package measurements](../../.github/workflows/package-measurements.yml)
on a disposable GitHub-hosted Ubuntu 24.04 runner. Supply a JSON array
of distinct names from the table below, such as `["workers","secrets"]`. Each job has
a two-hour deadline. It records the checkout, compiler and VM in
`inputs.txt`. A successful profile produces one artifact named
`measurements-<profile>-<run>-<attempt>` with a 30-day lifetime.
Check the job result and completion record before using any samples.
Failed and interrupted runs can contain partial observations.

| Profile | Workload | Scope |
| --- | --- | --- |
| [postgres](postgres.md) | Explicit transaction commands and managed transactions | Single active client, identical SQL, 1 or 100 connection leases |
| [postgres-variants](postgres.md#opt-in-variants) | Managed transactions with prepared inserts, or with BEGIN and the first read in one exchange | Request this profile explicitly. Each opt-in alone against the same baseline, with a control of two equal arms |
| [workers](workers.md) | Local FIFO and executor | Equivalent synthetic offers with one millisecond of work, fixed 8 workers and 32 queue slots |
| [jobs](jobs.md) | SQLite leases on fresh databases | Homogeneous and mixed queues with 1, 4 and 16 workers |
| [secrets](secrets.md) | Local array and owned storage | Synthetic 96-byte buffers, a separate calibrated Rattle allocation observation |
| [allocations](../json-page/ALLOCATIONS.md) | Calibrated Rattle heap observations | Five JSON page modes with borrowed and copied controls |
| [quoted](../json-page/QUOTED.md) | Repeated and one-off canonical strings | Separate initial preparation from reuse |
| [json-strings](../json-strings/README.md) | Unread and borrowed JSON strings | Request this profile explicitly. Two Fang revisions on one runner, pages of 1, 10 and 100 records |
| [json-string-allocations](../json-strings/README.md) | Calibrated Rattle heap requests of the same reads | Request this profile explicitly. One candidate build without inlining |
| [json](json.md) | Nested writer, bounded buffer and fixed-layout writer | Output-only, independent canonical byte oracle |
| [git](git.md) | Git reads, edits and merges | Matched repositories, two object formats, cold consumer processes |
| [git-cost](git-debian.md) | Package revisions and [repository reuse](git-warm.md) | Request this profile explicitly. Runs the repository suite on both process pins, then measures a frozen consumer and three long-lived read paths. |
| [git-http](git-http.md) | ZIP, throttled ZIP and Git RPC | Loopback with direct and CGI paths, no production data |
| [files](files.md) | Memory and disk-backed staging and reads | Same native shim, warmed page cache, 100 MiB and 5 GiB |
| [resilience](resilience.md) | Policy wrapper and direct call | Healthy case with an atomic increment, one thread |
| [transport](../../packages/fang-https-openssl/bench/README.md) | HTTP and HTTPS readiness, streams and deferred work | Same runner for base and candidate, separate fixtures |

See the [ordinary request path budget](ordinary.md) for the effect of compiling
the new streaming paths into the benchmark server.

The [pair driver](pairs.py) alternates order over six repeats for PostgreSQL,
workers and secrets. For workers, both producers retry a busy admission lock
without resetting the original offer time. The driver reports retries
separately from queue refusals. Steady clients have one outstanding job each.
Saturated clients do not wait for completion. Compare completed work and
refused work together. CPU per operation includes process setup and shutdown.
A high rejection rate changes the mix of work.

For secrets, each timed child processes one million synthetic inputs.
The [counted binary](../../packages/fang-secrets/bench/counted.rt) shares
the storage loop with the timing binary. It disables inlining and uses
the [existing debugger counters](../sync/allocations.py) on Linux x86-64.
The driver first checks the three allocator entry points on known requests.
It then counts requested bytes and calls between markers over 8 and 16
iterations. Only Rattle heap requests are observable. The timed child runs
without the debugger. No production secret is loaded.

Each profile specifies its own comparison. Shared hosted hardware introduces
noise. These observations cannot establish application parity, production
latency or a general advantage across workloads.

## HTTP components

The Debian measurements cover [header lookup and Basic extraction](http-components.md#headers-and-basic-authentication),
[incremental multipart](http-components.md#incremental-multipart),
[stream ownership and byte ranges](http-components.md#move-only-producers-and-byte-ranges)
and [shared permits](http-components.md#shared-permits). The allocation
counters observe Rattle heap requests in separate diagnostic builds.
The [download samples](file-transfers.jsonl) and [MCP samples](mcp-tools.jsonl)
include application-facing loopback requests.

## Reviewed Git operations

The [Debian comparison](git-review.md) covers tag snapshots, recursive
listings, successful edits and stale preconditions in both object formats.
See [repository reuse](git-warm.md) for the cost of opening on every read.
The [RattleForge comparison](git-http.md) uses cleartext loopback.
[Git Smart HTTP measurements](git-ready.md) compare two Fang servers
alongside short requests and heartbeats. Their HTTPS session limits differ.

## HTTP/1 transport

[Mixed HTTP/1.1 measurements](mixed-http.md) pair admission, typed downloads
and delayed completion with concurrent short requests on TCP and TLS.
The [short TCP control](mixed-http.md#follow-up-on-short-requests) opens
fresh connections. The [persistent comparison](mixed-http.md#persistent-connections)
uses a separate client and reports confidence intervals across trials.

See [paired HTTP and HTTPS measurements](transport.md) for ordinary requests, deferred completion, fixed lengths and binary streams. The [driver](../../.github/package-suite/transport-measure.sh) builds a separate baseline and candidate.
