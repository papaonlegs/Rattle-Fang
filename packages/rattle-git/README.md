# Read and update a local bare Git repository

This experimental Bazel module accesses a caller-selected bare directory through
system Git. A backup inventory can resolve a branch once, count files and read
the ten most recent commits at the same immutable tip. The
[standalone consumer](consumer/main.rt) uses no HTTP framework, database or
repository naming convention. Neither the module nor its consumer is released
or verified.

## Install from source

Target x86-64 Linux, glibc 2.34 or later and Git 2.43 in `/usr/bin` or
`/bin`. Other Git versions and platforms have no compatibility evidence.
Use Bazel 9.3.1 with the [consumer module](consumer/MODULE.bazel) and
[toolchain setting](consumer/.bazelrc). In another application copy the root
module's overrides and toolchain registration, adjusting the local path.

```starlark
bazel_dep(name = "rattle_git", version = "0.1.0")
local_path_override(module_name = "rattle_git", path = "path/to/packages/rattle-git")
```

Add `@rattle_git//:rattle_git` to the binary. Follow the [consumer target](consumer/BUILD.bazel)
for the libc link, foreign stack and explicit process FFI assumptions.
Rattle is pinned to `3237c1496bb7566637d2bacf51c67d8c984d4e56`.
The [RattleForge read adapter](https://github.com/hvckfy/RattleForge/tree/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git)
defines the comparison workload. Its MIT-licensed process dependency is
[0.1.0](https://github.com/hvckfy/rattle-process/tree/84a64e1be1fd0897bc4f53e2bfee215a895a7823).
The compatibility fixture also targets [upstream 0.2.0](https://github.com/papaonlegs/rattle-process/tree/1d1ea2f641ecc63ecd9c342c7a3858265c6695aa)
at the Fang submodule pin. The external process and Git executable remain
trusted. No end-to-end verification or Git behavior theorem is claimed.

```rust
use rattle_git::{Error, Repository};

fn inventory(path: &str, branch: &str) -> Result<(usize, usize, bool), Error> {
    let repo = Repository::open(path)?;
    let id = repo.resolve(branch)?;
    let page = repo.log(&id, 10)?;
    Ok((repo.tree(&id, "")?.len(), page.commits.len(), page.has_more))
}
```

## Page a captured listing

Use `branch_pages()`, `tag_pages()`, `tree_pages(id, path)` or
`log_pages(commit)` when a listing can exceed one page. Resolve the name
once and keep the returned ID. Each listing owns its rows. The next call
borrows a slice without starting another process or copying records.

```rust
let tip = repo.resolve("main")?;
let mut listing = repo.log_pages(&tip)?;
while listing.remaining() != 0 {
    let page = listing.next_page(25)?;
    println!("{} commits", page.len());
}
```

Paging preserves bytewise refname order, Git tree order and Git's default
reverse chronological log traversal including merged histories. Ref
enumeration captures one Git invocation. Concurrent writers can race that
invocation, so there is no transactional snapshot across refs. Once
captured, even deleted or moved refs cannot change subsequent pages.
New captures are separate snapshots. Keep the listing in memory for the
duration of the traversal. No client-supplied offset or cursor is required.

Each snapshot accepts at most 16,384 rows and 1 MiB of Git output, including
record separators. The first exceeded limit refuses the entire listing.
The page maximum is 100 commits, 1,024 refs or 4,096 children.
Requesting zero or exceeding the maximum fails without advancing.
A final short page consumes the remainder. Later calls return empty slices.
Each successful listing starts one process. A history capture compares
the first returned commit with the requested ID. A failed capture can
run a second command to distinguish an invalid tip from a listing error.
In-memory continuation starts no processes.

## Compare commits

```rust
let base = repo.resolve("main")?;
let head = repo.resolve("topic")?;
let can_advance = repo.is_ancestor(&base, &head)?;
let comparison = repo.diff(&base, &head, 64 * 1024)?;
for change in &comparison.changes {
    println!("{} {:?}", change.path, change.delta);
}
```

`verify_commit` requires a full ID of the repository's width and
returns the lowercase commit ID. A tag object itself fails this check.
Use `resolve_tag` to peel a named tag first. `is_ancestor` includes
equality. Only Git's predicate exit 1 denotes false. Both comparisons
verify both inputs and use only those immutable objects.

`diff` compares the supplied trees directly. The summary contains up
to 4,096 literal UTF-8 paths in 1 MiB of NUL-delimited numstat output.
It reports `Delta::Binary` according to Git's classification or
`Delta::Lines` with added and removed counts. Unsupported path encodings
fail with `InvalidData`. Summary overflow returns `Limit` or `Truncated`
without partial rows. Renames appear as deletion and addition. External
diff programs, text conversion and color are disabled.

The independent patch budget is 0 through 1 MiB. `Patch::Complete`
contains raw unified diff bytes, potentially non-UTF-8, with Git's notices
for binary differences. It omits binary payloads. When the patch exceeds
its budget, `diff` retains the complete summary and returns
`Patch::Truncated` without any patch bytes. An unchanged
pair produces an empty complete patch even with budget zero.
An ancestry query and an ordinary full diff each use two Git processes
after opening. One command resolves both commit expressions, preserving
order and checking each full ID against the caller's input. The diff
command returns NUL-delimited numstat records and the raw patch together.
The combined capture permits at most 1 MiB plus one section separator and
the patch budget. On overflow a separate bounded numstat query must succeed
before the caller receives a truncated-patch result.

For a single comparison with known commit IDs, call
`Repository::diff_at(path, None, &base, &head, 64 * 1024)?` directly.
Pass `Some(&stop)` to cancel during either command. The first Git process
reports bare status, storage format and both commit IDs. The second runs
the same bounded diff as above. This saves one process on the ordinary
path compared with opening a repository for one diff. Nothing is cached.
The directory must remain stable throughout the call. A malformed pair,
unresolved commit or excessive budget can require separate checks to
preserve the error order of `open_with_stop` followed by `diff`.

When callers need only unified diff bytes, use
`Repository::patch_at(path, None, &base, &head, 64 * 1024)?`. It shares
the opening, cancellation and commit checks with `diff_at`. The second
command requests only the patch and caps capture at the supplied budget
(0 through 1 MiB). Exactly fitting bytes yield `Patch::Complete`.
Overflow yields `Patch::Truncated` with no prefix or follow-up command.
This result indicates a capture limit and does not guarantee Git finished
generating the patch. Commit lookup and process errors propagate separately.
No path list is requested, so summary row limits and UTF-8 path checks
apply only to `diff` and `diff_at`. Treat patch bytes as opaque.

`archive_zip(commit)` verifies the immutable commit and returns up to
8 MiB of ZIP bytes under `source-<first eight hex digits>/`. Git applies
its archive attributes. Overflow yields `Truncated` with no partial ZIP.
The adapter never extracts files. Treat member names, contents and
symlinks as untrusted. Enforce separate limits on decompressed size.

## Inspect a reviewed snapshot

Resolve names at the application boundary and authorize the requested
repository and objects. Keep the same full commit IDs for the entire view.
The [review consumer](consumer/review.rt) exercises this API independently
of any web server, worker pool or database.

| Operation | Input | Result and bounds |
| --- | --- | --- |
| `symbolic_head` | Repository | Symbolic branch name and optional direct tip. An unborn branch has no tip. Detached HEAD returns `None`. |
| `tag_snapshot` | Exact tag name | Raw ID from one ref observation and optional recursively peeled commit. A blob or tree yields no commit. Failure to resolve an object is an error. |
| `witness` | Commit, caller-selected distinct `Target` values | First containing branch or tag in caller order, with its raw expected ID. At most 64 choices. Absence of a witness returns `None`. |
| `revision` | Commit, `InspectionLimits` | Parent IDs, raw author field and complete UTF-8 message including trailing newlines. Rows count parents. |
| `commit_patch` | Commit, 0–1 MiB | Root creation or patch against the first parent. Returns `Patch::Complete` or `Patch::Truncated`. |
| `topological` | Up to 64 commit IDs, limits | Commits in Git topological order with parents. Labels can be attached from the application's captured tips. Empty input returns no rows. |
| `files` | Commit, limits | Recursive names in Git tree order, including symlinks and gitlinks. |
| `search` | Commit, query, limits | Fixed-string, case-insensitive Git grep under the C locale. Skips binary files. Returns path, one-based line and text. Query is 1–200 bytes without LF or NUL. |
| `file_history` | Commit, path, limits | Git history following detected renames of one literal path. |
| `line_history` | Commit, path, first, last, limits | Git line history over an inclusive one-based range. |
| `blame` | Commit, path, optional range, limits | Commit ID, author, original and final line numbers and text per source line. |
| `blame_with_summary` | As `blame` | The same lines, each with the summary of its commit. Both values come from one Git output. |
| `topological_page` | Up to 16,384 commit IDs, limits | First rows of `topological` and `has_more`. |
| `file_history_page`, `line_history_page` | As the history without `_page` | First rows of that history and `has_more`. |
| `newest_tags` | Limits | First tags by descending creator date and `has_more`. |

`InspectionLimits { rows, bytes }` accepts 1–16,384 rows and 1–1,048,576
bytes. These are limits on the complete response, including framing and
Git metadata in the byte budget. The history queries request one extra row
to detect overflow and allow up to 16,384 parent edges in total. Selected
line numbers must be in 1–1,048,576 and ordered. Git can shorten a range at
EOF. Text operations require UTF-8. Missing matches and empty listings
return empty vectors. Row overflow gives `Error::Limit` and byte overflow
gives `Error::Truncated`, without partial rows. A failed Git command gives
`Error::Git`. Patches use the independent raw byte result described above.
Only the [first pages](#show-the-first-page-of-a-longer-result) accept a
result with more rows than the limit.

### Show the first page of a longer result

A view that shows the first 100 changes of a file can use the page
operations. They return `Page { rows, has_more }` instead of refusing a
longer result.

```rust
use rattle_git::{Error, InspectionLimits, MAX_LIST_BYTES, MAX_REFS, MAX_SNAPSHOT_ROWS, Repository, Target};

fn repository_graph(repo: &Repository<'_>, visible: fn(Target<'_>) -> bool) -> Result<(), Error> {
    let all = InspectionLimits { rows: MAX_SNAPSHOT_ROWS, bytes: MAX_LIST_BYTES };
    let mut tips = Vec::new();
    let mut branches = repo.branch_pages()?;
    while branches.remaining() != 0 {
        for branch in branches.next_page(MAX_REFS)? {
            if visible(Target::Branch(&branch.name)) { tips.push(branch.oid.clone()); }
        }
    }
    let tags = repo.newest_tags(all)?;
    if tags.has_more { return Err(Error::Limit); }
    for tag in tags.rows {
        if !visible(Target::Tag(&tag.name)) { continue; }
        if let Some(commit) = tag.commit { tips.push(commit); }
    }
    let ids: Vec<&str> = tips.iter().map(|id| id.as_str()).collect();
    let graph = repo.topological_page(&ids, InspectionLimits { rows: 150, bytes: 65536 })?;
    for row in &graph.rows { println!("{} {}", row.commit.oid, row.commit.subject); }
    if graph.has_more { println!("Older commits exist"); }
    Ok(())
}
```

* Each operation asks Git for one entry beyond `rows`. That entry sets
  `has_more` and is not returned. The adapter never captures the entries
  after it. Git itself can still read the whole history to order or filter
  it, within the ten-second deadline.
* The order, parent IDs and rename detection are those of the strict
  operation. A history that fits has the same rows in both. To show more
  entries, repeat the call with a larger `rows` value.
* `bytes` and the limit of 16,384 parent edges include the extra entry.
  Byte overflow gives `Truncated`. A malformed entry gives `InvalidData`
  even when it is the extra one. Cancellation, timeouts and Git failures
  keep their own errors. No page is returned with any of them.
* `topological_page` checks all tips in one Git process and sends them to
  the log over standard input. It accepts `MAX_GRAPH_TIPS` (16,384) IDs,
  including duplicates. More give `Limit`. It never omits a tip. A tag
  object ID gives `InvalidInput`, so pass the peeled commit. Commits with
  equal dates can follow the order of the tips.
* `newest_tags` reads all fields of a tag except a nested target from the
  same ref record. `oid` is the raw ref target. For an annotated tag
  `created` and `subject` describe the annotation. For a lightweight tag
  they come from the commit. `commit` is the recursively peeled commit, or
  `None` for a tag on a tree or blob. A lightweight tag on a tree or blob
  has no date and an empty subject. `created` is in Unix seconds and omits
  the timezone. Tags with equal dates are in refname order and tags without
  a date come last. Symbolic refs appear with the object they resolve to,
  as in `tags()`.
* The histories and `blame_with_summary` use two Git processes after
  opening, whatever the number of rows. `topological_page` also uses two.
  `newest_tags` uses one, and a second one when a nested tag needs further
  peeling.

### Visibility and concurrent changes

HEAD and its named branch are observed in sequence. A witness walks only
the requested names, skips missing choices and checks ancestry against each
captured object. The caller chooses which names are visible. A ref that
moves afterwards cannot redirect an object read. These observations do
not lock refs or give a common timestamp across them. Exclude concurrent
symbolic ref conversions, repository replacement and pruning of objects
still in use. A guard compares the current raw ID and cannot detect a ref
moving away and back to the same ID.

`tag_snapshot` asks `for-each-ref` for the raw object, direct-ref flags
and first dereference in one record. A lightweight tag or a tag directly
on a commit, tree or blob takes one Git command after opening. A nested
tag continues peeling from its captured object ID. A missing row requires
a separate check for a dangling symbolic ref.

```rust
use rattle_git::{Repository, Signature, Target, WriteError};

fn branch_from_visible(repo: &Repository<'_>, id: &str, who: Signature<'_>)
    -> Result<(), WriteError> {
    let visible = [Target::Branch("main"), Target::Tag("release")];
    let witness = repo.witness(id, &visible)?.ok_or(WriteError::Stale)?;
    repo.create_ref_guarded(Target::Branch("review"), id, witness.guard(), who)
}
```

Use the same commit for the witness and creation. A guard alone asserts
only that the specified direct ref still has the expected raw ID. In
particular, changing an annotation while keeping the same commit invalidates
a tag witness. `delete_ref_guarded` verifies a different surviving branch
or tag while deleting the target. Both operations check the guard under
Git's ref locks in the same transaction as the change.

### Reuse a verified commit

When browsing and editing the same known commit, keep a `Reviewed`
value. `Repository::open_reviewed` checks the path, bare status, storage
format, full commit ID and tree. On the ordinary path the Git checks share
one `rev-parse` command. To use an already open repository or a caller
deadline, call `repo.review(id)`. Both forms reject an annotated tag ID
even if it peels to a valid commit.

```rust
use rattle_git::{CommitInfo, Edit, InspectionLimits, Repository, WriteError};

fn update_note(path: &str, id: &str, info: &CommitInfo<'_>,
    still_allowed: fn(&str) -> bool) -> Result<Option<String>, WriteError> {
    let reviewed = Repository::open_reviewed(path, None, id)?;
    let files = reviewed.files(InspectionLimits { rows: 500, bytes: 65536 })?;
    if !files.iter().any(|name| name.as_str() == "note") { return Ok(None); }
    let changes = [Edit::Replace { path: "note", data: b"Updated\n" }];
    let prepared = reviewed.prepare_edit("main", &changes, info)?;
    if !still_allowed(prepared.oid()) { return Ok(None); }
    let next = reviewed.repository().publish_edit(prepared, "main", info.committer)?;
    Ok(Some(next))
}
```

The handle retains the repository path, format, stop flag and deadline
alongside the immutable IDs. Each listing executes a fresh bounded
`ls-tree`. Each edit checks the exact direct branch again before object
work and compares its ID under Git's locks at publication. A moved branch
can leave the original files readable while causing a stale edit. Keep
the storage stable and exclude pruning while using the handle. Application
authorization and ref visibility still apply on every use.

## Publish a reviewed change

The [write fixture](consumer/writes.rt) uses explicit signatures, a reviewed
object ID and binary payloads. Supply a trusted existing parent directory.
`init_bare` reserves a new private leaf directory (mode 0700), sets the
initial branch and disables template copying. It refuses to reuse even
an empty directory. Initialization failure attempts to remove only that
new leaf. Keep exclusive ownership until the call returns.

```rust
use rattle_git::{CommitInfo, Edit, MergeMode, ObjectFormat, Repository, Signature, Target, Tip};

let repo = Repository::init_bare(path, "main", ObjectFormat::Sha256, None)?;
let author = Signature { name: "Author", email: "author@example.invalid", unix_seconds: 1700000000 };
let reviewer = Signature { name: "Reviewer", email: "reviewer@example.invalid", unix_seconds: 1700000001 };
let info = CommitInfo { author, committer: reviewer, message: "Add payload" };
let base = repo.edit("main", None, &[], &info)?;
repo.create_ref(Target::Branch("topic"), &base, reviewer)?;
let edit = Edit::Create { path: "data/input", data: b"\0\xff" };
let head = repo.edit("topic", Some(&base), &[edit], &info)?;
let main = Tip { branch: "main", oid: &base };
let topic = Tip { branch: "topic", oid: &head };
let merged = repo.merge(main, topic, MergeMode::FastForward, &info)?;
repo.create_ref(Target::Tag("release"), &merged, reviewer)?;
repo.delete_ref(Target::Branch("topic"), &head, reviewer)?;
```

* Choose `ObjectFormat::Sha1` or `Sha256`. Each signature field accepts
  1–256 UTF-8 bytes without edge whitespace, angle brackets or ASCII
  controls. Email must contain @ and no spaces. Git receives UTC seconds
  in 0–4,294,967,295. Supply a nonblank message of at most 4,096 UTF-8
  bytes without NUL. Git applies its normal identity and message formatting.
* `create_ref` requires absence and creates a branch or lightweight tag
  at a verified commit. `delete_ref` requires the exact current object ID.
  Use the raw listing ID for an annotated tag. Use direct refs only and
  exclude concurrent conversions to or from symbolic refs.
* `edit` takes `None` for an absent branch and an empty starting tree.
  An empty edit list is allowed only then. `Some(expected)` requires that
  exact parent. `Create` adds a 100644 file and any missing directories.
  `Replace` preserves mode 100644 or 100755. `Rename` moves a regular
  file to an absent path, preserves its mode and reuses the original blob
  when `data` is `None`. Both paths count against the edit limits.
  `Delete` removes a regular
  file and prunes empty parents. File bytes pass unchanged through
  `hash-object --no-filters`. Existing symlinks and submodules cannot
  be edited or traversed.
* Edit up to 16 distinct paths in order, at most 16 components per path
  and 32 components in total. The combined new data budget is 1 MiB.
  In addition to ordinary path limits, edits reject ASCII controls,
  backslashes, case-insensitive .git components and trailing spaces or dots.
  Each visited directory must roundtrip through Git's tree format and
  meet the ordinary UTF-8, 4,096-entry and 1 MiB limits before and after
  editing. Cumulative directory reads are capped at 4 MiB.
* `FastForward` requires strict ancestry. `MergeCommit` uses Git's
  `merge-tree --write-tree` and creates a two-parent commit with the
  destination first. The merge output budget is 1 MiB, including conflict
  records. Already integrated tips are refused. All modes check both
  original IDs under Git's ref locks and update only the destination.
  The merge preflight reads the two full ref names, direct flags, object
  types and IDs together. Only two exact direct commit matches qualify.
  Other listings take the ordered object and ref checks. The final
  transaction compares both IDs even on the fast path. Keep branch refs
  direct throughout the operation, including for concurrent writers.

### Prepare, recheck access and publish

```rust
use rattle_git::{CommitInfo, Edit, Repository, WriteError};

fn move_tool(repo: &Repository<'_>, reviewed: &str, info: &CommitInfo<'_>,
    still_allowed: fn(&str) -> bool) -> Result<Option<String>, WriteError> {
    let edits = [Edit::Rename { from: "bin/tool", path: "tools/run", data: None }];
    let prepared = repo.prepare_edit("main", Some(reviewed), &edits, info)?;
    if !still_allowed(prepared.oid()) { return Ok(None); }
    let commit = repo.publish_edit(prepared, "review", info.committer)?;
    Ok(Some(commit))
}
```

The callback represents the application's permission and policy recheck
for this repository, user, source and destination. Preparation creates
objects only. Inspect the proposed commit or drop the value to abandon it.
Publishing consumes it. Pass `"main"` in this example to update the same
branch from exactly `reviewed`. A different destination must be absent,
and Git verifies the original branch still points to `reviewed` when
creating it. An initial edit without a parent can only create the requested
branch. Keep the original repository and deadline throughout the handoff.
`edit` performs both phases immediately on the same branch.

### Integrate a reviewed branch

| `MergeMode` | Successful destination |
| --- | --- |
| `FastForward` | The source commit when the target is its strict ancestor |
| `MergeCommit` | A clean two-parent commit with the target first |
| `Squash` | The same clean merged tree in one new commit with only the target as parent |
| `Replay { limit }` | A linear sequence starting at the target, or the unchanged source ID for an eligible fast-forward |

Every mode rejects a final tree identical to the target, including an
empty fast-forward. Only the destination changes, once, after all object
work succeeds. The existing source and both expected IDs must still
match. `Squash` and `MergeCommit` use the supplied author, committer and
message. Replay accepts a limit of 1–32, checks the complete source-only
range before replay and refuses roots or merges in it. A zero limit or
nonlinear range gives `Failure(InvalidInput)`. More commits than the
configured limit or a limit over 32 gives `Failure(Limit)`.

On divergence, Git merges each original change using its parent as the
explicit merge base. The new commits use the supplied committer and
preserve the original author field, timezone and complete UTF-8 message.
Intermediate empty changes are retained. The final change must be
nonempty. A conflict at any step prevents publication. Each original
and rewritten commit is capped at 1 MiB. Replay omits signatures and
other optional headers bound to the old commits. It requires Git support
for `merge-tree --write-tree --merge-base`. No rebase or checkout state
is created.

### Recover from write failures

All paths prepare immutable objects before one explicit
`update-ref --no-deref --stdin -z` transaction. No temporary index,
checkout or application staging file is created. Preparation or rejection
can leave unreachable objects for normal Git garbage collection.

| Write result | Caller action |
| --- | --- |
| Success | Record the returned ID for edits and merges. Refs changed only as requested. |
| `WriteError::Stale` | Refresh both reviewed tips or the absence condition. This operation published nothing. |
| `WriteError::Conflict` | Resolve a file precondition, unchanged tree, incompatible ancestry or merge conflict before another attempt. The target did not move through this call. |
| `WriteError::Failure(error)` | Input, process, storage or capture failure before publication. No update was accepted. |
| `WriteError::Unconfirmed(error)` | A publication lost its acknowledgement. Reconcile against the repository and audit trail before taking further action. Never retry blindly. |

Pass an absolute `std::time::Instant` to `Repository::open_until(path,
Some(&stop), deadline)`. Compute it before submitting to a bounded
executor so time waiting for a worker counts. Let the submitting side
own the one-way stop flag for the full lifetime of the work. The
[single-slot example](consumer/review.rt) covers cancellation after
preparation and expiration across a handoff. No executor dependency is
required. Each command runs until the earlier of the caller deadline
and its own ten-second deadline.

Cancellation applies during preparation and until the final transaction
starts. A stop or expiration observed before spawning that transaction
returns `Failure(Cancelled)` or `Failure(Timeout)`. After spawn the adapter
waits for Git's acknowledgement until the effective deadline. A late
stop cannot turn a confirmed
commit into a cancellation. A signal, timeout or lost acknowledgement
during publication can leave the outcome unknown. A killed Git process
may leave Git-owned temporary or lock files. The adapter never removes
another writer's lock. Inspect ownership before manual recovery.

The caller enforces permissions, visibility, default-branch and tag rules,
branch protection, identity selection, CI triggers and coordination with
application transactions. Never rely on this API to authorize a commit.
Use trusted Git configuration without external merge drivers, filters,
lazy fetching or untrusted alternates. Resource-limit Git and its object
database separately. Capture limits bound adapter buffers, not Git's
internal work on compressed objects.

## Ownership and limits

* Choose a trusted, authorized absolute path of at most 4,095 bytes. Keep
  ownership, directory components, repository configuration, object format
  and alternates stable. Opening checks for links in the path, a bare
  repository and SHA-1 or SHA-256 storage. It holds no filesystem lock.
  Metadata checks cannot prevent replacement during a concurrent rename.
  Give the process a trusted Git installation and complete local objects.
* `branches()` and `tags()` each return at most 1,024 sorted short names
  and raw object IDs. `resolve` and `resolve_tag` address literal branch
  and tag names up to 1,024 bytes. Tag resolution peels the captured object
  to a commit. The input profile excludes revision operators, leading
  hyphens, HEAD and @. Unsupported names fail the listing.
* Pass a full nonzero 40- or 64-digit hexadecimal ID of the repository's
  format. The caller checks reachability and visibility before accepting
  user-supplied IDs. A concurrent ref move does not redirect an ID lookup.
  Garbage collection can remove an unreachable object between calls.
* `tree(id, path)` reads at most 4,096 immediate children. Use `""` for the
  root. `blob(id, path)` returns at most 1 MiB of raw bytes, including symlink
  targets. Paths use literal Git components up to 4,095 bytes in total.
  Empty components, NUL, dot and parent components are invalid. Metadata
  must decode as UTF-8. Treat all returned names and messages as untrusted.
* `log(id, count)` accepts 1 through 100. Author timestamps are Unix seconds.
  An extra record determines `has_more`. The 1 MiB limit on each listing
  includes the sentinel. Byte overflow always fails the operation.
* Each child has a ten-second monotonic ceiling. Opening, listing,
  branch resolution, tree and log each start one Git command. `resolve_tag`
  and successful blob reads use two. The latter checks size before reading.
  Calls own their buffers and share no child. Budget concurrent operations,
  Git CPU, memory and disk separately.
* `Repository::open_with_stop(path, Some(&flag))` borrows a one-way
  `AtomicBool`. Set it to true to cancel. Capture polls in 25 ms slices,
  sends SIGKILL to the private group on cancellation, timeout or I/O error,
  closes the pipe and waits for the child. Filesystem calls, spawn, scheduling,
  cleanup and decoding have no hard wall-time guarantee. Keep child reaping
  under the module's exclusive control.

| Error | Meaning |
| --- | --- |
| InvalidInput, NotBare | Unsupported argument or ordinary working repository |
| Git | Git failure, including a missing ref, path, object or wrong type |
| InvalidData | Unsupported response format, encoding or inconsistent size |
| Limit | Requested count, observed result count or preflight blob size exceeded |
| Truncated | Captured stdout exceeded its byte budget, no partial result |
| Spawn, Io | Child creation, metadata, clock or communication failure |
| Cancelled, Timeout | Observed stop or expired command deadline |
| Cleanup | Group signalling or child reaping failed, inspect the host |

Stderr is discarded. Errors carry no paths or diagnostics. The caller owns
authorization, transport policy, pushes and accounting.

## Linux runner scenarios

From this package directory on an approved Linux runner, supply a pinned
Rattle source checkout and a local RattleForge checkout containing the
comparison commit. Use Python 3.12 and `strace`.

```sh
python3 tests/compatibility.py /path/to/rattle-checkout
timeout 30m python3 bench/compare.py /path/to/RattleForge --raw pairs.csv > summary.csv
```

The [matrix](tests/compatibility.py) queries the ordinary Fang dependency
graph, then builds an isolated consumer per process revision. The
[repositories](tests/repositories.py) cover both hash widths, moved refs,
annotated tags, binary data, missing objects, 103 commits, 1,025 branches,
4,097 tree entries, patch boundaries, invalid encodings, listing overflow,
timeouts and live cancellation. Separate Git numstat and patch queries
check `diff_at` and `patch_at` byte for byte in both directions and on
equal IDs. Patch-only cases include non-UTF-8 text, an exact 1 MiB patch,
one byte over that limit and a missing blob behind a valid commit.
The same fixture creates new bare repositories,
checks object integrity independently, races two writers, holds a competing
lock, rejects stale deletes, preserves binary edits and exercises
fast-forward, two-parent merges and content conflicts.

The [review scenarios](tests/review.py) extend the
[downstream fixtures](https://github.com/hvckfy/RattleForge/blob/4619a1422b8c93291a7da035fead59bb277fcddf/forge_git/tests/test_git.py)
for both object formats. They exercise an unborn HEAD, hidden commits,
packed refs, replacement objects, a tag reissued at the same commit,
literal paths, multiline messages, root and first-parent patch bytes,
abandoned edits and competing publishers. A separate Git transaction
holds a source or surviving ref until the consumer starts `update-ref`.
The tests then change or delete that ref and require a stale result.
Additional cases cover publication timeout, all merge modes, a 32-commit
replay with an empty step, exact author and message bytes, a configured
limit and a 33rd commit. The page cases compare histories, graphs, tags
and blame with plain Git commands at exactly N and N+1 entries. They cover
a rename, a merge, 80 branch and tag tips, an annotation that differs from
its commit, exact byte budgets, a malformed extra entry, a missing parent
and live cancellation. The tests use Linux `/proc` and the files ref
backend. To run just these scenarios from `consumer/`, build `//:review`
and run `python3 -IB ../tests/review.py bazel-bin/review`.

See the [review comparison](bench/README.md#reviewed-snapshots-and-edits)
for matched read, edit and failed-precondition measurements. The
[Debian results](../../benchmarks/optional/git-review.md) include cold
calls and batches of eight reads or rejected edits.

### Collect paired measurements

The [comparison](bench/compare.py) builds both adapters in one optimized
consumer with the same Git and process revision. By default it uses the
RattleForge process pin. To repeat with an existing checkout, pass
`--process /absolute/path/to/rattle-process` at either supported revision.
Set `RATTLE_WORKSPACE` to the pinned checkout's rattle directory to use its
local Bazel module. Run the [report tests](bench/test_bench_report.py)
and choose new output paths for every measurement.

```sh
python3 -IB bench/test_bench_report.py
python3 -IB bench/compare.py /path/to/RattleForge --raw-json reads.json > reads.csv
python3 -IB bench/compare.py /path/to/RattleForge --raw pairs.csv \
  --rounds 2 --samples 100 --raw-json extended.json > summary.csv
```

Without `--raw`, the compact comparison runs 200 alternating pairs for
tree, history and the one-MiB blob in each two-commit repository. It keeps
the original compact CSV summary. With `--raw`, the extended matrix adds
paged tree and history traversal, branches, ZIP, diff, patch, single text edit,
fast-forward and clean two-parent merge. Its defaults remain two rounds
of 100 pairs for both object formats. The raw CSV records zero-based
round, pair and position with the implementation, refs and resource values.
The extended summary includes median and population standard deviation
of elapsed milliseconds. Paged rows compare consuming the entire listing
in small slices with the application's single listing. The package
verifies IDs in both comparison cases. Only `diff` computes a per-file
summary. The `patch` case requests the patch alone. RattleForge
checks visibility for archives. The benchmark authorizes the same fixture
objects in advance.

Both modes accept `--raw-json`. The report retains the immutable tip, object
format, operation, fixture parity, untimed Git exec counts, both raw samples
and their actual order per one-based pair, and the same summary statistics.
Extended cells also carry the base ID and zero-based round. JSON is written
after the complete run. The raw CSV can contain partial results on failure.
Neither option overwrites an existing file.

Before timing either format, separate traced invocations compare all six
immediate tree entries (mode, kind, object ID and name), both history
records (object ID, author, timestamp and subject) and every byte of the
one-MiB zero blob with the [synthetic oracle](bench/bench_report.py).
The ordinary package history must have no next page. The forge API has
no equivalent flag. Extended checks verify the same rows through the page
APIs, exact branch names and IDs, and ZIP and patch bytes against direct
Git output. Each writer receives a fresh copy. Independent checks inspect
the resulting trees and parent IDs because edit identities differ. Setup,
validation and cleanup run outside the measured interval. These checks cover
only this synthetic fixture. Failed commands abort the run.

Wall time includes fresh process startup, the operation, exit observation
and the package's bare-format lookup. CPU includes user and system time
reported by Linux wait4, including reaped children. Peak RSS is the reported
high-water mark without a simultaneous process-tree sum. Both summaries
use nearest-rank p99 in elapsed milliseconds. Keep stderr metadata, raw
pairs and summary CSV together. Compare only within this harness revision.
The consumer now checks the optional fixture-mode argument in both arms.
The [cold process measurements](../../benchmarks/optional/git.md) include
startup even when the OS filesystem cache stays warm. The separate
[repository reuse comparison](../../benchmarks/optional/git-warm.md)
times RattleForge, opening on each read and retaining one `Repository`
in the same process. Only the reuse arm opens the package handle before
timing. Both fixtures exclude Smart HTTP and application services.
