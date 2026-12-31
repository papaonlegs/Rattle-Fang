"""Hosted exact nonconditional Fang benchmark verdict and publication graph.

This source gate intentionally applies only to the independently pinned
symmetric strict scratch workspace. The ordinary legacy benchmark and
conditional provider proof gates are not modified.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from strict_build_inputs import canonical_json, exact_json, digest, regular, require, write_new

def indexed(items):
    result = {int(item["id"]): item for item in items}
    require(len(result) == len(items), "duplicate graph identifier")
    return result


class Graph:
    def __init__(self, value):
        self.actions = value["actions"]
        self.targets = indexed(value["targets"])
        self.fragments = indexed(value["pathFragments"])
        self.artifacts = indexed(value["artifacts"])
        self.sets = indexed(value["depSetOfFiles"])
        self.path_cache = {}
        self.set_cache = {}

    def path(self, identifier):
        identifier = int(identifier)
        if identifier in self.path_cache:
            return self.path_cache[identifier]
        parts, seen = [], set()
        fragment = int(self.artifacts[identifier]["pathFragmentId"])
        while fragment:
            require(fragment not in seen, "cyclic artifact path")
            seen.add(fragment)
            item = self.fragments[fragment]
            part = item["label"]
            require(part not in ("", ".", "..") and "/" not in part,
                    "invalid artifact path fragment")
            parts.append(part)
            fragment = int(item.get("parentId", 0))
        result = "/".join(reversed(parts))
        self.path_cache[identifier] = result
        return result

    def dep_set(self, identifier, visiting):
        identifier = int(identifier)
        require(identifier not in visiting, "cyclic input dep set")
        if identifier in self.set_cache:
            return self.set_cache[identifier]
        item = self.sets[identifier]
        files = {int(x) for x in item.get("directArtifactIds", [])}
        for child in item.get("transitiveDepSetIds", []):
            files |= self.dep_set(child, visiting | {identifier})
        self.set_cache[identifier] = files
        return files

    def inputs(self, action):
        files = set()
        for identifier in action.get("inputDepSetIds", []):
            files |= self.dep_set(identifier, set())
        return files

    def owner(self, action):
        return self.targets[int(action["targetId"])]["label"]

    def producer(self, filename, owner_pattern, mnemonic=None):
        hits = [(action, int(identifier))
                for action in self.actions for identifier in action.get("outputIds", [])
                if Path(self.path(identifier)).name == filename]
        require(len(hits) == 1, "missing or repeated output producer: " + filename)
        action, identifier = hits[0]
        require(re.fullmatch(owner_pattern, self.owner(action)) is not None
                and (mnemonic is None or action["mnemonic"] == mnemonic),
                "unexpected producer for " + filename)
        return action, identifier

    def command(self, action):
        params = {item["execPath"]: item["arguments"] for item in action.get("paramFiles", [])}
        require(len(params) == len(action.get("paramFiles", [])), "duplicate argument file")

        seen = set()
        def expand(args, active):
            for arg in args:
                if arg.startswith("@"):
                    name = arg[1:]
                    require(name in params and name not in active, "unresolved or cyclic parameter file")
                    seen.add(name)
                    yield from expand(params[name], active | {name})
                else:
                    yield arg
        expanded = list(expand(action["arguments"], set()))
        require(seen == set(params), "unreferenced parameter file")
        return expanded

    def input_for_argument(self, action, args, producer_id):
        # The exact producing artifact (not just some file sharing its
        # basename) must be a declared direct/transitive action input.
        path = self.path(producer_id)
        require(producer_id in self.inputs(action) and args.count(path) == 1,
                "detached or repeated argument/input: " + path)
        return path

    def flag_input(self, action, args, flag, producer_id):
        expected = self.input_for_argument(action, args, producer_id)
        require(flag_value(args, flag) == expected, "wrong flag producer: " + flag)
        return expected

    def source_input(self, action, pattern):
        hits = [self.path(identifier) for identifier in self.inputs(action)
                if re.fullmatch(pattern, self.path(identifier))]
        require(len(hits) == 1, "missing exact source input: " + pattern)
        return hits[0]

    def describe(self, action, identifier):
        # The retained action-key field is a digest, never arbitrary graph
        # metadata. Some Bazel action records omit the key.
        key = action.get("actionKey") or None
        require(key is None or (isinstance(key, str)
                                and re.fullmatch(r"[0-9a-f]{64}", key) is not None),
                "invalid retained action key")
        return {"owner": self.owner(action), "mnemonic": action["mnemonic"],
                "output": self.path(identifier), "artifact_id": identifier,
                "target_id": int(action["targetId"]), "action_key": key}


def flag_value(args, name):
    require(args.count(name) == 1 and not any(arg.startswith(name + "=") for arg in args),
            "missing or repeated flag: " + name)
    index = args.index(name) + 1
    require(index < len(args) and not args[index].startswith("--"), "missing value: " + name)
    return args[index]


def forbidden(args, flags):
    return any(arg == flag or arg.startswith(flag + "=") for arg in args for flag in flags)


def values(args, flag):
    require(not any(arg.startswith(flag + "=") for arg in args),
            "ambiguous flag: " + flag)
    result = []
    for i, arg in enumerate(args):
        if arg == flag:
            require(i + 1 < len(args) and not args[i + 1].startswith("--"),
                    "missing value: " + flag)
            result.append(args[i + 1])
    return result


STD_DIRECT = {
    "core": (), "access": ("core", "os"), "alloc": ("core", "global"),
    "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
    "std": ("core", "access", "alloc", "global", "heap", "os"),
}
STD = set(STD_DIRECT)
DIRECT = {**STD_DIRECT, "fang": ("core", "std"), "fang_server": ("core", "fang", "std")}
UNPROVED = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved",
             "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
}
CONST_EVAL = {"alloc", "heap", "std"}
DEPTH = {"core": "2", "access": "0", "alloc": "6", "heap": "4", "os": "1", "std": "9"}
FLAG_WITH_VALUE = {
    "--crate-name", "--library-crates", "--threads", "--output", "--checked-logic",
    "--logic-hashes", "--logic", "--max-type-depth", "--interface", "--codegen-interface",
    "--contracts", "--antt", "--spec", "--untracked", "--unproved-module",
    "--export-output", "--codegen-output", "--bodies",
}
FLAG_NO_VALUE = {"--tests", "--sliced", "--no-fallback", "-O3"}
MALLOC_ENV = {"GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}
GENRULE_ENV = {"PATH": "/bin:/usr/bin:/usr/local/bin"}


def require_environment(action, expected, message):
    items = action.get("environmentVariables", [])
    require(isinstance(items, list) and all(isinstance(item, dict)
            and set(item) == {"key", "value"}
            and isinstance(item["key"], str) and isinstance(item["value"], str)
            for item in items), message)
    keys = [item["key"] for item in items]
    require(len(keys) == len(set(keys)) and
            {item["key"]: item["value"] for item in items} == expected, message)


def compiler_env(action):
    require_environment(action, MALLOC_ENV, "wrong pinned compiler action environment")


def parse_command(argv, positional, flags):
    """Reject unknown words, repeated switches and positional substitutions."""
    result = {}
    actual = []
    i = 2
    while i < len(argv):
        arg = argv[i]
        if arg in FLAG_WITH_VALUE:
            require(i + 1 < len(argv) and not argv[i + 1].startswith("-"), "missing checked flag value")
            result.setdefault(arg, []).append(argv[i + 1])
            i += 2
        elif arg in FLAG_NO_VALUE:
            result.setdefault(arg, []).append(True)
            i += 1
        else:
            require(not arg.startswith("-"), "unexpected checked compiler option")
            actual.append(arg)
            i += 1
    # --untracked precedes the root path as the pinned flag-like selector.
    # parse it as a valued word and require precise placement with caller.
    require(result == flags and actual == positional, "wrong exact checked command arguments")


def closure(role):
    result = set()
    for dep in DIRECT[role]:
        result.add(dep)
        result.update(closure(dep))
    return result


def order(role):
    result = []
    def visit(name):
        for dep in DIRECT[name]:
            visit(dep)
        if name not in result:
            result.append(name)
    visit(role)
    return result


def exact_ordered_command(argv, flags, positional, step):
    def emitted(*groups):
        result = []
        for flag in groups:
            for value in flags.get(flag, []):
                result.append(flag)
                if value is not True:
                    result.append(value)
        return result
    common = ["--crate-name", "--library-crates", "--tests"]
    if step in ("interface", "bodies"):
        tail = emitted("--threads", "--output", "--interface", "--codegen-interface",
                       "--codegen-output", "--export-output") + positional
    else:
        tail = emitted("--output", "--threads", "--logic-hashes", "--logic",
                       "--checked-logic", "--max-type-depth")
        if step == "typing":
            tail += emitted("--contracts") + positional + emitted("--sliced")
        elif step == "verdict":
            tail += emitted("-O3", "--no-fallback", "--bodies") + positional
        else:
            tail += emitted("--interface", "--codegen-interface", "--contracts",
                            "--unproved-module", "--antt", "--sliced", "--spec", "--untracked")
    require(argv == argv[:2] + emitted(*common) + tail,
            "wrong exact pinned ordered compiler argv")


def normalized_owner(owner):
    return "@@" + owner.lstrip("@") if owner.startswith("@") else owner


def verify(value, manifest):
    require(manifest["schema"] == "strict-controlled-source-2", "wrong source manifest schema")
    require(manifest["rattle"]["revision"] == "3237c1496bb7566637d2bacf51c67d8c984d4e56",
            "wrong exact pinned Rattle source")
    graph = Graph(value)
    output_producers, path_ids = {}, {}
    for identifier in graph.artifacts:
        path_ids.setdefault(graph.path(identifier), []).append(identifier)
    for action in graph.actions:
        for identifier in action.get("outputIds", []):
            output_producers.setdefault(int(identifier), []).append(action)
    records, used, source_files = {}, set(), {}
    positions = {id(action): i for i, action in enumerate(graph.actions)}

    def remember(name, action, identifier):
        require(name not in records, "duplicate graph role")
        used.add(positions[id(action)])
        record = graph.describe(action, identifier)
        records[name] = record
        return record

    def producer(filename, owner, mnemonic=None):
        action, identifier = graph.producer(filename, owner, mnemonic)
        path = graph.path(identifier)
        require(path_ids[path] == [identifier] and len(output_producers[identifier]) == 1,
                "ambiguous artifact identity: " + filename)
        return action, identifier

    def declared(action, path, source=False):
        identifiers = path_ids.get(path, [])
        require(len(identifiers) == 1 and identifiers[0] in graph.inputs(action)
                and (not source or not output_producers.get(identifiers[0])),
                "detached or ambiguous declared input: " + path)
        return identifiers[0]

    verdict, verdict_id = producer("fang_server.verdict", r"//:fang_server", "RattleVerdict")
    directory = Path(graph.path(verdict_id)).parent
    require(len(directory.parts) == 3 and directory.parts[0] == "bazel-out"
            and directory.parts[-1] == "bin"
            and re.fullmatch(r"[A-Za-z0-9._+~-]+", directory.parts[1]) is not None,
            "wrong selected verdict configuration")
    argv = graph.command(verdict)
    require(len(argv) > 2 and argv[1] == "verdict", "wrong selected executable command")
    compiler_path = Path(argv[0])
    repository = compiler_path.parent.name
    require(compiler_path.parent.parent == directory / "external"
            and compiler_path.name == "rattle"
            and re.fullmatch(r"rattle(?:[+~][^/]*)?", repository) is not None,
            "wrong exact pinned compiler path")
    eid = declared(verdict, str(compiler_path))
    compiler = (str(compiler_path), eid)
    ca, ceid = producer("rattle", r"@@?" + re.escape(repository) + r"//:bootstrapped", "Genrule")
    require(ceid == eid and {int(i) for i in ca["outputIds"]} == {eid}, "wrong configured compiler producer")
    compiler_source = "external/" + repository + "/build/rattle"
    source_id = declared(ca, compiler_source, source=True)
    setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
    setup_id = declared(ca, setup, source=True)
    exact_copy = ["/bin/bash", "-c", "source " + setup + "; cp " + compiler_source + " " + str(compiler_path)]
    require(graph.command(ca) == exact_copy and graph.inputs(ca) == {source_id, setup_id},
            "wrong exact bootstrapped compiler command/input closure")
    require_environment(ca, GENRULE_ENV, "wrong exact bootstrapped compiler environment")
    remember("bootstrapped_compiler", ca, ceid).update(source_artifact_id=source_id, setup_artifact_id=setup_id)

    # Exact library root is a verified canonical local_path_override,
    # never a guessed label or an alias of another crate with same name.
    fy, fyid = producer("fang.typing", r"@@?fang(?:[+~][^/]*)?//:fang", "RattleTyping")
    fang_repo = Path(graph.path(fyid)).parent.name
    require(Path(graph.path(fyid)).parent.parent == directory / "external"
            and re.fullmatch(r"fang(?:[+~][^/]*)?", fang_repo) is not None
            and normalized_owner(graph.owner(fy)) == "@@" + fang_repo + "//:fang",
            "wrong exact external Fang repository")
    def owner(role, tests=False):
        name = role + (".tests" if tests else "")
        if role in STD:
            return "@@" + repository + "//library/" + role + ":" + name
        if role == "fang":
            return "@@" + fang_repo + "//:" + name
        return "//:" + name
    def output(role, suffix, tests=False):
        name = role + (".tests" if tests else "") + suffix
        if role in STD:
            return str(directory / "external" / repository / "library" / role / name)
        if role == "fang":
            return str(directory / "external" / fang_repo / name)
        return str(directory / name)

    def logical_producer(name, owner_name, mnemonic):
        action, identifier = producer(name, r"@@?" + re.escape(repository) + r"//bazel:" +
                                       re.escape(owner_name), mnemonic)
        return action, identifier
    core, core_id = logical_producer("checked_logic", "checked_logic", "RattleLogic")
    linux, linux_id = logical_producer("checked_linux_logic", "checked_linux_logic", "RattleLogic")
    compiler_hash, compiler_hash_id = logical_producer("compiler_logic.hashes", "compiler_logic", "Action")
    stated_hash, stated_hash_id = logical_producer("stated_logic.hashes", "stated_logic", "Action")
    core_hash, core_hash_id = logical_producer("logic.hashes", "logic", "Action")
    linux_hash, linux_hash_id = logical_producer("linux_logic.hashes", "linux_logic", "Action")
    for name, action, identifier in (
            ("core_logic", core, core_id), ("linux_logic", linux, linux_id),
            ("compiler_hash", compiler_hash, compiler_hash_id),
            ("stated_hash", stated_hash, stated_hash_id),
            ("core_hash", core_hash, core_hash_id), ("linux_hash", linux_hash, linux_hash_id)):
        remember(name, action, identifier)

    roots = manifest["rattle"]["logic"]
    require(len(roots) == 42 and sum(len(r["files"]) for r in roots) == 1759,
            "wrong pinned logic inventory")
    require(all(set(root["ordered"]) == set(root["files"]) and len(root["ordered"]) == len(root["files"])
                for root in roots), "wrong exact logical source order inventory")
    PINNED_LOGIC_SOURCES = {root["name"]: root["ordered"] for root in roots}
    def logic_root_specs(repo, verdict):
        return {r["name"]: ("external/" + repo + "+call_table+call_table/src" if r["path"] is None
                            else "external/" + repo + "/" + r["path"])
                for r in roots if verdict or r["name"] != "RattleLinuxHost"}
    logic_chain = {}
    def validate_logic_chain(repository):
        # Actual pinned bazel/BUILD.bazel has four logic hash layers
        # (compiler -> stated -> logic -> linux), not two. logic.bzl
        # concatenates only the immediate base hash and hashes only
        # that stage's new sources. The two checked-logic actions then
        # read the complete inherited source inventory and final hash.
        script = "external/" + repository + "/bazel/hash_library.sh"
        all_roots = logic_root_specs(repository, True)
        root_names = tuple(all_roots)
        require(len(root_names) == 42
                and root_names[15] == "RattleRoutines"
                and root_names[16] == "RattleCallTable"
                and root_names[36] == "RattleSwapping"
                and root_names[37] == "text"
                and root_names[40] == "RattleReordering"
                and root_names[41] == "RattleLinuxHost",
                "wrong pinned logic stage partitions")
        stages = (
            ("compiler_hash", "compiler_logic", compiler_hash, compiler_hash_id,
             None, root_names[:16], 494, 494),
            ("stated_hash", "stated_logic", stated_hash, stated_hash_id,
             compiler_hash_id, root_names[16:37], 1017, 1511),
            ("core_hash", "logic", core_hash, core_hash_id,
             stated_hash_id, root_names[37:41], 238, 1749),
            ("linux_hash", "linux_logic", linux_hash, linux_hash_id,
             core_hash_id, root_names[41:], 10, 1759),
        )
        logical_prefix = directory / "external" / repository / "bazel"
        normalize = lambda label: "@@" + label.lstrip("@")
        inherited = set()
        cumulative_roots = []
        final_sources = {}
        for record_name, owner_name, hash_action, hash_id, predecessor, names, added_count, total_count in stages:
            additions = {name: all_roots[name] for name in names}
            hash_path = graph.path(hash_id)
            expected_owner = "@@" + repository + "//bazel:" + owner_name
            require(normalize(graph.owner(hash_action)) == expected_owner
                    and hash_path == str(logical_prefix / (owner_name + ".hashes"))
                    and {int(i) for i in hash_action["outputIds"]} == {hash_id}
                    and hash_id not in graph.inputs(hash_action),
                    "wrong exact logical hash producer output role")
            script_id = declared(hash_action, script, source=True)
            hash_args = graph.command(hash_action)
            header = "set -e\nexec > " + hash_path + "\n"
            require(len(hash_args) == 3 and hash_args[:2] == ["/bin/bash", "-c"]
                    and hash_args[2].startswith(header), "wrong exact logical hash action shell")
            require_environment(hash_action, {}, "wrong exact logical hash environment")
            commands = hash_args[2][len(header):].splitlines()
            predecessors = {i for i in graph.inputs(hash_action) if graph.path(i).endswith(".hashes")}
            if predecessor is None:
                require(not predecessors, "unexpected compiler logical hash predecessor")
            else:
                require(predecessors == {predecessor} and commands
                        and commands[0] == "cat " + graph.path(predecessor)
                        and len(output_producers.get(predecessor, [])) == 1,
                        "detached exact logical hash predecessor")
                commands = commands[1:]
            require(len(commands) == len(additions), "wrong exact logical hash root count")
            current = set()
            by_root = {}
            for command, (name, place) in zip(commands, additions.items()):
                prefix = "bash " + script + " " + name + " '" + place + "' "
                require(command.startswith(prefix), "wrong exact named logical hash root")
                relpaths = command[len(prefix):].split(" ")
                require(relpaths and len(relpaths) == len(set(relpaths))
                        and all(rel.endswith(".antt") and
                                all(part.replace("_", "").isalnum() for part in rel[:-5].split("/"))
                                for rel in relpaths)
                        and any("/" not in rel for rel in relpaths),
                        "invalid actual logical hash source selector")
                require(relpaths == PINNED_LOGIC_SOURCES[name],
                        "wrong exact pinned logical root source inventory")
                ids = {declared(hash_action, place + "/" + rel, source=True) for rel in relpaths}
                require(not current.intersection(ids) and len(ids) == len(relpaths),
                        "competing logical hash sources")
                current.update(ids)
                by_root[name] = sorted(ids)
            exact_shell = header + "\n".join(
                (["cat " + graph.path(predecessor)] if predecessor is not None else []) +
                ["bash " + script + " " + name + " '" + place + "' " +
                 " ".join(PINNED_LOGIC_SOURCES[name]) for name, place in additions.items()])
            require(hash_args == ["/bin/bash", "-c", exact_shell],
                    "wrong exact ordered logical hash shell")
            require(graph.inputs(hash_action) == current | {script_id} |
                    ({predecessor} if predecessor is not None else set()),
                    "wrong complete logical hash input closure")
            require(not inherited.intersection(current) and len(current) == added_count,
                    "repeated or inconsistent exact stage logical hash source")
            inherited |= current
            cumulative_roots.extend(name + "=" + place for name, place in additions.items())
            require(len(inherited) == total_count, "wrong exact pinned logical source count")
            records[record_name].update(script_id=script_id, source_ids_by_root=by_root,
                predecessor_id=predecessor, added_source_count=added_count,
                cumulative_source_count=total_count, cumulative_root_count=len(cumulative_roots),
                arguments_sha256=hashlib.sha256(json.dumps(hash_args, separators=(",", ":")).encode()).hexdigest())
            if record_name in ("core_hash", "linux_hash"):
                final_sources[record_name] = (set(inherited), list(cumulative_roots))

        # Only the final core and Linux hashes have checked-logic
        # producers. The Linux proof cache copies the exact checked core
        # predecessor, not either of the unhashed/intermediate stages.
        for is_linux, hash_id, logic_action, logic_id, root_name in (
                (False, core_hash_id, core, core_id, "core"),
                (True, linux_hash_id, linux, linux_id, "linux")):
            sources, expected_roots = final_sources[root_name + "_hash"]
            roots = logic_root_specs(repository, is_linux)
            require(expected_roots == [name + "=" + place for name, place in roots.items()]
                    and len(roots) == (42 if is_linux else 41)
                    and len(sources) == (1759 if is_linux else 1749),
                    "wrong complete pinned logical source closure")
            expected_logic_owner = "@@" + repository + "//bazel:" + (
                "checked_linux_logic" if is_linux else "checked_logic")
            require(normalize(graph.owner(logic_action)) == expected_logic_owner
                    and graph.path(logic_id) == str(logical_prefix / (
                        "checked_linux_logic" if is_linux else "checked_logic"))
                    and {int(i) for i in logic_action["outputIds"]} == {logic_id}
                    and logic_id not in graph.inputs(logic_action),
                    "wrong exact checked-logic output role")
            logic_args = graph.command(logic_action)
            require(flag_value(logic_args, "--output") == graph.path(logic_id)
                    and graph.flag_input(logic_action, logic_args, "--logic-hashes", hash_id) == graph.path(hash_id)
                    and {i for i in graph.inputs(logic_action) if graph.path(i).endswith(".hashes")} == {hash_id}
                    and values(logic_args, "--logic") == expected_roots
                    and sources == {i for i in graph.inputs(logic_action)
                                    if graph.path(i).endswith(".antt")},
                    "wrong exact checked logic roots or source inputs")
            logic_predecessors = {i for i in graph.inputs(logic_action)
                                  if Path(graph.path(i)).name in ("checked_logic", "checked_linux_logic")}
            require(logic_predecessors == ({core_id} if is_linux else set()),
                    "wrong exact checked logic predecessor")
            executable, eid = compiler
            shell_lines = ["set -e"]
            if is_linux:
                shell_lines.extend(["cp -RL " + graph.path(core_id) + "/. " + graph.path(logic_id),
                                    "chmod -R u+w " + graph.path(logic_id)])
            shell_lines.append('exec ' + executable + ' "$@"')
            label = "checked_linux_logic" if is_linux else "checked_logic"
            ordered_words = [word for root in expected_roots for word in ("--logic", root)]
            exact_args = ["/bin/bash", "-c", "\n".join(shell_lines), "", "logic",
                          "--crate-name", label, "--output", graph.path(logic_id), "--threads", "12",
                          "--logic-hashes", graph.path(hash_id)] + ordered_words
            require(logic_args == exact_args, "wrong exact checked logic shell or ordered argv")
            require(graph.inputs(logic_action) == sources | {eid, hash_id} |
                    ({core_id} if is_linux else set()), "wrong complete checked logic input closure")
            require_environment(logic_action, MALLOC_ENV, "wrong exact checked logic environment")
            logic_chain[is_linux] = {"roots": expected_roots, "sources": sources}
            records[root_name + "_logic"].update(compiler=eid, logic_root_count=len(roots),
                logic_source_ids=sorted(sources), hash_id=hash_id,
                predecessor_id=core_id if is_linux else None,
                arguments_sha256=hashlib.sha256(json.dumps(exact_args, separators=(",", ":")).encode()).hexdigest())

    validate_logic_chain(repository)
    for root in roots:
        place = logic_root_specs(repository, True)[root["name"]]
        for relative, identity in root["files"].items():
            path = place + "/" + relative
            require(path not in source_files, "duplicate logical source")
            source_files[path] = identity
    script = "external/" + repository + "/bazel/hash_library.sh"
    source_files[script] = manifest["rattle"]["fixed"]["rattle/bazel/hash_library.sh"]

    def role_manifest(role):
        if role == "fang_server":
            return {"sources": {"fang_server.rt": manifest["overlay"]["fang_server.rt"]},
                    "specs": {}, "proofs": {}}, ""
        if role == "fang":
            return manifest["fang"], "external/" + fang_repo + "/"
        return manifest["rattle"]["std"][role], "external/" + repository + "/library/" + role + "/"

    def role_source(action, role):
        items, prefix = role_manifest(role)
        expected = {prefix + rel: identity for rel, identity in items["sources"].items()}
        ids = {declared(action, path, source=True) for path in expected}
        source_root = "fang_server.rt" if role == "fang_server" else prefix + "src/lib.rt"
        # All files in the exact src/ inventory, plus no alternate .rt/.rs
        # input from a sibling or generated source masquerading as source.
        actual = {i for i in graph.inputs(action) if graph.path(i).endswith((".rt", ".rs"))
                  or (role != "fang_server" and graph.path(i).startswith(prefix + "src/"))}
        require(ids == actual and source_root in expected, "wrong complete role source inventory: " + role)
        for path, identity in expected.items():
            require(path not in source_files or source_files[path] == identity, "competing source identities")
            source_files[path] = identity
        return source_root, ids

    def names(role, which):
        items, prefix = role_manifest(role)
        result = {}
        if which == "specs":
            for rel, ident in items["specs"].items():
                name = ("Lemmas/" + rel.removeprefix("lemmas/") if rel.startswith("lemmas/")
                        else rel.removeprefix("specs/"))
                result[name + "=" + prefix + rel] = ident
            for rel, ident in items["proofs"].items():
                if rel == "proofs/Impls.antt" or rel.startswith("proofs/Impls/"):
                    result["../" + rel + "=" + prefix + rel] = ident
        else:
            for rel, ident in items["proofs"].items():
                result[rel.removeprefix("proofs/") + "=" + prefix + rel] = ident
        return result

    def named(action, words, expected):
        require(words == list(expected) and len(words) == len(set(words)),
                "wrong selected proof/spec inventory")
        ids = set()
        for word, identity in expected.items():
            path = word.split("=", 1)[1]
            ids.add(declared(action, path, source=True))
            require(path not in source_files or source_files[path] == identity, "competing AnTT identity")
            source_files[path] = identity
        return ids

    def select(role, suffix, mnemonic, tests=False):
        path = output(role, suffix, tests)
        name = Path(path).name
        action, identifier = producer(name, re.escape(owner(role, tests)).replace("@@", "@@?"), mnemonic)
        require(normalized_owner(graph.owner(action)) == owner(role, tests)
                and graph.path(identifier) == path, "wrong exact role location")
        return action, identifier

    def selected_outputs(action, paths):
        require({graph.path(i) for i in action["outputIds"]} == set(paths)
                and len(action["outputIds"]) == len(paths), "wrong exact output inventory")
        result = []
        for path in paths:
            ids = path_ids.get(path, [])
            require(len(ids) == 1 and output_producers.get(ids[0]) == [action]
                    and ids[0] not in graph.inputs(action),
                    "wrong exact same-producer output")
            result.append(ids[0])
        return result

    def checked_common(role, action, identifier, step, tests=False):
        compiler_env(action)
        words = graph.command(action)
        require(len(words) > 2 and words[0] == compiler[0] and compiler[1] in graph.inputs(action)
                and words[1] == step and flag_value(words, "--crate-name") == role
                and flag_value(words, "--output") == graph.path(identifier), "wrong exact checked compiler command")
        flags = {"--crate-name": [role], "--output": [graph.path(identifier)],
                 "--threads": values(words, "--threads")}
        require(len(flags["--threads"]) == 1 and re.fullmatch(r"[1-9]\d*", flags["--threads"][0]),
                "wrong checked compiler thread selector")
        if tests:
            flags["--tests"] = [True]
        expected_threads = "1" if step in ("interface", "bodies") else "12"
        require(flags["--threads"] == [expected_threads], "wrong exact pinned thread selector")
        if step == "contracts":
            roles = [r for r in order(role) if r in STD]
            if roles:
                flags["--library-crates"] = [",".join(roles)]
        elif role in STD:
            flags["--library-crates"] = [role]
        require(values(words, "--library-crates") == flags.get("--library-crates", []),
                "wrong exact ordered pinned standard library selector")
        return words, flags

    def bound_flags(action, words, flags, flag, expected, suffix, own=()):
        paths = [graph.path(i) for i in expected]
        require(values(words, flag) == paths, "wrong selected argument order: " + flag)
        actual = {i for i in graph.inputs(action) if graph.path(i).endswith(suffix)}
        require(actual == set(expected) and len(expected) == len(set(expected)),
                "detached/extra selected input: " + flag)
        scanned = [(i, w) for i, w in enumerate(words) if w.endswith(suffix) and w not in own]
        require([w for _, w in scanned] == paths and all(i and words[i-1] == flag for i, _ in scanned),
                "bare or wrong selected argument: " + flag)
        if paths:
            flags[flag] = paths

    interfaces, bodies, contracts, theorems, typings, source_roles = {}, {}, {}, {}, {}, {}
    def interface(role):
        if role in interfaces:
            return interfaces[role]
        deps = [interface(dep) for dep in DIRECT[role]]
        action, identifier = select(role, ".rti", "RattleInterface")
        words, flags = checked_common(role, action, identifier, "interface")
        root, ids = role_source(action, role)
        paired = output(role, ".rtc")
        rid, cid = selected_outputs(action, [graph.path(identifier), paired])
        flags["--codegen-output"] = [paired]
        bound_flags(action, words, flags, "--interface", [d[0] for d in deps], ".rti", (graph.path(identifier),))
        bound_flags(action, words, flags, "--codegen-interface", [d[1] for d in deps], ".rtc", (paired,))
        parse_command(words, [root], flags)
        exact_ordered_command(words, flags, [root], "interface")
        require(graph.inputs(action) == ids | {eid} | {i for d in deps for i in d},
                "wrong complete interface input closure")
        require(words[-1] == root, "wrong exact interface root position")
        source_roles[role] = ids
        interfaces[role] = (rid, cid)
        remember(role + ".rti", action, rid).update(exact_source_ids=sorted(ids), codegen_output_id=cid)
        return interfaces[role]

    def body(role):
        deps = [interface(dep) for dep in DIRECT[role]]
        action, identifier = select(role, ".rtb", "RattleBodies")
        words, flags = checked_common(role, action, identifier, "bodies")
        root, ids = role_source(action, role)
        require(ids == source_roles[role], "body and interface source identities differ")
        primary, export = selected_outputs(action, [graph.path(identifier), output(role, ".rtg")])
        flags["--export-output"] = [graph.path(export)]
        bound_flags(action, words, flags, "--interface", [d[0] for d in deps], ".rti")
        bound_flags(action, words, flags, "--codegen-interface", [d[1] for d in deps], ".rtc")
        parse_command(words, [root], flags)
        exact_ordered_command(words, flags, [root], "bodies")
        require(graph.inputs(action) == ids | {eid} | {i for d in deps for i in d},
                "wrong complete body input closure")
        require(words[-1] == root and not any(".contracts" in Path(graph.path(i)).name or
                graph.path(i).endswith((".theorem", ".typing", ".linked-theorem", ".rtb"))
                for i in graph.inputs(action)), "wrong body source/proof input role")
        bodies[role] = primary
        remember(role + ".rtb", action, primary).update(exact_source_ids=sorted(ids), export_id=export)

    def logical(action, words, flags, verdict_step=False):
        logic_id, hash_id = (linux_id, linux_hash_id) if verdict_step else (core_id, core_hash_id)
        flags["--checked-logic"] = [graph.flag_input(action, words, "--checked-logic", logic_id)]
        flags["--logic-hashes"] = [graph.flag_input(action, words, "--logic-hashes", hash_id)]
        flags["--logic"] = logic_chain[verdict_step]["roots"]
        require(values(words, "--logic") == flags["--logic"] and
                logic_chain[verdict_step]["sources"] <= graph.inputs(action), "wrong checked logical source closure")
        return logic_chain[verdict_step]["sources"]

    def contract_inputs(action, words, flags, roles, step, own=None):
        selected = values(words, "--contracts")
        expected = {graph.path(contracts[r][0]): r for r in roles}
        require(selected == list(expected) and len(selected) == len(set(selected)), "wrong exact ordered contract role closure")
        ids, sides = set(), set()
        for path in selected:
            role = expected[path]
            primary, below, layout, records_id = contracts[role]
            require(declared(action, path) == primary, "detached exact contract primary")
            ids.add(primary)
            if step == "typing":
                sides.add(layout)
            else:
                sides.add(below)
                if role == own:
                    sides.add(records_id)
        require(ids == {i for i in graph.inputs(action) if graph.path(i).endswith(".contracts")}
                and sides == {i for i in graph.inputs(action) if ".contracts." in Path(graph.path(i)).name}
                and all(i in graph.inputs(action) for i in sides), "detached contract primary or same-producer side")
        if selected:
            flags["--contracts"] = selected
        return ids, sides

    def proof_step(role, step, tests=False):
        suffix = "." + step
        action, identifier = select(role, suffix, "Rattle" + step.title(), tests)
        words, flags = checked_common(role, action, identifier, step, tests)
        logic_ids = logical(action, words, flags)
        available = order(role)[:-1]
        # _library_below preserves the pinned standard order, then direct
        # nonstandard dependencies. Shared theorem adds its own primary.
        contract_roles = (available if step != "theorem" or role == "fang_server" or tests
                          else available + [role])
        own = role if step == "theorem" and role != "fang_server" and not tests else None
        primary_ids, side_ids = contract_inputs(action, words, flags, contract_roles, step, own)
        if step in ("contracts", "theorem") and role in DEPTH:
            flags["--max-type-depth"] = [DEPTH[role]]
        if step in ("theorem", "typing") and role in STD and not tests:
            flags["--sliced"] = [True]
        if step == "theorem" and role in UNPROVED:
            flags["--unproved-module"] = list(UNPROVED[role])
        if step in ("contracts", "theorem"):
            root, src_ids = role_source(action, role)
            require(src_ids == source_roles[role], "proof source does not match exact body/interface source")
            flags["--untracked"] = [root]
            require(words[-2:] == ["--untracked", root], "wrong exact proof source argument")
            ds = [interfaces[d] for d in DIRECT[role]]
            interface_ids = {d[0] for d in ds} | ({d[1] for d in ds} if role in CONST_EVAL else set())
            bound_flags(action, words, flags, "--interface", [d[0] for d in ds], ".rti")
            bound_flags(action, words, flags, "--codegen-interface", [d[1] for d in ds] if role in CONST_EVAL else [], ".rtc")
            a = names(role, "specs" if step == "contracts" else "proofs")
            b = names(role, "specs") if step == "theorem" and (tests or role == "fang_server") else {}
            antt = values(words, "--antt")
            spec = values(words, "--spec")
            named_ids = named(action, antt, a) | named(action, spec, b)
            if antt:
                flags["--antt"] = antt
            if spec:
                flags["--spec"] = spec
            positional = []
        else:
            src_ids = set()
            named_ids = set()
            interface_ids = set()
            require(not any(graph.path(i).endswith((".rt", ".rs", ".rti", ".rtc"))
                            for i in graph.inputs(action)), "unexpected typing source/interface")
            theorem_input = theorems[role]
            theorem_path = graph.path(theorem_input)
            positional = [theorem_path]
            # The pinned prove_crate shared typing arguments place the
            # input theorem BEFORE the terminal --sliced for every standard
            # crate. Unsliced Fang ends with the theorem itself. Never
            # confuse the new .typing primary output with this input.
            sliced_typing = role in STD and not tests
            typing_tail = positional + (["--sliced"] if sliced_typing else [])
            require(identifier != theorem_input and path_ids.get(theorem_path) == [theorem_input]
                    and theorem_input in graph.inputs(action) and words.count(theorem_path) == 1
                    and words[-len(typing_tail):] == typing_tail
                    and {i for i in graph.inputs(action) if graph.path(i).endswith((".theorem", ".typing", ".linked-theorem"))}
                    == {theorem_input}, "wrong exact shared typing theorem")
        require(named_ids == {i for i in graph.inputs(action) if graph.path(i).endswith(".antt")} - logic_ids - src_ids,
                "wrong declared proof/spec source set")
        require(not any(graph.path(i).endswith(".rtb") for i in graph.inputs(action)),
                "body input in scoped proof")
        parse_command(words, positional, flags)
        exact_ordered_command(words, flags, positional, step)
        expected_inputs = (logic_ids | {eid, core_id, core_hash_id} | primary_ids | side_ids |
                           src_ids | named_ids | interface_ids |
                           ({theorems[role]} if step == "typing" else set()))
        require(graph.inputs(action) == expected_inputs, "wrong complete checked proof input closure")
        path = graph.path(identifier)
        if step == "contracts":
            c, cache, below, layout, rec = selected_outputs(action,
                [path, path + ".cache", path + ".below", path + ".layouts", path + ".records"])
            contracts[role] = (c, below, layout, rec)
        else:
            selected_outputs(action, [path, path + ".cache"])
            if not tests:
                (theorems if step == "theorem" else typings)[role] = identifier
        role_key = role + (".tests" if tests else "") + suffix
        record = remember(role_key, action, identifier)
        record.update(exact_source_ids=sorted(src_ids), contract_input_ids=sorted(primary_ids),
                      contract_side_ids=sorted(side_ids))
        if step == "typing":
            record.update(typing_theorem_input_id=theorem_input, typing_sliced=sliced_typing)

    # Visit exact dependencies before the consuming proof. Program and
    # tests have their nonshared theorem, not an invented own typing edge.
    done = set()
    def visit(role):
        if role in done:
            return
        for dep in DIRECT[role]:
            visit(dep)
        interface(role)
        body(role)
        if role != "fang_server":
            proof_step(role, "contracts")
        proof_step(role, "theorem")
        if role != "fang_server":
            proof_step(role, "typing")
        proof_step(role, "theorem", tests=True)
        done.add(role)
    visit("fang_server")
    require(done == set(DIRECT), "wrong exact selected crate closure")

    words, flags = checked_common("fang_server", verdict, verdict_id, "verdict")
    logical_ids = logical(verdict, words, flags, True)
    flags["--no-fallback"] = [True]
    flags["-O3"] = [True]
    body_words = values(words, "--bodies")
    body_ids = {declared(verdict, path) for path in body_words}
    require(body_words == [graph.path(bodies[r]) for r in order("fang_server")]
            and body_ids == set(bodies.values()) and len(body_words) == len(body_ids)
            and body_ids == {i for i in graph.inputs(verdict) if graph.path(i).endswith(".rtb")}
            and all(i and words[i-1] == "--bodies" for i, w in enumerate(words) if w.endswith(".rtb")),
            "wrong complete selected optimized body closure")
    flags["--bodies"] = body_words
    proofs = {theorems[r] for r in STD} | {typings["fang"], theorems["fang_server"]}
    positional = [w for w in words if w.endswith((".theorem", ".typing", ".linked-theorem"))]
    selected_order = [graph.path(typings[r] if r == "fang" else theorems[r]) for r in order("fang_server")]
    require(positional == selected_order and len(positional) == len(proofs)
            and {declared(verdict, w) for w in positional} == proofs
            and proofs == {i for i in graph.inputs(verdict) if graph.path(i).endswith((".theorem", ".typing", ".linked-theorem"))}
            and words[-len(positional):] == positional, "wrong exact selected proved theorem closure")
    require(not any(".contracts" in Path(graph.path(i)).name or
                    graph.path(i).endswith((".rt", ".rs", ".unproved", ".rti", ".rtc"))
                    for i in graph.inputs(verdict))
            and {i for i in graph.inputs(verdict) if graph.path(i).endswith(".antt")} == logical_ids,
            "unexpected alternate/source/contract input of selected verdict")
    parse_command(words, positional, flags)
    exact_ordered_command(words, flags, positional, "verdict")
    require(graph.inputs(verdict) == logical_ids | {eid, linux_id, linux_hash_id} | body_ids | proofs,
            "wrong complete selected verdict input closure")
    selected_outputs(verdict, [graph.path(verdict_id), graph.path(verdict_id) + ".cache"])
    remember("fang_server.verdict", verdict, verdict_id).update(
        selected_body_ids=sorted(body_ids), selected_proof_ids=sorted(proofs), explicit_no_fallback=True)

    publish, pid = producer("fang_server", r"//:fang_server", "RattlePublish")
    pp = graph.path(pid)
    pwords = graph.command(publish)
    require(pp == str(directory / "fang_server") and {int(i) for i in publish["outputIds"]} == {pid}
            and graph.inputs(publish) == {verdict_id}
            and pwords == ["/bin/bash", "-c", 'cp "$1" "$2"', "", graph.path(verdict_id), pp],
            "publication detached from exact strict verdict")
    require_environment(publish, {}, "wrong exact strict publisher environment")
    remember("publication", publish, pid)["verdict_artifact_id"] = verdict_id

    return {"schema": "strict-controlled-graph-2", "revision": manifest["revision"], "tree": manifest["tree"],
            "rattle_repository": repository, "fang_repository": fang_repo,
            "compiler_output": str(compiler_path), "verdict": graph.path(verdict_id), "published": pp,
            "source_files": [{"path": p, "identity": source_files[p]} for p in sorted(source_files)],
            "records": records, "selected_action_indices": sorted(used),
            "explicit_no_fallback": True}, used



CONTROL_NAMES = (
    "missing--O3",
    "duplicate--O3",
    "missing---no-fallback",
    "duplicate---no-fallback",
    "unexpected---fallback",
    "unexpected---baseline",
    "unexpected---whole-program",
    "unexpected---unproved",
    "unexpected---sliced",
    "unexpected---tests",
    "unexpected-axiom",
    "detached-fang.contracts",
    "rebound-fang.contracts",
    "detached-fang.theorem",
    "rebound-fang.theorem",
    "detached-fang.rti",
    "rebound-fang.rti",
    "detached-fang.rtb",
    "rebound-fang.rtb",
    "detached-fang_server.theorem",
    "detached-fang_server.rti",
    "detached-fang_server.rtb",
    "detached-core.theorem",
    "detached-fang-contract-record",
    "detached-fang-typing-theorem",
    "std-typing-detached-theorem",
    "std-typing-missing-sliced",
    "std-typing-early-sliced",
    "std-typing-output-as-input",
    "std-typing-duplicate-theorem",
    "fang-typing-extra-sliced",
    "detached-verdict-fang-typing",
    "detached-verdict-main-theorem",
    "detached-verdict-stdlib-proof",
    "detached-verdict-stdlib-body",
    "detached-verdict-logic-source",
    "detached-verdict-compiler",
    "detached-logic-predecessor",
    "detached-publication-verdict",
    "alternate-publication-command",
    "omitted-producer-fang.typing",
    "omitted-producer-fang_server.verdict",
    "omitted-producer-publication",
    "omitted-producer-bootstrapped_compiler",
    "duplicate-verdict-producer",
    "altered-compiler-environment",
    "unreferenced-paramfile",
    "bootstrapped-noop",
    "bootstrapped-tail",
    "bootstrapped-env",
    "bootstrapped-extra-input",
    "logic-hash-noop",
    "logic-hash-extra-argv",
    "logic-hash-env",
    "logic-hash-extra-input",
    "checked-logic-noop",
    "checked-logic-extra-argv",
    "checked-logic-env",
    "checked-logic-extra-input",
    "publication-tail",
    "publication-env",
    "publication-extra-input",
    "verdict-thread-change",
    "interface-thread-change",
    "verdict-flag-order",
    "proof-extra-input",
    "body-extra-input",
    "verdict-extra-input",
)


def controls(value, manifest, clean):
    """Finite corruptions of each exact hosted positive graph, not fabricated evidence."""
    graph = Graph(value)
    rows = clean["records"]
    index_by_id = {int(i): n for n, action in enumerate(graph.actions) for i in action.get("outputIds", [])}
    def index(role):
        return index_by_id[rows[role]["artifact_id"]]
    def mutate_action(role, change):
        n = index(role)
        actions = list(value["actions"])
        actions[n] = dict(actions[n])
        change(actions[n])
        return {**value, "actions": actions}
    def rewrite(role, change):
        def apply(action):
            words = graph.command(action)
            change(words)
            action["arguments"] = words
            action.pop("paramFiles", None)
        return mutate_action(role, apply)
    def drop_word(words, word):
        words.remove(word)
    def insert_word(words, word):
        words.insert(2, word)
    def replace_word(words, former, now):
        words[words.index(former)] = now
    def detach(role, identifier, replacement=None, artifacts=None):
        n = index(role)
        original = graph.actions[n]
        present = graph.inputs(original)
        require(identifier in present, "invalid source-detachment control")
        present.remove(identifier)
        if replacement is not None:
            present.add(replacement)
        new_set = max(graph.sets, default=0) + 1
        copied = mutate_action(role, lambda action: action.update(inputDepSetIds=[new_set]))
        copied["depSetOfFiles"] = list(value["depSetOfFiles"]) + [
            {"id": new_set, "directArtifactIds": sorted(present)}]
        if artifacts is not None:
            copied["artifacts"] = artifacts
        return copied
    def reject(name, corrupt):
        try:
            verify(corrupt, manifest)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            if name.startswith("std-typing-") or name == "fang-typing-extra-sliced":
                require(type(error) is ValueError and str(error) == "wrong exact shared typing theorem",
                        "typing corruption failed outside exact theorem-input/suffix guard: " + name)
            return name
        raise ValueError("corrupt strict configured graph accepted: " + name)
    for equivalent_role in ("fang_server.verdict", "core.typing", "fang.typing"):
        accepted, _ = verify(rewrite(equivalent_role, lambda _: None), manifest)
        require(accepted == clean, "equivalent expanded command changed verification: " + equivalent_role)
    verdict_role = "fang_server.verdict"
    cases = []
    for missing in ("-O3", "--no-fallback"):
        cases.append(("missing-" + missing, rewrite(verdict_role, lambda w, x=missing: drop_word(w, x))))
        cases.append(("duplicate-" + missing, rewrite(verdict_role, lambda w, x=missing: insert_word(w, x))))
    for bad in ("--fallback", "--baseline", "--whole-program", "--unproved", "--sliced", "--tests"):
        cases.append(("unexpected-" + bad, rewrite(verdict_role, lambda w, x=bad: insert_word(w, x))))
    cases.append(("unexpected-axiom", rewrite(verdict_role, lambda w: w.__setitem__(slice(2, 2), ["--axiom", "Unexpected.Axiom"]))))
    for role in ("fang.contracts", "fang.theorem", "fang.rti", "fang.rtb",
                 "fang_server.theorem", "fang_server.rti", "fang_server.rtb", "core.theorem"):
        source = rows[role]["exact_source_ids"][0]
        cases.append(("detached-" + role, detach(role, source)))
        if role in ("fang.contracts", "fang.theorem", "fang.rti", "fang.rtb"):
            new_id = max(graph.artifacts) + 1
            fake = dict(graph.artifacts[source], id=new_id)
            cases.append(("rebound-" + role, detach(role, source, new_id,
                          list(value["artifacts"]) + [fake])))
    case = rows["fang.theorem"]["contract_side_ids"]
    cases.append(("detached-fang-contract-record", detach("fang.theorem",
                  next(i for i in case if graph.path(i).endswith("fang.contracts.records")))))
    cases.append(("detached-fang-typing-theorem", detach("fang.typing", rows["fang.theorem"]["artifact_id"])))
    core_theorem = rows["core.theorem"]["artifact_id"]
    core_typing = rows["core.typing"]["artifact_id"]
    require(rows["core.typing"]["typing_theorem_input_id"] == core_theorem
            and rows["core.typing"]["typing_sliced"] is True and core_typing != core_theorem
            and rows["fang.typing"]["typing_theorem_input_id"] == rows["fang.theorem"]["artifact_id"]
            and rows["fang.typing"]["typing_sliced"] is False
            and rows["fang.typing"]["artifact_id"] != rows["fang.theorem"]["artifact_id"],
            "typing controls require exact distinct standard/nonstandard positive input and output")
    cases.append(("std-typing-detached-theorem", detach("core.typing", core_theorem)))
    cases.append(("std-typing-missing-sliced", rewrite("core.typing", lambda w: w.remove("--sliced"))))
    cases.append(("std-typing-early-sliced", rewrite("core.typing",
                  lambda w: w.__setitem__(slice(-2, None), [w[-1], w[-2]]))))
    cases.append(("std-typing-output-as-input", rewrite("core.typing",
                  lambda w: replace_word(w, graph.path(core_theorem), graph.path(core_typing)))))
    cases.append(("std-typing-duplicate-theorem", rewrite("core.typing",
                  lambda w: w.insert(len(w) - 2, graph.path(core_theorem)))))
    cases.append(("fang-typing-extra-sliced", rewrite("fang.typing", lambda w: w.append("--sliced"))))
    cases.append(("detached-verdict-fang-typing", detach(verdict_role, rows["fang.typing"]["artifact_id"])))
    cases.append(("detached-verdict-main-theorem", detach(verdict_role, rows["fang_server.theorem"]["artifact_id"])))
    cases.append(("detached-verdict-stdlib-proof", detach(verdict_role, rows["core.theorem"]["artifact_id"])))
    cases.append(("detached-verdict-stdlib-body", detach(verdict_role, rows["std.rtb"]["artifact_id"])))
    cases.append(("detached-verdict-logic-source", detach(verdict_role, rows["linux_logic"]["logic_source_ids"][0])))
    cases.append(("detached-verdict-compiler", detach(verdict_role, rows["bootstrapped_compiler"]["artifact_id"])))
    cases.append(("detached-logic-predecessor", detach("linux_logic", rows["core_logic"]["artifact_id"])))
    cases.append(("detached-publication-verdict", detach("publication", rows[verdict_role]["artifact_id"])))
    cases.append(("alternate-publication-command", rewrite("publication",
                  lambda w: replace_word(w, 'cp "$1" "$2"', 'cp "$2" "$1"'))))
    for role in ("fang.typing", verdict_role, "publication", "bootstrapped_compiler"):
        n = index(role)
        cases.append(("omitted-producer-" + role, {**value, "actions": value["actions"][:n] + value["actions"][n+1:]}))
    n = index(verdict_role)
    cases.append(("duplicate-verdict-producer", {**value, "actions": value["actions"] + [value["actions"][n]]}))
    cases.append(("altered-compiler-environment", mutate_action(verdict_role, lambda a: a.update(environmentVariables=[]))))
    cases.append(("unreferenced-paramfile", mutate_action(verdict_role,
                  lambda action: action.update(paramFiles=list(action.get("paramFiles", [])) +
                      [{"execPath": "unused.args", "arguments": ["unused"]}]))))
    def extra_input(role, identifier):
        original = graph.actions[index(role)]
        present = graph.inputs(original)
        require(identifier not in present, "invalid extra-input control")
        present.add(identifier)
        new_set = max(graph.sets, default=0) + 1
        copied = mutate_action(role, lambda action: action.update(inputDepSetIds=[new_set]))
        copied["depSetOfFiles"] = list(value["depSetOfFiles"]) + [
            {"id": new_set, "directArtifactIds": sorted(present)}]
        return copied
    def noop(words):
        words[2] += "\n: # unexpected shell command"
    def tail(words):
        words.append("unexpected")
    def env(action):
        action["environmentVariables"] = [{"key": "UNEXPECTED", "value": "1"}]
    unrelated = rows["fang_server.rti"]["artifact_id"]
    for role, name in (("bootstrapped_compiler", "bootstrapped"),
                       ("compiler_hash", "logic-hash"), ("core_logic", "checked-logic")):
        cases.append((name + "-noop", rewrite(role, noop)))
        cases.append((name + ("-tail" if name == "bootstrapped" else "-extra-argv"), rewrite(role, tail)))
        cases.append((name + "-env", mutate_action(role, env)))
        cases.append((name + "-extra-input", extra_input(role, unrelated)))
    cases.append(("publication-tail", rewrite("publication", tail)))
    cases.append(("publication-env", mutate_action("publication", env)))
    cases.append(("publication-extra-input", extra_input("publication", unrelated)))
    cases.append(("verdict-thread-change", rewrite(verdict_role,
                  lambda w: w.__setitem__(w.index("--threads") + 1, "13"))))
    cases.append(("interface-thread-change", rewrite("fang.rti",
                  lambda w: w.__setitem__(w.index("--threads") + 1, "2"))))
    cases.append(("verdict-flag-order", rewrite(verdict_role,
                  lambda w: w.__setitem__(slice(2, 6), w[4:6] + w[2:4]))))
    cases.append(("proof-extra-input", extra_input("fang.theorem", unrelated)))
    cases.append(("body-extra-input", extra_input("fang.rtb", unrelated)))
    cases.append(("verdict-extra-input", extra_input(verdict_role, unrelated)))
    require(tuple(name for name, _ in cases) == CONTROL_NAMES,
            "wrong exact independently reviewed strict graph control inventory")
    return [reject(name, corrupt) for name, corrupt in cases]

def projection(value, used):
    # Every structural claim/producer is retained, original IDs are never
    # rebased. Keep exact commands/param files only for verified selected
    # actions; strip arbitrary action environments and unselected command
    # strings. No raw graph or private environment uploaded by this helper.
    structural = {
        "targets": ("id", "label"),
        "artifacts": ("id", "pathFragmentId", "isTreeArtifact"),
        "pathFragments": ("id", "label", "parentId"),
        "depSetOfFiles": ("id", "directArtifactIds", "transitiveDepSetIds"),
    }
    projected = {section: [{k: row[k] for k in keys if k in row} for row in value[section]]
                 for section, keys in structural.items()}
    projected["actions"] = []
    graph = Graph(value)
    allowed = ("targetId", "configurationId", "mnemonic", "actionKey", "inputDepSetIds", "outputIds")
    for index, action in enumerate(value["actions"]):
        row = {key: action[key] for key in allowed if key in action}
        if index in used:
            row.update({key: action[key] for key in ("arguments", "paramFiles") if key in action})
            expected_env = (GENRULE_ENV if action["mnemonic"] == "Genrule" else
                            MALLOC_ENV if action["mnemonic"].startswith("Rattle") and
                            action["mnemonic"] != "RattlePublish" else {})
            require_environment(action, expected_env, "unexpected selected retained environment")
            row["environmentVariables"] = [{"key": k, "value": v} for k, v in expected_env.items()]
            for word in graph.command(action):
                require(not re.search(r"(?i)(github_pat_|ghp_[A-Za-z0-9]|xox[baprs]-|bearer\s|"
                                      r"(?:token|password|secret|credential)=|-----BEGIN .*PRIVATE KEY)", word),
                        "unexpected sensitive selected command; refuse retention")
        projected["actions"].append(row)
    # Bound unexpected sensitive metadata, including unselected structural
    # labels/paths and raw param-file exec paths. No arbitrary env retained.
    require(not re.search(rb"(?i)(github_pat_|ghp_[A-Za-z0-9]|xox[baprs]-|-----BEGIN .*PRIVATE KEY)",
                          canonical_json(projected)), "unexpected sensitive graph metadata")
    return projected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--projection", type=Path, required=True)
    args = parser.parse_args()
    raw = regular(args.graph)
    require(len(raw) <= 128 * 1024 * 1024, "configured action graph exceeds limit")
    value = exact_json(raw)
    manifest = exact_json(regular(args.source))
    report, used = verify(value, manifest)
    rejected = controls(value, manifest, report)
    report["raw_graph_sha256"] = digest(raw)["sha256"]
    report["raw_graph_bytes"] = len(raw)
    retained = projection(value, used)
    # Independently re-run exact source/role selection against the retained
    # projection. It must preserve every graph role before it can be shared.
    again, replayed = verify(retained, manifest)
    require(again == {k: v for k, v in report.items() if not k.startswith("raw_graph_")}
            and replayed == used, "retained graph projection changed verification")
    evidence = canonical_json(retained)
    require(len(evidence) <= 128 * 1024 * 1024, "retained graph exceeds limit")
    report["projection_sha256"] = digest(evidence)["sha256"]
    report["negative_controls"] = rejected
    print("Strict graph controls rejected %d corruptions" % len(rejected), flush=True)
    write_new(args.projection, evidence)
    write_new(args.report, canonical_json(report))
    print("Exact nonconditional Fang O3 no-fallback checked graph and publication", flush=True)


if __name__ == "__main__":
    main()
