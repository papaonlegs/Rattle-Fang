"""Finite OpenAPI 3.1.0 description evaluation, not a general validator/codegen.

Hosted fixture only. The native receipt comes from successful App registrations
and actual compiled-router dispatch labels, with sampled HTTP wire checks.
The externally authored document is checked against that receipt independently
of the co-located manual operation descriptions.
"""

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import subprocess
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
MAX_RECEIPT = 32_768
MAX_DOCUMENT = 65_536
MAX_GRAPH = 64 << 20
MAX_IMAGE = 32 << 20
MAX_COMPILER = 512 << 20
MAX_THEOREM = 128 << 20
COMPILER_SHA256 = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
APP_TARGETS = {"//:openapi_fixture", "@//:openapi_fixture", "@@//:openapi_fixture"}
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}\Z")
LITERAL = re.compile(r"[A-Za-z0-9._~-]+\Z")
OPERATION = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")
BOOK = ("GET", "/v1/books/:id")
FEATURED = ("GET", "/v1/books/featured")
QUOTE = ("POST", "/v1/books/:id/hold-quote")
KEYS = {BOOK, FEATURED, QUOTE}
CASES = (
    (*FEATURED, 200), (*BOOK, 200), (*BOOK, 400), (*BOOK, 422),
    (*QUOTE, 403), (*QUOTE, 403), (*QUOTE, 400), (*QUOTE, 422), (*QUOTE, 200),
    ("unmatched", "method-not-allowed", 405), ("unmatched", "not-found", 404),
)

# These are explicit document-level declarations in the co-located approach,
# not facts discovered from Fang. The separate JSON file is authored on its own.
INFO = {
    "title": "Fang OpenAPI evaluation",
    "version": "0.1.0",
    "description": ("Finite catalogue consumer evaluation only. The listed operations, schemas "
                    "and sample statuses are not a complete production API contract."),
}
COMPONENTS = {"securitySchemes": {"EvaluationKey": {
    "type": "apiKey", "in": "header", "name": "X-Evaluation-Key",
    "description": "Synthetic evaluation header only. Not a production authentication mechanism.",
}}}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON key")
        result[key] = value
    return result


def reject_number(_):
    raise ValueError("noninteger or nonfinite number outside evaluation profile")


def integer_token(word):
    require(len(word) <= 8, "integer token outside evaluation limit")
    return int(word)


def parse_json(raw):
    require(isinstance(raw, (str, bytes)) and len(raw) <= MAX_DOCUMENT,
            "JSON outside evaluation size")
    return json.loads(raw, object_pairs_hook=no_duplicates, parse_float=reject_number,
                      parse_constant=reject_number, parse_int=integer_token)


def canonical(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()


def regular(path, cap):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= cap,
            "missing, linked or oversized evaluation input")
    raw = path.read_bytes()
    require(0 < len(raw) <= cap, "oversized evaluation input")
    return raw


def exact_keys(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys()
            and obj.keys() <= set(required) | set(optional),
            "unsupported or missing object field in evaluation profile")


def text(value):
    require(type(value) is str and 0 < len(value) <= 512
            and all(32 <= ord(ch) < 127 for ch in value),
            "invalid evaluation text")


def project(method, pattern):
    # The fixture supports only absolute, nonempty ASCII segments and
    # whole-segment :name parameters. Even other legal Fang or OAS routes
    # are refused rather than silently translated.
    require(method in ("GET", "POST"), "unsupported method in evaluation profile")
    require(type(pattern) is str and 1 < len(pattern) <= 128 and pattern.startswith("/"),
            "invalid evaluation path")
    path, names, shape = [], [], []
    for part in pattern[1:].split("/"):
        if part.startswith(":"):
            name = part[1:]
            require(NAME.fullmatch(name) and name not in names and len(names) < 8,
                    "invalid or repeated path parameter")
            path.append("{" + name + "}")
            names.append(name)
            shape.append(":")
        else:
            require(LITERAL.fullmatch(part) and part not in (".", ".."),
                    "unsupported literal, wildcard or escaped path")
            path.append(part)
            shape.append(part)
    return method.lower(), "/" + "/".join(path), tuple(names), tuple(shape)


def inventory(registrations):
    result, shapes = {}, {}
    for key in registrations:
        method, path, names, shape = project(*key)
        require(shape not in shapes or shapes[shape] == path,
                "same OpenAPI path hierarchy uses different parameter names")
        shapes[shape] = path
        require((method, path) not in result, "duplicate projected operation")
        result[method, path] = (key, names)
    return result


def parse_receipt(raw):
    require(type(raw) is bytes and 0 < len(raw) <= MAX_RECEIPT,
            "native receipt size")
    decoded = raw.decode("utf-8", errors="strict")
    require(decoded.endswith("\n") and "\r" not in decoded and "\0" not in decoded,
            "malformed native receipt framing")
    lines = decoded[:-1].split("\n")
    require(len(lines) == len(KEYS) + len(CASES) + 1 and
            lines[-1] == f"complete\t{len(KEYS)}\t{len(CASES)}",
            "incomplete or additional native evidence")
    registrations = {}
    for line in lines[:len(KEYS)]:
        row = line.split("\t")
        require(len(row) == 4 and row[0] == "registration", "bad registration receipt")
        key = (row[1], row[2])
        require(key not in registrations, "duplicate registration receipt")
        project(*key)
        registrations[key] = parse_json(row[3])
    require(set(registrations) == KEYS, "unexpected registered operation roster")
    observations = {key: [] for key in registrations}
    for line, want in zip(lines[len(KEYS):-1], CASES):
        row = line.split("\t")
        if want[0] == "unmatched":
            require(row == ["unmatched", want[1], str(want[2])],
                    "wrong unmatched dispatch or wire status")
            continue
        require(len(row) == 5 and row[:4] == ["matched", want[0], want[1], str(want[2])],
                "wrong actual winning route or wire status")
        key, status = (row[1], row[2]), want[2]
        require(key in observations, "unregistered winning route")
        if status == 200:
            sample = parse_json(row[4])
        else:
            require(row[4] == "-", "unexpected error-body receipt")
            sample = None
        observations[key].append((status, sample))
    require(all(any(status == 200 for status, _ in rows) for rows in observations.values()),
            "no actual successful dispatch for a registered operation")
    return registrations, observations


def validate_schema(schema, depth=0):
    require(depth <= 4 and type(schema) is dict, "unsupported schema nesting")
    kind = schema.get("type")
    if kind == "integer":
        exact_keys(schema, {"type", "minimum", "maximum"})
        lower, upper = schema["minimum"], schema["maximum"]
        require(type(lower) is int and type(upper) is int and -1_000_000 <= lower <= upper <= 1_000_000,
                "invalid integer schema bounds")
    elif kind == "boolean":
        exact_keys(schema, {"type"})
    elif kind == "object":
        exact_keys(schema, {"type", "properties", "required"}, {"additionalProperties"})
        properties, names = schema["properties"], schema["required"]
        require(type(properties) is dict and 0 < len(properties) <= 8
                and all(NAME.fullmatch(name) for name in properties),
                "unsupported object properties")
        require(type(names) is list and all(type(name) is str and name in properties for name in names)
                and len(set(names)) == len(names), "invalid required properties")
        if "additionalProperties" in schema:
            require(type(schema["additionalProperties"]) is bool, "unsupported additionalProperties")
        for value in properties.values():
            validate_schema(value, depth + 1)
    else:
        raise ValueError("unsupported schema type")


def check_value(value, schema):
    kind = schema["type"]
    if kind == "integer":
        require(type(value) is int and schema["minimum"] <= value <= schema["maximum"],
                "sample violates stated integer schema")
    elif kind == "boolean":
        require(type(value) is bool, "sample violates stated boolean schema")
    else:
        properties = schema["properties"]
        require(type(value) is dict and set(schema["required"]) <= value.keys(),
                "sample lacks stated object fields")
        if schema.get("additionalProperties") is False:
            require(value.keys() <= properties.keys(), "sample contains undeclared property")
        for name in properties.keys() & value.keys():
            check_value(value[name], properties[name])


def json_schema(content):
    exact_keys(content, {"application/json"})
    media = content["application/json"]
    exact_keys(media, {"schema"})
    validate_schema(media["schema"])
    return media["schema"]


def parameters(operation, names, observations, method):
    if not names:
        require("parameters" not in operation, "undeclared path parameter")
        return
    rows = operation.get("parameters")
    require(type(rows) is list and len(rows) == len(names), "missing or extra path parameter")
    seen = set()
    for row in rows:
        exact_keys(row, {"name", "in", "required", "schema"})
        name = row["name"]
        require(type(name) is str and name in names and name not in seen
                and row["in"] == "path" and row["required"] is True,
                "wrong name, location or required path parameter")
        validate_schema(row["schema"])
        seen.add(name)
    require(seen == set(names), "path parameters differ from registration")
    # Application-specific manual contract, not reflection from Fang. Both
    # parameter routes call the same book_id helper: unsigned, 1..999. The
    # actual GET probes reject 0 and x; the successful wire probes carry the
    # concrete numeric input (8 for GET, 7 for POST) in their response.
    require(names == ("id",) and len(rows) == 1, "unsupported numeric path profile")
    schema = rows[0]["schema"]
    require(schema == {"type": "integer", "minimum": 1, "maximum": 999},
            "declared path bounds disagree with the finite catalogue policy")
    expected = 8 if method == "get" else 7
    samples = [sample for status, sample in observations if status == 200]
    require(len(samples) == 1 and type(samples[0]) is dict
            and type(samples[0].get("id")) is int and samples[0]["id"] == expected,
            "actual successful numeric path sample differs")
    check_value(samples[0]["id"], schema)
    for rejected in (0, "x"):
        try:
            check_value(rejected, schema)
        except ValueError:
            continue
        raise ValueError("stated path schema admits a rejected numeric input")


def validate_operation(operation, method, names, observations):
    exact_keys(operation, {"operationId", "description", "responses", "security"},
               {"parameters", "requestBody"})
    require(type(operation["operationId"]) is str and OPERATION.fullmatch(operation["operationId"]),
            "invalid operation id")
    text(operation["description"])
    parameters(operation, names, observations, method)
    # This application policy is manual and specific to the fixture. The
    # actual native probe exercises successful and denied header admission.
    if method == "post":
        require(operation["security"] == [{"EvaluationKey": []}], "wrong synthetic route security")
        body = operation.get("requestBody")
        exact_keys(body, {"required", "content"})
        require(body["required"] is True, "missing required input body")
        schema = json_schema(body["content"])
        check_value({"copies": 2}, schema)
        for rejected in ({"copies": 4}, {"copies": "2"}, {}):
            try:
                check_value(rejected, schema)
            except ValueError:
                continue
            raise ValueError("stated schema admits a rejected synthetic input")
    else:
        require(operation["security"] == [] and "requestBody" not in operation,
                "unexpected security or input on public read")
    responses = operation["responses"]
    statuses = {str(status) for status, _ in observations}
    require(type(responses) is dict and responses.keys() == statuses | {"default"},
            "stated finite status set disagrees with actual samples")
    for code, response in responses.items():
        exact_keys(response, {"description", "content"} if code == "200" else {"description"})
        text(response["description"])
    schema = json_schema(responses["200"]["content"])
    for status, sample in observations:
        if status == 200:
            check_value(sample, schema)


def validate_document(document, routes, observations):
    exact_keys(document, {"openapi", "info", "paths", "components"})
    require(document["openapi"] == "3.1.0", "unsupported OpenAPI edition")
    exact_keys(document["info"], {"title", "version", "description"})
    for value in document["info"].values():
        text(value)
    require(document["components"] == COMPONENTS, "unsupported or wrong synthetic security scheme")
    paths = document["paths"]
    require(type(paths) is dict and paths, "missing external paths")
    seen, ids = set(), set()
    for path, methods in paths.items():
        require(type(methods) is dict and methods, "missing operation for a path")
        for method, operation in methods.items():
            projected = (method, path)
            require(projected in routes and projected not in seen,
                    "documented method/path was not registered")
            key, names = routes[projected]
            validate_operation(operation, method, names, observations[key])
            identifier = operation["operationId"]
            require(identifier not in ids, "duplicate operationId")
            seen.add(projected)
            ids.add(identifier)
    require(seen == set(routes), "registered operation absent from document")


def verify(raw, external):
    registrations, observations = parse_receipt(raw)
    routes = inventory(registrations)
    # The outside description is checked against actual registrations and
    # observations, without using the co-located operation object first.
    validate_document(external, routes, observations)
    paths = {}
    for (method, path), (key, _) in routes.items():
        paths.setdefault(path, {})[method] = registrations[key]
    colocated = {"openapi": "3.1.0", "info": INFO, "paths": paths, "components": COMPONENTS}
    validate_document(colocated, routes, observations)
    rendered = canonical(colocated)
    require(rendered == canonical(external), "manual descriptions disagree")
    return rendered, {"registered_operations": len(routes), "matched_samples": sum(map(len, observations.values())),
                      "unmatched_samples": 2, "compared_sampled_success_bodies": sum(
                          status == 200 for rows in observations.values() for status, _ in rows)}


def synthetic_receipt(external):
    # This is solely a parser/checker fixture. It is not a native result.
    paths = external["paths"]
    lines = []
    for key in (BOOK, FEATURED, QUOTE):
        method, path, _, _ = project(*key)
        operation = canonical(paths[path][method]).decode().strip()
        lines.append("\t".join(("registration", key[0], key[1], operation)))
    samples = {
        FEATURED: '{"id":7,"available":true}',
        BOOK: '{"id":8,"available":false}',
        QUOTE: '{"id":7,"copies":2}',
    }
    for method, pattern, status in CASES:
        if method == "unmatched":
            lines.append(f"unmatched\t{pattern}\t{status}")
        else:
            body = samples[(method, pattern)] if status == 200 else "-"
            lines.append(f"matched\t{method}\t{pattern}\t{status}\t{body}")
    lines.append(f"complete\t{len(KEYS)}\t{len(CASES)}")
    return ("\n".join(lines) + "\n").encode()


def controls(raw, external):
    rejected = []
    original, _ = verify(raw, external)
    lines = raw.decode("utf-8").splitlines()
    count = len(KEYS)
    reordered = ("\n".join(list(reversed(lines[:count])) + lines[count:]) + "\n").encode()
    require(verify(reordered, external)[0] == original, "registration order changed canonical description")

    def refuse(name, check):
        try:
            check()
        except ValueError:
            rejected.append(name)
            return
        raise AssertionError("evaluation control unexpectedly accepted: " + name)

    def wrong_doc(name, edit):
        changed = copy.deepcopy(external)
        edit(changed)
        refuse(name, lambda: verify(raw, changed))

    def wrong_lines(name, edit):
        lines = raw.decode("utf-8").splitlines()
        edit(lines)
        changed = ("\n".join(lines) + "\n").encode()
        refuse(name, lambda: verify(changed, external))

    book_path = "/v1/books/{id}"
    quote_path = "/v1/books/{id}/hold-quote"

    def book_op(doc):
        return doc["paths"][book_path]["get"]

    def quote_op(doc):
        return doc["paths"][quote_path]["post"]

    def book_schema(doc):
        return book_op(doc)["responses"]["200"]["content"]["application/json"]["schema"]

    wrong_doc("missing-operation", lambda d: d["paths"].pop(book_path))
    wrong_doc("unregistered-method", lambda d: d["paths"][book_path].update({"head": copy.deepcopy(book_op(d))}))
    wrong_doc("wrong-template-name", lambda d: book_op(d)["parameters"][0].update({"name": "other"}))
    wrong_doc("optional-path-parameter", lambda d: book_op(d)["parameters"][0].update({"required": False}))
    wrong_doc("missing-sampled-status", lambda d: book_op(d)["responses"].pop("400"))
    wrong_doc("unsampled-status", lambda d: book_op(d)["responses"].update({"500": {"description": "extra"}}))
    wrong_doc("wrong-security", lambda d: quote_op(d).update({"security": []}))
    wrong_doc("undeclared-security-component", lambda d: d["components"].update({"schemas": {}}))
    wrong_doc("omitted-input", lambda d: quote_op(d).pop("requestBody"))
    wrong_doc("unsupported-reference", lambda d: book_schema(d).update({"$ref": "elsewhere.json"}))
    wrong_doc("bad-integer-bounds", lambda d: book_schema(d)["properties"]["id"].update({"maximum": 0}))
    wrong_doc("sample-schema-mismatch", lambda d: book_schema(d)["properties"]["id"].update({"maximum": 1}))
    wrong_doc("input-schema-mismatch", lambda d: quote_op(d)["requestBody"]["content"]["application/json"]
              ["schema"]["properties"]["copies"].update({"maximum": 4}))
    wrong_doc("manual-description-drift", lambda d: book_op(d).update({"description": "different"}))

    def duplicate_operation_id(doc):
        doc["paths"]["/v1/books/featured"]["get"]["operationId"] = book_op(doc)["operationId"]

    wrong_doc("duplicate-operation-id", duplicate_operation_id)

    def edit_registration(lines, position, field, value):
        row = lines[position].split("\t")
        row[field] = value
        lines[position] = "\t".join(row)

    wrong_lines("missing-registration", lambda lines: lines.pop(0))
    wrong_lines("duplicate-registration", lambda lines: lines.__setitem__(1, lines[0]))
    wrong_lines("unsupported-case-method", lambda lines: edit_registration(lines, 0, 1, "Get"))
    wrong_lines("unsupported-wildcard", lambda lines: edit_registration(lines, 0, 2, "/v1/books/*id"))
    wrong_lines("missing-observation", lambda lines: lines.pop(3))
    wrong_lines("wrong-winner", lambda lines: edit_registration(lines, 3, 2, "/v1/books/:id"))
    wrong_lines("wrong-wire-status", lambda lines: edit_registration(lines, 3, 3, "201"))
    wrong_lines("wrong-success-schema", lambda lines: edit_registration(lines, 3, 4, '{"id":7,"available":"true"}'))
    wrong_lines("missing-terminal-receipt", lambda lines: lines.pop())
    wrong_lines("additional-evidence", lambda lines: lines.insert(-1, lines[3]))
    wrong_lines("duplicate-metadata-key", lambda lines: edit_registration(lines, 0, 3,
                '{"operationId":"wrong",' + lines[0].split("\t")[3][1:]))
    refuse("duplicate-external-key", lambda: parse_json('{"openapi":"3.1.0","openapi":"3.1.0"}'))
    refuse("nonfinite-json-number", lambda: parse_json('{"value":NaN}'))

    for pattern in ("/a/%2F", "/a/{id}", "/a/:id/:id", "/a//b", "/a/..", "/a/"):
        refuse("unsupported-path-" + pattern, lambda value=pattern: project("GET", value))
    refuse("foreign-method", lambda: project("SEARCH", "/a"))
    refuse("ambiguous-template-names", lambda: inventory({("GET", "/a/:id"): {},
                                                          ("POST", "/a/:other"): {}}))
    # A defect copied into both independently authored and co-located
    # descriptions must not be hidden by their mutual agreement. Keep the
    # real native observations, replacing only the matching declared row.
    def same_wrong_path(name, key, edit):
        changed = copy.deepcopy(external)
        method, path, _, _ = project(*key)
        operation = changed["paths"][path][method]
        edit(operation["parameters"][0]["schema"])
        changed_lines = raw.decode("utf-8").splitlines()
        matches = [i for i in range(count) if tuple(changed_lines[i].split("\t")[1:3]) == key]
        require(len(matches) == 1, "missing actual parameter registration for control")
        edit_registration(changed_lines, matches[0], 3, canonical(operation).decode().strip())
        changed_raw = ("\n".join(changed_lines) + "\n").encode()
        refuse(name, lambda: verify(changed_raw, changed))

    same_wrong_path("shared-path-accepts-zero", BOOK, lambda schema: schema.update({"minimum": 0}))
    same_wrong_path("shared-path-accepts-out-of-range", QUOTE, lambda schema: schema.update({"maximum": 1000}))
    same_wrong_path("shared-path-excludes-success", BOOK, lambda schema: schema.update({"maximum": 7}))
    def replace_with_boolean(schema):
        schema.clear()
        schema["type"] = "boolean"
    same_wrong_path("shared-path-not-numeric", QUOTE, replace_with_boolean)
    wrong_lines("wrong-actual-get-numeric-path", lambda rows: edit_registration(rows, count + 1, 4,
                '{"id":7,"available":false}'))
    wrong_lines("wrong-actual-post-numeric-path", lambda rows: edit_registration(rows, count + 8, 4,
                '{"id":8,"copies":2}'))
    require(len(rejected) == 42 and len(set(rejected)) == 42, "incomplete description control roster")
    return rejected


def native_graph(data):
    # Reuse the repository's existing action-artifact reader. This binds
    # the configured application theorem, native verdict/publication,
    # selected compiler and checked logic/hash artifacts, not every root
    # library proof action. Existing complete root gates remain separate.
    shared = runpy.run_path(str(HERE.parent / "check_proof_graph.py"))
    graph_type, parse_command = shared["Graph"], shared["parse"]
    try:
        graph = graph_type(data)
        artifacts = {int(row["id"]): row for row in data["artifacts"]}
        require(len(artifacts) == len(data["artifacts"]), "competing artifact identity")

        def artifact(path, tree=False):
            identifier = graph.only_artifact(path, path)
            flag = artifacts[identifier].get("isTreeArtifact", False)
            require(type(flag) is bool and flag is tree, "wrong selected artifact kind")
            return identifier

        def family(action, paths):
            ids = [artifact(path, tree) for path, tree in paths]
            actual = [int(value) for value in action.get("outputIds", [])]
            require(len(actual) == len(ids) and set(actual) == set(ids)
                    and all(graph.only_producer(identifier, "selected output") is action
                            for identifier in ids), "unexpected, detached or competing output family")
            return ids

        def application_action(role):
            actions = [action for action in graph.actions
                       if graph.owner(action) in APP_TARGETS and action["mnemonic"] == role]
            require(len(actions) == 1, "missing or duplicate actual application producer")
            return actions[0]

        theorem_action = application_action("RattleTheorem")
        verdict_action = application_action("RattleVerdict")
        publish_action = application_action("RattlePublish")
        roots = [graph.paths[int(value)] for value in verdict_action.get("outputIds", [])
                 if PurePosixPath(graph.paths[int(value)]).name == "openapi_fixture.verdict"]
        require(len(roots) == 1, "missing selected native verdict")
        verdict = roots[0]
        parent = PurePosixPath(verdict).parent
        require(len(parent.parts) == 3 and parent.parts[0] == "bazel-out" and parent.parts[-1] == "bin"
                and re.fullmatch(r"[A-Za-z0-9_+.-]+", parent.parts[1])
                and parent.parts[1] not in (".", "..") and str(PurePosixPath(verdict)) == verdict,
                "wrong configured native output")
        theorem = str(parent / "openapi_fixture.theorem")
        published = str(parent / "openapi_fixture")
        # _run_step in the pinned compiler always emits the main file and
        # its separate tree cache, including ordinary pure verdicts. There
        # is no conditional .axioms ledger in this program.
        theorem_id, _ = family(theorem_action, ((theorem, False), (theorem + ".cache", True)))
        verdict_id, _ = family(verdict_action, ((verdict, False), (verdict + ".cache", True)))
        published_id, = family(publish_action, ((published, False),))

        external = parent / "external/rattle+"
        compiler = str(external / "rattle")
        compiler_id = artifact(compiler)
        maker = graph.only_producer(compiler_id, "selected compiler")
        compiler_source = "external/rattle+/build/rattle"
        setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
        compiler_source_id, setup_id = artifact(compiler_source), artifact(setup)
        require(maker["mnemonic"] == "Genrule" and graph.owner(maker).lstrip("@") == "rattle+//:bootstrapped"
                and family(maker, ((compiler, False),)) == [compiler_id]
                and graph.inputs(maker) == {compiler_source_id, setup_id}
                and not graph.producers.get(compiler_source_id) and not graph.producers.get(setup_id)
                and graph.arguments(maker) == ["/bin/bash", "-c",
                    "source " + setup + "; cp " + compiler_source + " " + compiler],
                "wrong selected pinned compiler producer")

        def once(argv, flag):
            require(argv.count(flag) == 1 and argv.index(flag) + 1 < len(argv),
                    "missing or repeated application proof command field")
            return argv[argv.index(flag) + 1]

        forbidden = ("--fallback", "--no-fallback=", "--axiom", "--unproved-module",
                     "--unproved", "--if-io-tests", "--sliced", "--only", "--trial", "--no-callees")
        for step, action, output, logic_name, hash_name in (
                ("theorem", theorem_action, theorem, "checked_logic", "logic"),
                ("verdict", verdict_action, verdict, "checked_linux_logic", "linux_logic")):
            logic = str(external / "bazel" / logic_name)
            hashes = str(external / "bazel" / (hash_name + ".hashes"))
            logic_id, hash_id = artifact(logic, True), artifact(hashes)
            for path, tree, identifier, mnemonic, owner in (
                    (logic, True, logic_id, "RattleLogic", logic_name),
                    (hashes, False, hash_id, "Action", hash_name)):
                producer = graph.only_producer(identifier, path)
                require(producer["mnemonic"] == mnemonic
                        and graph.owner(producer).lstrip("@") == "rattle+//bazel:" + owner
                        and family(producer, ((path, tree),)) == [identifier],
                        "detached selected logic/hash producer")
                if tree:
                    require({compiler_id, hash_id} <= graph.inputs(producer)
                            and once(graph.arguments(producer), "--logic-hashes") == hashes,
                            "detached selected checked logic inputs")

            argv, inputs = graph.arguments(action), graph.inputs(action)
            require(argv[:2] == [compiler, step]
                    and {compiler_id, logic_id, hash_id} <= inputs
                    and argv.count("--no-fallback") == (1 if step == "verdict" else 0)
                    and not any(word == flag or word.startswith(flag + "=")
                                or flag.endswith("=") and word.startswith(flag)
                                for word in argv for flag in forbidden)
                    and once(argv, "--crate-name") == "openapi_fixture"
                    and once(argv, "--output") == output
                    and once(argv, "--checked-logic") == logic
                    and once(argv, "--logic-hashes") == hashes,
                    "weakened or detached selected application proof")
            # The pinned rule's final selectors are positional. Merely
            # finding a path anywhere in argv could accept an unrelated
            # option value or an additional equals-form selector. Reuse
            # the root proof checker's pinned flag/value grammar here.
            _, words = parse_command(SimpleNamespace(output=output, command=step,
                plain={"--untracked"} if step == "theorem" else {"--no-fallback"}), argv)
            if step == "theorem":
                source_id = artifact("fixture.rt")
                require(source_id in inputs and not graph.producers.get(source_id)
                        and words == ["fixture.rt"] and argv[-2:] == ["--untracked", "fixture.rt"]
                        and argv.count("fixture.rt") == 1, "detached actual application source selector")
            else:
                require(theorem_id in inputs and words[-1:] == [theorem]
                        and argv[-1:] == [theorem] and argv.count(theorem) == 1,
                        "detached final same application theorem selector")
        require(graph.arguments(publish_action) == ["/bin/bash", "-c", 'cp "$1" "$2"', "", verdict, published]
                and graph.inputs(publish_action) == {verdict_id}, "detached native publication")
        return {"theorem": theorem, "verdict": verdict, "published": published, "compiler": compiler,
                "theorem_id": theorem_id, "verdict_id": verdict_id, "published_id": published_id,
                "compiler_id": compiler_id}
    except (AssertionError, KeyError, TypeError, IndexError, RecursionError):
        raise ValueError("unusable native graph identities") from None


def graph_controls():
    # Synthetic selected theorem/verdict/cache/publication and pinned-role
    # association controls. The real graph is checked after the hosted build.
    parent = "bazel-out/k8-fastbuild/bin/"
    external = parent + "external/rattle+/"
    theorem, verdict, published = (parent + "openapi_fixture" + suffix
                                   for suffix in (".theorem", ".verdict", ""))
    compiler = external + "rattle"
    compiler_source = "external/rattle+/build/rattle"
    setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
    logic = external + "bazel/checked_logic"
    hashes = external + "bazel/logic.hashes"
    linux = external + "bazel/checked_linux_logic"
    linux_hashes = external + "bazel/linux_logic.hashes"
    positive = {"targets": [], "pathFragments": [], "artifacts": [],
                "depSetOfFiles": [], "actions": []}
    fragments, ids, targets, actions = {}, {}, {}, {}

    def add_artifact(path, tree=False):
        root = 0
        for part in path.split("/"):
            key = root, part
            if key not in fragments:
                identifier = len(fragments) + 1
                row = {"id": identifier, "label": part}
                if root:
                    row["parentId"] = root
                positive["pathFragments"].append(row)
                fragments[key] = identifier
            root = fragments[key]
        identifier = len(ids) + 1
        row = {"id": identifier, "pathFragmentId": root}
        if tree:
            row["isTreeArtifact"] = True
        positive["artifacts"].append(row)
        ids[path] = identifier

    for path in ("fixture.rt", compiler_source, setup, compiler, hashes, linux_hashes, theorem, verdict, published):
        add_artifact(path)
    for path in (logic, linux, theorem + ".cache", verdict + ".cache"):
        add_artifact(path, True)

    def add_action(name, owner, mnemonic, inputs, outputs, args):
        if owner not in targets:
            targets[owner] = len(targets) + 1
            positive["targets"].append({"id": targets[owner], "label": owner})
        dep_id = len(positive["depSetOfFiles"]) + 1
        positive["depSetOfFiles"].append({"id": dep_id, "directArtifactIds": [ids[path] for path in inputs]})
        actions[name] = len(positive["actions"])
        positive["actions"].append({"targetId": targets[owner], "mnemonic": mnemonic,
            "outputIds": [ids[path] for path in outputs], "inputDepSetIds": [dep_id],
            "arguments": list(args)})

    add_action("compiler", "@@rattle+//:bootstrapped", "Genrule", [compiler_source, setup], [compiler],
               ["/bin/bash", "-c", "source " + setup + "; cp " + compiler_source + " " + compiler])
    for name, hash_path, checked in (("logic", hashes, logic), ("linux_logic", linux_hashes, linux)):
        add_action(name + "_hash", "@@rattle+//bazel:" + name, "Action", [], [hash_path], ["hash-maker"])
        add_action(name, "@@rattle+//bazel:" + PurePosixPath(checked).name, "RattleLogic",
                   [compiler, hash_path], [checked], ["/bin/bash", "-c", "logic", "", "--logic-hashes", hash_path])
    add_action("theorem", "//:openapi_fixture", "RattleTheorem", [compiler, logic, hashes, "fixture.rt"],
               [theorem, theorem + ".cache"], [compiler, "theorem", "--crate-name", "openapi_fixture",
                "--output", theorem, "--checked-logic", logic, "--logic-hashes", hashes,
                "--untracked", "fixture.rt"])
    add_action("verdict", "//:openapi_fixture", "RattleVerdict", [compiler, linux, linux_hashes, theorem],
               [verdict, verdict + ".cache"], [compiler, "verdict", "--crate-name", "openapi_fixture",
                "--output", verdict, "--checked-logic", linux, "--logic-hashes", linux_hashes,
                "--no-fallback", theorem])
    add_action("publication", "//:openapi_fixture", "RattlePublish", [verdict], [published],
               ["/bin/bash", "-c", 'cp "$1" "$2"', "", verdict, published])

    def action(g, name):
        return g["actions"][actions[name]]

    def args(g, name):
        return action(g, name)["arguments"]

    def inputs(g, name):
        return g["depSetOfFiles"][action(g, name)["inputDepSetIds"][0] - 1]["directArtifactIds"]

    def set_value(g, name, flag, value):
        words = args(g, name)
        words[words.index(flag) + 1] = value

    def change_kind(g, path, tree):
        g["artifacts"][ids[path] - 1]["isTreeArtifact"] = tree

    def rebound(g, path, name):
        duplicate = copy.deepcopy(g["artifacts"][ids[path] - 1])
        duplicate["id"] = len(g["artifacts"]) + 1
        g["artifacts"].append(duplicate)
        row = inputs(g, name)
        row[row.index(ids[path])] = duplicate["id"]

    expected = {"theorem": theorem, "verdict": verdict, "published": published, "compiler": compiler,
                "theorem_id": ids[theorem], "verdict_id": ids[verdict], "published_id": ids[published],
                "compiler_id": ids[compiler]}
    require(native_graph(positive) == expected, "good native graph fixture failed")
    param = copy.deepcopy(positive)
    words = args(param, "verdict")
    action(param, "verdict")["arguments"] = words[:2] + ["@args"]
    action(param, "verdict")["paramFiles"] = [{"execPath": "args", "arguments": words[2:]}]
    require(native_graph(param) == expected, "good parameter expansion failed")
    rejected = []
    for name, edit in (
        ("fallback", lambda g: args(g, "verdict").__setitem__(-2, "--fallback")),
        ("axiom", lambda g: args(g, "verdict").append("--axiom=foreign")),
        ("unproved", lambda g: args(g, "theorem").append("--unproved")),
        ("missing-checked-logic", lambda g: args(g, "verdict").remove("--checked-logic")),
        ("wrong-program", lambda g: set_value(g, "verdict", "--crate-name", "other")),
        ("duplicate-verdict", lambda g: g["actions"].append(copy.deepcopy(action(g, "verdict")))),
        ("foreign-output", lambda g: action(g, "verdict")["outputIds"].append(ids[published])),
        ("detached-publisher", lambda g: inputs(g, "publication").__setitem__(0, ids[published])),
        ("extra-publication-command", lambda g: args(g, "publication").append("extra")),
        ("unbound-parameter", lambda g: args(g, "verdict").append("@missing")),
        ("missing-verdict-cache", lambda g: action(g, "verdict")["outputIds"].remove(ids[verdict + ".cache"])),
        ("wrong-verdict-cache-kind", lambda g: change_kind(g, verdict + ".cache", False)),
        ("wrong-verdict-primary-kind", lambda g: change_kind(g, verdict, True)),
        ("missing-theorem-cache", lambda g: action(g, "theorem")["outputIds"].remove(ids[theorem + ".cache"])),
        ("wrong-theorem-cache-kind", lambda g: change_kind(g, theorem + ".cache", False)),
        ("unbound-compiler-path", lambda g: args(g, "verdict").__setitem__(0, "other/rattle")),
        ("missing-compiler-input", lambda g: inputs(g, "theorem").remove(ids[compiler])),
        ("wrong-compiler-maker", lambda g: args(g, "compiler").append("extra")),
        ("wrong-checked-logic-path", lambda g: set_value(g, "verdict", "--checked-logic", logic)),
        ("missing-checked-logic-input", lambda g: inputs(g, "verdict").remove(ids[linux])),
        ("wrong-logic-hash-path", lambda g: set_value(g, "theorem", "--logic-hashes", linux_hashes)),
        ("repeated-logic-hash-flag", lambda g: args(g, "verdict").extend(["--logic-hashes", linux_hashes])),
        ("wrong-hash-kind", lambda g: change_kind(g, linux_hashes, True)),
        ("detached-logic-producer", lambda g: inputs(g, "linux_logic").remove(ids[linux_hashes])),
        ("missing-theorem-source", lambda g: inputs(g, "theorem").remove(ids["fixture.rt"])),
        ("missing-theorem-argument", lambda g: args(g, "verdict").remove(theorem)),
        ("missing-theorem-input", lambda g: inputs(g, "verdict").remove(ids[theorem])),
        ("rebound-theorem-input", lambda g: rebound(g, theorem, "verdict")),
        ("rebound-publication-input", lambda g: rebound(g, verdict, "publication")),
        ("wrong-published-artifact-kind", lambda g: change_kind(g, published, True)),
        ("missing-positional-source-selector", lambda g: args(g, "theorem").remove("--untracked")),
        ("source-path-as-option-value", lambda g: args(g, "theorem").insert(-1, "--interface")),
        ("source-selector-not-final", lambda g: args(g, "theorem").extend(["--threads", "1"])),
        ("theorem-path-as-option-value", lambda g: args(g, "verdict").insert(-1, "--bodies")),
        ("theorem-selector-not-final", lambda g: args(g, "verdict").extend(["--threads", "1"])),
        ("extra-equals-logic-selector", lambda g: args(g, "verdict").insert(-1, "--checked-logic=" + linux)),
        ("equals-source-selector", lambda g: args(g, "theorem").__setitem__(-2, "--untracked=fixture.rt")),
    ):
        changed = copy.deepcopy(positive)
        edit(changed)
        try:
            native_graph(changed)
        except ValueError:
            rejected.append(name)
            continue
        raise AssertionError("native graph control unexpectedly accepted: " + name)
    require(len(rejected) == 37 and len(set(rejected)) == 37, "incomplete graph control roster")
    return rejected


def file_sha256(path, limit):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= limit,
            "missing or linked selected proof file")
    digest = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            count += len(chunk)
            require(count <= limit, "oversized selected proof file")
            digest.update(chunk)
    require(0 < count == path.stat().st_size, "selected proof file changed")
    return digest.hexdigest()


def verify_native(graph_path):
    raw = regular(graph_path, MAX_GRAPH)
    graph = json.loads(raw, object_pairs_hook=no_duplicates, parse_float=reject_number, parse_constant=reject_number)
    selected = native_graph(graph)
    source, image = HERE / selected["verdict"], HERE / selected["published"]
    theorem = HERE / selected["theorem"]
    compiler = HERE / selected["compiler"]
    rattle = Path(os.environ["RATTLE_WORKSPACE"]).resolve(strict=True)
    require(file_sha256(rattle / "build/rattle", MAX_COMPILER) ==
            file_sha256(compiler, MAX_COMPILER) == COMPILER_SHA256,
            "actual selected compiler does not match the pinned installed compiler")
    theorem_hash = file_sha256(theorem, MAX_THEOREM)
    alias = HERE / "bazel-bin"
    require(alias.resolve(strict=True) == source.parent.resolve(strict=True) == image.parent.resolve(strict=True)
            and (alias / "openapi_fixture.theorem").samefile(theorem)
            and (alias / "openapi_fixture.verdict").samefile(source)
            and (alias / "openapi_fixture").samefile(image)
            and not source.samefile(image) and not theorem.samefile(source)
            and not theorem.samefile(image) and bool(image.stat().st_mode & 0o111),
            "detached actual native publication or aliases")
    left, right = regular(source, MAX_IMAGE), regular(image, MAX_IMAGE)
    require(len(left) >= 64 and left[:6] == b"\x7fELF\x02\x01" and left[18:20] == b"\x3e\x00"
            and left == right, "actual native publication bytes differ")
    for ledger in (alias / "openapi_fixture.verdict.axioms", source.parent / "openapi_fixture.verdict.axioms"):
        require(not ledger.is_symlink() and (not ledger.exists() or ledger.is_file() and ledger.stat().st_size == 0),
                "unexpected actual native axiom ledger")
    return source, image, {"sha256": hashlib.sha256(left).hexdigest(), "bytes": len(left),
                           "graph_sha256": hashlib.sha256(raw).hexdigest(),
                           "compiler_sha256": COMPILER_SHA256, "application_theorem_sha256": theorem_hash,
                           "selected_artifacts": selected, "separate_theorem_and_verdict_cache_trees": True,
                           "no_fallback": True, "byte_equal": True, "declared_axiom_ledger": False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_subparsers(dest="action", required=True)
    mode.add_parser("fixtures")
    native = mode.add_parser("native")
    native.add_argument("--graph", type=Path, required=True)
    native.add_argument("--out", type=Path, required=True)
    native.add_argument("--head", required=True)
    native.add_argument("--base", default="")
    args = parser.parse_args()
    external_raw = regular(HERE / "openapi.json", MAX_DOCUMENT)
    external = parse_json(external_raw)

    if args.action == "fixtures":
        receipt = synthetic_receipt(external)
        verify(receipt, external)
        cases, graph_cases = controls(receipt, external), graph_controls()
        print(f"Finite description controls: {len(cases)} rejected; native graph controls: {len(graph_cases)} rejected.")
        return

    require(COMMIT.fullmatch(args.head) and (not args.base or COMMIT.fullmatch(args.base)), "bad CI commit identity")
    source, image, native_report = verify_native(args.graph)
    actual = subprocess.run([str(image)], cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            timeout=30, check=False, env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"})
    require(actual.returncode == 0 and not actual.stderr, "compiled evaluation consumer failed")
    require(hashlib.sha256(regular(source, MAX_IMAGE)).hexdigest() == native_report["sha256"]
            and hashlib.sha256(regular(image, MAX_IMAGE)).hexdigest() == native_report["sha256"],
            "compiled evaluation image changed")
    result, report = verify(actual.stdout, external)
    rejected, graph_rejected = controls(actual.stdout, external), graph_controls()
    report.update({"schema": 1, "head": args.head, "base": args.base, "native": native_report,
                   "external_source_sha256": hashlib.sha256(external_raw).hexdigest(),
                   "canonical_description_sha256": hashlib.sha256(result).hexdigest(),
                   "raw_receipt_sha256": hashlib.sha256(actual.stdout).hexdigest(),
                   "description_controls_rejected": rejected, "native_graph_controls_rejected": graph_rejected,
                   "scope": "finite route descriptions and sampled wire responses, not a full OpenAPI validator"})
    # No raw graph, incoming headers, URL values or credentials are retained.
    args.out.mkdir(parents=False, exist_ok=False)
    (args.out / "colocated.json").write_bytes(result)
    (args.out / "route-receipt.tsv").write_bytes(actual.stdout)
    (args.out / "report.json").write_bytes(canonical(report))
    print("Actual compiled consumer: 3 registered operations, 9 matched samples, 2 unmatched samples; descriptions agree.")


if __name__ == "__main__":
    main()
