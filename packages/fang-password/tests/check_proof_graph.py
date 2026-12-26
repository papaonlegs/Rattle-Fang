"""Hosted exact conditional password proof and code graph.

Bind the source/contract/theorem/typing/body/verdict/publish roles of each
real native or independent consumer build. Only fixed role/ID/hash evidence
is retained, not an action graph or its arguments/environment.
"""
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys

LIB = "fang_password"
TEST = LIB + ".tests"
STD_CONTRACTS = {"core", "access", "alloc", "global", "heap", "os", "std"}
SOURCE_FILES = {"src/" + name + ".rt" for name in
                ("lib", "ffi", "phc", "policy", "queue_policy", "workers", "tests")}
AXIOMS = [
    "fang_password::ffi::fang_password_argon2id_atuin",
    "fang_tls_openssl::ffi::fang_crypto_cleanse",
    "fang_tls_openssl::ffi::fang_crypto_constant_time_eq",
    "fang_tls_openssl::ffi::fang_crypto_hmac_sha256",
    "fang_tls_openssl::ffi::fang_crypto_pbkdf2_sha256",
    "fang_tls_openssl::ffi::fang_crypto_random_fill",
    "fang_tls_openssl::ffi::fang_crypto_sha256",
    "fang_tls_openssl::ffi::fang_tls_close",
    "fang_tls_openssl::ffi::fang_tls_open",
    "fang_tls_openssl::ffi::fang_tls_read",
    "fang_tls_openssl::ffi::fang_tls_write",
]
SIDE = (".below", ".layouts", ".records", ".cache")
FORBIDDEN = {"--unproved", "--unproved-module", "--fallback", "--baseline",
             "--sliced", "--processor", "--feature", "--env",
             "--no-debug-assertions", "--edition", "--if-io-tests",
             "--only", "--trial", "--no-callees", "--records", "--mir"}

def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def index(items):
    result = {}
    for item in items:
        number = int(item["id"])
        require(number > 0 and number not in result, "duplicate graph identifier")
        result[number] = item
    return result


def leaf(path):
    return PurePosixPath(path).name


def scoped_external(owner, module):
    """Canonical Bzlmod labels and their corresponding external path component."""
    repo, sep, label = owner.lstrip("@").partition("//")
    require(bool(sep) and re.fullmatch(re.escape(module) + r"(?:[+~][A-Za-z0-9._+~-]*)?", repo),
            "unexpected external repository")
    return repo, "//" + label


class Graph:
    def __init__(self, value):
        self.actions = value["actions"]
        self.targets = index(value["targets"])
        self.fragments = index(value["pathFragments"])
        self.artifacts = index(value["artifacts"])
        self.depsets = index(value["depSetOfFiles"])
        self.paths, self.inputs = {}, {}
        self.action_input_cache, self.action_path_cache = {}, {}
        self.path_ids = None
        self.producers, self.claims = {}, {}
        for action in self.actions:
            for number in action.get("outputIds", []):
                number = int(number)
                path = self.path(number)
                self.claims.setdefault(path, []).append((number, action))
                self.producers.setdefault(number, []).append(action)

    def path(self, number):
        number = int(number)
        if number in self.paths:
            return self.paths[number]
        parts, seen = [], set()
        fragment = int(self.artifacts[number]["pathFragmentId"])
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
        self.paths[number] = result
        return result

    def dep_ids(self, number, ancestors):
        number = int(number)
        require(number not in ancestors, "cyclic analysis input depset")
        if number not in self.inputs:
            entry = self.depsets[number]
            ids = {int(item) for item in entry.get("directArtifactIds", [])}
            for child in entry.get("transitiveDepSetIds", []):
                ids.update(self.dep_ids(child, ancestors | {number}))
            self.inputs[number] = ids
        return self.inputs[number]

    def action_inputs(self, action):
        key = id(action)
        if key not in self.action_input_cache:
            result = set()
            for number in action.get("inputDepSetIds", []):
                result.update(self.dep_ids(number, set()))
            self.action_input_cache[key] = result
        return self.action_input_cache[key]

    def inputs_named(self, action, path):
        key = id(action)
        if key not in self.action_path_cache:
            indexed_paths = {}
            for number in self.action_inputs(action):
                indexed_paths.setdefault(self.path(number), set()).add(number)
            self.action_path_cache[key] = indexed_paths
        return self.action_path_cache[key].get(path, set())

    def declared(self, action, path):
        ids = self.inputs_named(action, path)
        require(len(ids) == 1, "missing or competing exact declared input")
        return next(iter(ids))

    def producer(self, number):
        claims = self.claims.get(self.path(number), [])
        require(len(claims) == 1 and claims[0][0] == number
                and len(self.producers.get(number, [])) == 1,
                "missing or competing exact producer ID")
        return claims[0][1]

    def source(self, action, path):
        number = self.declared(action, path)
        if self.path_ids is None:
            self.path_ids = {}
            for i in self.artifacts:
                self.path_ids.setdefault(self.path(i), set()).add(i)
        require(self.path_ids.get(path) == {number} and not self.claims.get(path),
                "source input unexpectedly generated or detached")
        return number

    def owner(self, action):
        return self.targets[int(action["targetId"])]["label"]


def expanded_args(action):
    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        require(name not in params, "duplicate parameter file")
        params[name] = item["arguments"]
    used = set()

    def expand(arguments, seen):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                require(name in params and name not in seen and name not in used,
                        "unresolved, cyclic or repeated parameter file")
                used.add(name)
                yield from expand(params[name], seen | {name})
            else:
                yield arg

    arguments = list(expand(action["arguments"], set()))
    require(used == set(params), "unexpanded action parameter file")
    return arguments


def values(arguments, flag):
    require(not any(arg.startswith(flag + "=") for arg in arguments),
            "unexpected flag syntax")
    result = []
    for i, arg in enumerate(arguments):
        if arg == flag:
            require(i + 1 < len(arguments) and not arguments[i + 1].startswith("--"),
                    "missing flag value")
            result.append(arguments[i + 1])
    require(len(result) == len(set(result)), "repeated flag value")
    return result


def one(arguments, flag):
    result = values(arguments, flag)
    require(len(result) == 1, "missing or repeated required flag")
    return result[0]


def paths_of(graph, ids, suffix):
    return {i for i in ids if graph.path(i).endswith(suffix)}


def bind_arg(graph, action, arguments, number):
    path = graph.path(number)
    require(graph.declared(action, path) == number and arguments.count(path) == 1,
            "detached or repeated exact producer input")


# Exact pinned Rattle checked_logic library map from //bazel:BUILD.bazel,
# with source roots checked by logic.bzl. Only RattleCallTable is an
# alias into a repository generated by Rattle's own use_repo_rule.
LOGIC_ROOTS = (
    ("std", "antt/lib/src"),
    ("native", "antt/lib/native/src"),
    ("collections", "antt/port/collections/src"),
    ("seplogic", "antt/port/seplogic/src"),
    ("RattleIntegers", "logic/semantics/integers/src"),
    ("RattleTrees", "logic/semantics/trees/src"),
    ("RattleIeee", "logic/semantics/ieee/src"),
    ("RattleLanguage", "logic/semantics/language/src"),
    ("RattleTypeCheck", "logic/guarantees/typecheck/src"),
    ("RattleMemory", "logic/semantics/memory/src"),
    ("RattleDenotation", "logic/semantics/denotation/src"),
    ("RattleMachine", "logic/semantics/machine/src"),
    ("RattleGuarantees", "logic/guarantees/src"),
    ("RattleLinuxInputs", "logic/linux/inputs/src"),
    ("RattleAssembly", "logic/assembly/src"),
    ("RattleRoutines", "logic/routines/src"),
    ("RattleCallTable", None),
    ("RattleLinux", "logic/linux/calls/src"),
    ("RattleAssertions", "logic/assertions/src"),
    ("RattleTriples", "logic/triples/src"),
    ("RattleOwnership", "logic/ownership/src"),
    ("RattleSpecs", "logic/specs/src"),
    ("RattleLinuxSignatures", "logic/linux/signatures/src"),
    ("RattleDescriptions", "logic/descriptions/src"),
    ("RattleGenerated", "logic/generated/src"),
    ("RattleSep", "logic/sep/src"),
    ("RattleTypes", "logic/types/src"),
    ("RattleContracts", "logic/contracts/src"),
    ("RattleStatements", "logic/statements/src"),
    ("RattleCoroutines", "logic/coroutines/src"),
    ("RattleTyping", "logic/typing/src"),
    ("RattleFutures", "logic/futures/src"),
    ("RattleGlue", "logic/glue/src"),
    ("reals", "antt/lib/reals/src"),
    ("RattleFloats", "logic/floats/src"),
    ("RattleForeign", "logic/foreign/src"),
    ("RattleSwapping", "logic/swapping/src"),
    ("text", "antt/lib/native-text/src"),
    ("RattleChecker", "logic/checker/src"),
    ("RattleLinuxDescriptors", "logic/linux/descriptors/src"),
    ("RattleReordering", "logic/reordering/src"),
    ("RattleLinuxHost", "logic/linux/host/src"),
)


def logic_root_specs(repo, verdict):
    return {name: ("external/" + repo + "+call_table+call_table/src" if place is None
                   else "external/" + repo + "/" + place)
            for name, place in LOGIC_ROOTS if verdict or name != "RattleLinuxHost"}



def check(value, kind):
    require(kind in ("native", "consumer"), "unknown graph kind")
    graph = Graph(value)
    program = "password_test_harness" if kind == "native" else "consumer"
    app = program + ".crate"
    library_target = TEST if kind == "native" else LIB
    roles = {}
    for target in (LIB, TEST, app):
        roles[target + ".contracts"] = (target, "RattleContracts", "contracts")
        roles[target + ".theorem"] = (target, "RattleTheorem", "theorem")
        roles[target + ".rtb"] = (target, "RattleBodies", "bodies")
        if target != TEST:
            roles[target + ".typing"] = (target, "RattleTyping", "typing")
        else:
            roles[target + ".linked-theorem"] = (target, "RattleTheorem", "theorem")
    roles[program + ".verdict"] = (program, "RattleVerdict", "verdict")
    roles[program] = (program, "RattlePublish", "publish")
    # Both roots carry the normal shared and test crate actions. Only
    # the native verdict consumes the test bodies and linked theorem.
    by_name = {}
    for path, claims in graph.claims.items():
        name = leaf(path)
        if name in roles:
            require(name not in by_name and len(claims) == 1, "competing scoped output")
            by_name[name] = claims[0]
    require(set(by_name) == set(roles), "missing scoped proof or body action")
    output_dir = PurePosixPath(graph.path(by_name[program + ".verdict"][0])).parent
    require(len(output_dir.parts) == 3 and output_dir.parts[0] == "bazel-out"
            and output_dir.parts[-1] == "bin", "unexpected root output directory")

    # The independent consumer uses the exact local_path_override package
    # via its canonical external module, never a lookalike basename.
    password_repo = None
    if kind == "consumer":
        password_repo, label = scoped_external(graph.owner(by_name[LIB + ".theorem"][1]), LIB)
        require(label == "//:" + LIB, "wrong external password target")

    def directory(target):
        if password_repo and target in (LIB, TEST):
            return output_dir / "external" / password_repo
        return output_dir

    def owner(target):
        return (("@@" + password_repo) if password_repo and target in (LIB, TEST) else "") + "//:" + target

    def out_path(target, suffix):
        return str(directory(target) / (target + suffix))

    def normalize_owner(action):
        label = graph.owner(action)
        return ("@@" + label.lstrip("@")) if label.startswith("@") else label

    def producer(number, expected_mnemonic, expected_owner):
        action = graph.producer(number)
        require(action["mnemonic"] == expected_mnemonic and normalize_owner(action) == expected_owner,
                "unexpected actual producer owner or mnemonic")
        return action

    def output_side(action, number, suffix):
        path = graph.path(number) + suffix
        outputs = [int(i) for i in action["outputIds"] if graph.path(i) == path]
        require(len(outputs) == 1 and graph.producer(outputs[0]) is action,
                "missing or detached same-producer side artifact")
        return outputs[0]

    def output_set(action, number, suffixes):
        sides = {suffix: output_side(action, number, suffix) for suffix in suffixes}
        require({int(i) for i in action["outputIds"]} == {number, *sides.values()},
                "unexpected scoped action outputs")
        return sides

    def role_id(name):
        return by_name[name][0]

    def no_flag(args, name):
        require(not any(a == name or a.startswith(name + "=") for a in args), "forbidden scoped proof flag")

    def selector_ids(action, args, flag, suffix, own_output=None):
        # The only non-input word with this suffix can be the exact
        # producer's own validated --output position, never a declared input.
        allowed_offset = None
        if own_output is not None:
            require(one(args, "--output") == own_output and args.count(own_output) == 1,
                    "repeated or detached own output")
            allowed_offset = args.index("--output") + 1
            require(not graph.inputs_named(action, own_output), "producer output is its own input")
        names = values(args, flag)
        words = [(i, a) for i, a in enumerate(args) if a.endswith(suffix) and i != allowed_offset]
        require([a for _, a in words] == names and
                all(i > 0 and args[i-1] == flag for i, _ in words),
                "bare, repeated or wrong-selector artifact word")
        ids = {graph.declared(action, name) for name in names}
        require(len(ids) == len(names) and ids == paths_of(graph, graph.action_inputs(action), suffix),
                "unselected or detached declared artifact")
        return ids

    # Specs and proof inputs are original local sources, not arbitrary
    # logic roots or compiled contracts. The external package is canonical
    # only in the independent consumer root. Every selector and named word
    # must refer to the same unique source input ID, exactly once.
    local_ant_prefixes = tuple(
        prefix + folder + "/" for prefix in ("", *(
            ("external/" + password_repo + "/",) if password_repo else ()))
        for folder in ("specs", "proofs", "lemmas"))

    def local_ant_path(word):
        path = word.split("=", 1)[-1]
        return path if path.endswith(".antt") and path.startswith(local_ant_prefixes) else None

    def bind_local_ant(action, args, expected_ant, expected_spec):
        require(set(values(args, "--antt")) == expected_ant and set(values(args, "--spec")) == expected_spec,
                "wrong exact proof/spec selectors")
        scanned = [(i, word, local_ant_path(word)) for i, word in enumerate(args) if local_ant_path(word)]
        expected = {"--antt": expected_ant, "--spec": expected_spec}
        require(len(scanned) == len(expected_ant) + len(expected_spec)
                and len({word for _, word, _ in scanned}) == len(scanned)
                and all(i > 0 and args[i-1] in expected and word in expected[args[i-1]]
                        for i, word, _ in scanned), "bare, repeated or wrong-selector local AnTT word")
        named_ids = {graph.source(action, path) for _, _, path in scanned}
        declared_ids = {i for i in graph.action_inputs(action) if local_ant_path(graph.path(i))}
        require(len(named_ids) == len(scanned) and named_ids == declared_ids,
                "unselected or detached declared local AnTT source")
        return named_ids

    compiler_id, rattle_repo = None, None
    logic_ids, records, argv = {}, {}, {}
    tls_repo = None

    for name, (target, mnemonic, step) in roles.items():
        number, action = by_name[name]
        output = graph.path(number)
        require(producer(number, mnemonic, owner(target)) is action
                and output == str(directory(target) / name), "wrong scoped output directory")
        args = expanded_args(action)
        argv[name] = args
        if step == "publish":
            require({int(i) for i in action["outputIds"]} == {number}, "wrong publish outputs")
            verdict = role_id(program + ".verdict")
            inputs = graph.action_inputs(action)
            require(verdict in inputs and {i for i in inputs if leaf(graph.path(i)).endswith(".verdict")} == {verdict}
                    and args[-2:] == [graph.path(verdict), output]
                    and any('cp "$1" "$2"' in a for a in args), "publish detached from conditional verdict")
            records[name] = {"role": name, "output_id": number, "verdict_input_id": verdict}
            continue

        suffixes = (SIDE if step == "contracts" else
                    (".cache", ".axioms") if step == "verdict" else
                    (".cache",) if step != "bodies" else ())
        if step == "bodies":
            export = str(PurePosixPath(output).with_suffix(".rtg"))
            aux = [int(i) for i in action["outputIds"] if graph.path(i) == export]
            require(len(aux) == 1 and graph.producer(aux[0]) is action
                    and {int(i) for i in action["outputIds"]} == {number, aux[0]}
                    and one(args, "--export-output") == export, "detached bodies export")
            sides = {"export": aux[0]}
        else:
            sides = output_set(action, number, suffixes)
        require(len(args) >= 3 and args[1] == step and one(args, "--output") == output
                and one(args, "--crate-name") == target.split(".")[0], "wrong compiler command")
        require(not any(a.split("=", 1)[0] in FORBIDDEN or
                        a.startswith(("--tests=", "--no-fallback=")) for a in args),
                "forbidden scoped proof flag")
        require(args.count("--tests") == int(target == TEST)
                and args.count("--no-fallback") == int(step == "verdict"),
                "wrong test or fallback selection")
        require(values(args, "--axiom") == (AXIOMS if step == "verdict" else []),
                "wrong conditional axiom declaration")
        if step != "bodies":
            no_flag(args, "--codegen-interface")
        if step == "contracts":
            names = one(args, "--library-crates").split(",")
            require(len(names) == len(STD_CONTRACTS) and set(names) == STD_CONTRACTS,
                    "wrong standard library contract selection")
        else:
            no_flag(args, "--library-crates")

        compiler = graph.declared(action, args[0])
        compiler_action = graph.producer(compiler)
        repo, label = scoped_external(graph.owner(compiler_action), "rattle")
        require(label == "//:bootstrapped" and compiler_action["mnemonic"] == "Genrule"
                and args[0] == str(output_dir / "external" / repo / "rattle"),
                "wrong bootstrapped compiler producer")
        compiler_source = graph.source(compiler_action, "external/" + repo + "/build/rattle")
        if compiler_id is None:
            compiler_id, rattle_repo = compiler, repo
        require(compiler_id == compiler and rattle_repo == repo, "different scoped compiler IDs")
        record = {"role": name, "output_id": number, "side_ids": list(sides.values()),
                  "compiler_id": compiler, "compiler_source_id": compiler_source}
        if step == "bodies":
            for flag in ("--checked-logic", "--logic-hashes", "--logic", "--antt", "--spec",
                         "--contracts", "--untracked", "--bodies", "--image", "--axiom"):
                no_flag(args, flag)
        else:
            linux = step == "verdict"
            logic_id = graph.declared(action, one(args, "--checked-logic"))
            hash_id = graph.declared(action, one(args, "--logic-hashes"))
            prefix = output_dir / "external" / repo / "bazel"
            checked = "checked_linux_logic" if linux else "checked_logic"
            hashes = "linux_logic" if linux else "logic"
            require(graph.path(logic_id) == str(prefix / checked)
                    and graph.path(hash_id) == str(prefix / (hashes + ".hashes"))
                    and normalize_owner(graph.producer(hash_id)) == "@@" + repo + "//bazel:" + hashes,
                    "wrong checked logic/hash path or producer")
            logic_action = producer(logic_id, "RattleLogic", "@@" + repo + "//bazel:" + checked)
            require(graph.declared(logic_action, graph.path(hash_id)) == hash_id
                    and graph.declared(logic_action, graph.path(compiler)) == compiler,
                    "detached logic compiler/hash")
            if linux:
                base = logic_ids[False][0]
                require(graph.declared(logic_action, graph.path(base)) == base, "detached checked Linux base")
            require(logic_ids.setdefault(linux, (logic_id, hash_id)) == (logic_id, hash_id),
                    "different scoped logic IDs")
            expected_roots = logic_root_specs(repo, linux)
            require(values(args, "--logic") == [name + "=" + path for name, path in expected_roots.items()],
                    "wrong exact named logic root selection")
            direct_sources = {}
            declared = graph.action_inputs(action)
            for logic_name, root_path in expected_roots.items():
                direct = [i for i in declared if str(PurePosixPath(graph.path(i)).parent) == root_path
                          and PurePosixPath(graph.path(i)).suffix == ".antt"]
                require(direct and all(graph.source(action, graph.path(i)) == i for i in direct),
                        "missing or ambiguous pinned logic source")
                direct_sources[logic_name] = sorted(direct)
            record.update(checked_logic_id=logic_id, logic_hash_id=hash_id,
                          pinned_logic_root_count=len(expected_roots),
                          logic_source_id_binding_sha256=hashlib.sha256(
                              json.dumps(direct_sources, sort_keys=True).encode()).hexdigest())

        if step in ("contracts", "theorem", "bodies"):
            if target in (LIB, TEST):
                source_prefix = "external/" + password_repo + "/" if password_repo else ""
                root = source_prefix + "src/lib.rt"
                sources = {source_prefix + path for path in SOURCE_FILES}
                ant = {"Lib.antt=" + source_prefix + ("specs/Lib.antt" if step == "contracts" else "proofs/Lib.antt")} if step != "bodies" else set()
                spec = {"Lib.antt=" + source_prefix + "specs/Lib.antt"} if name == TEST + ".theorem" else set()
            elif kind == "native":
                prefix = "external/" + repo + "/bazel/harness/"
                root, sources, ant, spec = prefix + "plain.rt", {prefix + "plain.rt", prefix + "protocol.rt"}, set(), set()
            else:
                root, sources, ant, spec = "main.rt", {"main.rt"}, set(), set()
            require(args.count(root) == 1 and args[-1] == root, "wrong exact crate root")
            if step == "bodies":
                no_flag(args, "--untracked")
            else:
                require(args.count("--untracked") == 1 and args[-2] == "--untracked",
                        "wrong final untracked root selector")
            record["local_antt_ids"] = sorted(bind_local_ant(action, args, ant, spec))
            sources |= {a.split("=", 1)[1] for a in ant | spec}
            record["source_ids"] = sorted(graph.source(action, p) for p in sources)
            require(paths_of(graph, graph.action_inputs(action), ".rt") ==
                    {graph.source(action, p) for p in sources if p.endswith(".rt")},
                    "unexpected declared crate source")
            # Exact direct interface paths and producers, including the
            # conditional program's own library crate dependencies.
            interfaces = values(args, "--interface")
            ids = selector_ids(action, args, "--interface", ".rti")
            expected = ["core", "fang_tls_openssl", "std"] if target in (LIB, TEST) else ["core", library_target, "std"]
            require([leaf(p).removesuffix(".rti") for p in interfaces] == expected, "wrong ordered direct interfaces")
            codegen = []
            for path, crate in zip(interfaces, expected):
                i = graph.declared(action, path)
                interface = graph.producer(i)
                if crate in (LIB, TEST):
                    expected_owner, expected_path = owner(crate), out_path(crate, ".rti")
                elif crate == "fang_tls_openssl":
                    tls, label = scoped_external(graph.owner(interface), "fang_tls_openssl")
                    require(label == "//:fang_tls_openssl", "wrong TLS interface owner")
                    if tls_repo is None:
                        tls_repo = tls
                    require(tls_repo == tls, "different TLS module")
                    expected_owner, expected_path = "@@" + tls + "//:fang_tls_openssl", str(output_dir / "external" / tls / "fang_tls_openssl.rti")
                else:
                    expected_owner = "@@" + repo + "//library/" + crate + ":" + crate
                    expected_path = str(output_dir / "external" / repo / "library" / crate / (crate + ".rti"))
                require(path == expected_path and normalize_owner(interface) == expected_owner
                        and interface["mnemonic"] == "RattleInterface", "wrong actual interface producer")
                words = expanded_args(interface)
                rtc = str(PurePosixPath(path).with_suffix(".rtc"))
                side = [int(n) for n in interface["outputIds"] if graph.path(n) == rtc]
                require(len(side) == 1 and graph.producer(side[0]) is interface
                        and {int(n) for n in interface["outputIds"]} == {i, side[0]}
                        and graph.declared(interface, words[0]) == compiler_id
                        and words[1] == "interface" and one(words, "--output") == path
                        and one(words, "--codegen-output") == rtc
                        and one(words, "--crate-name") == crate.split(".")[0]
                        and words.count("--tests") == int(crate == TEST), "detached interface command")
                codegen.append(side[0])
            if step == "bodies":
                require(values(args, "--codegen-interface") == [graph.path(i) for i in codegen]
                        and selector_ids(action, args, "--codegen-interface", ".rtc") == set(codegen),
                        "wrong actual codegen-interface inputs")
                record["codegen_interface_ids"] = codegen
            record["interface_ids"] = sorted(ids)
        else:
            record["local_antt_ids"] = sorted(bind_local_ant(action, args, set(), set()))
            for flag in ("--antt", "--spec", "--untracked", "--interface"):
                no_flag(args, flag)
            require(not paths_of(graph, graph.action_inputs(action), ".rti"), "unexpected other scoped interface input")
        records[name] = record

    contract_producers = {}

    def external_location(crate):
        if crate == "fang_tls_openssl":
            require(tls_repo is not None, "missing canonical TLS repo")
            return "@@" + tls_repo + "//:fang_tls_openssl", output_dir / "external" / tls_repo
        require(crate in STD_CONTRACTS, "unexpected contract crate")
        return "@@" + rattle_repo + "//library/" + crate + ":" + crate, output_dir / "external" / rattle_repo / "library" / crate

    def contract(number):
        if number in contract_producers:
            return contract_producers[number]
        path = graph.path(number)
        crate = leaf(path).removesuffix(".contracts")
        if crate in (LIB, TEST, app):
            expected_owner, folder = owner(crate), directory(crate)
            require(role_id(crate + ".contracts") == number, "wrong exact local contract ID")
        else:
            expected_owner, folder = external_location(crate)
        action = producer(number, "RattleContracts", expected_owner)
        words = expanded_args(action)
        require(path == str(folder / (crate + ".contracts")) and words[1] == "contracts"
                and one(words, "--output") == path
                and one(words, "--crate-name") == crate.split(".")[0]
                and graph.declared(action, words[0]) == compiler_id
                and graph.declared(action, one(words, "--checked-logic")) == logic_ids[False][0]
                and graph.declared(action, one(words, "--logic-hashes")) == logic_ids[False][1],
                "detached actual contract producer")
        sides = output_set(action, number, SIDE)
        contract_producers[number] = (crate, sides)
        return crate, sides

    for name, (target, mnemonic, step) in roles.items():
        if step == "publish":
            continue
        _, action = by_name[name]
        args, inputs = argv[name], graph.action_inputs(action)
        if step in ("contracts", "theorem", "typing"):
            ids = selector_ids(action, args, "--contracts", ".contracts",
                               graph.path(role_id(name)) if step == "contracts" else None)
            expected = STD_CONTRACTS | (
                {"fang_tls_openssl"} if target in (LIB, TEST) else {library_target})
            if step == "typing":
                # Shared typing reads transitive dependency layouts and
                # contracts, unlike the direct treaty of a theorem.
                expected |= {"fang_tls_openssl"}
            if step == "theorem" and (target != TEST or name.endswith(".linked-theorem")):
                expected |= {target}
            names, sides = set(), {".below": set(), ".layouts": set(), ".records": set()}
            for number in ids:
                crate, side = contract(number)
                require(crate not in names, "competing contract crate")
                names.add(crate)
                if step == "typing":
                    sides[".layouts"].add(side[".layouts"])
                else:
                    sides[".below"].add(side[".below"])
                    if crate == target:
                        sides[".records"].add(side[".records"])
            require(names == expected, "wrong exact contract closure")
            for suffix, side_ids in sides.items():
                require(paths_of(graph, inputs, ".contracts" + suffix) == side_ids,
                        "wrong same-producer contract side input")
            require({i for i in inputs if ".contracts." in leaf(graph.path(i))} == set().union(*sides.values())
                    and not any(".contracts." in leaf(a) for a in args),
                    "unexpected private contract side input or selector")
            records[name].update(contract_ids=sorted(ids), contract_side_ids=sorted(set().union(*sides.values())))
            if step == "typing":
                theorem = role_id(target + ".theorem")
                bind_arg(graph, action, args, theorem)
                require(args[-1] == graph.path(theorem)
                        and {i for i in inputs if leaf(graph.path(i)).endswith((".theorem", ".linked-theorem", ".typing"))} == {theorem},
                        "detached shared typing theorem")
                records[name]["theorem_input_id"] = theorem
        else:
            no_flag(args, "--contracts")
            require(not any(".contracts" in leaf(graph.path(i)) for i in inputs),
                    "unexpected contract input in body or verdict")
        if step != "verdict":
            for flag in ("--bodies", "--image"):
                no_flag(args, flag)
            continue

        # Exact native or independent executable conditional verdict.
        library_proof = role_id(library_target + (".linked-theorem" if kind == "native" else ".typing"))
        own_typing = role_id(app + ".typing")
        for identifier in (library_proof, own_typing):
            bind_arg(graph, action, args, identifier)
        local_proof_ids = {i for i in inputs if leaf(graph.path(i)) in roles and
                           leaf(graph.path(i)).endswith((".theorem", ".typing", ".linked-theorem"))}
        require(local_proof_ids == {library_proof, own_typing}, "unexpected scoped verdict proof")
        image_path = one(args, "--image")
        image = graph.declared(action, image_path)
        require(image_path == str(output_dir / (program + "_image")), "wrong conditional image path")
        image_producer = graph.producer(image)
        require(normalize_owner(image_producer) == "//:" + program + "_image"
                and image_producer["mnemonic"] == "Rustc", "wrong actual conditional image producer")
        bodies = selector_ids(action, args, "--bodies", ".rtb")
        expected_body_names = STD_CONTRACTS | {"fang_tls_openssl", library_target, app}
        actual_body_names = set()
        for identifier in bodies:
            path = graph.path(identifier)
            crate = leaf(path).removesuffix(".rtb")
            require(crate not in actual_body_names, "competing body crate")
            actual_body_names.add(crate)
            if crate in (LIB, TEST, app):
                require(identifier == role_id(crate + ".rtb"), "wrong scoped bodies ID")
            else:
                expected_owner, folder = external_location(crate)
                require(path == str(folder / (crate + ".rtb")), "wrong external bodies path")
                body = producer(identifier, "RattleBodies", expected_owner)
                words = expanded_args(body)
                require(words[1] == "bodies" and one(words, "--output") == path
                        and graph.declared(body, words[0]) == compiler_id, "wrong external bodies command")
        require(actual_body_names == expected_body_names, "wrong conditional bodies closure")
        # Every theorem/typing argument must correspond to an actual
        # input, including standard and TLS. No graph claim about their
        # internals; bind only actual producer owner and matching steps.
        proof_words = [a for a in args if a.endswith((".theorem", ".linked-theorem", ".typing"))]
        proof_ids = {graph.declared(action, a) for a in proof_words}
        require(len(proof_ids) == len(proof_words)
                and proof_ids == {i for i in inputs if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))},
                "unselected or detached verdict proof inputs")
        external_names = set()
        for identifier in proof_ids - {library_proof, own_typing}:
            path = graph.path(identifier)
            crate = leaf(path).rsplit(".", 1)[0]
            expected_owner, folder = external_location(crate)
            suffix = PurePosixPath(path).suffix
            required_suffix = ".theorem" if crate in STD_CONTRACTS else ".typing"
            require(crate not in external_names and suffix == required_suffix
                    and path == str(folder / (crate + required_suffix)), "unexpected external verdict proof")
            p = producer(identifier, "RattleTyping" if suffix == ".typing" else "RattleTheorem", expected_owner)
            words = expanded_args(p)
            require(words[1] == suffix[1:] and one(words, "--output") == path
                    and graph.declared(p, words[0]) == compiler_id
                    and graph.declared(p, one(words, "--checked-logic")) == logic_ids[False][0],
                    "wrong external verdict proof command")
            if crate in STD_CONTRACTS:
                # The seven pinned standard libraries are sliced. Their
                # verdict consumes their actual untyped theorem, not typing.
                require(words.count("--sliced") == 1 and not any(w.startswith("--sliced=") for w in words),
                        "wrong pinned sliced standard-library proof")
            else:
                # TLS is unsliced. Its actual typing action must consume
                # the same-owner shared theorem and not a selected subset.
                def full_tls_proof(words):
                    require(not any(w.split("=", 1)[0] in FORBIDDEN |
                                    {"--axiom", "--no-fallback", "--tests"} for w in words),
                            "forbidden TLS proof selection")
                full_tls_proof(words)
                tls_theorem_path = str(folder / (crate + ".theorem"))
                tls_theorem_id = graph.declared(p, tls_theorem_path)
                bind_arg(graph, p, words, tls_theorem_id)
                require(words[-1] == tls_theorem_path and
                        {i for i in graph.action_inputs(p) if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))}
                        == {tls_theorem_id}, "detached TLS shared theorem")
                tls_theorem = producer(tls_theorem_id, "RattleTheorem", expected_owner)
                theorem_words = expanded_args(tls_theorem)
                full_tls_proof(theorem_words)
                require(theorem_words[1] == "theorem" and one(theorem_words, "--output") == tls_theorem_path
                        and one(theorem_words, "--crate-name") == crate
                        and graph.declared(tls_theorem, theorem_words[0]) == compiler_id
                        and graph.declared(tls_theorem, one(theorem_words, "--checked-logic")) == logic_ids[False][0]
                        and graph.declared(tls_theorem, one(theorem_words, "--logic-hashes")) == logic_ids[False][1],
                        "wrong TLS shared theorem command")
                records[name]["tls_shared_theorem_id"] = tls_theorem_id
            external_names.add(crate)
        require(external_names == STD_CONTRACTS | {"fang_tls_openssl"}, "wrong conditional theorem closure")
        records[name].update(proof_input_ids=sorted(proof_ids), body_input_ids=sorted(bodies),
                             image_input_id=image, explicit_axioms=AXIOMS, no_fallback=True,
                             declared_axiom_ledger_id=output_side(action, role_id(name), ".axioms"))
    # No raw paths, command arguments, captured environment, parameter-file
    # payloads or credentials leave this checker.
    return {"graph_kind": kind, "roles": [records[k] for k in sorted(records)],
            "contract_producers": [
                {"crate": crate, "contract_id": i, "side_ids": sides}
                for i, (crate, sides) in sorted(contract_producers.items())],
            "conditional_foreign_axioms": 11, "explicit_no_fallback": True}


def controls(value, kind, report):
    # Mutate only in-memory analysis evidence from the successful actual
    # graph; never modify its producer outputs or execute altered commands.
    # An unrelated error cannot count: the expected checker rejection must
    # be reached for each isolated edit, and the original graph rechecked.
    graph = Graph(value)
    program = "password_test_harness" if kind == "native" else "consumer"
    records = {row["role"]: row for row in report["roles"]}
    def action(role):
        return graph.producer(records[role]["output_id"])
    def refused_action(original, mutate, reason):
        snapshot = copy.deepcopy(original)
        try:
            mutate(original)
            try:
                check(value, kind)
            except AssertionError as error:
                require(str(error) == reason, "unexpected finite graph-control rejection")
                return
            raise AssertionError("malformed actual graph clone accepted")
        finally:
            original.clear()
            original.update(snapshot)
    def refused(role, mutate, reason):
        refused_action(action(role), mutate, reason)
    def arguments(action, edit):
        words = expanded_args(action)
        edit(words)
        action["arguments"], action["paramFiles"] = words, []
    theorem = LIB + ".theorem"
    verdict = program + ".verdict"
    contracts = LIB + ".contracts"
    refused(theorem, lambda a: arguments(a, lambda w: w.extend(["--unproved", "bad"])),
            "forbidden scoped proof flag")
    refused(theorem, lambda a: arguments(a, lambda w: w.extend(["--axiom", AXIOMS[0]])),
            "wrong conditional axiom declaration")
    refused(verdict, lambda a: arguments(a, lambda w: w.remove("--no-fallback")),
            "wrong test or fallback selection")
    refused(verdict, lambda a: arguments(a, lambda w: w.__delitem__(slice(w.index(AXIOMS[-1])-1, w.index(AXIOMS[-1])+1))),
            "wrong conditional axiom declaration")
    # Replace the last approved value, retaining well-formed flag syntax.
    # A missing/detached input cannot be rescued by matching filename text.
    refused(verdict, lambda a: arguments(a, lambda w: w.__setitem__(w.index(AXIOMS[0]), "unexpected::axiom")),
            "wrong conditional axiom declaration")
    refused(theorem, lambda a: arguments(a, lambda w: w.__setitem__(w.index("--logic") + 1, "wrong=external/wrong")),
            "wrong exact named logic root selection")
    refused(theorem, lambda a: arguments(a, lambda w: w.__setitem__(w.index("--untracked"), "--different")),
            "wrong final untracked root selector")
    refused(theorem, lambda a: arguments(a, lambda w: w.__setitem__(w.index("--contracts"), "--different")),
            "bare, repeated or wrong-selector artifact word")
    refused(contracts, lambda a: arguments(a, lambda w: w.insert(-2, one(w, "--output"))),
            "repeated or detached own output")
    contract_number = records[contracts]["output_id"]
    contract_cache = next(i for i in action(contracts)["outputIds"]
                          if graph.path(i) == graph.path(contract_number) + ".cache")
    refused(contracts, lambda a: a["outputIds"].remove(contract_cache),
            "missing or detached same-producer side artifact")
    refused(verdict, lambda a: arguments(a, lambda w: w.__setitem__(w.index("--bodies"), "--different")),
            "bare, repeated or wrong-selector artifact word")
    # The independent consumer resolves the canonical external package
    # from this exact shared theorem before checking each role owner.
    # Replacing its owner with the local verdict is rejected there first;
    # native uses the direct same-root owner check. Require the exact
    # first rejection for each graph, not either reason or any failure.
    owner_rejection = ("unexpected external repository" if kind == "consumer"
                       else "unexpected actual producer owner or mnemonic")
    refused(theorem, lambda a: a.__setitem__("targetId", action(verdict)["targetId"]),
            owner_rejection)
    refused(program, lambda a: arguments(a, lambda w: w.__setitem__(-2, "wrong-verdict")),
            "publish detached from conditional verdict")
    for flag in ("--only", "--trial", "--no-callees", "--records", "--mir"):
        role = verdict if flag == "--mir" else theorem
        refused(role, lambda a, f=flag: arguments(a, lambda w: w.insert(-2, f)),
                "forbidden scoped proof flag")
        refused(role, lambda a, f=flag: arguments(a, lambda w: w.insert(-2, f + "=bad")),
                "forbidden scoped proof flag")
    proof_word = one(expanded_args(action(theorem)), "--antt")
    def insert_before_root(words, extra):
        words[-2:-2] = extra
    refused(theorem, lambda a: arguments(a, lambda w: insert_before_root(w, [proof_word])),
            "bare, repeated or wrong-selector local AnTT word")
    refused(theorem, lambda a: arguments(a, lambda w: insert_before_root(w, [proof_word.split("=", 1)[1]])),
            "bare, repeated or wrong-selector local AnTT word")
    refused(theorem, lambda a: arguments(a, lambda w: insert_before_root(w, ["--other", proof_word])),
            "bare, repeated or wrong-selector local AnTT word")
    refused(theorem, lambda a: arguments(a, lambda w: insert_before_root(w, ["--antt", proof_word])),
            "repeated flag value")
    refused(theorem, lambda a: arguments(a, lambda w: w.remove("--antt")),
            "wrong exact proof/spec selectors")
    refused(theorem, lambda a: arguments(a, lambda w: w.__setitem__(w.index("--antt"), "--spec")),
            "wrong exact proof/spec selectors")
    tls_typing_id = next(i for i in records[verdict]["proof_input_ids"] if leaf(graph.path(i)) == "fang_tls_openssl.typing")
    tls_typing_action = graph.producer(tls_typing_id)
    tls_theorem_id = records[verdict]["tls_shared_theorem_id"]
    tls_theorem_action = graph.producer(tls_theorem_id)
    refused_action(tls_theorem_action,
                   lambda a: arguments(a, lambda w: w.insert(-2, "--only=partial")),
                   "forbidden TLS proof selection")
    refused_action(tls_typing_action,
                   lambda a: arguments(a, lambda w: w.remove(graph.path(tls_theorem_id))),
                   "detached or repeated exact producer input")
    standard_id = next(i for i in records[verdict]["proof_input_ids"] if leaf(graph.path(i)) == "core.theorem")
    refused_action(graph.producer(standard_id), lambda a: arguments(a, lambda w: w.remove("--sliced")),
                   "wrong pinned sliced standard-library proof")
    # In a selected theorem, detach one exact source from its full action
    # dep-set closure rather than altering a name in an argument.
    original = action(theorem)
    source = next(i for i in records[theorem]["source_ids"] if leaf(graph.path(i)) == "queue_policy.rt")
    local_proof = next(i for i in records[theorem]["local_antt_ids"] if leaf(graph.path(i)) == "Lib.antt")
    fresh_id = max(int(d["id"]) for d in value["depSetOfFiles"]) + 1
    original_dep_ids = original["inputDepSetIds"]
    for detached in (source, local_proof):
        changed = {"id": fresh_id, "directArtifactIds": sorted(graph.action_inputs(original) - {detached})}
        value["depSetOfFiles"].append(changed)
        original["inputDepSetIds"] = [fresh_id]
        try:
            try:
                check(value, kind)
            except AssertionError as error:
                require(str(error) == "missing or competing exact declared input",
                        "unexpected source-input control rejection")
            else:
                raise AssertionError("detached source input accepted")
        finally:
            original["inputDepSetIds"] = original_dep_ids
            value["depSetOfFiles"].pop()
    # Add an actual unselected local spec ID from the producer's action:
    # the selected shared theorem is not a nonlinked theorem.
    local_spec_id = next(i for i in records[contracts]["local_antt_ids"]
                         if "/specs/" in "/" + graph.path(i))
    require(local_spec_id not in graph.action_inputs(original), "unexpected original local spec input")
    value["depSetOfFiles"].append({"id": fresh_id, "directArtifactIds": sorted(graph.action_inputs(original) | {local_spec_id})})
    original["inputDepSetIds"] = [fresh_id]
    try:
        try:
            check(value, kind)
        except AssertionError as error:
            require(str(error) == "unselected or detached declared local AnTT source",
                    "unexpected unselected local AnTT control rejection")
        else:
            raise AssertionError("unselected local AnTT source accepted")
    finally:
        original["inputDepSetIds"] = original_dep_ids
        value["depSetOfFiles"].pop()
    # Substitute the real TLS theorem for its typing output in the
    # verdict, with both its declared ID and argument altered consistently.
    # This still must not satisfy the unsliced TLS dependency.
    original_verdict = action(verdict)
    saved = copy.deepcopy(original_verdict)
    value["depSetOfFiles"].append({"id": fresh_id, "directArtifactIds": sorted(
        (graph.action_inputs(original_verdict) - {tls_typing_id}) | {tls_theorem_id})})
    original_verdict["inputDepSetIds"] = [fresh_id]
    arguments(original_verdict, lambda w: w.__setitem__(w.index(graph.path(tls_typing_id)), graph.path(tls_theorem_id)))
    try:
        try:
            check(value, kind)
        except AssertionError as error:
            require(str(error) == "unexpected external verdict proof", "unexpected wrong TLS theorem control rejection")
        else:
            raise AssertionError("sliced proof substituted for actual unsliced TLS typing")
    finally:
        original_verdict.clear()
        original_verdict.update(saved)
        value["depSetOfFiles"].pop()
    require(check(value, kind) == report, "graph controls failed to restore exact graph")
    return 36


# Exact prior verified #515 independent provider-run ledger signatures.
# The same eleven foreign declarations must remain unchanged, including
# their types, and the conditional verdict's explicit trust boundaries.
LEDGER_HEADER = "this verdict is conditional: the program's MIR keeps `main`'s contract if these axioms hold"
LEDGER_FOOTER = ["Each also says that what it gives is valid at its type, and that it doesn't exit unless it is unconfined.","No theorem covers the executable. It also trusts the backend, the link, libc and all other code in the image."]
LEDGER_BLOCKS = [
    [
        "axiom fang_tls_openssl::ffi::fang_tls_open, of the symbol `fang_tls_open`",
        "    // Its type is `fn(i32, core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, u64, &'2 mut i32) -> u64`.",
        "    pub safe fn fang_tls_open(fd: i32, identity: &[u8], ca_file: &[u8], timeout_ms: u64, error: &mut i32) -> u64;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_tls_read, of the symbol `fang_tls_read`",
        "    // Its type is `fn(u64, core::slice::MutSlice<'0, u8>, u64) -> i32`.",
        "    pub safe fn fang_tls_read(handle: u64, data: &mut [u8], timeout_ms: u64) -> i32;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_tls_write, of the symbol `fang_tls_write`",
        "    // Its type is `fn(u64, core::slice::RefSlice<'0, u8>, u64) -> i32`.",
        "    pub safe fn fang_tls_write(handle: u64, data: &[u8], timeout_ms: u64) -> i32;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_tls_close, of the symbol `fang_tls_close`",
        "    // Its type is `fn(u64) -> ()`.",
        "    pub safe fn fang_tls_close(handle: u64);"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_sha256, of the symbol `fang_crypto_sha256`",
        "    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::MutSlice<'1, u8>) -> bool`.",
        "    pub safe fn fang_crypto_sha256(data: &[u8], output: &mut [u8]) -> bool;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_hmac_sha256, of the symbol `fang_crypto_hmac_sha256`",
        "    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, core::slice::MutSlice<'2, u8>) -> bool`.",
        "    pub safe fn fang_crypto_hmac_sha256(key: &[u8], data: &[u8], output: &mut [u8]) -> bool;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_pbkdf2_sha256, of the symbol `fang_crypto_pbkdf2_sha256`",
        "    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, u32, core::slice::MutSlice<'2, u8>) -> bool`.",
        "    pub safe fn fang_crypto_pbkdf2_sha256(password: &[u8], salt: &[u8], iterations: u32, output: &mut [u8]) -> bool;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_random_fill, of the symbol `fang_crypto_random_fill`",
        "    // Its type is `fn(core::slice::MutSlice<'0, u8>) -> bool`.",
        "    pub safe fn fang_crypto_random_fill(output: &mut [u8]) -> bool;"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_cleanse, of the symbol `fang_crypto_cleanse`",
        "    // Its type is `fn(core::slice::MutSlice<'0, u8>) -> ()`.",
        "    pub safe fn fang_crypto_cleanse(data: &mut [u8]);"
    ],
    [
        "axiom fang_tls_openssl::ffi::fang_crypto_constant_time_eq, of the symbol `fang_crypto_constant_time_eq`",
        "    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>) -> bool`.",
        "    pub safe fn fang_crypto_constant_time_eq(a: &[u8], b: &[u8]) -> bool;"
    ],
    [
        "axiom fang_password::ffi::fang_password_argon2id_atuin, of the symbol `fang_password_argon2id_atuin`",
        "    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, core::slice::MutSlice<'2, u8>) -> u32`.",
        "    pub safe fn fang_password_argon2id_atuin(password: &[u8], salt: &[u8], output: &mut [u8]) -> u32;"
    ]
]

def verify_ledger(text):
    lines = [line for line in text.splitlines() if line.strip()]
    require(len(lines) == 1 + 3 * len(AXIOMS) + len(LEDGER_FOOTER)
            and lines[0] == LEDGER_HEADER and lines[-2:] == LEDGER_FOOTER,
            "conditional ledger header, footer or line count mismatch")
    blocks = [lines[i:i+3] for i in range(1, len(lines)-2, 3)]
    require(sorted(blocks) == sorted(LEDGER_BLOCKS), "conditional ledger declaration or type mismatch")

def ledger_controls():
    lines = [LEDGER_HEADER] + [line for block in LEDGER_BLOCKS for line in block] + LEDGER_FOOTER
    verify_ledger("\n".join(lines))
    variants = [lines[1:], lines[:-1], lines + ["unexpected"],
                lines[:1] + lines[1:4] + lines[1:],
                lines[:2] + ["    // Its type is changed."] + lines[3:]]
    for bad in variants:
        try:
            verify_ledger("\n".join(bad))
        except AssertionError:
            continue
        raise AssertionError("malformed conditional axiom ledger accepted")
    return len(variants)


def main():
    if len(sys.argv) != 9:
        raise SystemExit("usage: check_proof_graph.py KIND MODE ACTIONS.json BAZEL_BIN RECORD.json HEAD PR_BASE RATTLE_PIN")
    kind, mode, action_path, bin_path, report_path, head, base, pin = sys.argv[1:]
    require(mode in ("isolated", "system") and re.fullmatch(r"[0-9a-f]{40}", head)
            and (not base or re.fullmatch(r"[0-9a-f]{40}", base))
            and pin == "3237c1496bb7566637d2bacf51c67d8c984d4e56", "wrong exact revision/provider association")
    raw = Path(action_path).read_bytes()
    value = json.loads(raw)
    record = check(value, kind)
    control_count = controls(value, kind, record)
    program = "password_test_harness" if kind == "native" else "consumer"
    root = Path(bin_path)
    ledger = root / (program + ".verdict.axioms")
    require(ledger.is_file() and not ledger.is_symlink() and ledger.stat().st_size > 0,
            "missing exact conditional foreign axiom ledger")
    verify_ledger(ledger.read_text(encoding="utf-8"))
    ledger_control_count = ledger_controls()
    verdict, published = root / (program + ".verdict"), root / program
    require(verdict.is_file() and published.is_file()
            and not verdict.is_symlink() and not published.is_symlink(), "missing conditional published files")
    def digest(path):
        with path.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    binary_digest = digest(verdict)
    require(binary_digest == digest(published), "published executable differs from exact verdict")
    record.update(provider=mode, head=head, base=base or None, rattle_commit=pin,
                  bazel_version="9.3.1", raw_graph_sha256=hashlib.sha256(raw).hexdigest(),
                  finite_actual_graph_controls=control_count,
                  finite_ledger_controls=ledger_control_count,
                  verified_ledger_sha256=digest(ledger), verified_published_sha256=binary_digest)
    Path(report_path).write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("Exact conditional proof/source/body/publish graph and ledger verified; isolated malformed analysis controls rejected")


if __name__ == "__main__":
    main()
