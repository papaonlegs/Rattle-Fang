# Fang OpenAPI generator

Generate native Rattle model declarations from a bounded [OpenAPI 3.2.0](https://spec.openapis.org/oas/v3.2.0.html) JSON profile. Opt in separately to generate request and response declarations for one to eight literal GET or POST operations, either in one single-method profile or together in the mixed profile. The codec profile generates bounded JSON encode and decode methods for closed models with scalar fields, acyclic local model references and explicitly bounded one-dimensional arrays of either. The combined profile produces the literal operation declarations and model codecs from one document. Separate buffered adapter profiles convert existing Fang requests and typed response bodies without generating routing or application code; an opt-in extension reads bounded scalar query parameters on fixed GET paths, and a separate profile reads required typed path captures already bound by Fang. Opt-in outbound profiles prepare fixed request drafts (with bounded scalar query parameters in the query profile or bounded scalar path values in the fixed-template profile) and decode already supplied, fully consumed fixed-length responses using the existing optional HTTP client module. The shared buffered-operation family accepts the same bounded path and query scalar declarations from one document, including bounded bare arrays of existing closed object models as POST request and JSON 200 response bodies, or the explicit empty 200 response contract, and selects server or client output. No mode generates a handler or HTTP exchange, and no mode claims general OpenAPI or JSON Schema instance validation. Fang itself does not depend on the tool. [#383](https://github.com/hvckfy/Rattle-Fang/issues/383) tracks broader generation.

## Generate types

Build the tool on the pinned hosted Linux toolchain from this directory. The generator uses Fang's existing bounded `JsonTree` input API and the pinned Rattle standard library. Model-only and declaration-only literal operation modes need only Rattle's standard library. All opt-in codec modes additionally use the existing Fang JSON APIs. The buffered server adapter modes also use the public `Request`, `Response` and, for query and path captures, the existing `TextValue` conversions from that same Fang module. Only the outbound adapter modes additionally require the existing optional [`fang_http_client`](../../packages/fang-http-client/README.md) module in the generated library. The generator itself and the declaration, codec and buffered server modes do not depend on that module.

```sh
bazel build //:fang_openapi_codegen
bazel-bin/fang_openapi_codegen < example/schema.json > models.rt
```

The tool reads one complete JSON document from standard input. It writes one source document to standard output only after validation, reference resolution and complete bounded rendering. It never interprets schema names or references as file paths, fetches network resources, or executes generated source. Refusal exits with status 1, prints a fixed diagnostic to standard error and writes no source bytes. Shell output redirection itself can create or truncate a file before the tool runs; do not overwrite a working generated file until generation succeeds.

The [sample schema](example/schema.json) generates the separately authored [expected source](example/expected.rt.txt). The [consumer](example/consumer.rt) constructs the generated types. The following profile is intentionally smaller than an API description with operations:

```json
{
  "openapi": "3.2.0",
  "info": {"title": "Models", "version": "1"},
  "paths": {},
  "components": {"schemas": {"Item": {
    "type": "object",
    "additionalProperties": false,
    "properties": {"id": {"type": "integer", "format": "int64"}},
    "required": ["id"]
  }}}
}
```

It emits `Model_Item` with `pub f_id: i64`. Every schema/property identifier gets a fixed `Model_`/`f_` prefix, retaining case and original ASCII identifier spelling. Top-level models and their fields are emitted in ascending ASCII byte order, independently of object member order. In the default mode, no paths, timestamps or descriptions enter the source.

## Supported schema profile

- The root contains exactly `openapi`, `info`, `paths` and `components`. Only version `3.2.0` is accepted. `info` contains its nonempty `title` and `version`; `components` contains only a nonempty `schemas` map. By default `paths` must be empty. Use `--literal-get`, `--literal-post` or `--literal-operations` to admit the respective operation profile below. The `--json-codecs` profile requires empty `paths` and closed models of supported scalars, acyclic local model references and explicitly bounded arrays of either, as described below. The `--literal-json-codecs`, `--literal-buffered-adapters`, `--literal-buffered-client-adapters`, `--literal-buffered-query-adapters` and `--literal-buffered-query-client-adapters` profiles admit a nonempty mixed literal operation map and require the same codec grammar for every component. Within those literal profiles, only the two query profiles additionally admit a bounded set of scalar query parameter declarations on literal GET operations. The separate `--templated-buffered-adapters` and `--templated-buffered-client-adapters` profiles admit a bounded set of whole-segment path placeholders with required scalar declarations and the same model codec grammar. The shared `--buffered-operation-adapters=server|client` family admits the union of these existing shapes, including path captures and query fields together on GET, bounded bare model-array POST and JSON 200 bodies, and an explicit description-only empty 200 response. In every mode, unsupported members at every level are refused rather than ignored.
- Each named component is a closed object schema: `type: object`, `properties`, explicit `additionalProperties: false`, and an optional `required` array. The repeated names in `required` must be distinct declared properties. Unlisted properties become `Option<T>`; required properties become `T`. An empty property map is allowed.
- A property schema has one supported scalar type, a homogeneous array with `items`, or a sole `$ref` with the exact literal `#/components/schemas/Name` syntax. All referenced models must exist; cycles, escaped pointer names, external references, reference siblings, inline object types and other schema features are refused. In declaration-only profiles, arrays may hold other arrays, scalar values or named models; codec arrays have the narrower bounded grammar below.
- Literal `type: string` maps to `String`, `type: boolean` to `bool`, and `type: integer` with explicit `format: int32` or `format: int64` to `i32` or `i64`. This is a declared representation choice, not a validation claim about JSON Schema's unbounded integer domain or format annotations. Arrays map to `Vec<T>`. There is no null-union, numeric rounding, polymorphism, enum or default-value implementation. Unknown keywords and unsupported types are refused.
- Documents use the existing complete JSON parser. Object keys must use literal ASCII spelling, not backslash escapes; every object in the supported grammar has unique keys and a fixed allowed member set or validated identifier map. Schema type words, format words and reference strings also use literal spelling. The `info` strings may contain decoded Unicode and JSON escapes because they are not emitted. Whitespace is accepted. This is not a general JSON canonicalization algorithm.

| Limit | Value |
| --- | ---: |
| Input and output bytes | 65,536 each |
| Indexed JSON values and container levels | 8,192 and 32 (Fang parser limits) |
| Named components and properties per component | 16 each |
| ASCII identifier length | 64 bytes |
| Decoded info string length | 256 bytes |
| Literal operations | 1–8 total in any operation mode, 0 in model-only mode |
| Paths in operation modes | 1–8 distinct literal keys, at least one operation per path |
| Literal operation path length | 64 bytes |
| Nested array constructors per property | 4 |
| Named model reference depth, including its root | 8 |
| Conservative expanded model weight | 256 |

The expansion weight starts at one per model, adds one per field and array constructor, and adds the referenced model's weight for each occurrence, including optional and array-contained references. This bounds the accepted schema graph conservatively, not an allocator's memory use. Generated `String` and `Vec` values remain caller-owned; the tool limits schema generation, not application object sizes. There is no full schema or instance validation guarantee; the codec profile implements only its documented scalar contracts.

## Declare one literal GET

Run `bazel-bin/fang_openapi_codegen --literal-get < example/literal-get.json` to see the [fixed GET example](example/literal-get.json). Its [expected declarations](example/literal-get.expected.rt.txt) are separate from the model-only example.

Pass `--literal-get` instead of changing the behavior of an existing model-only invocation. Supply the same component model grammar and one to eight entries under `paths`. For example, an operation with `operationId: CurrentItem`, path `/items/current` and a JSON response referencing `#/components/schemas/Item` generates:

| Declaration | Meaning |
| --- | --- |
| `GetRequest_CurrentItem::METHOD` and `::PATH` | `"GET"` and the origin-relative `"/items/current"`. No host or credentials. |
| `GetResponse_CurrentItem { body }` | The application owns the `Model_Item` value; a different model is not interchangeable. |
| `GetResponse_CurrentItem::STATUS` and `::MEDIA_TYPE` | `200u16` and `"application/json"`. No bytes are encoded or decoded. |

The operation path is `/` or slash-separated nonempty segments made of ASCII letters, digits, hyphens and underscores; the entire path, including slashes, is at most 64 bytes. Templated segments, query strings, escaped path bytes and trailing or repeated slashes (except the single root slash) are not supported. The operation ID is a literal ASCII model-style identifier, unique across the document. The generated `GetRequest_` and `GetResponse_` prefixes keep these types distinct from each other and from `Model_` types, so an operation ID may match a model name. IDs and paths are case-sensitive; they are not normalized. Duplicate path keys are refused.

Each path contains only `get`, with exactly `operationId` and `responses`. The sole response is `"200"`, with a nonempty description of at most 256 decoded UTF-8 bytes and `content`. The media type must be exactly `application/json`, containing only `schema`; this must be a sole local `$ref` to an accepted, declared component object. Description text is not emitted. Other methods or statuses, headers, parameters, security, servers, request bodies, response alternatives and media annotations are refused. Empty paths in this mode and nonempty paths in default mode are errors. All admitted operations, including their response references, are checked before any source is returned.

Use the declarations to connect application-owned code. For example, an application that *already* uses the [optional outbound client](../../packages/fang-http-client/README.md) can pass `Method::Get` and `GetRequest_CurrentItem::PATH.as_bytes()` to its fallible `Request::new` constructor. No origin, socket, routing, serialization or network execution is supplied by the generator. The tool does not verify that a peer actually returned the declared status, media type or body.

### Multiple literal GET operations

The [multi-operation example](example/literal-multi-get.json) and its [expected source](example/literal-multi-get.expected.rt.txt) demonstrate separate declarations for four paths in one input.

Paths are emitted in ascending ASCII byte order, with a shorter prefix before a longer path. All models still appear before the operation declarations. Each path gets its own request/response declaration pair, named with its operation ID. Distinct operations may refer to the same component. One blank line separates the pairs; documents with a single operation and default-mode documents generate the same bytes as before.

Within GET mode, multiple paths do not change the method, request schema, response status or media-type profile. It is not a dispatcher and assigns no authority or precedence to any route. The generated metadata is application-owned data.

## Declare literal POST operations

Pass `--literal-post` for one to eight fixed POST paths. This is a separate profile: `--literal-post` does not admit a document with GET and POST mixed together, even across different paths. Use the mixed profile below for those documents. Path spelling, ascending ASCII byte order, case-sensitive unique path keys and operation identifiers, model grammar, required 200 response description and response content rules are identical to the GET profile.

Each path item must contain only `post`, with exactly `operationId`, `requestBody` and `responses`. The request body must contain exactly `required: true` and `content`. The only accepted content key is `application/json` and its only member is `schema`; the schema is a sole literal local `$ref` to an accepted component object. Omitting `required`, setting it false, optional request bodies, request-body annotations, alternate media types, inline schemas, reference siblings, parameters, headers, security and other operation members are refused rather than ignored. The request and response component models can differ or refer to the same component. Both references and every admitted path are checked before any source is returned.

For each operation ID `Name`, the generated `PostRequest_Name` owns its request model in the mandatory `body` field. Associated constants are `METHOD` (`"POST"`), `PATH` (the fixed literal path) and `MEDIA_TYPE` (`"application/json"`). The independent `PostResponse_Name` owns its response model in its own mandatory `body` field and declares `STATUS: u16 = 200` and `MEDIA_TYPE`. Model and field prefixes and all existing size limits are unchanged.

Run `bazel-bin/fang_openapi_codegen --literal-post < example/literal-post.json` for the [POST fixture](example/literal-post.json) and compare the declarations with its [separate expected source](example/literal-post.expected.rt.txt). The generated structs carry data, not a byte-level JSON encoder, HTTP request or response, route binding or side-effecting operation.

## Declare GET and POST operations together

Pass `--literal-operations` to admit either or both methods in the same document. For example, the same fixed path may declare one `get` and one `post`, with separate operation IDs. A path item must contain at least one method and only the keys `get` and `post`. Duplicate method keys, escaped object keys, path-level metadata, other methods and empty path items are refused. The existing per-method request and response profiles apply without modification; GET has no request body and POST has one required JSON request model. Only the exact supported 200 JSON response is admitted.

The document limit is eight operations in total, not eight paths with two methods each. All operation IDs must be unique across the document, including across methods at one path. IDs remain case-sensitive and distinct generated declaration prefixes are unchanged. Path spelling remains literal, with the same bounds as the single-method modes.

Models appear first. Operations appear in ascending ASCII path order, with shorter proper prefixes first, and GET before POST when both occur at one path. A single blank line separates operation declaration pairs. This rule does not assign route priority or dispatch behavior; it only determines the order of generated declarations. The resulting `GetRequest_`, `GetResponse_`, `PostRequest_` and `PostResponse_` declarations use the existing exact type layouts and associated constants.

Run `bazel-bin/fang_openapi_codegen --literal-operations < example/literal-operations.json` for the [mixed example](example/literal-operations.json) and its [expected source](example/literal-operations.expected.rt.txt). The mixed mode also accepts the existing homogeneous GET and POST example documents, changing only the generated source comment. The default model-only, `--literal-get` and `--literal-post` modes retain their existing separate profiles and declaration bytes. This is data-only source generation, not a combined runtime API, route adapter, client or codec.

## Encode and decode closed scalar models

Pass `--json-codecs` to generate the same sorted `Model_` structs plus two methods on each model:

- `Model_Name::from_json(bytes)` returns a typed model or `OpenApiCodecError` from one complete JSON object.
- `model.to_json()` returns an owned JSON byte vector or `OpenApiCodecError`.

Run `bazel-bin/fang_openapi_codegen --json-codecs < example/scalar-codecs.json` for the [scalar codec example](example/scalar-codecs.json) and its [expected source](example/scalar-codecs.expected.rt.txt). This separate profile requires empty `paths`, explicit `additionalProperties: false`, and the existing scalar `String`, `bool`, `i32` and `i64` fields. Required and optional fields are supported. The codec also supports direct references to other admitted closed models and explicitly bounded one-dimensional arrays of scalar values or referenced models, as specified below. Nested array item schemas remain unsupported and are refused before source emission even in optional fields. Declaration-only profiles retain their previous array/reference grammar. No automatic operation adapter is generated.

The wire object uses the original property name (not the generated `f_` identifier). Required fields must be present. Optional fields decode to `None` only when absent; explicit JSON `null` does not match any supported scalar, array or referenced model. Strings decode as owned UTF-8 text, booleans accept only JSON booleans, and integers accept only decimal integer lexemes with no fraction or exponent. Both integer widths are range-checked; fractional or exponent spellings, including integral values such as `1.0` and `1e0`, are refused rather than rounded. This is the selected codec representation and not a claim about all JSON Schema integer instances.

Malformed documents, wrong root shapes, unknown members and duplicates of decoded member names are refused, including escaped duplicate spellings. A private helper counts top-level members from a span already validated by `JsonTree`, respecting strings, escapes and nested container boundaries. It does not interpret member names or parse values. The existing public field lookups resolve names, including valid escaped equivalents, and reject repeated requested fields. A count mismatch with the successfully present declared fields refuses the object, including nonempty objects for an empty model.

Encoding visits fields in the same ascending ASCII order as the declarations, omits absent optional fields, and writes complete JSON with Fang's `JsonBuffer`. No value is silently omitted except an optional `None`. Every fallible builder step is consumed and only the closed document is returned. Both decode and encode use the 65,536-byte standard document ceiling (including whitespace on input, and escaped bytes and punctuation on output). The input parser retains its 8,192 indexed-value and 32 container-level limits; a flat admitted codec model contains at most one object, 16 field values and 256 elements per array, hence at most 4,113 indexed values and two container levels. With local model references, including reference arrays, the generator also checks the maximum expanded indexed-value count and reference depth as described below. The codec does not imply a bound on application heap capacity or validate any undeclared domain rule.

`OpenApiCodecError` distinguishes JSON-document errors, typed `InputError` failures, unexpected object members, and encoding failures. Unknown-member failures do not contain the submitted property name or data. No error is automatically turned into an HTTP response. Existing model-only, literal operation, scalar/array-only and direct-reference-only codec source output is unchanged.

Only the generated codec library needs the existing `fang` module in addition to the pinned Rattle standard library. The isolated [consumer module](example/MODULE.bazel) uses the same repository checkout as the generator via a local-path override. The previously generated declaration-only libraries continue to depend only on Rattle std. No external provider, JSON implementation or new compiler pin is added.

### Encode and decode bounded scalar arrays

Use the following property schema shape in codec mode, for example:

```json
{"type": "array", "items": {"type": "integer", "format": "int32"}, "maxItems": 16}
```

The property becomes `Vec<i32>` when required or `Option<Vec<i32>>` when optional. In `--json-codecs`, an array schema must contain exactly `type`, `items` and an explicit `maxItems` integer from 0 to 256 inclusive. For scalar arrays the element schema must be one of the four existing scalar schemas; all their conversion rules apply to each element. Reference-array item schemas are described separately below. Other array constraints, missing or over-limit `maxItems`, fractions/exponents in `maxItems`, nested array item schemas and null elements are refused. Declaration-only modes continue to refuse `maxItems` rather than silently ignoring it.

Decoding checks the number of items through the existing `JsonValue::items` API before constructing the typed vector. It preserves element order, accepts empty arrays (including a declared cap of zero), and does not substitute a default array for an absent optional field. Encoding checks the declared cap again because an application can construct a larger vector directly. It writes one array with the existing single-buffer JSON API and returns no bytes if any item, length or document limit fails. An optional `None` is omitted, whereas `Some(Vec::new())` is encoded as an empty array. A present null value is refused.

The largest flat model shape can hold 16 array fields at 256 items each. Counting the root and every array container gives `1 + 16 * (1 + 256) = 4,113` indexed values, within the reader's existing 8,192-value cap even when all arrays are full. The 64 KiB input/output cap still applies independently to UTF-8 bytes, escaping and punctuation; a correctly sized vector can still exceed the byte limit. No partial vector or document is returned on failure.

Run `bazel-bin/fang_openapi_codegen --json-codecs < example/array-codecs.json` for the [bounded array example](example/array-codecs.json) and its [expected source](example/array-codecs.expected.rt.txt). Scalar-only codec source retains its exact previous layout and header.

### Compose closed models with local references

A direct property may use the sole literal local reference syntax, for example:

```json
{"$ref": "#/components/schemas/Address"}
```

The target must be an admitted named closed object model. A required field owns its target `Model_Address`; an optional field owns `Option<Model_Address>`. Missing required values, nulls, nonobject children, unknown child fields and duplicate semantic child keys (including escaped equivalents) are refused. An absent optional child is omitted, while a present empty child is valid only when that child's own schema permits it. The same scalar, bounded-array and closed-object checks apply at every nested object. There is no implicit default or partial decode. Reference siblings, remote references, unknown targets, cycles and nested array item schemas remain refused.

The generator retains the existing graph limits, including at most eight named models along a reference chain and a conservative expanded model weight of 256. Each edge of the model-reference chain may have one array container and the deepest object may contain a scalar array. Thus a supported instance has at most sixteen container levels (eight objects, seven reference-array containers and one final scalar array). The generator also checks each model's maximum indexed-value count before emitting any source:

- The root object contributes one value.
- A scalar field contributes one value; a scalar array field contributes one array plus its declared `maxItems`.
- A direct reference contributes the target model's full maximum.
- A reference array contributes one array plus its declared `maxItems` times the target model's full maximum. Count each repeated reference and assume every optional field is present.

The total must not exceed 8,192 in any admitted model. This conservative schema check ensures the encoded value count cannot exceed `JsonTree`'s limit, even with repeated references and full arrays. The existing 64 KiB byte bound and 32 container-level bounds still apply in both directions. Models whose maximum exceeds the count limit are refused even if an individual smaller instance might fit.

Generated nested decode methods share one validated `JsonTree` and check every child through a typed `JsonValue`; they do not reparse child documents. Generated nested encode methods pass one owning `JsonBuffer` through the child models, rather than building or copying separate child documents. Only a complete closed root document is returned.

Run `bazel-bin/fang_openapi_codegen --json-codecs < example/reference-codecs.json` for the [composed model example](example/reference-codecs.json) and its [expected source](example/reference-codecs.expected.rt.txt). When no reference arrays are present, the earlier scalar-only, bounded-scalar-array and direct-reference codec source bytes are preserved.

### Encode and decode bounded arrays of referenced models

Use the exact one-dimensional array schema with a sole local object-model reference as its item, for example:

```json
{"type": "array", "items": {"$ref": "#/components/schemas/Address"}, "maxItems": 16}
```

A required property becomes `Vec<Model_Address>`; an optional property becomes `Option<Vec<Model_Address>>`. The same explicit integer cap of 0–256 applies. The reference target must be an admitted named closed object model; all reference resolution, cycle and graph-depth checks apply even when the cap is zero. Arrays of arrays, null elements, reference siblings, inline item objects and unsupported constraints are refused. Declaration-only modes continue to refuse `maxItems`.

The model-bound check multiplies the target's complete maximum indexed-value count by the declared array cap and adds the array container. The generator checks the multiplication and sum before emission, including when a target is repeated in several arrays or an array is optional. For example, a target with one scalar array capped at 63 has a maximum of 65 values; a containing object with only a reference-array field capped at 126 has a maximum of `1 + 1 + 126 * 65 = 8,192`. Increasing that cap to 127 is refused at generation time, independently of the 64 KiB document bound. These are conservative schema-admission bounds, not truncation or a dynamic partial-result policy.

Decoding checks the number of array items before constructing the vector and passes each validated child to its generated closed-object decoder. Unknown fields, escaped duplicate keys, type/range failures or missing required fields in any child therefore reject the entire document. Encoding checks the declared length and writes each child into the same owned buffer with a keyless array element; a child failure rejects the entire document. Element order, optional absence versus present empty arrays and the fixed byte limit are preserved.

Run `bazel-bin/fang_openapi_codegen --json-codecs < example/reference-array-codecs.json` for the [bounded reference-array example](example/reference-array-codecs.json) and its [expected source](example/reference-array-codecs.expected.rt.txt).

## Generate literal operations and JSON codecs together

Pass `--literal-json-codecs` when a document should provide both the literal operation declarations and the JSON codecs for all its models. The [combined example](example/literal-json-codecs.json) and its [expected source](example/literal-json-codecs.expected.rt.txt) use one shared component schema map.

```sh
bazel-bin/fang_openapi_codegen --literal-json-codecs < example/literal-json-codecs.json > API.rt
```

This profile combines, not relaxes, the two existing supported profiles:

- `paths` must contain one to eight literal GET or POST operations total, with the same method-specific request and exact 200 JSON response declarations as `--literal-operations`.
- Every component must satisfy the `--json-codecs` model grammar and bounds, including components not referenced by an operation. Arrays require explicit `maxItems`; direct and array-contained model references must be local and acyclic. Unsupported fields, repeated operation IDs, missing request/response references and excess resource bounds reject the entire document.
- The generator emits the existing model declarations and codec methods once, followed by the existing operation declaration pairs in deterministic path/method order. The complete generated source still must fit the 65,536-byte cap.

The generated `PostRequest_` value and the `GetResponse_`/`PostResponse_` values use the same `Model_` types as the codec methods. Application code can construct an operation body from that model's `from_json` result or obtain its JSON bytes with `body.to_json()`; there is no second schema or duplicate type definition. GET request markers remain empty typed declarations. The resulting source does not open a connection, accept an HTTP request, check a remote status or media type, dispatch a route or define an authentication policy.

The combined profile needs the existing Fang JSON APIs. The earlier codec-only and declaration-only profiles, their supported grammar and their generated source bytes are unchanged.

## Convert buffered Fang requests and typed responses

Pass `--literal-buffered-adapters` to generate the same model types, JSON codecs and fixed operation declarations as `--literal-json-codecs`, plus typed conversion methods at the ordinary buffered-request boundary. The schema, resource limits, validation and deterministic model/operation ordering are unchanged. The new profile does not bind or register routes, construct a client, execute a handler, or perform any network I/O.

```sh
bazel-bin/fang_openapi_codegen --literal-buffered-adapters < example/literal-json-codecs.json > API.rt
```

The [independent expected source](example/literal-buffered-adapters.expected.rt.txt) shows the generated adapters for the mixed operation and reference-array model example. The [scalar-only expected source](example/literal-buffered-scalar.expected.rt.txt) covers the simpler mixed literal operation schema. The generated `GetRequest_Name::from_request(&Request)` and `PostRequest_Name::from_request(&Request)` first compare the original method bytes to `METHOD`, then the complete original target bytes to `PATH`. No query string is accepted, even an empty one, and no path is decoded or normalized. These checks are conversion preconditions, not a route selection mechanism.

**Use these adapters only with ordinary fully buffered requests.** Do not use them in reader/streaming handlers or with an unread body. Fang's public `Request::body()` returns the stored bytes; it does not establish that a body managed separately by a reader was empty. Application code must select the existing buffered handling path before calling an adapter.

- GET requires an empty buffered body and returns the existing empty typed request marker. No JSON media type is required for GET.
- POST calls the existing `Request::json_tree()` once. The existing Fang media-type rule requires exactly one Content-Type field matching `application/json` (case-insensitive media spelling and the existing exact optional `; charset=utf-8` suffix). Missing, repeated or unacceptable media types, malformed or over-limit documents are errors. The model's existing closed-object decoder receives that validated tree's root without parsing the bytes again; every required field, optional absence, scalar type, array length, nested reference and unknown/duplicate member rule remains in effect.
- `GetResponse_Name::to_response(&self)` and `PostResponse_Name::to_response(&self)` encode the owned typed model with its existing bounded JSON codec and then call `Response::json(Status::Ok, bytes)`. That constructor validates the complete JSON document and creates an ordinary buffered 200 response with `Content-Type: application/json`. No response is returned if conversion fails. Fang's later configured response-body limit and middleware behavior still apply; the adapter does not override them.

These methods return `Result<_, OpenApiBufferedAdapterError>`, distinguishing method mismatch, target mismatch, unexpected GET body, request-document/media-type failure, model codec failure and response construction failure. No error is automatically mapped to an HTTP status or body; the application decides its own response policy. Encoded byte limits and the existing parser's depth/value limits remain unchanged. Other request headers and application policy are outside this profile.

The application owns the route/handler, passes an already supplied request to the generated conversion, constructs an explicit typed success model, then calls `to_response`. There is no implicit application state access or invocation. The earlier codec and declaration modes continue to produce exactly their previous source bytes.

## Prepare outbound request drafts and decode completed responses

Pass `--literal-buffered-client-adapters` to generate fixed GET and POST request/response declarations plus the existing closed-model JSON codecs and conversion methods for the optional [Fang HTTP client](../../packages/fang-http-client/README.md). The profile uses the same admitted schemas, deterministic order and resource limits as `--literal-json-codecs`. It is separate from the buffered server adapter; neither profile adds methods to the other's generated output.

```sh
bazel-bin/fang_openapi_codegen --literal-buffered-client-adapters < example/literal-json-codecs.json > API.rt
```

The [independent expected source](example/literal-buffered-client-adapters.expected.rt.txt) shows the mixed-operation reference-array example; the [scalar-only expected source](example/literal-buffered-client-scalar.expected.rt.txt) covers the simpler mixed literal operation schema.

- `GetRequest_Name::to_request(&self)` returns a pair of the existing `fang_http_client::Request` draft and an empty owned byte vector.
- `PostRequest_Name::to_request(&self)` encodes its required typed model with the existing bounded JSON codec and returns the request draft plus the complete owned JSON byte vector. It adds exactly one `Content-Type: application/json` field. Both converters pass only the fixed literal method and path to the existing public request constructor. An error produces no draft/body pair.
- The draft is **not a sent or fully framed request**. The caller chooses its already approved origin and transport context and owns all subsequent use of the draft, including using its returned body bytes and exact length. The existing HTTP client, not the generator, owns wire framing and Host. Generated code does not add credentials, construct arbitrary URLs, resolve destinations, open connections, send requests, follow redirects, or manage any transport or application policy.

The response conversions `GetResponse_Name::from_response(&response, bytes)` and `PostResponse_Name::from_response(&response, bytes)` borrow an existing `fang_http_client::Response` and the caller's accumulated JSON body. They perform no reads. **The caller must supply exactly the complete bytes successfully read from that same response and enforce a 64 KiB accumulation cap while collecting them.** Do not call these methods with partial bytes, bytes from another exchange, or bytes retained from a failed read. A length comparison cannot establish byte provenance.

Before decoding, the converter requires:

1. The existing response's `complete_message()` is true and its initial status is 200.
2. Its parser-admitted `BodyKind` is `Fixed(length)`. The announced length must equal the supplied byte count, within 65,536 bytes. Chunked, close-delimited and bodyless framing are explicitly refused even if the transfer completed; this profile does not approximate their length integrity.
3. Exactly one initial Content-Type field matches `application/json` with case-insensitive media spelling and the existing exact optional `; charset=utf-8` suffix, as in the buffered server profile. Any Content-Encoding field is refused; this profile does not decompress or otherwise interpret encoded representations.
4. The existing model codec accepts the complete body, with all closed-field, scalar, array, reference, depth, value-count and byte limits preserved.

The result is the existing typed operation response or `OpenApiBufferedClientAdapterError` distinguishing request construction, incomplete response, status, framing, length, size, media, content coding and codec failures. There is no automatic HTTP error handling. Transport errors and response association remain the caller's responsibility. The converter does not validate trust, endpoint identity or transport policy, and does not change the existing client module's connection or reuse behavior.

Only generated outbound adapter targets require the already existing optional local HTTP client module in addition to the existing Fang JSON APIs. The isolated consumer uses the same repository checkout for both modules; no external provider or new compiler pin is added. All earlier generated declaration, codec and buffered server adapter outputs remain byte-identical.

## Read bounded scalar query parameters on literal GET paths

Pass `--literal-buffered-query-adapters` to generate the existing buffered server conversions with opt-in typed query fields on literal GET operations. Use a single schema document for paginated GETs, ordinary GETs and typed POST bodies.

```sh
bazel-bin/fang_openapi_codegen --literal-buffered-query-adapters < example/literal-buffered-query-adapters.json > API.rt
```

The [example schema](example/literal-buffered-query-adapters.json) and [independent expected source](example/literal-buffered-query-adapters.expected.rt.txt) include required and optional query parameters and ordinary GET/POST operations. The document retains the existing one-to-eight total operation limit and closed model codec grammar. At least one GET must declare query parameters. Every query-bearing GET has an operation-level `parameters` array with one to eight entries. Each entry contains exactly `name`, `in: "query"`, explicit boolean `required`, and `schema`; names are distinct case-sensitive literal ASCII identifiers up to 64 bytes. Only the selected default scalar form representation is admitted; explicit serialization overrides, other parameter locations, path-level or POST parameters, reference/array/object query schemas, defaults and unsupported constraints are refused.

For example, the following parameter becomes a required `q_limit: i32` field:

```json
{"name":"limit","in":"query","required":true,"schema":{"type":"integer","format":"int32","minimum":1,"maximum":100}}
```

| Exact query parameter schema | Typed value and admitted text |
| --- | --- |
| `{"type":"boolean"}` | `bool`, exactly `true` or `false`. |
| `{"type":"string","minLength":1}` | Nonempty UTF-8 `String`. |
| `{"type":"integer","format":"int32","minimum":0}` or `int64` | `i32` or `i64`, decoded ASCII digits only, leading zeros allowed. The explicit minimum may be any nonnegative integer within the chosen width. An optional integer maximum must be at least that minimum and within the width; otherwise the maximum is the signed width's upper bound. |

The integer profile does not approximate signed text or other JSON Schema number spellings: negative values, signs, fraction/exponent spellings, and overflow or out-of-range values are refused. String schemas with an unspecified or different `minLength` are refused in this selected profile. The `GetRequest_Name` owns fields prefixed with `q_`, ordered by ascending ASCII parameter name regardless of the declaration array's order. Required fields own the typed value; optional fields own `Option<T>`, with `None` only for an absent parameter.

**As with the previous buffered server adapter, call the generated `from_request` only on ordinary fully buffered requests.** For a query-bearing GET the adapter compares the exact original method and raw path separately from the query and requires an empty stored body. It checks a defensive 2,048-byte raw query ceiling before calling the existing `Request::query_pairs()` once. The existing HTTP/1 parser has its own 2,048-byte ceiling on the entire request line, so it can reject a shorter query before this adapter is invoked. No larger transport limit is implied.

This converter does not parse a URL or construct a target. It uses Fang's existing ordered form-style pair decoder (at most 32 nonempty segments). Percent escapes decode exactly once, a literal plus becomes a space, escaped plus remains plus, and malformed escapes, empty names, decoded C0 controls or DEL reject the query. Existing Fang semantics skip empty ampersand-separated segments; no query or an explicit empty query yields no pairs. Bare parameter names and explicitly empty values yield an empty text value, which none of this profile's scalar types accepts. The generated adapter compares decoded names to schema names byte for byte, rejects unknown names and repeated decoded names (even with equal values or different percent spellings), and uses `TextValue`'s existing UTF-8, boolean and unsigned integer conversions with the declared bounds. A missing required field or any invalid value rejects the entire conversion; no partial typed request is returned.

GET operations without parameters and every POST retain the previous exact complete-target comparison, including refusal of any query string. Responses retain the existing `to_response` conversion to ordinary 200 JSON from an explicitly constructed typed model. The same `OpenApiBufferedAdapterError` adds query size/document, unknown parameter and typed `InputError` categories for this mode, without automatically generating an error response. In this server profile there is no route/handler registration, path normalization, streaming reader handling, outbound query serialization or application policy in generated code. All earlier generated declaration, codec, server and outbound adapter outputs are unchanged.

## Prepare fixed outbound GET drafts with typed query parameters

Pass `--literal-buffered-query-client-adapters` to use the same schema document as the buffered server query profile, including its exact required/optional scalar query contract and its model and operation limits. The generated library needs the existing optional HTTP client with its public [bounded query-pair encoder](../../packages/fang-http-client/README.md#encode-decoded-query-pairs) from [#710](https://github.com/hvckfy/Rattle-Fang/issues/710). The generator itself has no client dependency, and the previous declaration, codec, buffered server and outbound profiles keep their original generated source.

```sh
bazel-bin/fang_openapi_codegen --literal-buffered-query-client-adapters < example/literal-buffered-query-adapters.json > API.rt
```

The [independent expected source](example/literal-buffered-query-client-adapters.expected.rt.txt) uses the same fixed GET query schema and ordinary GET/POST declarations as the preceding server example. The [required-field fixture](example/literal-buffered-query-client-required.expected.rt.txt) changes only the required flags in that same schema to exercise the other scalar branches. The outbound query-bearing `GetRequest_Name` has the same typed `q_` fields and ascending ASCII name order. Construct the typed value in application code and call `to_request(&self)` to obtain the existing `fang_http_client::Request` draft and an empty owned request-body vector.

- Absent optional values are omitted altogether. Present booleans emit the canonical text `true` or `false`; present integers are checked against the exact declared nonnegative bounds and formatted as decimal ASCII without a sign or leading zeros. String fields must be nonempty and contain decoded UTF-8 data, not pre-encoded text. The existing encoder rejects C0 and DEL bytes and handles percent encoding of every non-unreserved byte, including space, plus, percent, delimiters and UTF-8 bytes.
- The converter supplies only the statically declared names and their typed values to `encode_query_pairs` in ascending ASCII name order. It reserves the length of the fixed literal path and one possible question mark from the existing 2,048-byte target ceiling, and passes the remaining exact encoded-byte budget to the qualified encoder. It appends a question mark only if the resulting query is nonempty, and calls the existing `Request::new(Method::Get, target)` to validate the completed fixed-origin-relative draft. It does not construct an arbitrary path or accept a caller-supplied target, and no partly encoded draft is returned on error.
- This is the outbound request-target limit, not a guarantee of peer acceptance or of the inbound Fang HTTP/1 request-line limit. A peer can enforce a smaller request-line or application limit; the current Fang HTTP/1 parser's 2,048-byte line ceiling includes the method and version as well as the target.

The new outbound query profile extends `OpenApiBufferedClientAdapterError` with typed query field and query encoding errors for invalid constructed values or over-limit encoded queries. Other errors and the fixed-length, fully consumed 200 JSON `from_response` behavior are identical to the existing outbound adapter. The caller must supply the complete bytes successfully read from that same response and own its accumulation budget. GET without query declarations and every POST retain the earlier fixed-path request-draft conversions.

No generated operation chooses an origin, resolves a name, opens a connection, sends a request, authorizes a destination, or performs routing, credentials or application transport policy. The caller owns those responsibilities and the returned draft/body pair. The query client and server profiles are separate opt-in outputs from the same supported schema; neither promises general OpenAPI serialization, arbitrary parameter shapes or live endpoint behavior.

## Read required typed path captures on buffered GET and POST

Pass `--templated-buffered-adapters` to generate the existing buffered server conversions with opt-in path fields on GET or POST. This profile admits one to eight total operations, including at least one templated path. Ordinary literal paths (including `/`) may coexist. All closed model, body, response, document and output limits remain unchanged.

```sh
bazel-bin/fang_openapi_codegen --templated-buffered-adapters < example/templated-buffered-adapters.json > API.rt
```

For example, declare `/items/{id}` and the following required operation-level parameter:

```json
{"name":"id","in":"path","required":true,"schema":{"type":"integer","format":"int32","minimum":1,"maximum":100}}
```

- A path template is at most 64 literal ASCII bytes starting with a slash; each segment is either a nonempty existing literal segment (ASCII letters, digits, underscore or hyphen) or a complete `{name}` segment with an ASCII identifier. One to eight distinct captures are admitted. Partial/empty placeholders, duplicate capture names, nonliteral escapes, dots, backslashes, wildcard syntax, empty segments and trailing slashes are refused. Two intersecting templated paths are refused even with different operation methods or placeholder names: if they have the same number of segments and no corresponding conflicting literal segments, the profile does not select between them. Fully literal paths can coexist with templates; the application's existing Fang router retains its documented literal precedence.
- Each operation on a templated path must declare an operation-level `parameters` array with exactly one entry per capture and no extras. Each entry contains exactly `name`, `in: "path"`, `required: true`, and `schema`; names must agree with the placeholder names byte for byte. The accepted scalar types have exactly the schema shapes and bounds described above for query parameters: booleans, nonempty UTF-8 strings (`minLength: 1`), nonnegative integers in the explicit `int32` or `int64` range with a required nonnegative minimum and optional narrower maximum. No array, object, custom serialization, parameter reference, path-item parameters, or other unsupported constraint is admitted.
- The generated request has typed `p_` fields in its placeholder order, independent of the parameter declaration order. `PATH` is the original OpenAPI template; `ROUTE` is the equivalent Fang pattern, for example `/items/:id`. The latter is a declaration for the caller's ordinary router, not an actual registered route. A templated POST retains the typed required JSON body. A fixed operation in this mode keeps its previous fixed-target adapter and `PATH` constant.

Call `from_request(&Request)` only on a fully buffered request whose captures have already been bound by the caller's ordinary Fang router. It verifies the exact original method, rejects any query (even empty), and applies a defensive 2,048-byte target ceiling. The current HTTP/1 parser limits the entire request line, so it may reject a shorter target first; this is not a changed transport limit. The converter compares fixed literal prefixes and the existing raw `Request::param` captures in template order against the entire original target. Each raw capture must be nonempty and contain no literal slash. Missing captures, incorrect literal prefixes, incorrect captured bytes, or leftover bytes refuse the conversion. This checks the declared input shape, not router identity, authorization or application policy. It does not parse a second path, substitute a path, or normalize an existing target.

Decode each required capture exactly once with the public `Request::param_value` and supported text conversions, the same ones the ordinary input API provides. A literal plus remains plus. A percent-encoded slash is decoded data inside a value, **not** a route separator or a filesystem path. A malformed percent escape is refused by the existing request parser before routing; decoded C0 or DEL, invalid UTF-8 text, invalid boolean text, non-digit or out-of-range integers refuse conversion. Leading decimal zeros are accepted by the existing unsigned conversion. A string field is nonempty decoded text and is never implicitly used as a path or resource selector. The new `PathInput(InputError)` error preserves the existing typed field error, while method and target mismatches use the existing categories. The conversion returns no partial typed request. GET requires an empty stored body; POST uses the existing bounded JSON body conversion and response adapters continue to emit exactly 200 JSON from an explicitly constructed typed model.

This server-only profile has no query or query declaration on templated routes, no query parameters on fixed routes within the profile, no outbound templated request construction, no automatic route registration, no routing or transport changes, no streaming body-reader support and no automatic error response or authorization. The caller owns registration, dispatch, and application policy. Every previous generated profile retains its original source bytes and refusals.

## Prepare outbound drafts from fixed path templates

Pass `--templated-buffered-client-adapters` to use the exact same schema document as the preceding server profile. It accepts the same bounded GET/POST templates, explicitly required scalar path declarations, fixed literal paths and model codecs; it adds no query profile to that document. The generated library needs the existing optional HTTP client with its public [bounded path-segment encoder](../../packages/fang-http-client/README.md#encode-one-decoded-path-segment) tracked by [#716](https://github.com/hvckfy/Rattle-Fang/issues/716). The generator itself has no client dependency.

```sh
bazel-bin/fang_openapi_codegen --templated-buffered-client-adapters < example/templated-buffered-adapters.json > API.rt
```

The generated `GetRequest_Name` and `PostRequest_Name` have the same required typed `p_` fields in placeholder order, and POST retains the required model body. `PATH` is the original schema template, not an already encoded request target. Construct the typed value in application code and call `to_request(&self)` to obtain the existing unbound `fang_http_client::Request` draft and a complete owned body vector.

- Validate constructed integer values against the exact declared nonnegative bounds and signed width, then format canonical ASCII decimal without a sign or leading zeros. Booleans use exactly `true` or `false`. String values must be nonempty decoded UTF-8 data; do not provide pre-encoded text. The existing public segment helper deliberately refuses decoded slash, backslash, literal percent, entire dot segments `.` and `..`, and C0 or DEL bytes. This outbound subset is narrower than the server's decoded capture domain; otherwise permitted values use canonical uppercase percent encoding for every non-unreserved byte, including spaces, plus, question marks, hash signs and UTF-8 bytes.
- The generator reserves every fixed literal byte and slash separator from the 2,048-byte complete-target ceiling. It supplies each required typed capture to `encode_path_segment` in template order with the remaining budget, subtracts the actual encoded size, and assembles only the statically admitted template after all segments have encoded. Before invoking the existing `Request::new`, it refuses a completed raw target equal to the exact literal target of another same-method operation declared in this schema: Fang gives a literal route precedence over the template. The fixed operation itself remains usable. This finite schema-local collision check does not discover or emulate a peer router. It then uses the exact GET or POST method and completed origin-relative target. A failed field, segment, size, collision or draft check returns no request/body pair. This does not accept a caller-supplied path, query, authority or arbitrary URI; it does not normalize or decode a path.
- The cap is the outbound request-target limit, not a guarantee of peer or intermediary decoding, normalization, endpoint identity, or acceptance. The current Fang HTTP/1 parser limits the entire request line, so it can reject a shorter target. The caller owns transport, destination selection and application policy.

The new profile adds typed `PathInput(InputError)` for empty strings and declared numeric range violations, plus `PathEncoding(HttpClientError)` for the segment helper's narrower text-domain and budget refusals, and `PathConflict` for an exact same-schema same-method literal target collision. Ordinary fixed GET and POST retain the previous fixed-path draft conversion. GET has an empty body; POST uses the existing bounded model encoder and exactly one `Content-Type: application/json` field. The operation's typed response retains the earlier fixed-length, fully consumed 200 JSON `from_response` behavior, including the caller's obligation to supply the complete bytes successfully read from that same response and own the accumulation budget.

This is generated offline request preparation only. There is no generated route registration, origin resolution, authorization, proxy or DNS policy, socket, send, redirect, query serialization, automatic response association, or guarantee about a peer's handling of the target. Previous declaration, codec, server and outbound profiles preserve their existing output bytes.

## Generate buffered operation adapters from one shared schema

Choose one output side from the same bounded schema document:

```sh
bazel-bin/fang_openapi_codegen --buffered-operation-adapters=server < example/buffered-operation-adapters.json > server_api.rt
bazel-bin/fang_openapi_codegen --buffered-operation-adapters=client < example/buffered-operation-adapters.json > client_api.rt
```

This opt-in family avoids splitting an application's ordinary fixed paths, templated paths and GETs with pagination query fields into separate schema documents. Only one side may be selected per invocation. Both sides use the same schema admission and typed declarations, one to eight GET/POST operations, the existing closed model codecs, and existing document/output limits. No particular parameter location is required in a document. The previous narrow profiles, including their unsupported-schema refusals and generated bytes, are unchanged. The server output needs only the existing Fang module; the client side additionally needs the existing optional HTTP client module and its two qualified component encoders.

- Each GET can have a fixed or already supported whole-segment templated path, with zero to eight required or optional scalar query parameters. Templated paths require one to eight matching required scalar path declarations. A POST still has a required JSON body (an existing model reference or the bounded bare array of model references below) and may have required path captures, but no query declarations. All path shapes, typed scalar schema constraints, literal-path precedence, ambiguous-template refusals and model/media restrictions are those of the previous profiles, with the separate bounded bare POST array, bounded bare JSON 200 array and explicit empty 200 response shapes below.
- Where present, the operation-level `parameters` array is nonempty and contains no more than sixteen entries: at most eight for each admitted location. Each entry contains exactly `name`, `in`, explicit boolean `required`, and `schema`; only `path` and `query` are admitted. Path declarations must be required and match each placeholder exactly; query declarations are GET-only. Names are unique within each location. The same case-sensitive name may occur in both locations, becoming distinct `p_name` and `q_name` fields. Path fields are in placeholder order, then query fields in ascending ASCII name order regardless of declaration order. POST retains its typed body. Unsupported constraints and serialization styles are still refused, never dropped.

The server-side adapter for a query-bearing GET checks the exact method and original raw path (using previously bound captures for a template), the entire target's defensive 2,048-byte limit and an empty buffered body. It decodes required path captures through the existing `param_value` API and calls the existing query-pair decoder once, using the same strict duplicate/unknown-name rules, presence semantics and scalar conversions as before. Query raw bytes keep their existing ceiling and decoder behavior. Noquery operations keep their previous exact complete-target refusal of any query string. The application owns the ordinary router bindings and fully buffered request precondition; this conversion is not a second router or a route identity/authorization proof. Errors distinguish path, query and codec failures without choosing an HTTP error response.

The client-side adapter validates typed captures and emits only the admitted fixed or templated path through the existing segment encoder. It refuses a raw path that exactly collides with another literal operation of the same method declared in this schema **before** constructing a query. Different methods and the fixed operation itself remain usable; this is a finite schema-local collision check, not peer route discovery. For GET with query declarations it then validates the constructed typed query values and invokes the existing query encoder if any pair is present. Every literal, separator and encoded segment is charged to the same complete 2,048-byte target budget, and a question mark is charged only when at least one pair is present. If all optional query fields are absent, the entire budget remains available for the path and no question mark is appended. The final draft goes through the unchanged public `Request::new` validation. GET has an empty body; POST uses its existing bounded JSON body conversion and single Content-Type. JSON responses retain the earlier fully consumed fixed-length 200 JSON converter and caller-owned response-byte association; the shared family also supports the explicit empty 200 response contract below.

Path and query are not interchangeable encoding domains: the inbound path decoder preserves a literal plus and may decode a percent-escaped slash as data, while the outbound path encoder refuses decoded slash, backslash, percent, exact dot segments, C0 and DEL. Query decoding uses its existing form-style plus semantics; its encoder permits separator-like decoded data and percent-encodes it. This deliberate outbound path subset and the remaining scalar/model restrictions are not general OpenAPI serialization, peer normalization, or live endpoint guarantees. The current Fang HTTP/1 parser's whole-request-line ceiling is stricter than the outbound complete-target limit. No generated code registers routes, chooses an origin, resolves names, sends a request, handles authorization, manages a streaming reader or implements application policy.

### Buffered POST bodies that are bare arrays of existing models

Only the shared buffered-operation family also admits a required `application/json` POST body with an inline, one-dimensional array schema whose items are direct references to already admitted named closed object components:

```json
"requestBody": {
  "required": true,
  "content": {
    "application/json": {
      "schema": {
        "type": "array",
        "items": {"$ref": "#/components/schemas/Record"},
        "maxItems": 100
      }
    }
  }
}
```

The generated `PostRequest_Name` has `pub body: Vec<Model_Record>` (and any existing typed path fields). The wire shape is a bare JSON array, not an object containing an array field or a second model wrapper. An empty array is valid for this profile, including when the declared maximum is zero; an empty HTTP body, JSON null or an object wrapper is not the array contract. The previous required object-reference POST body remains supported and unchanged.

- The inline array schema has exactly `type: "array"`, `items`, and integer `maxItems` from zero through 256. The item schema is exactly one literal local component `$ref` to an admitted closed object model. No scalar root arrays, nested root arrays, named array components, inline item objects, reference siblings, `minItems`, `uniqueItems`, or unsupported constraints are admitted. POST query declarations remain unsupported. This request-body extension is only for POST. A separate response schema can declare an exact object JSON, bounded bare array JSON, or explicit empty 200.
- Every element model retains the existing graph, reference-depth, expanded-type and nested-codec restrictions. The additional top-level array contributes one indexed value plus `maxItems` times the complete conservative indexed value count of its element model; that total must not exceed 8,192. The generator checks the multiplication bound before multiplying, even though all declarations are finite. A zero maximum still resolves the element reference and validates its model. The element's existing depth and expanded-type limits remain unchanged; the extra root container increases the maximum possible JSON container depth from sixteen for an object body to seventeen for an array body, within the existing public JSON parser/writer depth limit. The current 64 KiB document/body codec limits are unchanged.

Server conversion uses the existing fully buffered `Request::json_tree` media check and one bounded parse. It obtains the existing root `JsonValue::items` list (whose index is bounded by the existing JSON parser), checks the declared length before decoding or allocating the owned vector of elements, and uses the existing closed-model decoder for every item. Missing, null, unknown or duplicate members and invalid scalar/nested values retain their existing codec refusal behavior. A refused element or over-limit array returns no typed request, not a partial batch.

The client-side `to_request` checks the constructed vector length before opening the existing bounded `JsonBuffer` array writer. It writes every element through the existing object writer and closes the root exactly once, returning only a complete bounded JSON byte vector. It does not serialize members separately and concatenate documents. Oversized counts or encoded bodies fail the existing codec error; success uses one ordinary POST Content-Type and the existing fixed or templated request draft. No generated code sends the body, chooses a destination, registers a route, or applies application-level batch/transaction policy.

The [independent schema](example/buffered-operation-post-arrays.json) includes a batch with a bounded bare array request and empty 200 response, a templated POST with a zero-length array contract, and an ordinary typed object POST. It checks the exact wire shape and strict admission limits, not any external application's protocol parity. Earlier profiles and previously valid generated outputs remain unchanged.

### Buffered 200 JSON responses that are bare arrays of existing models

Only the shared buffered-operation family also admits an explicit sole `200 application/json` response whose schema is an inline, one-dimensional array of direct references to already admitted named closed object components:

```json
"responses": {
  "200": {
    "description": "Records",
    "content": {
      "application/json": {
        "schema": {
          "type": "array",
          "items": {"$ref": "#/components/schemas/Record"},
          "maxItems": 100
        }
      }
    }
  }
}
```

The generated `GetResponse_Name` or `PostResponse_Name` has `pub body: Vec<Model_Record>`, `STATUS: u16 = 200` and the existing JSON media constant. It represents the bare JSON array itself, not an object containing a named array member. The array can be empty, including at a declared maximum of zero; `[]` is a two-byte JSON document and does not mean an empty HTTP body, JSON null or a bodyless 200. This response shape works with the already supported fixed and templated GET/POST request shapes, including a bounded POST array request. It does not admit POST query parameters or new response statuses.

The array schema has exactly the same item, `maxItems` 0–256, graph, expanded type, reference depth and conservative 8,192 indexed-value constraints as the bare POST body. The additional top-level array uses one index plus the entire declared maximum number of element values; the bound is checked before multiplication even if the operation also has an array request. Each request and response is bounded independently. Zero still resolves and validates the element type. Inline scalar, nested array and inline object item types, named array components, reference siblings, omitted, noninteger or out-of-range cardinality, extra constraints and unsupported content, response attributes or statuses are refused. The existing JSON container depth and 64 KiB document limits are not changed.

The server-side `to_response` checks the vector's length before writing one bounded root array with the existing `JsonBuffer` and closed-model writer. It constructs an ordinary 200 JSON response using `Response::json` only after the complete body has been encoded; no partial response is returned on a refused item, count or output size. The client-side `from_response` first uses the existing completed same-response, status, fixed framing, exact declared length, 64 KiB byte, JSON media and content-coding checks. It then parses those caller-supplied bytes once using the existing bounded `JsonTree`, checks the root array's declared length before decoding or allocating the owned output vector, and uses the existing closed-model decoder for every item. Unknown, duplicate, missing, null and mismatched element values retain the existing strict codec refusals; no partial vector is returned. The caller still owns reading the same complete bounded response, the transport, and application policy.

The [independent schema](example/buffered-operation-response-arrays.json) includes a typed GET query returning records, a zero-item response, a templated POST with array request and response, and unchanged object and empty 200 siblings. It checks the ordinary synthetic wire shape and strict bounds. Neither this feature nor the earlier array request support claims compatibility with any particular application, or generates network execution, routes or streaming.

### Explicit empty 200 responses

Only the shared buffered-operation family additionally admits an operation whose sole response is exactly the description-only 200 object:

```json
"responses": {"200": {"description": "Completed"}}
```

This means no returned JSON or other body, not a JSON `null`, an empty JSON object, a zero-length JSON document, or HTTP 204. The description retains the existing nonempty bounded text rule. The object must omit `content` completely and cannot declare `headers`, another response status, a response reference, extensions, or other unsupported members. Null or empty content maps do not mean this contract. The previous explicit `200 application/json` component-reference response remains supported. All older profiles retain their previous JSON-response requirements, and previously valid generated output is unchanged.

For the empty response, the operation's `GetResponse_Name` or `PostResponse_Name` is an empty struct with a `STATUS: u16 = 200` constant and no media-type constant. The same request declaration, path/query conversion and typed JSON POST body rules still apply. The server-side `to_response` constructs the ordinary empty 200 through Fang's public `Response::new`; it does not add a Content-Type or Content-Encoding field. The existing transport supplies the ordinary framing (`Content-Length: 0` for the supported GET/POST responses). A constructor failure is represented by the generated `ResponseConstruction` error, not by an implicit HTTP response.

The client-side `from_response` accepts only an already completed response with status 200, fixed framing declaring exactly zero bytes, and the complete empty body bytes supplied by the caller from that same response. It refuses nonempty supplied bytes or nonzero declared lengths, incomplete responses, other statuses, chunked, close-delimited or other framing, and any Content-Type or Content-Encoding field (even if its value would be permissible for a JSON response). Other initial metadata remains the caller's responsibility. The existing error categories distinguish status, completion, framing, length, media type and content coding. This does not read a response, choose a transport, send a request, or infer body integrity or response association from length alone.

The [independent schema](example/buffered-operation-bodyless.json) contains both exact empty 200 and ordinary JSON response contracts. It exercises the explicit no-body distinction without changing any JSON model, route, transport or existing response codec. This is one bounded response shape, not support for arbitrary response statuses or a claim of full application protocol compatibility.

## Verification

The [targeted workflow](../../.github/workflows/fang-openapi-codegen.yml) builds the native generator with the pinned Rattle revision `3237c1496bb7566637d2bacf51c67d8c984d4e56` and Bazel 9.3.1, then runs the independent test-only [Python fixture](example/oracle.py). It compares exact source bytes against the authored example twice and under reordered object members, exercises refusal and finite resource boundaries, and builds and executes a separate Rattle consumer from the actual generated source. Python is not a generator dependency. No application or network input is used; generated declarations from the finite fixtures are compiled only in the verification job. The buffered server adapter consumer additionally uses the existing in-memory `fang::testing::exchange` API with a synthetic router, exercising actual request and response bytes without opening sockets. The outbound adapter consumer uses the HTTP client's public connector and transport interfaces with fixed in-memory bytes, not a TCP connector or live peer. The query server adapter consumer uses synthetic buffered HTTP/1 exchanges, including the actual whole-request-line boundary; its tighter parser limit is not evidence that the defensive raw-query guard was reached. The query client adapter consumer uses the qualified component encoder and the existing synthetic in-memory outbound transport, comparing exact canonical query and complete-target boundary bytes without using a socket or asserting live peer acceptance. The templated server adapter fixture uses the existing in-memory request exchange against caller-registered synthetic Fang routes, including mismatched raw path or capture bindings, strict typed conversions and exact response bytes. The templated outbound consumer uses the qualified segment encoder and existing synthetic in-memory client transport to compare exact fixed-template request bytes and bounded response conversion, including complete-target boundaries; it performs no actual outbound network operation. The shared buffered-operation fixtures compile both side outputs from one independent schema and exercise combined path/query typing, strict refusals and exact synthetic request/response bytes using existing in-memory server/client interfaces. Complete-target budget and schema-local fixed-path collisions are checked without a socket or live peer. The shared empty-response fixture independently checks exact ordinary empty 200 server bytes, completed fixed-zero response conversion, and refusal of mismatched response status, framing, body size, media and coding alongside an unchanged typed JSON response. The shared POST array fixture independently checks bare array request bytes, declared and indexed value bounds, strict element decoding, zero-item and overflow behavior, and preservation of ordinary object and empty-response contracts through existing in-memory server/client interfaces. The shared response array fixture checks bare array response bytes, bounded encode/decode, zero and excessive lengths, strict element and response metadata refusals, and schema bounds independently of any live peer.

The [model-only run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52568723332) at `bcd6e8a` and the [single-operation run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52576052267/job/162680390017) at `27464d4` passed the generator build, deterministic and refusal fixtures, and generated consumer checks. The [multi-operation GET run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52583939642/job/162707772431) at `0594fef9` also passed the proof-enabled native generator build, deterministic and bounded refusal fixtures, and the compiled/executed generated consumer. The [literal POST run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52590282805/job/162729701700) at `5383c354` passed the proof-enabled native generator build, deterministic and bounded refusal fixtures, and the compiled/executed generated consumer. The [mixed-method run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52595600685/job/162747999045) at `f93f8c77` passed the proof-enabled native generator build, deterministic and bounded refusal fixtures, and the compiled/executed generated consumer. The [scalar-codec run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52601727874/job/162769077170) at `86b38b6a` passed the proof-enabled native generator build, deterministic and bounded refusal fixtures, and the compiled/executed generated consumer. The [bounded-array run](https://github.com/hvckfy/Rattle-Fang/actions/runs/52613035219/job/162807917636) at `58262e3c` passed the proof-enabled native generator build, deterministic and bounded refusal fixtures, and the compiled/executed generated consumer. These are historical results for the earlier profiles; exact hosted verification of the local model-reference, bounded reference-array and combined operation/codec extensions is required. Proof-enabled builds and finite fixtures do not establish complete OpenAPI conformance or a formal generator-correctness theorem.

The separate [OpenAPI description evaluation](../../docs/OPENAPI_EVALUATION.md) continues to cover application-authored descriptions and finite route/consumer evidence. This generator does not replace that evaluation.
