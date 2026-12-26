# OpenAPI description evaluation

For [#219](https://github.com/hvckfy/Rattle-Fang/issues/219), prefer an **external, application-authored OpenAPI document checked with consumer tests** for now. Fang does not expose a complete public route inventory or handler type reflection. An automatic description would otherwise look authoritative while omitting application schemas, validation, errors and security.

The [independent catalogue consumer](../tests/openapi/fixture.rt) compares this approach with explicit operation descriptions kept beside the registration calls. The [external JSON document](../tests/openapi/openapi.json) is written separately. The [evaluation checker](../tests/openapi/check.py) projects method and path labels, checks the external document against the actual finite registration and dispatch receipt, then compares it with the co-located descriptions. The [hosted evaluation workflow](../.github/workflows/openapi-evaluation.yml) is the verification path; source review or synthetic fixtures alone are not evidence of a compiled run.

There is no new runtime API, route enumeration, request-path generator, change to default request-log behavior, generated package or documentation endpoint. Neither description is served by Fang.

## What registration can tell us

| Information | What the application still supplies |
| --- | --- |
| The exact, case-sensitive method and direct absolute pattern passed to a successful registration. | Stable operation ID, purpose, documentation text and tags. |
| A whole path segment such as `:id` can become `{id}` within an explicitly supported syntax. The capture name is known and the path parameter must be required. | The parameter type, accepted spelling and application bounds; query, cookie and other input rules. |
| A sampled actual compiled-route match reports the registered method and pattern, not the incoming path. | Request and response types, media types, expected statuses, error shapes and cross-field or domain validation. |
| The fixture checks selected wire responses and their actual dispatch labels. | Authorization, authentication, rate limiting, middleware effects, untested error cases and any promised behavior outside those samples. |

The chosen document edition is [OpenAPI 3.1.0](https://spec.openapis.org/oas/v3.1.0.html), not an implicit promise of all OpenAPI editions or JSON Schema features. Its path template names must correspond to required path parameters; template paths with identical structure but different capture names are not distinct operations.

The consumer owns its small registration helper. It records an entry only after the actual `App::route` call succeeds, rejects a duplicate shape through Fang's real builder, and finishes the actual compiled router. The existing opt-in [request-log label](../src/request_log.rt) then independently observes the winning registered method and pattern during in-process exchanges. The receipt contains those labels, the explicitly authored operation descriptions, sampled status codes and successful synthetic JSON bodies. It contains no incoming URL, header, token or body. The separate wire checks distinguish a transmitted response from the log's draft status.

This is not arbitrary application reflection. It verifies the complete registered roster of this fixture, whose only registrations go through the helper, with a successful probe for each operation. It cannot discover a route that another application registers directly, bypasses the helper or never exercises. The existing log is a matched-dispatch observer, not an enumeration API, and it is enabled only in this test.

## Compare the two approaches

The example has three operations: read a numeric catalogue item, read one through a competing literal path, and calculate a bounded hold quote. The quote accepts typed JSON and a synthetic test header. Nothing is persisted.

| Operation | Exact registered Fang pattern | OpenAPI projection |
| --- | --- | --- |
| Read an item | `GET /v1/books/:id` | `get /v1/books/{id}` |
| Read featured item | `GET /v1/books/featured` | `get /v1/books/featured` |
| Calculate a hold quote | `POST /v1/books/:id/hold-quote` | `post /v1/books/{id}/hold-quote` |

The literal route wins against the parameter route. The probes check valid typed data, malformed or out-of-range values, absent and duplicated synthetic headers, the quote response, method-not-allowed (including no implicit HEAD) and not-found. The header demonstrates that a security description has to be provided and tested by the application; the fixed synthetic value is not a real credential or a production authentication mechanism.

- Co-located declarations keep an operation's description next to its registration. Only the supported method and template projection are automatic. The application still writes the operation's schema, status, security and document-level declarations; these can drift from a changed handler. The resulting JSON is emitted by the checker outside request handling, only as evaluation evidence.
- An external document gives those same manually supplied values a normal OpenAPI shape, without adding descriptions to handler registration or changing Fang. The same fixture can compare the registered operations, actual sampled route labels, statuses and simple success-body shapes against it.
- Both approaches can be wrong in the same way: agreement and finite tests are not proof that every response, authorization decision or application input satisfies the document. For this consumer, co-location removes little manual work and adds another place to encode it. Keep the external document as the recommended source and test coverage; do not make a public generator out of this comparison.

## Supported test profile and limitations

This is a small, deliberately refusing evaluation checker, not a conformant general OpenAPI or JSON Schema validator. It checks JSON documents and accepts only the fixture's GET and POST direct paths, bounded ASCII literal segments and distinct whole-segment parameters, a small object/integer/Boolean schema profile, JSON success bodies and the explicitly described synthetic header scheme. It rejects unsupported or ambiguous shapes instead of silently approximating them. It does not infer nonstandard method names or HEAD/OPTIONS, erase wildcards, translate escaped/empty/dot segments, expand groups or mounts, support WebSocket upgrades or streaming as ordinary JSON, resolve references, follow remote URLs, implement schema composition or validate arbitrary security schemes. A different application would need an extended, separately reviewed checker or a real general validator.

The declared numeric schemas, required properties and explicit response statuses are tested only for selected cases. Both parameter routes explicitly declare the catalogue's manually reviewed integer range 1–999; the checker compares the successful GET and POST response IDs to the fixed inputs 8 and 7, and checks rejection of 0 and `x` against the GET failure probes. The routes share the same application input helper. Four controls deliberately change both description sources together, so agreement alone cannot hide a numeric path-policy defect. A JSON Schema integer is not a full specification of every lexical form the handler's decoder accepts. Other framework or internal errors are intentionally outside the tested operation status set, with a descriptive default response rather than an invented body schema. No full response/metadata/ownership contract, actual authorization correctness, client generation or protocol-conformance theorem follows from this evaluation.

This choice needs no new packages, validator dependency, FFI or reflection. If a later decision accepts a real generator, review an exact supported OpenAPI edition and a maintained independent validator version with its license, integrity and dependencies first, and request approval for its CI-only use. Deterministic native OpenAPI client/server code generation remains [#383](https://github.com/hvckfy/Rattle-Fang/issues/383); it must not be presented as complete by this evaluation.

## Hosted evidence

The standalone module in [tests/openapi](../tests/openapi/MODULE.bazel) depends on the checkout of Fang and the same pinned Rattle/Bazel toolchain. It does not change the root target or existing downstream consumer. The dedicated workflow first runs token-free finite description and graph controls, builds the actual independent evaluation executable with fallback disabled, binds the selected application theorem and verdict, their separate cache-tree outputs, the pinned compiler and checked logic/hash inputs, and the same theorem and verdict artifact IDs through their consumers. The pinned source and application theorem are required as final positional selectors, not merely present somewhere in an argument list. It verifies the actual installed and configured compiler hashes, materialized theorem identity and byte-identical verdict/publication files before running the in-process probes and comparing descriptions. This selected application graph check does not replace the complete root theorem or trusted verification gates.

Actual hosted acceptance requires three successful registrations, one refused duplicate shape, nine matched samples and two unmatched samples, successful literal precedence and typed/header-policy probes, sample status and success-body checks, deterministic canonical JSON equality (object order and whitespace ignored, array order preserved), an equivalent registration-record reorder, all 42 finite negative description controls and 37 selected graph controls, and the retained exact source/head/base, compiler, application theorem, native image and graph digests. The evidence artifact contains only the finite receipt, canonical co-located JSON and scrubbed report; neither raw graph commands nor incoming request data are uploaded. An absent, failed or unexpected sample does not count as a checked operation. No test result or measured performance improvement is claimed from the source candidate.

After actual hosted evidence and independent review, the external checked document is the recommendation for closing the evaluation issue. Wider schema admission, automatic description generation and client/server codegen remain separate work.
