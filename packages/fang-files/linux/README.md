# Linux private publication directory

This opt-in experiment addresses [#110](https://github.com/hvckfy/Rattle-Fang/issues/110) and [#122](https://github.com/hvckfy/Rattle-Fang/issues/122) through eight explicit C imports. **The official Rattle rooted-access prerequisite remains open.** See the [project evaluation](../../../docs/STATUS.md#filesystem-path-safety). The ordinary Fang and `fang_files` targets acquire no foreign dependency.

## Boundary at the pinned revision

At Rattle [3237c149](https://github.com/anthropics/rattle/commit/3237c1496bb7566637d2bacf51c67d8c984d4e56), the [file implementation](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/third_party/rust/std/src/fs/file.rt#L29-L73) and [open clauses](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/specs/System/Fs/Clauses.antt#L40-L46) describe ordinary pathname access relative to the working directory. The [Linux wrapper](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/library/std/src/os/linux.rt#L196-L218) records the call and its result. It supplies no semantic proof of beneath-root resolution, safe file kind or publication. The [threat model](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/docs/THREAT_MODEL_DETAILS.md#L240-L246) excludes special-file opens. Treat the [C shim](shim.c), kernel, procfs, filesystem, namespace, process descriptor discipline and operator controls below as additional trusted assumptions. A conditional Rattle verdict or hosted scenario pass cannot clear those assumptions.

Use the [module](MODULE.bazel) and [binary examples](BUILD.bazel) with Bazel 9.3.1, the pinned nightly foreign toolchain, no fallback and the exact declared imports. The ABI borrows slices only for the duration of a call. It transfers one nonnegative descriptor on successful open and initializes the snapshot size on success. Private Rattle owners close each descriptor once. Never close, duplicate, pass or recycle these descriptors outside the adapter. No external storage name or descriptor is accepted from a request.

## Deployment and use

Use a dedicated service identity on a trusted local Linux x86-64 filesystem with genuine stable procfs, usable `openat2`, `O_TMPFILE`, hard-link publication of an anonymous inode and regular file synchronization. Configure an existing private directory owned by the effective user with mode 0700. Use a canonical absolute configuration string of 2–4,095 bytes without trailing slash, empty components, dot components or embedded NUL. The operator owns the bootstrap path and all ancestors. An initial mount may be selected explicitly. Later lookups never traverse a mount below the retained directory.

```rust
use fang_files::{Download, Request, Uploads};
use fang_files_linux::Root;

let root = Root::open("/srv/example/private")?;
let pool = Uploads::new(4, 1024 * 1024)?;
let id = 42; // allocate once from trusted application state
let draft = root.begin(&pool, id, Some(6), ())?;
let staged = draft.append(b"abc")?.append(b"def")?.finish()?;
// Check authorization and framing before this sole publication point.
staged.commit()?;
let mut download = Download::new(root.snapshot(id)?, Request::Get, None, 1024)?;
let mut block = [0; 1024];
let count = download.read(&mut block)?;
```

- Only positive u64 IDs chosen by the application are accepted. The single component is `object-` followed by canonical decimal digits. Never reuse IDs or derive them from client filenames. Bind the ID to authorization, quota and a durable metadata lifecycle in the application.
- [openat2](https://man7.org/linux/man-pages/man2/openat2.2.html) pins the directory and selects children with BENEATH, NO_XDEV, NO_SYMLINKS and NO_MAGICLINKS. An [O_PATH descriptor](https://man7.org/linux/man-pages/man2/open.2.html) allows metadata inspection before data access. Require a regular 0400 inode, effective owner, one link and nonnegative size. Open for data through the retained descriptor's numeric reference in the kernel's `/proc/self/fd` directory. Check the procfs filesystem type, then recheck regular kind, owner, mode, link count, device, inode and size. No second open of the selected directory entry occurs. Reads use `pread` and reject new multiple links. An unlinked old version can complete an admitted transfer.
- The service must exclusively control all writers and prevent in-place modification, external links, imports from foreign trees, descriptor tampering and mount changes. Link count alone cannot show where an inode originated. A writable handle held elsewhere can change bytes despite read-only permissions. Do not use shared, adversarial, pseudo or remote filesystems. An authenticity check of the underlying storage or procfs mount is outside this module.
- Admission precedes allocation. Each anonymous staging inode starts at 0600 with zero links. Writes are synchronous in chunks of at most 1 MiB. Sealing changes the mode to 0400 and calls `fsync`. Publication uses [linkat](https://man7.org/linux/man-pages/man2/link.2.html) from the pinned temporary descriptor through trusted procfs into the retained directory. Following the source reference is deliberate. The generated destination has no intermediate component. An existing name of any kind prevents publication. There is no overwrite, named temporary fallback or retry through an older syscall.
- Ordinary failure or abandonment closes the last unnamed descriptor. Kernel teardown also releases it on process exit assuming no descriptor copies escape. A successful link commits the name. A crash or lost response after link can leave a published object requiring reconciliation. The adapter promises neither directory-entry durability after power loss nor atomicity with a database. It does not claim that synchronous writes, fsync or reads can be cancelled in flight.
- Allocation, OS and collision failures use the redacted `Storage` category. The application must reserve file-descriptor, disk, inode, outstanding-reader and blocking-worker budgets separately. One directory descriptor remains live per root, one file descriptor per draft or version, plus short-lived selection and procfs references.

## Linux evidence to collect

From this directory on a disposable runner with the pinned checkout and working filesystem support, use the functional targets first.

```sh
bazel test --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:confinement_test
bazel build --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:storage
bash check-imports.sh bazel-bin/storage.verdict.axioms
python3 -I tests/storage.py
```

The [instrumented C test](tests/confinement.c) checks actual lookup flags, simulates ENOSYS and mount refusal, injects write and sync failure, swaps a selected entry for a symlink between metadata and data open, replaces the root name, and exercises FIFO, hard-link, directory, permission and collision rejection. It counts data opens and descriptor retention. EXDEV injection is a refusal test only. It creates no privileged mount. The [real foreign image](tests/storage.rt) covers interrupted, oversized, short, declined and competing publications, bounded downloads and early drop under a small descriptor limit.

Two negative controls isolate descriptor revalidation. A substituted regular file
has the expected size but a different inode. A retained writer truncates the same
inode between the two metadata reads. Each failure must leave the size output
untouched and release the temporary descriptors. A fresh snapshot observes the
shorter length. Replacing the name after admission must leave the original reader
on its selected bytes. The writer deliberately violates the deployment policy
for this test. The adapter cannot detect arbitrary changes to file contents.

## Manual paired measurements for #744

```sh
bazel build -c opt --override_module="rattle=$RATTLE_WORKSPACE" --sandbox_default_allow_network=false //:benchmark //:direct
bash check-imports.sh bazel-bin/benchmark.verdict.axioms
python3 -I tests/paired.py --revision "$(git rev-parse HEAD)" --directory "$RUNNER_TEMP" --pairs 3 --size-mib 100
python3 -I tests/paired.py --revision "$(git rev-parse HEAD)" --directory "$RUNNER_TEMP" --pairs 3 --size-mib 5120
```

The [harness](tests/paired.py) accepts 1–5 pairs. A 1 MiB mode is intended for smoke checks. The 100 MiB workload separates resident memory from file-backed operations. The 5 GiB workload uses only files. Choose a real local filesystem with enough quota and free capacity, record its backing device and mount settings, and retain the reported filesystem type. A tmpfs file is RAM-backed. Do not report such runs as disk results.

Each pair alternates order and uses fresh directories, one worker and identical patterned 1 MiB blocks. The [Rattle consumer](tests/benchmark.rt) uses the package. The [direct C loop](tests/direct.c) invokes the same shim with matching seal, publication and read operations, or uses a separate in-memory allocation. Both check every byte during the immediately following read. The page cache remains warm. Compiler, runtime, crossing the foreign boundary, allocation and comparison costs can differ. The measurements do not isolate wrapper overhead or represent an application comparison.

Keep raw JSON lines, exact checkout SHA, runner, pinned toolchain, build flags and errors. The summary reports paired differences with median and range, with each storage profile separate. GNU time supplies process-wide CPU per MiB written and verified, and peak RSS. Unavailable fields are null. Short runs can be below timer precision. No throughput improvement is asserted.
