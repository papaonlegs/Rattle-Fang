# Transfer admission on Linux loopback

This independent test workspace consumes Fang, [the owned permit](../src/permit.rt), [process streams](../../fang-process-stream/src/lib.rt) and the existing [pinned child-process dependency](../../../.gitmodules). Those additional dependencies belong only to the fixture. The test uses Linux procfs, Python's standard library and GNU coreutils in `/usr/bin`. Use a checkout with the pinned `packages/rattle-process` submodule populated and the Rattle workspace specified by the repository. From `packages/fang-resilience` on an approved Linux runner run the following.

```sh
bazel test --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false --test_output=errors //:policy_test
cd transfer
bazel build --override_module=rattle="$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:transfer
grep -F 'axiom rattle_process::ffi::' bazel-bin/transfer.verdict.axioms
timeout --kill-after=10s 90s python3 -I client.py ./bazel-bin/transfer
```

The [fixture](main.rt) registers separate Git, discovery and archive endpoints with one shared slot. A file route gets its own slot. A heartbeat and test controls take neither. These are synthetic endpoints forwarding real child output. They exercise ownership and overload independently of actual repository and filesystem adapters. The test controls and child commands belong on disposable loopback fixtures only.

The [wire client](client.py) repeats the suite twice in one process. It checks success, invalid child setup, a refused response handoff, an abandoned response, HEAD, expiration, explicit cancellation and a disconnected reader. Every acquired owner reports one cleanup marker with its child PID. The client checks that the process is already gone, observes pool counts, exercises another successful archive and rejects extra markers at shutdown. A cancelled or timed-out sleeping child must leave an incomplete chunked response.

After cancellation and after disconnect the cleanup owner deliberately pauses after reaping the child. While paused, the original charge must still exclude all Git routes. A heartbeat and a file response must succeed before the client releases the cleanup owner. The [native tests](../src/tests.rt) separately move a permit to another thread, coordinate simultaneous decisions at capacity and exercise return of a rejected owner to the caller.

These tests cover local process and resource ownership. They do not prove cancellation of remote work or replace end-to-end migration tests for Git and file services.
