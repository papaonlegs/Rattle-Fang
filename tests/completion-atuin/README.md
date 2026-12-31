# Atuin status and late HTTP responses

This standalone consumer tests [Fang #508](https://github.com/hvckfy/Rattle-Fang/issues/508) against the unchanged [Atuin 18.29.0 status command](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin/src/command/client/sync/status.rs). It exercises a small, single-use HTTP/1.1 fixture. No Atuin server, live account, PostgreSQL, password verification or synchronization runs here.

## Run on Linux x86-64

From this directory use the pinned Rattle workspace and a local copy of [the official client archive](https://github.com/atuinsh/atuin/releases/download/v18.29.0/atuin-x86_64-unknown-linux-gnu.tar.gz). The archive SHA-256 must match the [Fang-Atuin reference workflow](https://github.com/hvckfy/Fang-Atuin/blob/82c82e825d4c5e6a03d14533414e82b9d0c8f8cd/.github/workflows/upstream-client-reference.yml). The runner checks it before reading the executable member and checks the CLI's short version. Supply `--client /path/to/atuin` to use an already extracted executable. This also requires the archive and byte-for-byte equality to its client member.

```sh
bazel build --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:completion_atuin
timeout --kill-after=5s 120s python3 -I oracle.py ./bazel-bin/completion_atuin --client-archive "$ATUIN_ARCHIVE"
```

The [runner](oracle.py) creates its own temporary home, data files, config and SQLite metadata. It passes a fresh environment to children, disables update checks, auto-sync and the daemon, and binds only to loopback. It uses public dummy strings with no account, token service or other authority behind them. The CLI's [legacy file migration](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-client/src/meta.rs) imports one marker. The runner seeds the Hub marker in the same disposable client-created metadata file after the legacy trials. Neither marker comes from a user's profile. The [pinned settings code](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-client/src/settings.rs) selects the request scheme for each explicitly configured protocol.

## What the comparison covers

In each trial the official CLI sends its own two requests. A bounded loopback relay forwards the bytes unchanged and checks them in memory. It accepts the capability warm-up and account request in either order. The ordinary capability endpoint returns an empty capability set. The [Fang listener](main.rt) registers `GET /api/v0/me` through `RouterBuilder::add_pattern_with_completion_policy`. A single network worker hands off one sender with a 64-byte body limit. The runner checks a heartbeat on that worker and the absence of an early response before releasing the sender. The control pipe selects the late result. The producer must fail to override the route fields, challenge or retry metadata.

| Case | Legacy client sends Token | Hub client sends Bearer | CLI observation |
|---|---|---|---|
| Synthetic account document | 200 | 200 | Successful status command |
| Pinned self-hosted error shape | 403, session not found | 400, invalid authorization header encoding | Nonzero exit with the status and reason |
| Additional Fang challenge | 401 with Token | 401 with Bearer | Nonzero exit with the status and reason |
| Omitted version control | 200 without Atuin-Version | Same | Failure specifically for the absent server version |

The error row follows the [stock HTTP observations](https://github.com/hvckfy/Fang-Atuin/blob/82c82e825d4c5e6a03d14533414e82b9d0c8f8cd/fixtures/upstream-http-reference/oracle.py). In particular, the reference self-hosted server rejects Bearer. The two 401 trials are additional Fang compatibility cases. The [actual client](https://github.com/atuinsh/atuin/blob/d57805f70157da858c3d7fb6644315cc7720f1dc/crates/atuin-client/src/api_client.rs) consumes the error status and JSON reason. The relay checks the challenge itself, exact framing, unique fields, `Atuin-Version: 18.29.0` and `X-Clacks-Overhead: GNU Terry Pratchett, Kris Nova` against the [reference envelope](https://github.com/hvckfy/Fang-Atuin/blob/82c82e825d4c5e6a03d14533414e82b9d0c8f8cd/fixtures/upstream-client-reference/oracle.py). No challenge negotiation, issued credential, Hub deployment or complete capability set is established.

A successful run prints eight case summaries followed by `Atuin 18.29.0 completion transport oracle passed`. Repeat the command with the same revision and client archive to create a fresh profile and fresh listeners. Keep the revision and sanitized result lines with Linux verification evidence.
