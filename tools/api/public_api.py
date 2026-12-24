#!/usr/bin/env python3
"""Bounded source declaration inventory for Fang's experimental crate-root API.

No compilation, macro expansion, execution of candidate code, or semantic
compatibility inference. Unsupported declaration forms fail closed.
"""
import argparse
from dataclasses import dataclass, field
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata

BASELINE = "91fe99fe7cb911741f12cbcf7b6196cd09534f54"
SCHEMA = 1
MAX_FILE = 1_048_576
MAX_SOURCE = 8 * MAX_FILE
MAX_FILES = 128
MAX_TOKENS = 500_000
MAX_DEPTH = 128
MAX_TREE = 1_048_576
MAX_MANIFEST = 4 * MAX_FILE
MANIFEST = "tools/api/manifest.json"
CHANGES = "tools/api/changes/"
PIN_FILE = ".github/workflows/rattle-baseline.yml"
PIN_CHECKS = (PIN_FILE, ".github/workflows/exchange.yml", ".github/workflows/release.yml")
BAZEL_FILE = ".bazelversion"
EXPERIMENTAL_TYPES = {"Http2Context", "Http2Config", "Http2Server", "BufferedHttpTransport",
                      "serve_buffered_http1", "serve_buffered_http1_repeated"}
EXPERIMENTAL_METHODS = {("Request", "http2_context"), ("Request", "http2_headers"),
                        ("Response", "add_http2_trailer")}
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
SHA = re.compile(r"[0-9a-f]{40}\Z")
PATH_NAME = re.compile(r"[A-Za-z0-9_./-]+\Z")
NUM = re.compile(r"(?:0[xob][A-Za-z0-9_]+|[0-9][0-9_]*(?:\.[0-9][0-9_]*)?(?:[eE][+-]?[0-9][0-9_]*)?)[A-Za-z0-9_]*")
WORD = re.compile(r"[^\W\d]\w*", re.UNICODE)
RAW_STRING = re.compile(r'(?:br|r)(#*)\"')
LIFETIME = re.compile(r"'[A-Za-z_][A-Za-z0-9_]*")
CHAR = re.compile(r"(?:b)?'(?:\\(?:u\{[0-9a-fA-F_]+\}|x[0-9a-fA-F]{2}|[^u])|[^'\\\n])'")
OPERATORS = ("..=", "::", "->", "=>", ">>=", "<<=", "==", "!=", "<=", ">=", "&&", "||",
             "<<", ">>", "+=", "-=", "*=", "/=", "%=", "&=", "|=", "^=", "..")
PAIR = {"(": ")", "[": "]", "{": "}"}
CLOSE = {v: k for k, v in PAIR.items()}
KNOWN_DERIVES = {"Clone", "Copy", "Debug", "PartialEq", "Eq", "Default", "Hash", "PartialOrd", "Ord"}
QUALIFIERS = {"async", "unsafe", "const"}
CLAUSES = {"requires", "ensures", "panics_only_if", "decreases", "invariant"}


class InventoryError(ValueError):
    pass


def fail(message):
    raise InventoryError(message)


def checked_sha(value):
    if not SHA.fullmatch(value):
        fail("expected exact full lowercase commit SHA")
    return value


def bounded_git(repo, args, limit):
    cmd = ["git", "-C", str(repo), *args]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        data = proc.stdout.read(limit + 1)
        if len(data) > limit:
            proc.kill()
            proc.wait()
            fail("Git object output exceeds bound")
        if proc.wait():
            fail("required exact Git object or tree unavailable")
    return data


class GitReader:
    """Only regular tracked blobs from an exact commit; no working-tree access."""

    def __init__(self, repo, revision):
        self.repo = repo
        self.revision = checked_sha(revision)
        actual = bounded_git(repo, ["rev-parse", revision + "^{commit}"], 100).decode().strip()
        if actual != revision:
            fail("revision is not the exact commit object")
        raw = bounded_git(repo, ["ls-tree", "-r", "-z", revision, "--",
                                  "src", *PIN_CHECKS, BAZEL_FILE, MANIFEST, CHANGES], MAX_TREE)
        self.files = {}
        for record in raw.split(b"\0"):
            if not record:
                continue
            meta, path_b = record.split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split()
            path = path_b.decode("utf-8")
            if not PATH_NAME.fullmatch(path) or ".." in path.split("/") or path.startswith("/"):
                fail("unsupported tracked path in inventory inputs")
            if path in self.files or kind != "blob" or mode not in ("100644", "100755") or not SHA.fullmatch(oid):
                fail("nonregular or duplicate tracked inventory input: " + path)
            self.files[path] = oid
        self.source_bytes = 0

    def sources(self):
        paths = {path for path in self.files if path.startswith("src/")}
        if len(paths) > MAX_FILES or any(not p.endswith(".rt") for p in paths):
            fail("unsupported source path or source count in root crate")
        return paths

    def exists(self, path):
        return path in self.files

    def read(self, path, limit=MAX_FILE):
        if path not in self.files:
            fail("missing tracked input: " + path)
        oid = self.files[path]
        size = int(bounded_git(self.repo, ["cat-file", "-s", oid], 32))
        if size > limit:
            fail("tracked input exceeds byte bound: " + path)
        if path.startswith("src/"):
            self.source_bytes += size
            if self.source_bytes > MAX_SOURCE:
                fail("root source byte bound exceeded")
        blob = bounded_git(self.repo, ["cat-file", "blob", oid], limit)
        if len(blob) != size:
            fail("inconsistent Git blob size")
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError as error:
            raise InventoryError("non-UTF8 tracked input: " + path) from error


def lex(source):
    """Preserve literal and punctuation tokens; discard layout and comments."""
    out, i = [], 0
    while i < len(source):
        c = source[i]
        if c.isspace():
            i += 1
            continue
        if source.startswith("//", i):
            end = source.find("\n", i)
            i = len(source) if end < 0 else end + 1
            continue
        if source.startswith("/*", i):
            depth, i = 1, i + 2
            while depth:
                if i >= len(source):
                    fail("unterminated block comment")
                if source.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                    if depth > MAX_DEPTH:
                        fail("comment nesting exceeds bound")
                elif source.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            continue
        raw = RAW_STRING.match(source, i)
        if raw:
            suffix = '"' + raw.group(1)
            end = source.find(suffix, raw.end())
            if end < 0:
                fail("unterminated raw string")
            end += len(suffix)
        elif c == '"' or source.startswith('b"', i) or source.startswith('c"', i):
            end = i + (1 if c == '"' else 2)
            while end < len(source) and source[end] != '"':
                end += 2 if source[end] == "\\" else 1
            if end >= len(source):
                fail("unterminated string")
            end += 1
        else:
            match = CHAR.match(source, i) or LIFETIME.match(source, i) or NUM.match(source, i) or WORD.match(source, i)
            if match:
                end = match.end()
            else:
                op = next((p for p in OPERATORS if source.startswith(p, i)), c)
                end = i + len(op)
        out.append(source[i:end])
        if len(out) > MAX_TOKENS:
            fail("token bound exceeded")
        i = end
    return out


class Tokens:
    def __init__(self, values):
        self.values = values
        self.close = {}
        stack = []
        for i, token in enumerate(values):
            if token in PAIR:
                stack.append((token, i))
                if len(stack) > MAX_DEPTH:
                    fail("delimiter depth exceeds bound")
            elif token in CLOSE:
                if not stack or stack[-1][0] != CLOSE[token]:
                    fail("unbalanced source delimiters")
                _, start = stack.pop()
                self.close[start] = i
        if stack:
            fail("unterminated source delimiter")

    def get(self, i):
        return self.values[i] if 0 <= i < len(self.values) else None

    def group(self, i):
        if i not in self.close:
            fail("expected balanced delimiter group")
        return self.values[i + 1:self.close[i]], self.close[i] + 1

    def span(self, start, end):
        return self.values[start:end]


def split_top(values, separator=","):
    """Top-level list split, including generic arguments; opaque groups remain."""
    t = Tokens(values)
    depth, start, i = 0, 0, 0
    parts = []
    while i < len(values):
        token = values[i]
        if token in PAIR:
            i = t.close[i] + 1
            continue
        if token == "<":
            depth += 1
            if depth > MAX_DEPTH:
                fail("generic nesting exceeds bound")
        elif token in (">", ">>"):
            depth -= 1 if token == ">" else 2
            if depth < 0:
                fail("unbalanced generic delimiters")
        elif token == separator and not depth:
            if i == start:
                fail("empty declaration list member")
            parts.append(values[start:i])
            start = i + 1
        i += 1
    if depth:
        fail("unbalanced generic delimiters")
    if start < len(values):
        parts.append(values[start:])
    return parts


def angle_end(values, start, parsed=None):
    if start >= len(values) or values[start] != "<":
        return start
    t = parsed if parsed is not None else Tokens(values)
    depth, i = 0, start
    while i < len(values):
        token = values[i]
        if token in PAIR:
            i = t.close[i] + 1
            continue
        if token == "<":
            depth += 1
            if depth > MAX_DEPTH:
                fail("generic nesting exceeds bound")
        elif token in (">", ">>"):
            depth -= 1 if token == ">" else 2
            if depth <= 0:
                if depth < 0:
                    fail("unbalanced generic declaration")
                return i + 1
        i += 1
    fail("unterminated generic declaration")


def normal(values):
    # Token spelling is retained. Normalize nested generic closers where they
    # appear in type contexts; do not rewrite shift operators in expressions.
    return " ".join(values)


def canonical_type_tokens(values):
    result, depths = [], [0]
    for token in values:
        if token in PAIR:
            depths.append(0)
        elif token in CLOSE:
            if len(depths) > 1:
                depths.pop()
        elif token == "<":
            depths[-1] += 1
        elif token == ">>" and depths[-1] >= 2:
            result.extend((">", ">"))
            depths[-1] -= 2
            continue
        elif token == ">" and depths[-1]:
            depths[-1] -= 1
        result.append(token)
    return result


def normalized(values):
    return normal(canonical_type_tokens(values))


def generic_names(values):
    """Known explicit type/const generic binders, not lifetime or value names."""
    tokens = canonical_type_tokens(values)
    result = set()
    for i, token in enumerate(tokens):
        if token == "impl":
            start = i + 1
        elif token in ("fn", "struct", "enum", "trait", "type") and i + 1 < len(tokens) and IDENT.fullmatch(tokens[i + 1]):
            start = i + 2
        else:
            continue
        if start >= len(tokens) or tokens[start] != "<":
            continue
        end = angle_end(tokens, start)
        for part in split_top(tokens[start + 1:end - 1]):
            name = part[1] if part[0] == "const" and len(part) > 1 else part[0]
            if IDENT.fullmatch(name):
                result.add(name)
            elif not LIFETIME.fullmatch(name):
                fail("unsupported generic binder form")
    return result


def label_indices(values, variant=False):
    """Locate only actual parameter/variant-field labels, never where bounds."""
    result = set()
    t = Tokens(values)

    def labels(start, end):
        offset = start
        for part in split_top(values[start:end]):
            p = Tokens(part)
            j, depth = 0, 0
            while j < len(part):
                token = part[j]
                if token in PAIR:
                    j = p.close[j] + 1
                    continue
                if token == "<":
                    depth += 1
                elif token in (">", ">>"):
                    depth -= 1 if token == ">" else 2
                elif token == ":" and not depth:
                    label = part[j - 1] if j else ""
                    # Current public signatures use named parameters or
                    # explicit self receivers; unsupported destructuring is
                    # not silently interpreted as a type name.
                    if not IDENT.fullmatch(label):
                        fail("unsupported parameter or variant-field label")
                    prefix = part[:j - 1]
                    if any(token not in ("mut", "ref", "&") and not LIFETIME.fullmatch(token)
                           for token in prefix):
                        fail("unsupported parameter pattern in declaration inventory")
                    result.add(offset + j - 1)
                    break
                j += 1
            offset += len(part) + 1

    for i, token in enumerate(values):
        if token != "fn":
            continue
        start = i + 1
        if start < len(values) and IDENT.fullmatch(values[start]):
            start = angle_end(values, start + 1)
        if t.get(start) == "(":
            labels(start + 1, t.close[start])
    # Clause names are labels, not references to same-named local types.
    _, first = visibility(t, 0)
    kind, kw, _ = header_kind(t, first)
    if kind == "fn" and t.get(kw + 1) and IDENT.fullmatch(t.get(kw + 1)):
        function_boundary(t, kw + 1, header_only=True, labels=result)
    if variant:
        _, start = attrs(t, 0)
        if t.get(start + 1) == "{":
            labels(start + 2, t.close[start + 1])
    return result


def attrs(t, i, proof_helper=False, module_dialects=None, reject_inner=False):
    result = []
    while t.get(i) == "#":
        i += 1
        inner = t.get(i) == "!"
        if inner:
            i += 1
        if t.get(i) != "[":
            fail("unsupported attribute syntax")
        value, i = t.group(i)
        if not value:
            fail("empty attribute")
        name = value[0]
        if inner:
            if value not in (["dialect", "(", "Rust", ")"], ["dialect", "(", "Rattle", ")"]):
                fail("unsupported crate/module inner attribute: " + normal(value))
            if module_dialects is not None:
                module_dialects.append(value[2])
            elif proof_helper or reject_inner:
                fail("inner dialect attribute in proof-helper associated item or field")
            continue
        if value == ["cfg", "(", "test", ")"] or value == ["test"]:
            result.append("test-only")
        elif name == "derive":
            if len(value) < 4 or value[1] != "(" or value[-1] != ")":
                fail("unsupported derive attribute")
            derives = split_top(value[2:-1])
            # Drop is a Rattle derive outside the ordinary API subset.
            # Only the exact private ghost-import helper envelope admits it.
            if not (proof_helper and value == ["derive", "(", "Drop", ")"]):
                if any(len(part) != 1 or part[0] not in KNOWN_DERIVES for part in derives):
                    fail("unsupported derive macro")
            result.append(normal(value))
        elif value in (["total"], ["never_panics"]):
            result.append(normal(value))
        elif proof_helper and value in (["partial"], ["unconfined"]):
            # Recognize the spelling, not a proof or a waiver of lint review.
            result.append(normal(value))
        else:
            fail("unsupported declaration attribute: " + normal(value))
    return result, i


def visibility(t, i):
    if t.get(i) != "pub":
        return "private", i
    i += 1
    if t.get(i) == "(":
        value, i = t.group(i)
        if value not in (["crate"], ["super"], ["self"]):
            fail("unsupported restricted visibility")
        return "restricted", i
    return "public", i


def ident(value):
    if value is None or not IDENT.fullmatch(value):
        fail("expected ASCII declaration identifier")
    return value


def path_prefix(values, start=0):
    if start >= len(values) or not IDENT.fullmatch(values[start]):
        fail("unsupported declaration path")
    path, i = [values[start]], start + 1
    while i + 1 < len(values) and values[i] == "::" and IDENT.fullmatch(values[i + 1]):
        path.append(values[i + 1])
        i += 2
    return tuple(path), i


def use_paths(values):
    """Explicit named Rust-style use trees, including self and as aliases."""
    def parse_relative(part, prefix, depth):
        if depth > MAX_DEPTH:
            fail("use tree depth exceeds bound")
        child = Tokens(part)
        if child.get(0) == "{":
            inner, end = child.group(0)
            if end != len(part):
                fail("invalid nested use group")
            return [entry for piece in split_top(inner) for entry in parse_relative(piece, prefix, depth + 1)]
        path, i = path_prefix(part)
        path = prefix + path
        if child.get(i) == "::" and child.get(i + 1) == "{":
            inner, end = child.group(i + 1)
            if end != len(part):
                fail("invalid nested use suffix")
            return [entry for piece in split_top(inner) for entry in parse_relative(piece, path, depth + 1)]
        alias = path[-1]
        if path[-1] == "self" and prefix:
            path = path[:-1]
            alias = path[-1]
        if child.get(i) == "as":
            alias = ident(child.get(i + 1))
            i += 2
        if i != len(part) or alias == "_" or path[-1] in ("crate", "super", "self"):
            fail("unsupported wildcard/anonymous or malformed use")
        return [(alias, path)]

    return parse_relative(values, (), 0)


@dataclass
class Member:
    kind: str
    name: str
    tokens: list
    attrs: list = field(default_factory=list)
    details: dict = field(default_factory=dict)


@dataclass
class Item:
    module: tuple
    name: str
    kind: str
    visibility: str
    tokens: list
    attrs: list = field(default_factory=list)
    members: list = field(default_factory=list)
    details: dict = field(default_factory=dict)

    @property
    def origin(self):
        return self.module + (self.name,)


@dataclass
class Impl:
    module: tuple
    tokens: list
    attrs: list
    target: tuple
    trait: tuple | None
    members: list


@dataclass
class Module:
    path: tuple
    visibility: str
    imports: dict = field(default_factory=dict)  # alias -> (path, visibility)
    items: dict = field(default_factory=dict)
    children: dict = field(default_factory=dict)
    proof_helper: bool = False


def function_boundary(t, name_index, *, header_only=False, labels=None):
    """Walk the function tail only; contract blocks belong to the declaration."""
    params = angle_end(t.values, name_index + 1, t)
    if t.get(params) != "(":
        fail("function declaration has no parameter list")
    i = t.close[params] + 1
    if t.get(i) not in CLAUSES | {"->", "where", "{", ";", None}:
        fail("unsupported function signature tail")
    saw_contract = False
    while i < len(t.values):
        token = t.get(i)
        if token in CLAUSES:
            # Result types and where bounds may contain identifiers. Only a
            # top-level clause following a complete signature starts a contract.
            if t.get(i - 1) in ("->", "::", "where", ":", "+", "="):
                fail("ambiguous clause in function signature")
            opening = i + 1
            if token in ("requires", "ensures") and t.get(opening) != "{":
                ident(t.get(opening))
                if labels is not None:
                    labels.add(opening)
                opening += 1
            if t.get(opening) != "{" or t.close[opening] == opening + 1:
                fail("unsupported or empty function contract")
            i = t.close[opening] + 1
            saw_contract = True
            continue
        if token == "{":
            return i, t.close[i] + 1, True
        if token == ";":
            return i, i + 1, False
        if saw_contract:
            fail("expected another contract or function body")
        if token in ("(", "["):
            i = t.close[i] + 1
        elif token == "<":
            i = angle_end(t.values, i, t)
        else:
            i += 1
    if header_only:
        return i, i, False
    fail("unterminated function declaration")


def item_end(t, i, kind):
    """Find declaration boundary, not a body's internal syntax."""
    if kind == "fn":
        return function_boundary(t, i)
    while i < len(t.values):
        token = t.get(i)
        if token in ("(", "["):
            i = t.close[i] + 1
            continue
        if token == "{":
            if kind in ("const", "static", "type", "use"):
                i = t.close[i] + 1
                continue
            return i, t.close[i] + 1, True
        if token == ";":
            return i, i + 1, False
        i += 1
    fail("unterminated " + kind + " declaration")


def header_kind(t, i):
    start = i
    while t.get(i) in QUALIFIERS and t.get(i) != "const":
        i += 1
    if t.get(i) == "const" and (t.get(i + 1) in ("fn", "unsafe", "async")):
        i += 1
        while t.get(i) in ("unsafe", "async"):
            i += 1
    return t.get(i), i, start


def validate_function(t, name_index, boundary):
    start = angle_end(t.values, name_index + 1)
    if t.get(start) != "(" or t.close[start] >= boundary:
        fail("function declaration has no parameter list")
    if boundary > start and t.get(boundary - 1) in ("->", "where", ":", "+", "="):
        fail("incomplete function signature")


def field_members(values, tuple_fields=False, enum_fields=False, proof_helper=False, reject_inner=False):
    fields, private = [], False
    ghosts = set()
    for index, part in enumerate(split_top(values)):
        t = Tokens(part)
        decorations, i = attrs(t, 0, reject_inner=proof_helper or reject_inner)
        vis, i = visibility(t, i)
        if t.get(i) == "ghost":
            if (not proof_helper or tuple_fields or enum_fields or decorations or vis != "private"
                    or t.get(i + 2) != ":" or t.get(i + 3) != "{"):
                fail("unsupported ghost field")
            name = ident(t.get(i + 1))
            body, after = t.group(i + 3)
            if not body or after != len(part) or name in ghosts:
                fail("malformed or duplicate ghost field")
            ghosts.add(name)
            # Pinned compiler parses this as GhostField, not a stored field.
            # The enclosing helper is rejected if it becomes API-reachable.
            continue
        if "test-only" in decorations:
            fail("conditional member changes need explicit inventory support")
        if enum_fields and vis != "private":
            fail("unexpected enum-variant field visibility")
        if tuple_fields:
            if i >= len(part):
                fail("missing tuple field type")
            name = str(index)
        else:
            name = ident(t.get(i))
            if t.get(i + 1) != ":" or i + 2 >= len(part):
                fail("malformed named field")
        if vis == "public" or enum_fields:
            fields.append(Member("field", name, part, decorations, {"index": index} if tuple_fields else {}))
        else:
            private = True
    return fields, private


def variants(values, reject_inner=False):
    result = []
    for index, part in enumerate(split_top(values)):
        t = Tokens(part)
        decorations, i = attrs(t, 0, reject_inner=reject_inner)
        if "test-only" in decorations:
            fail("conditional enum variant unsupported")
        name = ident(t.get(i))
        i += 1
        shape = "unit"
        if t.get(i) in ("(", "{"):
            shape = "tuple" if t.get(i) == "(" else "named"
            inner, i = t.group(i)
            field_members(inner, shape == "tuple", True, reject_inner=reject_inner)
        if i < len(part):
            if t.get(i) != "=" or i + 1 == len(part):
                fail("malformed enum variant")
        result.append(Member("variant", name, part, decorations, {"index": index, "shape": shape}))
    return result


def associated(values, trait=False, trait_impl=False, proof_helper=False, reject_inner=False):
    t = Tokens(values)
    items, i = [], 0
    while i < len(values):
        decorations, i = attrs(t, i, proof_helper, reject_inner=reject_inner)
        vis, i = visibility(t, i)
        kind, kw, start = header_kind(t, i)
        if kind not in ("fn", "const", "type"):
            fail("unsupported associated declaration: " + str(kind))
        if (normal(["derive", "(", "Drop", ")"]) in decorations
                or kind != "fn" and any(attr in decorations for attr in ("partial", "unconfined"))):
            fail("unsupported proof-helper associated attribute")
        name = ident(t.get(kw + 1))
        boundary, end, body = item_end(t, kw + 1 if kind == "fn" else kw + 2, kind)
        if kind == "fn":
            validate_function(t, kw + 1, boundary)
        if kind == "fn" and not body and not trait:
            fail("inherent/trait implementation function missing body")
        if kind != "fn" and body:
            fail("unsupported associated declaration body")
        if "test-only" not in decorations and (vis == "public" or trait or trait_impl):
            tokens = t.span(start, boundary)
            if vis == "public":
                tokens = ["pub"] + tokens
            items.append(Member("method" if kind == "fn" else "associated_" + kind, name,
                                tokens, decorations, {"provided": body} if trait and kind == "fn" else {}))
        i = end
    return items


def impl_parts(header):
    # Current explicit impl headers use named target/trait paths and optional
    # generic arguments/where bounds, not qualified-type or tuple targets.
    i = 1
    i = angle_end(header, i)
    start = i
    depth, where, for_index = 0, len(header), None
    t = Tokens(header)
    while i < len(header):
        token = header[i]
        if token in PAIR:
            i = t.close[i] + 1
            continue
        if token == "<":
            depth += 1
        elif token in (">", ">>"):
            depth -= 1 if token == ">" else 2
        elif not depth and token == "where":
            where = i
            break
        elif not depth and token == "for":
            if for_index is not None:
                fail("unsupported impl header")
            for_index = i
        i += 1
    def named(values):
        path, end = path_prefix(values)
        end = angle_end(values, end)
        if end != len(values):
            fail("unsupported explicit impl target or trait form")
        return path
    if for_index is None:
        return named(header[start:where]), None
    return named(header[for_index + 1:where]), named(header[start:for_index])


def ghost_import_end(t, kw):
    """Recognize only ghost { from Rattle.or.Prim.Path use A, B };.

    The proof term language is not evaluated and other ghost declarations
    remain unsupported. The caller restricts this envelope to an explicitly
    Rattle-dialect, nonpublic module and rejects API reachability later.
    """
    if t.get(kw + 1) != "{":
        fail("unsupported ghost declaration")
    values, after = t.group(kw + 1)
    if t.get(after) != ";" or len(values) < 6 or values[:1] != ["from"]:
        fail("malformed proof-only ghost import")
    if values.count("use") != 1:
        fail("unsupported ghost import")
    separator = values.index("use")
    path, imports = values[1:separator], values[separator + 1:]
    if (len(path) < 3 or len(path) % 2 == 0 or path[0] not in ("Rattle", "Prim")
            or any(token != "." for token in path[1::2])
            or not all(IDENT.fullmatch(token) for token in path[::2])):
        fail("unsupported ghost import path")
    if (not imports or len(imports) % 2 == 0
            or any(token != "," for token in imports[1::2])
            or not all(IDENT.fullmatch(token) and token not in
                       ("from", "use", "as", "pub", "ghost", "fn", "mod", "impl",
                        "struct", "enum", "trait", "const", "static", "type")
                       for token in imports[::2])
            or len(set(imports[::2])) != len(imports[::2])):
        fail("unsupported ghost import names")
    return after + 1


class Inventory:
    def __init__(self, reader):
        self.reader = reader
        self.sources = reader.sources()
        self.seen_files = set()
        self.modules = {}
        self.impls = []
        self.token_count = 0
        self.read_module((), "src/lib.rt", "public")
        if self.seen_files != self.sources:
            fail("undeclared or unsupported source files: " + ", ".join(sorted(self.sources - self.seen_files)))

    def read_module(self, path, file, vis, test=False):
        if file in self.seen_files or file not in self.sources or len(path) > MAX_DEPTH:
            fail("missing, duplicate or excessive module path: " + file)
        self.seen_files.add(file)
        if test:
            # Explicit cfg(test) files are not on the production API surface.
            return
        values = lex(self.reader.read(file))
        self.token_count += len(values)
        if self.token_count > MAX_TOKENS:
            fail("combined root source token bound exceeded")
        self.parse_module(path, values, vis)

    def parse_module(self, path, values, vis):
        if path in self.modules or len(path) > MAX_DEPTH:
            fail("duplicate or excessive module declaration")
        module = Module(path, vis)
        self.modules[path] = module
        t = Tokens(values)
        explicit_rattle = values[:8] == ["#", "!", "[", "dialect", "(", "Rattle", ")", "]"]
        module_dialects = []
        i = 0
        while i < len(values):
            decorations, i = attrs(t, i, module.proof_helper, module_dialects=module_dialects)
            if module.proof_helper and module_dialects != ["Rattle"]:
                fail("duplicate or conflicting dialect in proof-only helper")
            vis, i = visibility(t, i)
            kind, kw, start = header_kind(t, i)
            if kind == "ghost":
                if (not path or module.visibility == "public" or not explicit_rattle
                        or decorations or vis != "private" or kw != start):
                    fail("unsupported ghost declaration outside a private explicit Rattle helper")
                if module_dialects != ["Rattle"]:
                    fail("duplicate or conflicting dialect in proof-only helper")
                i = ghost_import_end(t, kw)
                module.proof_helper = True
                continue
            if kind not in ("use", "mod", "fn", "struct", "enum", "trait", "impl", "type", "const", "static"):
                fail("unsupported root/module declaration: " + str(kind) + " in " + "::".join(path))
            if ((normal(["derive", "(", "Drop", ")"]) in decorations and kind not in ("struct", "enum"))
                    or (kind != "fn" and any(attr in decorations for attr in ("partial", "unconfined")))):
                fail("unsupported proof-helper declaration attribute")
            test = "test-only" in decorations
            boundary, end, body = item_end(t, kw + 1, kind)
            if kind == "mod":
                name = ident(t.get(kw + 1))
                if boundary != kw + 2 or name in module.children:
                    fail("unsupported module declaration")
                child = path + (name,)
                if not test:
                    module.children[name] = vis
                if body:
                    if not test:
                        self.parse_module(child, values[boundary + 1:end - 1], vis)
                else:
                    self.read_module(child, "src/" + "/".join(child) + ".rt", vis, test=test)
            elif kind == "use":
                if body:
                    fail("malformed use declaration")
                if not test:
                    for alias, target in use_paths(t.span(kw + 1, boundary)):
                        if alias in module.imports:
                            fail("duplicate explicit import: " + alias)
                        module.imports[alias] = (target, vis)
            elif kind == "impl":
                if not body or vis != "private":
                    fail("unsupported impl declaration")
                if not test:
                    header = t.span(start, boundary)
                    target, trait = impl_parts(header)
                    members = associated(values[boundary + 1:end - 1], trait_impl=trait is not None,
                                         proof_helper=module.proof_helper)
                    self.impls.append(Impl(path, header, decorations, target, trait, members))
            else:
                name_index = kw + 1
                if kind == "static" and t.get(name_index) == "mut":
                    name_index += 1
                name = ident(t.get(name_index))
                if kind == "fn":
                    validate_function(t, name_index, boundary)
                if kind in ("struct", "enum", "trait", "type") and angle_end(values, name_index + 1) > boundary:
                    fail("malformed generic declaration header")
                if kind in ("type", "const", "static"):
                    header_tokens = t.span(name_index + 1, boundary)
                    if "=" not in header_tokens or (kind != "type" and ":" not in header_tokens) or header_tokens[-1] == "=":
                        fail("malformed type or constant declaration")
                if not test:
                    if name in module.items:
                        fail("duplicate item declaration: " + name)
                    header = t.span(start, boundary)
                    members, details = [], {}
                    if kind == "struct":
                        if body:
                            members, private = field_members(values[boundary + 1:end - 1],
                                                             proof_helper=module.proof_helper)
                            details = {"shape": "named", "has_private_fields": private}
                        else:
                            generic_end = angle_end(values, name_index + 1)
                            if t.get(generic_end) == "(":
                                inner, after = t.group(generic_end)
                                members, private = field_members(inner, True, reject_inner=module.proof_helper)
                                details = {"shape": "tuple", "has_private_fields": private}
                                header = t.span(start, generic_end) + t.span(after, boundary)
                            else:
                                details = {"shape": "unit", "has_private_fields": False}
                    elif kind == "enum":
                        if not body:
                            fail("enum has no variants body")
                        members = variants(values[boundary + 1:end - 1], reject_inner=module.proof_helper)
                    elif kind == "trait":
                        if not body:
                            fail("trait has no declaration body")
                        members = associated(values[boundary + 1:end - 1], trait=True,
                                             reject_inner=module.proof_helper)
                    elif kind == "fn" and not body:
                        fail("free function missing body")
                    elif kind in ("type", "const", "static") and body:
                        fail("unsupported declaration body")
                    module.items[name] = Item(path, name, kind, vis,
                                              (["pub"] if vis == "public" else []) + header,
                                              decorations, members, details)
            i = end
        names = list(module.imports) + list(module.items) + list(module.children)
        if len(names) != len(set(names)):
            fail("ambiguous module declaration/import name")

    def resolve(self, module, path, seen=()):
        """Resolve named crate paths/import aliases; external/prelude remain distinct."""
        if not path:
            fail("empty reference path")
        if len(seen) > MAX_DEPTH:
            fail("import resolution depth exceeds bound")
        first, rest = path[0], path[1:]
        if first == "crate":
            return self.absolute((), rest, seen)
        if first == "self":
            return self.absolute(module, rest, seen)
        if first == "super":
            if not module:
                fail("super outside child module")
            return self.resolve(module[:-1], rest, seen)
        mod = self.modules[module]
        if first in mod.imports:
            key = module + (first,)
            if key in seen:
                fail("cyclic named import")
            kind, target, suffix = self.resolve(module, mod.imports[first][0], seen + (key,))
            if kind == "module":
                return self.absolute(target, rest, seen + (key,))
            return kind, target, suffix + rest
        if first in mod.items:
            return "item", module + (first,), rest
        if first in mod.children:
            return self.absolute(module + (first,), rest, seen)
        if first in ("std", "core", "alloc"):
            return "external", path, ()
        return "unresolved", path, ()

    def absolute(self, module, path, seen):
        if module not in self.modules:
            fail("unresolved declared module")
        if not path:
            return "module", module, ()
        result = self.resolve(module, path, seen)
        if result[0] in ("unresolved", "external"):
            fail("unresolved crate-qualified reference: " + "::".join(path))
        return result

    def item(self, origin):
        return self.modules[origin[:-1]].items[origin[-1]]

    def bindings(self, module, tokens, inherited=(), member_name=None, variant=False):
        bindings, references, i = {}, set(), 0
        generics = set(inherited) | generic_names(tokens)
        labels = label_indices(tokens, variant)
        skipped_member = False
        while i < len(tokens):
            tok = tokens[i]
            if not IDENT.fullmatch(tok):
                i += 1
                continue
            path, end = path_prefix(tokens, i)
            previous = tokens[i - 1] if i else None
            # Declaration names, labels/parameters/field names, local
            # generic binders and method selectors are not type references.
            if (previous in ("fn", "struct", "enum", "trait", "type", "const", "static", "mod", ".")
                    or i in labels or path[0] in generics):
                i = end
                continue
            if member_name is not None and not skipped_member and path == (member_name,):
                skipped_member = True
                i = end
                continue
            if path[0] in ("crate", "self", "super") and len(path) == 1:
                i = end
                continue
            kind, target, suffix = self.resolve(module, path)
            if kind in ("item", "module", "external"):
                label = "::".join(path)
                resolved = ("crate::" if kind != "external" else "") + "::".join(target + suffix)
                bindings[label] = resolved
                if kind == "item" and self.item(target).kind in ("struct", "enum", "trait", "type", "const", "static"):
                    references.add(target)
            i = end
        return bindings, references

    def exported(self):
        exposures = {}

        def expose(path, value):
            if path in exposures or len(exposures) >= 5000:
                fail("duplicate or excessive public export paths")
            exposures[path] = value

        def add(module, prefix, seen):
            if module in seen or len(seen) > MAX_DEPTH:
                fail("cyclic public module export")
            current = self.modules[module]
            for name, item in current.items.items():
                if item.visibility == "public":
                    expose(prefix + (name,), ("item", item.origin, None))
            for name, vis in current.children.items():
                if vis == "public":
                    child = module + (name,)
                    expose(prefix + (name,), ("module", child, None))
                    add(child, prefix + (name,), seen + (module,))
            for alias, (target, vis) in current.imports.items():
                if vis != "public":
                    continue
                kind, origin, suffix = self.resolve(module, target)
                if kind not in ("item", "module") or suffix:
                    fail("unsupported external, unresolved or associated public reexport")
                if kind == "item" and self.item(origin).visibility != "public":
                    fail("public reexport of nonpublic declaration")
                expose(prefix + (alias,), (kind, origin, "::".join(target)))
                if kind == "module":
                    add(origin, prefix + (alias,), seen + (module,))

        add((), ("fang",), ())
        return exposures


    def manifest_entries(self):
        exposures = self.exported()
        exported_origins = {origin for kind, origin, _ in exposures.values() if kind == "item"}
        entries, pending, expanded = {}, [], set()

        def classification(path, origin):
            if path == "fang::testing" or path.startswith("fang::testing::") or origin[0] == "testing":
                return "experimental_testing"
            parts = path.split("::")
            if path.startswith("fang::") and origin[-1] in EXPERIMENTAL_TYPES:
                return "experimental_transport"
            if path.startswith("fang::") and len(parts) >= 3 and (origin[-1], parts[-1]) in EXPERIMENTAL_METHODS:
                return "experimental_transport"
            if path.startswith("reachable::"):
                return "reachable_declaration"
            if path.startswith("trait_impl::"):
                return "reachable_trait_implementation"
            return "experimental_pre_1_core"

        def add(key, kind, path, tokens, decorations, module, origin, details=None, reexport=None, inherited=(), member_name=None):
            # Ghost aliases/invariants are not modeled as runtime fields or
            # lexical Rust imports. Fail closed if the helper or a descendant
            # reaches the public source declaration inventory, even indirectly.
            if any(self.modules[module[:depth]].proof_helper for depth in range(len(module) + 1)) or (
                    kind == "module" and self.modules[origin].proof_helper):
                fail("proof-only helper declaration became API-reachable: " + "::".join(origin))
            details = details or {}
            bindings, references = self.bindings(module, tokens, inherited, member_name, kind == "variant")
            for reference in references:
                if reference not in exported_origins:
                    if len(pending) >= MAX_TOKENS:
                        fail("reachable declaration worklist bound exceeded")
                    pending.append(reference)
            declaration = normal(tokens) if kind in ("const", "static", "associated_const") else normalized(tokens)
            row = {"path": path, "kind": kind, "scope": classification(path, origin),
                   "declaration": declaration, "attributes": decorations,
                   "origin": "crate::" + "::".join(origin), "bindings": bindings, "details": details}
            if reexport is not None:
                row["reexport"] = reexport
            if key in entries and entries[key] != row:
                fail("ambiguous public inventory key: " + key)
            if key not in entries and len(entries) >= 5000:
                fail("public inventory entry bound exceeded")
            entries[key] = row

        impls = []
        for impl in self.impls:
            target = self.resolve(impl.module, impl.target)
            trait = self.resolve(impl.module, impl.trait) if impl.trait is not None else None
            if target[0] == "unresolved" and impl.trait is None:
                fail("unresolved inherent impl target")
            if target[2] or (trait is not None and trait[2]):
                fail("unsupported associated explicit impl target/trait")
            impls.append((impl, target, trait))

        def add_impl(impl, target, trait, prefix, origin, include_inherent=True):
            header = normalized(impl.tokens)
            if trait is None:
                if not include_inherent:
                    return
                for member in impl.members:
                    details = dict(member.details, impl_header=header, impl_attributes=impl.attrs)
                    # Inherent overloads are not silently conflated; the same
                    # member name on disjoint impl bounds has a distinct key.
                    key = prefix + "::" + member.name + "|" + member.kind + "|" + header
                    add(key, member.kind, prefix + "::" + member.name,
                        impl.tokens + [";"] + member.tokens, member.attrs, impl.module, origin, details)
            else:
                key = prefix + "|trait_impl|" + header
                add(key, "trait_impl", prefix, impl.tokens, impl.attrs, impl.module, origin)
                for member in impl.members:
                    add(key + "::" + member.name + "|" + member.kind, "trait_" + member.kind,
                        prefix + "::" + member.name, impl.tokens + [";"] + member.tokens,
                        member.attrs, impl.module, origin, dict(member.details, impl_header=header))

        def expand_item(prefix, origin, reexport=None):
            item = self.item(origin)
            add(prefix + "|" + item.kind, item.kind, prefix, item.tokens, item.attrs,
                item.module, origin, item.details, reexport)
            for member in item.members:
                member_path = prefix + ("." if member.kind == "field" else "::") + member.name
                add(member_path + "|" + member.kind, member.kind, member_path, member.tokens,
                    member.attrs, item.module, origin, member.details,
                    inherited=generic_names(item.tokens), member_name=member.name if member.kind in ("variant", "field") else None)
            for impl, target, trait in impls:
                if target[0] == "item" and target[1] == origin:
                    add_impl(impl, target, trait, prefix, origin)
                elif item.kind == "trait" and trait is not None and trait[0] == "item" and trait[1] == origin:
                    target_name = "::".join(target[1])
                    trait_prefix = "trait_impl::" + prefix + " for " + target_name
                    add_impl(impl, target, trait, trait_prefix, origin, False)
            expanded.add(origin)

        for path, (kind, origin, reexport) in sorted(exposures.items()):
            prefix = "::".join(path)
            if kind == "module":
                add(prefix + "|module", "module", prefix, ["pub", "mod", path[-1]], [],
                    origin[:-1], origin, reexport=reexport)
            else:
                expand_item(prefix, origin, reexport)
        while pending:
            origin = pending.pop()
            if origin not in expanded:
                expand_item("reachable::crate::" + "::".join(origin), origin)
        return dict(sorted(entries.items()))


def pin(reader):
    revisions, setup_actions = set(), set()
    for path in PIN_CHECKS:
        source = reader.read(path)
        values = re.findall(r"(?m)^[ \t]*commit:[ \t]*([0-9a-f]{40})[ \t]*(?:#.*)?$", source)
        actions = re.findall(r"(?m)^[ \t-]*uses:[ \t]*CS21B043/setup-rattle@([0-9a-f]{40})[ \t]*(?:#.*)?$", source)
        if not values or len(values) != len(actions):
            fail("unrecognized pinned toolchain declaration: " + path)
        revisions.update(values)
        setup_actions.update(actions)
    bazel = reader.read(BAZEL_FILE).strip()
    if len(revisions) != 1 or len(setup_actions) != 1 or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", bazel):
        fail("unrecognized or inconsistent pinned toolchain declarations")
    return {"rattle": revisions.pop(), "setup_action": setup_actions.pop(), "bazel": bazel}

def generate(reader):
    inventory = Inventory(reader)
    entries = inventory.manifest_entries()
    if not entries:
        fail("empty public API inventory")
    result = {"schema_version": SCHEMA, "baseline_revision": BASELINE,
              "scope": "experimental root Fang source declarations; independent optional packages excluded",
              "toolchain": pin(reader), "entries": entries}
    validate_manifest(result)
    if len(encoded(result).encode("utf-8")) > MAX_MANIFEST:
        fail("generated manifest exceeds byte bound")
    return result


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            fail("duplicate JSON object key")
        result[key] = value
    return result


def parse_json(raw):
    try:
        return json.loads(raw, object_pairs_hook=unique_object,
                          parse_constant=lambda value: fail("nonfinite JSON value"))
    except (ValueError, RecursionError) as error:
        raise InventoryError("invalid bounded manifest/transition JSON") from error


def validate_manifest(value):
    if (not isinstance(value, dict) or set(value) != {"schema_version", "baseline_revision", "scope", "toolchain", "entries"}
            or type(value["schema_version"]) is not int or value["schema_version"] != SCHEMA or value["baseline_revision"] != BASELINE
            or value["scope"] != "experimental root Fang source declarations; independent optional packages excluded"):
        fail("unsupported manifest schema, baseline or scope")
    toolchain = value["toolchain"]
    if (not isinstance(toolchain, dict) or set(toolchain) != {"rattle", "setup_action", "bazel"}
            or any(not isinstance(toolchain[k], str) or not SHA.fullmatch(toolchain[k])
                   for k in ("rattle", "setup_action"))
            or not isinstance(toolchain["bazel"], str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", toolchain["bazel"])):
        fail("invalid manifest toolchain")
    entries = value["entries"]
    if not isinstance(entries, dict) or not entries or len(entries) > 5000:
        fail("invalid or excessive manifest entries")
    for key, row in entries.items():
        required = {"path", "kind", "scope", "declaration", "attributes", "origin", "bindings", "details"}
        if not isinstance(row, dict) or not required <= set(row) <= required | {"reexport"}:
            fail("invalid manifest entry")
        scalar = ("path", "kind", "scope", "declaration", "origin")
        if not key or len(key) > 4096 or any(not isinstance(row[k], str) or not row[k] or len(row[k]) > 65536 for k in scalar):
            fail("invalid manifest declaration strings")
        if ("reexport" in row and not isinstance(row["reexport"], str)):
            fail("invalid manifest reexport")
        if not isinstance(row["attributes"], list) or not all(isinstance(s, str) for s in row["attributes"]):
            fail("invalid manifest attributes")
        if not isinstance(row["bindings"], dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in row["bindings"].items()):
            fail("invalid manifest bindings")
        allowed_kinds = {"module", "fn", "struct", "enum", "trait", "type", "const", "static", "field", "variant",
                         "method", "associated_const", "associated_type", "trait_impl", "trait_method",
                         "trait_associated_const", "trait_associated_type"}
        allowed_scopes = {"experimental_pre_1_core", "experimental_transport", "experimental_testing",
                          "reachable_declaration", "reachable_trait_implementation"}
        if row["kind"] not in allowed_kinds or row["scope"] not in allowed_scopes or not row["origin"].startswith("crate::"):
            fail("invalid manifest declaration kind, scope or origin")
        details = row["details"]
        allowed_details = {"shape", "has_private_fields", "index", "provided", "impl_header", "impl_attributes"}
        if not isinstance(details, dict) or not set(details) <= allowed_details:
            fail("invalid manifest details")
        if ("shape" in details and details["shape"] not in ("unit", "named", "tuple")) or any(
                key in details and type(details[key]) is not bool for key in ("has_private_fields", "provided")):
            fail("invalid declaration shape metadata")
        if "index" in details and (type(details["index"]) is not int or details["index"] < 0):
            fail("invalid member index")
        if "impl_header" in details and not isinstance(details["impl_header"], str):
            fail("invalid impl header")
        if "impl_attributes" in details and (not isinstance(details["impl_attributes"], list)
                or not all(isinstance(attr, str) for attr in details["impl_attributes"])):
            fail("invalid impl attributes")


def encoded(value):
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def manifest_digest(value):
    return hashlib.sha256(encoded(value).encode("utf-8")).hexdigest()


def read_manifest(reader):
    raw = reader.read(MANIFEST, MAX_MANIFEST)
    value = parse_json(raw)
    validate_manifest(value)
    if raw != encoded(value):
        fail("manifest is not the canonical generated JSON")
    return value


def difference(old, new):
    changes = []
    if old["toolchain"] != new["toolchain"]:
        changes.append({"key": "@toolchain", "change": "changed", "classification": "potentially_breaking",
                        "before": old["toolchain"], "after": new["toolchain"]})
    before, after = old["entries"], new["entries"]
    for key in sorted(before.keys() | after.keys()):
        a, b = before.get(key), after.get(key)
        if a == b:
            continue
        if a is None:
            # Added fields/variants and required/explicit trait declarations
            # can break construction, exhaustive matches or implementations.
            additive = b["kind"] in ("fn", "struct", "enum", "trait", "type", "const", "static", "module", "method")
            additive = additive and not b["path"].startswith(("reachable::", "trait_impl::"))
            if b["kind"] == "method" and "provided" in b["details"]:
                additive = False
            change, classification = "added", "additive" if additive else "potentially_breaking"
        elif b is None:
            change, classification = "removed", "potentially_breaking"
        else:
            change, classification = "changed", "potentially_breaking"
        changes.append({"key": key, "change": change, "classification": classification,
                        "before": a, "after": b})
    return changes


def transition_path(old, new):
    return CHANGES + manifest_digest(old) + "-" + manifest_digest(new) + ".json"


def require_intention(reader, old, new, changes):
    if not changes:
        return None
    path = transition_path(old, new)
    if not reader.exists(path):
        fail("explicit reviewed transition record required: " + path)
    record = parse_json(reader.read(path, 8192))
    expected = {"schema_version", "base_manifest_sha256", "candidate_manifest_sha256", "issue", "reason", "classification"}
    required_class = "potentially_breaking" if any(c["classification"] == "potentially_breaking" for c in changes) else "additive"
    if (not isinstance(record, dict) or set(record) != expected or record["schema_version"] != SCHEMA
            or type(record["schema_version"]) is not int
            or record["base_manifest_sha256"] != manifest_digest(old)
            or record["candidate_manifest_sha256"] != manifest_digest(new)
            or type(record["issue"]) is not int or not 1 <= record["issue"] <= 1_000_000_000
            or not isinstance(record["reason"], str) or not 20 <= len(record["reason"].strip()) <= 512
            or record["classification"] != required_class):
        fail("malformed or mismatched intentional API transition record")
    return record


def compare_readers(base, head):
    old = generate(base)
    new = generate(head)
    changes = difference(old, new)
    errors = []
    bootstrap = not base.exists(MANIFEST)
    if bootstrap:
        if base.revision != BASELINE or changes:
            errors.append("bootstrap is restricted to the exact original revision and unchanged public surface")
    else:
        try:
            if read_manifest(base) != old:
                errors.append("approved exact-base manifest is stale; repair it before comparing another change")
        except InventoryError as error:
            errors.append("approved exact-base manifest invalid: " + str(error))
    if not head.exists(MANIFEST):
        errors.append("proposed current manifest is missing; use hosted generated artifact")
    else:
        try:
            if read_manifest(head) != new:
                errors.append("proposed current manifest is stale")
        except InventoryError as error:
            errors.append("proposed current manifest invalid: " + str(error))
    intention = None
    if not bootstrap:
        # Preserve previous intention records and forbid inserting unrelated
        # records that purport to pre-authorize a future change.
        old_paths = {path for path in base.files if path.startswith(CHANGES)}
        new_paths = {path for path in head.files if path.startswith(CHANGES)}
        if not old_paths <= new_paths or any(base.files[path] != head.files[path] for path in old_paths):
            errors.append("previous API transition records are immutable")
        expected_new = {transition_path(old, new)} - old_paths if changes else set()
        if new_paths - old_paths != expected_new:
            errors.append("new transition records must correspond exactly to the current reviewed manifest pair")
        try:
            intention = require_intention(head, old, new, changes)
        except InventoryError as error:
            errors.append(str(error))
    elif any(path.startswith(CHANGES) for path in head.files):
        errors.append("bootstrap cannot pre-authorize transitions")
    return old, new, changes, intention, errors


def readable(base, head, changes, intention, errors):
    def safe(value):
        return "".join("&#" + str(ord(char)) + ";" if char in "|[]*_!#" + chr(96)
                       else html.escape(char) for char in "".join(" " if unicodedata.category(c).startswith("C") else c
                                                               for c in str(value)))
    lines = ["# Fang experimental API declaration comparison", "",
             "Exact base: " + safe(base), "Exact candidate: " + safe(head), "",
             "Source-only conservative comparison; not 1.0 support, semantic compatibility or proof.", "",
             f"Added: {sum(c['change'] == 'added' for c in changes)}; removed: {sum(c['change'] == 'removed' for c in changes)}; "
             f"changed: {sum(c['change'] == 'changed' for c in changes)}.",
             "", "| Declaration | Change | Classification |", "| --- | --- | --- |"]
    for change in changes:
        lines.append("| " + safe(change["key"]) + " | " + change["change"] + " | " + change["classification"] + " |")
    if changes:
        lines += ["", "## Declaration details"]
        for change in changes:
            lines += ["", "### " + safe(change["key"])]
            for label, row in (("Before", change["before"]), ("After", change["after"])):
                if row is not None:
                    detail = row.get("declaration", encoded(row).strip())
                    lines.append(label + ": <code>" + safe(detail) + "</code>")
                    if "details" in row:
                        lines.append("Shape and bindings: <code>" + safe(json.dumps({k: row[k] for k in ("attributes", "bindings", "details")}, sort_keys=True)) + "</code>")
    if intention is not None:
        lines += ["", "Intentional transition record (requires maintainer review, not automatic approval):",
                  "Issue #" + str(intention["issue"]) + "; " + safe(intention["reason"])]
    if errors:
        lines += ["", "## Gate failures", ""] + ["- " + safe(error) for error in errors]
    if not changes and not errors:
        lines += ["", "No normalized declaration changes detected within the documented scope."]
    lines += ["", "See changes.json for complete before/after declaration records and generated manifests."]
    return "\n".join(lines) + "\n"


def report_check(base, head, output):
    output.mkdir(parents=True, exist_ok=False)
    try:
        old, new, changes, intention, errors = compare_readers(base, head)
    except InventoryError as error:
        # No partial inventory can be mistaken for an unchanged API.
        errors = [str(error)]
        md = readable(base.revision, head.revision, [], None, errors)
        (output / "review.md").write_text(md)
        (output / "changes.json").write_text(encoded({"status": "unsupported_or_invalid", "errors": errors}))
        return md, False
    (output / "base-generated.json").write_text(encoded(old))
    (output / "candidate-generated.json").write_text(encoded(new))
    (output / "changes.json").write_text(encoded({"schema_version": SCHEMA, "base": base.revision,
        "head": head.revision, "base_manifest_sha256": manifest_digest(old),
        "candidate_manifest_sha256": manifest_digest(new), "changes": changes,
        "intention": intention, "errors": errors, "status": "failed" if errors else "verified"}))
    md = readable(base.revision, head.revision, changes, intention, errors)
    (output / "review.md").write_text(md)
    return md, not errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repository", type=Path, required=True)
    parser.add_argument("--base")
    parser.add_argument("--head", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    base_sha = args.base or args.head
    try:
        base = GitReader(args.repository, base_sha)
        head = GitReader(args.repository, args.head)
        md, ok = report_check(base, head, args.output)
    except (InventoryError, OSError, UnicodeError, ValueError) as error:
        message = str(error) if isinstance(error, InventoryError) else "required inventory input or output unavailable"
        try:
            args.output.mkdir(parents=True, exist_ok=True)
            md = readable(base_sha, args.head, [], None, [message])
            (args.output / "review.md").write_text(md)
            (args.output / "changes.json").write_text(encoded({"status": "unsupported_or_invalid", "errors": [message]}))
        except OSError:
            print("API inventory failed; review artifact unavailable", file=sys.stderr)
            return 1
        ok = False
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        # Report is bounded by the manifest size, but the Actions summary is
        # smaller; always retain full changes.json/review.md as an artifact.
        with open(summary, "a", encoding="utf-8") as file:
            file.write(md[:128_000])
    print("API declaration check verified" if ok else "API declaration check failed; inspect structured review artifact")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
