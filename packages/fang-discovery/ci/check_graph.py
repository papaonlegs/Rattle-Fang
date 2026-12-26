"""Hosted-only exact action-graph and materialized executable admission.

No raw graph arguments are retained. The immutable standard library is
bound as a dependency (including its pinned exclusions), not newly proved.
Evidence is for a trusted isolated GitHub-hosted runner and pinned toolchain;
it is not a defense against concurrent hostile filesystem or graph writers.
"""
import collections
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

_spec = importlib.util.spec_from_file_location("discovery_pins", Path(__file__).with_name("pins.py"))
pins = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pins)

RATTLE = "external/rattle+"
COMPILER_SETUP = "external/bazel_tools/tools/genrule/genrule-setup.sh"
MALLOC = {"GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}
GENRULE = {"PATH": "/bin:/usr/bin:/usr/local/bin"}
BUILD_PATH = re.compile(r"bazel-out/[A-Za-z0-9._+-]+/bin")
SAFE_PATH = re.compile(r"[A-Za-z0-9_.+/-]+")
LOCAL = ("src/lib.rt", "src/policy.rt", "src/tests.rt")
STD = ("core", "os", "access", "global", "alloc", "heap", "std")
OWNER = {"native": ("discovery_test_harness", "discovery_test_io_harness"),
         "consumer": ("discovery_fixture",)}
TEST_NAMES = tuple("fang_discovery::tests::" + name for name in (
    "explicit_capacity_and_identity_bounds",
    "ipv4_numerical_policy_boundaries",
    "ipv6_exact_prefix_policy_boundaries",
    "exact_duplicate_precedence_and_no_partial_insert",
    "unknown_never_selects_and_updates_only_named_entry",
    "ready_round_robin_skips_and_preserves_failed_cursor",
    "append_retains_existing_cursor_and_returns_a_copy",
    "maximum_membership_all_unready_and_last_ready",
))


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def digest(words):
    h = hashlib.sha256()
    for word in words:
        h.update(word.encode("utf-8") + b"\0")
    return h.hexdigest()


def json_digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def indexed(rows, read=lambda x: x):
    result = {}
    for row in rows:
        number = int(row["id"])
        require(number > 0 and number not in result, "duplicate graph identifier")
        result[number] = read(row)
    return result


class Graph:
    def __init__(self, value):
        self.actions = value["actions"]
        self.targets = indexed(value["targets"], lambda x: x["label"])
        fragments = indexed(value["pathFragments"])
        artifacts = indexed(value["artifacts"])
        self.kinds = {i: row.get("isTreeArtifact", False) for i, row in artifacts.items()}
        require(all(type(kind) is bool for kind in self.kinds.values()), "malformed graph artifact kind")
        self.deps = indexed(value.get("depSetOfFiles", []))
        resolved = {}

        def resolve(number):
            pending = []
            while number and number not in resolved:
                require(number not in pending and number in fragments, "cyclic or unknown artifact path")
                pending.append(number)
                number = int(fragments[number].get("parentId", 0))
            result = resolved[number] if number else ""
            for item in reversed(pending):
                result = (result + "/" if result else "") + fragments[item]["label"]
                require(SAFE_PATH.fullmatch(result) and ".." not in result.split("/")
                        and not result.startswith("/"), "invalid graph path")
                resolved[item] = result
            return result
        self.paths = {i: resolve(int(row["pathFragmentId"])) for i, row in artifacts.items()}
        self.ids = collections.defaultdict(list)
        self.makers = collections.defaultdict(list)
        for i, path in self.paths.items():
            self.ids[path].append(i)
        for action in self.actions:
            for i in action.get("outputIds", []):
                self.makers[int(i)].append(action)

    def id(self, path):
        ids = self.ids.get(path, [])
        require(len(ids) == 1, "missing or repeated exact artifact")
        return ids[0]

    def owner(self, action):
        label = self.targets[int(action["targetId"])]
        return "@@" + label.lstrip("@") if label.startswith("@") else label

    def inputs(self, action):
        found, seen, active = set(), set(), set()
        def visit(number):
            require(number in self.deps and number not in active, "cyclic or unknown action input set")
            if number in seen:
                return
            active.add(number)
            row = self.deps[number]
            found.update(int(x) for x in row.get("directArtifactIds", []))
            for child in row.get("transitiveDepSetIds", []):
                visit(int(child))
            active.remove(number)
            seen.add(number)
        for number in action.get("inputDepSetIds", []):
            visit(int(number))
        require(found <= self.paths.keys(), "unknown action input artifact")
        return found

    def args(self, action):
        params, used = {}, set()
        for row in action.get("paramFiles", []):
            path = row["execPath"]
            require(path not in params, "repeated parameter file")
            params[path] = row["arguments"]
        def walk(words, active):
            for word in words:
                if word.startswith("@"):
                    name = word[1:]
                    require(name in params and name not in active, "unresolved or cyclic parameter file")
                    used.add(name)
                    yield from walk(params[name], active | {name})
                else:
                    yield word
        out = list(walk(action.get("arguments", []), set()))
        require(used == set(params), "unused parameter file")
        return out

    def source(self, path):
        i = self.id(path)
        require(not self.makers.get(i), "source has a producer")
        require(not self.kinds[i], "wrong selected source artifact kind")
        return i

    def product(self, primary, owner, mnemonic, outputs, trees=()):
        i = self.id(primary)
        relative = re.fullmatch(r"bazel-out/[^/]+/bin/(.+)", primary)
        require(relative is not None, "invalid configured output path")
        candidates = [p for p in self.paths.values()
                      if (m := re.fullmatch(r"bazel-out/[^/]+/bin/(.+)", p)) and m[1] == relative[1]]
        require(candidates == [primary], "competing configured output")
        makers = self.makers.get(i, [])
        require(len(makers) == 1, "missing or competing producer")
        a = makers[0]
        require(self.owner(a) == owner and a["mnemonic"] == mnemonic, "wrong exact producer owner/kind")
        want = {self.id(x) for x in outputs}
        have = [int(x) for x in a["outputIds"]]
        require(len(have) == len(want) and set(have) == want and i in want,
                "wrong complete output family")
        tree_ids = {self.id(x) for x in trees}
        require(tree_ids <= want and {x for x in want if self.kinds[x]} == tree_ids,
                "wrong selected product artifact kind")
        require(all(self.makers[x] == [a] for x in want) and not want.intersection(self.inputs(a)),
                "competing or self-input output producer")
        return a, i

    def exact(self, action, words, paths, env):
        require(self.args(action) == words, "wrong exact ordered action command")
        require(self.inputs(action) == {self.id(x) for x in paths}, "wrong complete action input closure")
        items = action.get("environmentVariables", [])
        require(isinstance(items, list) and all(set(x) == {"key", "value"} for x in items)
                and len({x["key"] for x in items}) == len(items)
                and {x["key"]: x["value"] for x in items} == env,
                "wrong exact action environment")

    def record(self, action, identifier):
        inputs = self.inputs(action)
        outputs = [int(x) for x in action["outputIds"]]
        return {"owner": self.owner(action), "mnemonic": action["mnemonic"],
                "output": self.paths[identifier], "id": identifier,
                "argv_sha256": json_digest(self.args(action)),
                "inputs": {self.paths[x]: x for x in sorted(inputs)},
                "outputs": {self.paths[x]: x for x in outputs},
                "tree_inputs": sorted(self.paths[x] for x in inputs if self.kinds[x]),
                "tree_outputs": sorted(self.paths[x] for x in outputs if self.kinds[x])}


def selectors(argv, flag):
    values = []
    for i, word in enumerate(argv):
        if word == flag:
            require(i + 1 < len(argv), "flag without value")
            values.append(argv[i + 1])
    return values


def pairs(flag, values):
    return [word for value in values for word in (flag, value)]


def closure(crate):
    result = []
    for name in pins.STD_DIRECT[crate]:
        for item in (*closure(name), name):
            if item not in result:
                result.append(item)
    return result


class Checker:
    def __init__(self, value, mode):
        self.graph = Graph(value)
        self.mode = mode
        g = self.graph
        candidates = [p for p in g.paths.values() if p.endswith("/" + OWNER[mode][0] + ".verdict")
                      and BUILD_PATH.fullmatch(p.rsplit("/", 1)[0])]
        require(len(candidates) == 1, "missing configured verdict root")
        self.directory = candidates[0].rsplit("/", 1)[0]
        self.compiler = self.directory + "/" + RATTLE + "/rattle"
        self.records = {}
        self.roles = {}
        self.logic = {}
        self.std_sources = {}
        self.checked = set()

    def register(self, role, owner, folder, root, direct, source_paths, proof_paths=(),
                 tested=False, shared=False, io=False, standard=False):
        self.roles[role] = dict(owner=owner, folder=folder, root=root, direct=direct,
            sources=source_paths, proofs=proof_paths, tested=tested,
            shared=shared, io=io, standard=standard)

    def out(self, role, suffix):
        r = self.roles[role]
        return self.directory + "/" + (r["folder"] + "/" if r["folder"] else "") + role + suffix

    def own(self, role, suffix, mnemonic, sides=()):
        primary = self.out(role, suffix)
        a, i = self.graph.product(primary, self.roles[role]["owner"], mnemonic,
                                  [primary, *(primary + side for side in sides)],
                                  trees=[primary + side for side in sides if side == ".cache"])
        # Product already checked the complete exact sibling family, each
        # producer identity and every regular/tree role. Closure must account
        # for all these outputs, not just the primary selected by this step.
        self.checked.update([primary, *(primary + side for side in sides)])
        return a, i

    def role_record(self, a, i):
        self.records[self.graph.paths[i]] = self.graph.record(a, i)

    def bind_tools(self):
        g, directory = self.graph, self.directory
        a, i = g.product(self.compiler, "@@rattle+//:bootstrapped", "Genrule", [self.compiler])
        build = RATTLE + "/build/rattle"
        for path in (build, COMPILER_SETUP):
            g.source(path)
        g.exact(a, ["/bin/bash", "-c", "source " + COMPILER_SETUP + "; cp " + build + " " + self.compiler],
                [build, COMPILER_SETUP], GENRULE)
        self.role_record(a, i)
        base = directory + "/" + RATTLE + "/bazel/"
        script = RATTLE + "/bazel/hash_library.sh"
        g.source(script)
        roots = [(n, "external/rattle++call_table+call_table/src" if place is None else RATTLE + "/" + place)
                 for n, place in pins.LOGIC_ROOTS]
        cumulative, all_sources = [], set()
        previous = None
        for label, lo, hi, count in (("compiler_logic", 0, 16, 494), ("stated_logic", 16, 37, 1511),
                                     ("logic", 37, 41, 1749), ("linux_logic", 41, 42, 1759)):
            output = base + label + ".hashes"
            a, i = g.product(output, "@@rattle+//bazel:" + label, "Action", [output])
            # Pinned logic.bzl run_shell uses the default Action mnemonic.
            args = g.args(a)
            header = "set -e\nexec > " + output + "\n"
            require(len(args) == 3 and args[:2] == ["/bin/bash", "-c"] and args[2].startswith(header),
                    "wrong exact logical hash action shell")
            lines = args[2][len(header):].split("\n")
            expected = []
            inputs = {script}
            if previous is not None:
                expected.append("cat " + previous)
                inputs.add(previous)
            require(lines[:len(expected)] == expected and len(lines) - len(expected) == hi - lo,
                    "wrong exact logical hash predecessor/root count")
            for line, (name, place) in zip(lines[len(expected):], roots[lo:hi]):
                prefix = "bash " + script + " " + name + " '" + place + "' "
                require(line.startswith(prefix), "wrong exact named logical hash root")
                rel = line.removeprefix(prefix).split(" ")
                require(len(rel) == len(set(rel)) and all(re.fullmatch(r"[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*\.antt", x)
                        for x in rel) and (len(rel), digest(rel)) == pins.LOGIC_PINS[name],
                        "wrong exact pinned logical root source inventory")
                paths = {place + "/" + x for x in rel}
                require(not all_sources.intersection(paths), "repeated logical source")
                for path in paths:
                    g.source(path)
                all_sources.update(paths)
                inputs.update(paths)
                expected.append(prefix + " ".join(rel))
                cumulative.append(name + "=" + place)
            require(len(all_sources) == count, "wrong exact logical cumulative source count")
            g.exact(a, ["/bin/bash", "-c", header + "\n".join(expected)], inputs, {})
            self.role_record(a, i)
            previous = output
            if label in ("logic", "linux_logic"):
                self.logic[label == "linux_logic"] = (output, list(cumulative), set(all_sources))
        for linux in (False, True):
            hashfile, roots, sources = self.logic[linux]
            label = "checked_linux_logic" if linux else "checked_logic"
            path = base + label
            a, i = g.product(path, "@@rattle+//bazel:" + label, "RattleLogic", [path], trees=[path])
            lines = ["set -e"]
            inputs = sources | {self.compiler, hashfile}
            if linux:
                core = base + "checked_logic"
                lines += ["cp -RL " + core + "/. " + path, "chmod -R u+w " + path]
                inputs.add(core)
            lines.append('exec ' + self.compiler + ' "$@"')
            words = ["/bin/bash", "-c", "\n".join(lines), "", "logic", "--crate-name", label,
                     "--output", path, "--threads", "12", "--logic-hashes", hashfile, *pairs("--logic", roots)]
            g.exact(a, words, inputs, MALLOC)
            self.role_record(a, i)
            self.logic[linux] = (hashfile, path, roots, sources)

    def role_sources(self, role, action):
        g, r = self.graph, self.roles[role]
        if r["standard"]:
            prefix = r["folder"] + "/src/"
            rel = sorted(g.paths[i].removeprefix(prefix) for i in g.inputs(action)
                         if g.paths[i].startswith(prefix))
            require(len(rel) == len(set(rel)) and (len(rel), digest(rel)) == pins.STD_SOURCE_PINS[role],
                    "wrong exact pinned standard source inventory")
            paths = tuple(prefix + x for x in rel)
            require(self.std_sources.setdefault(role, paths) == paths, "different standard source inventory")
        else:
            paths = r["sources"]
        require(r["root"] in paths, "missing crate root")
        for path in paths:
            g.source(path)
        return list(paths)

    def role_interfaces(self, role, with_codegen):
        direct = self.roles[role]["direct"]
        rtis = [self.out(x, ".rti") for x in direct]
        rtcs = [self.out(x, ".rtc") for x in direct] if with_codegen else []
        return rtis, rtcs

    def compile_role(self, role, step):
        g, r = self.graph, self.roles[role]
        suffix, mnemonic, side, flag = {
            "interface": (".rti", "RattleInterface", ".rtc", "--codegen-output"),
            "bodies": (".rtb", "RattleBodies", ".rtg", "--export-output"),
            "test-list": (".test-list", "RattleTestList", None, None),
        }[step]
        primary = self.out(role, suffix)
        outputs = [primary] + ([] if side is None else [self.out(role, side)])
        a, i = g.product(primary, r["owner"], mnemonic, outputs)
        self.checked.update(outputs)
        sources = self.role_sources(role, a)
        rtis, rtcs = self.role_interfaces(role, True)
        words = [self.compiler, step, "--crate-name", role.split(".")[0]]
        if r["standard"]:
            words += ["--library-crates", role]
        if r["tested"]:
            words += ["--tests"]
        words += ["--threads", "1", "--output", primary, *pairs("--interface", rtis),
                  *pairs("--codegen-interface", rtcs)]
        if side is not None:
            words += [flag, self.out(role, side)]
        words += [r["root"]]
        g.exact(a, words, [self.compiler, *sources, *rtis, *rtcs], MALLOC)
        self.role_record(a, i)

    def proof_opts(self, role, step, action, linked):
        r, g = self.roles[role], self.graph
        if r["standard"]:
            words = selectors(g.args(action), "--antt")
            rows, paths = [], []
            prefix = r["folder"] + "/"
            for word in words:
                name, sep, path = word.partition("=")
                require(sep and path.startswith(prefix) and path.endswith(".antt"),
                        "wrong standard named selector shape")
                relative = path.removeprefix(prefix)
                if step == "contracts" and relative.startswith("specs/"):
                    expected = relative.removeprefix("specs/")
                elif step == "contracts" and relative.startswith("lemmas/"):
                    expected = "Lemmas/" + relative.removeprefix("lemmas/")
                elif step == "contracts" and (relative == "proofs/Impls.antt" or relative.startswith("proofs/Impls/")):
                    expected = "../" + relative
                elif step == "theorem" and relative.startswith("proofs/"):
                    expected = relative.removeprefix("proofs/")
                else:
                    raise AssertionError("wrong standard named selector folder")
                require(name == expected, "wrong standard named selector name")
                rows.append("\t".join(("--antt", name, relative)))
                paths.append(path)
            require(len(rows) == len(set(rows)) and (len(rows), json_digest(sorted(rows)))
                    == pins.STD_NAMED[role][step], "wrong exact pinned standard named inventory")
            # No lemmas folder in the selected standard crates; proofs/Impls
            # follow specs rather than being interleaved by name.
            ordered = sorted(paths, key=lambda x: ("/proofs/" in x, x))
            require(paths == ordered, "wrong ordered standard named selector inventory")
            for path in paths:
                g.source(path)
            opts = [] if step == "contracts" else pairs("--unproved-module", pins.STD_UNPROVED.get(role, ()))
            opts += pairs("--antt", words)
            if step == "theorem":
                opts += ["--sliced"]
            return opts, paths
        # The independent package has no source specs or Impls proofs, only
        # its own exact tactic file. Harness proof is an external pinned file.
        paths = list(r["proofs"]) if step == "theorem" else []
        named = [path.rsplit("/proofs/", 1)[-1] if "/proofs/" in path else path.removeprefix("proofs/")
                 for path in paths]
        for path in paths:
            g.source(path)
        opts = pairs("--antt", [name + "=" + path for name, path in zip(named, paths)])
        if step == "theorem" and r["io"] and not linked:
            opts += pairs("--if-io-tests", self.role_interfaces(role, False)[0])
        return opts, paths

    def proof_role(self, role, step, linked=False):
        g, r = self.graph, self.roles[role]
        suffix = ".linked-theorem" if linked else "." + step
        sides = (".below", ".records", ".layouts", ".cache") if step == "contracts" else (".cache",)
        a, i = self.own(role, suffix, "RattleTheorem" if linked else "Rattle" + step.title(), sides)
        output = g.paths[i]
        hashfile, checked, roots, logic_sources = self.logic[False]
        words = [self.compiler, step, "--crate-name", role.split(".")[0]]
        libs = closure(role) if r["standard"] else list(STD)
        selection = (libs if step == "contracts" else []) + ([role] if r["standard"] else [])
        if selection:
            words += ["--library-crates", ",".join(selection)]
        if r["tested"]:
            words += ["--tests"]
        words += ["--output", output, "--threads", "12", "--logic-hashes", hashfile,
                  *pairs("--logic", roots), "--checked-logic", checked]
        if r["standard"] and role in pins.STD_DEPTH and step in ("contracts", "theorem"):
            words += ["--max-type-depth", str(pins.STD_DEPTH[role])]
        inputs = {self.compiler, hashfile, checked} | logic_sources
        if r["standard"]:
            own_deps = libs
        else:
            own_deps = libs + [x for x in r["direct"] if x not in STD]
        if step == "typing":
            # Shared typing consumes a theorem plus all dependency layout
            # contracts, not the crate source or its own contract.
            words += pairs("--contracts", [self.out(x, ".contracts") for x in own_deps])
            theorem = self.out(role, ".theorem")
            words += [theorem]
            if r["standard"]:
                words += ["--sliced"]
            inputs.update([theorem, *(self.out(x, ".contracts") for x in own_deps),
                           *(self.out(x, ".contracts.layouts") for x in own_deps)])
        else:
            sources = self.role_sources(role, a)
            codegen = r["standard"] and role in pins.STD_CONST_EVAL
            rtis, rtcs = self.role_interfaces(role, codegen)
            own_contract = step == "theorem" and (r["shared"] or linked)
            contracts = own_deps + ([role] if own_contract else [])
            paths = [self.out(x, ".contracts") for x in contracts]
            words += pairs("--interface", rtis) + pairs("--codegen-interface", rtcs) + pairs("--contracts", paths)
            opts, antt = self.proof_opts(role, step, a, linked)
            words += opts + ["--untracked", r["root"]]
            inputs.update([*sources, *rtis, *rtcs, *paths, *antt,
                           *(path + ".below" for path in paths)])
            if own_contract:
                inputs.add(self.out(role, ".contracts.records"))
        g.exact(a, words, inputs, MALLOC)
        self.role_record(a, i)

    def verdict(self, role, library):
        g, r = self.graph, self.roles[role]
        a, i = self.own(role, ".verdict", "RattleVerdict", (".cache",))
        output = g.paths[i]
        hashfile, checked, roots, logic_sources = self.logic[True]
        bodies = [self.out(x, ".rtb") for x in (*STD, library, role)]
        theorems = [self.out(x, ".theorem") for x in STD]
        theorems += [self.out(library, ".linked-theorem" if self.mode == "native" else ".typing"),
                     self.out(role, ".theorem")]
        ifaces = self.role_interfaces(role, False)[0] if r["io"] else []
        words = [self.compiler, "verdict", "--crate-name", role, "--output", output, "--threads", "12",
                 "--logic-hashes", hashfile, *pairs("--logic", roots), "--checked-logic", checked,
                 "--no-fallback", *pairs("--if-io-tests", ifaces),
                 *pairs("--bodies", bodies), *theorems]
        g.exact(a, words, {self.compiler, hashfile, checked, *logic_sources, *bodies, *theorems, *ifaces}, MALLOC)
        self.role_record(a, i)
        publish = self.out(role, "")
        a, i = g.product(publish, r["owner"], "RattlePublish", [publish])
        require(int(a["targetId"]) == int(g.makers[g.id(output)][0]["targetId"]), "wrong configured publisher owner")
        g.exact(a, ["/bin/bash", "-c", 'cp "$1" "$2"', "", output, publish], [output], {})
        self.role_record(a, i)
        require(not g.ids.get(output + ".axioms"), "unexpected declared axiom ledger")

    def optional_role(self, role, suffix, action):
        if self.graph.ids.get(self.out(role, suffix)):
            action()

    def run(self):
        for std in STD:
            folder = RATTLE + "/library/" + std
            self.register(std, "@@rattle+//library/" + std + ":" + std, folder,
                          folder + "/src/lib.rt", pins.STD_DIRECT[std], (), shared=True, standard=True)
        for std in STD:
            self.compile_role(std, "interface")
            self.compile_role(std, "bodies")
            self.proof_role(std, "contracts")
            self.proof_role(std, "theorem")
            self.optional_role(std, ".typing", lambda std=std: self.proof_role(std, "typing"))
        if self.mode == "native":
            self.register("fang_discovery", "//:fang_discovery", "", "src/lib.rt", ("core", "std"), LOCAL,
                          ("proofs/Lib.antt",), shared=True)
            self.register("fang_discovery.tests", "//:fang_discovery.tests", "", "src/lib.rt", ("core", "std"), LOCAL,
                          ("proofs/Lib.antt",), tested=True)
            self.compile_role("fang_discovery", "interface")
            self.compile_role("fang_discovery", "bodies")
            self.proof_role("fang_discovery", "contracts")
            self.proof_role("fang_discovery", "theorem")
            self.proof_role("fang_discovery", "typing")
            self.compile_role("fang_discovery.tests", "interface")
            self.compile_role("fang_discovery.tests", "bodies")
            self.compile_role("fang_discovery.tests", "test-list")
            self.proof_role("fang_discovery.tests", "contracts")
            self.proof_role("fang_discovery.tests", "theorem")
            self.proof_role("fang_discovery.tests", "theorem", linked=True)
            lib = "fang_discovery.tests"
            for role, filename, io in (("discovery_test_harness", "plain.rt", False),
                                       ("discovery_test_io_harness", "with_io.rt", True)):
                root = RATTLE + "/bazel/harness/" + filename
                named = (RATTLE + "/bazel/harness/proofs/Lib.antt",) if io else ()
                sources = (root, RATTLE + "/bazel/harness/protocol.rt")
                self.register(role, "//:" + role, "", root, ("core", lib, "std"), sources, named, io=io)
                tests = role + ".tests"
                self.register(tests, "//:" + tests, "", root, ("core", lib, "std"), sources, named,
                              tested=True, io=io)
                self.compile_role(role, "bodies")
                self.optional_role(role, ".rti", lambda role=role: self.compile_role(role, "interface"))
                self.proof_role(role, "theorem")
                self.optional_role(tests, ".theorem", lambda tests=tests: self.proof_role(tests, "theorem"))
                self.verdict(role, lib)
            self.graph.source(RATTLE + "/bazel/run_tests.sh")
            runner = self.directory + "/discovery_test.sh"
            a, i = self.graph.product(runner, "//:discovery_test", "FileWrite", [runner])
            require(not self.graph.inputs(a), "unexpected test launcher input")
            self.role_record(a, i)
        else:
            folder = "external/fang_discovery+"
            root = folder + "/src/lib.rt"
            lib = "fang_discovery"
            self.register(lib, "@@fang_discovery+//:fang_discovery", folder, root, ("core", "std"),
                          tuple(folder + "/" + x for x in LOCAL),
                          (folder + "/proofs/Lib.antt",), shared=True)
            tested_lib = lib + ".tests"
            self.register(tested_lib, "@@fang_discovery+//:" + tested_lib, folder, root, ("core", "std"),
                          tuple(folder + "/" + x for x in LOCAL),
                          (folder + "/proofs/Lib.antt",), tested=True)
            self.proof_role(tested_lib, "theorem")
            self.compile_role(lib, "interface")
            self.compile_role(lib, "bodies")
            self.proof_role(lib, "contracts")
            self.proof_role(lib, "theorem")
            self.proof_role(lib, "typing")
            program = "discovery_fixture"
            self.register(program, "//:" + program, "", "src/main.rt", ("core", lib, "std"), ("src/main.rt",))
            self.register(program + ".tests", "//:" + program + ".tests", "", "src/main.rt",
                          ("core", lib, "std"), ("src/main.rt",), tested=True)
            self.compile_role(program, "bodies")
            self.optional_role(program, ".rti", lambda: self.compile_role(program, "interface"))
            self.proof_role(program, "theorem")
            self.optional_role(program + ".tests", ".theorem", lambda: self.proof_role(program + ".tests", "theorem"))
            self.verdict(program, lib)

        # Bind any additional local proof/compiler actions retained by the
        # validation edge (including the independent program's test crate).
        for role, spec in list(self.roles.items()):
            if spec["standard"]:
                continue
            for suffix, action in (
                    (".rti", lambda role=role: self.compile_role(role, "interface")),
                    (".rtb", lambda role=role: self.compile_role(role, "bodies")),
                    (".test-list", lambda role=role: self.compile_role(role, "test-list")),
                    (".contracts", lambda role=role: self.proof_role(role, "contracts")),
                    (".theorem", lambda role=role: self.proof_role(role, "theorem")),
                    (".linked-theorem", lambda role=role: self.proof_role(role, "theorem", linked=True)),
                    (".typing", lambda role=role: self.proof_role(role, "typing"))):
                if self.out(role, suffix) not in self.checked:
                    self.optional_role(role, suffix, action)
        local_owners = {r["owner"] for r in self.roles.values() if not r["standard"]}
        for action in self.graph.actions:
            if self.graph.owner(action) in local_owners and action["mnemonic"] in (
                    "RattleInterface", "RattleBodies", "RattleTestList", "RattleContracts",
                    "RattleTheorem", "RattleTyping"):
                require(all(self.graph.paths[int(i)] in self.checked for i in action["outputIds"]),
                        "unbound local proof or compiler action")

        # No additional native verdict may be mistaken for a selected binary.
        expected = {self.directory + "/" + x + ".verdict" for x in OWNER[self.mode]}
        actual = {self.graph.paths[int(i)] for a in self.graph.actions
                  if a["mnemonic"] == "RattleVerdict" for i in a["outputIds"]
                  if self.graph.paths[int(i)].endswith(".verdict")}
        require(actual == expected, "wrong complete actual verdict inventory")
        return {"mode": self.mode, "directory": self.directory, "records": self.records,
                "verdicts": sorted(expected), "native_names": list(TEST_NAMES) if self.mode == "native" else []}


def checked(value, mode):
    checker = Checker(value, mode)
    checker.bind_tools()
    return checker.run()


def run_controls(value, mode, baseline):
    # Rebuild concrete action records from the actual graph rather than
    # constructing an unrelated mock graph. Mutation failures never emit raw
    # arguments or arbitrary external paths.
    d = baseline["directory"]
    lib = d + "/" + ("fang_discovery" if mode == "native" else "external/fang_discovery+/fang_discovery")
    src = "" if mode == "native" else "external/fang_discovery+/"
    verdict = baseline["verdicts"][0]
    linked_lib = lib + ".tests" if mode == "native" else lib
    pub = verdict.removesuffix(".verdict")
    compiler = d + "/" + RATTLE + "/rattle"
    logical = d + "/" + RATTLE + "/bazel/"
    passed = []

    def perturb(name, output, edit, category):
        raw = copy.deepcopy(value)
        graph = Graph(raw)
        action = graph.makers[graph.id(output)][0]
        edit(raw, graph, action)
        try:
            checked(raw, mode)
        except AssertionError as fail:
            require(str(fail) in category, "wrong graph control rejection: " + name)
            passed.append(name)
        else:
            raise AssertionError("accepted graph control: " + name)

    def inputs(remove=(), add=()):
        def edit(raw, graph, action):
            actual = graph.inputs(action)
            removed = {graph.id(x) for x in remove}
            added = {graph.id(x) for x in add}
            require(removed <= actual and not added.intersection(actual), "no-op input control")
            n = max(graph.deps, default=0) + 1
            raw["depSetOfFiles"].append({"id": str(n), "directArtifactIds": [str(x) for x in sorted((actual - removed) | added)]})
            action["inputDepSetIds"] = [str(n)]
        return edit

    def kind(path, is_tree):
        def edit(raw, graph, action):
            identifier = graph.id(path)
            require(graph.kinds[identifier] != is_tree, "no-op artifact kind control")
            rows = [row for row in raw["artifacts"] if int(row["id"]) == identifier]
            require(len(rows) == 1, "wrong artifact kind control target")
            rows[0]["isTreeArtifact"] = is_tree
        return edit

    def remove_output(path):
        def edit(raw, graph, action):
            identifier = graph.id(path)
            outputs = [int(x) for x in action["outputIds"]]
            require(outputs.count(identifier) == 1, "wrong removed output control role")
            action["outputIds"] = [x for x in action["outputIds"] if int(x) != identifier]
        return edit

    def duplicate_output(path):
        def edit(raw, graph, action):
            identifier = graph.id(path)
            require([int(x) for x in action["outputIds"]].count(identifier) == 1,
                    "wrong repeated output control role")
            action["outputIds"].append(str(identifier))
        return edit

    def unexpected_output(selected, separate):
        def edit(raw, graph, action):
            selected_id = graph.id(selected)
            selected_rows = [row for row in raw["artifacts"] if int(row["id"]) == selected_id]
            require(len(selected_rows) == 1 and selected_id in [int(x) for x in action["outputIds"]],
                    "wrong unexpected-output control producer")
            fragment_id = int(selected_rows[0]["pathFragmentId"])
            fragments = indexed(raw["pathFragments"])
            original = fragments[fragment_id]
            new_fragment = max(fragments) + 1
            new_artifact = max(graph.paths) + 1
            # One fresh sibling in the selected actual configured folder.
            # It is intentionally not an allowed output of a selected role.
            label = original["label"] + ".synthetic-unbound"
            path = graph.paths[selected_id] + ".synthetic-unbound"
            require(path not in graph.ids, "unexpected-output control already exists")
            raw["pathFragments"].append(dict(original, id=str(new_fragment), label=label))
            raw["artifacts"].append(dict(selected_rows[0], id=str(new_artifact),
                                         pathFragmentId=str(new_fragment), isTreeArtifact=False))
            if separate:
                # A second local role with an extra output but no registered
                # primary must not evade the final all-local-action closure.
                other = copy.deepcopy(action)
                other["outputIds"] = [str(new_artifact)]
                if "primaryOutputId" in other:
                    other["primaryOutputId"] = str(new_artifact)
                raw["actions"].append(other)
            else:
                action["outputIds"].append(str(new_artifact))
        return edit

    def argv(edit):
        def mutate(raw, graph, action):
            old = graph.args(action)
            changed = edit(list(old))
            require(changed != old, "no-op command control")
            action["arguments"], action["paramFiles"] = changed, []
        return mutate

    def correlated(flag, selected, remove):
        def edit(raw, graph, action):
            words = graph.args(action)
            slot = words.index(selected)
            require(slot > 0 and words[slot - 1] == flag, "wrong correlated selector control")
            action["arguments"], action["paramFiles"] = words[:slot - 1] + words[slot + 1:], []
            inputs(remove=remove)(raw, graph, action)
        return edit

    def shell(change):
        def edit(words):
            require(words[:2] == ["/bin/bash", "-c"], "control is not shell")
            words[2] = change(words[2])
            return words
        return argv(edit)

    CMD = ("wrong exact ordered action command",)
    IN = ("wrong complete action input closure",)
    ENV = ("wrong exact action environment",)
    SOURCE_KIND = ("wrong selected source artifact kind",)
    PRODUCT_KIND = ("wrong selected product artifact kind",)
    FAMILY = ("wrong complete output family",)
    for side in (".below", ".records", ".layouts", ".cache"):
        perturb("contract-side-missing-" + side[1:], lib + ".contracts",
                remove_output(lib + ".contracts" + side), FAMILY)
    for primary, name in ((lib + ".theorem", "theorem"), (lib + ".typing", "typing"),
                          (verdict, "verdict")):
        perturb(name + "-cache-output-missing", primary, remove_output(primary + ".cache"), FAMILY)
    perturb("repeated-contract-side", lib + ".contracts",
            duplicate_output(lib + ".contracts.records"), FAMILY)
    perturb("extra-contract-side", lib + ".contracts",
            unexpected_output(lib + ".contracts", False), FAMILY)
    perturb("unbound-local-proof-output", lib + ".contracts",
            unexpected_output(lib + ".contracts", True), ("unbound local proof or compiler action",))
    perturb("compiler-artifact-is-tree", compiler, kind(compiler, True), PRODUCT_KIND)
    perturb("compiler-source-is-tree", compiler, kind(RATTLE + "/build/rattle", True), SOURCE_KIND)
    perturb("compiler-kind-not-boolean", compiler, kind(compiler, "true"), ("malformed graph artifact kind",))
    perturb("logical-hash-artifact-is-tree", logical + "logic.hashes",
            kind(logical + "logic.hashes", True), PRODUCT_KIND)
    for label in ("checked_logic", "checked_linux_logic"):
        output = logical + label
        perturb("checked-directory-is-regular-" + label, output, kind(output, False), PRODUCT_KIND)
    perturb("library-interface-is-tree", lib + ".rti", kind(lib + ".rti", True), PRODUCT_KIND)
    perturb("library-source-is-tree", lib + ".rti", kind(src + "src/policy.rt", True), SOURCE_KIND)
    perturb("library-theorem-cache-is-regular", lib + ".theorem",
            kind(lib + ".theorem.cache", False), PRODUCT_KIND)
    perturb("verdict-is-tree", verdict, kind(verdict, True), PRODUCT_KIND)
    perturb("verdict-cache-is-regular", verdict, kind(verdict + ".cache", False), PRODUCT_KIND)
    perturb("published-elf-is-tree", pub, kind(pub, True), PRODUCT_KIND)
    for role in (".rti", ".rtb", ".contracts", ".theorem"):
        for leaf in ("src/lib.rt", "src/policy.rt", "src/tests.rt"):
            perturb("drop-library-" + role[1:] + "-" + leaf, lib + role,
                    inputs(remove=(src + leaf,)), IN)
    perturb("drop-ordinary-proof", lib + ".theorem",
            inputs(remove=(src + "proofs/Lib.antt",)), IN)
    perturb("correlated-ordinary-proof", lib + ".theorem",
            correlated("--antt", "Lib.antt=" + src + "proofs/Lib.antt",
                       (src + "proofs/Lib.antt",)), CMD)
    perturb("typing-theorem", lib + ".typing", inputs(remove=(lib + ".theorem",)), IN)
    perturb("compiler-unexpected-argument", compiler, shell(lambda x: x + "; true"), CMD)
    perturb("compiler-early-exit", compiler, shell(lambda x: "exit 0; " + x), CMD)
    perturb("compiler-wrong-copy", compiler, shell(lambda x: x.replace("; cp ", "; echo ")), CMD)
    perturb("compiler-setup-detached", compiler, inputs(remove=(COMPILER_SETUP,)), IN)
    perturb("compiler-extra-input", compiler, inputs(add=(src + "src/lib.rt",)), IN)
    perturb("compiler-extra-env", compiler,
            lambda r, g, a: a["environmentVariables"].append({"key": "TOKEN", "value": "synthetic"}), ENV)
    for label in ("compiler_logic", "stated_logic", "logic", "linux_logic"):
        output = logical + label + ".hashes"
        perturb("hash-extra-shell-" + label, output, shell(lambda x: x + "\ntrue"),
                ("wrong exact logical hash predecessor/root count",))
        perturb("hash-extra-input-" + label, output, inputs(add=(src + "src/lib.rt",)), IN)
    for label in ("checked_logic", "checked_linux_logic"):
        output = logical + label
        perturb("logic-early-exit-" + label, output, shell(lambda x: "exit 0\n" + x), CMD)
        perturb("logic-extra-tail-" + label, output, shell(lambda x: x + "\ntrue"), CMD)
        perturb("logic-extra-input-" + label, output, inputs(add=(src + "src/lib.rt",)), IN)
    perturb("verdict-fallback", verdict, argv(lambda w: [x for x in w if x != "--no-fallback"]), CMD)
    perturb("verdict-axiom", verdict, argv(lambda w: w + ["--axiom", "synthetic"]), CMD)
    perturb("verdict-drop-library-proof", verdict,
            inputs(remove=(linked_lib + (".linked-theorem" if mode == "native" else ".typing"),)), IN)
    perturb("verdict-drop-library-bodies", verdict, inputs(remove=(linked_lib + ".rtb",)), IN)
    perturb("publisher-early-exit", pub, shell(lambda x: "exit 0; " + x), CMD)
    perturb("publisher-extra-tail", pub, shell(lambda x: x + "; true"), CMD)
    perturb("publisher-detached", pub, inputs(remove=(verdict,)), IN)
    perturb("publisher-extra-input", pub, inputs(add=(lib + ".rtb",)), IN)
    perturb("publisher-wrong-owner-kind", pub, lambda r, g, a: a.update(mnemonic="Action"),
            ("wrong exact producer owner/kind",))
    std_role = d + "/" + RATTLE + "/library/std/std"
    perturb("standard-source-is-tree", std_role + ".rti",
            kind(RATTLE + "/library/std/src/lib.rt", True), SOURCE_KIND)
    perturb("standard-contract-layout-is-tree", std_role + ".contracts",
            kind(std_role + ".contracts.layouts", True), PRODUCT_KIND)
    perturb("standard-detached-body", verdict, inputs(remove=(std_role + ".rtb",)), IN)
    for role in ("core", "std"):
        for stage in ("contracts", "theorem"):
            output = d + "/" + RATTLE + "/library/" + role + "/" + role + "." + stage
            graph = Graph(value)
            action = graph.makers[graph.id(output)][0]
            named = selectors(graph.args(action), "--antt")
            require(bool(named), "missing named standard selector control")
            perturb("standard-correlated-" + stage + "-" + role, output,
                    correlated("--antt", named[0], (named[0].split("=", 1)[1],)),
                    ("wrong exact pinned standard named inventory",))
    if mode == "native":
        tested = lib + ".tests"
        perturb("actual-test-list-is-tree", tested + ".test-list",
                kind(tested + ".test-list", True), PRODUCT_KIND)
        for role in (".rti", ".rtb", ".contracts", ".theorem", ".linked-theorem", ".test-list"):
            perturb("test-source-detached-" + role[1:], tested + role, inputs(remove=("src/tests.rt",)), IN)
        perturb("test-list-compiler-detached", tested + ".test-list", inputs(remove=(compiler,)), IN)
        perturb("test-list-interface-detached", tested + ".test-list",
                inputs(remove=(std_role + ".rti",)), IN)
        perturb("test-list-wrong-root", tested + ".test-list",
                argv(lambda w: w[:-1] + ["src/tests.rt"]), CMD)
        another = baseline["verdicts"][1]
        perturb("actual-io-verdict-is-tree", another, kind(another, True), PRODUCT_KIND)
        perturb("actual-io-verdict-cache-is-regular", another, kind(another + ".cache", False), PRODUCT_KIND)
        perturb("second-harness-publisher-detached", another.removesuffix(".verdict"),
                inputs(remove=(another,)), IN)
    else:
        consumer = d + "/discovery_fixture.rtb"
        perturb("consumer-source-is-tree", consumer, kind("src/main.rt", True), SOURCE_KIND)
        perturb("external-library-test-owner-source-detached", lib + ".tests.theorem",
                inputs(remove=(src + "src/tests.rt",)), IN)
        perturb("external-library-test-owner-proof-detached", lib + ".tests.theorem",
                inputs(remove=(src + "proofs/Lib.antt",)), IN)
        perturb("consumer-source-detached", consumer, inputs(remove=("src/main.rt",)), IN)
        perturb("consumer-library-interface-detached", consumer, inputs(remove=(lib + ".rti",)), IN)
        perturb("consumer-library-codegen-detached", consumer, inputs(remove=(lib + ".rtc",)), IN)
    equivalent = copy.deepcopy(value)
    for field in ("actions", "depSetOfFiles", "artifacts", "pathFragments", "targets"):
        equivalent[field].reverse()
    require(checked(equivalent, mode) == baseline, "equivalent graph record order changed admission")
    require(len(passed) == len(set(passed)) == (86 if mode == "native" else 79),
            "wrong exact graph control inventory")
    return passed


def main():
    import argparse
    import os
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=OWNER)
    parser.add_argument("graph", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--controls", action="store_true")
    args = parser.parse_args()
    raw = args.graph.read_bytes()
    require(0 < len(raw) <= 128 * 1024 * 1024, "action graph size")
    value = json.loads(raw)
    report = checked(value, args.mode)
    report["raw_graph_sha256"] = hashlib.sha256(raw).hexdigest()
    for label in ("FANG_HEAD", "FANG_BASE"):
        token = os.environ.get(label, "")
        require(re.fullmatch(r"[a-f0-9]{40}", token), "missing exact checked source revision")
        report[label.lower()] = token
    report["controls"] = []
    # Graph equivalent check compares only checker-derived facts.
    if args.controls:
        report["controls"] = run_controls(value, args.mode, checked(value, args.mode))
    args.report.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{args.mode}: exact {len(report['records'])} role records; {len(report['controls'])} graph controls")


if __name__ == "__main__":
    main()
