# Optional package checks

## Integration profiles

Use the [integration workflow](../workflows/next-packages.yml) for the
newer package changes. Select the checkout and keep the default profiles
for all 16 checks. A smaller JSON array such as `["core","mcp"]` selects
individual checks. Each invocation also compares the root API with the
merge base and runs documentation checks. This candidate inventory does
not replace the trusted PR review. [The runner](next.sh) lists the targets.

| Profile | Coverage |
| --- | --- |
| core | Native protocol, loopback exchange and [Atuin 18.29.0 status on deferred HTTP responses](../../tests/completion-atuin/README.md) |
| https | System OpenSSL, native tests and independent TLS connections |
| git | Review, edits and reference operations on local repositories with both process revisions |
| config | Flat and structured settings, including a Python TOML oracle |
| discovery | Weighted distribution, health changes and selection cost |
| auth | Credential parsing and application role checks |
| mcp | Default and tools-only catalogs, typed arguments, revocation and independent clients |
| mysql | SQL plans with MySQL and MariaDB, including parameterized controls |
| files | Linux descriptor ownership, staging, uploads and ranges on synchronous and readiness routes |
| jobs | SQLite leases, eligible worker selection and restart recovery |
| resilience | Circuit policy and loopback recovery, transfer limits through cancellation and child cleanup |
| workers | Bounded queue and completion consumer |
| secrets | Buffers, private files and import ledger |
| postgres | Transaction driver, protocol peer and PostgreSQL sessions |
| process-stream | Synchronous and demand-driven child output on HTTP and HTTPS |
| git-http | Git Smart HTTP and HTTPS with real clients, concurrent pushes, ZIP, shutdown and process tracing |

Use the separate [measurement workflow](../../benchmarks/optional/README.md)
for the paired profiles, including SQLite leases and resilience policies.

## Original package suite

Open [Fang optional crypto provider](https://github.com/hvckfy/Rattle-Fang/actions/workflows/fang-crypto.yml),
choose **Run workflow**, select the revision and check **Include all 15 optional
package checks** before confirming. The [caller](../workflows/fang-crypto.yml)
leaves this option off by default. Pushes and pull requests never select it.
The local [reusable workflow](../workflows/fang-package-suite.yml) follows
the same commit as the caller. The two existing HMAC provider jobs still run.

The suite reports 18 independent matrix jobs for 15 changes. Up to six run
concurrently. A failed job leaves the remaining jobs eligible to run.
Each job records the issue, check, status and commit in the run summary.
Use **Re-run failed jobs** to retry only failures at the same revision.

| Script | Checks |
| --- | --- |
| [services.sh](services.sh) | #387 OTLP collector, #388 endpoint TTL, #391 SQLite query plans, #734 durable job recovery |
| [database.sh](database.sh) | #464 codec, JSON and UUIDv4, PostgreSQL, MySQL and MariaDB, SQLite in four jobs. #668 PostgreSQL transaction and peer cases |
| [libraries.sh](libraries.sh) | #465 configuration, #669 workers and HTTP completion, #670 secret buffers and files, #692 SHA-256, #733 transfers, #735 AES-GCM |
| [git.sh](git.sh) | #730 Git reads with both process pins, #731 child streams and #732 Git Smart HTTP over HTTP and HTTPS |

Run on hosted Ubuntu runners with the pinned compiler. The suite restores
the standard library proof cache and disables Bazel test result reuse.
Disposable database services and test servers listen on loopback.
No deployment credentials, external database, benchmarks or publication
steps are required. The suite covers the selected revision. Existing
release, negative-control and pull-request gates keep their own schedules.
