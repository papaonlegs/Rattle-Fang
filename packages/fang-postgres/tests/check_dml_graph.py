"""Hosted exact native counted-DML proof/source/contract and executable graph.

Derived from the pinned compiler rules and the existing scoped package
checker. Evidence binds only fixed role names, IDs, counts and hashes.
No raw graph, argument strings, parameter files or environment retained.
"""
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import sys

LIB = "fang_postgres"
TEST = LIB + ".tests"
PROGRAMS = ("protocol_test_harness", "backend_test", "peer_test")
STD = {"core", "access", "alloc", "global", "heap", "os", "std"}
SOURCE_FILES = {"src/" + name + ".rt" for name in
                ("lib", "wire", "connection", "accounting", "protocol", "slots", "pool", "dml", "transaction")}
SIDE = (".below", ".layouts", ".records", ".cache")
FORBIDDEN = {"--unproved", "--unproved-module", "--fallback", "--baseline",
             "--sliced", "--processor", "--feature", "--env", "--no-debug-assertions",
             "--edition", "--if-io-tests", "--only", "--trial", "--no-callees", "--records", "--mir", "--axiom"}
STD_DIRECT = {
    "core": (), "access": ("core", "os"), "alloc": ("core", "global"),
    "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
    "std": ("core", "access", "alloc", "global", "heap", "os"),
}
STD_CONST_EVAL = {"alloc", "heap", "std"}
STD_UNPROVED = {
    "core": {"any-outline-unproved", "mem-unproved", "object-unproved", "slice-disjoint-unproved"},
    "alloc": {"alloc-unproved", "object-unproved", "vec-unproved"},
    "std": {"error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"},
}
# Pinned immutable standard crate source trees and actual named AnTT roles,
# derived from the exact seven BUILD files and pinned proofs.bzl (read_by_contracts,
# antt_name). Each tuple is (count, SHA256 compact sorted JSON) for relative .rt,
# named contract inputs and named theorem inputs. The latter retain selector names.
STD_INVENTORY = {
    "access": (
        (1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"),
        (8, "5814e2bb33d314486ae84f2729cf824948243ef179a673afa9a83834c1651803"),
        (0, "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
    ),
    "alloc": (
        (40, "0a2159ff7872904908a03d6c53488fe6232e993414d95c932570b4a615903c3e"),
        (37, "67468357f6d33585fe68f3f31dba3c2721f054c555bb0a64a10420f25bb51b58"),
        (75, "13fdb5776b08443b1477e139ed36394009ee4b07cd1e2c5916b1332f67fecebd"),
    ),
    "core": (
        (394, "1a5c4af2448aef779d599eb877e2d894bfd16cce77711927a5e4e348606d4964"),
        (335, "103968315bb82ccf0f8e4b42536ffb193753c308bfdb21748d8f0fe337bd5e87"),
        (641, "6be0ab0d86c76882739e5127080b1282aa2ecaeb3fc3519883f08bc9edc9bbd8"),
    ),
    "global": (
        (1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"),
        (3, "6d0233e5d5586990cff4635b7ae24567a5e2c756c55d76bafc3a1667ceb20e2f"),
        (1, "0e3b25aad3268940e1c73d5ef149e4870bf14498ef14b7023ec7e038b67524e5"),
    ),
    "heap": (
        (28, "192dcfa0a0a6253b522a98014b689081cfe7002789affd5a3ef6f8aafd35afcd"),
        (28, "cb97ab4f1b512fe59f000c2efb70cd998aa2741db79b72724feddde722bc7a77"),
        (125, "2804f3fe60922c59899fc1bbc2b7e47e8347d5a2cf442e67375ca527947b8e2f"),
    ),
    "os": (
        (8, "e46001ec422319e0f891aec4975f5b7175f0a5f31b1a954c7dc99cc4f1fe17b6"),
        (32, "49cb6d70efee99ed7024870718a0c398a9d754802e9f068acf6fd9aa098ec226"),
        (33, "b484d6cdee97ace9f73a2d0bbd49ea19e93fd1d9890a59611bbe31defa4b7154"),
    ),
    "std": (
        (336, "9e8fd30a0c112e75990e92c195b63b4024a4fb0bbfb25f13ce7ef271eb83a580"),
        (137, "1e353d8e362be1f52835efc83e7556b5cb6363e831d27301e82869d2d96ac566"),
        (401, "47dae2ebe79f9a47f74fa809f8877839a97348b1e6e5372388523b9288fe3ef8"),
    ),
}
# Relative filenames from the immutable pinned compiler source trees;
# call-table names are those of its pinned generated repository. The digest
# is SHA-256 of compact JSON of sorted relative filenames, per named root.
LOGIC_INVENTORY = {
    "std": (85, "ee5ac2b4b9c87323de9dce782653220801cb445e6c0ade25c49d4511337f8aea"),
    "native": (36, "6d02a4c3f116d422e58e57ac3de37fcd6e367f1b17aa0f22292bb776d6e65308"),
    "collections": (24, "bbc480cb1d449d7d14add827762b0a0b8b050dd4a09cf795eb7f1c28857d25a3"),
    "seplogic": (194, "c61668273eebbf4e0657e8464c5e90a6ddef5f30a095078a8e558b3cb41b765f"),
    "RattleIntegers": (5, "26f84b69a2f642325b8ea7668b64a028fce23852dc780ff38b33254425ac0a94"),
    "RattleTrees": (6, "2c496982bb3133a47db0657c0633e643bc6c4a0a5ae84534fd535d70598ece13"),
    "RattleIeee": (7, "cda9c708f3807577080f78b346f6a3703f170c50097499dc9e8226ce38a344c7"),
    "RattleLanguage": (45, "d55407af674ac51d7318f4eeb22d714cfadc34960c412ff96ea38ba576c19860"),
    "RattleTypeCheck": (10, "baf52b1ea7d81c2681ef5f123a3864dd792019e67f3efbc57ebb4f4c01d52dbe"),
    "RattleMemory": (6, "cb58247752ab198152835901d77bc88ea8e87e3ae15a36e69de46e5dab40fd9c"),
    "RattleDenotation": (14, "31b8cfac34ea3fa45c3ab4cbf67bae2c6cce98ab4bb05bbed0155d279db993bf"),
    "RattleMachine": (12, "7d46e67a286dd39c03d1604f9dbfbf9feeca31efddf9f0d3dba569f0cb29eaa6"),
    "RattleGuarantees": (12, "4eb244602ea4568942e68a8eade21b4652660f7b9fa3f75fabd905d046e19af4"),
    "RattleLinuxInputs": (2, "39fa8413f9ffd671ca8b9c017fff2504b4b91d8d7b0ac02eb645125aa2b56902"),
    "RattleAssembly": (32, "b35c99555587ece600b2f24aab0d872edce2d2f513cc94ad32fb1e71ef99ef5a"),
    "RattleRoutines": (4, "ab9817e5f14f659c7122f997a43aaa31b64453d807f66c558ed12903efabfce3"),
    "RattleCallTable": (27, "13e1875d70c9f5b384d5c74178070d31f75283a384dbdab8c1b36d079173bcf4"),
    "RattleLinux": (10, "87bf7e8a3fe96c7f9c2aaae9bc9e0e20e53cc069df3bba9e7d596b55323eb457"),
    "RattleAssertions": (8, "6e76fb42ceb601ce92ab07db9dd1acb130481a0c98e3f42c5ed7eccf990e90d4"),
    "RattleTriples": (24, "f6d9ee10eb2494cb2394c8af804c096545e27df72d586bb6ef49fc5dae0c2fb8"),
    "RattleOwnership": (44, "a067ce44ccee432c351ac28e4ef1cc88496f9391457743a9002171c8ffb082a0"),
    "RattleSpecs": (54, "2d07e186544265c0365411f65355bbfc0bfb9cd084ee83f4e1e0373873961f76"),
    "RattleLinuxSignatures": (4, "5980997fe28ee24498c9008336d4a62abd1cc081bda63e317d42da2e426b8699"),
    "RattleDescriptions": (60, "cf1754a895ad61c8296298a0e26bde748f70bdb179956f167ddafd0a86065d3d"),
    "RattleGenerated": (74, "627a0c1b58e7599c74188879507944e1e9d4de8684931e4cb41c82e9229301c6"),
    "RattleSep": (190, "7bd824e2d7cbe2b236f0b064f4bfb4eaa0697b833c3eacdf3764290e08b45161"),
    "RattleTypes": (66, "1a6985371f8d955500092cf19f750412556a80ed911650bb5c8e5048ac206231"),
    "RattleContracts": (67, "0497a91b18e38f1d0c6a4675188c3f26f38da2a8ba713ba78ab73fa901206fa1"),
    "RattleStatements": (95, "fa1438727709c28032602699677ca8faaa80da073d8f865877b92d2f27391b87"),
    "RattleCoroutines": (12, "223ba2a603bcc4e8adf3ddfd8dda82028475dfbfc688b171cf0bf26b8bb9cb29"),
    "RattleTyping": (95, "da1a1149b7c05e21f799f028ee60372e8b3b9393a2aa69d7562b56c4d9672b4b"),
    "RattleFutures": (10, "d0f3c56b874ed8209e3852ee35bd793b942ff57b7164c49d075da56f658b5c68"),
    "RattleGlue": (29, "d18f4ce94c86b2f7b1ca57bb12b9677e025f7b7f05f87b63af3f2ea77e91cd7e"),
    "reals": (74, "b6b4b90c577e0a8f0c78f1ac074d56c5b1bb3fc93c713b0f5022a489eb82f2e6"),
    "RattleFloats": (52, "58f26a870952f0c92f16722e9c4e284247747e0c5df09ed4f43610b0ff330e1a"),
    "RattleForeign": (4, "1fc35f04ccfb3c45a71b1e643b1778a023cd2d886c262e276f130040b2368b6e"),
    "RattleSwapping": (18, "f39008fdfff503d0a4e9d09b97918624dc1a766c0441f1d4e8d5aa1935c967d7"),
    "text": (11, "7dc5274eb5666b2c282705a9ceadbd2db1fd1d0620c33970bff5483559b067c2"),
    "RattleChecker": (206, "e36c26c6f13d8b4a650b99896345781b16e6ced8051063f137fd608fd5df5285"),
    "RattleLinuxDescriptors": (9, "e0daf0fc6af21d8cab07154baae52ccecd7ef7767ccf5c9b3f6f91ad0d7b449d"),
    "RattleReordering": (12, "bfe6d2e2b45c43921352ac13108e6350866b9ad60a718a617a8edb8a26675416"),
    "RattleLinuxHost": (10, "9258d42514844e6b597124cce5df7977a8d768d5bf46272752c04c14658b5a17"),
}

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




def id_digest(ids):
    return hashlib.sha256(json.dumps(sorted(ids), separators=(",", ":")).encode()).hexdigest()


def verify(value):
    graph = Graph(value)
    roles = {}
    for target in (LIB, TEST):
        for suffix, mnemonic, step in ((".contracts", "RattleContracts", "contracts"),
                                        (".theorem", "RattleTheorem", "theorem"),
                                        (".rtb", "RattleBodies", "bodies")):
            roles[target + suffix] = (target, mnemonic, step)
    roles[LIB + ".typing"] = (LIB, "RattleTyping", "typing")
    roles[TEST + ".linked-theorem"] = (TEST, "RattleTheorem", "theorem")
    for target in PROGRAMS:
        for suffix, mnemonic, step in ((".contracts", "RattleContracts", "contracts"),
                                        (".theorem", "RattleTheorem", "theorem"),
                                        (".rtb", "RattleBodies", "bodies"),
                                        (".verdict", "RattleVerdict", "verdict"),
                                        ("", "RattlePublish", "publish")):
            roles[target + suffix] = (target, mnemonic, step)

    by_name = {}
    for path, claims in graph.claims.items():
        name = leaf(path)
        if name in roles:
            require(name not in by_name and len(claims) == 1, "competing scoped output")
            by_name[name] = claims[0]
    require(set(by_name) == set(roles), "missing scoped proof or executable action")
    output_dir = PurePosixPath(graph.path(by_name[PROGRAMS[0]+".verdict"][0])).parent
    require(len(output_dir.parts) == 3 and output_dir.parts[0] == "bazel-out"
            and output_dir.parts[-1] == "bin", "unexpected root output directory")

    def norm(action):
        o = graph.owner(action)
        return ("@@" + o.lstrip("@")) if o.startswith("@") else o

    def producer(number, owner, mnemonic):
        action = graph.producer(number)
        require(norm(action) == owner and action["mnemonic"] == mnemonic, "wrong exact producer")
        return action

    def unique_output(path):
        claims = graph.claims.get(path, [])
        require(len(claims) == 1, "missing or competing exact output")
        number, action = claims[0]
        require(graph.producer(number) is action, "ambiguous output identity")
        return number

    def side_output(action, identifier, suffix):
        path = graph.path(identifier) + suffix
        found = [int(i) for i in action["outputIds"] if graph.path(i) == path]
        require(len(found) == 1 and graph.producer(found[0]) is action, "detached same-producer side output")
        return found[0]

    def outputs(action, identifier, suffixes):
        sides = {suffix: side_output(action, identifier, suffix) for suffix in suffixes}
        require({int(i) for i in action["outputIds"]} == {identifier, *sides.values()}, "unexpected scoped outputs")
        return sides

    def selectors(action, args, flag, suffix, own_output=None):
        ignore = None
        if own_output is not None:
            require(one(args, "--output") == own_output and args.count(own_output) == 1
                    and not graph.inputs_named(action, own_output), "invalid own output role")
            ignore = args.index("--output") + 1
        names = values(args, flag)
        words = [(i, word) for i, word in enumerate(args) if word.endswith(suffix) and i != ignore]
        require([word for _, word in words] == names and all(i > 0 and args[i-1] == flag for i, _ in words),
                "bare, repeated or wrong-selector artifact")
        ids = {graph.declared(action, name) for name in names}
        require(len(ids) == len(names) and ids == paths_of(graph, graph.action_inputs(action), suffix),
                "unselected or detached declared artifact")
        return ids

    def role_id(name):
        return by_name[name][0]

    def logical_digest(values_):
        return hashlib.sha256(json.dumps(sorted(values_), separators=(",", ":")).encode()).hexdigest()

    first = by_name[LIB + ".theorem"][1]
    command = expanded_args(first)
    compiler_id = graph.declared(first, command[0])
    compiler = graph.producer(compiler_id)
    repo, label = scoped_external(norm(compiler), "rattle")
    require(label == "//:bootstrapped" and compiler["mnemonic"] == "Genrule"
            and graph.path(compiler_id) == str(output_dir / "external" / repo / "rattle"),
            "wrong exact bootstrapped compiler")
    compiler_source = graph.source(compiler, "external/" + repo + "/build/rattle")
    bazel_dir = output_dir / "external" / repo / "bazel"
    hash_script = "external/" + repo + "/bazel/hash_library.sh"
    # Exact pinned predecessor chain: compiler_logic -> stated_logic ->
    # logic -> linux_logic. Each hashes precisely its newly declared roots.
    root_map = logic_root_specs(repo, True)
    root_names = list(root_map)
    stages = ("compiler_logic", "stated_logic", "logic", "linux_logic")
    require(len(root_names) == 42 and root_names[15:17] == ["RattleRoutines", "RattleCallTable"]
            and root_names[36:38] == ["RattleSwapping", "text"]
            and root_names[40:] == ["RattleReordering", "RattleLinuxHost"],
            "wrong exact pinned logic root partition")
    groups = (root_names[:16], root_names[16:37], root_names[37:41], root_names[41:])
    added_counts = (494, 1017, 238, 10)
    cumulative_counts = (494, 1511, 1749, 1759)
    hash_records, all_logical, previous = {}, set(), None
    logic_by_kind = {}
    for stage, names, added, cumulative in zip(stages, groups, added_counts, cumulative_counts, strict=True):
        hash_id = unique_output(str(bazel_dir / (stage + ".hashes")))
        action = producer(hash_id, "@@" + repo + "//bazel:" + stage, "Action")
        outputs(action, hash_id, ())
        script_id = graph.source(action, hash_script)
        args = expanded_args(action)
        header = "set -e\nexec > " + graph.path(hash_id) + "\n"
        # Exact unpadded Bash run_shell with no arguments (Bazel 9.3.1).
        require(len(args) == 3 and args[:2] == ["/bin/bash", "-c"]
                and args[2].startswith(header) and len(args[2]) <= 64000,
                "wrong exact logical hash action shell")
        lines = args[2][len(header):].split("\n")
        predecessors = paths_of(graph, graph.action_inputs(action), ".hashes")
        if previous is not None:
            require(predecessors == {previous} and lines and lines.pop(0) == "cat " + graph.path(previous),
                    "wrong exact logical hash predecessor")
        else:
            require(not predecessors, "unexpected first hash predecessor")
        require(len(lines) == len(names), "wrong exact hash command count")
        additions = set()
        for line, name in zip(lines, names, strict=True):
            place = root_map[name]
            prefix = "bash " + hash_script + " " + name + " '" + place + "' "
            require(line.startswith(prefix), "wrong exact named hash source root")
            rel = line[len(prefix):].split(" ")
            size, digest = LOGIC_INVENTORY[name]
            require(len(rel) == len(set(rel)) == size and logical_digest(rel) == digest,
                    "wrong exact pinned logical source inventory")
            ids = {graph.source(action, place + "/" + file) for file in rel}
            require(len(ids) == size and not additions.intersection(ids), "competing logical source IDs")
            additions |= ids
        require(additions == paths_of(graph, graph.action_inputs(action), ".antt")
                and not all_logical.intersection(additions), "unselected or repeated hash sources")
        require(len(additions) == added and hash_id not in graph.action_inputs(action),
                "wrong pinned logical hash source count or output role")
        all_logical |= additions
        require(len(all_logical) == cumulative, "wrong cumulative logical source count")
        hash_records[stage] = {"output_id": hash_id, "script_id": script_id,
                               "predecessor_id": previous, "source_count": len(additions),
                               "source_ids_sha256": id_digest(additions)}
        previous = hash_id
        if stage not in ("logic", "linux_logic"):
            continue
        linux = stage == "linux_logic"
        name = "checked_linux_logic" if linux else "checked_logic"
        identifier = unique_output(str(bazel_dir / name))
        checked = producer(identifier, "@@" + repo + "//bazel:" + name, "RattleLogic")
        outputs(checked, identifier, ())
        args = expanded_args(checked)
        roots = [logic + "=" + place for logic, place in logic_root_specs(repo, linux).items()]
        require(one(args, "--output") == graph.path(identifier)
                and one(args, "--logic-hashes") == graph.path(hash_id)
                and graph.declared(checked, graph.path(hash_id)) == hash_id
                and paths_of(graph, graph.action_inputs(checked), ".hashes") == {hash_id}
                and identifier not in graph.action_inputs(checked)
                and graph.declared(checked, graph.path(compiler_id)) == compiler_id
                and values(args, "--logic") == roots
                and paths_of(graph, graph.action_inputs(checked), ".antt") == all_logical
                and not any(word.split("=", 1)[0] in FORBIDDEN for word in args),
                "wrong exact checked logic roots, compiler, sources or flags")
        predecessors = {i for i in graph.action_inputs(checked)
                        if leaf(graph.path(i)) in ("checked_logic", "checked_linux_logic")}
        require(predecessors == ({logic_by_kind[False][0]} if linux else set()),
                "wrong exact checked-logic predecessor")
        # Exact pinned _checked_logic_impl/_prover_action, with Bash
        # run_shell's empty $0 padding before the real compiler invocation.
        exec_line = 'exec ' + graph.path(compiler_id) + ' "$@"'
        expected_lines = ["set -e"]
        if linux:
            expected_lines += ["cp -RL " + graph.path(logic_by_kind[False][0]) + "/. " + graph.path(identifier),
                               "chmod -R u+w " + graph.path(identifier)]
        expected_shell = "\n".join(expected_lines + [exec_line])
        require(len(args) >= 5 and args[:2] == ["/bin/bash", "-c"] and args[3] == ""
                and args[2].split("\n")[-1] == exec_line,
                "checked logic does not use exact compiler")
        if linux:
            require(args[2] == expected_shell, "checked Linux logic does not copy exact checked base")
        else:
            require(args[2] == expected_shell, "checked logic does not use exact compiler")
        expected_args = ["logic", "--crate-name", name, "--output", graph.path(identifier),
                         "--threads", "12", "--logic-hashes", graph.path(hash_id)]
        expected_args += [word for root in roots for word in ("--logic", root)]
        require(args[4:] == expected_args, "wrong exact checked logic compiler arguments")
        logic_by_kind[linux] = (identifier, hash_id, roots, set(all_logical))

    def location(crate):
        if crate in (LIB, TEST, *PROGRAMS):
            return "//:" + crate, output_dir
        require(crate in STD, "unexpected dependency crate")
        return "@@" + repo + "//library/" + crate + ":" + crate, output_dir / "external" / repo / "library" / crate

    def direct(target):
        return ["core", "std"] if target in (LIB, TEST) else [
            "core", TEST if target == "protocol_test_harness" else LIB, "std"]

    def std_below(crate):
        result = set(STD_DIRECT[crate])
        for dep in STD_DIRECT[crate]:
            result.update(std_below(dep))
        return result

    def crate_root(crate):
        if crate in STD:
            return "external/" + repo + "/library/" + crate + "/src/lib.rt"
        if crate in (LIB, TEST):
            return "src/lib.rt"
        if crate == PROGRAMS[0]:
            return "external/" + repo + "/bazel/harness/plain.rt"
        return "tests/" + ("backend.rt" if crate == "backend_test" else "peer.rt")

    source_roles = {}
    def source_inventory(crate, action, root):
        source_ids = paths_of(graph, graph.action_inputs(action), ".rt")
        if crate in STD:
            prefix = str(PurePosixPath(root).parent) + "/"
            require(source_ids and all(graph.path(i).startswith(prefix)
                    and graph.source(action, graph.path(i)) == i for i in source_ids)
                    and graph.source(action, root) in source_ids,
                    "wrong exact pinned standard source inventory")
            crate_prefix = str(PurePosixPath(root).parents[1]) + "/"
            relative = [graph.path(i).removeprefix(crate_prefix) for i in source_ids]
            count, digest = STD_INVENTORY[crate][0]
            require(len(relative) == len(set(relative)) == count and logical_digest(relative) == digest,
                    "incomplete pinned standard source inventory")
        else:
            paths = SOURCE_FILES if crate in (LIB, TEST) else (
                {root, str(PurePosixPath(root).with_name("protocol.rt"))}
                if crate == PROGRAMS[0] else {root})
            require(source_ids == {graph.source(action, p) for p in paths},
                    "wrong actual scoped source inventory")
        require(source_roles.setdefault(crate, source_ids) == source_ids,
                "inconsistent exact crate source inventory")
        return source_ids

    interfaces_seen = {}
    interface_records = {}
    def interface_closure(action, args, crate, layout, own=None):
        expected = list(STD_DIRECT[crate]) if crate in STD else direct(crate)
        names = values(args, "--interface")
        require(len(names) == len(expected), "wrong exact direct interfaces")
        selected, codegen = [], []
        for name, dependency in zip(names, expected, strict=True):
            i, rtc = actual_interface(name, dependency)
            require(graph.declared(action, name) == i, "detached direct interface")
            selected.append(i)
            codegen.append(rtc)
        if not layout:
            codegen = []
        for flag, extension, ids, output in (
                ("--interface", ".rti", selected, own[0] if own else None),
                ("--codegen-interface", ".rtc", codegen, own[1] if own else None)):
            ignore = None
            if output is not None:
                marker = "--output" if extension == ".rti" else "--codegen-output"
                require(one(args, marker) == output and args.count(output) == 1
                        and not graph.inputs_named(action, output), "invalid own interface output role")
                ignore = args.index(marker) + 1
            words = [(i, word) for i, word in enumerate(args) if word.endswith(extension) and i != ignore]
            paths = [graph.path(i) for i in ids]
            require(values(args, flag) == paths and [word for _, word in words] == paths
                    and all(i and args[i-1] == flag for i, _ in words)
                    and len(ids) == len(set(ids)) and set(ids) == paths_of(graph, graph.action_inputs(action), extension),
                    "wrong exact codegen-interface closure" if extension == ".rtc" else "wrong exact declared interface closure")
        return selected, codegen

    def actual_interface(path, crate):
        owner, folder = location(crate)
        require(path == str(folder / (crate + ".rti")), "wrong exact interface path")
        identifier = unique_output(path)
        action = producer(identifier, owner, "RattleInterface")
        if identifier in interfaces_seen:
            return interfaces_seen[identifier]
        args = expanded_args(action)
        codegen = str(folder / (crate + ".rtc"))
        codegen_id = unique_output(codegen)
        require(graph.producer(codegen_id) is action
                and {int(i) for i in action["outputIds"]} == {identifier, codegen_id}
                and args[0] == graph.path(compiler_id) and graph.declared(action, args[0]) == compiler_id
                and args[1] == "interface" and one(args, "--crate-name") == crate.split(".")[0]
                and one(args, "--output") == path and one(args, "--codegen-output") == codegen
                and args.count("--tests") == int(crate == TEST)
                and not any(word.split("=",1)[0] in FORBIDDEN | {
                    "--no-fallback", "--checked-logic", "--logic-hashes", "--logic", "--contracts",
                    "--bodies", "--antt", "--spec", "--untracked", "--image"}
                    or word.startswith("--tests=") for word in args),
                "wrong actual interface command")
        require(values(args, "--library-crates") == ([crate] if crate in STD else []),
                "wrong pinned interface library selector")
        root = crate_root(crate)
        require(args[-1] == root and args.count(root) == 1,
                "wrong exact interface source root")
        src_ids = source_inventory(crate, action, root)
        direct_ids, layout_ids = interface_closure(action, args, crate, True, own=(path, codegen))
        interfaces_seen[identifier] = (identifier, codegen_id)
        interface_records[crate] = {"output_id": identifier, "codegen_output_id": codegen_id,
            "source_ids": sorted(src_ids), "interface_ids": direct_ids, "codegen_ids": layout_ids}
        return identifier, codegen_id

    # These are the exact flags emitted for these fixed authored native
    # targets by the pinned rules. No other option or positional value can
    # change the proof boundary silently.
    common = {"--crate-name", "--output", "--threads"}
    proof_common = common | {"--logic", "--logic-hashes", "--checked-logic"}
    allowed = {
        "contracts": proof_common | {"--tests", "--library-crates", "--interface", "--codegen-interface", "--contracts", "--antt", "--untracked"},
        "theorem": proof_common | {"--tests", "--interface", "--codegen-interface", "--contracts", "--antt", "--spec", "--untracked"},
        "typing": proof_common | {"--contracts"},
        "bodies": common | {"--tests", "--interface", "--codegen-interface", "--export-output"},
        "verdict": proof_common | {"--bodies", "--no-fallback"},
    }
    plain_flags = {"--tests", "--untracked", "--no-fallback"}
    def positional(args, step):
        words = []
        rest = iter(args[2:])
        for word in rest:
            if word.startswith("-"):
                require(word in allowed[step], "unknown exact scoped command flag")
                if word not in plain_flags:
                    value = next(rest, None)
                    require(value is not None and not value.startswith("-"), "missing fixed option value")
            else:
                words.append(word)
        return words

    records, argv = {}, {}
    for name, (target, mnemonic, step) in roles.items():
        identifier, action = by_name[name]
        output = graph.path(identifier)
        require(output == str(output_dir / name) and producer(identifier, "//:" + target, mnemonic) is action,
                "wrong scoped output directory")
        args = expanded_args(action)
        argv[name] = args
        if step == "publish":
            verdict = role_id(target + ".verdict")
            outputs(action, identifier, ())
            require(graph.action_inputs(action) == {verdict} and args[-2:] == [graph.path(verdict), output]
                    and any('cp "$1" "$2"' in word for word in args), "detached native publish")
            records[name] = {"output": identifier, "verdict": verdict}
            continue
        if step == "bodies":
            export = unique_output(str(output_dir / (target+".rtg")))
            require(graph.producer(export) is action
                    and {int(i) for i in action["outputIds"]} == {identifier, export}
                    and one(args, "--export-output") == graph.path(export), "detached body export")
        else:
            outputs(action, identifier, SIDE if step == "contracts" else (".cache",))
        require(args[0] == graph.path(compiler_id) and graph.declared(action, args[0]) == compiler_id
                and args[1] == step and one(args, "--output") == output
                and one(args, "--crate-name") == target.split(".")[0]
                and not any(word.split("=", 1)[0] in FORBIDDEN or
                            word.startswith(("--tests=", "--no-fallback=", "--untracked=")) for word in args)
                and args.count("--tests") == int(target == TEST)
                and args.count("--no-fallback") == int(step == "verdict"),
                "wrong exact scoped command or proof flags")
        plain = positional(args, step)
        inputs = graph.action_inputs(action)
        record = {"output": identifier, "argument_count": len(args),
                  "argument_sha256": hashlib.sha256(json.dumps(args, separators=(",", ":")).encode()).hexdigest()}
        if step == "bodies":
            require(all(not values(args, flag) for flag in ("--logic", "--logic-hashes", "--checked-logic", "--antt", "--spec")),
                    "proof source in non-proof body step")
            logical = set()
        else:
            logic, hashed, roots, logical = logic_by_kind[step == "verdict"]
            require(values(args, "--logic") == roots and one(args, "--checked-logic") == graph.path(logic)
                    and one(args, "--logic-hashes") == graph.path(hashed)
                    and graph.declared(action, graph.path(logic)) == logic
                    and graph.declared(action, graph.path(hashed)) == hashed,
                    "wrong exact scoped logic inputs")
            record.update(checked_logic_id=logic, logic_hash_id=hashed, logic_source_sha256=id_digest(logical))
        if step == "contracts":
            declared_std = one(args, "--library-crates").split(",")
            require(len(declared_std) == len(STD) and set(declared_std) == STD, "wrong library contract roles")
        else:
            require(not values(args, "--library-crates"), "unexpected library contract option")

        if step in ("contracts", "theorem", "bodies"):
            if target in (LIB, TEST):
                root, sources = "src/lib.rt", SOURCE_FILES
                proof = {"Lib.antt=proofs/Lib.antt", "Invariants.antt=proofs/Invariants.antt"} if step == "theorem" else set()
                spec = {"Lib.antt=specs/Lib.antt"} if name == TEST + ".theorem" else set()
                if step == "contracts":
                    proof = {"Lib.antt=specs/Lib.antt"}
            elif target == "protocol_test_harness":
                prefix = "external/" + repo + "/bazel/harness/"
                root, sources = prefix+"plain.rt", {prefix+"plain.rt", prefix+"protocol.rt"}
                proof, spec = set(), set()
            else:
                root = "tests/" + ("backend.rt" if target == "backend_test" else "peer.rt")
                sources = {root}
                # These actual rattle_binary definitions explicitly exclude
                # inherited proofs but retain the pinned _defaults specs glob.
                proof = {"Lib.antt=specs/Lib.antt"} if step == "contracts" else set()
                spec = {"Lib.antt=specs/Lib.antt"} if step == "theorem" else set()
            require(plain == [root] and args.count(root) == 1 and args[-1] == root
                    and args.count("--untracked") == int(step != "bodies")
                    and (step == "bodies" or args[-2] == "--untracked"), "wrong exact crate root")
            source_ids = {graph.source(action, source) for source in sources}
            require(paths_of(graph, inputs, ".rt") == source_ids
                    and source_inventory(target, action, root) == source_ids, "wrong exact crate source inventory")
            ant = {flag: expected for flag, expected in (("--antt", proof), ("--spec", spec))}
            require(all(set(values(args, flag)) == expected for flag, expected in ant.items()),
                    "wrong exact local AnTT selectors")
            named = [(i, word) for i, word in enumerate(args) if word.endswith(".antt")]
            require(len(named) == len(proof)+len(spec) and all(i and args[i-1] in ant and word in ant[args[i-1]]
                    for i, word in named), "bare or incorrectly selected local AnTT word")
            ant_ids = {graph.source(action, word.split("=",1)[1]) for _, word in named}
            paths = values(args, "--interface")
            require(len(paths) == len(direct(target)), "wrong exact direct interfaces")
            interfaces, codegen = [], []
            for path, crate in zip(paths, direct(target), strict=True):
                i, rtc = actual_interface(path, crate)
                require(graph.declared(action, path) == i, "detached direct interface")
                interfaces.append(i)
                codegen.append(rtc)
            require(selectors(action, args, "--interface", ".rti") == set(interfaces),
                    "wrong exact declared interface closure")
            # Bodies and interfaces take all direct layouts; the three
            # authored const-eval rules also take them in their proof steps.
            expected_codegen = codegen if step == "bodies" or target != "protocol_test_harness" else []
            require(values(args, "--codegen-interface") == [graph.path(i) for i in expected_codegen]
                    and selectors(action, args, "--codegen-interface", ".rtc") == set(expected_codegen),
                    "wrong exact codegen-interface closure")
            record.update(source_ids=sorted(source_ids), antt_ids=sorted(ant_ids),
                          interface_ids=interfaces, codegen_ids=expected_codegen)
        else:
            ant_ids = set()
            if step == "typing":
                require(plain == [graph.path(role_id(LIB+".theorem"))], "wrong exact typing positional theorem")
            else:
                require(plain == [word for word in args if word.endswith((".theorem", ".linked-theorem", ".typing"))],
                        "unexpected verdict positional word")
            require(not values(args, "--antt") and not values(args, "--spec")
                    and not any(word.endswith(".antt") for word in args)
                    and "--untracked" not in args and not values(args, "--interface")
                    and not values(args, "--codegen-interface")
                    and not paths_of(graph, inputs, ".rti") and not paths_of(graph, inputs, ".rtc"),
                    "unexpected source/interface in typing or verdict")
        require(paths_of(graph, inputs, ".antt") == logical | ant_ids
                and not logical.intersection(ant_ids), "unselected or detached AnTT sources")
        records[name] = record

    contract_records = {}
    standard_contracts = {}
    standard_proofs = {}
    standard_bodies = {}

    def standard_proof_inputs(crate, action, args, own_number, theorem):
        root = crate_root(crate)
        require(args[-2:] == ["--untracked", root] and args.count(root) == 1
                and args.count("--untracked") == 1,
                "wrong pinned standard proof root")
        src_ids = source_inventory(crate, action, root)
        direct_ids, codegen_ids = interface_closure(action, args, crate, crate in STD_CONST_EVAL)
        expected = std_below(crate) | ({crate} if theorem else set())
        ids = selectors(action, args, "--contracts", ".contracts",
                        None if theorem else graph.path(own_number))
        actual, side_ids = set(), set()
        for cid in ids:
            dep, sides = contract(cid)
            require(dep not in actual, "competing standard contract role")
            actual.add(dep)
            side_ids.add(sides[".below"])
            if theorem and dep == crate:
                side_ids.add(sides[".records"])
        require(actual == expected, "wrong exact pinned standard contract dependency closure")
        require({i for i in graph.action_inputs(action) if ".contracts." in leaf(graph.path(i))} == side_ids
                and not any(".contracts." in leaf(word) for word in args),
                "wrong exact pinned standard contract side closure")
        lib_names = one(args, "--library-crates").split(",")
        libraries = {crate} if theorem else std_below(crate) | {crate}
        require(len(lib_names) == len(libraries) and set(lib_names) == libraries,
                "wrong pinned standard library selector")
        named = values(args, "--antt")
        prefix = str(PurePosixPath(root).parents[1]) + "/"
        allowed_prefix = (prefix+"proofs/",) if theorem else (prefix+"specs/", prefix+"lemmas/", prefix+"proofs/")
        scanned = [(i, word) for i, word in enumerate(args) if word.endswith(".antt")]
        require(not values(args, "--spec") and [word for _, word in scanned] == named
                and all(i and args[i-1] == "--antt" and "=" in word and
                        word.split("=", 1)[1].startswith(allowed_prefix) for i, word in scanned),
                "wrong exact pinned standard named AnTT sources")
        relative_named = [alias + "=" + path.removeprefix(prefix)
                          for alias, path in (word.split("=", 1) for word in named)]
        count, digest = STD_INVENTORY[crate][2 if theorem else 1]
        require(len(relative_named) == len(set(relative_named)) == count
                and logical_digest(relative_named) == digest,
                "incomplete or relabeled pinned standard AnTT inventory")
        ant_ids = {graph.source(action, word.split("=", 1)[1]) for word in named}
        logical = logic_by_kind[False][3]
        require(len(ant_ids) == len(named) and not logical.intersection(ant_ids)
                and paths_of(graph, graph.action_inputs(action), ".antt") == logical | ant_ids,
                "wrong exact pinned standard declared logical sources")
        return {"source_ids": sorted(src_ids), "interface_ids": direct_ids, "codegen_ids": codegen_ids,
                "contract_ids": sorted(ids), "side_ids": sorted(side_ids), "antt_ids": sorted(ant_ids)}

    def contract(number):
        if number in contract_records:
            return contract_records[number]
        path = graph.path(number)
        crate = leaf(path).removesuffix(".contracts")
        owner, folder = location(crate)
        require(path == str(folder / (crate + ".contracts")), "wrong exact contracts path")
        action = producer(number, owner, "RattleContracts")
        args = expanded_args(action)
        logic, hash_id, roots, logical = logic_by_kind[False]
        require(args[0] == graph.path(compiler_id) and graph.declared(action, args[0]) == compiler_id
                and args[1] == "contracts" and one(args, "--output") == path
                and one(args, "--crate-name") == crate.split(".")[0]
                and graph.declared(action, one(args, "--checked-logic")) == logic
                and graph.declared(action, one(args, "--logic-hashes")) == hash_id
                and values(args, "--logic") == roots
                and logical <= paths_of(graph, graph.action_inputs(action), ".antt")
                and not any(word.split("=",1)[0] in FORBIDDEN or word.startswith("--tests=") for word in args)
                and args.count("--tests") == int(crate == TEST) and "--no-fallback" not in args,
                "wrong exact contracts producer inputs")
        result = (crate, outputs(action, number, SIDE))
        if crate in STD:
            # Recursion descends strictly along the pinned std dependency DAG;
            # only the shared sliced theorem may select the crate's own contracts.
            standard_contracts[crate] = standard_proof_inputs(crate, action, args, number, False)
        contract_records[number] = result
        return result

    for name, (target, mnemonic, step) in roles.items():
        if step == "publish":
            continue
        identifier, action = by_name[name]
        args, inputs = argv[name], graph.action_inputs(action)
        if step in ("contracts", "theorem", "typing"):
            ids = selectors(action, args, "--contracts", ".contracts",
                            graph.path(identifier) if step == "contracts" else None)
            expected = STD.copy()
            if target in PROGRAMS:
                expected.add(TEST if target == PROGRAMS[0] else LIB)
            if step == "theorem" and (target == LIB or name == TEST + ".linked-theorem"):
                expected.add(target)
            actual, sides = set(), set()
            for number in ids:
                crate, made = contract(number)
                require(crate not in actual, "competing contract crate")
                actual.add(crate)
                suffix = ".layouts" if step == "typing" else ".below"
                sides.add(made[suffix])
                if step == "theorem" and crate == target:
                    sides.add(made[".records"])
            require(actual == expected, "wrong exact contracts closure")
            require({i for i in inputs if ".contracts." in leaf(graph.path(i))} == sides
                    and not any(".contracts." in leaf(word) for word in args),
                    "wrong exact same-producer side inputs")
            records[name].update(contracts=sorted(ids), side_ids=sorted(sides))
            if step == "typing":
                theorem = role_id(LIB + ".theorem")
                bind_arg(graph, action, args, theorem)
                require(args[-1] == graph.path(theorem)
                        and {i for i in inputs if leaf(graph.path(i)).endswith((".theorem", ".linked-theorem", ".typing"))} == {theorem},
                        "detached shared typing theorem")
                records[name]["theorem_input"] = theorem
        else:
            require(not values(args, "--contracts") and not any(".contracts" in leaf(graph.path(i)) for i in inputs),
                    "unexpected contract input in body or verdict")
        if step != "verdict":
            require(not values(args, "--bodies") and not values(args, "--image"), "unexpected verdict option")
            continue

        # Native verdict uses exact standard sliced theorems, the real
        # shared production typing or linked test theorem, and program theorem.
        library_target = TEST if target == PROGRAMS[0] else LIB
        selected = {role_id(library_target + (".linked-theorem" if library_target == TEST else ".typing")),
                    role_id(target + ".theorem")}
        words = [word for word in args if word.endswith((".theorem", ".linked-theorem", ".typing"))]
        proof_ids = {graph.declared(action, word) for word in words}
        require(len(proof_ids) == len(words)
                and selected <= proof_ids
                and proof_ids == {i for i in inputs if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))},
                "unselected or detached verdict proof")
        standard = set()
        for number in proof_ids-selected:
            path = graph.path(number)
            crate = leaf(path).removesuffix(".theorem")
            owner, folder = location(crate)
            require(crate in STD and crate not in standard and path == str(folder / (crate+".theorem")),
                    "wrong exact standard proof path")
            made = producer(number, owner, "RattleTheorem")
            words = expanded_args(made)
            logic, hashed, roots, logical = logic_by_kind[False]
            require(words[0] == graph.path(compiler_id) and graph.declared(made, words[0]) == compiler_id
                    and words[1] == "theorem" and one(words, "--output") == path
                    and one(words, "--crate-name") == crate
                    and graph.declared(made, one(words, "--checked-logic")) == logic
                    and graph.declared(made, one(words, "--logic-hashes")) == hashed
                    and values(words, "--logic") == roots
                    and sorted(values(words, "--unproved-module")) == sorted(STD_UNPROVED.get(crate,set()))
                    and words.count("--sliced") == 1
                    and not any(word.split("=",1)[0] in (FORBIDDEN-{"--sliced","--unproved-module"}) |
                                {"--no-fallback", "--tests", "--bodies", "--image"}
                                or word.startswith("--sliced=") for word in words),
                    "wrong pinned sliced standard proof")
            outputs(made, number, (".cache",))
            standard_proofs[crate] = standard_proof_inputs(crate, made, words, number, True)
            standard.add(crate)
        require(standard == STD, "wrong complete verdict standard proof closure")
        bodies = selectors(action, args, "--bodies", ".rtb")
        actual = set()
        for number in bodies:
            path = graph.path(number)
            crate = leaf(path).removesuffix(".rtb")
            owner, folder = location(crate)
            require(crate not in actual and path == str(folder / (crate+".rtb")), "wrong exact body path")
            made = producer(number, owner, "RattleBodies")
            words = expanded_args(made)
            require(words[0] == graph.path(compiler_id) and graph.declared(made, words[0]) == compiler_id
                    and words[1] == "bodies" and one(words, "--output") == path,
                    "wrong actual body producer")
            if crate in (library_target, target):
                require(number == role_id(crate+".rtb"), "wrong actual scoped bodies ID")
            else:
                require(crate in STD and one(words, "--crate-name") == crate
                        and one(words, "--library-crates") == crate
                        and not any(word.split("=",1)[0] in FORBIDDEN | {
                            "--no-fallback", "--tests", "--logic", "--logic-hashes", "--checked-logic",
                            "--contracts", "--antt", "--spec", "--bodies", "--image", "--untracked"}
                            for word in words), "wrong pinned standard body command")
                export = unique_output(str(folder / (crate+".rtg")))
                require(graph.producer(export) is made
                        and {int(i) for i in made["outputIds"]} == {number, export}
                        and one(words, "--export-output") == graph.path(export),
                        "wrong pinned standard body export")
                root = crate_root(crate)
                require(words[-1] == root and words.count(root) == 1, "wrong pinned standard body root")
                src_ids = source_inventory(crate, made, root)
                direct_ids, layout_ids = interface_closure(made, words, crate, True)
                require(not any(".contracts" in leaf(graph.path(i))
                            or graph.path(i).endswith((".theorem", ".typing", ".linked-theorem", ".rtb", ".antt"))
                            for i in graph.action_inputs(made)), "unexpected proof input in standard body")
                record = {"source_ids": sorted(src_ids), "interface_ids": direct_ids, "codegen_ids": layout_ids,
                          "output_id": number, "export_id": export}
                require(record["source_ids"] == standard_proofs[crate]["source_ids"]
                        == standard_contracts[crate]["source_ids"]
                        and direct_ids == standard_proofs[crate]["interface_ids"]
                        == standard_contracts[crate]["interface_ids"], "detached standard body/proof/contract source")
                standard_bodies[crate] = record
            actual.add(crate)
        require(actual == STD | {library_target,target}, "wrong complete native body closure")
        require(not values(args, "--image") and not any(graph.path(i).endswith(".verdict.axioms") for i in inputs),
                "unexpected conditional image or axiom ledger")
        records[name].update(proof_ids=sorted(proof_ids), body_ids=sorted(bodies), no_fallback=True)
    return {"compiler_id": compiler_id, "compiler_source_id": compiler_source,
            "hash_producers": hash_records, "roles": records, "interfaces": interface_records,
            "standard_contracts": standard_contracts, "standard_proofs": standard_proofs,
            "standard_bodies": standard_bodies, "foreign_axioms": 0}


def controls(value, report):
    graph = Graph(value)
    def action_index(filename):
        found = [i for i, action in enumerate(graph.actions)
                 if any(leaf(graph.path(n)) == filename for n in action.get("outputIds", []))]
        require(len(found) == 1, "wrong finite control role")
        return found[0]

    def change_args(index, edit):
        bad = copy.deepcopy(value)
        action = bad["actions"][index]
        args = expanded_args(action)
        edit(args)
        action["arguments"], action["paramFiles"] = args, []
        return bad

    def change_inputs(index, edit, bad=None):
        bad = copy.deepcopy(value) if bad is None else bad
        action = bad["actions"][index]
        ids = graph.action_inputs(graph.actions[index]).copy()
        edit(ids)
        n = max(int(item["id"]) for item in bad["depSetOfFiles"]) + 1
        bad["depSetOfFiles"].append({"id":n, "directArtifactIds": sorted(ids)})
        action["inputDepSetIds"] = [n]
        return bad

    def remove_selector(args, flag, word):
        i = args.index(word)
        require(i and args[i-1] == flag, "wrong control selector")
        del args[i-1:i+1]

    def reject(name, bad, expected):
        require(bad != value, "non-mutating graph control")
        try:
            verify(bad)
        except AssertionError as error:
            require(expected in str(error), "graph control rejected for unrelated reason: " + name)
            return name
        raise AssertionError("accepted corrupt graph: " + name)

    results = []
    t = action_index(LIB+".theorem")
    tc = action_index(TEST+".linked-theorem")
    contract = action_index(LIB+".contracts")
    y = action_index(LIB+".typing")
    verdict = action_index("backend_test.verdict")
    publish = action_index("backend_test")
    hash_stage = action_index("logic.hashes")
    args = expanded_args(graph.actions[t])
    own = one(expanded_args(graph.actions[contract]), "--output")
    own_id = graph.declared(graph.actions[t], own)
    scope_source = graph.source(graph.actions[t], "src/dml.rt")
    std = next(word for word in values(args, "--interface") if leaf(word) == "std.rti")
    std_id = graph.declared(graph.actions[t], std)
    std_contract = next(word for word in values(args, "--contracts") if leaf(word) == "std.contracts")
    std_contract_id = graph.declared(graph.actions[t], std_contract)
    std_layout = next(word for word in values(args, "--codegen-interface") if leaf(word) == "std.rtc")
    std_layout_id = graph.declared(graph.actions[t], std_layout)
    cache_id = next(int(i) for i in graph.actions[contract]["outputIds"] if graph.path(i) == own+".cache")
    results.append(reject("missing actual production source", change_inputs(t, lambda ids: ids.remove(scope_source)),
                          "missing or competing exact declared input"))
    results.append(reject("missing test theorem source", change_inputs(tc, lambda ids: ids.remove(graph.source(graph.actions[tc], "src/dml.rt"))),
                          "missing or competing exact declared input"))
    results.append(reject("forbidden unproved module", change_args(t, lambda words: words.extend(["--unproved-module", "dml"])),
                          "wrong exact scoped command or proof flags"))
    results.append(reject("forbidden fallback", change_args(verdict, lambda words: words.append("--fallback=always")),
                          "wrong exact scoped command or proof flags"))
    results.append(reject("forbidden native axiom", change_args(verdict, lambda words: words.extend(["--axiom", "Unapproved.axiom"])),
                          "wrong exact scoped command or proof flags"))
    results.append(reject("missing selected proof", change_args(t, lambda words: remove_selector(words, "--antt", "Lib.antt=proofs/Lib.antt")),
                          "wrong exact local AnTT selectors"))
    results.append(reject("bare local proof word", change_args(t, lambda words: words.insert(-2, "proofs/Lib.antt")),
                          "wrong exact crate root"))
    invariant = "Invariants.antt=proofs/Invariants.antt"
    results.append(reject("missing selected decimal loop invariant", change_args(t, lambda words:
                          remove_selector(words, "--antt", invariant)), "wrong exact local AnTT selectors"))
    invariant_id = graph.source(graph.actions[tc], "proofs/Invariants.antt")
    results.append(reject("detached selected decimal loop invariant source",
                          change_inputs(tc, lambda ids: ids.remove(invariant_id)),
                          "missing or competing exact declared input"))
    results.append(reject("detached own linked contracts", change_inputs(t, lambda ids: ids.remove(own_id)),
                          "missing or competing exact declared input"))
    results.append(reject("own contracts output is an input", change_inputs(contract, lambda ids: ids.add(own_id)),
                          "invalid own output role"))
    results.append(reject("unselected private contracts cache", change_inputs(t, lambda ids: ids.add(cache_id)),
                          "wrong exact same-producer side inputs"))
    results.append(reject("missing direct interface pair", change_inputs(t, lambda ids: ids.remove(std_id),
        change_args(t, lambda words: remove_selector(words, "--interface", std))), "wrong exact direct interfaces"))
    results.append(reject("missing direct codegen pair", change_inputs(t, lambda ids: ids.remove(std_layout_id),
        change_args(t, lambda words: remove_selector(words, "--codegen-interface", std_layout))),
                          "wrong exact codegen-interface closure"))
    # Correlated omission must remove its own legitimate .below as well so
    # the exact closure check, not an incidental detached side, rejects it.
    std_below = graph.declared(graph.actions[t], std_contract+".below")
    results.append(reject("missing complete standard contracts pair", change_inputs(t,
        lambda ids: ids.difference_update({std_contract_id,std_below}),
        change_args(t, lambda words: remove_selector(words, "--contracts", std_contract))),
                          "wrong exact contracts closure"))
    logic_word = values(args,"--logic")[0]
    results.append(reject("missing pinned named logic root", change_args(t, lambda words: remove_selector(words, "--logic", logic_word)),
                          "wrong exact scoped logic inputs"))
    previous = next(i for i in graph.action_inputs(graph.actions[hash_stage]) if leaf(graph.path(i)) == "stated_logic.hashes")
    results.append(reject("missing hash predecessor", change_inputs(hash_stage, lambda ids: ids.remove(previous)),
                          "wrong exact logical hash predecessor"))
    theorem_path = next(graph.path(i) for i in graph.actions[t]["outputIds"] if leaf(graph.path(i)) == LIB+".theorem")
    theorem_id = graph.declared(graph.actions[y], theorem_path)
    results.append(reject("detached shared typing", change_inputs(y, lambda ids: ids.remove(theorem_id)),
                          "missing or competing exact declared input"))
    vwords = expanded_args(graph.actions[verdict])
    body = next(word for word in values(vwords,"--bodies") if leaf(word) == "std.rtb")
    body_id = graph.declared(graph.actions[verdict],body)
    results.append(reject("omitted exact standard body", change_inputs(verdict, lambda ids: ids.remove(body_id),
        change_args(verdict, lambda words: remove_selector(words, "--bodies", body))),
                          "wrong complete native body closure"))
    std_proof = next(word for word in vwords if leaf(word) == "std.theorem")
    std_proof_id = graph.declared(graph.actions[verdict],std_proof)
    results.append(reject("omitted exact standard theorem", change_inputs(verdict, lambda ids: ids.remove(std_proof_id),
        change_args(verdict, lambda words: words.remove(std_proof))),
                          "wrong complete verdict standard proof closure"))
    v_id = next(int(i) for i in graph.actions[verdict]["outputIds"] if leaf(graph.path(i)) == "backend_test.verdict")
    results.append(reject("detached published executable", change_inputs(publish, lambda ids: ids.remove(v_id)),
                          "detached native publish"))
    # Perturb actual standard source/contract/interface/body dependencies,
    # not a synthetic graph or unrelated action. Each controlled omission
    # retains the other real inputs and must reach its intended rule.
    iface = action_index("std.rti")
    std_source = next(i for i in graph.action_inputs(graph.actions[iface])
                      if graph.path(i).endswith("/library/std/src/lib.rt"))
    def replace_value(words, flag, value):
        words[words.index(flag)+1] = value
    results.append(reject("wrong standard interface source root",
        change_args(iface, lambda words: words.__setitem__(-1, "decoy.rt")),
        "wrong exact interface source root"))
    results.append(reject("wrong standard interface library selector",
        change_args(iface, lambda words: replace_value(words, "--library-crates", "decoy")),
        "wrong pinned interface library selector"))
    iface_words = expanded_args(graph.actions[iface])
    layout_word = values(iface_words, "--codegen-interface")[0]
    layout_id = graph.declared(graph.actions[iface], layout_word)
    results.append(reject("detached standard interface codegen dependency",
        change_inputs(iface, lambda ids: ids.remove(layout_id)),
        "wrong exact codegen-interface closure"))
    proof = action_index("std.theorem")
    pwords = expanded_args(graph.actions[proof])
    results.append(reject("wrong standard theorem library selector",
        change_args(proof, lambda words: replace_value(words, "--library-crates", "decoy")),
        "wrong pinned standard library selector"))
    logical_source = next(i for i in graph.action_inputs(graph.actions[proof])
                          if graph.path(i).endswith(".antt") and "/logic/" in graph.path(i))
    results.append(reject("missing standard theorem logical source",
        change_inputs(proof, lambda ids: ids.remove(logical_source)),
        "wrong exact pinned standard declared logical sources"))
    own_contract = next(w for w in values(pwords, "--contracts") if leaf(w) == "std.contracts")
    own_cid = graph.declared(graph.actions[proof], own_contract)
    own_below = graph.declared(graph.actions[proof], own_contract+".below")
    own_records = graph.declared(graph.actions[proof], own_contract+".records")
    results.append(reject("missing standard theorem own contract bundle",
        change_inputs(proof, lambda ids: ids.difference_update({own_cid,own_below,own_records}),
            change_args(proof, lambda words: remove_selector(words, "--contracts", own_contract))),
        "wrong exact pinned standard contract dependency closure"))
    results.append(reject("missing standard own theorem record side",
        change_inputs(proof, lambda ids: ids.remove(own_records)),
        "wrong exact pinned standard contract side closure"))
    c = action_index("std.contracts")
    results.append(reject("missing actual standard contract source",
        change_inputs(c, lambda ids: ids.remove(std_source)),
        "missing or competing exact declared input"))
    results.append(reject("wrong standard contract library selector",
        change_args(c, lambda words: replace_value(words, "--library-crates", "std")),
        "wrong pinned standard library selector"))
    body_index = action_index("std.rtb")
    results.append(reject("missing actual standard body source",
        change_inputs(body_index, lambda ids: ids.remove(std_source)),
        "missing or competing exact declared input"))
    body_words = expanded_args(graph.actions[body_index])
    body_layout = values(body_words, "--codegen-interface")[0]
    body_layout_id = graph.declared(graph.actions[body_index], body_layout)
    results.append(reject("detached standard body layout",
        change_inputs(body_index, lambda ids: ids.remove(body_layout_id)),
        "wrong exact codegen-interface closure"))
    linux_checked = action_index("checked_linux_logic")
    def remove_linux_copy(words):
        core_path = next(graph.path(i) for i in graph.action_inputs(graph.actions[linux_checked])
                         if leaf(graph.path(i)) == "checked_logic")
        output = next(graph.path(i) for i in graph.actions[linux_checked]["outputIds"])
        copy_word = "cp -RL " + core_path + "/. " + output
        matches = [i for i, word in enumerate(words) if copy_word in word]
        require(len(matches) == 1, "wrong real Linux copy control")
        words[matches[0]] = words[matches[0]].replace(copy_word, "false", 1)
    results.append(reject("wrong exact checked Linux copy",
        change_args(linux_checked, remove_linux_copy), "checked Linux logic does not copy exact checked base"))
    # Raw actual-copy shell controls ensure that valid commands cannot be
    # merely mentioned in a comment, supplied after an earlier command, or
    # passed to a substituted interpreter. The pinned invocation is exact.
    for stage_name in ("compiler_logic", "stated_logic", "logic", "linux_logic"):
        stage_index = action_index(stage_name + ".hashes")
        for label, edit in (
                ("wrong launcher", lambda words: words.__setitem__(0, "/bin/false")),
                ("earlier unrelated command", lambda words: words.insert(2, "exit 0")),
                ("unexpected trailing argument", lambda words: words.append("ignored"))):
            results.append(reject(stage_name + " " + label, change_args(stage_index, edit),
                                  "wrong exact logical hash action shell"))
    for name in ("checked_logic", "checked_linux_logic"):
        checked_index = action_index(name)
        shell_reason = ("checked Linux logic does not copy exact checked base"
                        if name == "checked_linux_logic" else "checked logic does not use exact compiler")
        results.append(reject(name + " wrong launcher",
            change_args(checked_index, lambda words: words.__setitem__(0, "/bin/false")),
            "checked logic does not use exact compiler"))
        results.append(reject(name + " invalid shell padding",
            change_args(checked_index, lambda words: words.__setitem__(3, "decoy")),
            "checked logic does not use exact compiler"))
        results.append(reject(name + " forged shell prefix",
            change_args(checked_index, lambda words: words.__setitem__(2, "exit 0\n" + words[2])),
            shell_reason))
        results.append(reject(name + " wrong compiler thread arg",
            change_args(checked_index, lambda words: replace_value(words, "--threads", "1")),
            "wrong exact checked logic compiler arguments"))
    # Correlate omission across all actual faces of one immutable crate,
    # including the compiled interface and body. Equality alone would accept
    # an identically incomplete set, so require the pinned file inventory.
    omitted = next(i for i in graph.action_inputs(graph.actions[iface])
                   if "/library/std/src/" in graph.path(i)
                   and graph.path(i).endswith(".rt") and i != std_source)
    correlated = None
    for target_index in (iface, c, proof, body_index):
        require(omitted in graph.action_inputs(graph.actions[target_index]),
                "missing real correlated standard source control")
        correlated = change_inputs(target_index, lambda ids: ids.remove(omitted), correlated)
    results.append(reject("correlated omitted standard module in four faces", correlated,
                          "incomplete pinned standard source inventory"))
    # Remove a genuine named proof/spec source along with its selector;
    # then relabel another genuine value without touching the actual file.
    for label, target_index in (("contract", c), ("theorem", proof)):
        named_word = values(expanded_args(graph.actions[target_index]), "--antt")[0]
        named_id = graph.declared(graph.actions[target_index], named_word.split("=", 1)[1])
        results.append(reject("correlated omitted standard " + label + " AnTT selector and source",
            change_inputs(target_index, lambda ids: ids.remove(named_id),
                change_args(target_index, lambda words: remove_selector(words, "--antt", named_word))),
            "incomplete or relabeled pinned standard AnTT inventory"))
        results.append(reject("relabeled standard " + label + " AnTT selector",
            change_args(target_index, lambda words: words.__setitem__(
                words.index(named_word), "Decoy.antt=" + named_word.split("=", 1)[1])),
            "incomplete or relabeled pinned standard AnTT inventory"))
    exclusions = values(expanded_args(graph.actions[proof]), "--unproved-module")
    require(exclusions, "missing real standard omission control")
    results.append(reject("repeated pinned standard theorem exclusion",
        change_args(proof, lambda words: words.__setitem__(slice(-2,-2),
                    ["--unproved-module", exclusions[0]])), "repeated flag value"))
    require(len(results) == 59, "wrong graph control count")
    require(verify(copy.deepcopy(value)) == report, "equivalent graph copy differs")
    return results


def main():
    if len(sys.argv) != 7:
        raise SystemExit("usage: check_dml_graph.py GRAPH OUTPUT HEAD BASE RATTLE BAZEL")
    graph_file, output, head, base, compiler, bazel = sys.argv[1:]
    require(re.fullmatch(r"[0-9a-f]{40}", head) is not None and
            (not base or re.fullmatch(r"[0-9a-f]{40}", base) is not None)
            and compiler == "3237c1496bb7566637d2bacf51c67d8c984d4e56" and bazel == "9.3.1",
            "wrong exact association or toolchain")
    raw = Path(graph_file).read_bytes()
    value = json.loads(raw)
    report = verify(value)
    report["finite_controls"] = controls(value, report)
    report.update(head=head, base=base, compiler=compiler, bazel=bazel,
                  raw_graph_sha256=hashlib.sha256(raw).hexdigest())
    Path(output).write_text(json.dumps(report, sort_keys=True, indent=2)+"\n")
    print("Exact native DML proof, source, contract, checked logic and publish graph checked; "
          + str(len(report["finite_controls"])) + " malformed actual graph copies rejected")


if __name__ == "__main__":
    main()
