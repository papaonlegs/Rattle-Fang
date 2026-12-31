"""Hosted-only source and immutable image inputs for strict controlled HTTP A/B.

No benchmark execution here. Both arms use the same scratch recipe; the
legacy benchmark workspace is never edited. All file bytes accepted from
a Git checkout are checked against the exact object ledger and filesystem.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import subprocess

RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
RATTLE_COMPILER_SHA256 = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
BAZEL = b"9.3.1\n"
# Runtime-only profile at the current reviewed pair. A future benchmark
# server/build/pin change needs separately reviewed recipe, not automatic
# acceptance from an arbitrary input manifest or revision.
FANG_FIXED = {
    ".bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "BUILD.bazel": "633c7ef3ad9679cbe6581a6ec5f1860be7526ff6",
    "MODULE.bazel": "d0bf398fec93f8ad27c0f5162b434bf5d50a9843",
    "benchmarks/.bazelversion": "3b74042132a683b3543766b643b14c4e8ad6d698",
    "benchmarks/BUILD.bazel": "f9ae65e6bcf0353ff5c42d2381e49fd4dea24fd2",
    "benchmarks/MODULE.bazel": "1d0484c8ee2a3009ac2f9aba223a2d8abb50079d",
    "benchmarks/fang_server.rt": "800f17476cc7b5805b95e18b5aad61d8d134328a",
}
# The reviewed flat client tree includes its build script, headers and tests.
CLIENT_TREE = "0692c1b5257e8e5628197c74dde1242f455b91cf"
STD_BUILDS = {
    "core": "a5addf06d5972eb92228258bdf803ec5c995414a",
    "access": "ba862fd3489aac00bcf809cab73aed109a893b7e",
    "alloc": "5e88c07d4f32fb74a03e1d5b611c469301977855",
    "global": "6cd2bcdc28f21eae84306f765c7ea37ee0628b01",
    "heap": "70d3691a0b7ae0c9f40d6512a3ea06ab7bdc21c2",
    "os": "84470bca896a2962de91534ff3587f8548b9d1c8",
    "std": "c3267ae4187883ce57cdced1302285dc781bafa1",
}
RATTLE_FIXED = {
    "rattle/bazel/rules.bzl": "155ad67dd581c2016adb69c23d3c9d6421e1deb5",
    "rattle/bazel/proofs.bzl": "3a85cdac4bc0efee1df76d3f77c508c9e44b9a49",
    "rattle/bazel/limits.bzl": "d543907db6e0433374d0869439f9154005f3e0d3",
    "rattle/bazel/malloc.bzl": "e0d54675519c1a0e93080437b0599dc65220ff85",
    "rattle/BUILD.bazel": "10201716c16fc4586eb5fa2265ef127d2367b463",
    "rattle/bazel/BUILD.bazel": "6311f4c0f9b4589ec20cbbef5ec6d853dbcc5806",
    "rattle/bazel/logic.bzl": "4ba30d39d36cc2ceb2492852c8ccaaff99f29cef",
    "rattle/bazel/hash_library.sh": "0072c9505dee65d2ad293e6420ca84ac01b3cbf1",
    "rattle/MODULE.bazel": "d04920e3411e9671600fb233323a24ca80386995",
    "rattle/MODULE.bazel.lock": "49f34f740ed53dec8d598c0ea99b5bf49bbda3dd",
    "rattle/logic/linux/table/call_table.bzl": "533bee6be36edb01bd5fcaeb80891ab3284b5186",
    "rattle/logic/linux/table/model.lock": "ddc79136cfb13b2b9c6a7886c9d2b7b4c3918417",
    "rattle/logic/linux/table/BUILD.bazel": "71e65e0ff8c93170878ab99b8d5ba7b36e906d08",
    "rattle/logic/linux/table/model.bzl": "b48dbd0bbdad27658b4b3d5177001c4700fee981",
    "rattle/logic/linux/table/antt-project.json": "392ad211fde770ce150b0a2fe1495d224c810247",
    "rattle/antt/BUILD.bazel": "4831a4f0bec10f6423692b54c204d4602e996914",
    **{"rattle/library/" + role + "/BUILD.bazel": digest
       for role, digest in STD_BUILDS.items()},
}
BUILD = b'''load("@rattle//bazel:rules.bzl", "rattle_binary")

rattle_binary(
    name = "fang_server",
    root = "fang_server.rt",
    srcs = ["fang_server.rt"],
    deps = ["@fang//:fang", "@rattle//library/std"],
    o3 = True,
    proved = True,
    fallback = False,
    axioms = [],
)
'''
MODULE = b'''module(name = "fang_benchmarks")

bazel_dep(name = "fang")
bazel_dep(name = "rattle")

local_path_override(
    module_name = "fang",
    path = "../revision",
)
'''
LOGIC_DATA_SHA256 = "c4c52aacd7b5de15c43cd274b242c0c0173710f626fda92b96f7df5ed397e020"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args],
                                   stderr=subprocess.PIPE, timeout=60)


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def digest(data):
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def regular(path):
    require(stat.S_ISREG(path.lstat().st_mode) and not path.is_symlink(),
            "expected original regular file: " + str(path.name))
    return path.read_bytes()


def safe_path(root, relative):
    require(isinstance(relative, str) and relative and
            re.fullmatch(r"[A-Za-z0-9._+/-]+", relative) is not None
            and all(part not in ("", ".", "..") for part in relative.split("/")),
            "invalid source manifest path")
    path = root
    for part in relative.split("/")[:-1]:
        path = path / part
        require(not path.is_symlink() and path.is_dir(), "detached source path component")
    return root / relative


def ledger(repo, revision, expected_tree=None):
    require(HEX40.fullmatch(revision) is not None, "invalid exact revision")
    head = git(repo, "rev-parse", "HEAD").decode("ascii").strip()
    tree = git(repo, "rev-parse", "HEAD^{tree}").decode("ascii").strip()
    require(head == revision and HEX40.fullmatch(tree) is not None
            and (expected_tree is None or tree == expected_tree), "wrong exact source revision/tree")
    out = git(repo, "ls-tree", "-r", "-z", "--full-tree", revision)
    require(out.endswith(b"\0"), "truncated immutable Git inventory")
    rows = {}
    for entry in out[:-1].split(b"\0"):
        meta, name = entry.split(b"\t", 1)
        mode, kind, sha = meta.decode("ascii").split(" ")
        path = name.decode("utf-8")
        require(path not in rows and HEX40.fullmatch(sha) is not None,
                "duplicate or invalid immutable Git entry")
        rows[path] = (mode, kind, sha)
    return tree, rows


def pinned_dirs(rows):
    return {"/".join(path.split("/")[:i]) for path in rows
            for i in range(1, len(path.split("/")))}


def logical_parts(relative):
    require(isinstance(relative, str) and relative and
            re.fullmatch(r"[A-Za-z0-9._+/-]+", relative) is not None
            and all(part not in ("", ".", "..") for part in relative.split("/")),
            "invalid source manifest path")
    return relative.split("/")


def resolved_pinned(repo, rows, relative, allow_links, directories=None):
    """Resolve tracked links only, verifying their Git blobs before traversal.

    Preserve the logical selected source name, every exact link text/blob,
    and the final pinned ordinary file. Relative links may traverse other
    pinned folders within the SAME upstream checkout, never outside it.
    """
    pending = logical_parts(relative)
    canonical = []
    visited = set()
    links = []
    dirs = pinned_dirs(rows) if directories is None else directories
    while pending:
        part = pending.pop(0)
        if part == "..":
            require(bool(canonical), "pinned source link escapes repository")
            canonical.pop()
            continue
        if part == ".":
            continue
        path = "/".join(canonical + [part])
        physical = repo / path
        entry = rows.get(path)
        # Git does not track ordinary parent directories, only their
        # leaves. A parent must be an actual ordinary directory with at
        # least one tracked child; a tracked parent alias is handled below.
        if entry is None and path in dirs:
            require(bool(pending) and not physical.is_symlink() and physical.is_dir(),
                    "detached or unbound pinned source directory")
            canonical.append(part)
            continue
        require(entry is not None, "unbound pinned source leaf or link target")
        mode, kind, sha = entry
        require(kind == "blob" and mode in ("100644", "100755", "120000"),
                "wrong pinned Git source type/mode")
        if mode == "120000":
            require(allow_links and physical.is_symlink() and path not in visited
                    and len(visited) < 64, "unapproved or cyclic pinned source link")
            visited.add(path)
            target = os.readlink(physical)
            require(target and not target.startswith("/") and not "\\" in target
                    and re.fullmatch(r"[A-Za-z0-9._+/-]+", target) is not None
                    and git_blob(target.encode("utf-8")) == sha,
                    "pinned source link target bytes differ or are unsafe")
            pieces = target.split("/")
            require(all(piece != "" for piece in pieces), "invalid pinned relative link")
            # Lexical stack is already the physical parent of this link.
            # Resolve each target component BEFORE its following '..'
            # (not a naive normalization across a possible nested link).
            links.append({"path": path, "mode": mode, "git_blob": sha, "target": target})
            pending = pieces + pending
            continue
        require(not pending, "tracked regular source used as directory")
        contents = regular(physical)
        require(bool(physical.stat().st_mode & 0o111) == (mode == "100755")
                and git_blob(contents) == sha, "actual final source bytes/mode differ: " + path)
        return contents, {"repo_path": relative, "links": links,
                          "resolved": {"path": path, "git_blob": sha, "mode": mode},
                          "git_blob": sha, "mode": mode, **digest(contents)}
    raise ValueError("pinned source link resolved to directory, not ordinary leaf")


def checked(repo, rows, path, expected=None, allow_links=False, directories=None):
    if expected is not None:
        require(path in rows and rows[path][0] in ("100644", "100755") and
                rows[path][1:] == ("blob", expected),
                "wrong pinned original Git blob/mode: " + path)
    _, identity = resolved_pinned(repo, rows, path, allow_links, directories)
    if expected is not None:
        require(not identity["links"] and identity["git_blob"] == expected, "wrong pinned fixed source bytes")
    return identity


def checked_set(repo, rows, paths, allow_links=False, directories=None):
    dirs = pinned_dirs(rows) if directories is None else directories
    return {path: checked(repo, rows, path, allow_links=allow_links, directories=dirs)
            for path in sorted(paths)}


def checked_client(repo, rows):
    """Bind the entire native generator to one Git tree and its actual checkout."""
    prefix = "benchmarks/client/"
    paths = {p for p in rows if p.startswith(prefix)}
    require(paths and all("/" not in p[len(prefix):] for p in paths), "expected a flat client directory")
    sources = checked_set(repo, rows, paths)
    require({prefix + file.name for file in (repo / prefix).iterdir()} == paths,
            "unexpected native client inputs")
    # Use the same tree format as Git for regular files. Each entry's mode,
    # bytes and path (including parent directories) was checked above.
    entries = b"".join((item["mode"] + " " + path[len(prefix):]).encode("ascii") + b"\0"
                       + bytes.fromhex(item["git_blob"]) for path, item in sources.items())
    actual = hashlib.sha1(f"tree {len(entries)}\0".encode() + entries).hexdigest()
    require(actual == CLIENT_TREE, "wrong pinned native client tree")
    return sources


def crate_manifest(repo, rows, prefix, allow_links=False, directories=None):
    def rel(path):
        return path[len(prefix):]
    under = {path for path in rows if path.startswith(prefix)}
    srcs = {path for path in under if rel(path).startswith("src/")}
    require(prefix + "src/lib.rt" in srcs, "crate source root absent")
    require(not any(rel(path).split("/")[-1] in ("BUILD", "BUILD.bazel") for path in srcs),
            "unreviewed nested crate package")
    specs = {path for path in under if rel(path).startswith(("specs/", "lemmas/"))}
    proofs = {path for path in under if rel(path).startswith("proofs/")}
    require(all(path.endswith(".antt") for path in specs | proofs),
            "unreviewed non-AnTT proof or spec source")
    return {"sources": {rel(path): row for path, row in checked_set(repo, rows, srcs, allow_links, directories).items()},
            "specs": {rel(path): row for path, row in checked_set(repo, rows, specs, allow_links, directories).items()},
            "proofs": {rel(path): row for path, row in checked_set(repo, rows, proofs, allow_links, directories).items()}}


def canonical_json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n").encode()


def exact_json(raw):
    def pairs(items):
        result = {}
        for name, value in items:
            require(name not in result, "duplicate JSON key")
            result[name] = value
        return result
    def constant(_):
        raise ValueError("nonfinite JSON value")
    def finite(word):
        value = float(word)
        require(math.isfinite(value), "nonfinite JSON value")
        return value
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant, parse_float=finite)


def write_new(path, data):
    with path.open("xb") as file:
        file.write(data)


def generated_call_table(upstream, rows, directories):
    lock_path = "rattle/logic/linux/table/model.lock"
    lock_bytes, lock = resolved_pinned(upstream, rows, lock_path, False, directories)
    require(lock["git_blob"] == RATTLE_FIXED[lock_path], "wrong exact model lock")
    model_inputs, generated, children = {}, {}, {}
    for line in lock_bytes.decode("utf-8").splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_/.-]+\.antt)", line)
        require(match is not None, "invalid exact pinned x86 model lock row")
        checksum, path = match.groups()
        logical_parts(path)
        repo_path = "x86-model/" + path
        contents, identity = resolved_pinned(upstream, rows, repo_path, True, directories)
        text = contents.decode("utf-8")
        # Exact pinned model.bzl _without_license convention, not a
        # generic comment stripper or a normalization of source bytes.
        if text.startswith("-- Copyright "):
            lines = text.split("\n")
            for at, row in enumerate(lines):
                if row.startswith(("-- SPDX-License-Identifier: ", "-- Modified by ")):
                    text = "\n".join(lines[at + 1:])
                    break
                if not row.startswith("--"):
                    break
        require(digest(text.encode("utf-8"))["sha256"] == checksum
                and path not in model_inputs, "actual locked x86 model source differs")
        model_inputs[path] = {"identity": identity, "lock_sha256": checksum}
        # Exact call_table.bzl transform. Starlark isalnum/isupper use
        # ASCII characters at this pin; do not use Python Unicode tests.
        for theirs in ("X86", "X86User"):
            pieces = text.split(theirs + ".")
            out = [pieces[0]]
            for before, after in zip(pieces, pieces[1:]):
                is_path = re.fullmatch(r"[A-Z]", after[:1]) and not re.fullmatch(r"[A-Za-z0-9_]", before[-1:])
                out.append(("RattleCallTable" if is_path else theirs) + "." + after)
            text = "".join(out)
        module = path.split("/", 3)[3]
        require(module not in generated, "duplicate generated call table module")
        generated[module] = text
        parent = ""
        for part in module.removesuffix(".antt").split("/"):
            children.setdefault(parent, {})["pub mod " + part + "\n"] = None
            parent = (parent + "/" if parent else "") + part
    require(len(model_inputs) == 20, "wrong exact locked x86 model source count")
    for parent, lines in children.items():
        relative = (parent + "/") if parent else ""
        if parent + ".antt" not in generated:
            generated[relative + "Lib.antt"] = "".join(lines)
    require(len(generated) == 27, "wrong exact generated call-table leaf count")
    outputs = {path: {"generated": True, "git_blob": git_blob(value.encode("utf-8")),
                      **digest(value.encode("utf-8"))}
               for path, value in generated.items()}
    return model_inputs, outputs


def logic_manifest(upstream, rows, directories):
    data = regular(Path(__file__).with_name("strict_logic_inventory.json"))
    require(digest(data)["sha256"] == LOGIC_DATA_SHA256, "wrong source-reviewed logic inventory")
    inventory = exact_json(data)
    require(inventory["rattle"] == RATTLE and len(inventory["roots"]) == 42
            and sum(len(root["files"]) for root in inventory["roots"]) == 1759,
            "wrong exact logic closure")
    for folder in ("lib", "port"):
        relative = "rattle/antt/" + folder
        mode, kind, expected = rows[relative]
        link = upstream / relative
        require(mode == "120000" and kind == "blob" and link.is_symlink()
                and git_blob(os.readlink(link).encode()) == expected
                and link.resolve(strict=True) == upstream / "antt" / folder,
                "wrong pinned upstream AnTT alias")
    model_inputs, expected_generated = generated_call_table(upstream, rows, directories)
    require(expected_generated == inventory["generated_expected"],
            "derived generated table differs from independently pinned expected bytes")
    roots = []
    for root in inventory["roots"]:
        name, place, files = root["name"], root["path"], root["files"]
        require(files and len(files) == len(set(files)), "invalid pinned logic source inventory")
        if place is None:
            require(name == "RattleCallTable", "unexpected generated logical root")
            require(set(files) == set(expected_generated), "wrong generated logical root inventory")
            roots.append({"name": name, "path": None, "ordered": files, "files": expected_generated})
            continue
        physical = place if place.startswith("antt/") else "rattle/" + place
        prefix = physical + "/"
        actual = {p[len(prefix):] for p in rows if p.startswith(prefix) and p.endswith(".antt")}
        require(actual == set(files), "wrong exact pinned logic leaf inventory: " + name)
        logical = "rattle/" + place + "/"
        roots.append({"name": name, "path": place, "ordered": files,
                      "files": {p: checked(upstream, rows, logical + p, allow_links=True,
                                           directories=directories) for p in files}})
    return roots, model_inputs


def prepare(repo, scratch, rattle, revision, tree, evidence):
    require(repo.is_absolute() and scratch.is_absolute() and rattle.is_absolute()
            and repo.name == "revision" and scratch.name == "strict-benchmarks"
            and repo.parent == scratch.parent and not repo.is_symlink()
            and not scratch.exists() and not scratch.is_symlink(),
            "wrong symmetric scratch/checkout layout")
    require(HEX40.fullmatch(tree) is not None, "expected Git tree required")
    require(not git(repo, "status", "--porcelain", "--untracked-files=all"),
            "dirty detached runtime source checkout")
    actual_tree, rows = ledger(repo, revision, tree)
    fdirs = pinned_dirs(rows)
    fixed = {path: checked(repo, rows, path, expected, directories=fdirs) for path, expected in FANG_FIXED.items()}
    fixed.update(checked_client(repo, rows))
    fang = crate_manifest(repo, rows, "", directories=fdirs)
    require(all(row["mode"] == "100644" for group in fang.values() for row in group.values()),
            "unexpected Fang runtime source mode")
    require(regular(repo / ".bazelversion") == BAZEL
            and regular(repo / "benchmarks" / ".bazelversion") == BAZEL, "wrong exact Bazel pin")
    upstream = rattle.parent
    require(rattle.name == "rattle" and not rattle.is_symlink(), "wrong actual Rattle source root")
    rtree, rrows = ledger(upstream, RATTLE)
    rdirs = pinned_dirs(rrows)
    rfixed = {path: checked(upstream, rrows, path, expected, directories=rdirs)
              for path, expected in RATTLE_FIXED.items()}
    # setup-rattle installs exactly one untracked build/rattle binary.
    # Check all tracked files are clean; do not model global compiler bootstrap.
    require(not git(upstream, "diff", "--name-only", "HEAD", "--"),
            "dirty pinned Rattle source checkout")
    std = {role: crate_manifest(upstream, rrows, "rattle/library/" + role + "/",
                                allow_links=True, directories=rdirs) for role in STD_BUILDS}
    native_rows = [p for role in std.values() for p in role["sources"]]
    require(len(native_rows) == 824 and sum(p.endswith(".rt") for p in native_rows) == 808,
            "wrong exact independently reviewed standard runtime source leaf inventory")
    logic, model_inputs = logic_manifest(upstream, rrows, rdirs)
    compiler = digest(regular(rattle / "build" / "rattle"))
    require(compiler["sha256"] == RATTLE_COMPILER_SHA256, "wrong setup-rattle bootstrapped compiler")
    scratch.mkdir(mode=0o700)
    overlay = {
        ".bazelversion": BAZEL,
        "BUILD.bazel": BUILD,
        "MODULE.bazel": MODULE,
        "fang_server.rt": regular(repo / "benchmarks" / "fang_server.rt"),
    }
    for path, contents in overlay.items():
        write_new(scratch / path, contents)
    require(set(p.name for p in scratch.iterdir()) == set(overlay), "unexpected scratch contents")
    manifest = {"schema": "strict-controlled-source-2", "revision": revision, "tree": actual_tree,
                "fixed_fang": fixed, "fang": fang, "rattle": {"revision": RATTLE, "tree": rtree,
                "fixed": rfixed, "compiler": compiler, "std": std, "logic": logic,
                "call_table_inputs": model_inputs},
                "overlay": {path: {"git_blob": git_blob(contents), **digest(contents)}
                            for path, contents in overlay.items()}}
    write_new(evidence, canonical_json(manifest))
    print("Strict source face prepared for exact revision " + revision, flush=True)


def prove_files(manifest, repo, scratch, rattle, exec_root, graph_report, bin_dir, evidence):
    # This function binds the verified selected graph paths to physical ordinary
    # bytes. The graph verifier must run first, and an independent reviewer
    # must replay the original graph and immutable source manifest.
    require(manifest["schema"] == "strict-controlled-source-2"
            and graph_report["schema"] == "strict-controlled-graph-2"
            and graph_report["revision"] == manifest["revision"]
            and graph_report["tree"] == manifest["tree"], "graph/source identity differs")
    require(not git(repo, "status", "--porcelain", "--untracked-files=all")
            and git(repo, "rev-parse", "HEAD").decode("ascii").strip() == manifest["revision"]
            and git(repo, "rev-parse", "HEAD^{tree}").decode("ascii").strip() == manifest["tree"],
            "source checkout changed during strict build")
    for path, identity in manifest["overlay"].items():
        data = regular(scratch / path)
        require(git_blob(data) == identity["git_blob"] and digest(data) ==
                {"bytes": identity["bytes"], "sha256": identity["sha256"]}, "strict scratch recipe changed")
    rrepo = graph_report["rattle_repository"]
    frepo = graph_report["fang_repository"]
    require((exec_root / "external" / frepo).resolve(strict=True) == repo.resolve(strict=True)
            and (exec_root / "external" / rrepo).resolve(strict=True) == rattle.resolve(strict=True),
            "configured external source repositories detached")
    ftree, frows = ledger(repo, manifest["revision"], manifest["tree"])
    rtree, rrows = ledger(rattle.parent, RATTLE, manifest["rattle"]["tree"])
    fdirs, rdirs = pinned_dirs(frows), pinned_dirs(rrows)
    logic_now, model_now = logic_manifest(rattle.parent, rrows, rdirs)
    require(logic_now == manifest["rattle"]["logic"] and model_now == manifest["rattle"]["call_table_inputs"],
            "pinned logical or model inputs changed during strict build")
    generated = {}
    generated_prefix = "external/" + rrepo + "+call_table+call_table/src/"
    generated_root = (exec_root / generated_prefix.rstrip("/")).resolve(strict=True)
    for record in graph_report["source_files"]:
        path, identity = record["path"], record["identity"]
        file = exec_root / path
        if path == "fang_server.rt":
            original = scratch / path
            contents = regular(original)
        elif path.startswith("external/" + frepo + "/"):
            relative = path.removeprefix("external/" + frepo + "/")
            contents, current = resolved_pinned(repo, frows, relative, False, fdirs)
            require(current == identity, "actual pinned Fang source link/content identity differs")
            original = repo / current["resolved"]["path"]
        elif path.startswith("external/" + rrepo + "/"):
            relative = "rattle/" + path.removeprefix("external/" + rrepo + "/")
            contents, current = resolved_pinned(rattle.parent, rrows, relative, True, rdirs)
            require(current == identity, "actual pinned Rattle source link/content identity differs")
            original = rattle.parent / current["resolved"]["path"]
        else:
            require(identity.get("generated") is True and path.startswith(generated_prefix),
                    "unbound non-call-table selected source")
            original = safe_path(generated_root, path.removeprefix(generated_prefix))
            contents = regular(original)
            generated[path.removeprefix(generated_prefix)] = {"generated": True,
                        "git_blob": git_blob(contents), **digest(contents)}
        require(file.resolve(strict=True) == original.resolve(strict=True),
                "configured source detached from exact original or pinned target")
        require(git_blob(contents) == identity["git_blob"] and digest(contents) ==
                {"bytes": identity["bytes"], "sha256": identity["sha256"]},
                "configured source bytes differ")
    actual_names = set()
    def failed_walk(_):
        raise ValueError("unreadable generated call-table source tree")
    for folder, dirs, leaves in os.walk(generated_root, followlinks=False, onerror=failed_walk):
        for name in dirs:
            require(not (Path(folder) / name).is_symlink(), "linked generated call-table directory")
        for name in leaves:
            p = Path(folder) / name
            require(stat.S_ISREG(p.lstat().st_mode) and not p.is_symlink(),
                    "nonregular generated call-table leaf")
            actual_names.add(p.relative_to(generated_root).as_posix())
    expected_generated = next(r["files"] for r in logic_now if r["name"] == "RattleCallTable")
    require(actual_names == set(expected_generated) and generated == expected_generated,
            "actual generated call-table bytes/leaf inventory differ from locked reconstruction")
    compiler = regular(exec_root / graph_report["compiler_output"])
    require(digest(compiler) == manifest["rattle"]["compiler"]
            and digest(compiler)["sha256"] == RATTLE_COMPILER_SHA256,
            "actual configured compiler differs")
    verdict_path = exec_root / graph_report["verdict"]
    published_path = exec_root / graph_report["published"]
    verdict, published = regular(verdict_path), regular(published_path)
    require(verdict == published and len(verdict) > 4 and verdict.startswith(b"\x7fELF"),
            "materialized verdict and publication differ or not ELF")
    require(not Path(str(verdict_path) + ".axioms").exists()
            and not Path(str(verdict_path) + ".axioms").is_symlink(), "unexpected conditional ledger")
    installed = bin_dir / manifest["revision"]
    write_new(installed, published)
    installed.chmod(0o755)
    require(regular(installed) == published, "installed controlled image differs")
    record = {"schema": "strict-controlled-image-2", "revision": manifest["revision"],
              "tree": manifest["tree"], "compiler": digest(compiler),
              "verdict": digest(verdict), "published": digest(published),
              "installed": digest(regular(installed)), "generated_call_table_bytes": generated,
              "graph_sha256": graph_report["raw_graph_sha256"],
              "source_manifest_sha256": digest(canonical_json(manifest))["sha256"]}
    write_new(evidence.parent / "verdict.elf", verdict)
    write_new(evidence.parent / "published.elf", published)
    require(not (evidence.parent / "verdict.elf").samefile(evidence.parent / "published.elf"),
            "retained verdict/publication images are not independent files")
    write_new(evidence, canonical_json(record))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    client = sub.add_parser("check-client")
    client.add_argument("--repo", type=Path, required=True)
    client.add_argument("--revision", required=True)
    prep = sub.add_parser("prepare")
    for name in ("repo", "scratch", "rattle", "evidence"):
        prep.add_argument("--" + name, type=Path, required=True)
    prep.add_argument("--revision", required=True)
    prep.add_argument("--tree", required=True)
    files = sub.add_parser("bind-images")
    for name in ("manifest", "repo", "scratch", "rattle", "exec-root", "graph-report", "bin-dir", "evidence"):
        files.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "check-client":
        _, rows = ledger(args.repo, args.revision)
        checked_client(args.repo, rows)
    elif args.command == "prepare":
        prepare(args.repo, args.scratch, args.rattle, args.revision, args.tree, args.evidence)
    else:
        prove_files(exact_json(regular(args.manifest)), args.repo, args.scratch, args.rattle,
                    args.exec_root, exact_json(regular(args.graph_report)), args.bin_dir, args.evidence)


if __name__ == "__main__":
    main()
