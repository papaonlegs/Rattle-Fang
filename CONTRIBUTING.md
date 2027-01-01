# Contributing to Fang

Follow the [project standards](AGENTS.md). Write code and documentation in English. The [project plan](PLAN.md) sets priorities and acceptance criteria.

## Claim a task

Use this process for every contribution, including documentation and CI changes.

1. Search [open issues](https://github.com/hvckfy/Rattle-Fang/issues) and [open pull requests](https://github.com/hvckfy/Rattle-Fang/pulls) by feature and roadmap ID. Check assignees, recent comments and draft PRs. If someone is working on the same change, coordinate there before starting another implementation.
2. Reuse an existing issue or [open a work item](https://github.com/hvckfy/Rattle-Fang/issues/new?template=work-item.md). Describe one deliverable, its acceptance criteria and the relevant `FANG-xxx` ID if one exists. For example, request IDs and CORS can have separate issues under FANG-022. Keep fixes to an existing PR on its issue. Never post vulnerability details or secrets in a public issue.
3. Before implementation starts, make sure the issue is assigned to the contributor who will do the work. If you have assignment rights, assign yourself. Otherwise, comment with your scope and request assignment to your account, then wait for the maintainer to assign you. A request alone does not authorize implementation. If someone else is assigned, coordinate before proceeding.
4. Link a draft PR early for longer tasks. If you pause or hand off work, leave a progress note and link the branch or PR. If you stop, remove your assignment or comment that the task is available again.

## Review code style and proof boundaries

Follow the [coding and review conventions](docs/CODE_STYLE.md). Apply the same naming and scoped-exception policy to maintainer and contributor changes. Check whether each changed source is covered by the [native lint subset](tools/rattle-lint/README.md); inspect identifiers and proof assumptions outside that subset manually. A clean style report does not replace compiler, proof, protocol or compatibility checks.

For the [changed-source lint review](tools/rattle-lint/ci/REVIEW.md), compare the exact current base and candidate in the retained report. Record your review of flagged proof, CI, FFI, coverage or exemption changes. File scoped issues only for concrete findings. A successful job that produced `manual_review_required` does not settle those questions. Apply this review to your own changes as well as external contributions. During rollout, require real verified default-branch evidence for the new workflow before treating it as established.

## Review a public API change

The [versioning policy](docs/VERSIONING.md#current-experimental-api-inventory) describes the experimental root-crate source declaration inventory. The lightweight [API inventory workflow](.github/workflows/api-inventory.yml) checks the exact PR base and head. The ordinary candidate job tests its inventory implementation and generates both snapshots. The independent [trusted API inventory workflow](.github/workflows/api-trusted-review.yml) runs after the ordinary PR workflow completes, using only reviewed default-branch code and read-only GitHub run/PR metadata. It fetches the exact PR head Git objects as inert data, never checks out or executes candidate code/scripts or consumes candidate artifacts or caches, and compares regular tracked blobs. No repository secrets, write permission, compiler invocation or new dependency is required. GitHub [blocks `pull_request_target` by default](https://github.blog/changelog/2026-12-02-github-actions-will-block-pull-request-target-by-default-in-affected-public-repo/) for affected public repositories; this design does not relax that policy or repository rulesets.

The extractor includes supported function contract names and expressions in the normalized declaration, including named `requires` and `ensures` before the body. A change to an exported contract is reviewable even if the implementation is unchanged. Names label clauses, not public types. Unsupported clause syntax fails the inventory; do not remove a proof or waive the gate to obtain a clean report. This comparison checks source declarations, not the truth of a proof.

The trusted `workflow_run` event uses the default branch and is not an automatically required head check. Maintainers must inspect the successful trusted run's `association.json` (status `verified`, exact current PR number/base/head, workflow SHA equal to base), plus `changes.json` and `review.md`. A stale, missing, ambiguous or failed association is not a trusted approval. The candidate could remove/rename/suppress its workflow, so absence of the trusted report is a manual merge blocker, not evidence of compatibility. If the automatic association cannot be made (including fork metadata gaps, or master/head moving during review), rerun via the **Trusted API inventory** Actions workflow on `master` with the exact current PR number and 40-character base/head SHA inputs; do not dispatch from a candidate branch. Verify the trusted workflow source is from the exact reviewed default-branch revision. The initial inventory bootstrap and this trust-event migration need separate maintainer-reviewed ordinary exact zero-API-diff evidence before the new default-branch workflow can trigger. They do not authorize any future candidate source-inventory change without trusted review.

For a proposed API change:

1. Push the ordinary implementation PR and inspect the `api-candidate` and `api-trusted` report artifacts. A missing/stale manifest intentionally fails the check. Unsupported syntax or a missing/excessive tracked source input fails instead of producing a partial inventory.
2. Review `changes.json` and `review.md` against the intended source declarations. Commit the exact canonical `candidate-generated.json` as `tools/api/manifest.json`; do not hand-edit signatures or replace the named initial baseline revision.
3. For an actual diff, add the requested transition file under `tools/api/changes/` named by the base-manifest and candidate-manifest SHA-256 digests, separated by a hyphen, ending in `.json`. Its object has keys `schema_version` (1), `base_manifest_sha256`, `candidate_manifest_sha256`, `classification` (the reported aggregate `additive` or `potentially_breaking`), `issue` (positive GitHub issue number), and `reason` (20–512 nonblank characters explaining the intended change). Prior transition records are immutable; unrelated future records must not be added. If there are no declaration changes, do not add a transition record. Include a [changelog](CHANGELOG.md) entry for changes visible to users. A transition record alone does not establish user impact.
4. Push again. Both applicable exact-revision checks must regenerate and match the proposed snapshot, preserve the approved base manifest and validate the transition record. Verify the trusted run and association artifact as described above; do not use a previous review after either revision changes. Reviewers inspect the base-side change report even when the candidate and proposed snapshot agree, and apply the existing pre-1.0 versioning and changelog/release-note policy. A green check is not release approval or a stability promise.

If a new language form is outside the extractor's supported grammar, extend and review the tool in a separate PR before making that source change. The reviewed base must still be able to regenerate the proposed manifest; an incompatible manifest-schema/inventory migration needs an explicit separate maintainer-reviewed change to the trusted policy, not a candidate-only bypass. Independent historical snapshots are not equivalent to compiler-proved compatibility. The existing pinned proof-enabled CI remains required.

For a measured code-generation issue, the extractor admits only the exact `#[inline(never)]` hint on an unqualified, private free function or inherent method on an exactly resolved Fang struct or enum, with a body, no contracts or other declaration attributes, and unambiguous Rust dialect ancestry without a proof-only helper. This remains limited to the independently reviewed compiler revision `3237c1496bb7566637d2bacf51c67d8c984d4e56`. The hint is excluded from an unchanged public inventory; an API-reachable declaration, public or restricted visibility, trait declarations and trait implementations are not admitted. Because the extractor does not resolve every qualified generic expression, alias or associated constant, a marked identifier in any other non-body production declaration is conservatively refused, including private intermediary declarations. Ordinary function bodies retain the existing inventory scope. Module dialect attributes on the declaration and resolved inherent owner's ancestry must be leading, before any outer declaration attribute, and an inherent implementation containing a hint must not contain any inner attribute. No other inline or cold hint is covered. Review the exact attributed symbol and retain paired hosted performance, proof and native evidence before accepting an optimization. Do not change compiler-wide optimization, fallback or proof settings to obtain a result.

The [documentation workflow](.github/workflows/docs.yml) runs on pull requests and pushes to `master` using GitHub-hosted `ubuntu-24.04`. Use single-line inline links to exact-case tracked file paths. Enclose destinations containing spaces in angle brackets. Destinations can contain balanced parentheses and take an optional quoted or parenthesized title. For fragment targets, use plain ATX headings with or without closing `#` markers.

The checker skips links and headings inside backtick and tilde fences at the top level, in explicitly marked blockquotes, and in a single list item with space-indented continuation lines. It also checks final newlines and trailing whitespace. It does not fetch external links, parse all Markdown syntax, or run the Rattle toolchain. The same workflow checks the [structure of the changelog](docs/VERSIONING.md#changelog).

The [documentation website workflow](.github/workflows/docs-site.yml) builds the Astro/Starlight site on pull requests and publishes successful builds from `master` to GitHub Pages. The site stages the Markdown sources already tracked in this repository; edit those source documents instead of maintaining a second copy under `site/`. Website dependencies are pinned separately from the Rattle toolchain.

On a new PR head, the base-version classifier selects only checks affected by the complete merge-base diff; a docs-only head does not run unrelated code checks. On a linear update, it starts at the event's previous head and looks back at most eight first-parent commits. It compares each candidate directly with the new head. To skip a previously applicable job it requires a unique successful PR workflow run for the candidate, the same PR, repositories, refs and base SHA, and a successful named hosted job in the current attempt. An intermediate skipped job is not evidence; the search may continue to an earlier head. The classification log identifies the reused SHA, run ID and attempt. Missing or conflicting evidence runs applicable jobs instead. Merges, rewritten history, and changes to workflows or classifier policy require fresh checks.

The consumer runs when the root README's single executable Rattle sample changes or cannot be identified. Fang source, proofs, root build inputs and unknown paths trigger exchange and consumer checks. Root tests trigger exchange; consumer tests trigger consumer. Documentation and website checks still run, and the archive is rebuilt and verified for each PR head.

The benchmark workload runs on a pull request only when the [benchmark policy](docs/benchmarks.md#when-to-run-benchmarks) selects its paths or the PR has the `benchmark` label. The author decides whether the label is needed and states the reason in the PR description; the reviewer checks that decision.

A newer push cancels unfinished Rattle, benchmark and archive runs of the same PR. A cancelled run is never reuse evidence.

The [proof cache workflow](.github/workflows/proof-cache.yml) checks the pinned Rattle standard library proofs on `master` and saves the results, keyed by the Rattle commit and Bazel version. Pull request jobs restore that cache but never save one. It contains no Fang results, so each job that runs still checks Fang's own proofs and executes its tests. If the cache is missing, for example after a toolchain update, the job checks the standard library itself and takes about eight minutes longer. Pushes to `master`, tags and manual runs do not restore the cache, so a release always gets a complete proof check.

The [ordinary profiler workflow](.github/workflows/profiler.yml) allows 150 minutes for the full profiler job and 120 minutes for the revision comparison to leave room for cold verification; these are finite runner limits, not expected durations or evidence that cancelled jobs passed.

## Prepare a change

1. Confirm the scope, dependencies and acceptance criteria on the claimed issue. Use the roadmap ID or issue number as the task ID.
2. Create a task branch named `<type>/<task-id>-<description>`. Use `feat`, `fix`, `refactor`, `docs`, `test`, `ci`, `perf`, or `chore` as the type and a short, hyphenated description.
3. Keep the change coherent and preserve unrelated work. Review affected Markdown and update tests, documentation and roadmap entries in the same PR. Changes to capability, public API, configuration or installation must review the root README; review the docs index, status, design, plan, benchmarks and relevant package README as applicable. Distinguish published release behavior from unreleased default-branch features. Leave unfinished tasks unchecked. If no documentation changes are warranted, explain the concrete reason in the PR rather than making blanket edits.
4. Record each [user-visible change](docs/VERSIONING.md#changelog) in the [changelog](CHANGELOG.md) in the same PR. Use `Unreleased` for ordinary PRs and the new numbered section for changes shipping in a release PR. If no entry is needed, state the concrete reason in the PR description.
5. Update the [guarantee and evidence matrix](docs/GUARANTEES.md) in the same contribution when a production contract, supported subset, verification scope or trusted assumption changes. Name the production helper, exact checked contract or test, SHA, target and hosted run/attempt; distinguish functional proofs, safety/typing checks, finite tests and foreign assumptions. If the proposed property cannot be stated or verified, record the gap instead of claiming a proof. Include independent package/tool scope and proof-specific negative tests where applicable.
6. Review the complete diff against the project standards. Exclude secrets, temporary files, unrelated edits, and generated artifacts.

## Write for GitHub Pages

Edit canonical Markdown and link guides from the [documentation index](docs/README.md). Start with the task or result. Break long references into sections that readers can link to directly. Keep existing heading targets when moving material.

For measurements, explain what changed and which conditions stayed fixed. Include the run, revision, units and caveats beside the table. Follow the [figure guide](site/README.md#figures-on-github-pages) to generate charts from the table and illustrate multi-step flows. Readers should understand the result even when images are unavailable.

Review the hosted documentation and website checks. Check narrow screens, both themes, keyboard scrolling and full-size image links when reviewing the rendered site.

## Cite durable evidence

Finished branches are deleted, and GitHub can then remove the commits that only they contained. Documentation must therefore not name a branch, link to one, or cite a commit that only a branch contains. Cite one of these instead:

| To refer to | Cite |
| --- | --- |
| Current files | A relative link |
| Merged code | The commit on `master` or the pull request |
| Released code | The version tag |
| Code of an open or closed pull request | The pull request and the commit. GitHub keeps both after the branch is deleted. |
| Measurements | The workflow run and the issue comment that states revisions, conditions and results |

To cite an experiment that will not be merged:

1. Open a draft pull request from its branch before you publish the result. Write "Do not merge" and the issue number in the description.
2. Close the pull request when the measurement is complete, and delete the branch.
3. Cite the pull request next to the commit, for example ``[#318](https://github.com/hvckfy/Rattle-Fang/pull/318) at `1542cb5` ``.

For a short script or a patch, an issue comment with its full text is enough.

The [documentation workflow](.github/workflows/docs.yml) runs the [reference check](scripts/check-doc-references.py) against the branches, tags and pull requests of this repository. It also accepts the tag of the version that `MODULE.bazel` declares, so a release pull request can link its own tag before publication. It cannot recognize the name of a branch that is already deleted, so reviewers still check for one.

## Submit and merge

1. Commit using [Conventional Commits](https://www.conventionalcommits.org/), such as `docs: clarify the CI baseline`. Push the task branch and open a pull request.
2. Link the issue in the PR description. Use `Closes #123` when merging into `master` completes the issue. Use `Refs #123` for partial work and record what remains on the issue. Include the roadmap ID when applicable. Explain the change and report applicable tests and checks with actual results or reasons they did not run. Run required checks only on approved remote Linux CI.
3. Reviewers verify the documentation-impact statement against the actual change and check claims, limits, links, examples and verification evidence. Request changes when affected Markdown is missing or stale. On the proposed merge result, check the group and section of each entry. An ordinary PR must still list its changes under `Unreleased` if a release landed while it was open. For a release PR, check the new numbered section and confirm that `Unreleased` is empty. Reviewers check the reason for any omission. Merge only after acceptance criteria, required review, and applicable CI checks are satisfied. Never bypass branch protections or force-push shared history. Do not perform other destructive history operations without approval.
4. After each successful merge, verify that the intended changes are present on the default branch. For squash or rebase merges, compare the integrated content or patch rather than relying on commit ancestry.
5. Confirm the task branch has no unique unfinished work and no active dependent branch. Remove the completed local and remote task branches and their clean worktrees, prune stale Git references and worktree registrations, and fast-forward the local default branch. Preserve uncommitted, unique, user-created, and active work; never force cleanup or discard work that has not been verified.

The optional [`rattle_process` checkout](README.md#optional-external-process-library-checkout) is an independent Git submodule. Review the exact upstream URL, gitlink commit and documented pin together whenever it changes. Ordinary Fang CI does not initialize or execute it; verify its own upstream evidence separately. The canonical source archive remains a superproject archive and does not fetch or include submodule contents.

## Reproduce the source release

The [v0.1.0 release](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0) is published and independently reproduced; [status](docs/STATUS.md#release-and-installation) links the exact runs. The [source release workflow](.github/workflows/release.yml) packages tracked source at a single commit, including the [Apache License 2.0](LICENSE), not a compiler, executable, or registry module. The two assets for a canonical `X.Y.Z` release are `fang-vX.Y.Z.tar.gz` and `SHA256SUMS`, distinct from GitHub's automatic source downloads. The generalized workflow requires the tag `vX.Y.Z` to match the one canonical version in the root `MODULE.bazel`. It published [v0.2.0](https://github.com/hvckfy/Rattle-Fang/actions/runs/51397670093) and [v0.2.1](https://github.com/hvckfy/Rattle-Fang/actions/runs/53036207292). Independent reproduction of their published assets is pending. Future releases follow the [issue gates](PLAN.md#release-milestones). Tag protection must apply to the actual new tag. Never recreate a published tag.

1. **Before tagging:** every pull request runs `package` and `reproduce` on separate GitHub-hosted `ubuntu-24.04` runners against the PR head commit. The archive includes tracked documentation and commit metadata, so even a prose-only change needs a new archive. Both jobs use the [packaging script](scripts/package-source.sh): `git archive` uses commit metadata with a fixed prefix and tar mode mask, then `gzip -n -6` omits compressor timestamp and filename. `sha256sum` records the archive digest and basename; the workflow summary records Git, gzip, tar and SHA-256 tool versions.
2. **Publish a future version:** after meeting the milestone requirements, verified authorization, review and applicable checks, verify an active repository rule restricts creation of the target tag to an authorized publisher and prevents updates or deletion, including bypasses. The maintainer pushes a new lightweight tag pointing directly to the reviewed master commit, whose module version matches that tag. Do not move or recreate tags. The push rebuilds and compares both files and tests the extracted candidate before a separate release job creates the GitHub release. Only that job can write; it neither checks out source nor executes the archive.
3. **Reproduce after publication:** request a read-only run with `gh workflow run release.yml --repo hvckfy/Rattle-Fang --ref v0.1.0`. Use the intended published tag instead when reproducing a later release. This dispatches remote hosted verification only. Require `package` and `reproduce` to pass and `publish` to be skipped. The reproduction job compares both regenerated files byte for byte with the published assets and records the archive SHA-256. Do not build, package, or validate locally.

## Release readiness

Record the evidence for the exact release commit in its pull request. Complete the pre-publication checks before tagging and the independent reproduction after publication.

- [ ] **After publication**, rebuild the source archive and checksum from the tag on GitHub-hosted Linux. Verify that this separate run matches both published assets byte for byte.
- [ ] Confirm that `MODULE.bazel` declares the version that the tag names without its `v`, and that the change since the previous release follows the [versioning policy](docs/VERSIONING.md). Record the exact Rattle revision and Bazel version in the release pull request.
- [ ] Rename `Unreleased` in the [changelog](CHANGELOG.md) to the version, add its [release line](docs/VERSIONING.md#changelog), pin its source links to the tag and start an empty `Unreleased`. Check the release link, Rattle revision and Bazel version against the proposed tag and exact source. Compare the section with the merged pull requests and the source changes since the previous release, including the release PR itself. Confirm that it lists every user-visible change.
- [ ] Review the README, getting-started guide, design/API reference, status, and documentation website for claims that match the verified implementation; identify the API as unstable until the roadmap permits a stability claim.
- [ ] List supported behavior, concrete limits, and known gaps for request framing, connection reuse, concurrency, shutdown, security boundaries, and unsupported transports. Do not imply production readiness, unsupported HTTP/2, reusable HTTPS, WSS, or arbitrary asynchronous I/O. Distinguish the separately verified buffered HTTPS pilot and optional outbound TLS from core behavior.
- [ ] Confirm interoperability with the tested independent HTTP client and exact HTTP/1 request/response cases; state untested clients and protocols as limitations.
- [ ] Require the named proof-enabled root, exchange, consumer, documentation, package, and extracted-archive checks to pass on the release commit.
- [ ] Build and run every example presented as verified documentation using the hosted consumer or example checks; remove or clearly label any example that cannot be executed.
- [ ] If performance results are published, link the exact benchmark run and artifacts and retain the workload, runner configuration, repeated measurements, variance, and limitations. Do not use shared-runner performance as an unverified release gate.
- [ ] Verify the repository's required tag-protection rule and authorized publisher before enabling release publication.

The checks run from the extracted archive: documentation fixtures and links, protocol and loopback exchange tests, the separate consumer build, routing and middleware checks, and the health example. See the [toolchain pins and proof settings](docs/STATUS.md#rattle-baseline). A matching archive alone does not establish that these checks passed.

Publication requires the tag protection described above; workflow checks alone cannot close a race between checking a tag and creating a release. [GitHub CLI creates a draft, uploads assets, then publishes](https://cli.github.com/manual/gh_release_create); these steps are not atomic. The workflow refuses any existing release or draft and never edits, deletes, or overwrites release assets.

If publication fails, do not immediately rerun the tag workflow. Inspect the event commit, protected tag target, run logs, and release state, including drafts. A draft is not published: an authorized maintainer may publish it through GitHub only after confirming that it is for the intended protected version tag, both assets exactly match the successful `package`/`reproduce` artifact for the tagged commit, and the tag still points to that commit. If the draft is incomplete or cannot be verified, leave it unpublished and stop; do not delete it or move/recreate the tag as an automated retry. A published release must be checked with the documented manual reproduction workflow, not by rerunning the tag push.
