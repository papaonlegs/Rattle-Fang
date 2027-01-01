# Versions and compatibility

Fang's first release, [v0.1.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.1.0), is published and independently reproduced, and its API is not stable. This page defines what a Fang version promises, so that every release can be judged against the same rules. The [release milestones](../PLAN.md#release-milestones) record the gates for each version. The [changelog](../CHANGELOG.md) lists what changed in each version. The policy itself is tracked in [#222](https://github.com/hvckfy/Rattle-Fang/issues/222). The separate API inventory is tracked by [#417](https://github.com/hvckfy/Rattle-Fang/issues/417).

## Version numbers

A Fang version has the form `MAJOR.MINOR.PATCH`. The `module` call in [`MODULE.bazel`](../MODULE.bazel) declares the version of the source, and a release tag is `v` followed by that version, such as `v0.1.0`. The tag points to the reviewed commit on `master` and is never moved, recreated or deleted; see [the release procedure](../CONTRIBUTING.md#reproduce-the-source-release).

Before 1.0:

- A minor version, such as `0.2.0` after `0.1.x`, may break the public API and documented behavior.
- A patch version, such as `0.1.1` after `0.1.0`, is meant to fix defects without breaking code that compiled against the previous patch. The release notes and the [changelog](../CHANGELOG.md) name any exception, such as a security fix.
- An item can be removed without a deprecation period, so read the changelog section of each minor version.
- A minor version may add variants to public enums, such as `Status` and `ApplicationError`, so an exhaustive `match` can stop compiling. A patch version adds none. The one exception is [v0.2.1](#v021-accumulated-changes).

**Planned:** 1.0 requires the [v1.0.0 milestone](../PLAN.md#release-milestones): the readiness checks of [#292](https://github.com/hvckfy/Rattle-Fang/issues/292), the Fang Contracts coverage of [#297](https://github.com/hvckfy/Rattle-Fang/issues/297), [#222](https://github.com/hvckfy/Rattle-Fang/issues/222), and explicit maintainer approval of the supported surface. From 1.0, versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html) for that **supported surface**: the public API that the 1.0 documentation selects and lists as supported. It does not automatically include every export of the crate root, APIs documented as experimental, `fang::testing`, or the independently versioned optional packages, which state their own versioning. Within the supported surface:

- Only a major version may break the API or documented behavior.
- A minor version marks an item deprecated before a later major version removes it.
- Adding a variant to a public enum breaks exhaustive matches, so it needs a major version unless the enum is documented as extensible. An extensible enum's documentation would say so and require a wildcard arm in every `match`; only such an enum could gain variants in a minor version. Fang has no extensible enums yet.
- A change of the pinned Rattle revision or Bazel version that breaks a supported consumer is a breaking change as well, and needs a major version.

## Public API

Before 1.0, the rules above apply to what the root of the `fang` crate exports, with its documented behavior. The 1.0 supported surface will be selected from these:

- application and routing setup: `App`, `BoundApp`, `RouterBuilder`, `RouteGroup`, `Router` and `Route`;
- requests and responses: `Request`, `Response`, `Status`, the body, JSON, form and input types, and `StreamWriter`;
- middleware and errors: `Middleware`, `ContextMiddleware`, `ContextPostMiddleware`, `ContextLayer`, `RequestValues`, `ApplicationError`, `RequestError`, `ErrorHandlers` and their policies;
- servers and policies: `Server`, `ServerConfig`, `ConcurrentConfig`, `Cors`, `ReferrerPolicy`, `TrustedProxies` and the WebSocket types;
- the HTTP status codes, header fields and framing that the [design reference](DESIGN.md) documents for each feature.

The documented guarantees are the behavior above. These are implementation details or defaults that are expressly allowed to vary, and any version may change them:

- the text of error labels, `io::Error` messages, reason phrases and the bodies of fixed error responses;
- timing: polling intervals, scheduling, worker hand-offs and throughput or latency;
- defaults, such as body caps, timeouts, the listen backlog and the number of requests per connection, when an application does not set them;
- anything not exported from the crate root, including module paths of the source files;
- `fang::testing`, which stays unstable.

## Current experimental API inventory

The source-only [public API inventory](../tools/api/public_api.py) records the current, experimental pre-1.0 declaration surface. Its initial named baseline is commit [91fe99fe](https://github.com/hvckfy/Rattle-Fang/commit/91fe99fe7cb911741f12cbcf7b6196cd09534f54) with pinned Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1. The checked-in canonical [manifest](../tools/api/manifest.json) is compared and regenerated from exact source revisions. The [hosted bootstrap artifact](https://github.com/hvckfy/Rattle-Fang/actions/runs/51327210567/artifacts/17660705674) at extractor revision `6cbe30a9dc94eb3f7458a62a6a782b9581506ff6` generated byte-identical base and candidate manifests: 437 declaration records for 73 root exposures and their members/explicit implementations, SHA-256 `f740d90d663b85b20d9d5cd6f5994719d9b28aec3d45e669e5ed8f7dba740cbf`. It is not the eventual 1.0 supported set.

At that pinned Rattle revision, the [compiler command list](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/cli/src/arguments.rt) exposes an internal dependency interface and a macro expansion view, not a supported public-API listing. [Interface serialization](https://github.com/anthropics/rattle/blob/3237c1496bb7566637d2bacf51c67d8c984d4e56/rattle/compiler/cli/src/steps.rt) writes the compiler's internal binary format. Fang does not decode that internal format or invoke a compiler in this lightweight check.

The bounded source extractor walks declared root-crate modules, follows explicit named reexports and lexical imports, and records normalized declaration tokens for direct exports and locally reachable declaration types. It includes public free functions/constants/types, named and tuple public fields, opaque/private-field shape, enum variants and their payloads/order, public methods and generic bounds, explicit trait declarations/implementations, and known derive attributes. It preserves literal and signature token spellings but ignores comments, ordinary layout and executable function bodies. Referenced local declarations and explicitly used imported paths are included so a changed binding can be reviewable even if a signature retains its spelling. Private body behavior, compiler-generated derive method details, automatic trait or layout changes, and semantic equivalence are outside its scope; it is not a full Rattle compiler, formal contract verification or a substitute for proof-enabled consumer tests.

All root exports remain experimental before 1.0. The inventory labels the documented experimental cleartext HTTP/2 and buffered-transport declarations separately, and `fang::testing` remains explicitly unstable. It includes the root transport seam and methods, but not the independently versioned optional modules under `packages/`. A reachable declaration behind an alias or return type is marked as such, rather than advertised as a separately importable root name. No entry implies future 1.0 coverage.

The current extractor supports the named declaration and import forms actually used by Fang. A nonpublic nested module with an explicit initial `#![dialect(Rattle)]` with no second or conflicting dialect attribute may contain the narrow `ghost { from Rattle.or.Prim.Path use Name };` import subset and, after such an import, private named ghost fields, the exact `derive(Drop)` attribute, and `partial`/`unconfined` proof attributes. Ghost fields are not runtime storage or Rust imports. An exported or indirectly reachable declaration from this proof-helper envelope fails closed rather than losing public proof bindings or invariants. Other ghost forms remain unsupported; the ordinary proof, lint and trusted API review policies are unchanged. Test-only declarations are excluded explicitly; unknown declaration forms, non-test conditional attributes, unsupported macros/derives, wildcard or external public reexports, unrecognized module paths, malformed delimiters and stale manifests fail closed. Changes in declaration origin or explicit lexical bindings are conservatively reviewable even if semantically equivalent. It cannot resolve every compiler-inferred or associated-type binding, infer overload resolution from a body, or establish that a change classified additive cannot break a consumer. The recognized Rattle compiler and setup-action pin declarations in the baseline, exchange and release workflows must agree; the pinned Bazel version is included. This is a conservative source declaration check, not an interpretation of arbitrary YAML or a claim that every possible workflow execution used that toolchain. Normal proof/release/consumer gates are unchanged.

The [API inventory workflow](../.github/workflows/api-inventory.yml) reports added, removed and changed declaration keys, including fields, variants, associated items, methods and signatures, and marks removals, changed declarations, added field/variant/trait obligations and toolchain changes as potentially breaking. Additive is only a conservative declaration classification. The independent [trusted API workflow](../.github/workflows/api-trusted-review.yml) runs on the reviewed default branch after an ordinary candidate PR workflow completes. It resolves the exact live PR through read-only GitHub metadata, verifies the fetched candidate objects and revalidates the current base/head after inventory generation; it never consumes candidate artifacts or executes candidate scripts. Its exact-revision association and inventory reports are a manual maintainer merge gate, not a head-associated automatically required check. A missing, stale or ambiguous association requires review or an exact manual dispatch on master. No repository ruleset or event-policy permission is changed. Each actual change requires a checked-in, explicit transition record for the old and new manifest digests, with issue, classification and rationale; see [the contributor procedure](../CONTRIBUTING.md#review-a-public-api-change). The record makes intent visible, not automatically approved. Maintainers still decide whether the pre-1.0 policy permits the difference, which release should contain it, and what the release notes must say.

## Toolchain

Each Fang version builds with one exact Rattle revision and one Bazel version. The revision is the one the [Rattle baseline](STATUS.md#rattle-baseline) records at the tagged commit, and the Bazel version is in [`.bazelversion`](../.bazelversion). The [changelog](../CHANGELOG.md) names both for each version. Moving to another Rattle revision needs at least a new minor version before 1.0, even when the Fang API stays the same, because a new toolchain can reject code that compiled before. After 1.0, a toolchain change that breaks supported consumers is a breaking change, as above.

## v0.2.1 accumulated changes

[Fang v0.2.1](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.1) is an experimental, source-only release for Linux with the toolchain of v0.2.0: Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel `9.3.1`. It collects the changes since v0.2.0 and completes no later milestone: encrypted HTTP/2 stays with v0.3.0. The [changelog](../CHANGELOG.md) lists every change. The [release status](STATUS.md#release-and-installation) records publication and reproduction.

This patch version is an exception to the rules above, because an upgrade from v0.2.0 can require changes to code or build files:

- **Core:** `Status` has the new variant `PartialContent`. Add an arm for it, or a `_` arm, to each `match` that lists every status.
- **OpenSSL packages:** `fang_tls_openssl`, `fang_https_openssl`, `fang_crypto`, `fang_postgres_secure`, `fang_redis_tls` and `fang_nats_tls` select OpenSSL through `fang_openssl_backend`. Add a direct `bazel_dep` on that module, with an override from the same Fang revision. The default builds OpenSSL 3.5.10 from source; see [the backend reference](../packages/fang-openssl-backend/README.md).
- **PostgreSQL:** `fang_postgres` decodes a UUID column as `Field::Uuid` instead of `Field::Raw`. `Type`, `Parameter` and `Field` have the new variant `Uuid`.
- **Profiler:** a `Sample` of `fang_prof` borrows its meter, so code that stores one must carry its lifetime.

These optional packages still declare version 0.1.0. Take them from the same Fang tag as the core, because their version does not show the change.

## v0.2.0 service foundations

[Fang v0.2.0](https://github.com/hvckfy/Rattle-Fang/releases/tag/v0.2.0) is an experimental, source-only release for Linux with Rattle `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel `9.3.1`. Its [milestone](../PLAN.md#version-gates) covers:

- [Bounded HTTPS](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/packages/fang-https-openssl/README.md) outside the core: one buffered HTTP/1 exchange by default, or 2–100 sequential exchanges per TLS connection when configured. Waiting on an idle TLS connection still occupies a caller worker.
- [Owned continuations](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/docs/ASYNC_HANDLERS.md) in the fixed concurrent server: a timer or an already-open readable TCP stream can release a worker while a bounded response waits. Arbitrary blocking handlers do not become asynchronous.
- Optional [PostgreSQL](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/packages/fang-postgres/README.md), [Redis/Valkey](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/packages/fang-redis/README.md) and [NATS/JetStream](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/packages/fang-nats/README.md) modules. The default framework build does not acquire a database, messaging or OpenSSL dependency. Each module keeps its own version and documents its transport limits.
- Opt-in [profiling](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/tools/fang-prof/README.md) and [WebSocket comparison fixtures](https://github.com/hvckfy/Rattle-Fang/blob/v0.2.0/benchmarks/websocket/README.md). Their measurements are workload-specific, not a production performance guarantee.

This is not a stable-API or production-readiness declaration. The [status reference](STATUS.md#verified-current-features-on-master) distinguishes implemented behavior from experimental pilots. The [tag workflow](https://github.com/hvckfy/Rattle-Fang/actions/runs/51397670093) published the source archive and manifest. Independent reproduction of those assets remains a separate acceptance check. The unofficial community registry does not list 0.2.0. [Installation](GETTING_STARTED.md#installation) describes the archive and the registry separately.

## Release artefacts

The canonical release is the GitHub source release: the protected tag, the source archive and the `SHA256SUMS` manifest that the [source release workflow](../.github/workflows/release.yml) builds and reproduces from the tag. It contains no compiler or executable. Publication is the maintainer's release gate, defined in the [release milestones](../PLAN.md#release-milestones): protected tags (verified in #120), a verified candidate on `master` and a reproduced source archive come first. A project that depends on a release can pin the archive by its SHA-256 digest.

The source archive is a snapshot of the Fang superproject, not a recursive checkout. An archive of a commit that records the `rattle_process` submodule includes the submodule declaration and [documented optional checkout pin](../README.md#optional-external-process-library-checkout), but not the independently maintained source contents of that submodule. The published `v0.2.0` predates the submodule, so its archive has neither the declaration nor the pin. This does not change Fang's default build or published registry dependency.

Registries are a separate distribution channel. Fang 0.1.0 is the only version listed in the unofficial community Rattle Registry ([source metadata](https://rattle.onle.gs/modules/fang/0.1.0/source.json), added by [registry PR #106](https://github.com/papaonlegs/rattle-registry/pull/106)); the entry points to the GitHub release archive and pins its SHA-256 digest. The registry is maintained outside this repository, is not a prerequisite for a release, and does not change what a version promises. It does not provide Rattle itself: a consumer still pins the Rattle toolchain with a module override at the revision that the release names. [Installation](GETTING_STARTED.md#installation) shows the registry configuration and the toolchain override.

## Changelog

The [changelog](../CHANGELOG.md) lists the user-visible changes of each version, newest first. Its `Unreleased` section holds the changes on `master` that have yet to move into a numbered section. Use `Unreleased` for ordinary pull requests. A release pull request records its own changes in the new numbered section. The following changes require an entry.

- a new, removed or renamed crate-root export, or a change to its signature, contract clauses, fields, variants or trait obligations
- documented behavior, such as status codes, header fields, framing, connection handling, limits, defaults, error classes, documented error text and timing
- a defect that an application or a client could observe, or a security fix
- the pinned Rattle revision or Bazel version
- the release artefacts or the installation procedure
- the rules on this page for version numbers, the public API, the toolchain, the release artefacts, the changelog or upgrading
- a new optional module under `packages/` or `tools/` that a user can depend on or run, or a change in what its user can do or must provide, such as the required version of `fang`

A difference confined to an internal origin path, a binding record or the setup action can require an [API transition record](#current-experimental-api-inventory) without changing the user-facing interface.

Tests, proofs, benchmarks, CI and documentation that change none of these need no entry. Neither do the consumer, example and fixture modules of a package, a build or verification pilot that offers nothing to depend on or run, or a tool that only this repository's CI runs, such as the API inventory. A change in verification scope alone belongs in the [guarantee and evidence matrix](GUARANTEES.md). The pull request description says which case applies, and the reviewer checks it.

Write one present-tense entry per `- ` list item under a group heading. Indent continuations by at least two spaces. An entry can start with a code fence or put it on a continuation line indented by two spaces. Indent the closing fence by two spaces. Keep related entries together by module or public item. Name the exact public items, link the reference documentation or pull request and describe the difference from the previous version. If the same item changes again while its entry is under `Unreleased`, update that entry. After the release pull request merges, record subsequent changes under `Unreleased`. Choose one group per entry.

| Group | Contents |
| --- | --- |
| Breaking changes | A change to the public API or to its documented behavior that can require a change in code, configuration or a deployment that worked with the previous version. Explain the migration and identify any security effect. Include removals. This group takes precedence for breaking changes to Fang. |
| Added | New public items, facilities and policies that leave existing uses unchanged. |
| Changed | Nonbreaking changes to existing behavior, toolchain, release artifacts, installation or policy. Include changes to defaults, error text and timing that [any version may change](#public-api). |
| Deprecated | Items that a later version removes. |
| Fixed | Corrected defects without a security effect. |
| Security | Fixes with a security effect. |
| Optional packages and tools | All changes to the optional packages and tools, which do not share the version of the `fang` module. An entry names the module and its declared version (or the absence of one), and says when a change is breaking or a security fix. |

A release pull request renames `Unreleased` to the new version and starts an empty `Unreleased` above it. For example, if the release pull request updates the Fang version required by an optional module, record that requirement in the numbered section. Copy the single release line from the previous version using the new version, the canonical Fang release URL and the exact Rattle and Bazel pins from the proposed release. Link repository files in released entries to that version’s tag. The heading and links describe the proposed release. The tag and release page can still be pending. Verify publication and independent reproduction separately in [release status](STATUS.md#release-and-installation). Change a published section only to correct an error.

The [documentation workflow](../.github/workflows/docs.yml) runs the [structure check](../scripts/check-changelog.py) on PRs and pushes to `master`. It validates section and group order, canonical versions, release line format and the newest version against `MODULE.bazel`. It requires both backfilled sections, `0.1.0` and `0.2.0`, with their original toolchain pins. It works offline. Reviewers check that every published section remains present, including later versions, and verify entry completeness, group choice and future toolchain values. The tag workflow checks the module version independently and does not run this changelog check.

## Upgrading

Pin a release tag or an exact commit, together with the archive digest, and use the Rattle revision and Bazel version that it names. Before 1.0, read the [changelog](../CHANGELOG.md) section of every version you cross, starting with its breaking changes, and expect to change code. Run your own tests with the new version before you deploy it.

## Planned

- Independently reproduce the published assets of `v0.2.0`, as tracked in [#255](https://github.com/hvckfy/Rattle-Fang/issues/255), and of `v0.2.1`. The [release status](STATUS.md#release-and-installation) records publication and reproduction separately.
