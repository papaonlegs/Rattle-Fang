"""Independent fixed-source, order, refusal and bound fixtures for the native tool."""
import copy
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
GENERATOR = Path(sys.argv[1]).resolve()
FIXTURE = (HERE / "schema.json").read_bytes()
EXPECTED = (HERE / "expected.rt.txt").read_bytes()


def encode(document):
    return json.dumps(document, ensure_ascii=True, separators=(",", ":")).encode("ascii")


def invoke(data, *arguments):
    return subprocess.run(
        [str(GENERATOR), *arguments], input=data, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=20, check=False,
    )


def accept(data, *arguments):
    result = invoke(data, *arguments)
    if result.returncode != 0 or result.stderr:
        raise AssertionError("positive fixture refused")
    if not result.stdout.startswith(b"#![dialect(Rust)]\n") or len(result.stdout) > 65536:
        raise AssertionError("positive fixture output is not bounded source")
    return result.stdout


def reject(data, *arguments):
    result = invoke(data, *arguments)
    if result.returncode != 1 or result.stdout != b"" or not result.stderr:
        raise AssertionError("negative fixture accepted, crashed, or emitted output")


def document(schemas):
    return {
        "openapi": "3.2.0", "info": {"title": "Synthetic", "version": "1"},
        "paths": {}, "components": {"schemas": schemas},
    }


def model(properties, required=()):
    return {
        "type": "object", "properties": properties,
        "required": list(required), "additionalProperties": False,
    }


def prop(schema):
    return encode(document({"Sample": model({"value": schema})}))


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def arrays(count):
    schema = {"type": "string"}
    for _ in range(count):
        schema = {"type": "array", "items": schema}
    return schema


def chain(count):
    schemas = {}
    for i in range(count):
        field = ref("M" + str(i + 1)) if i + 1 < count else {"type": "boolean"}
        schemas["M" + str(i)] = model({"value": field}, ["value"])
    return encode(document(schemas))


def reverse_members(value):
    if isinstance(value, dict):
        return {key: reverse_members(value[key]) for key in reversed(value)}
    if isinstance(value, list):
        return [reverse_members(item) for item in value]
    return value


# The expected file is authored independently. Do not generate the oracle from
# the implementation. A second generation and reversed input object order
# must produce exactly the same bytes.
if accept(FIXTURE) != EXPECTED or accept(FIXTURE) != EXPECTED:
    raise AssertionError("fixed source mismatch")
original = json.loads(FIXTURE)
if accept(encode(reverse_members(original))) != EXPECTED:
    raise AssertionError("member order changed generated source")
info = copy.deepcopy(original)
info["info"]["title"] = 'braces {}, commas, escaped quote ", backslash \\ and Unicode Ä'
if accept(encode(info)) != EXPECTED:
    raise AssertionError("non-emitted info text changed generated source")

# Legal scalar/array/ref declarations and finite identifier bounds.
small = document({"Sample": model({"value": {"type": "boolean"}}, ["value"])})
if b"    pub f_value: bool,\n" not in accept(encode(small)):
    raise AssertionError("required scalar type was not generated")
small = document({"Sample": model({"value": arrays(4)})})
if b"    pub f_value: Option<Vec<Vec<Vec<Vec<String>>>>>,\n" not in accept(encode(small)):
    raise AssertionError("bounded nested optional array was not generated")
accept(chain(8))
accept(encode(document({"M" + str(i): model({}) for i in range(16)})))
accept(encode(document({"Sample": model({"p" + str(i): {"type": "string"} for i in range(16)})})))
accept(encode(document({"A" * 64: model({"f" * 64: {"type": "string"}})})))
# Conservative expansion weight = 1 + 15*(1+16) = 256.
leaf = model({"p" + str(i): {"type": "boolean"} for i in range(15)})
accept(encode(document({"Leaf": leaf, "Root": model({"r" + str(i): ref("Leaf") for i in range(15)})})))
padded = FIXTURE + b" " * (65536 - len(FIXTURE))
if accept(padded) != EXPECTED:
    raise AssertionError("exact input cap did not retain the same source")

# Every refused schema must exit normally with error status and no stdout.
for schema in (
    {"type": "unknown"},
    {"type": "number"},
    {"type": ["boolean", "null"]},
    {"type": "integer"},
    {"type": "integer", "format": "uint64"},
    {"type": "integer", "format": "int64", "minimum": 0},
    {"type": "string", "format": "email"},
    {"type": "string", "default": "value"},
    {"type": "string", "enum": ["value"]},
    {"oneOf": [{"type": "boolean"}, {"type": "string"}]},
    {"type": "object", "properties": {}, "additionalProperties": False},
    {"type": "array"},
    {"type": "array", "items": {"type": "boolean"}, "maxItems": 8},
    {"$ref": "https://example.invalid/schema"},
    {"$ref": "#/components/schemas/Missing"},
    {"$ref": "#/components/schemas/Sample"},
    {"$ref": "#/components/schemas/Sample/extra"},
    {"$ref": "#/components/schemas/Sample", "type": "string"},
    arrays(5),
    True, False, None,
):
    reject(prop(schema))

reject(chain(9))
reject(encode(document({"A": model({"b": ref("B")}), "B": model({"a": ref("A")})})))
reject(encode(document({"A": model({"items": {"type": "array", "items": ref("A")}})})))
reject(encode(document({"M" + str(i): model({}) for i in range(17)})))
reject(encode(document({"Sample": model({"p" + str(i): {"type": "boolean"} for i in range(17)})})))
reject(encode(document({"A" * 65: model({})})))
reject(encode(document({"Sample": model({"f" * 65: {"type": "boolean"}})})))
reject(encode(document({"Leaf": leaf, "Root": model({"r" + str(i): ref("Leaf") for i in range(16)})})))
for bad in ("with-dash", "with.dot", " space", "9name", "a;\n", "nonASCIIä"):
    reject(encode(document({bad: model({})})))
    reject(encode(document({"Sample": model({bad: {"type": "boolean"}})})))
reject(encode(document({"Sample": model({"value": {"type": "string"}}, ["noSuchField"])})))
reject(encode(document({"Sample": model({"value": {"type": "string"}}, ["value", "value"])})))
reject(encode(document({"Sample": {"type": "object", "properties": {}}})))
reject(encode(document({"Sample": {"type": "object", "properties": {}, "additionalProperties": True}})))
reject(encode(document({"Sample": {"type": "object", "properties": [], "additionalProperties": False}})))
reject(encode(document({"Sample": {"type": "boolean"}})))
reject(encode(document({})))

for key, value in (
    ("openapi", "3.1.0"),
    ("paths", {"/sample": {}}),
    ("webhooks", {}),
    ("security", []),
    ("components", {"schemas": {"Sample": model({})}, "responses": {}}),
    ("info", {"title": "", "version": "1"}),
    ("info", {"title": "x", "version": "1", "description": "not supported"}),
):
    invalid = copy.deepcopy(original)
    invalid[key] = value
    reject(encode(invalid))

reject(b"")
reject(b"\xff")
reject(b"{}")
reject(b"{")
reject(FIXTURE + b"{}")
reject(FIXTURE + b" " * (65537 - len(FIXTURE)))
# The base parser accepts repeated/escaped names; the generator's subset does
# not. Replace only the named occurrence and retain an otherwise valid document.
compact = encode(original)
reject(compact.replace(b'"openapi":"3.2.0"', b'"openapi":"3.2.0","openapi":"3.2.0"', 1))
reject(compact.replace(b'"Task":', b'"\\u0054ask":', 1))
reject(compact.replace(b'"Task":', b'"Task":{},"Task":', 1))
reject(compact.replace(b'"active":', b'"active":{},"active":', 1))
reject(compact.replace(b'"#/components/schemas/Address"', b'"#/components/schemas/\\u0041ddress"', 1))
reject(json.dumps(document({"é": model({})}), ensure_ascii=False).encode("utf-8"))

# Independently authored operation contracts. The old invocation remains
# model-only; the literal GET mode must be explicit, not inferred.
GET_MODE = "--literal-get"
get_fixture = (HERE / "literal-get.json").read_bytes()
get_expected = (HERE / "literal-get.expected.rt.txt").read_bytes()
root_get_fixture = (HERE / "literal-root-get.json").read_bytes()
root_get_expected = (HERE / "literal-root-get.expected.rt.txt").read_bytes()
multi_get_fixture = (HERE / "literal-multi-get.json").read_bytes()
multi_get_expected = (HERE / "literal-multi-get.expected.rt.txt").read_bytes()
get_document = json.loads(get_fixture)
sample_path = "/items/current"


def accept_get(data):
    return accept(data, GET_MODE)


def reject_get(data):
    reject(data, GET_MODE)


def operation(doc):
    return doc["paths"][sample_path]["get"]


def response(doc):
    return operation(doc)["responses"]["200"]


def media(doc):
    return response(doc)["content"]["application/json"]


def changed_get(edit):
    doc = copy.deepcopy(get_document)
    edit(doc)
    return encode(doc)


def with_path(path):
    doc = copy.deepcopy(get_document)
    doc["paths"] = {path: doc["paths"][sample_path]}
    return encode(doc)


for fixture, expected in (
    (get_fixture, get_expected),
    (root_get_fixture, root_get_expected),
    (multi_get_fixture, multi_get_expected),
):
    reject(fixture)
    if accept_get(fixture) != expected or accept_get(fixture) != expected:
        raise AssertionError("fixed literal GET source mismatch")
    if accept_get(encode(reverse_members(json.loads(fixture)))) != expected:
        raise AssertionError("member order changed literal GET source")

reject_get(FIXTURE)
reject(get_fixture, "--unsupported-mode")
reject(get_fixture, GET_MODE, GET_MODE)
reject(FIXTURE, "")
if accept_get(get_fixture + b" " * (65536 - len(get_fixture))) != get_expected:
    raise AssertionError("exact GET input cap did not retain the same source")
reject_get(get_fixture + b" " * (65537 - len(get_fixture)))

for path in ("/" + "A" * 63, "/a-B_9/z"):
    if f'    pub const PATH: &\'static str = "{path}";\n'.encode() not in accept_get(with_path(path)):
        raise AssertionError("valid literal path changed")
for path in (
    "", "items/current", "/items/", "/items//current", "//", "/{item}",
    "/a.b", "/a?b", "/a#b", "/a%20b", "/a b", "/a\"b", "/a\nb",
    "/café", "/" + "A" * 64,
):
    reject_get(with_path(path))

for value in ("_" + "X" * 63, "match"):
    source = accept_get(changed_get(lambda doc: operation(doc).__setitem__("operationId", value)))
    if f"pub struct GetRequest_{value} {{}}\n".encode() not in source:
        raise AssertionError("valid operation identifier changed")
for value in ("", "9Item", "item-name", "a" * 65, "a b", "a\nb", "café", None, 1):
    reject_get(changed_get(lambda doc: operation(doc).__setitem__("operationId", value)))

for description in ("a" * 256, 'Quotes " and backslash \\ and Unicode Ä'):
    if accept_get(changed_get(lambda doc: response(doc).__setitem__("description", description))) != get_expected:
        raise AssertionError("description leaked into generated source")
for description in ("", "a" * 257, "é" * 129, None, False):
    reject_get(changed_get(lambda doc: response(doc).__setitem__("description", description)))

# Refuse unsupported path, operation, response, media and schema members.
# A valid-looking partial operation must never silently discard the rest.
for change in (
    lambda doc: doc["paths"].update({"/other": {"post": operation(doc)}}),
    lambda doc: doc["paths"][sample_path].update({"post": operation(doc)}),
    lambda doc: doc["paths"][sample_path].update({"parameters": []}),
    lambda doc: doc["paths"][sample_path].pop("get"),
    lambda doc: doc["paths"].__setitem__(sample_path, []),
    lambda doc: operation(doc).update({"parameters": []}),
    lambda doc: operation(doc).update({"requestBody": {}}),
    lambda doc: operation(doc).update({"summary": "extra"}),
    lambda doc: operation(doc).update({"security": []}),
    lambda doc: operation(doc).pop("operationId"),
    lambda doc: operation(doc).pop("responses"),
    lambda doc: operation(doc)["responses"].update({"204": response(doc)}),
    lambda doc: operation(doc)["responses"].update({"default": response(doc)}),
    lambda doc: operation(doc)["responses"].pop("200"),
    lambda doc: operation(doc).__setitem__("responses", []),
    lambda doc: response(doc).update({"headers": {}}),
    lambda doc: response(doc).pop("description"),
    lambda doc: response(doc).pop("content"),
    lambda doc: response(doc)["content"].update({"text/plain": media(doc)}),
    lambda doc: response(doc)["content"].pop("application/json"),
    lambda doc: media(doc).update({"example": {}}),
    lambda doc: media(doc).pop("schema"),
    lambda doc: media(doc).__setitem__("schema", {"type": "string"}),
    lambda doc: media(doc).__setitem__("schema", ref("Missing")),
    lambda doc: media(doc).__setitem__("schema", {"$ref": "#/components/schemas/Item", "type": "object"}),
    lambda doc: doc.update({"servers": []}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["components"]["schemas"]["Item"].update({"additionalProperties": True}),
    lambda doc: doc["components"]["schemas"]["Label"]["properties"].update({"nested": ref("Item")}),
):
    reject_get(changed_get(change))

# A reference to another existing object changes the declared response
# type, not just its method, path or operation identifier.
retargeted = accept_get(changed_get(lambda doc: media(doc).__setitem__("schema", ref("Label"))))
if b"    pub body: Model_Label,\n" not in retargeted:
    raise AssertionError("response schema reference did not select its model")

get_compact = encode(get_document)
for old, new in (
    (b'"/items/current":', b'"/items/current":{},"/items/current":'),
    (b'"/items/current":', b'"/\\u0069tems/current":'),
    (b'"get":', b'"\\u0067et":'),
    (b'"operationId":', b'"operationId":"CurrentItem","operationId":'),
    (b'"CurrentItem"', b'"\\u0043urrentItem"'),
    (b'"responses":', b'"responses":{},"responses":'),
    (b'"200":', b'"200":{},"200":'),
    (b'"application/json":', b'"application/json":{},"application/json":'),
    (b'"schema":', b'"schema":{},"schema":'),
    (b'"#/components/schemas/Item"', b'"#/components/schemas/\\u0049tem"'),
):
    invalid = get_compact.replace(old, new, 1)
    if invalid == get_compact:
        raise AssertionError("malformed fixture replacement did not apply")
    reject_get(invalid)

# The multi-path golden checks ASCII case ordering, proper-prefix ordering,
# case-distinct operation IDs, a model name shared with an operation ID and
# model reuse. Every exact output is also compared against reordered members.
multi_document = json.loads(multi_get_fixture)


def counted_paths(count):
    doc = copy.deepcopy(get_document)
    doc["paths"] = {}
    for i in reversed(range(count)):
        item = copy.deepcopy(get_document["paths"][sample_path])
        item["get"]["operationId"] = "Read" + str(i)
        doc["paths"]["/p" + str(i)] = item
    return encode(doc)


eight = accept_get(counted_paths(8))
offset = -1
for i in range(8):
    request = f"pub struct GetRequest_Read{i} {{}}\n".encode()
    response_type = f"pub struct GetResponse_Read{i} {{\n    pub body: Model_Item,\n}}\n".encode()
    path = f'    pub const PATH: &\'static str = "/p{i}";\n'.encode()
    if eight.count(request) != 1 or eight.count(response_type) != 1 or eight.count(path) != 1:
        raise AssertionError("bounded path set missing or duplicating a declaration")
    request_offset = eight.index(request)
    if request_offset <= offset or not request_offset < eight.index(path) < eight.index(response_type):
        raise AssertionError("path declarations out of order or mismatched")
    offset = eight.index(response_type)
reject_get(counted_paths(9))

# Conditions in later paths must be checked before any source is returned.
# A complete earlier operation cannot excuse a duplicate ID or a malformed
# later operation, even when both refer to an otherwise valid schema.
for change in (
    lambda get: get.__setitem__("operationId", "Label"),
    lambda get: get.update({"requestBody": {}}),
    lambda get: get["responses"]["200"]["content"]["application/json"].__setitem__("schema", ref("Missing")),
):
    invalid = copy.deepcopy(multi_document)
    change(invalid["paths"]["/z"]["get"])
    reject_get(encode(invalid))

invalid = copy.deepcopy(multi_document)
invalid["paths"]["/z"]["post"] = invalid["paths"]["/z"].pop("get")
reject_get(encode(invalid))

# Preserve two complete valid paths in the input before a duplicated
# later key or an escaped spelling. A decoder must not collapse either
# into the ordinary case before the generator validates object keys.
multi_compact = encode(reverse_members(multi_document))
for old, new in (
    (b'"/z":', b'"/z":{},"/z":'),
    (b'"/z":', b'"/\\u007a":{},"/z":'),
    (b'"/z":', b'"/\\u007a":'),
    (b'"operationId":"Zed"', b'"operationId":"Zed","operationId":"Zed"'),
):
    invalid = multi_compact.replace(old, new, 1)
    if invalid == multi_compact:
        raise AssertionError("malformed fixture replacement did not apply")
    reject_get(invalid)

# POST declarations use a separate explicit mode and a distinct typed
# body contract on each side. The two operations deliberately swap models.
POST_MODE = "--literal-post"
post_fixture = (HERE / "literal-post.json").read_bytes()
post_expected = (HERE / "literal-post.expected.rt.txt").read_bytes()
post_document = json.loads(post_fixture)


def accept_post(data):
    return accept(data, POST_MODE)


def reject_post(data):
    reject(data, POST_MODE)


def changed_post(edit):
    doc = copy.deepcopy(post_document)
    edit(doc["paths"]["/record/review"]["post"])
    return encode(doc)


def request_body(post):
    return post["requestBody"]


def request_media(post):
    return request_body(post)["content"]["application/json"]


def post_response(post):
    return post["responses"]["200"]


def post_response_media(post):
    return post_response(post)["content"]["application/json"]


if accept_post(post_fixture) != post_expected or accept_post(post_fixture) != post_expected:
    raise AssertionError("fixed literal POST source mismatch")
if accept_post(encode(reverse_members(post_document))) != post_expected:
    raise AssertionError("member order changed literal POST source")
reject(post_fixture)
reject_get(post_fixture)
for other in (FIXTURE, get_fixture, root_get_fixture, multi_get_fixture):
    reject_post(other)
reject(post_fixture, POST_MODE, GET_MODE)
reject(post_fixture, GET_MODE, POST_MODE)
reject(post_fixture, POST_MODE, POST_MODE)
if accept_post(post_fixture + b" " * (65536 - len(post_fixture))) != post_expected:
    raise AssertionError("exact POST input cap did not retain the same source")
reject_post(post_fixture + b" " * (65537 - len(post_fixture)))


def counted_post_paths(count):
    doc = copy.deepcopy(post_document)
    doc["paths"] = {}
    for i in reversed(range(count)):
        item = copy.deepcopy(post_document["paths"]["/record"])
        item["post"]["operationId"] = "Write" + str(i)
        doc["paths"]["/p" + str(i)] = item
    return encode(doc)


eight_post = accept_post(counted_post_paths(8))
offset = -1
for i in range(8):
    request = f"pub struct PostRequest_Write{i} {{\n    pub body: Model_Draft,\n}}\n".encode()
    response_type = f"pub struct PostResponse_Write{i} {{\n    pub body: Model_Receipt,\n}}\n".encode()
    path = f'    pub const PATH: &\'static str = "/p{i}";\n'.encode()
    if eight_post.count(request) != 1 or eight_post.count(response_type) != 1 or eight_post.count(path) != 1:
        raise AssertionError("bounded POST set missing or duplicating declaration")
    if not offset < eight_post.index(request) < eight_post.index(path) < eight_post.index(response_type):
        raise AssertionError("POST declarations out of order or mismatched")
    offset = eight_post.index(response_type)
reject_post(counted_post_paths(9))

# Exercise the common literal-path restriction from the POST mode too.
for path in ("/", "/" + "A" * 63, "/a-B_9/z"):
    valid = copy.deepcopy(post_document)
    valid["paths"] = {path: valid["paths"]["/record"]}
    if f'    pub const PATH: &\'static str = "{path}";\n'.encode() not in accept_post(encode(valid)):
        raise AssertionError("valid POST path changed")
for path in ("/record/", "//", "/{record}", "/" + "A" * 64):
    invalid = copy.deepcopy(post_document)
    invalid["paths"][path] = invalid["paths"].pop("/record/review")
    reject_post(encode(invalid))

# A later invalid operation must refuse the entire input, including all
# declarations for its valid earlier operation. No constraints are ignored.
for required in (False, None, "true", 1, [], {}):
    reject_post(changed_post(lambda post: request_body(post).__setitem__("required", required)))

for change in (
    lambda post: post.__setitem__("operationId", "submit"),
    lambda post: post.pop("operationId"),
    lambda post: post.__setitem__("operationId", "invalid-id"),
    lambda post: post.update({"parameters": []}),
    lambda post: post.pop("requestBody"),
    lambda post: post.pop("responses"),
    lambda post: post.__setitem__("requestBody", []),
    lambda post: request_body(post).pop("required"),
    lambda post: request_body(post).pop("content"),
    lambda post: request_body(post).update({"description": "extra"}),
    lambda post: request_body(post).update({"$ref": "#/components/requestBodies/Other"}),
    lambda post: request_body(post)["content"].update({"text/plain": request_media(post)}),
    lambda post: request_body(post)["content"].pop("application/json"),
    lambda post: request_media(post).update({"example": {}}),
    lambda post: request_media(post).pop("schema"),
    lambda post: request_media(post).__setitem__("schema", {"type": "string"}),
    lambda post: request_media(post).__setitem__("schema", ref("Missing")),
    lambda post: request_media(post).__setitem__("schema", {"$ref": "#/components/schemas/Receipt", "type": "object"}),
    lambda post: post["responses"].update({"201": post_response(post)}),
    lambda post: post_response(post).pop("description"),
    lambda post: post_response(post).__setitem__("description", ""),
    lambda post: post_response_media(post).__setitem__("schema", ref("Missing")),
    lambda post: post_response_media(post).update({"example": {}}),
):
    reject_post(changed_post(change))

invalid = copy.deepcopy(post_document)
invalid["paths"]["/record/review"]["get"] = invalid["paths"]["/record/review"].pop("post")
reject_post(encode(invalid))
invalid = copy.deepcopy(post_document)
invalid["paths"]["/record/review"]["parameters"] = []
reject_post(encode(invalid))

# Retarget only one side and ensure it changes that declaration without
# altering the opposite model or the previously emitted operation.
retargeted = accept_post(changed_post(lambda post: request_media(post).__setitem__("schema", ref("Draft"))))
if b"pub struct PostRequest_review {\n    pub body: Model_Draft,\n}\n" not in retargeted:
    raise AssertionError("POST request reference did not select its model")
if b"pub struct PostResponse_review {\n    pub body: Model_Draft,\n}\n" not in retargeted:
    raise AssertionError("changing POST request altered its response model")
retargeted = accept_post(changed_post(lambda post: post_response_media(post).__setitem__("schema", ref("Receipt"))))
if b"pub struct PostRequest_review {\n    pub body: Model_Receipt,\n}\n" not in retargeted:
    raise AssertionError("changing POST response altered its request model")
if b"pub struct PostResponse_review {\n    pub body: Model_Receipt,\n}\n" not in retargeted:
    raise AssertionError("POST response reference did not select its model")

# Isolate repeated and alternate literal spellings in the later request
# body, after the first path has already been fully specified on input.
post_ordered = copy.deepcopy(post_document)
post_ordered["paths"] = {
    "/record": post_document["paths"]["/record"],
    "/record/review": post_document["paths"]["/record/review"],
}
post_compact = encode(post_ordered)
later_offset = post_compact.index(b'"/record/review":')
earlier = post_compact[:later_offset]
later = post_compact[later_offset:]
for old, new in (
    (b'"/record/review":', b'"/record/review":{},"/record/review":'),
    (b'"/record/review":', b'"/record/\\u0072eview":{},"/record/review":'),
    (b'"post":', b'"\\u0070ost":'),
    (b'"requestBody":', b'"\\u0072equestBody":'),
    (b'"requestBody":', b'"requestBody":{},"requestBody":'),
    (b'"required":true', b'"required":true,"required":true'),
    (b'"required":true', b'"\\u0072equired":true'),
    (b'"content":', b'"content":{},"content":'),
    (b'"application/json":', b'"application/json":{},"application/json":'),
    (b'"schema":', b'"schema":{},"schema":'),
    (b'"#/components/schemas/Receipt"', b'"#/components/schemas/\\u0052eceipt"'),
):
    invalid = later.replace(old, new, 1)
    if invalid == later:
        raise AssertionError("malformed POST replacement did not apply")
    reject_post(earlier + invalid)

# The mixed mode admits both methods on one literal path. Existing flags
# retain their separate profiles and cannot silently omit the other method.
MIXED_MODE = "--literal-operations"
mixed_fixture = (HERE / "literal-operations.json").read_bytes()
mixed_expected = (HERE / "literal-operations.expected.rt.txt").read_bytes()
mixed_document = json.loads(mixed_fixture)


def accept_mixed(data):
    return accept(data, MIXED_MODE)


def reject_mixed(data):
    reject(data, MIXED_MODE)


if accept_mixed(mixed_fixture) != mixed_expected or accept_mixed(mixed_fixture) != mixed_expected:
    raise AssertionError("fixed mixed operation source mismatch")
if accept_mixed(encode(reverse_members(mixed_document))) != mixed_expected:
    raise AssertionError("path or method member order changed mixed source")
reject(mixed_fixture)
reject_get(mixed_fixture)
reject_post(mixed_fixture)
reject_mixed(FIXTURE)
reject(mixed_fixture, MIXED_MODE, GET_MODE)
reject(mixed_fixture, MIXED_MODE, POST_MODE)
reject(mixed_fixture, MIXED_MODE, MIXED_MODE)
reject(mixed_fixture, GET_MODE, MIXED_MODE)
reject(mixed_fixture, POST_MODE, MIXED_MODE)

# Homogeneous inputs retain the same declarations, with only the header
# changed when the caller selects the mixed mode instead of a method flag.
for fixture, expected, header in (
    (get_fixture, get_expected, b"literal GET contract."),
    (root_get_fixture, root_get_expected, b"literal GET contract."),
    (multi_get_fixture, multi_get_expected, b"literal GET contract."),
    (post_fixture, post_expected, b"literal POST contract."),
):
    mixed_homogeneous_expected = expected.replace(header, b"literal operation contracts.", 1)
    if accept_mixed(fixture) != mixed_homogeneous_expected:
        raise AssertionError("mixed homogeneous declarations differ")
if accept_mixed(mixed_fixture + b" " * (65536 - len(mixed_fixture))) != mixed_expected:
    raise AssertionError("exact mixed input cap did not retain the same source")
reject_mixed(mixed_fixture + b" " * (65537 - len(mixed_fixture)))


# Four shared paths produce eight operations, not four. The extra GET
# uses a fifth path without reaching any path-count limit.
def mixed_paths(shared_count, extra_get):
    doc = copy.deepcopy(mixed_document)
    doc["paths"] = {}
    if extra_get:
        get = copy.deepcopy(mixed_document["paths"]["/unit"]["get"])
        get["operationId"] = "ReadExtra"
        doc["paths"]["/extra"] = {"get": get}
    for i in reversed(range(shared_count)):
        item = copy.deepcopy(mixed_document["paths"]["/unit"])
        item["post"]["operationId"] = "Write" + str(i)
        item["get"]["operationId"] = "Read" + str(i)
        doc["paths"]["/p" + str(i)] = item
    return encode(doc)


mixed_eight = accept_mixed(mixed_paths(4, False))
offset = -1
for i in range(4):
    get_request = f"pub struct GetRequest_Read{i} {{}}\n".encode()
    get_response = f"pub struct GetResponse_Read{i} {{\n    pub body: Model_Snapshot,\n}}\n".encode()
    post_request = f"pub struct PostRequest_Write{i} {{\n    pub body: Model_Change,\n}}\n".encode()
    post_response_type = f"pub struct PostResponse_Write{i} {{\n    pub body: Model_UpdateResult,\n}}\n".encode()
    path = f'    pub const PATH: &\'static str = "/p{i}";\n'.encode()
    for declaration in (get_request, get_response, post_request, post_response_type):
        if mixed_eight.count(declaration) != 1:
            raise AssertionError("bounded mixed set missing or duplicating declaration")
    if mixed_eight.count(path) != 2:
        raise AssertionError("both operations must retain the shared path")
    get_offset = mixed_eight.index(get_request)
    get_end = mixed_eight.index(get_response)
    post_offset = mixed_eight.index(post_request)
    post_end = mixed_eight.index(post_response_type)
    if not offset < get_offset < get_end < post_offset < post_end:
        raise AssertionError("mixed operation order did not follow path then method")
    if path not in mixed_eight[get_offset:get_end] or path not in mixed_eight[post_offset:post_end]:
        raise AssertionError("mixed operation path declaration mismatch")
    offset = post_end
reject_mixed(mixed_paths(4, True))
reject_mixed(counted_paths(9))

# Exercise validation after a valid GET on the same path or after both
# operations on the preceding path. No earlier partial output is accepted.
for change in (
    lambda doc: doc["paths"].__setitem__("/unit/history", {}),
    lambda doc: doc["paths"]["/unit"].update({"parameters": []}),
    lambda doc: doc["paths"]["/unit"].update({"summary": "extra"}),
    lambda doc: doc["paths"]["/unit"].update({"delete": {}}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"requestBody": {}}),
    lambda doc: doc["paths"]["/unit"]["post"].update({"parameters": []}),
    lambda doc: doc["paths"]["/unit"]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"]["/unit"]["post"]).__setitem__("required", False),
    lambda doc: request_media(doc["paths"]["/unit"]["post"]).__setitem__("schema", ref("Missing")),
    lambda doc: post_response_media(doc["paths"]["/unit"]["post"]).__setitem__("schema", ref("Missing")),
    lambda doc: post_response_media(doc["paths"]["/unit/history"]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"]["/unit"]["post"].__setitem__("operationId", "read"),
    lambda doc: doc["paths"]["/unit/history"]["get"].__setitem__("operationId", "update"),
    lambda doc: doc["paths"]["/unit/history"]["get"].__setitem__("operationId", "read"),
):
    invalid = copy.deepcopy(mixed_document)
    change(invalid)
    reject_mixed(encode(invalid))

# Case-distinct IDs remain distinct across methods as well as within a
# method. Rename only the POST; its same-path GET keeps the lower-case ID.
distinct = copy.deepcopy(mixed_document)
distinct["paths"]["/unit"]["post"]["operationId"] = "Read"
distinct_source = accept_mixed(encode(distinct))
if b"pub struct GetRequest_read {}\n" not in distinct_source or b"pub struct PostRequest_Read {\n" not in distinct_source:
    raise AssertionError("case-distinct mixed IDs changed")

mixed_compact = encode(mixed_document)
for old, new in (
    (b'"/unit/history":', b'"/unit/history":{},"/unit/history":'),
    (b'"/unit/history":', b'"/unit/\\u0068istory":{},"/unit/history":'),
    (b'"/unit":', b'"/\\u0075nit":'),
    (b'"post":', b'"post":{},"post":'),
    (b'"post":', b'"\\u0070ost":'),
    (b'"get":{"operationId":"history"', b'"get":{},"get":{"operationId":"history"'),
    (b'"get":{"operationId":"read"', b'"\\u0067et":{"operationId":"read"'),
    (b'"operationId":"update"', b'"operationId":"update","operationId":"update"'),
    (b'"requestBody":', b'"requestBody":{},"requestBody":'),
    (b'"requestBody":', b'"\\u0072equestBody":'),
):
    invalid = mixed_compact.replace(old, new, 1)
    if invalid == mixed_compact:
        raise AssertionError("malformed mixed replacement did not apply")
    reject_mixed(invalid)

# Closed scalar codecs are explicitly selected. Other modes retain
# their previous representations, even for the same scalar schema.
CODEC_MODE = "--json-codecs"
codec_fixture = (HERE / "scalar-codecs.json").read_bytes()
codec_expected = (HERE / "scalar-codecs.expected.rt.txt").read_bytes()
codec_document = json.loads(codec_fixture)


def accept_codecs(data):
    return accept(data, CODEC_MODE)


def reject_codecs(data):
    reject(data, CODEC_MODE)


if accept_codecs(codec_fixture) != codec_expected or accept_codecs(codec_fixture) != codec_expected:
    raise AssertionError("fixed closed scalar codec source mismatch")
if accept_codecs(encode(reverse_members(codec_document))) != codec_expected:
    raise AssertionError("member order changed closed scalar codec source")
model_only = b"""#![dialect(Rust)]

// Generated by fang-openapi-codegen; schema types only.

pub struct Model_Empty {
}

pub struct Model_Optional {
    pub f_flag: Option<bool>,
    pub f_n32: Option<i32>,
    pub f_n64: Option<i64>,
    pub f_text: Option<String>,
}

pub struct Model_Required {
    pub f_flag: bool,
    pub f_n32: i32,
    pub f_n64: i64,
    pub f_text: String,
}

pub struct Model_Text {
    pub f_x: String,
}

"""
if accept(codec_fixture) != model_only:
    raise AssertionError("default mode changed or emitted implicit codecs")
for mode in (GET_MODE, POST_MODE, MIXED_MODE):
    reject(codec_fixture, mode)
    reject(codec_fixture, CODEC_MODE, mode)
    reject(codec_fixture, mode, CODEC_MODE)
reject(codec_fixture, CODEC_MODE, CODEC_MODE)
for other in (FIXTURE, get_fixture, root_get_fixture, multi_get_fixture, post_fixture, mixed_fixture):
    reject_codecs(other)

padded_codec = codec_fixture + b" " * (65536 - len(codec_fixture))
if accept_codecs(padded_codec) != codec_expected:
    raise AssertionError("exact codec input cap did not retain the same source")
reject_codecs(padded_codec + b" ")

# The same finite schema fits model-only output but exceeds the separate
# codec source cap. Reject rather than returning a truncated declaration.
wide_codec = encode(document({
    "Model" + str(i): model({
        "f" + "x" * 60 + str(j): {"type": "boolean"} for j in range(16)
    })
    for i in range(16)
}))
if len(wide_codec) >= 65536:
    raise AssertionError("codec output-bound fixture exceeded input cap")
accept(wide_codec)
reject_codecs(wide_codec)
for properties in (
    {"value": arrays(1)},
    {"value": arrays(4)},
    {"value": ref("Missing")},
    {"value": {"type": "string", "format": "email"}},
    {"value": {"type": "string", "default": "value"}},
    {"value": {"type": "integer", "format": "int32", "minimum": 0}},
    {"value": {"type": ["boolean", "null"]}},
    {"value": {"type": "string", "enum": ["value"]}},
    {"value": {"type": "object", "properties": {}, "additionalProperties": False}},
):
    schema = document({"Sample": model(properties), "Target": model({})})
    reject_codecs(encode(schema))
    schema["components"]["schemas"]["Sample"]["required"] = list(properties)
    reject_codecs(encode(schema))
for change in (
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["components"]["schemas"]["Empty"].pop("additionalProperties"),
    lambda doc: doc["components"]["schemas"]["Required"].update({"additionalProperties": True}),
    lambda doc: doc["components"]["schemas"]["Optional"]["properties"].update({"n32": {"type": "number"}}),
):
    invalid = copy.deepcopy(codec_document)
    change(invalid)
    reject_codecs(encode(invalid))

# Bounded scalar arrays extend only the explicit codec mode. Existing
# scalar-only golden above is byte-identical; no other mode strips maxItems.
array_fixture = (HERE / "array-codecs.json").read_bytes()
array_expected = (HERE / "array-codecs.expected.rt.txt").read_bytes()
array_document = json.loads(array_fixture)

if accept_codecs(array_fixture) != array_expected or accept_codecs(array_fixture) != array_expected:
    raise AssertionError("fixed bounded array codec source mismatch")
if accept_codecs(encode(reverse_members(array_document))) != array_expected:
    raise AssertionError("schema member order changed bounded array source")
reject(array_fixture)

combined = accept_codecs(encode(document({"Combined": model({
    "flag": {"type": "boolean"},
    "labels": {"type": "array", "items": {"type": "string"}, "maxItems": 1},
}, ["flag"])})))
if b"    pub f_flag: bool,\n" not in combined or b"    pub f_labels: Option<Vec<String>>,\n" not in combined:
    raise AssertionError("scalar/array combination changed type layout")
if b"decode_array_string(&value, 1)" not in combined or b'decode_bool(&root.field("flag")' not in combined:
    raise AssertionError("scalar/array combination lost typed decoding")
for fixture, mode in ((get_fixture, GET_MODE), (post_fixture, POST_MODE), (mixed_fixture, MIXED_MODE)):
    with_array_model = json.loads(fixture)
    with_array_model["components"]["schemas"]["Bounded"] = model({
        "values": {"type": "array", "items": {"type": "boolean"}, "maxItems": 1},
    })
    reject(encode(with_array_model), mode)
    reject_codecs(encode(with_array_model))

for limit in (-1, 257, 1.0, False, None, "1", [], {}):
    reject_codecs(prop({"type": "array", "items": {"type": "boolean"}, "maxItems": limit}))
for bad_schema in (
    {"type": "array", "items": {"type": "boolean"}},
    {"type": "array", "maxItems": 1},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1, "minItems": 1},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1, "uniqueItems": True},
    {"type": "array", "items": {"type": "string", "format": "email"}, "maxItems": 1},
    {"type": "array", "items": {"type": "integer"}, "maxItems": 1},
    {"type": "array", "items": {"type": "integer", "format": "int32", "minimum": 0}, "maxItems": 1},
    {"type": "array", "items": {"type": "array", "items": {"type": "string"}, "maxItems": 1}, "maxItems": 1},
    {"type": "array", "items": ref("Missing"), "maxItems": 1},
    {"type": "array", "items": {"type": "object", "properties": {}, "additionalProperties": False}, "maxItems": 1},
    {"type": "array", "items": {"type": ["boolean", "null"]}, "maxItems": 1},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1, "$ref": "#/components/schemas/Target"},
    {"type": "string", "maxItems": 1},
):
    invalid = document({"Sample": model({"value": bad_schema}), "Target": model({})})
    reject_codecs(encode(invalid))

array_compact = encode(array_document)
for old, new in (
    (b'"maxItems":2', b'"maxItems":2e0'),
    (b'"maxItems":2', b'"maxItems":2,"maxItems":2'),
    (b'"maxItems":2', b'"\\u006daxItems":2'),
    (b'"items":', b'"items":{},"items":'),
):
    invalid = array_compact.replace(old, new, 1)
    if invalid == array_compact:
        raise AssertionError("invalid bounded array replacement did not apply")
    reject_codecs(invalid)
padded_array = array_fixture + b" " * (65536 - len(array_fixture))
if accept_codecs(padded_array) != array_expected:
    raise AssertionError("exact bounded array schema cap did not retain the same source")
reject_codecs(padded_array + b" ")

# The profile allows 16 fields with 256 scalar elements each. The model
# has no recursive/array-of-array expansion. Canonical code generation
# still separately enforces the finite source output limit.
max_fields = document({"Bounded": model({
    "a" + str(i): {"type": "array", "items": {"type": "boolean"}, "maxItems": 256}
    for i in range(16)
})})
accept_codecs(encode(max_fields))
max_fields["components"]["schemas"]["Bounded"]["properties"]["a16"] = {
    "type": "array", "items": {"type": "boolean"}, "maxItems": 256,
}
reject_codecs(encode(max_fields))

# Closed model references compose codecs through the same bounded input
# tree and output builder. Scalar/array-only goldens above remain exact.
reference_fixture = (HERE / "reference-codecs.json").read_bytes()
reference_expected = (HERE / "reference-codecs.expected.rt.txt").read_bytes()
reference_document = json.loads(reference_fixture)

if accept_codecs(reference_fixture) != reference_expected or accept_codecs(reference_fixture) != reference_expected:
    raise AssertionError("fixed reference codec source mismatch")
if accept_codecs(encode(reverse_members(reference_document))) != reference_expected:
    raise AssertionError("schema member order changed reference codec source")
# The fixture also contains maxItems, which other modes may not strip.
reject(reference_fixture)
for mode in (GET_MODE, POST_MODE, MIXED_MODE):
    reject(reference_fixture, mode)
padded_reference = reference_fixture + b" " * (65536 - len(reference_fixture))
if accept_codecs(padded_reference) != reference_expected:
    raise AssertionError("exact reference codec input cap did not retain the same source")
reject_codecs(padded_reference + b" ")

# Local required/optional refs to an existing empty named model are now
# supported without changing the model-only mode's declaration layout.
known_ref = encode(document({
    "Sample": model({"value": ref("Target"), "required": ref("Target")}, ["required"]),
    "Target": model({}),
}))
known_source = accept_codecs(known_ref)
if b"    pub f_value: Option<Model_Target>,\n" not in known_source:
    raise AssertionError("known optional reference changed layout")
if b"    pub f_required: Model_Target,\n" not in known_source:
    raise AssertionError("known required reference changed layout")
if b"Model_Target::decode_value(&value)?" not in known_source:
    raise AssertionError("known reference did not compose nested decoding")
accept(known_ref)
accept_codecs(chain(8))
reject_codecs(chain(9))

# The total value budget is static and includes every optional field.
# One array contributes its own node plus maxItems, and a referenced
# object contributes its complete indexed-value bound. An empty object
# contributes one. Here: A=4113, B=4078, Root=8192; next step is 8193.
def bounded_reference_values(tail):
    def arrays_with_last_cap(last):
        return {
            "a" + str(i): {
                "type": "array", "items": {"type": "boolean"},
                "maxItems": 256 if i != 15 else last,
            }
            for i in range(16)
        }

    return encode(document({
        "A": model(arrays_with_last_cap(256)),
        "B": model(arrays_with_last_cap(tail)),
        "Root": model({"a": ref("A"), "b": ref("B")}),
    }))


accept_codecs(bounded_reference_values(221))
reject_codecs(bounded_reference_values(222))

# A shared schema target still contributes its complete weight each time
# a field refers to it, even when both references are optional.
repeated_bound = json.loads(bounded_reference_values(221))
repeated_bound["components"]["schemas"]["Root"]["properties"]["b"] = ref("A")
reject_codecs(encode(repeated_bound))

for schemas in (
    {"Self": model({"next": ref("Self")})},
    {"A": model({"next": ref("B")}), "B": model({"back": ref("A")})},
    {"A": model({"next": ref("Missing")})},
    {"A": model({"next": {"$ref": "#/components/schemas/B", "type": "object"}}), "B": model({})},
    {"A": model({"next": {"$ref": "https://example.invalid/Other"}})},
    {"A": model({"next": {"$ref": "#/components/schemas/B/extra"}}), "B": model({})},
    {"A": model({"next": {"type": "array", "items": ref("Missing"), "maxItems": 1}}), "B": model({})},
):
    reject_codecs(encode(document(schemas)))

reference_compact = encode(reference_document)
for old, new in (
    (b'"$ref":', b'"$ref":"#/components/schemas/Body","$ref":'),
    (b'"$ref":', b'"\\u0024ref":'),
    (b'"#/components/schemas/Body"', b'"#/components/schemas/\\u0042ody"'),
):
    invalid = reference_compact.replace(old, new, 1)
    if invalid == reference_compact:
        raise AssertionError("malformed reference replacement did not apply")
    reject_codecs(invalid)

# Bounded arrays of local model references retain the same nested object
# checks. All previous scalar, scalar-array and direct-ref goldens above
# remain byte-identical.
reference_array_fixture = (HERE / "reference-array-codecs.json").read_bytes()
reference_array_expected = (HERE / "reference-array-codecs.expected.rt.txt").read_bytes()
reference_array_document = json.loads(reference_array_fixture)

if accept_codecs(reference_array_fixture) != reference_array_expected or accept_codecs(reference_array_fixture) != reference_array_expected:
    raise AssertionError("fixed reference-array codec source mismatch")
if accept_codecs(encode(reverse_members(reference_array_document))) != reference_array_expected:
    raise AssertionError("schema member order changed reference-array codec source")
reject(reference_array_fixture)
for mode in (GET_MODE, POST_MODE, MIXED_MODE):
    reject(reference_array_fixture, mode)
padded_reference_array = reference_array_fixture + b" " * (65536 - len(reference_array_fixture))
if accept_codecs(padded_reference_array) != reference_array_expected:
    raise AssertionError("exact reference-array schema cap did not retain the same source")
reject_codecs(padded_reference_array + b" ")


def ref_array(target, cap):
    return {"type": "array", "items": ref(target), "maxItems": cap}


# Each Target contributes 65 JSON values: the root object, an array and
# 63 scalars. Root with cap126 contributes 1+1+126*65 = 8192 values.
# cap127 produces 8257. All optional fields are conservatively present.
def target_65():
    return model({"bits": {"type": "array", "items": {"type": "boolean"}, "maxItems": 63}})


def reference_array_bound(cap):
    return {
        "Target": target_65(),
        "Root": model({"items": ref_array("Target", cap)}),
    }


accept_codecs(encode(document(reference_array_bound(126))))
reject_codecs(encode(document(reference_array_bound(127))))

# Repeated array fields each charge their own array node even when they
# refer to the same target. 62+63 targets fit; 63+63 exceed the ceiling.
repeated = {
    "Target": target_65(),
    "Root": model({"first": ref_array("Target", 62), "second": ref_array("Target", 63)}),
}
accept_codecs(encode(document(repeated)))
repeated["Root"]["properties"]["first"]["maxItems"] = 63
reject_codecs(encode(document(repeated)))

# A zero-cap array contributes only its own container, but it does not
# bypass reference lookup, cycle detection or schema-depth checks.
zero = {
    "Heavy": model({
        "a" + str(i): {"type": "array", "items": {"type": "boolean"}, "maxItems": 256}
        for i in range(16)
    }),
    "Root": model({"empty": ref_array("Heavy", 0), "value": ref_array("Heavy", 1)}),
}
zero_source = accept_codecs(encode(document(zero)))
if b"Model_Heavy::decode_array(&value, 0)" not in zero_source or b"pub f_empty: Option<Vec<Model_Heavy>>" not in zero_source:
    raise AssertionError("zero-cap reference array lost its declared type")


def array_reference_chain(count, cap):
    schemas = {}
    for i in range(count):
        fields = {
            "next": ref_array("M" + str(i + 1), cap),
        } if i + 1 < count else {
            "bits": {"type": "array", "items": {"type": "boolean"}, "maxItems": 1},
        }
        schemas["M" + str(i)] = model(fields)
    return encode(document(schemas))


for cap in (0, 1):
    accept_codecs(array_reference_chain(8, cap))
    reject_codecs(array_reference_chain(9, cap))
    for schemas in (
        {"A": model({"value": ref_array("Missing", cap)})},
        {"A": model({"value": ref_array("A", cap)})},
        {"A": model({"value": ref_array("B", cap)}), "B": model({"back": ref("A")})},
        {"A": model({"value": ref_array("B", cap)}), "B": model({"back": ref_array("A", cap)})},
    ):
        reject_codecs(encode(document(schemas)))

for schema in (
    {"type": "array", "items": ref("Target")},
    ref_array("Target", -1),
    ref_array("Target", 257),
    ref_array("Target", False),
    ref_array("Target", 1.0),
    {"type": "array", "items": {"$ref": "https://example.invalid/Target"}, "maxItems": 1},
    {"type": "array", "items": {"$ref": "#/components/schemas/Target/extra"}, "maxItems": 1},
    {"type": "array", "items": {"$ref": "#/components/schemas/Target", "description": "extra"}, "maxItems": 1},
    {"type": "array", "items": ref("Target"), "maxItems": 1, "uniqueItems": True},
    {"type": "array", "items": ref_array("Target", 1), "maxItems": 1},
    {"type": "array", "items": {"type": "object", "properties": {}, "additionalProperties": False}, "maxItems": 1},
):
    reject_codecs(encode(document({"Sample": model({"value": schema}), "Target": model({})})))

reference_array_compact = encode(reference_array_document)
for old, new in (
    (b'"items":{"$ref":', b'"items":{"$ref":"#/components/schemas/Entry","$ref":'),
    (b'"items":{"$ref":', b'"items":{"\\u0024ref":'),
    (b'"items":{"$ref":"#/components/schemas/Entry"}', b'"items":{"$ref":"#/components/schemas/\\u0045ntry"}'),
    (b'"maxItems":256', b'"maxItems":256,"maxItems":256'),
    (b'"maxItems":256', b'"maxItems":256e0'),
):
    invalid = reference_array_compact.replace(old, new, 1)
    if invalid == reference_array_compact:
        raise AssertionError("malformed reference-array replacement did not apply")
    reject_codecs(invalid)

# The combined flag changes neither operation nor codec grammar; it
# requires both to be admitted. Existing standalone golden outputs above
# remain byte-identical.
COMBINED_MODE = "--literal-json-codecs"
combined_fixture = (HERE / "literal-json-codecs.json").read_bytes()
combined_expected = (HERE / "literal-json-codecs.expected.rt.txt").read_bytes()
combined_document = json.loads(combined_fixture)


def accept_combined(data):
    return accept(data, COMBINED_MODE)


def reject_combined(data):
    reject(data, COMBINED_MODE)


if accept_combined(combined_fixture) != combined_expected or accept_combined(combined_fixture) != combined_expected:
    raise AssertionError("fixed combined codec and operation source mismatch")
if accept_combined(encode(reverse_members(combined_document))) != combined_expected:
    raise AssertionError("schema, path or method member order changed combined source")

reject(combined_fixture)
for mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE):
    reject(combined_fixture, mode)
    reject(combined_fixture, COMBINED_MODE, mode)
    reject(combined_fixture, mode, COMBINED_MODE)
reject(combined_fixture, COMBINED_MODE, COMBINED_MODE)
for standalone_codec in (codec_fixture, array_fixture, reference_fixture, reference_array_fixture):
    reject_combined(standalone_codec)
for operation_fixture, operation_expected in (
    (get_fixture, get_expected),
    (root_get_fixture, root_get_expected),
    (multi_get_fixture, multi_get_expected),
    (post_fixture, post_expected),
    (mixed_fixture, mixed_expected),
):
    # The original GET sample contains only closed scalar models or
    # supported direct references; all operation fixtures here are valid
    # in the combined profile with their same operation declarations.
    old_prefix = operation_expected.find(b"\npub struct GetRequest_")
    if old_prefix == -1:
        old_prefix = operation_expected.find(b"\npub struct PostRequest_")
    if old_prefix == -1:
        raise AssertionError("operation suffix missing from standalone fixture")
    source = accept_combined(operation_fixture)
    if not source.endswith(operation_expected[old_prefix:]):
        raise AssertionError("combined operation declarations changed")
    if b"pub fn from_json(bytes: &[u8])" not in source or b"pub fn to_json(&self)" not in source:
        raise AssertionError("combined homogeneous input missing codecs")

# The actual combined fixed golden contains the same complete reference
# array codecs as that isolated schema fixture, not a reduced model set.
old_codec_header = b"closed model reference-array JSON codecs."
combined_header = b"literal operation contracts and JSON codecs."
if not combined_expected.startswith(reference_array_expected.replace(old_codec_header, combined_header, 1)):
    raise AssertionError("combined fixture does not retain standalone codec methods")

padded_combined = combined_fixture + b" " * (65536 - len(combined_fixture))
if accept_combined(padded_combined) != combined_expected:
    raise AssertionError("exact combined input cap did not retain the same source")
reject_combined(padded_combined + b" ")


def counted_combined(shared, extra):
    doc = copy.deepcopy(combined_document)
    doc["paths"] = {}
    if extra:
        get = copy.deepcopy(combined_document["paths"]["/batch/history"]["get"])
        get["operationId"] = "ReadExtra"
        doc["paths"]["/extra"] = {"get": get}
    for i in reversed(range(shared)):
        item = copy.deepcopy(combined_document["paths"]["/batch"])
        item["get"]["operationId"] = "Read" + str(i)
        item["post"]["operationId"] = "Write" + str(i)
        doc["paths"]["/p" + str(i)] = item
    return encode(doc)


combined_eight = accept_combined(counted_combined(4, False))
offset = -1
for i in range(4):
    get = f"pub struct GetRequest_Read{i} {{}}\n".encode()
    post = f"pub struct PostRequest_Write{i} {{\n    pub body: Model_Batch,\n}}\n".encode()
    if combined_eight.count(get) != 1 or combined_eight.count(post) != 1:
        raise AssertionError("combined operation cap lost or duplicated declaration")
    if not offset < combined_eight.index(get) < combined_eight.index(post):
        raise AssertionError("combined operations out of path/method order")
    offset = combined_eight.index(post)
reject_combined(counted_combined(4, True))

# The combined profile must not waive the already checked codec source
# bound even though the same large model set fits declaration-only output.
wide_combined = json.loads(wide_codec)
wide_get = copy.deepcopy(combined_document["paths"]["/batch/history"]["get"])
post_response_media(wide_get)["schema"] = ref("Model0")
wide_combined["paths"] = {"/wide": {"get": wide_get}}
accept_mixed(encode(wide_combined))
reject_combined(encode(wide_combined))

# An unused codec model at the exact static value limit remains valid;
# the corresponding over-limit schema is refused below.
bounded_combined = copy.deepcopy(combined_document)
bounded_combined["components"]["schemas"].update(reference_array_bound(126))
accept_combined(encode(bounded_combined))

# Preserve earlier valid operations while corrupting a later operation or
# an otherwise unused component. No partial source may survive a refusal.
for change in (
    lambda doc: doc["paths"].clear(),
    lambda doc: doc["paths"]["/batch/history"]["get"].__setitem__("operationId", "writeBatch"),
    lambda doc: doc["paths"]["/batch"]["post"].__setitem__("operationId", "readBatch"),
    lambda doc: doc["paths"]["/batch/history"].update({"parameters": []}),
    lambda doc: doc["paths"]["/batch/history"].update({"delete": {}}),
    lambda doc: doc["paths"]["/batch"]["get"].update({"requestBody": {}}),
    lambda doc: doc["paths"]["/batch"]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"]["/batch"]["post"]).__setitem__("required", False),
    lambda doc: request_body(doc["paths"]["/batch"]["post"]).update({"description": "extra"}),
    lambda doc: request_body(doc["paths"]["/batch"]["post"])["content"].update({"text/plain": {}}),
    lambda doc: request_media(doc["paths"]["/batch"]["post"]).__setitem__("schema", ref("Missing")),
    lambda doc: post_response_media(doc["paths"]["/batch/history"]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: post_response_media(doc["paths"]["/batch/history"]["get"]).update({"example": {}}),
    lambda doc: doc["paths"]["/batch/history"]["get"]["responses"].update({"204": {}}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["paths"]["/batch"]["post"].update({"security": []}),
    lambda doc: doc["components"]["schemas"]["Batch"]["properties"]["rows"].pop("maxItems"),
    lambda doc: doc["components"]["schemas"]["Batch"]["properties"]["rows"].__setitem__("items", ref_array("Entry", 1)),
    lambda doc: doc["components"]["schemas"]["Entry"]["properties"].update({"cycle": ref("Batch")}),
    lambda doc: doc["components"]["schemas"].update({"Unused": model({"missing": ref("Missing")})}),
    lambda doc: doc["components"]["schemas"].update({"Unused": model({"values": arrays(1)})}),
    lambda doc: doc["components"]["schemas"].update({"Unused": model({"value": ref_array("Unused", 0)})}),
    lambda doc: doc["components"]["schemas"].update(reference_array_bound(127)),
):
    invalid = copy.deepcopy(combined_document)
    change(invalid)
    reject_combined(encode(invalid))

combined_compact = encode(combined_document)
for old, new in (
    (b'"operationId":"historyBatch"', b'"operationId":"historyBatch","operationId":"historyBatch"'),
    (b'"/batch/history":', b'"/batch/\\u0068istory":'),
    (b'"maxItems":256', b'"maxItems":256,"maxItems":256'),
    (b'"items":{"$ref":', b'"items":{"\\u0024ref":'),
):
    invalid = combined_compact.replace(old, new, 1)
    if invalid == combined_compact:
        raise AssertionError("malformed combined fixture replacement did not apply")
    reject_combined(invalid)

# Buffered adapters are explicit and use the exact combined profile.
# Both reference-array and scalar-only model decoder branches produce
# independently fixed expected source and are compiled by the consumer.
BUFFERED_MODE = "--literal-buffered-adapters"
buffered_expected = (HERE / "literal-buffered-adapters.expected.rt.txt").read_bytes()
buffered_scalar_expected = (HERE / "literal-buffered-scalar.expected.rt.txt").read_bytes()


def accept_buffered(data):
    return accept(data, BUFFERED_MODE)


def reject_buffered(data):
    reject(data, BUFFERED_MODE)


for fixture, expected in (
    (combined_fixture, buffered_expected),
    (mixed_fixture, buffered_scalar_expected),
):
    if accept_buffered(fixture) != expected or accept_buffered(fixture) != expected:
        raise AssertionError("fixed buffered adapter source mismatch")
    if accept_buffered(encode(reverse_members(json.loads(fixture)))) != expected:
        raise AssertionError("buffered adapter source changed under member reordering")

for standalone in (FIXTURE, codec_fixture, array_fixture, reference_fixture, reference_array_fixture):
    reject_buffered(standalone)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE):
    reject(combined_fixture, old_mode, BUFFERED_MODE)
    reject(combined_fixture, BUFFERED_MODE, old_mode)
reject(combined_fixture, BUFFERED_MODE, BUFFERED_MODE)
if b"pub fn from_request(" in accept_combined(combined_fixture):
    raise AssertionError("prior combined profile emitted implicit adapters")
if b"pub fn to_response(" in accept_combined(combined_fixture):
    raise AssertionError("prior combined profile emitted implicit responses")
if b"fn decode_value(root: &JsonValue<'_>)" not in buffered_scalar_expected:
    raise AssertionError("scalar-only adapter source lacks shared nested decoder")

padded_buffered = combined_fixture + b" " * (65536 - len(combined_fixture))
if accept_buffered(padded_buffered) != buffered_expected:
    raise AssertionError("exact adapter input cap did not retain the same source")
reject_buffered(padded_buffered + b" ")
eight_adapters = accept_buffered(counted_combined(4, False))
if eight_adapters.count(b"pub fn from_request(") != 8 or eight_adapters.count(b"pub fn to_response(") != 8:
    raise AssertionError("adapter operation limit lost or duplicated declarations")
reject_buffered(counted_combined(4, True))
reject_buffered(encode(wide_combined))
accept_buffered(encode(bounded_combined))

# Unsupported constraints or an invalid later operation/unused schema
# remain whole-document failures; adapters cannot silently omit them.
for change in (
    lambda doc: doc["paths"].clear(),
    lambda doc: doc["paths"]["/batch/history"]["get"].__setitem__("operationId", "writeBatch"),
    lambda doc: doc["paths"]["/batch/history"].update({"parameters": []}),
    lambda doc: doc["paths"]["/batch"]["get"].update({"requestBody": {}}),
    lambda doc: doc["paths"]["/batch"]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"]["/batch"]["post"]).__setitem__("required", False),
    lambda doc: request_body(doc["paths"]["/batch"]["post"])["content"].update({"text/plain": {}}),
    lambda doc: post_response_media(doc["paths"]["/batch/history"]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"]["/batch/history"]["get"]["responses"].update({"204": {}}),
    lambda doc: doc["paths"]["/batch"]["post"].update({"security": []}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["components"]["schemas"]["Batch"]["properties"]["rows"].pop("maxItems"),
    lambda doc: doc["components"]["schemas"].update({"Unused": model({"missing": ref("Missing")})}),
    lambda doc: doc["components"]["schemas"].update(reference_array_bound(127)),
):
    invalid = copy.deepcopy(combined_document)
    change(invalid)
    reject_buffered(encode(invalid))

# The outbound buffered profile is also explicit. The same combined
# models and literal operation grammar are required, with no change to
# the prior model, combined or inbound adapter profiles.
BUFFERED_CLIENT_MODE = "--literal-buffered-client-adapters"
buffered_client_expected = (HERE / "literal-buffered-client-adapters.expected.rt.txt").read_bytes()
buffered_client_scalar_expected = (HERE / "literal-buffered-client-scalar.expected.rt.txt").read_bytes()


def accept_buffered_client(data):
    return accept(data, BUFFERED_CLIENT_MODE)


def reject_buffered_client(data):
    reject(data, BUFFERED_CLIENT_MODE)


for fixture, expected in (
    (combined_fixture, buffered_client_expected),
    (mixed_fixture, buffered_client_scalar_expected),
):
    if accept_buffered_client(fixture) != expected or accept_buffered_client(fixture) != expected:
        raise AssertionError("fixed buffered outbound adapter source mismatch")
    if accept_buffered_client(encode(reverse_members(json.loads(fixture)))) != expected:
        raise AssertionError("buffered outbound source changed under member reordering")

for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE):
    reject(combined_fixture, old_mode, BUFFERED_CLIENT_MODE)
    reject(combined_fixture, BUFFERED_CLIENT_MODE, old_mode)
reject(combined_fixture, BUFFERED_CLIENT_MODE, BUFFERED_CLIENT_MODE)
for standalone in (FIXTURE, codec_fixture, array_fixture, reference_fixture, reference_array_fixture):
    reject_buffered_client(standalone)
padded_client = combined_fixture + b" " * (65536 - len(combined_fixture))
if accept_buffered_client(padded_client) != buffered_client_expected:
    raise AssertionError("exact buffered outbound input cap did not retain the same source")
reject_buffered_client(padded_client + b" ")

eight_client = accept_buffered_client(counted_combined(4, False))
if eight_client.count(b"pub fn to_request(") != 8 or eight_client.count(b"pub fn from_response<") != 8:
    raise AssertionError("buffered outbound limit lost or duplicated declarations")
reject_buffered_client(counted_combined(4, True))
reject_buffered_client(encode(wide_combined))
accept_buffered_client(encode(bounded_combined))

for change in (
    lambda doc: doc["paths"].clear(),
    lambda doc: doc["paths"]["/batch/history"]["get"].__setitem__("operationId", "writeBatch"),
    lambda doc: doc["paths"]["/batch/history"].update({"parameters": []}),
    lambda doc: doc["paths"]["/batch/history"].update({"delete": {}}),
    lambda doc: doc["paths"]["/batch"]["get"].update({"requestBody": {}}),
    lambda doc: doc["paths"]["/batch"]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"]["/batch"]["post"]).__setitem__("required", False),
    lambda doc: request_body(doc["paths"]["/batch"]["post"])["content"].update({"text/plain": {}}),
    lambda doc: post_response_media(doc["paths"]["/batch/history"]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"]["/batch/history"]["get"]["responses"].update({"204": {}}),
    lambda doc: doc["paths"]["/batch"]["post"].update({"security": []}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["components"]["schemas"]["Batch"]["properties"]["rows"].pop("maxItems"),
    lambda doc: doc["components"]["schemas"].update({"Unused": model({"missing": ref("Missing")})}),
    lambda doc: doc["components"]["schemas"].update(reference_array_bound(127)),
):
    invalid = copy.deepcopy(combined_document)
    change(invalid)
    reject_buffered_client(encode(invalid))

# Query binding is a separate explicit buffered inbound mode. Existing
# literal operation/codec/adapter profiles refuse parameter declarations.
QUERY_MODE = "--literal-buffered-query-adapters"
query_fixture = (HERE / "literal-buffered-query-adapters.json").read_bytes()
query_expected = (HERE / "literal-buffered-query-adapters.expected.rt.txt").read_bytes()
query_document = json.loads(query_fixture)


def accept_query(data):
    return accept(data, QUERY_MODE)


def reject_query(data):
    reject(data, QUERY_MODE)


if accept_query(query_fixture) != query_expected or accept_query(query_fixture) != query_expected:
    raise AssertionError("fixed buffered query source mismatch")
reversed_query = reverse_members(query_document)
for item in reversed_query["paths"].values():
    if "get" in item and "parameters" in item["get"]:
        item["get"]["parameters"].reverse()
if accept_query(encode(reversed_query)) != query_expected:
    raise AssertionError("query parameter or member order changed source")
reject(query_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE):
    reject(query_fixture, old_mode)
    reject(query_fixture, old_mode, QUERY_MODE)
    reject(query_fixture, QUERY_MODE, old_mode)
reject(query_fixture, QUERY_MODE, QUERY_MODE)
for no_query_fixture in (get_fixture, post_fixture, mixed_fixture, combined_fixture, codec_fixture):
    reject_query(no_query_fixture)

padded_query = query_fixture + b" " * (65536 - len(query_fixture))
if accept_query(padded_query) != query_expected:
    raise AssertionError("exact query profile input cap did not retain the same source")
reject_query(padded_query + b" ")


def query_parameters(doc):
    return doc["paths"]["/unit"]["get"]["parameters"]


def selected_parameter(doc, name):
    return next(parameter for parameter in query_parameters(doc) if parameter["name"] == name)


def changed_query(edit):
    doc = copy.deepcopy(query_document)
    edit(doc)
    return encode(doc)


def query_param(name, schema, required=False):
    return {"name": name, "in": "query", "required": required, "schema": schema}


def counted_query_params(count):
    doc = copy.deepcopy(query_document)
    doc["paths"]["/optional"]["get"]["parameters"] = [
        query_param("p" + str(i), {"type": "boolean"}) for i in reversed(range(count))
    ]
    return encode(doc)


eight_query_params = accept_query(counted_query_params(8))
offset = -1
for i in range(8):
    declaration = f"    pub q_p{i}: Option<bool>,\n".encode()
    if eight_query_params.count(declaration) != 1 or eight_query_params.index(declaration) <= offset:
        raise AssertionError("query parameter cap lost or reordered declaration")
    offset = eight_query_params.index(declaration)
reject_query(counted_query_params(9))
reject_query(counted_query_params(0))

# Count operations, not paths or parameters: four paths each holding
# GET and POST consume all eight positions. One more path must fail.
def counted_query_operations(shared, extra):
    doc = copy.deepcopy(query_document)
    doc["paths"] = {}
    if extra:
        get = copy.deepcopy(query_document["paths"]["/optional"]["get"])
        get["operationId"] = "ReadExtra"
        doc["paths"]["/extra"] = {"get": get}
    for i in reversed(range(shared)):
        item = copy.deepcopy(query_document["paths"]["/unit"])
        item["get"]["operationId"] = "Read" + str(i)
        item["post"]["operationId"] = "Write" + str(i)
        doc["paths"]["/p" + str(i)] = item
    return encode(doc)


eight_query_operations = accept_query(counted_query_operations(4, False))
if eight_query_operations.count(b"pub fn from_request(") != 8:
    raise AssertionError("query operation cap lost or duplicated declaration")
reject_query(counted_query_operations(4, True))

# The query profile retains the complete generated-source and model-value
# ceilings even when the new query declaration is valid.
wide_query = copy.deepcopy(wide_combined)
wide_query["paths"]["/wide"]["get"]["parameters"] = [query_param("limit", {"type": "integer", "format": "int32", "minimum": 0})]
reject_query(encode(wide_query))
bounded_query = copy.deepcopy(bounded_combined)
bounded_query["paths"]["/batch"]["get"]["parameters"] = [query_param("limit", {"type": "integer", "format": "int32", "minimum": 0})]
accept_query(encode(bounded_query))
bounded_query["components"]["schemas"].update(reference_array_bound(127))
reject_query(encode(bounded_query))

# Case-distinct ASCII identifiers remain distinct, including names with
# generated keywords after the q_ prefix.
distinct_query = changed_query(lambda doc: query_parameters(doc).extend([
    query_param("Limit", {"type": "boolean"}), query_param("type", {"type": "string", "minLength": 1}),
]))
source = accept_query(distinct_query)
if b"pub q_Limit: Option<bool>" not in source or b"pub q_limit: i32" not in source or b"pub q_type: Option<String>" not in source:
    raise AssertionError("case-distinct or keyword query parameter changed")

for edit in (
    lambda doc: doc["paths"]["/unit"]["post"].update({"parameters": query_parameters(doc)}),
    lambda doc: doc["paths"]["/unit"].update({"parameters": query_parameters(doc)}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"parameters": []}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"parameters": {}}),
    lambda doc: query_parameters(doc).append(copy.deepcopy(selected_parameter(doc, "limit"))),
    lambda doc: selected_parameter(doc, "limit").pop("required"),
    lambda doc: selected_parameter(doc, "limit").pop("name"),
    lambda doc: selected_parameter(doc, "limit").pop("in"),
    lambda doc: selected_parameter(doc, "limit").pop("schema"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("required", 1),
    lambda doc: selected_parameter(doc, "limit").__setitem__("required", "true"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("in", "path"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("name", "a" * 65),
    lambda doc: selected_parameter(doc, "limit").__setitem__("name", "bad-name"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("name", "9name"),
    lambda doc: selected_parameter(doc, "limit").update({"style": "form"}),
    lambda doc: selected_parameter(doc, "cursor").update({"explode": True}),
    lambda doc: selected_parameter(doc, "enabled").update({"allowEmptyValue": False}),
    lambda doc: selected_parameter(doc, "enabled").update({"description": "extra"}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"security": []}),
    lambda doc: doc["paths"]["/optional"]["get"].__setitem__("operationId", "update"),
    lambda doc: doc["paths"]["/unit"]["get"]["responses"]["200"]["content"]["application/json"].__setitem__("schema", ref("Missing")),
):
    reject_query(changed_query(edit))

for bad in (
    {"type": "string"}, {"type": "string", "minLength": 0}, {"type": "string", "minLength": 2},
    {"type": "string", "minLength": True}, {"type": "string", "minLength": 1, "maxLength": 20},
    {"type": "string", "minLength": 1, "default": "x"},
    {"type": "boolean", "default": True}, {"type": "boolean", "enum": [True]},
    {"type": "integer", "format": "int32"},
    {"type": "integer", "format": "int32", "minimum": -1},
    {"type": "integer", "format": "int32", "minimum": 1.0},
    {"type": "integer", "format": "int32", "minimum": True},
    {"type": "integer", "format": "int32", "minimum": 7, "maximum": 6},
    {"type": "integer", "format": "int32", "minimum": 2147483648},
    {"type": "integer", "format": "int32", "minimum": 1, "maximum": 2147483648},
    {"type": "integer", "format": "int64", "minimum": 0, "maximum": 9223372036854775808},
    {"type": "integer", "format": "int64", "minimum": 0, "maximum": "10"},
    {"type": "integer", "format": "int32", "minimum": 0, "maximum": -1},
    {"type": "integer", "minimum": 1}, {"type": "integer", "format": "uint32", "minimum": 1},
    {"type": "integer", "format": "int32", "minimum": 0, "exclusiveMaximum": 100},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1},
    {"type": "object", "properties": {}, "additionalProperties": False},
    ref("Snapshot"),
):
    reject_query(changed_query(lambda doc: selected_parameter(doc, "limit").__setitem__("schema", bad)))

query_compact = encode(query_document)
for old, new in (
    (b'"name":"limit"', b'"name":"limit","name":"limit"'),
    (b'"name":"limit"', b'"name":"\\u006cimit"'),
    (b'"minimum":1', b'"minimum":1e0'),
    (b'"maximum":100', b'"maximum":100.0'),
    (b'"minLength":1', b'"minLength":1e0'),
    (b'"in":"query"', b'"in":"\\u0071uery"'),
):
    invalid = query_compact.replace(old, new, 1)
    if invalid == query_compact:
        raise AssertionError("malformed query fixture replacement did not apply")
    reject_query(invalid)

# The outbound query profile interprets exactly the same declared scalar
# query parameters as the inbound profile; only the adapter direction
# differs. All prior expected outputs above remain unchanged.
QUERY_CLIENT_MODE = "--literal-buffered-query-client-adapters"
query_client_expected = (HERE / "literal-buffered-query-client-adapters.expected.rt.txt").read_bytes()


def accept_query_client(data):
    return accept(data, QUERY_CLIENT_MODE)


def reject_query_client(data):
    reject(data, QUERY_CLIENT_MODE)


if accept_query_client(query_fixture) != query_client_expected or accept_query_client(query_fixture) != query_client_expected:
    raise AssertionError("fixed outbound query source mismatch")
if accept_query_client(encode(reversed_query)) != query_client_expected:
    raise AssertionError("outbound query source changed under reordered parameter or member lists")
if accept_query(query_fixture) != query_expected:
    raise AssertionError("existing inbound query adapter source changed")
reject(query_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE):
    reject(query_fixture, old_mode, QUERY_CLIENT_MODE)
    reject(query_fixture, QUERY_CLIENT_MODE, old_mode)
reject(query_fixture, QUERY_CLIENT_MODE, QUERY_CLIENT_MODE)
for no_query_fixture in (get_fixture, post_fixture, mixed_fixture, combined_fixture, codec_fixture):
    reject_query_client(no_query_fixture)

padded_query_client = query_fixture + b" " * (65536 - len(query_fixture))
if accept_query_client(padded_query_client) != query_client_expected:
    raise AssertionError("exact outbound query input cap did not retain the same source")
reject_query_client(padded_query_client + b" ")

eight_client_query_params = accept_query_client(counted_query_params(8))
offset = -1
for i in range(8):
    declaration = f"    pub q_p{i}: Option<bool>,\n".encode()
    if eight_client_query_params.count(declaration) != 1 or eight_client_query_params.index(declaration) <= offset:
        raise AssertionError("outbound query parameter cap lost or reordered declaration")
    offset = eight_client_query_params.index(declaration)
reject_query_client(counted_query_params(9))
reject_query_client(counted_query_params(0))

eight_client_query_operations = accept_query_client(counted_query_operations(4, False))
if eight_client_query_operations.count(b"pub fn to_request(") != 8 or eight_client_query_operations.count(b"pub fn from_response<") != 8:
    raise AssertionError("outbound query operation cap lost or duplicated declaration")
reject_query_client(counted_query_operations(4, True))

# The outbound query adapter preserves the same generated-source and model
# expansion limits as the inbound combined codec/query profile.
reject_query_client(encode(wide_query))
reject_query_client(encode(bounded_query))
bounded_query_client = copy.deepcopy(bounded_combined)
bounded_query_client["paths"]["/batch"]["get"]["parameters"] = [query_param("limit", {"type": "integer", "format": "int32", "minimum": 0})]
accept_query_client(encode(bounded_query_client))

for edit in (
    lambda doc: doc["paths"]["/unit"]["post"].update({"parameters": query_parameters(doc)}),
    lambda doc: doc["paths"]["/unit"].update({"parameters": query_parameters(doc)}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"parameters": []}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"parameters": {}}),
    lambda doc: query_parameters(doc).append(copy.deepcopy(selected_parameter(doc, "limit"))),
    lambda doc: selected_parameter(doc, "limit").pop("required"),
    lambda doc: selected_parameter(doc, "limit").pop("name"),
    lambda doc: selected_parameter(doc, "limit").pop("in"),
    lambda doc: selected_parameter(doc, "limit").pop("schema"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("required", 1),
    lambda doc: selected_parameter(doc, "limit").__setitem__("in", "path"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("name", "a" * 65),
    lambda doc: selected_parameter(doc, "limit").__setitem__("name", "bad-name"),
    lambda doc: selected_parameter(doc, "limit").update({"style": "form"}),
    lambda doc: selected_parameter(doc, "cursor").update({"explode": True}),
    lambda doc: selected_parameter(doc, "enabled").update({"allowEmptyValue": False}),
    lambda doc: doc.update({"security": []}),
    lambda doc: doc["paths"]["/unit"]["get"].update({"security": []}),
    lambda doc: doc["paths"]["/optional"]["get"].__setitem__("operationId", "update"),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "string"}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "string", "minLength": 2}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "boolean", "default": True}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "integer", "format": "int32"}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "integer", "format": "int32", "minimum": -1}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "integer", "format": "int32", "minimum": 7, "maximum": 6}),
    lambda doc: selected_parameter(doc, "limit").__setitem__("schema", {"type": "integer", "format": "int32", "minimum": 1, "maximum": 2147483648}),
    lambda doc: selected_parameter(doc, "offset").__setitem__("schema", {"type": "integer", "format": "int64", "minimum": 0, "maximum": 9223372036854775808}),
    lambda doc: selected_parameter(doc, "cursor").__setitem__("schema", {"type": "array", "items": {"type": "string"}, "maxItems": 1}),
    lambda doc: selected_parameter(doc, "cursor").__setitem__("schema", ref("Snapshot")),
):
    reject_query_client(changed_query(edit))

for old, new in (
    (b'"name":"limit"', b'"name":"limit","name":"limit"'),
    (b'"name":"limit"', b'"name":"\\u006cimit"'),
    (b'"minimum":1', b'"minimum":1e0'),
    (b'"maximum":100', b'"maximum":100.0'),
    (b'"minLength":1', b'"minLength":1e0'),
):
    invalid = query_compact.replace(old, new, 1)
    if invalid == query_compact:
        raise AssertionError("malformed outbound query replacement did not apply")
    reject_query_client(invalid)

# Compile the other required/optional scalar query branches from the same
# schema by changing only the explicit required flags on /unit GET.
required_query_client = copy.deepcopy(query_document)
for parameter in required_query_client["paths"]["/unit"]["get"]["parameters"]:
    parameter["required"] = parameter["name"] != "limit"
required_query_client_fixture = encode(required_query_client)
required_query_client_expected = (HERE / "literal-buffered-query-client-required.expected.rt.txt").read_bytes()
if accept_query_client(required_query_client_fixture) != required_query_client_expected or accept_query_client(required_query_client_fixture) != required_query_client_expected:
    raise AssertionError("fixed required query scalar source mismatch")
required_query_client_reversed = reverse_members(required_query_client)
for item in required_query_client_reversed["paths"].values():
    if "get" in item and "parameters" in item["get"]:
        item["get"]["parameters"].reverse()
if accept_query_client(encode(required_query_client_reversed)) != required_query_client_expected:
    raise AssertionError("required query scalar source changed under reordering")

# Templated buffered server adapters accept only explicitly declared
# whole path segments. Fixed literal operations may coexist, but two
# intersecting templated path shapes are deliberately refused.
TEMPLATE_MODE = "--templated-buffered-adapters"
template_fixture = (HERE / "templated-buffered-adapters.json").read_bytes()
template_document = json.loads(template_fixture)
template_path = "/unit/{slug}/{enabled}/{limit}/{offset}"


def accept_template(data):
    return accept(data, TEMPLATE_MODE)


def reject_template(data):
    reject(data, TEMPLATE_MODE)


# Independent public declaration oracle: private helper layout is not
# specified here. Compile the exact actual source after deterministic
# replay/reordering and qualification of these fixed public declarations.
template_source = accept_template(template_fixture)
if accept_template(template_fixture) != template_source:
    raise AssertionError("templated source changed between generations")
template_reordered = reverse_members(template_document)
for item in template_reordered["paths"].values():
    for operation in item.values():
        if isinstance(operation, dict) and "parameters" in operation:
            operation["parameters"].reverse()
if accept_template(encode(template_reordered)) != template_source:
    raise AssertionError("templated source changed under reordered members/parameters")

for public in (
    b"pub struct GetRequest_readPath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n}",
    b"pub struct PostRequest_writePath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n    pub body: Model_Change,\n}",
    b"pub const PATH: &'static str = \"/unit/{slug}/{enabled}/{limit}/{offset}\";",
    b"pub const ROUTE: &'static str = \"/unit/:slug/:enabled/:limit/:offset\";",
    b"pub struct GetResponse_readPath {\n    pub body: Model_Snapshot,\n}",
    b"pub struct PostResponse_writePath {\n    pub body: Model_UpdateResult,\n}",
    b"pub struct GetRequest_fixedPrecedence {}",
    b"pub struct GetRequest_read {}",
    b"pub struct PostRequest_update {\n    pub body: Model_Change,\n}",
    b"pub fn from_request(request: &Request) -> Result<Self, OpenApiBufferedAdapterError>",
    b"pub fn to_response(&self) -> Result<Response, OpenApiBufferedAdapterError>",
):
    if public not in template_source:
        raise AssertionError("templated public declaration missing or changed")

reject(template_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE):
    reject(template_fixture, old_mode)
    reject(template_fixture, old_mode, TEMPLATE_MODE)
    reject(template_fixture, TEMPLATE_MODE, old_mode)
reject(template_fixture, TEMPLATE_MODE, TEMPLATE_MODE)
for no_template in (get_fixture, post_fixture, mixed_fixture, combined_fixture, query_fixture, codec_fixture):
    reject_template(no_template)

padded_template = template_fixture + b" " * (65536 - len(template_fixture))
if accept_template(padded_template) != template_source:
    raise AssertionError("exact templated input cap did not retain the same source")
reject_template(padded_template + b" ")


def template_parameters(doc, method="get"):
    return doc["paths"][template_path][method]["parameters"]


def template_parameter(doc, name):
    return next(parameter for parameter in template_parameters(doc) if parameter["name"] == name)


def changed_template(edit):
    doc = copy.deepcopy(template_document)
    edit(doc)
    return encode(doc)


def template_param(name, schema=None):
    if schema is None:
        schema = {"type": "string", "minLength": 1}
    return {"name": name, "in": "path", "required": True, "schema": schema}


def template_get(name, parameters):
    return {
        "get": {
            "operationId": name, "parameters": parameters,
            "responses": copy.deepcopy(template_document["paths"][template_path]["get"]["responses"]),
        },
    }


def with_template_paths(paths):
    doc = copy.deepcopy(template_document)
    doc["paths"] = paths
    return encode(doc)


for count in (1, 8):
    names = ["p" + str(i) for i in range(count)]
    path = "/p/" + "/".join("{" + name + "}" for name in names)
    admitted = accept_template(with_template_paths({
        path: template_get("many", [template_param(name) for name in reversed(names)]),
    }))
    offset = -1
    for name in names:
        declaration = f"    pub p_{name}: String,\n".encode()
        if admitted.count(declaration) != 1 or admitted.index(declaration) <= offset:
            raise AssertionError("placeholder field order changed")
        offset = admitted.index(declaration)
names = ["p" + str(i) for i in range(9)]
reject_template(with_template_paths({
    "/p/" + "/".join("{" + name + "}" for name in names):
        template_get("many", [template_param(name) for name in names]),
}))
for length in (58, 59):
    path = "/" + "x" * length + "/{id}"
    data = with_template_paths({path: template_get("wide", [template_param("id")])})
    if length == 58:
        accept_template(data)
    else:
        reject_template(data)

# Intersections are rejected even with distinct capture names and distinct
# fixed positions. Conflicting fixed bytes make the shapes disjoint.
for first, second in (
    ("/a/{x}", "/a/{y}"),
    ("/a/{x}", "/{y}/b"),
):
    reject_template(with_template_paths({
        first: template_get("first", [template_param("x")]),
        second: template_get("second", [template_param("y")]),
    }))
accept_template(with_template_paths({
    "/a/{x}": template_get("first", [template_param("x")]),
    "/b/{y}": template_get("second", [template_param("y")]),
    "/a/b": copy.deepcopy(template_document["paths"]["/unit/literal/true/7/0"]),
}))


def counted_templates(shared, extra):
    doc = copy.deepcopy(template_document)
    doc["paths"] = {}
    if extra:
        doc["paths"]["/extra/{id}"] = template_get("extra", [template_param("id")])
    for i in reversed(range(shared)):
        item = copy.deepcopy(template_document["paths"][template_path])
        item["get"]["operationId"] = "Read" + str(i)
        item["post"]["operationId"] = "Write" + str(i)
        doc["paths"]["/p" + str(i) + "/{slug}/{enabled}/{limit}/{offset}"] = item
    return encode(doc)


eight_templates = accept_template(counted_templates(4, False))
if eight_templates.count(b"pub fn from_request(") != 8:
    raise AssertionError("templated operation count changed")
reject_template(counted_templates(4, True))

for bad in (
    "/a/{id}/", "/a//{id}", "/a/prefix{id}", "/a/{id}suffix", "/a/{id}/{id}",
    "/a/{}", "/a/{9id}", "/a/{bad-name}", "/a/{id}/.", "/a/{id}/..",
    "/a/{id}/*tail", "/a/{id}/:other", "/a/{id}/a.b",
    "/a/{id}/%20", "/a/{id}?query", "/a/{id}/\u00e9",
):
    reject_template(with_template_paths({bad: template_get("bad", [template_param("id")])}))

for edit in (
    lambda doc: doc["paths"][template_path].update({"parameters": template_parameters(doc)}),
    lambda doc: doc["paths"][template_path]["get"].pop("parameters"),
    lambda doc: doc["paths"][template_path]["post"].pop("parameters"),
    lambda doc: doc["paths"][template_path]["get"].__setitem__("parameters", {}),
    lambda doc: template_parameters(doc).pop(),
    lambda doc: template_parameters(doc).append(template_param("extra")),
    lambda doc: template_parameters(doc).append(copy.deepcopy(template_parameter(doc, "slug"))),
    lambda doc: template_parameter(doc, "slug").__setitem__("name", "other"),
    lambda doc: template_parameter(doc, "slug").__setitem__("required", False),
    lambda doc: template_parameter(doc, "slug").__setitem__("required", 1),
    lambda doc: template_parameter(doc, "slug").pop("required"),
    lambda doc: template_parameter(doc, "slug").__setitem__("in", "query"),
    lambda doc: template_parameter(doc, "slug").update({"style": "simple"}),
    lambda doc: template_parameter(doc, "slug").update({"explode": False}),
    lambda doc: template_parameter(doc, "slug").update({"description": "extra"}),
    lambda doc: doc["paths"][template_path]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"][template_path]["post"]).__setitem__("required", False),
    lambda doc: post_response_media(doc["paths"][template_path]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"][template_path]["post"].update({"security": []}),
    lambda doc: doc["paths"][template_path]["post"].__setitem__("operationId", "readPath"),
    lambda doc: doc.update({"security": []}),
):
    reject_template(changed_template(edit))

for bad_schema in (
    {"type": "string"}, {"type": "string", "minLength": 0}, {"type": "string", "minLength": 2},
    {"type": "string", "minLength": 1, "default": "value"},
    {"type": "boolean", "default": False},
    {"type": "integer", "format": "int32"},
    {"type": "integer", "format": "int32", "minimum": -1},
    {"type": "integer", "format": "int32", "minimum": 1, "maximum": 0},
    {"type": "integer", "format": "int32", "minimum": 0, "maximum": 2147483648},
    {"type": "integer", "format": "int64", "minimum": 0, "maximum": 9223372036854775808},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1}, ref("Snapshot"),
):
    reject_template(changed_template(lambda doc: template_parameter(doc, "limit").__setitem__("schema", bad_schema)))

template_compact = encode(template_document)
for old, new in (
    (b'"name":"slug"', b'"name":"slug","name":"slug"'),
    (b'"name":"slug"', b'"name":"\\u0073lug"'),
    (b'"in":"path"', b'"in":"\\u0070ath"'),
    (b'"minimum":1', b'"minimum":1e0'),
    (b'"/unit/{slug}', b'"/unit/{\\u0073lug}'),
):
    invalid = template_compact.replace(old, new, 1)
    if invalid == template_compact:
        raise AssertionError("malformed templated fixture replacement did not apply")
    reject_template(invalid)

# The outbound template mode uses the very same admitted path templates,
# parameter bijection and model codec schema as the inbound profile.
TEMPLATE_CLIENT_MODE = "--templated-buffered-client-adapters"


def accept_template_client(data):
    return accept(data, TEMPLATE_CLIENT_MODE)


def reject_template_client(data):
    reject(data, TEMPLATE_CLIENT_MODE)


template_client_source = accept_template_client(template_fixture)
if accept_template_client(template_fixture) != template_client_source:
    raise AssertionError("outbound templated source changed between generations")
if accept_template_client(encode(template_reordered)) != template_client_source:
    raise AssertionError("outbound template source changed under reordered members/parameters")
if accept_template(template_fixture) != template_source:
    raise AssertionError("existing inbound template source changed")

# Independently check fixed public declarations rather than predicting
# private helpers. Compile the exact qualified actual source below.
for public in (
    b"pub struct GetRequest_readPath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n}",
    b"pub struct PostRequest_writePath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n    pub body: Model_Change,\n}",
    b"pub const PATH: &'static str = \"/unit/{slug}/{enabled}/{limit}/{offset}\";",
    b"pub struct GetResponse_readPath {\n    pub body: Model_Snapshot,\n}",
    b"pub struct PostResponse_writePath {\n    pub body: Model_UpdateResult,\n}",
    b"pub struct GetRequest_fixedPrecedence {}",
    b"    PathConflict,\n",
    b"pub struct GetRequest_read {}",
    b"pub struct PostRequest_update {\n    pub body: Model_Change,\n}",
    b"pub fn to_request(&self) -> Result<(OutboundRequest, Vec<u8>), OpenApiBufferedClientAdapterError>",
    b"pub fn from_response<T: TimedTransport>(response: &OutboundResponse<'_, T>, bytes: &[u8]) -> Result<Self, OpenApiBufferedClientAdapterError>",
):
    if public not in template_client_source:
        raise AssertionError("outbound template public declaration missing or changed")
if b"pub const ROUTE:" in template_client_source:
    raise AssertionError("outbound template emitted inbound route syntax")

for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE, TEMPLATE_MODE):
    reject(template_fixture, old_mode, TEMPLATE_CLIENT_MODE)
    reject(template_fixture, TEMPLATE_CLIENT_MODE, old_mode)
reject(template_fixture, TEMPLATE_CLIENT_MODE, TEMPLATE_CLIENT_MODE)
for no_template in (get_fixture, post_fixture, mixed_fixture, combined_fixture, query_fixture, codec_fixture):
    reject_template_client(no_template)
padded_template_client = template_fixture + b" " * (65536 - len(template_fixture))
if accept_template_client(padded_template_client) != template_client_source:
    raise AssertionError("exact outbound template input cap did not retain the same source")
reject_template_client(padded_template_client + b" ")

eight_template_client = accept_template_client(counted_templates(4, False))
if eight_template_client.count(b"pub fn to_request(") != 8 or eight_template_client.count(b"pub fn from_response<") != 8:
    raise AssertionError("outbound template operation count changed")
reject_template_client(counted_templates(4, True))

for count in (1, 8):
    names = ["p" + str(i) for i in range(count)]
    path = "/p/" + "/".join("{" + name + "}" for name in names)
    admitted = accept_template_client(with_template_paths({
        path: template_get("many", [template_param(name) for name in reversed(names)]),
    }))
    offset = -1
    for name in names:
        declaration = f"    pub p_{name}: String,\n".encode()
        if admitted.count(declaration) != 1 or admitted.index(declaration) <= offset:
            raise AssertionError("outbound template field order changed")
        offset = admitted.index(declaration)
names = ["p" + str(i) for i in range(9)]
reject_template_client(with_template_paths({
    "/p/" + "/".join("{" + name + "}" for name in names):
        template_get("many", [template_param(name) for name in names]),
}))
for length in (58, 59):
    path = "/" + "x" * length + "/{id}"
    data = with_template_paths({path: template_get("wide", [template_param("id")])})
    if length == 58:
        accept_template_client(data)
    else:
        reject_template_client(data)

for first, second in (
    ("/a/{x}", "/a/{y}"), ("/a/{x}", "/{y}/b"),
):
    reject_template_client(with_template_paths({
        first: template_get("first", [template_param("x")]),
        second: template_get("second", [template_param("y")]),
    }))
accept_template_client(with_template_paths({
    "/a/{x}": template_get("first", [template_param("x")]),
    "/b/{y}": template_get("second", [template_param("y")]),
    "/a/b": copy.deepcopy(template_document["paths"]["/unit/literal/true/7/0"]),
}))

for bad in (
    "/a/{id}/", "/a//{id}", "/a/prefix{id}", "/a/{id}suffix", "/a/{id}/{id}",
    "/a/{}", "/a/{9id}", "/a/{bad-name}", "/a/{id}/.", "/a/{id}/..",
    "/a/{id}/*tail", "/a/{id}/:other", "/a/{id}/%20", "/a/{id}?query",
):
    reject_template_client(with_template_paths({bad: template_get("bad", [template_param("id")])}))

for edit in (
    lambda doc: doc["paths"][template_path].update({"parameters": template_parameters(doc)}),
    lambda doc: doc["paths"][template_path]["get"].pop("parameters"),
    lambda doc: doc["paths"][template_path]["post"].pop("parameters"),
    lambda doc: template_parameters(doc).pop(),
    lambda doc: template_parameters(doc).append(template_param("extra")),
    lambda doc: template_parameters(doc).append(copy.deepcopy(template_parameter(doc, "slug"))),
    lambda doc: template_parameter(doc, "slug").__setitem__("name", "other"),
    lambda doc: template_parameter(doc, "slug").__setitem__("required", False),
    lambda doc: template_parameter(doc, "slug").__setitem__("in", "query"),
    lambda doc: template_parameter(doc, "slug").update({"style": "simple"}),
    lambda doc: doc["paths"][template_path]["post"].pop("requestBody"),
    lambda doc: request_body(doc["paths"][template_path]["post"]).__setitem__("required", False),
    lambda doc: post_response_media(doc["paths"][template_path]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"][template_path]["post"].update({"security": []}),
    lambda doc: doc["paths"][template_path]["post"].__setitem__("operationId", "readPath"),
    lambda doc: doc.update({"security": []}),
):
    reject_template_client(changed_template(edit))

for bad_schema in (
    {"type": "string"}, {"type": "string", "minLength": 0}, {"type": "string", "minLength": 2},
    {"type": "boolean", "default": True},
    {"type": "integer", "format": "int32"},
    {"type": "integer", "format": "int32", "minimum": -1},
    {"type": "integer", "format": "int32", "minimum": 1, "maximum": 0},
    {"type": "integer", "format": "int32", "minimum": 0, "maximum": 2147483648},
    {"type": "integer", "format": "int64", "minimum": 0, "maximum": 9223372036854775808},
    {"type": "array", "items": {"type": "string"}, "maxItems": 1}, ref("Snapshot"),
):
    reject_template_client(changed_template(lambda doc: template_parameter(doc, "limit").__setitem__("schema", bad_schema)))

for old, new in (
    (b'"name":"slug"', b'"name":"slug","name":"slug"'),
    (b'"name":"slug"', b'"name":"\\u0073lug"'),
    (b'"in":"path"', b'"in":"\\u0070ath"'),
    (b'"minimum":1', b'"minimum":1e0'),
):
    invalid = template_compact.replace(old, new, 1)
    if invalid == template_compact:
        raise AssertionError("malformed outbound template fixture replacement did not apply")
    reject_template_client(invalid)

# One schema family admits either buffered adapter direction. Its
# independent declaration oracle fixes the typed path/query fields.
SHARED_SERVER_MODE = "--buffered-operation-adapters=server"
SHARED_CLIENT_MODE = "--buffered-operation-adapters=client"
shared_fixture = (HERE / "buffered-operation-adapters.json").read_bytes()
shared_document = json.loads(shared_fixture)
shared_reordered = reverse_members(shared_document)
for item in shared_reordered["paths"].values():
    for operation in item.values():
        if isinstance(operation, dict) and "parameters" in operation:
            operation["parameters"].reverse()

shared_server_source = accept(shared_fixture, SHARED_SERVER_MODE)
shared_client_source = accept(shared_fixture, SHARED_CLIENT_MODE)
for mode, expected in ((SHARED_SERVER_MODE, shared_server_source), (SHARED_CLIENT_MODE, shared_client_source)):
    if accept(shared_fixture, mode) != expected or accept(encode(shared_reordered), mode) != expected:
        raise AssertionError("shared operation source was nondeterministic")
    for public in (
        b"pub struct GetRequest_readPath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n    pub q_enabled: Option<bool>,\n    pub q_limit: Option<i32>,\n    pub q_offset: Option<i64>,\n    pub q_slug: String,\n}",
        b"pub struct GetRequest_optionalPath {\n    pub p_slug: String,\n    pub q_cursor: Option<String>,\n}",
        b"pub struct GetRequest_fixedQuery {\n    pub q_cursor: Option<String>,\n}",
        b"pub struct PostRequest_writePath {\n    pub p_slug: String,\n    pub p_enabled: bool,\n    pub p_limit: i32,\n    pub p_offset: i64,\n    pub body: Model_Change,\n}",
        b"pub struct GetRequest_fixedPrecedence {}",
        b"pub const PATH: &'static str = \"/unit/{slug}/{enabled}/{limit}/{offset}\";",
        b"pub struct GetResponse_readPath {\n    pub body: Model_Snapshot,\n}",
    ):
        if public not in expected:
            raise AssertionError("shared operation public declaration missing or changed")
    if accept(shared_fixture + b" " * (65536 - len(shared_fixture)), mode) != expected:
        raise AssertionError("shared operation exact input cap changed")
    reject(shared_fixture + b" " * (65537 - len(shared_fixture)), mode)

if b"pub const ROUTE: &'static str = \"/unit/:slug/:enabled/:limit/:offset\";" not in shared_server_source:
    raise AssertionError("shared inbound template route declaration missing")
if b"pub const ROUTE:" in shared_client_source:
    raise AssertionError("shared outbound profile emitted inbound route syntax")
if shared_server_source.count(b"pub fn from_request(") != 8 or shared_server_source.count(b"pub fn to_response(") != 8:
    raise AssertionError("shared server operation count changed")
if shared_client_source.count(b"pub fn to_request(") != 8 or shared_client_source.count(b"pub fn from_response<") != 8:
    raise AssertionError("shared client operation count changed")

reject(shared_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE, TEMPLATE_MODE, TEMPLATE_CLIENT_MODE):
    reject(shared_fixture, old_mode)
    for new_mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
        reject(shared_fixture, old_mode, new_mode)
        reject(shared_fixture, new_mode, old_mode)
reject(shared_fixture, "--buffered-operation-adapters")
reject(shared_fixture, "--buffered-operation-adapters=unknown")
reject(shared_fixture, SHARED_SERVER_MODE, SHARED_CLIENT_MODE)
reject(shared_fixture, SHARED_CLIENT_MODE, SHARED_SERVER_MODE)
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    for fixture in (get_fixture, post_fixture, mixed_fixture, combined_fixture, query_fixture, template_fixture):
        accept(fixture, mode)
    for model_only in (FIXTURE, codec_fixture, reference_array_fixture):
        reject(model_only, mode)


def shared_param(location, name, required=True, schema=None):
    if schema is None:
        schema = {"type": "string", "minLength": 1}
    return {"name": name, "in": location, "required": required, "schema": schema}


def shared_with_paths(paths):
    doc = copy.deepcopy(shared_document)
    doc["paths"] = paths
    return encode(doc)


def shared_get(name, parameters):
    return {"get": {
        "operationId": name, "parameters": parameters,
        "responses": copy.deepcopy(shared_document["paths"][template_path]["get"]["responses"]),
    }}


def reject_shared(data):
    reject(data, SHARED_SERVER_MODE)
    reject(data, SHARED_CLIENT_MODE)


def changed_shared(edit):
    doc = copy.deepcopy(shared_document)
    edit(doc)
    return encode(doc)


# Both location lists have their own eight-entry cap; same names are
# allowed across locations and total sixteen is supported.
names = ["n" + str(i) for i in range(8)]
path = "/p/" + "/".join("{" + name + "}" for name in names)
parameters = [shared_param("path", name) for name in reversed(names)]
parameters += [shared_param("query", name, False) for name in reversed(names)]
both_sixteen = shared_with_paths({path: shared_get("both", parameters)})
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    source = accept(both_sixteen, mode)
    for name in names:
        if f"    pub p_{name}: String,\n".encode() not in source or f"    pub q_{name}: Option<String>,\n".encode() not in source:
            raise AssertionError("shared per-location parameter cap lost a field")
reject_shared(shared_with_paths({
    path: shared_get("tooMany", parameters + [shared_param("query", "extra", False)]),
}))
# Nine query declarations with only one path declaration exceed the
# location cap independently of the aggregate sixteen-entry cap.
single_path = shared_param("path", "id")
eight_queries = [shared_param("query", name, False) for name in names]
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(shared_with_paths({"/a/{id}": shared_get("eightQuery", [single_path] + eight_queries)}), mode)
reject_shared(shared_with_paths({
    "/a/{id}": shared_get("nineQuery", [single_path] + eight_queries + [shared_param("query", "extra", False)]),
}))
nine_names = names + ["n8"]
reject_shared(shared_with_paths({
    "/p/" + "/".join("{" + name + "}" for name in nine_names):
        shared_get("tooManyPath", [shared_param("path", name) for name in nine_names]),
}))

extra = copy.deepcopy(shared_document["paths"]["/unit"])
extra.pop("post")
extra["get"]["operationId"] = "extra"
reject_shared(changed_shared(lambda doc: doc["paths"].update({"/extra": extra})))

for first, second in (
    ("/a/{x}", "/a/{y}"), ("/a/{x}", "/{y}/b"),
):
    reject_shared(shared_with_paths({
        first: shared_get("first", [shared_param("path", "x")]),
        second: shared_get("second", [shared_param("path", "y")]),
    }))


def shared_parameters(doc, method="get"):
    return doc["paths"][template_path][method]["parameters"]


def shared_selected(doc, location, name):
    return next(parameter for parameter in shared_parameters(doc) if parameter["in"] == location and parameter["name"] == name)


for edit in (
    lambda doc: shared_parameters(doc).append(copy.deepcopy(shared_selected(doc, "path", "slug"))),
    lambda doc: shared_parameters(doc).append(copy.deepcopy(shared_selected(doc, "query", "slug"))),
    lambda doc: shared_parameters(doc, "post").append(shared_param("query", "extra", False)),
    lambda doc: shared_parameters(doc).append(shared_param("path", "extra")),
    lambda doc: shared_selected(doc, "path", "slug").__setitem__("required", False),
    lambda doc: shared_selected(doc, "path", "slug").__setitem__("name", "different"),
    lambda doc: shared_selected(doc, "query", "slug").__setitem__("in", "header"),
    lambda doc: shared_selected(doc, "query", "slug").pop("required"),
    lambda doc: shared_selected(doc, "query", "slug").update({"style": "form"}),
    lambda doc: shared_selected(doc, "query", "limit").__setitem__("schema", {"type": "integer", "format": "int32", "minimum": -1}),
    lambda doc: shared_selected(doc, "path", "limit").__setitem__("schema", {"type": "integer", "format": "int32", "minimum": 1, "maximum": 2147483648}),
    lambda doc: shared_selected(doc, "query", "slug").__setitem__("schema", {"type": "string"}),
    lambda doc: shared_selected(doc, "query", "slug").__setitem__("schema", {"type": "array", "items": {"type": "string"}, "maxItems": 1}),
    lambda doc: doc["paths"][template_path]["get"].pop("parameters"),
    lambda doc: doc["paths"][template_path]["post"].pop("requestBody"),
    lambda doc: post_response_media(doc["paths"][template_path]["get"]).__setitem__("schema", ref("Missing")),
    lambda doc: doc["paths"][template_path]["get"].__setitem__("operationId", "writePath"),
    lambda doc: doc["paths"][template_path]["get"].update({"security": []}),
    lambda doc: doc.update({"security": []}),
):
    reject_shared(changed_shared(edit))

# Description-only 200 responses are admitted only by the explicit
# shared buffered operation family, alongside ordinary JSON responses.
bodyless_fixture = (HERE / "buffered-operation-bodyless.json").read_bytes()
bodyless_document = json.loads(bodyless_fixture)
bodyless_reordered = reverse_members(bodyless_document)

bodyless_server_source = accept(bodyless_fixture, SHARED_SERVER_MODE)
bodyless_client_source = accept(bodyless_fixture, SHARED_CLIENT_MODE)
for mode, expected in ((SHARED_SERVER_MODE, bodyless_server_source), (SHARED_CLIENT_MODE, bodyless_client_source)):
    if accept(bodyless_fixture, mode) != expected or accept(encode(bodyless_reordered), mode) != expected:
        raise AssertionError("description-only operation source changed under replay/reordering")
    for public in (
        b"pub struct GetResponse_emptyRead {}",
        b"pub struct PostResponse_emptyWrite {}",
        b"pub struct GetResponse_jsonRead {\n    pub body: Model_Payload,\n}",
        b"pub struct PostRequest_emptyWrite {\n    pub p_id: i32,\n    pub body: Model_Payload,\n}",
    ):
        if public not in expected:
            raise AssertionError("description-only response or typed request declaration missing")
    for name in (b"GetResponse_emptyRead", b"PostResponse_emptyWrite"):
        impl_body = expected.split(b"impl " + name + b" {", 1)[1].split(b"\npub struct ", 1)[0]
        if b"pub const STATUS: u16 = 200;" not in impl_body or b"pub const MEDIA_TYPE:" in impl_body:
            raise AssertionError("description-only response must have status but no media type")
    json_impl = expected.split(b"impl GetResponse_jsonRead {", 1)[1].split(b"\npub struct ", 1)[0]
    if b"pub const MEDIA_TYPE: &'static str = \"application/json\";" not in json_impl:
        raise AssertionError("JSON sibling lost media metadata")
    padded = bodyless_fixture + b" " * (65536 - len(bodyless_fixture))
    if accept(padded, mode) != expected:
        raise AssertionError("description-only exact schema input cap changed")
    reject(padded + b" ", mode)
if b"ResponseConstruction" not in bodyless_server_source:
    raise AssertionError("description-only server response construction error missing")
if b"ResponseConstruction" in shared_server_source or b"check_empty_response" in shared_client_source:
    raise AssertionError("JSON-only shared source gained description-only response helpers")

# The mixed fixture also has a templated operation. Use independently
# isolated fixed description-only GET and POST documents to ensure an
# older profile is not merely rejecting the template shape.
bodyless_get_only = copy.deepcopy(bodyless_document)
bodyless_get_only["paths"] = {"/empty": bodyless_document["paths"]["/empty"]}
bodyless_post_only = copy.deepcopy(bodyless_document)
post = copy.deepcopy(bodyless_document["paths"]["/submit/{id}"]["post"])
post.pop("parameters")
bodyless_post_only["paths"] = {"/submit": {"post": post}}
for dataset in (bodyless_fixture, encode(bodyless_get_only), encode(bodyless_post_only)):
    reject(dataset)
    for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE, TEMPLATE_MODE, TEMPLATE_CLIENT_MODE):
        reject(dataset, old_mode)

for edit in (
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("content", None),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("content", {}),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("headers", {}),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("description", ""),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("description", None),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].__setitem__("description", "x" * 257),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].pop("description"),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"]["200"].update({"links": {}}),
    lambda doc: doc["paths"]["/empty"]["get"]["responses"].update({"204": {"description": "Unexpected status"}}),
    lambda doc: doc["paths"]["/empty"]["get"].__setitem__("responses", {"204": {"description": "Unexpected status"}}),
    lambda doc: doc["paths"]["/submit/{id}"]["post"]["responses"]["200"].update({"content": {}}),
    lambda doc: doc["paths"]["/submit/{id}"]["post"].pop("requestBody"),
    lambda doc: doc["components"]["schemas"]["Payload"].update({"additionalProperties": True}),
):
    invalid = copy.deepcopy(bodyless_document)
    edit(invalid)
    for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
        reject(encode(invalid), mode)

bodyless_compact = encode(bodyless_document)
duplicate = bodyless_compact.replace(b'"description":"Completed"', b'"description":"Completed","description":"Duplicate"', 1)
if duplicate == bodyless_compact:
    raise AssertionError("duplicate description fixture did not apply")
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    reject(duplicate, mode)

# Bare bounded POST arrays are supported only in the two explicit shared
# profiles. Reuse an ordinary object-body sibling to guard its contract.
post_arrays_fixture = (HERE / "buffered-operation-post-arrays.json").read_bytes()
post_arrays_document = json.loads(post_arrays_fixture)
post_arrays_server_source = accept(post_arrays_fixture, SHARED_SERVER_MODE)
post_arrays_client_source = accept(post_arrays_fixture, SHARED_CLIENT_MODE)
for mode, expected in ((SHARED_SERVER_MODE, post_arrays_server_source), (SHARED_CLIENT_MODE, post_arrays_client_source)):
    if accept(post_arrays_fixture, mode) != expected or accept(encode(reverse_members(post_arrays_document)), mode) != expected:
        raise AssertionError("bounded POST array source changed under replay/member reordering")
    for snippet in (
        b"pub struct PostRequest_batchWrite {\n    pub body: Vec<Model_Record>,\n}",
        b"pub struct PostRequest_zeroWrite {\n    pub p_id: i32,\n    pub body: Vec<Model_Record>,\n}",
        b"pub struct PostRequest_singleWrite {\n    pub body: Model_Record,\n}",
        b"pub struct PostResponse_batchWrite {}",
        b"pub struct PostResponse_zeroWrite {\n    pub body: Model_Record,\n}",
    ):
        if snippet not in expected:
            raise AssertionError("bounded POST array public contract changed")
    if len(post_arrays_fixture) > 65536:
        raise AssertionError("unexpected oversized independent fixture")
    padded = post_arrays_fixture + b" " * (65536 - len(post_arrays_fixture))
    if accept(padded, mode) != expected:
        raise AssertionError("exact schema input cap changed for POST arrays")
    reject(padded + b" ", mode)

def post_array_schema(doc):
    return doc["paths"]["/batch"]["post"]["requestBody"]["content"]["application/json"]["schema"]

def changed_post_array(edit):
    doc = copy.deepcopy(post_arrays_document)
    edit(doc)
    return encode(doc)

# Isolated literal operation with an ordinary JSON 200, so older profiles
# cannot reject merely because the full fixture also has templates or empty 200.
post_array_only = copy.deepcopy(post_arrays_document)
post_array_only["paths"] = {"/batch": post_array_only["paths"]["/batch"]}
post_array_only["paths"]["/batch"]["post"]["responses"] = copy.deepcopy(post_arrays_document["paths"]["/single"]["post"]["responses"])
post_array_only_fixture = encode(post_array_only)
reject(post_array_only_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE, TEMPLATE_MODE, TEMPLATE_CLIENT_MODE):
    reject(post_array_only_fixture, old_mode)

for edit in (
    lambda doc: post_array_schema(doc).pop("maxItems"),
    lambda doc: post_array_schema(doc).__setitem__("maxItems", -1),
    lambda doc: post_array_schema(doc).__setitem__("maxItems", 257),
    lambda doc: post_array_schema(doc).__setitem__("maxItems", 2.5),
    lambda doc: post_array_schema(doc).__setitem__("maxItems", "2"),
    lambda doc: post_array_schema(doc).__setitem__("maxItems", True),
    lambda doc: post_array_schema(doc).update({"minItems": 1}),
    lambda doc: post_array_schema(doc).update({"uniqueItems": True}),
    lambda doc: post_array_schema(doc).__setitem__("items", {"type": "string"}),
    lambda doc: post_array_schema(doc).__setitem__("items", {"type": "array", "items": ref("Record"), "maxItems": 1}),
    lambda doc: post_array_schema(doc).__setitem__("items", ref("Missing")),
    lambda doc: post_array_schema(doc).__setitem__("items", {"$ref": "#/components/schemas/Record", "type": "object"}),
    lambda doc: doc["components"]["schemas"].__setitem__("Record", {"type": "array", "items": {"type": "string"}, "maxItems": 1}),
    lambda doc: doc["paths"]["/batch"]["post"]["requestBody"].update({"required": False}),
    lambda doc: doc["paths"]["/batch"]["post"]["requestBody"]["content"].update({"text/plain": {"schema": {"type": "string"}}}),
    lambda doc: doc["paths"]["/single"]["post"]["responses"]["200"]["content"]["application/json"].__setitem__("schema", {"type": "array", "items": ref("Record")}),
):
    reject_shared(changed_post_array(edit))

compact_post_array = encode(post_arrays_document)
for invalid in (
    compact_post_array.replace(b'"maxItems":2', b'"maxItems":2e0', 1),
    compact_post_array.replace(b'"maxItems":2', b'"maxItems":2,"\\u006daxItems":2', 1),
):
    if invalid == compact_post_array:
        raise AssertionError("array limit mutation did not apply")
    reject_shared(invalid)

for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(changed_post_array(lambda doc: post_array_schema(doc).__setitem__("maxItems", 256)), mode)

# A bare array contributes its own indexed value in addition to the complete
# object weight of every admitted child. Weight 65, count 126 ->8191;
# 127 ->8256, over the document limit.
def post_array_value_bound(cap):
    doc = copy.deepcopy(post_array_only)
    doc["components"]["schemas"]["Record"] = model({
        "flags": {"type": "array", "items": {"type": "boolean"}, "maxItems": 63},
    }, ["flags"])
    post_array_schema(doc)["maxItems"] = cap
    return encode(doc)
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(post_array_value_bound(126), mode)
    reject(post_array_value_bound(127), mode)

# A one-element top-level array reaches the exact 8192 value cap when
# its Record weighs 8191, using two closed child models at full bounds.
def post_array_exact_value_bound(tail):
    doc = copy.deepcopy(post_array_only)
    schemas = doc["components"]["schemas"]
    def arrays_with_last(last):
        return {"a" + str(i): {"type": "array", "items": {"type": "boolean"}, "maxItems": 256 if i != 15 else last} for i in range(16)}
    schemas["A"] = model(arrays_with_last(256))
    schemas["B"] = model(arrays_with_last(tail))
    schemas["Record"] = model({"a": ref("A"), "b": ref("B")})
    post_array_schema(doc)["maxItems"] = 1
    return encode(doc)
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(post_array_exact_value_bound(220), mode)
    reject(post_array_exact_value_bound(221), mode)

# Closed, bounded bare JSON arrays as the entire 200 response. Both
# directions independently preserve the typed response and body metadata.
response_arrays_fixture = (HERE / "buffered-operation-response-arrays.json").read_bytes()
response_arrays_document = json.loads(response_arrays_fixture)
response_arrays_server_source = accept(response_arrays_fixture, SHARED_SERVER_MODE)
response_arrays_client_source = accept(response_arrays_fixture, SHARED_CLIENT_MODE)
for mode, expected in ((SHARED_SERVER_MODE, response_arrays_server_source), (SHARED_CLIENT_MODE, response_arrays_client_source)):
    if accept(response_arrays_fixture, mode) != expected or accept(encode(reverse_members(response_arrays_document)), mode) != expected:
        raise AssertionError("bounded response array source changed under replay/member reordering")
    for snippet in (
        b"pub struct GetRequest_listRecords {\n    pub q_limit: i32,\n}",
        b"pub struct GetResponse_listRecords {\n    pub body: Vec<Model_Record>,\n}",
        b"pub struct GetResponse_emptyRecords {\n    pub body: Vec<Model_ZeroRecord>,\n}",
        b"pub struct PostRequest_echoRecords {\n    pub p_id: i32,\n    pub body: Vec<Model_Record>,\n}",
        b"pub struct PostResponse_echoRecords {\n    pub body: Vec<Model_Record>,\n}",
        b"pub struct GetResponse_singleRecord {\n    pub body: Model_Record,\n}",
        b"pub struct GetResponse_doneRecord {}",
    ):
        if snippet not in expected:
            raise AssertionError("bounded response array public contract changed")
    for name in (b"GetResponse_listRecords", b"GetResponse_emptyRecords", b"PostResponse_echoRecords"):
        impl_body = expected.split(b"impl " + name + b" {", 1)[1].split(b"\npub struct ", 1)[0]
        if b"pub const STATUS: u16 = 200;" not in impl_body or b"pub const MEDIA_TYPE: &'static str = \"application/json\";" not in impl_body:
            raise AssertionError("bounded array response must retain 200 and JSON metadata")
    padded = response_arrays_fixture + b" " * (65536 - len(response_arrays_fixture))
    if accept(padded, mode) != expected:
        raise AssertionError("exact schema input cap changed for response arrays")
    reject(padded + b" ", mode)

for name, cap, target in ((b"GetResponse_listRecords", 2, b"Record"), (b"PostResponse_echoRecords", 2, b"Record"), (b"GetResponse_emptyRecords", 0, b"ZeroRecord")):
    impl_body = response_arrays_server_source.split(b"impl " + name + b" {", 1)[1].split(b"\npub struct ", 1)[0]
    call = b"        let body = Model_" + target + b"::encode_array(&self.body, " + str(cap).encode() + b").map_err(|error| OpenApiBufferedAdapterError::Codec(error))?;"
    if call not in impl_body or b"Response::json(Status::Ok, body).map_err(|error| OpenApiBufferedAdapterError::ResponseDocument(error))" not in impl_body:
        raise AssertionError("server response array lost typed bounded writer")
    impl_body = response_arrays_client_source.split(b"impl " + name + b" {", 1)[1].split(b"\npub struct ", 1)[0]
    decoder = (
        b"        check_buffered_response(response, bytes)?;\n"
        b"        let tree = JsonTree::parse(bytes).map_err(|error| OpenApiBufferedClientAdapterError::Codec(OpenApiCodecError::Document(error)))?;\n"
        b"        let root = tree.root();\n"
        b"        let body = Model_" + target + b"::decode_array(&root, " + str(cap).encode() + b").map_err(|error| OpenApiBufferedClientAdapterError::Codec(error))?;"
    )
    if decoder not in impl_body:
        raise AssertionError("client response array lost pre-decode buffered guards or typed capped decoder")

# Isolate response shape from the shared-only query/template/POST-array
# and description-only contract, so legacy refusal tests the array itself.
response_array_only = copy.deepcopy(response_arrays_document)
response_array_only["paths"] = {"/records": response_array_only["paths"]["/records"]}
response_array_only["paths"]["/records"]["get"].pop("parameters")
response_array_only_fixture = encode(response_array_only)
reject(response_array_only_fixture)
for old_mode in (GET_MODE, POST_MODE, MIXED_MODE, CODEC_MODE, COMBINED_MODE, BUFFERED_MODE, BUFFERED_CLIENT_MODE, QUERY_MODE, QUERY_CLIENT_MODE, TEMPLATE_MODE, TEMPLATE_CLIENT_MODE):
    reject(response_array_only_fixture, old_mode)

def response_array_schema(doc):
    return doc["paths"]["/records"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]

def changed_response_array(edit):
    doc = copy.deepcopy(response_arrays_document)
    edit(doc)
    return encode(doc)

for edit in (
    lambda doc: response_array_schema(doc).pop("maxItems"),
    lambda doc: response_array_schema(doc).__setitem__("maxItems", -1),
    lambda doc: response_array_schema(doc).__setitem__("maxItems", 257),
    lambda doc: response_array_schema(doc).__setitem__("maxItems", 1.5),
    lambda doc: response_array_schema(doc).__setitem__("maxItems", "2"),
    lambda doc: response_array_schema(doc).__setitem__("maxItems", False),
    lambda doc: response_array_schema(doc).update({"minItems": 1}),
    lambda doc: response_array_schema(doc).update({"uniqueItems": True}),
    lambda doc: response_array_schema(doc).__setitem__("items", {"type": "boolean"}),
    lambda doc: response_array_schema(doc).__setitem__("items", {"type": "array", "items": ref("Record"), "maxItems": 1}),
    lambda doc: response_array_schema(doc).__setitem__("items", ref("Missing")),
    lambda doc: doc["paths"]["/zero"]["get"]["responses"]["200"]["content"]["application/json"]["schema"].__setitem__("items", ref("Missing")),
    lambda doc: response_array_schema(doc).__setitem__("items", model({})),
    lambda doc: response_array_schema(doc).__setitem__("items", {"$ref": "#/components/schemas/Record", "type": "object"}),
    lambda doc: doc["components"]["schemas"].__setitem__("Record", {"type": "array", "items": {"type": "boolean"}, "maxItems": 1}),
    lambda doc: doc["paths"]["/records"]["get"]["responses"]["200"]["content"].update({"text/plain": {"schema": {"type": "string"}}}),
    lambda doc: doc["paths"]["/records"]["get"]["responses"]["200"].update({"headers": {}}),
    lambda doc: doc["paths"]["/records"]["get"]["responses"]["200"].pop("description"),
    lambda doc: doc["paths"]["/records"]["get"]["responses"].update({"201": {"description": "Different status"}}),
    lambda doc: doc["paths"]["/echo/{id}"]["post"]["responses"]["200"]["content"]["application/json"]["schema"].pop("maxItems"),
):
    reject_shared(changed_response_array(edit))

compact_response_array = encode(response_array_only)
for invalid in (
    compact_response_array.replace(b'"maxItems":2', b'"maxItems":2e0', 1),
    compact_response_array.replace(b'"maxItems":2', b'"maxItems":2,"\\u006daxItems":2', 1),
):
    if invalid == compact_response_array:
        raise AssertionError("response array limit mutation did not apply")
    reject_shared(invalid)

for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(changed_response_array(lambda doc: response_array_schema(doc).__setitem__("maxItems", 256)), mode)
    accept(response_array_only_fixture, mode)
    # Previously isolated array requests also permit the newly bounded
    # array response; old fixed-POST profile refusal remains covered above.
    accept(changed_post_array(lambda doc: doc["paths"]["/single"]["post"]["responses"]["200"]["content"]["application/json"].__setitem__("schema", {"type": "array", "items": ref("Record"), "maxItems": 1})), mode)

# Root-array count boundary independent of the existing array-request witness.
# A closed child weighs 65 indexed values and 126 children+root =8191.
def response_array_value_bound(cap):
    doc = copy.deepcopy(response_array_only)
    doc["components"]["schemas"]["Record"] = model({
        "flags": {"type": "array", "items": {"type": "boolean"}, "maxItems": 63},
    }, ["flags"])
    response_array_schema(doc)["maxItems"] = cap
    return encode(doc)

# Record weighs 8191, using full nested weights (4113 +4077 +1).
# The root array with one Record is exactly 8192; next step is 8193.
def response_array_exact_value_bound(tail):
    doc = copy.deepcopy(response_array_only)
    schemas = doc["components"]["schemas"]
    def arrays_with_last(last):
        return {"a" + str(i): {"type": "array", "items": {"type": "boolean"}, "maxItems": 256 if i != 15 else last} for i in range(16)}
    schemas["A"] = model(arrays_with_last(256))
    schemas["B"] = model(arrays_with_last(tail))
    schemas["Record"] = model({"a": ref("A"), "b": ref("B")})
    response_array_schema(doc)["maxItems"] = 1
    return encode(doc)
for mode in (SHARED_SERVER_MODE, SHARED_CLIENT_MODE):
    accept(response_array_value_bound(126), mode)
    reject(response_array_value_bound(127), mode)
    accept(response_array_exact_value_bound(220), mode)
    reject(response_array_exact_value_bound(221), mode)

# Only fully accepted independent fixtures are written to fixed output
# locations for the separate compiled consumer. No path is taken from schema.
generated = HERE / "generated"
generated.mkdir(exist_ok=True)
# Compile the actual generator output, not merely the independent fixture.
actual = accept(FIXTURE)
if actual != EXPECTED:
    raise AssertionError("source changed after qualification")
(generated / "models.rt").write_bytes(actual)
for fixture, expected, filename in (
    (get_fixture, get_expected, "literal_get.rt"),
    (root_get_fixture, root_get_expected, "literal_root_get.rt"),
    (multi_get_fixture, multi_get_expected, "literal_multi_get.rt"),
):
    actual = accept_get(fixture)
    if actual != expected:
        raise AssertionError("literal GET source changed after qualification")
    (generated / filename).write_bytes(actual)
actual = accept_post(post_fixture)
if actual != post_expected:
    raise AssertionError("literal POST source changed after qualification")
(generated / "literal_post.rt").write_bytes(actual)
actual = accept_mixed(mixed_fixture)
if actual != mixed_expected:
    raise AssertionError("mixed operation source changed after qualification")
(generated / "literal_operations.rt").write_bytes(actual)
actual = accept_codecs(codec_fixture)
if actual != codec_expected:
    raise AssertionError("closed scalar codec source changed after qualification")
(generated / "scalar_codecs.rt").write_bytes(actual)
actual = accept_codecs(array_fixture)
if actual != array_expected:
    raise AssertionError("bounded array codec source changed after qualification")
(generated / "array_codecs.rt").write_bytes(actual)
actual = accept_codecs(reference_fixture)
if actual != reference_expected:
    raise AssertionError("reference codec source changed after qualification")
(generated / "reference_codecs.rt").write_bytes(actual)
actual = accept_codecs(reference_array_fixture)
if actual != reference_array_expected:
    raise AssertionError("reference-array codec source changed after qualification")
(generated / "reference_array_codecs.rt").write_bytes(actual)
actual = accept_combined(combined_fixture)
if actual != combined_expected:
    raise AssertionError("combined literal codec source changed after qualification")
(generated / "literal_json_codecs.rt").write_bytes(actual)
actual = accept_buffered(combined_fixture)
if actual != buffered_expected:
    raise AssertionError("buffered source changed after qualification")
(generated / "literal_buffered_adapters.rt").write_bytes(actual)
actual = accept_buffered(mixed_fixture)
if actual != buffered_scalar_expected:
    raise AssertionError("buffered scalar source changed after qualification")
(generated / "literal_buffered_scalar.rt").write_bytes(actual)
actual = accept_buffered_client(combined_fixture)
if actual != buffered_client_expected:
    raise AssertionError("buffered outbound source changed after qualification")
(generated / "literal_buffered_client_adapters.rt").write_bytes(actual)
actual = accept_buffered_client(mixed_fixture)
if actual != buffered_client_scalar_expected:
    raise AssertionError("buffered outbound scalar source changed after qualification")
(generated / "literal_buffered_client_scalar.rt").write_bytes(actual)
actual = accept_query(query_fixture)
if actual != query_expected:
    raise AssertionError("buffered query source changed after qualification")
(generated / "literal_buffered_query_adapters.rt").write_bytes(actual)
actual = accept_query_client(query_fixture)
if actual != query_client_expected:
    raise AssertionError("buffered outbound query source changed after qualification")
(generated / "literal_buffered_query_client_adapters.rt").write_bytes(actual)
actual = accept_query_client(required_query_client_fixture)
if actual != required_query_client_expected:
    raise AssertionError("required outbound query source changed after qualification")
(generated / "literal_buffered_query_client_required.rt").write_bytes(actual)
actual = accept_template(template_fixture)
if actual != template_source:
    raise AssertionError("templated adapter source changed after qualification")
(generated / "templated_buffered_adapters.rt").write_bytes(actual)
actual = accept_template_client(template_fixture)
if actual != template_client_source:
    raise AssertionError("outbound templated source changed after qualification")
(generated / "templated_buffered_client_adapters.rt").write_bytes(actual)
for mode, expected, filename in (
    (SHARED_SERVER_MODE, shared_server_source, "buffered_operation_server.rt"),
    (SHARED_CLIENT_MODE, shared_client_source, "buffered_operation_client.rt"),
):
    actual = accept(shared_fixture, mode)
    if actual != expected:
        raise AssertionError("shared operation source changed after qualification")
    (generated / filename).write_bytes(actual)
for mode, expected, filename in (
    (SHARED_SERVER_MODE, bodyless_server_source, "buffered_operation_bodyless_server.rt"),
    (SHARED_CLIENT_MODE, bodyless_client_source, "buffered_operation_bodyless_client.rt"),
):
    actual = accept(bodyless_fixture, mode)
    if actual != expected:
        raise AssertionError("description-only operation source changed after qualification")
    (generated / filename).write_bytes(actual)
for mode, expected, filename in (
    (SHARED_SERVER_MODE, post_arrays_server_source, "buffered_operation_post_array_server.rt"),
    (SHARED_CLIENT_MODE, post_arrays_client_source, "buffered_operation_post_array_client.rt"),
):
    actual = accept(post_arrays_fixture, mode)
    if actual != expected:
        raise AssertionError("bounded POST array source changed after qualification")
    (generated / filename).write_bytes(actual)
for mode, expected, filename in (
    (SHARED_SERVER_MODE, response_arrays_server_source, "buffered_operation_response_array_server.rt"),
    (SHARED_CLIENT_MODE, response_arrays_client_source, "buffered_operation_response_array_client.rt"),
):
    actual = accept(response_arrays_fixture, mode)
    if actual != expected:
        raise AssertionError("bounded response array source changed after qualification")
    (generated / filename).write_bytes(actual)
print("bounded OpenAPI generator fixtures passed")
