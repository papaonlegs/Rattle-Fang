# Paired Git transfers on Linux

This manual [#744](https://github.com/hvckfy/Rattle-Fang/issues/744) harness builds
one optimized Rattle executable for both implementations. Each sample starts
a fresh process on `127.0.0.1:0`. Use a clean GitHub-hosted Ubuntu 24.04 x86-64
runner, Python 3.12, Git, Bazelisk with Bazel 9.3.1, the system OpenSSL CLI
and development headers from the suite's
[pinned installer](../../fang-tls-openssl/ci/install-openssl.sh).
On a Linux host without those development headers, pass `--provider isolated`
to link the pinned source provider into the shared executable. The default
is `system`. Keep runs with different providers separate. The configuration
records the selected backend and the host OpenSSL CLI version separately.
All measured transfers use plain HTTP over loopback.
Use the same setup-rattle sources and standard
library proof cache as the optional package suite. Set `RATTLE_WORKSPACE`
to the pinned checkout's `rattle` module directory and `RATTLE_COMMIT` to
`3237c1496bb7566637d2bacf51c67d8c984d4e56`. Initialize the
`packages/rattle-process` submodule at
`1d1ea2f641ecc63ecd9c342c7a3858265c6695aa` or pass its checkout via
`--process /absolute/path`.

From the Fang checkout, provision the source separately. Skip the fetch if
an existing local checkout already contains that commit. The controller reads
committed files using `git archive` and never writes to RattleForge.

```sh
set -eu
forge="$RUNNER_TEMP/forge"
git init -q "$forge"
git -C "$forge" fetch --no-tags --depth=1 https://github.com/hvckfy/RattleForge.git \
  4619a1422b8c93291a7da035fead59bb277fcddf
timeout --kill-after=15s 40m python3 -IB packages/fang-git-http/bench/paired.py \
  "$forge" --pairs 4 > "$RUNNER_TEMP/transport.jsonl"
```

Preserve the complete JSON Lines file and build log, including failed runs.
Run the [Git read comparison](../../rattle-git/README.md#collect-paired-measurements)
separately. Avoid parallel benchmarks on the same VM.

## What changes between samples

The temporary Bazel workspace uses the unmodified
[forge_git and forge_git_http](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf)
sources, their BUILD files and the current Fang checkout. A shared
[test directory](access.rt) implements the small read-only `forge_access`
interface. Both paths use the reference Basic decoder, one public test
vector and an in-memory mapping from `owner/demo.git` to `1.git`. Real
accounts, databases, credentials and writes are outside this fixture.
The default system OpenSSL backend supplies the decoder's buffer cleansing
routine. Pass `--provider isolated` for the pinned private build used in
the [Debian comparison](../../../benchmarks/optional/git-http.md).
There is no TLS on the loopback connection.

Each run generates one bare SHA-1 repository with a deterministic 12 MiB blob
and fixed commit identity and time. The server has four workers, an eight-item
queue, one transfer slot, 8 MiB control messages, 32 MiB push and download
limits, and 60 second timeouts. Runs alternate Forge-first and Fang-first.
Choose 2, 4, 6 or 8 pairs per case. Repository contents stay fixed and the
OS page cache remains warm across samples.

| Case | Reference | Candidate | Validation |
| --- | --- | --- | --- |
| `zip` and `zip-paced` | `Transfers::archive` | `ProcessStream` with the same visibility check, Git arguments, admission and disposition | SHA-256 against a direct Git ZIP, matching byte count |
| `clone-direct` | `Transfers::mount` | `fang_git_http::mount` | Default bare configuration, direct stateless upload-pack |
| `clone-cgi` | Same | Same | Explicit `http.uploadpack=true` forces CGI |

ZIP clients read 64 KiB at a time, either freely or paced at 8 MiB/s.
Clone clients request Git protocol v2 over HTTP/1.1 and create fresh mirrors.
Each mirror must pass `git fsck --strict`, match the source's dereferenced refs,
and have a nonempty pack of the same size as its partner. Any mismatch,
transfer error, missing probe or nonzero exit aborts the run. Only files
ending in the `complete` event represent complete runs.

## Reading the results

- `configuration`, `fixture` and `case` identify revisions, runner, tool versions,
  limits, object IDs and Git configuration. Each `sample` includes the case,
  pair index, position and side. ZIP throughput counts received bytes. Clone
  throughput uses stored pack bytes and excludes the independent mirror check.
- While transferring, the client probes `/health` on a separate connection,
  sleeping 10 ms after each response. The nearest-rank p99 in milliseconds
  concerns these small requests. Read it alongside `small_requests`. A fast
  transfer can yield very few probes.
- CPU seconds cover the server, concurrent probes and reaped child CPU
  during the measurement window, including the final polling interval.
  Linux clock ticks limit resolution. Client CPU is excluded. Server
  `VmHWM` is a lifetime peak. Sampled direct-child RSS can miss short-lived
  children and excludes grandchildren. A missed peak is null.
- `fang_minus_forge` gives the median paired difference, sample standard
  deviation and unavailable pair count in each metric's original units.
  Keep raw samples to inspect order effects. No aggregate speedup,
  application parity, push, HTTP/2 or asynchronous streaming result follows
  from this experiment.
