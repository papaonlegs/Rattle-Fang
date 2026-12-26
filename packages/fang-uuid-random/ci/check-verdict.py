"""Hosted-only exact UUIDv7 projection/conditional verdict graph witness.

The retained record consists of selected producer/input identities, finite
checks and hashes; no raw graph, command, argument file or environment.
"""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys

FOREIGN = sorted([
    "fang_tls_open", "fang_tls_read", "fang_tls_write", "fang_tls_close",
    "fang_crypto_sha256", "fang_crypto_hmac_sha256", "fang_crypto_pbkdf2_sha256",
    "fang_crypto_random_fill", "fang_crypto_cleanse", "fang_crypto_constant_time_eq",
])


def require(condition, message):
    if not condition:
        raise AssertionError(message)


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

        def expand(args, active):
            for arg in args:
                if arg.startswith("@"):
                    name = arg[1:]
                    require(name in params and name not in active, "unresolved or cyclic parameter file")
                    yield from expand(params[name], active | {name})
                else:
                    yield arg
        return list(expand(action["arguments"], set()))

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


REPO = r"@{1,2}rattle(?:[+~][^/]*)?"
EXTERNAL = r"@{{1,2}}{}(?:[+~][^/]*)?//:{}"
TARGETS = {"uuid_random_test_harness": "external/{rattle}/bazel/harness/plain.rt",
           "consumer": "main.rt", "failure_consumer": "failure.rt"}
AXIOMS = sorted("fang_tls_openssl::ffi::" + name for name in FOREIGN)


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


# The pinned compiler's hosted.rt writes axioms::list verbatim; axioms.rt
# emits the heading, full three-line records, and exact trust disclaimer.
# All three executable verdicts in both historical provider arms had these
# exact foreign type/signature records. No extra logic axiom is authorized.
LEDGER_HEADING = "this verdict is conditional: the program's MIR keeps `main`'s contract if these axioms hold\n\n"
LEDGER_FOOTER = "Each also says that what it gives is valid at its type, and that it doesn't exit unless it is unconfined.\nNo theorem covers the executable. It also trusts the backend, the link, libc and all other code in the image.\n"
LEDGER_BLOCKS = (
    "axiom fang_tls_openssl::ffi::fang_tls_open, of the symbol `fang_tls_open`\n    // Its type is `fn(i32, core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, u64, &'2 mut i32) -> u64`.\n    pub safe fn fang_tls_open(fd: i32, identity: &[u8], ca_file: &[u8], timeout_ms: u64, error: &mut i32) -> u64;",
    "axiom fang_tls_openssl::ffi::fang_tls_read, of the symbol `fang_tls_read`\n    // Its type is `fn(u64, core::slice::MutSlice<'0, u8>, u64) -> i32`.\n    pub safe fn fang_tls_read(handle: u64, data: &mut [u8], timeout_ms: u64) -> i32;",
    "axiom fang_tls_openssl::ffi::fang_tls_write, of the symbol `fang_tls_write`\n    // Its type is `fn(u64, core::slice::RefSlice<'0, u8>, u64) -> i32`.\n    pub safe fn fang_tls_write(handle: u64, data: &[u8], timeout_ms: u64) -> i32;",
    "axiom fang_tls_openssl::ffi::fang_tls_close, of the symbol `fang_tls_close`\n    // Its type is `fn(u64) -> ()`.\n    pub safe fn fang_tls_close(handle: u64);",
    "axiom fang_tls_openssl::ffi::fang_crypto_sha256, of the symbol `fang_crypto_sha256`\n    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::MutSlice<'1, u8>) -> bool`.\n    pub safe fn fang_crypto_sha256(data: &[u8], output: &mut [u8]) -> bool;",
    "axiom fang_tls_openssl::ffi::fang_crypto_hmac_sha256, of the symbol `fang_crypto_hmac_sha256`\n    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, core::slice::MutSlice<'2, u8>) -> bool`.\n    pub safe fn fang_crypto_hmac_sha256(key: &[u8], data: &[u8], output: &mut [u8]) -> bool;",
    "axiom fang_tls_openssl::ffi::fang_crypto_pbkdf2_sha256, of the symbol `fang_crypto_pbkdf2_sha256`\n    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>, u32, core::slice::MutSlice<'2, u8>) -> bool`.\n    pub safe fn fang_crypto_pbkdf2_sha256(password: &[u8], salt: &[u8], iterations: u32, output: &mut [u8]) -> bool;",
    "axiom fang_tls_openssl::ffi::fang_crypto_random_fill, of the symbol `fang_crypto_random_fill`\n    // Its type is `fn(core::slice::MutSlice<'0, u8>) -> bool`.\n    pub safe fn fang_crypto_random_fill(output: &mut [u8]) -> bool;",
    "axiom fang_tls_openssl::ffi::fang_crypto_cleanse, of the symbol `fang_crypto_cleanse`\n    // Its type is `fn(core::slice::MutSlice<'0, u8>) -> ()`.\n    pub safe fn fang_crypto_cleanse(data: &mut [u8]);",
    "axiom fang_tls_openssl::ffi::fang_crypto_constant_time_eq, of the symbol `fang_crypto_constant_time_eq`\n    // Its type is `fn(core::slice::RefSlice<'0, u8>, core::slice::RefSlice<'1, u8>) -> bool`.\n    pub safe fn fang_crypto_constant_time_eq(a: &[u8], b: &[u8]) -> bool;",
)


def exact_ledger(raw):
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AssertionError("invalid conditional ledger encoding")
    require(text.startswith(LEDGER_HEADING) and text.endswith(LEDGER_FOOTER),
            "wrong exact conditional ledger heading or disclaimer")
    payload = text[len(LEDGER_HEADING):-len(LEDGER_FOOTER)]
    require(payload.endswith("\n\n"), "wrong conditional ledger block framing")
    actual = payload[:-2].split("\n\n")
    require(sorted(actual) == sorted(LEDGER_BLOCKS),
            "not exactly the ten approved full foreign type/signature records")
    return sorted(block.split("\n", 1)[0] for block in actual)


def ledger_controls(raw):
    expected = exact_ledger(raw)
    corruptions = [
        raw.replace(b"this verdict is conditional:", b"this verdict is unconditional:", 1),
        raw.replace(b"fn(i32,", b"fn(i64,", 1),
        raw.replace(b"fd: i32", b"fd: i64", 1),
        raw.replace(b"pub safe fn", b"pub unsafe fn", 1),
        raw.replace(b"Each also says", b"Some also say", 1),
        raw + b"\nthis verdict is conditional: its proofs may use these axioms\nother\n",
        raw.replace(LEDGER_BLOCKS[0].encode() + b"\n\n", b"", 1),
        raw.replace(LEDGER_BLOCKS[1].encode(), LEDGER_BLOCKS[0].encode(), 1),
        raw.replace(b"\n", b"\r\n"),
        raw + b"\x00",
    ]
    for candidate in corruptions:
        require(candidate != raw, "ledger control did not change the record")
        try:
            exact_ledger(candidate)
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted corrupt full ledger")
    reordered = (LEDGER_HEADING + "\n\n".join(reversed(LEDGER_BLOCKS)) +
                 "\n\n" + LEDGER_FOOTER).encode()
    require(exact_ledger(reordered) == expected, "equivalent ledger ordering rejected")
    return len(corruptions)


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



# The exact official pinned source inventories, independently checked
# against all six historical verdict input listings (1759 paths), and the
# standard-library configured source listings. Compact digests cover sorted
# UTF-8 JSON arrays of every relative path, including nested sources.
PINNED_LOGIC_INVENTORY = {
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
PINNED_STD_INVENTORY = {
    "core": ((401, "b2866b2568fa2945c29789256ceab0cc9c489b6c6585e914c224c6e6110fb111"), (335, "ca0a524bf6207fa3b2bd49f2923be4bc985982e1bc8705f298cc6768aa88129b"), (641, "6bc149f45a39207c34398dd213c695b8d23e3fe6a51505d63ef46461e96a4b8c")),
    "os": ((8, "e46001ec422319e0f891aec4975f5b7175f0a5f31b1a954c7dc99cc4f1fe17b6"), (32, "91338f2319b1305fccb71fca83e4cce5c18d59177c48aadf5947a9710fed60a7"), (33, "2d5263276104197340b5b1ec9f5b274cf3b7e31d67a0ae9abb5eea8fffc63030")),
    "access": ((1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"), (8, "783f44977afc16c91a52d3d3e29b4bf91730e55e37f0e0a01026ec547fc45fb1"), (0, "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945")),
    "global": ((1, "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"), (3, "3b0b9f1f60da1d9edfa559c90e7048784af9a96a74c867b032e41ae7216f3729"), (1, "499556ef78a6f28553e0061e5edd676fdfb1dcf3e576af4cf4cea47f5d89058b")),
    "alloc": ((40, "0a2159ff7872904908a03d6c53488fe6232e993414d95c932570b4a615903c3e"), (37, "b5fc10acce3f97f1d9f47b4828c59b9871462e9cf1fb0acaee8a10062c6ca561"), (75, "28554ae1234aec77f428a3300e761a713bf9b57fafbc6778b1e286f5ddae5c63")),
    "heap": ((28, "192dcfa0a0a6253b522a98014b689081cfe7002789affd5a3ef6f8aafd35afcd"), (28, "2718d734d2864117b1d7f93e625dac649af8afd8f970227fa8fdd0e96bc7d971"), (125, "115111163a139afbba1511e64aea76b521d8d52d48a5495c6d4f15c6e2833641")),
    "std": ((345, "d863b8da3edc5e97cc942e74ce355ef047640dbd8181db30b6bf41378790bbec"), (137, "715b8fc4e47694de728307fde0d63a7e5c84f6be60b48b67a622132f73298615"), (401, "37ff72e63d92e465e60118427e7bc0dcb3efd6ff3a536c75a546ee29fe45cac1")),
}


def exact_inventory(paths, expected, message):
    ordered = sorted(paths)
    digest = hashlib.sha256(json.dumps(ordered, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    require(len(ordered) == len(set(ordered)) and (len(ordered), digest) == expected, message)
    return ordered


STD_ORDER = ("core", "os", "access", "global", "alloc", "heap", "std")
STD_DIRECT = {
    "core": (), "os": ("core",), "access": ("core", "os"),
    "global": ("core",), "alloc": ("core", "global"),
    "heap": ("core", "access", "os"),
    "std": ("core", "access", "alloc", "global", "heap", "os"),
}
# Approved, pinned standard library exceptions only, NOT application proof
# selection. These are frozen by the seven upstream BUILD.bazel inputs.
STD_UNPROVED = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved", "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
}
STD_CONST_EVAL = {"alloc", "heap", "std"}


def std_closure(name):
    result = set(STD_DIRECT[name])
    for dependency in STD_DIRECT[name]:
        result.update(std_closure(dependency))
    return result


# Only the fixed flags produced by the selected package BUILD targets.
# The --untracked root is a value; typing takes its theorem as a bare word
# and verdict takes its postorder theorem list. Do not admit an unused flag
# with a value that only looks like an input.
COMMON_FLAGS = {"--crate-name", "--output", "--threads", "--logic", "--logic-hashes", "--checked-logic"}
ROLE_FLAGS = {
    "contracts": COMMON_FLAGS | {"--library-crates", "--tests", "--interface", "--contracts", "--antt", "--untracked"},
    "theorem": COMMON_FLAGS | {"--tests", "--interface", "--contracts", "--antt", "--spec", "--untracked"},
    "typing": COMMON_FLAGS | {"--contracts"},
    "verdict": COMMON_FLAGS | {"--axiom", "--image", "--no-fallback", "--foreign-stack", "--bodies"},
}
PLAIN_FLAGS = {"--tests", "--no-fallback"}


def plain_words(argv, step):
    words, i = [], 2
    while i < len(argv):
        arg = argv[i]
        i += 1
        if not arg.startswith("-"):
            words.append(arg)
            continue
        require(arg in ROLE_FLAGS[step], "unknown selected package proof flag")
        if arg not in PLAIN_FLAGS:
            require(i < len(argv) and not argv[i].startswith("-"), "missing package proof flag value")
            i += 1
    require(re.fullmatch(r"[1-9][0-9]*", flag_value(argv, "--threads")) is not None,
            "wrong proof thread count")
    return words


def verify(value, provider, target, ledger, head):
    require(provider in ("system", "isolated") and target in TARGETS,
            "unsupported provider or exact target")
    require(re.fullmatch(r"[0-9a-f]{40}", head) is not None, "invalid source head")
    graph = Graph(value)
    output_producers, path_ids = {}, {}
    for identifier in graph.artifacts:
        path_ids.setdefault(graph.path(identifier), []).append(identifier)
    for action in graph.actions:
        for identifier in action.get("outputIds", []):
            output_producers.setdefault(int(identifier), []).append(action)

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

    verdict, verdict_id = producer(target + ".verdict", "//:" + target, "RattleVerdict")
    directory = Path(graph.path(verdict_id)).parent
    require(len(directory.parts) == 3 and directory.parts[0] == "bazel-out"
            and directory.parts[-1] == "bin"
            and re.fullmatch(r"[A-Za-z0-9._+~-]+", directory.parts[1]) is not None,
            "wrong verdict configuration")
    linux, linux_id = producer("checked_linux_logic",
        REPO + r"//bazel:checked_linux_logic", "RattleLogic")
    linux_hash, linux_hash_id = producer("linux_logic.hashes", REPO + r"//bazel:linux_logic")
    core, core_id = producer("checked_logic", REPO + r"//bazel:checked_logic", "RattleLogic")
    core_hash, core_hash_id = producer("logic.hashes", REPO + r"//bazel:logic")
    require(linux_hash_id in graph.inputs(linux) and core_id in graph.inputs(linux)
            and core_hash_id in graph.inputs(core) and core_hash_id in graph.inputs(linux_hash),
            "detached checked logic or hash producer")
    records = {name: graph.describe(action, identifier) for name, action, identifier in (
        ("linux_logic", linux, linux_id), ("linux_hash", linux_hash, linux_hash_id),
        ("core_logic", core, core_id), ("core_hash", core_hash, core_hash_id))}
    checked = {}
    compiler = None

    def checked_action(name, action, identifier, step, crate, tests=False):
        nonlocal compiler
        argv = graph.command(action)
        require(len(argv) >= 3 and argv[1] == step and Path(argv[0]).name == "rattle"
                and Path(argv[0]).parent.parent == directory / "external"
                and re.fullmatch(r"rattle(?:[+~][^/]*)?", Path(argv[0]).parent.name)
                and flag_value(argv, "--output") == graph.path(identifier)
                and flag_value(argv, "--crate-name") == crate
                and argv.count("--tests") == int(tests)
                and not any(arg.startswith("--tests=") for arg in argv)
                and not forbidden(argv, ["--fallback", "--unproved-module", "--unproved",
                                         "--if-io-tests", "--sliced"]),
                "wrong selected proof command: " + name)
        selected_compiler = (argv[0], declared(action, argv[0]))
        if compiler is None:
            compiler = selected_compiler
            executable, eid = compiler
            repository = Path(executable).parent.name
            compiler_producers = output_producers.get(eid, [])
            require(len(compiler_producers) == 1
                    and re.fullmatch(r"@@?" + re.escape(repository) + r"//:bootstrapped",
                                     graph.owner(compiler_producers[0])) is not None
                    and compiler_producers[0]["mnemonic"] == "Genrule",
                    "wrong exact bootstrapped compiler producer")
            build_source = "external/" + repository + "/build/rattle"
            build_input = declared(compiler_producers[0], build_source, source=True)
            record = graph.describe(compiler_producers[0], eid)
            record["checked_inputs"] = {build_source: build_input}
            records["bootstrapped_compiler"] = record
            # The pinned _checked_logic_impl invokes the very same executable
            # in its run_shell command, after copying any checked base.
            for action_name, checked_logic in (("linux_logic", linux), ("core_logic", core)):
                logic_args = graph.command(checked_logic)
                require(eid in graph.inputs(checked_logic)
                        and sum(word.count('exec ' + executable + ' "$@"')
                                for word in logic_args) == 1,
                        "checked logic does not use exact compiler")
                require(not forbidden(logic_args, ["--axiom", "--unproved", "--unproved-module",
                                                   "--fallback", "--if-io-tests", "--sliced"]),
                        "unexpected checked logic proof policy")
                records[action_name]["compiler"] = eid
        require(compiler == selected_compiler, "different checked compiler")
        owner = graph.owner(action)
        if owner.startswith("//:"):
            expected_output = str(directory / name)
        else:
            matched_owner = re.fullmatch(r"@@?([^/]+)//([^:]*):([^:]+)", owner)
            require(matched_owner is not None, "unknown selected proof owner")
            repo, package, _ = matched_owner.groups()
            expected_output = str(directory / "external" / repo / package / name)
        require(graph.path(identifier) == expected_output, "relocated selected proof output")
        outputs = [graph.path(i) for i in action["outputIds"]]
        require(outputs.count(graph.path(identifier) + ".cache") == 1,
                "missing proof cache output")
        axiom_outputs = [path for path in outputs if path.endswith(".verdict.axioms")]
        if step == "verdict":
            require(argv.count("--no-fallback") == 1
                    and not any(arg.startswith("--no-fallback=") for arg in argv)
                    and sorted(values(argv, "--axiom")) == AXIOMS
                    and axiom_outputs == [graph.path(identifier) + ".axioms"],
                    "incorrect exact conditional axioms or fallback")
            logic_id, hash_id = linux_id, linux_hash_id
        else:
            require(not forbidden(argv, ["--no-fallback", "--axiom"]) and not axiom_outputs,
                    "unexpected fallback/axioms in library action")
            logic_id, hash_id = core_id, core_hash_id
        flags = {"--checked-logic": graph.flag_input(action, argv, "--checked-logic", logic_id),
                 "--logic-hashes": graph.flag_input(action, argv, "--logic-hashes", hash_id)}
        require(Path(flags["--checked-logic"]).parent == Path(argv[0]).parent / "bazel"
                and Path(flags["--logic-hashes"]).parent == Path(argv[0]).parent / "bazel",
                "wrong compiler/logic repository")
        # At this pin every .contracts input in a crate/proof step has its
        # own named selector, including the shared typing step. Bind both
        # directions and require the unique producing contracts action.
        names = values(argv, "--contracts")
        args = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(".contracts")]
        # A RattleContracts action names its own primary file once as the
        # already validated --output, not as a dependency selector. Only
        # that exact output role is excluded; self-input or another use of
        # the same file is never accepted.
        own_output = graph.path(identifier)
        if step == "contracts":
            outputs_as_words = [i for i, arg in args if arg == own_output]
            require(len(outputs_as_words) == 1 and outputs_as_words[0] > 0
                    and argv[outputs_as_words[0] - 1] == "--output"
                    and identifier not in graph.inputs(action)
                    and own_output not in names,
                    "invalid own contracts output role")
            args = [(i, arg) for i, arg in args if i != outputs_as_words[0]]
        require([arg for _, arg in args] == names and len(names) == len(set(names))
                and all(i and argv[i - 1] == "--contracts" for i, _ in args),
                "bare, repeated or incorrectly selected contracts")
        contracts = {}
        for path in names:
            cid = declared(action, path)
            producers = output_producers.get(cid, [])
            require(len(producers) == 1 and producers[0]["mnemonic"] == "RattleContracts",
                    "unbound contracts producer")
            contract_owner = graph.owner(producers[0])
            require(path.startswith(str(directory) + "/"), "relocated contract")
            if contract_owner.startswith("//:"):
                expected = str(directory / (contract_owner.removeprefix("//:") + ".contracts"))
            else:
                matched = re.fullmatch(r"@@?([^/]+)//([^:]*):([^:]+)", contract_owner)
                require(matched is not None, "unknown external contracts owner")
                repo, package, rule = matched.groups()
                expected = str(directory / "external" / repo / package / (rule + ".contracts"))
            require(path == expected, "contracts path/owner disagrees")
            contracts[path] = {"id": cid, "owner": contract_owner}
        require({entry["id"] for entry in contracts.values()} ==
                {i for i in graph.inputs(action) if graph.path(i).endswith(".contracts")},
                "declared contracts input is unselected")

        # Crate proof steps bind every actual direct interface selector to
        # its declared RattleInterface producer. A codegen interface, where
        # used, is the .rtc output of the same interface producer. Neither
        # a bare path nor an unselected declared interface is accepted.
        interfaces = {}
        for flag, extension in (("--interface", ".rti"), ("--codegen-interface", ".rtc")):
            selected = values(argv, flag)
            words = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(extension)]
            require([arg for _, arg in words] == selected and len(selected) == len(set(selected))
                    and all(i and argv[i - 1] == flag for i, _ in words),
                    "bare, repeated or incorrectly selected interface: " + flag)
            ids = set()
            for path in selected:
                iid = declared(action, path)
                interface_producers = output_producers.get(iid, [])
                require(len(interface_producers) == 1
                        and interface_producers[0]["mnemonic"] == "RattleInterface",
                        "unbound interface producer")
                ip = interface_producers[0]
                interface_owner = graph.owner(ip)
                if interface_owner.startswith("//:"):
                    expected = str(directory / (interface_owner.removeprefix("//:") + extension))
                else:
                    matched = re.fullmatch(r"@@?([^/]+)//([^:]*):([^:]+)", interface_owner)
                    require(matched is not None, "unknown external interface owner")
                    repo, package, rule = matched.groups()
                    expected = str(directory / "external" / repo / package / (rule + extension))
                require(path == expected, "interface path/owner disagrees")
                pair_path = path[:-len(extension)] + (".rtc" if extension == ".rti" else ".rti")
                pair_ids = path_ids.get(pair_path, [])
                require(len(pair_ids) == 1 and output_producers.get(pair_ids[0]) == [ip],
                        "missing paired interface/codegen producer")
                ids.add(iid)
                interfaces[path] = {"id": iid, "owner": interface_owner, "paired_id": pair_ids[0]}
            require(ids == {i for i in graph.inputs(action) if graph.path(i).endswith(extension)},
                    "declared interface input is unselected: " + flag)

        # At this exact pin, contracts/theorem consume the .below of every
        # selected primary; the shared/linked theorem additionally consumes
        # its own .records. Typing consumes the transitive .layouts instead.
        # None of these side files is an argument, nor does verdict consume
        # primary contracts directly. Bind the complete input set to actual
        # same-producer artifact IDs, not matching names alone.
        rule = owner.rsplit(":", 1)[1]
        local_primary = str(Path(own_output).with_name(rule + ".contracts"))
        require(step not in ("contracts", "typing", "verdict") or local_primary not in contracts,
                "unexpected own contracts input")
        require(step != "verdict" or not contracts, "verdict consumes primary contracts")
        suffixes = (".below", ".records", ".layouts")
        def is_side(path):
            return any(path.endswith(".contracts" + suffix) for suffix in suffixes)
        require(not any(is_side(arg) for arg in argv), "contracts side artifact used as argument")
        selected_sides = {}
        for path, contract in contracts.items():
            needed = ((".layouts",) if step == "typing" else (".below",)
                      if step in ("contracts", "theorem") else ())
            if step == "theorem" and path == local_primary:
                needed += (".records",)
            contract_producer = output_producers[contract["id"]][0]
            for suffix in needed:
                side_path = path + suffix
                sid = declared(action, side_path)
                require(output_producers.get(sid) == [contract_producer],
                        "wrong same-producer contracts side input")
                selected_sides[side_path] = sid
        require(set(selected_sides.values()) ==
                {i for i in graph.inputs(action) if is_side(graph.path(i))},
                "unexpected or unselected contracts side input")

        entry = graph.describe(action, identifier)
        entry.update(arguments_count=len(argv),
                     arguments_sha256=hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest(),
                     checked_flags=flags, contracts=contracts, interfaces=interfaces,
                     checked_inputs={}, checked_contract_side_inputs=selected_sides)
        if step == "contracts":
            side_outputs = {}
            for suffix in (".below", ".records", ".layouts"):
                path = graph.path(identifier) + suffix
                ids = path_ids.get(path, [])
                require(len(ids) == 1 and outputs.count(path) == 1
                        and output_producers.get(ids[0]) == [action],
                        "missing or detached contracts side output")
                side_outputs[path] = ids[0]
            entry["same_producer_contract_side_outputs"] = side_outputs
        records[name] = entry
        checked[name] = (action, identifier, argv)
        return argv

    def source(name, path, root=False):
        action, _, argv = checked[name]
        identifier = declared(action, path, source=True)
        if root:
            require(flag_value(argv, "--untracked") == path and argv[-2:] == ["--untracked", path],
                    "wrong crate root")
        records[name]["checked_inputs"][path] = identifier

    def named_files(name, antt=(), specs=()):
        # Pinned rules glob the actual package proof/spec files and give
        # each its precise name=path under its role. At this pin the
        # reviewed roots have flat Lib.antt only, or an empty inventory.
        action, _, argv = checked[name]
        expected_words = []
        for flag, paths in (("--antt", antt), ("--spec", specs)):
            expected = sorted(Path(path).name + "=" + path for path in paths)
            require(sorted(values(argv, flag)) == expected,
                    "wrong exact proof/spec inventory: " + flag)
            expected_words.extend(expected)
            for path in paths:
                records[name]["checked_inputs"][path] = declared(action, path, source=True)
        words = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(".antt")]
        require(sorted(arg for _, arg in words) == sorted(expected_words)
                and all(i and argv[i - 1] in ("--antt", "--spec") for i, _ in words),
                "bare or incorrectly selected proof/spec file")

    def linked(name, other):
        action, _, argv = checked[name]
        _, identifier, _ = checked[other]
        path = graph.input_for_argument(action, argv, identifier)
        records[name]["checked_inputs"][path] = identifier

    def side(name, other, suffix):
        action, _, argv = checked[name]
        producer_action, identifier, _ = checked[other]
        path = graph.path(identifier) + suffix
        sid = declared(action, path)
        require(output_producers.get(sid) == [producer_action] and path not in argv,
                "wrong producer or argument for contracts side")
        records[name]["checked_inputs"][path] = sid

    def local_contract(name, other, records_side):
        action, _, argv = checked[name]
        _, identifier, _ = checked[other]
        path = graph.path(identifier)
        require(path in records[name]["contracts"]
                and records[name]["contracts"][path]["id"] == identifier,
                "wrong actual local contracts selection")
        side(name, other, ".below")
        if records_side:
            side(name, other, ".records")
        else:
            require(graph.path(identifier) + ".records" not in
                    {graph.path(i) for i in graph.inputs(action)},
                    "unexpected direct contracts records")
        records[name]["checked_inputs"][path] = identifier

    def typing_contract(name, other):
        # Shared typing consumes dependency contracts directly, without
        # their .below/records. The exact dependency producer must appear
        # as one of its named and declared selector values.
        _, identifier, _ = checked[other]
        path = graph.path(identifier)
        require(path in records[name]["contracts"]
                and records[name]["contracts"][path]["id"] == identifier,
                "wrong typed dependency contract")
        records[name]["checked_inputs"][path] = identifier

    def shared(prefix, crate, owner, root, extra_sources=(), spec=None, proof=None):
        # The library rule proves its own exact RattleContracts, theorem
        # and typing. Both proof and type checking are bound to producers.
        c, cid = producer(prefix + ".contracts", owner, "RattleContracts")
        t, tid = producer(prefix + ".theorem", owner, "RattleTheorem")
        y, yid = producer(prefix + ".typing", owner, "RattleTyping")
        cn, tn, yn = prefix + ".contracts", prefix + ".theorem", prefix + ".typing"
        checked_action(cn, c, cid, "contracts", crate)
        checked_action(tn, t, tid, "theorem", crate)
        checked_action(yn, y, yid, "typing", crate)
        source(cn, root, root=True)
        source(tn, root, root=True)
        for path in extra_sources:
            source(cn, path)
            source(tn, path)
        named_files(cn, antt=(spec,) if spec is not None else ())
        named_files(tn, antt=(proof,) if proof is not None else ())
        named_files(yn)
        local_contract(tn, cn, True)
        linked(yn, tn)
        return cn, tn, yn

    def dependency_interface(prefix, crate, owner, root, extra_sources):
        # Independently bind the actual signature/layout producer for the
        # two reviewed optional dependencies, including its exact source
        # inputs and pinned compiler. These are then selected by the
        # projection proof via the ordinary --interface selectors.
        action, identifier = producer(prefix + ".rti", owner, "RattleInterface")
        argv = graph.command(action)
        path = graph.path(identifier)
        require(argv[0] == compiler[0] and compiler[1] in graph.inputs(action)
                and argv[1] == "interface" and flag_value(argv, "--output") == path
                and flag_value(argv, "--crate-name") == crate and argv[-1] == root
                and not forbidden(argv, ["--unproved", "--unproved-module", "--sliced", "--fallback", "--axiom"]),
                "wrong selected dependency interface command")
        paired_path = path[:-len(".rti")] + ".rtc"
        paired_ids = path_ids.get(paired_path, [])
        require(len(paired_ids) == 1 and output_producers.get(paired_ids[0]) == [action]
                and flag_value(argv, "--codegen-output") == paired_path,
                "wrong dependency layout output")
        entry = graph.describe(action, identifier)
        entry["checked_inputs"] = {source: declared(action, source, source=True)
                                   for source in (root, *extra_sources)}
        entry["codegen_output_id"] = paired_ids[0]
        entry["arguments_sha256"] = hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest()
        records[prefix + ".rti"] = entry
        for name in (random_c, random_t):
            require(records[name]["interfaces"].get(path, {}).get("id") == identifier,
                    "projection proof omitted dependency interface")

    def external_root(module, crate):
        owner = EXTERNAL.format(re.escape(module), re.escape(crate))
        _, identifier = producer(crate + ".theorem", owner, "RattleTheorem")
        path = Path(graph.path(identifier))
        require(path.parent.parent == directory / "external"
                and re.fullmatch(re.escape(module) + r"(?:[+~][^/]*)?", path.parent.name),
                "external dependency does not use exact repository root")
        return owner, "external/" + path.parent.name + "/"

    tls_owner, tls_root = external_root("fang_tls_openssl", "fang_tls_openssl")
    uuid_owner, uuid_root = external_root("fang_uuid", "fang_uuid")
    tls_c, _, tls_y = shared("fang_tls_openssl", "fang_tls_openssl",
                             tls_owner, tls_root + "src/lib.rt",
                             (tls_root + "src/crypto.rt", tls_root + "src/ffi.rt"))
    uuid_c, _, uuid_y = shared(
        "fang_uuid", "fang_uuid", uuid_owner, uuid_root + "src/lib.rt",
        (uuid_root + "src/codec.rt", uuid_root + "src/v7.rt", uuid_root + "src/tests.rt"),
        uuid_root + "specs/Lib.antt", uuid_root + "proofs/Lib.antt")
    if target == "uuid_random_test_harness":
        module_owner, module_root = r"//:fang_uuid_random", ""
    else:
        module_owner, module_root = external_root("fang_uuid_random", "fang_uuid_random")
    random_c, random_t, random_y = shared(
        "fang_uuid_random", "fang_uuid_random", module_owner, module_root + "src/lib.rt",
        (module_root + "src/entropy_fields.rt",), module_root + "specs/Lib.antt",
        module_root + "proofs/Lib.antt")
    dependency_interface("fang_tls_openssl", "fang_tls_openssl", tls_owner, tls_root + "src/lib.rt",
                         (tls_root + "src/crypto.rt", tls_root + "src/ffi.rt"))
    dependency_interface("fang_uuid", "fang_uuid", uuid_owner, uuid_root + "src/lib.rt",
                         (uuid_root + "src/codec.rt", uuid_root + "src/v7.rt", uuid_root + "src/tests.rt"))
    for dependency in (uuid_c, tls_c):
        local_contract(random_c, dependency, False)
        local_contract(random_t, dependency, False)
        typing_contract(random_y, dependency)

    if target == "uuid_random_test_harness":
        test_c, tcid = producer("fang_uuid_random.tests.contracts", r"//:fang_uuid_random\.tests",
                               "RattleContracts")
        test_t, ttid = producer("fang_uuid_random.tests.theorem", r"//:fang_uuid_random\.tests",
                               "RattleTheorem")
        test_l, tlid = producer("fang_uuid_random.tests.linked-theorem", r"//:fang_uuid_random\.tests",
                               "RattleTheorem")
        tc, tt, tl = "fang_uuid_random.tests.contracts", "fang_uuid_random.tests.theorem", "fang_uuid_random.tests.linked-theorem"
        for name, action, identifier, step in ((tc, test_c, tcid, "contracts"),
                                                (tt, test_t, ttid, "theorem"),
                                                (tl, test_l, tlid, "theorem")):
            checked_action(name, action, identifier, step, "fang_uuid_random", tests=True)
            source(name, "src/lib.rt", root=True)
            source(name, "src/entropy_fields.rt")
        named_files(tc, antt=("specs/Lib.antt",))
        named_files(tt, antt=("proofs/Lib.antt",), specs=("specs/Lib.antt",))
        named_files(tl, antt=("proofs/Lib.antt",))
        local_contract(tl, tc, True)
        own_test_contracts = graph.path(tcid)
        unlinked_inputs = {graph.path(i) for i in graph.inputs(test_t)}
        require(not any(own_test_contracts + suffix in unlinked_inputs
                        for suffix in ("", ".below", ".records", ".layouts")),
                "unlinked tests consume their own generated contracts")
        for contract in (uuid_c, tls_c):
            local_contract(tc, contract, False)
            local_contract(tt, contract, False)
            local_contract(tl, contract, False)
        direct, linked_random = tc, tl
    else:
        direct, linked_random = random_c, random_y

    own_root = TARGETS[target].format(rattle=Path(compiler[0]).parent.name)
    own_c, own_t, own_y = shared(target + ".crate", target,
                                 r"//:" + re.escape(target) + r"\.crate", own_root)
    local_contract(own_c, direct, False)
    local_contract(own_t, direct, False)
    for dependency in (direct, tls_c, uuid_c):
        typing_contract(own_y, dependency)
    if target != "uuid_random_test_harness":
        local_contract(own_c, uuid_c, False)
        local_contract(own_t, uuid_c, False)
    argv = checked_action(target + ".verdict", verdict, verdict_id, "verdict", target)
    vn = target + ".verdict"
    named_files(vn)
    for dependency in (linked_random, tls_y, uuid_y, own_y):
        linked(vn, dependency)
    image_path = flag_value(argv, "--image")
    require(image_path == str(directory / (target + "_image")), "wrong conditional image path")
    image_id = declared(verdict, image_path)
    images = output_producers.get(image_id, [])
    require(len(images) == 1 and graph.owner(images[0]) == "//:" + target + "_image"
            and graph.input_for_argument(verdict, argv, image_id) == image_path,
            "wrong exact conditional image producer/input")
    image = images[0]
    records["image"] = graph.describe(image, image_id)
    records[vn]["checked_inputs"][graph.path(image_id)] = image_id
    # Complete the configured input/producer closure. Standard library
    # theorem faces are pinned sliced upstream theorems, not newly proved.
    repo = Path(compiler[0]).parent.name
    require(repo == "rattle+" and tls_root == "external/fang_tls_openssl+/"
            and uuid_root == "external/fang_uuid+/"
            and (target == "uuid_random_test_harness" or module_root == "external/fang_uuid_random+/"),
            "wrong exact canonical dependency repository")
    logic_dir = directory / "external" / repo / "bazel"
    for filename, aid in (("checked_logic", core_id), ("logic.hashes", core_hash_id),
                          ("checked_linux_logic", linux_id), ("linux_logic.hashes", linux_hash_id)):
        require(graph.path(aid) == str(logic_dir / filename), "wrong exact logic producer location")
    def canonical_producer(path, owner, mnemonic):
        ids = path_ids.get(path, [])
        require(len(ids) == 1 and len(output_producers.get(ids[0], [])) == 1,
                "missing or ambiguous exact complete-face producer")
        action = output_producers[ids[0]][0]
        require(re.fullmatch(owner, graph.owner(action)) is not None
                and action["mnemonic"] == mnemonic, "wrong exact complete-face producer")
        return action, ids[0]

    # logic.bzl hashes only each stage's new sources, using the previous
    # hash as a single predecessor. This exact chain freezes every nested
    # named source, declared graph ID, shell command and checked logic input.
    all_roots = logic_root_specs(repo, True)
    names = tuple(all_roots)
    require(tuple(PINNED_LOGIC_INVENTORY) == names and len(names) == 42
            and names[15] == "RattleRoutines" and names[16] == "RattleCallTable"
            and names[36] == "RattleSwapping" and names[37] == "text"
            and names[40] == "RattleReordering" and names[41] == "RattleLinuxHost",
            "wrong exact pinned logic root partition")
    stages = (("compiler_logic", names[:16], 494, 494),
              ("stated_logic", names[16:37], 1017, 1511),
              ("logic", names[37:41], 238, 1749),
              ("linux_logic", names[41:], 10, 1759))
    prior_hash = None
    inherited = set()
    logic_sources = {}
    script_path = "external/" + repo + "/bazel/hash_library.sh"
    for label, root_names, added_count, cumulative_count in stages:
        path = str(logic_dir / (label + ".hashes"))
        maker, mid = canonical_producer(path, REPO + r"//bazel:" + label, "Action")
        require({int(i) for i in maker["outputIds"]} == {mid}
                and mid not in graph.inputs(maker), "wrong exact hash maker output role")
        script_id = declared(maker, script_path, source=True)
        args = graph.command(maker)
        header = "set -e\nexec > " + path + "\n"
        shells = [word for word in args if word.startswith(header)]
        require(len(shells) == 1, "wrong exact logical hash action shell")
        commands = shells[0][len(header):].splitlines()
        predecessors = {i for i in graph.inputs(maker) if graph.path(i).endswith(".hashes")}
        expected_ids = {script_id}
        expect_commands = []
        if prior_hash is not None:
            base_path, base_id = prior_hash
            require(predecessors == {base_id} and declared(maker, base_path) == base_id,
                    "detached hash maker base")
            prefix = "cat " + base_path
            require(commands and commands[0] == prefix, "wrong hash maker base command")
            commands = commands[1:]
            expect_commands.append(prefix)
            expected_ids.add(base_id)
        else:
            require(not predecessors, "unexpected compiler hash predecessor")
        require(len(commands) == len(root_names), "wrong exact hash maker stage commands")
        added = set()
        by_root = {}
        for command, name in zip(commands, root_names):
            place = all_roots[name]
            prefix = "bash " + script_path + " " + name + " '" + place + "' "
            require(command.startswith(prefix), "wrong exact named hash maker root command")
            relative = command[len(prefix):].split(" ")
            require(relative and all(rel.endswith(".antt")
                        and all(part.replace("_", "").isalnum() for part in rel[:-5].split("/"))
                        for rel in relative), "invalid hash maker relative source")
            ordered = exact_inventory(relative, PINNED_LOGIC_INVENTORY[name],
                                      "wrong full pinned logical source inventory: " + name)
            # Bazel's native.glob supplies sorted relative paths; the
            # script hashes the contents in this exact order.
            require(relative == ordered, "wrong exact logical hash source order")
            ids = {declared(maker, place + "/" + rel, source=True) for rel in ordered}
            require(len(ids) == len(ordered) and not added.intersection(ids),
                    "competing logical hash sources")
            added |= ids
            by_root[name] = sorted(ids)
            expect_commands.append(prefix + " ".join(ordered))
        require(shells[0] == header + "\n".join(expect_commands)
                and args[args.index(shells[0]) + 1:] in ([], [""]),
                "wrong exact complete logical hash shell")
        require(graph.inputs(maker) == expected_ids | added, "wrong complete declared hash maker inputs")
        require(len(added) == added_count and not inherited.intersection(added),
                "wrong pinned logical source stage")
        inherited |= added
        require(len(inherited) == cumulative_count, "wrong pinned cumulative logical source closure")
        entry = graph.describe(maker, mid)
        entry.update(script_id=script_id, source_ids_by_root=by_root,
                     predecessor_id=prior_hash[1] if prior_hash else None,
                     added_source_count=added_count, cumulative_source_count=cumulative_count,
                     arguments_sha256=hashlib.sha256(json.dumps(args, separators=(",", ":")).encode()).hexdigest())
        records["hash_maker_" + label] = entry
        prior_hash = (path, mid)
        if label == "logic":
            require(mid == core_hash_id, "wrong final core hash identity")
            logic_sources[False] = set(inherited)
        elif label == "linux_logic":
            require(mid == linux_hash_id, "wrong final Linux hash identity")
            logic_sources[True] = set(inherited)

    for is_linux, label, action, aid, hash_id in (
            (False, "checked_logic", core, core_id, core_hash_id),
            (True, "checked_linux_logic", linux, linux_id, linux_hash_id)):
        roots = logic_root_specs(repo, is_linux)
        expected_words = [key + "=" + place for key, place in roots.items()]
        output = graph.path(aid)
        require({int(i) for i in action["outputIds"]} == {aid}
                and aid not in graph.inputs(action), "wrong checked logic output role")
        argv = graph.command(action)
        prefix = ["set -e"]
        if is_linux:
            prefix.extend(["cp -RL " + graph.path(core_id) + "/. " + output,
                           "chmod -R u+w " + output])
        prefix.append('exec ' + compiler[0] + ' "$@"')
        shell = "\n".join(prefix)
        expected_args = ["logic", "--crate-name", label, "--output", output, "--threads", "12",
                         "--logic-hashes", graph.path(hash_id)]
        for word in expected_words:
            expected_args.extend(["--logic", word])
        require(argv.count(shell) == 1 and argv[-len(expected_args):] == expected_args
                and argv.index(shell) in (len(argv)-len(expected_args)-1,
                                         len(argv)-len(expected_args)-2),
                "wrong exact checked logic command/source roots")
        require(graph.flag_input(action, argv, "--logic-hashes", hash_id) == graph.path(hash_id)
                and declared(action, compiler[0]) == compiler[1], "wrong checked logic compiler/hash")
        expected_ids = logic_sources[is_linux] | {compiler[1], hash_id}
        if is_linux:
            expected_ids.add(core_id)
        require(graph.inputs(action) == expected_ids, "wrong exact checked logic/hash/source closure")
        records["linux_logic" if is_linux else "core_logic"].update(
            logic_root_count=len(roots), logic_source_ids=sorted(logic_sources[is_linux]),
            hash_id=hash_id, predecessor_id=core_id if is_linux else None)

    def verify_logic_roots(action, argv, name, verdict_step=False):
        roots = logic_root_specs(repo, verdict_step)
        require(values(argv, "--logic") == [key + "=" + path for key, path in roots.items()],
                "wrong exact ordered named logic roots: " + name)
        actual = graph.inputs(action)
        require(logic_sources[verdict_step] <= actual,
                "detached full pinned logical source input: " + name)
        # Compare actual identities, including every nested source. No
        # alternative generated artifact may stand in for a hashed path.
        prefixes = tuple(path + "/" for path in roots.values())
        source_ids = {i for i in actual if graph.path(i).endswith(".antt")
                      and graph.path(i).startswith(prefixes)}
        require(source_ids == logic_sources[verdict_step],
                "wrong complete selected logical source closure: " + name)
        return {"logic_roots_count": len(roots), "logic_source_ids": sorted(source_ids)}

    standard = {name: str(directory / "external" / repo / "library" / name / name)
                for name in STD_ORDER}
    tls_prefix = str(Path(records[tls_c]["output"]).with_suffix(""))
    uuid_prefix = str(Path(records[uuid_c]["output"]).with_suffix(""))
    random_prefix = str(Path(records[random_c]["output"]).with_suffix(""))
    own_prefix = str(Path(records[own_c]["output"]).with_suffix(""))
    test_prefix = str(Path(records[tc]["output"]).with_suffix("")) if target == "uuid_random_test_harness" else None
    std_contracts = {prefix + ".contracts" for prefix in standard.values()}
    package_direct = {
        tls_prefix: [standard["core"], standard["std"]],
        uuid_prefix: [standard["core"], standard["std"]],
        random_prefix: [standard["core"], uuid_prefix, tls_prefix, standard["std"]],
        own_prefix: ([standard["core"], test_prefix, standard["std"]]
                     if test_prefix else [standard["core"], random_prefix, uuid_prefix, standard["std"]]),
    }
    package_faces = {
        tls_prefix: (tls_owner, "fang_tls_openssl", tls_root + "src/lib.rt",
                     (tls_root + "src/crypto.rt", tls_root + "src/ffi.rt"), False),
        uuid_prefix: (uuid_owner, "fang_uuid", uuid_root + "src/lib.rt",
                      (uuid_root + "src/codec.rt", uuid_root + "src/v7.rt", uuid_root + "src/tests.rt"), False),
        random_prefix: (module_owner, "fang_uuid_random", module_root + "src/lib.rt",
                        (module_root + "src/entropy_fields.rt",), False),
        own_prefix: (r"//:" + re.escape(target) + r"\.crate", target, own_root,
                     ("external/" + repo + "/bazel/harness/protocol.rt",) if test_prefix else (), False),
    }
    source_specs = {
        random_prefix: (module_root + "specs/Lib.antt", module_root + "proofs/Lib.antt"),
        uuid_prefix: (uuid_root + "specs/Lib.antt", uuid_root + "proofs/Lib.antt"),
    }
    if test_prefix:
        package_direct[test_prefix] = package_direct[random_prefix]
        package_faces[test_prefix] = (r"//:fang_uuid_random\.tests", "fang_uuid_random",
                                     "src/lib.rt", ("src/entropy_fields.rt",), True)
        source_specs[test_prefix] = ("specs/Lib.antt", "proofs/Lib.antt")

    def only_input_paths(action, suffix, expected):
        actual = {graph.path(i) for i in graph.inputs(action) if graph.path(i).endswith(suffix)}
        require(actual == set(expected), "wrong complete declared input inventory: " + suffix)
        for path in expected:
            declared(action, path)

    def selected_paths(action, argv, flag, extension, expected):
        require(values(argv, flag) == list(expected), "wrong exact selector inventory: " + flag)
        words = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(extension)]
        require([arg for _, arg in words] == list(expected)
                and all(i and argv[i-1] == flag for i, _ in words),
                "bare, repeated or wrongly positioned selected artifact: " + flag)
        only_input_paths(action, extension, expected)

    def package_contract_closure(prefix, step, name):
        optional = set(package_direct[prefix]) - set(standard.values())
        if step == "typing":
            changed = True
            while changed:
                old = set(optional)
                for dependency in old:
                    optional.update(set(package_direct[dependency]) - set(standard.values()))
                changed = optional != old
        elif step == "theorem" and not name.endswith(".tests.theorem"):
            optional.add(prefix)
        return std_contracts | {path + ".contracts" for path in optional}

    for name in tuple(checked):
        action, identifier, argv = checked[name]
        step = argv[1]
        records[name].update(verify_logic_roots(action, argv, name, step == "verdict"))
        if step == "verdict":
            continue
        prefix = str(Path(graph.path(identifier)).with_suffix(""))
        owner, crate, root, extra, tests = package_faces[prefix]
        words = plain_words(argv, step)
        require(argv.count("--untracked") == int(step in ("contracts", "theorem")),
                "wrong selected package root counts")
        require(argv.count("--no-fallback") == 0, "unexpected fallback in package proof")
        if step == "typing":
            theorem = prefix + ".theorem"
            require(words == [theorem], "wrong exact shared theorem argument")
            only_input_paths(action, ".theorem", (theorem,))
            require(not values(argv, "--interface") and not values(argv, "--codegen-interface"),
                    "typing carries unexpected interfaces")
        else:
            require(not words and flag_value(argv, "--untracked") == root
                    and argv[-2:] == ["--untracked", root], "wrong selected package final root")
            selected_paths(action, argv, "--interface", ".rti",
                           [dep + ".rti" for dep in package_direct[prefix]])
        require(not values(argv, "--codegen-interface"), "unexpected package proof const-eval interface")
        only_input_paths(action, ".rtc", ())
        if step == "contracts":
            names = flag_value(argv, "--library-crates").split(",")
            require(len(names) == len(set(names)) and set(names) == set(STD_ORDER),
                    "wrong exact package standard-library contract closure")
        else:
            require(not values(argv, "--library-crates"), "unexpected library-crates in package proof")
        require(set(records[name]["contracts"]) == package_contract_closure(prefix, step, name),
                "wrong exact selected package contracts closure")
        sources = (root, *extra) if step in ("contracts", "theorem") else ()
        only_input_paths(action, ".rt", sources)
        for path in sources:
            records[name]["checked_inputs"][path] = declared(action, path, source=True)
        known = source_specs.get(prefix)
        wanted = ()
        if known and step == "contracts":
            wanted = (known[0],)
        elif known and step == "theorem":
            wanted = (known[1], known[0]) if name.endswith(".tests.theorem") else (known[1],)
        local_antt = {i for i in graph.inputs(action) if graph.path(i).endswith(".antt")} - logic_sources[False]
        require(local_antt == {declared(action, path, source=True) for path in wanted},
                "wrong complete declared package proof/spec input inventory")

    std_source_ids = {}
    def exact_std_sources(action, role):
        package_root = "external/" + repo + "/library/" + role + "/"
        actual = [(i, graph.path(i)) for i in graph.inputs(action)
                  if graph.path(i).startswith(package_root + "src/")]
        relative = [path.removeprefix(package_root) for _, path in actual]
        exact_inventory(relative, PINNED_STD_INVENTORY[role][0],
                        "wrong full pinned standard source inventory: " + role)
        ids = {declared(action, path, source=True) for _, path in actual}
        require(len(ids) == len(relative)
                and ids == std_source_ids.setdefault(role, ids),
                "different actual standard source identities across faces")
        require({i for i in graph.inputs(action) if graph.path(i).endswith(".rt")} ==
                {i for i, path in actual if path.endswith(".rt")},
                "extra or detached standard .rt source")
        return sorted(ids)

    # Every actual direct interface and verdict body face uses the pinned
    # compiler and exact producer and complete source inventory.
    def source_face(prefix, owner, crate, root, extra, tests, deps, step, standard_face=False):
        ext, mnemonic, sideflag, sideext = ((".rti", "RattleInterface", "--codegen-output", ".rtc")
                                           if step == "interface" else
                                           (".rtb", "RattleBodies", "--export-output", ".rtg"))
        name = Path(prefix).name + ext
        path = prefix + ext
        action, aid = canonical_producer(path, owner, mnemonic)
        argv = graph.command(action)
        require(graph.path(aid) == path and argv[0] == compiler[0]
                and declared(action, compiler[0]) == compiler[1] and argv[1] == step
                and flag_value(argv, "--crate-name") == crate and flag_value(argv, "--output") == path
                and argv[-1] == root and argv.count("--tests") == int(tests)
                and not forbidden(argv, ["--unproved", "--unproved-module", "--sliced", "--fallback",
                                         "--axiom", "--if-io-tests", "--no-fallback"])
                and not any(arg.startswith("--tests=") for arg in argv),
                "wrong exact selected source face")
        flags = {"--crate-name", "--threads", "--output", "--library-crates", "--tests",
                 "--interface", "--codegen-interface", sideflag}
        words = []
        cursor = 2
        while cursor < len(argv):
            word = argv[cursor]
            cursor += 1
            if not word.startswith("-"):
                words.append(word)
                continue
            require(word in flags, "wrong source face flag")
            if word != "--tests":
                require(cursor < len(argv) and not argv[cursor].startswith("-"),
                        "missing source-face flag value")
                cursor += 1
        require(words == [root], "wrong exact source face positional root")
        require((values(argv, "--library-crates") == [crate] if standard_face
                 else not values(argv, "--library-crates")), "wrong source-face library selection")
        require(re.fullmatch(r"[1-9][0-9]*", flag_value(argv, "--threads")) is not None,
                "wrong source-face thread count")
        side_path = prefix + sideext
        side_ids = path_ids.get(side_path, [])
        require(len(side_ids) == 1 and output_producers.get(side_ids[0]) == [action]
                and flag_value(argv, sideflag) == side_path, "wrong source-face paired output")
        out_indices = {argv.index("--output") + 1, argv.index(sideflag) + 1}
        require(argv.count(path) == argv.count(side_path) == 1
                and aid not in graph.inputs(action) and side_ids[0] not in graph.inputs(action),
                "wrong source-face own output role")
        allowed_inputs = {}
        for selector, extension in (("--interface", ".rti"), ("--codegen-interface", ".rtc")):
            expected = [dep + extension for dep in deps]
            words = [(i, arg) for i, arg in enumerate(argv)
                     if arg.endswith(extension) and i not in out_indices]
            require(values(argv, selector) == expected
                    and [arg for _, arg in words] == expected
                    and all(i and argv[i-1] == selector for i, _ in words),
                    "wrong source-face dependency interface selector")
            only_input_paths(action, extension, expected)
            for path2 in expected:
                iid = declared(action, path2)
                makers = output_producers.get(iid, [])
                require(len(makers) == 1 and makers[0]["mnemonic"] == "RattleInterface",
                        "wrong source-face interface producer")
                dep_prefix = path2[:-len(extension)]
                dep_owner = (package_faces[dep_prefix][0] if dep_prefix in package_faces
                             else REPO + r"//library/" + Path(dep_prefix).name + ":" + Path(dep_prefix).name)
                require(re.fullmatch(dep_owner, graph.owner(makers[0])) is not None,
                        "wrong source-face dependency owner")
                allowed_inputs[path2] = iid
        expected_sources = (root, *extra)
        if standard_face:
            complete_source_ids = exact_std_sources(action, crate)
        else:
            only_input_paths(action, ".rt", expected_sources)
            complete_source_ids = sorted(declared(action, p, source=True) for p in expected_sources)
        for source_path in expected_sources:
            allowed_inputs[source_path] = declared(action, source_path, source=True)
        record = graph.describe(action, aid)
        record.update(checked_inputs=allowed_inputs, paired_output_id=side_ids[0],
                      exact_source_ids=complete_source_ids,
                      arguments_sha256=hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest())
        records[name] = record
        return path, aid

    def check_std_proof_face(name, prefix, owner, root, deps, step):
        extension = ".theorem" if step == "theorem" else ".contracts"
        path = prefix + extension
        action, aid = canonical_producer(path, owner,
                               "RattleTheorem" if step == "theorem" else "RattleContracts")
        argv = graph.command(action)
        require(graph.path(aid) == path and argv[0] == compiler[0]
                and declared(action, compiler[0]) == compiler[1] and argv[1] == step
                and flag_value(argv, "--output") == path and flag_value(argv, "--crate-name") == name
                and argv[-2:] == ["--untracked", root] and flag_value(argv, "--untracked") == root
                and argv.count("--sliced") == int(step == "theorem")
                and not forbidden(argv, ["--axiom", "--fallback", "--unproved",
                                          "--if-io-tests", "--no-fallback", "--tests"])
                and values(argv, "--unproved-module") ==
                    (list(STD_UNPROVED.get(name, ())) if step == "theorem" else []),
                "wrong pinned sliced standard theorem face")
        flags = COMMON_FLAGS | {"--library-crates", "--interface", "--codegen-interface", "--contracts",
                                 "--antt", "--untracked", "--max-type-depth"}
        if step == "theorem":
            flags |= {"--sliced", "--unproved-module"}
        position = 2
        while position < len(argv):
            flag = argv[position]
            position += 1
            require(flag in flags, "unexpected pinned standard proof option")
            if flag != "--sliced":
                require(position < len(argv) and not argv[position].startswith("-"),
                        "missing pinned standard proof option value")
                position += 1
        wanted_depth = {"core":"2", "os":"1", "access":"0", "alloc":"6", "heap":"4", "std":"9"}
        require(values(argv, "--max-type-depth") == ([wanted_depth[name]] if name in wanted_depth else []),
                "wrong pinned standard proof depth")
        libraries = flag_value(argv, "--library-crates").split(",")
        expected_libraries = {name} | (std_closure(name) if step == "contracts" else set())
        require(set(libraries) == expected_libraries and len(libraries) == len(expected_libraries),
                "wrong pinned standard library proof selection")
        graph.flag_input(action, argv, "--checked-logic", core_id)
        graph.flag_input(action, argv, "--logic-hashes", core_hash_id)
        actual = {root: declared(action, root, source=True)}
        selected_paths(action, argv, "--interface", ".rti", [d + ".rti" for d in deps])
        selected_paths(action, argv, "--codegen-interface", ".rtc",
                       [d + ".rtc" for d in deps] if name in STD_CONST_EVAL else [])
        expected_contracts = {standard[dep] + ".contracts" for dep in std_closure(name)}
        if step == "theorem":
            expected_contracts.add(prefix + ".contracts")
        names = values(argv, "--contracts")
        words = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(".contracts")]
        if step == "contracts":
            out = argv.index("--output") + 1
            require(argv.count(path) == 1 and aid not in graph.inputs(action),
                    "wrong standard own contracts output role")
            words = [(i, arg) for i, arg in words if i != out]
        require(set(names) == expected_contracts and len(names) == len(expected_contracts)
                and [arg for _, arg in words] == names
                and all(i and argv[i-1] == "--contracts" for i, _ in words),
                "wrong standard theorem contract closure")
        only_input_paths(action, ".contracts", expected_contracts)
        side_paths = set()
        for cpath in expected_contracts:
            cid = declared(action, cpath)
            makers = output_producers.get(cid, [])
            dep = Path(cpath).name.removesuffix(".contracts")
            require(len(makers) == 1 and makers[0]["mnemonic"] == "RattleContracts"
                    and re.fullmatch(REPO + r"//library/" + dep + ":" + dep,
                                     graph.owner(makers[0])) is not None,
                    "wrong pinned standard contract producer")
            actual[cpath] = cid
            for suffix in ((".below", ".records") if cpath == prefix + ".contracts" else (".below",)):
                spath = cpath + suffix
                sid = declared(action, spath)
                require(output_producers.get(sid) == makers, "wrong standard theorem contract side producer")
                actual[spath] = sid
                side_paths.add(spath)
        only_input_paths(action, ".contracts.below", [p for p in side_paths if p.endswith(".below")])
        only_input_paths(action, ".contracts.records", [p for p in side_paths if p.endswith(".records")])
        only_input_paths(action, ".contracts.layouts", ())
        if step == "contracts":
            for suffix in (".below", ".records", ".layouts"):
                sid = path_ids.get(path + suffix, [])
                require(len(sid) == 1 and output_producers.get(sid[0]) == [action]
                        and sid[0] not in graph.inputs(action),
                        "missing exact standard contract side output")
        # No claim of re-proving all standard contracts here: bind each
        # actual named .antt selector to its pinned role and declared source.
        local = "external/" + repo + "/library/" + name + "/"
        antt_sources = set()
        for word in values(argv, "--antt"):
            label, sep, source_path = word.partition("=")
            require(sep and source_path.startswith(local), "wrong standard named AnTT source")
            rel = source_path.removeprefix(local)
            if step == "theorem":
                require(rel.startswith("proofs/"), "wrong standard theorem proof folder")
                expected_label = rel.removeprefix("proofs/")
            elif rel.startswith("specs/"):
                expected_label = rel.removeprefix("specs/")
            elif rel.startswith("lemmas/"):
                expected_label = "Lemmas/" + rel.removeprefix("lemmas/")
            else:
                require(rel == "proofs/Impls.antt" or rel.startswith("proofs/Impls/"),
                        "wrong standard contracts proof folder")
                expected_label = "../" + rel
            require(label == expected_label and source_path.endswith(".antt")
                    and source_path not in antt_sources, "wrong standard named AnTT identity")
            antt_sources.add(source_path)
            declared(action, source_path, source=True)
        words = [(i, word) for i, word in enumerate(argv) if word.endswith(".antt")]
        require([word for _, word in words] == values(argv, "--antt")
                and all(i and argv[i-1] == "--antt" for i, _ in words),
                "bare or incorrectly selected standard AnTT")
        expected_index = 1 if step == "contracts" else 2
        exact_inventory([path.removeprefix(local) for path in antt_sources],
                        PINNED_STD_INVENTORY[name][expected_index],
                        "wrong full pinned standard AnTT inventory: " + name)
        selected_ant_ids = {declared(action, path, source=True) for path in antt_sources}
        require(selected_ant_ids == {i for i in graph.inputs(action) if graph.path(i).endswith(".antt")} -
                logic_sources[False], "wrong complete declared standard AnTT inventory")
        complete_source_ids = exact_std_sources(action, name)
        entry = graph.describe(action, aid)
        entry.update(verify_logic_roots(action, argv, name + extension))
        entry.update(checked_inputs=actual, pinned_sliced=step == "theorem",
                     pinned_unproved=list(STD_UNPROVED.get(name, ())) if step == "theorem" else [],
                     exact_source_ids=complete_source_ids,
                     selected_antt_source_ids=sorted(selected_ant_ids),
                     arguments_sha256=hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest())
        records[name + extension] = entry
        return path, aid

    std_theorems, std_bodies = [], []
    for name in STD_ORDER:
        prefix = standard[name]
        owner = REPO + r"//library/" + name + ":" + name
        root = "external/" + repo + "/library/" + name + "/src/lib.rt"
        deps = [standard[dep] for dep in STD_DIRECT[name]]
        source_face(prefix, owner, name, root, (), False, deps, "interface", True)
        std_bodies.append(source_face(prefix, owner, name, root, (), False, deps, "bodies", True))
        check_std_proof_face(name, prefix, owner, root, deps, "contracts")
        std_theorems.append(check_std_proof_face(name, prefix, owner, root, deps, "theorem"))

    package_bodies = []
    for prefix in (uuid_prefix, tls_prefix, test_prefix or random_prefix, own_prefix):
        owner, crate, root, extra, tests = package_faces[prefix]
        if prefix != own_prefix:
            source_face(prefix, owner, crate, root, extra, tests, package_direct[prefix], "interface")
        package_bodies.append(source_face(prefix, owner, crate, root, extra, tests, package_direct[prefix], "bodies"))

    # Exact postorder theorem and body lists observed in all three actual
    # historical target verdict actions. The native harness includes the
    # tests variant, independent consumers use the shared production variant.
    package_proofs = [(graph.path(checked[n][1]), checked[n][1])
                      for n in (uuid_y, tls_y, linked_random, own_y)]
    all_proofs = std_theorems + package_proofs
    all_bodies = std_bodies + package_bodies
    argv = checked[vn][2]
    require(plain_words(argv, "verdict") == [p for p, _ in all_proofs],
            "wrong complete verdict theorem argument closure")
    actual_theorem_ids = {i for i in graph.inputs(verdict)
                          if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))}
    require(actual_theorem_ids == {i for _, i in all_proofs}, "wrong complete verdict theorem input closure")
    selected_paths(verdict, argv, "--bodies", ".rtb", [p for p, _ in all_bodies])
    require({i for i in graph.inputs(verdict) if graph.path(i).endswith(".rtb")} ==
            {i for _, i in all_bodies}, "wrong complete verdict bodies producer closure")
    for path, aid in all_proofs + all_bodies:
        require(declared(verdict, path) == aid, "detached verdict proof/body producer")
        records[vn]["checked_inputs"][path] = aid
    require(flag_value(argv, "--foreign-stack") == "524288", "wrong conditional foreign stack")
    require({i for i in graph.inputs(verdict) if graph.path(i).endswith(".antt")} == logic_sources[True],
            "wrong exact verdict logical sources")
    require(image["mnemonic"] == "Rustc", "wrong exact conditional image action kind")
    # Pinned _publish is specifically a copy, not a symlink or sibling
    # executable. Bind the real declared output to the exact verdict ID.
    publish_path = str(directory / target)
    publish, publish_id = canonical_producer(publish_path, "//:" + target, "RattlePublish")
    publish_argv = graph.command(publish)
    require({int(i) for i in publish["outputIds"]} == {publish_id}
            and graph.inputs(publish) == {verdict_id}
            and declared(publish, graph.path(verdict_id)) == verdict_id
            and publish_argv[-2:] == [graph.path(verdict_id), publish_path]
            and publish_argv.count('cp "$1" "$2"') == 1
            and publish_argv[publish_argv.index('cp "$1" "$2"') + 1:-2] in ([], [""]),
            "publish detached from exact conditional verdict")
    records["published_executable"] = dict(graph.describe(publish, publish_id), verdict_input_id=verdict_id)
    ledger_path = graph.path(verdict_id) + ".axioms"
    ledger_ids = path_ids.get(ledger_path, [])
    require(len(ledger_ids) == 1 and output_producers.get(ledger_ids[0]) == [verdict],
            "detached exact conditional ledger producer")
    require(ledger.name == target + ".verdict.axioms" and ledger.is_file() and not ledger.is_symlink(),
            "missing or wrong real verdict ledger")
    raw_ledger = ledger.read_bytes()
    foreign = exact_ledger(raw_ledger)
    return {"head": head, "provider": provider, "target": target,
            "compiler": {"path": compiler[0], "artifact_id": compiler[1]},
            "producer_records": records, "ledger": {"path": ledger_path, "imports": foreign,
             "sha256": hashlib.sha256(raw_ledger).hexdigest(),
              "artifact_id": ledger_ids[0], "full_type_signatures_checked": True},
            "explicit_no_fallback": True, "package_unproved_or_sliced_flags": False,
            "pinned_std_sliced": list(STD_ORDER), "pinned_std_unproved": STD_UNPROVED}


def controls(value, provider, target, ledger, head):
    graph = Graph(value)
    baseline = verify(value, provider, target, ledger, head)
    passed = []

    def action_index(filename):
        return next(i for i, action in enumerate(graph.actions)
                    if any(Path(graph.path(identifier)).name == filename
                           for identifier in action.get("outputIds", [])))

    def reject(name, bad, expected=None):
        # Keep only one graph copy at a time: an isolated-provider graph
        # can contain the native build as well as the checked program.
        try:
            verify(bad, provider, target, ledger, head)
        except AssertionError as reason:
            if expected is not None:
                require(str(reason) == expected, "wrong negative reason: " + name)
            passed.append(name)
        else:
            raise AssertionError("checker accepted " + name)

    verdict_index = action_index(target + ".verdict")

    def args_change(index, change):
        bad = copy.deepcopy(value)
        # Flatten the exact expanded command only in the mutated copy. The
        # original graph and its param-file evidence remain unchanged.
        action = bad["actions"][index]
        action["arguments"] = graph.command(graph.actions[index])
        action["paramFiles"] = []
        change(action["arguments"])
        return bad

    def inputs_change(index, change):
        bad = copy.deepcopy(value)
        actual = set(graph.inputs(graph.actions[index]))
        change(actual)
        new_set = max(graph.sets) + 1
        bad["depSetOfFiles"].append({"id": new_set,
            "directArtifactIds": sorted(actual)})
        bad["actions"][index]["inputDepSetIds"] = [new_set]
        return bad

    for option in ("--fallback=always", "--unproved-module", "--no-fallback=false",
                   "--sliced", "--axiom", "--logic-hashes"):
        reject("insert-" + option, args_change(verdict_index, lambda a, option=option:
               a.extend([option, "decoy"] if option in ("--unproved-module",
                        "--axiom", "--logic-hashes") else [option])))
    image_path = flag_value(graph.command(graph.actions[verdict_index]), "--image")
    image_index = next(i for i, action in enumerate(graph.actions)
                       if any(graph.path(identifier) == image_path
                              for identifier in action.get("outputIds", [])))
    bad = copy.deepcopy(value)
    del bad["actions"][image_index]
    reject("missing-image-producer", bad)
    for filename in (target + ".crate.typing", "checked_linux_logic",
                     "linux_logic.hashes", "fang_uuid_random.theorem", "fang_tls_openssl.typing",
                     "fang_uuid.typing"):
        bad = copy.deepcopy(value)
        del bad["actions"][action_index(filename)]
        reject("missing-producer-" + filename, bad)
    for index, name in ((verdict_index, "verdict"),
                        (action_index(target + ".crate.typing"), "own-typing"),
                        (action_index("fang_uuid_random.theorem"), "projection-theorem")):
        bad = copy.deepcopy(value)
        bad["actions"][index]["inputDepSetIds"] = []
        reject("detached-inputs-" + name, bad)

    theorem_index = action_index("fang_uuid_random.theorem")
    contracts_index = action_index("fang_uuid_random.contracts")

    def insert_before_root(args, *words):
        # Preserve the pinned crate step\x27s final --untracked/root pair.
        # Otherwise a later selector canary would be rejected only for
        # displacing the root, never exercising its intended guard.
        require(len(args) >= 2 and args[-2] == "--untracked",
                "invalid source root for checker control")
        args[-2:-2] = words
    for option in ("--unproved", "--unproved=decoy", "--if-io-tests", "--if-io-tests=decoy"):
        reject("forbidden-projection-" + option, args_change(theorem_index,
               lambda a, option=option: insert_before_root(a, option)),
               "wrong selected proof command: fang_uuid_random.theorem")

    # The unmodified real graph already witnesses that the unique own
    # primary output is not counted as a dependency. Misuse its precise
    # output word and producer ID in separate copies.
    primary = baseline["producer_records"]["fang_uuid_random.contracts"]
    own_output, own_id = primary["output"], primary["artifact_id"]
    reject("bare-own-contracts-output", args_change(contracts_index,
           lambda a: insert_before_root(a, own_output)), "invalid own contracts output role")
    reject("select-own-contracts-output", args_change(contracts_index,
           lambda a: insert_before_root(a, "--contracts", own_output)), "invalid own contracts output role")
    reject("repeat-own-contracts-output-flag", args_change(contracts_index,
           lambda a: insert_before_root(a, "--output", own_output)), "missing or repeated flag: --output")
    reject("misuse-own-contracts-output-role", args_change(contracts_index,
           lambda a: a.__setitem__(a.index("--output"), "--contracts")),
           "missing or repeated flag: --output")
    reject("own-contracts-output-as-declared-input", inputs_change(contracts_index,
           lambda ids: ids.add(own_id)), "invalid own contracts output role")

    argv = graph.command(graph.actions[theorem_index])
    own = next(arg for arg in argv if Path(arg).name == "fang_uuid_random.contracts")
    foreign_contract = next(arg for arg in argv if Path(arg).name == "fang_tls_openssl.contracts")
    for path in (own, foreign_contract):
        reject("bare-selection-" + Path(path).name, args_change(
            theorem_index, lambda a, path=path: a.pop(a.index(path) - 1)),
            "bare, repeated or incorrectly selected contracts")
        reject("unselected-input-" + Path(path).name, args_change(theorem_index,
            lambda a, path=path: a.__delitem__(slice(a.index(path) - 1, a.index(path) + 1))),
            "declared contracts input is unselected")
    reject("extra-unapproved-contract-word", args_change(theorem_index,
           lambda a: insert_before_root(a, "external/unselected.contracts")),
           "bare, repeated or incorrectly selected contracts")
    reject("wrong-axiom-scope", args_change(verdict_index,
           lambda a: a.__setitem__(a.index("--axiom") + 1, "fang_tls_openssl::ffi::*")),
           "incorrect exact conditional axioms or fallback")

    # Each side artifact must be made by this contracts action, not just
    # exist somewhere else in the graph. Remove exactly one output edge.
    for suffix in (".below", ".records", ".layouts"):
        path = own + suffix
        sid = next(int(i) for i in graph.actions[contracts_index]["outputIds"]
                   if graph.path(i) == path)
        bad = copy.deepcopy(value)
        outputs = bad["actions"][contracts_index]["outputIds"]
        outputs[:] = [i for i in outputs if int(i) != sid]
        reject("missing-local-side-producer-" + suffix, bad,
               "missing or detached contracts side output")

    # Keep every other declared theorem input and command unchanged, so
    # removal of just the side artifact is what the verifier catches.
    for suffix in (".below", ".records"):
        path = own + suffix
        inputs = graph.inputs(graph.actions[theorem_index])
        sid = next(i for i in inputs if graph.path(i) == path)
        bad = copy.deepcopy(value)
        new_set = max(graph.sets) + 1
        bad["depSetOfFiles"].append({"id": new_set,
            "directArtifactIds": sorted(inputs - {sid})})
        bad["actions"][theorem_index]["inputDepSetIds"] = [new_set]
        reject("detached-local-side-input-" + suffix, bad,
               "detached or ambiguous declared input: " + path)

    typing_index = action_index("fang_uuid_random.typing")
    foreign_record = baseline["producer_records"]["fang_uuid.contracts"]
    foreign_path = foreign_record["output"]
    foreign_sides = foreign_record["same_producer_contract_side_outputs"]
    layout_path = foreign_path + ".layouts"
    layout_id = foreign_sides[layout_path]
    reject("detached-typed-uuid-layout", inputs_change(typing_index,
           lambda ids: ids.remove(layout_id)), "detached or ambiguous declared input: " + layout_path)
    reject("extra-typed-uuid-below", inputs_change(typing_index,
           lambda ids: ids.add(foreign_sides[foreign_path + ".below"])),
           "unexpected or unselected contracts side input")
    local_sides = primary["same_producer_contract_side_outputs"]
    reject("extra-theorem-layout", inputs_change(theorem_index,
           lambda ids: ids.add(local_sides[own + ".layouts"])),
           "unexpected or unselected contracts side input")
    reject("bare-theorem-side-argument", args_change(theorem_index,
           lambda a: insert_before_root(a, own + ".below")), "contracts side artifact used as argument")

    # Verify the exact compiler producer and its use by both checked-logic
    # construction steps, not merely a path on selected theorem commands.
    compiler_record = baseline["producer_records"]["bootstrapped_compiler"]
    compiler_id = compiler_record["artifact_id"]
    compiler_index = next(i for i, action in enumerate(graph.actions)
                          if compiler_id in map(int, action.get("outputIds", [])))
    bad = copy.deepcopy(value)
    del bad["actions"][compiler_index]
    reject("missing-bootstrapped-compiler-producer", bad, "wrong exact bootstrapped compiler producer")
    compiler_source, source_id = next(iter(compiler_record["checked_inputs"].items()))
    reject("detached-bootstrapped-compiler-source", inputs_change(compiler_index,
           lambda ids: ids.remove(source_id)),
           "detached or ambiguous declared input: " + compiler_source)
    for output in ("checked_logic", "checked_linux_logic"):
        index = action_index(output)
        reject("detached-compiler-from-" + output, inputs_change(index,
               lambda ids: ids.remove(compiler_id)),
               "checked logic does not use exact compiler")
    index = action_index("checked_linux_logic")
    exec_word = 'exec ' + baseline["compiler"]["path"] + ' "$@"'
    def wrong_logic_command(args):
        i = next(i for i, word in enumerate(args) if exec_word in word)
        require(args[i].count(exec_word) == 1, "wrong control logic compiler command")
        args[i] = args[i].replace(exec_word, 'exec detached/compiler "$@"')
    reject("wrong-checked-linux-compiler-command", args_change(index, wrong_logic_command),
           "checked logic does not use exact compiler")

    uuid_interface = baseline["producer_records"]["fang_uuid.rti"]
    interface_path = uuid_interface["output"]
    interface_id = uuid_interface["artifact_id"]
    reject("bare-uuid-interface-word", args_change(theorem_index,
           lambda a: insert_before_root(a, interface_path)), "bare, repeated or incorrectly selected interface: --interface")
    reject("unselected-uuid-interface-input", args_change(theorem_index,
           lambda a: a.__delitem__(slice(a.index(interface_path) - 1, a.index(interface_path) + 1))),
           "declared interface input is unselected: --interface")
    reject("detached-uuid-interface-input", inputs_change(theorem_index,
           lambda ids: ids.remove(interface_id)),
           "detached or ambiguous declared input: " + interface_path)
    bad = copy.deepcopy(value)
    del bad["actions"][action_index("fang_uuid.rti")]
    reject("missing-uuid-interface-producer", bad, "unbound interface producer")

    bad = copy.deepcopy(value)
    bad["actions"][theorem_index]["actionKey"] = "fixture-secret-not-an-actual-secret"
    reject("invalid-retained-action-key", bad, "invalid retained action key")

    # Real selected named files: omission, detached/repeated name, bare
    # word, or supplying a fresh spec to the shared theorem all fail.
    cargs = graph.command(graph.actions[contracts_index])
    spec = values(cargs, "--antt")
    proof = values(argv, "--antt")
    require(len(spec) == len(proof) == 1, "wrong control proof/spec inventory")
    spec, proof = spec[0], proof[0]

    def remove_selector(args, value):
        i = args.index(value)
        del args[i - 1:i + 1]

    reject("missing-projection-spec-selector", args_change(contracts_index,
           lambda a: remove_selector(a, spec)), "wrong exact proof/spec inventory: --antt")
    reject("detached-projection-proof-selector", args_change(theorem_index,
           lambda a: a.__setitem__(a.index(proof), "Lib.antt=detached/Lib.antt")),
           "wrong exact proof/spec inventory: --antt")
    reject("repeat-projection-proof-selector", args_change(theorem_index,
           lambda a: insert_before_root(a, "--antt", proof)), "wrong exact proof/spec inventory: --antt")
    reject("bare-projection-proof-word", args_change(theorem_index,
           lambda a: insert_before_root(a, proof)), "bare or incorrectly selected proof/spec file")
    reject("extra-shared-theorem-spec", args_change(theorem_index,
           lambda a: insert_before_root(a, "--spec", spec)), "wrong exact proof/spec inventory: --spec")
    reject("ambiguous-proof-selector-equals", args_change(theorem_index,
           lambda a: insert_before_root(a, "--antt=" + proof)), "ambiguous flag: --antt")

    # These are actual named source inputs, not merely the dependency root.
    # Delete one declared ID at a time from the actual selected action.
    def drop_source(name, suffix):
        record = baseline["producer_records"][name]
        inputs = record["checked_inputs"]
        matches = [(path, identifier) for path, identifier in inputs.items()
                   if path.endswith(suffix)]
        require(len(matches) == 1, "missing exact source control: " + suffix)
        path, identifier = matches[0]
        index = action_index(name)
        reject("detached-source-" + name + "-" + suffix,
               inputs_change(index, lambda ids: ids.remove(identifier)),
               "detached or ambiguous declared input: " + path)

    for name, suffix in (("fang_uuid.contracts", "/src/codec.rt"),
                         ("fang_uuid.theorem", "/src/v7.rt"),
                         ("fang_uuid.contracts", "/specs/Lib.antt"),
                         ("fang_uuid.theorem", "/proofs/Lib.antt"),
                         ("fang_tls_openssl.contracts", "/src/crypto.rt"),
                         ("fang_tls_openssl.theorem", "/src/ffi.rt"),
                         ("fang_uuid.rti", "/src/v7.rt"),
                         ("fang_tls_openssl.rti", "/src/crypto.rt")):
        drop_source(name, suffix)
    if target == "uuid_random_test_harness":
        name = "fang_uuid_random.tests.theorem"
        index = action_index(name)
        selected = values(graph.command(graph.actions[index]), "--spec")
        require(len(selected) == 1, "wrong unlinked control spec")
        selected = selected[0]
        reject("missing-unlinked-spec-selector", args_change(index,
               lambda a: remove_selector(a, selected)), "wrong exact proof/spec inventory: --spec")
        drop_source(name, "specs/Lib.antt")

    # Actual closure omissions, including internally consistent removal
    # of an argument and declared ID, cannot pass as a smaller graph.
    def face_index(name):
        aid = baseline["producer_records"][name]["artifact_id"]
        hits = [i for i, action in enumerate(graph.actions)
                if aid in map(int, action.get("outputIds", []))]
        require(len(hits) == 1, "wrong exact control complete-face producer")
        return hits[0]

    def drop_producer(name):
        bad = copy.deepcopy(value)
        del bad["actions"][face_index(name)]
        return bad

    for filename in ("core.theorem", "std.theorem", "std.rtb", "fang_uuid.rtb",
                     target + ".crate.rtb", "hash_maker_compiler_logic", "hash_maker_stated_logic"):
        reject("missing-complete-face-" + filename, drop_producer(filename))

    def remove_arg_and_input(index, artifact_id, flag=None):
        path = graph.path(artifact_id)
        bad = args_change(index, lambda a: a.__delitem__(
            slice(a.index(path) - int(flag is not None), a.index(path) + 1)))
        new_set = max(graph.sets) + 1
        ids = graph.inputs(graph.actions[index]) - {artifact_id}
        bad["depSetOfFiles"].append({"id": new_set, "directArtifactIds": sorted(ids)})
        bad["actions"][index]["inputDepSetIds"] = [new_set]
        return bad

    for filename, flag in (("std.theorem", None), ("std.rtb", "--bodies")):
        row = baseline["producer_records"][filename]
        reject("coherent-omission-" + filename, remove_arg_and_input(
               verdict_index, row["artifact_id"], flag))
    index = action_index("fang_uuid_random.theorem")
    logic_roots = values(graph.command(graph.actions[index]), "--logic")
    root_arg = logic_roots[0]
    reject("omitted-logic-root", args_change(index, lambda a: remove_selector(a, root_arg)))
    reject("wrong-logic-root-path", args_change(index, lambda a:
           a.__setitem__(a.index(root_arg), root_arg + "/wrong")))
    reject("unexpected-proof-policy-selector", args_change(index, lambda a:
           insert_before_root(a, "--only", "decoy")), "unknown selected package proof flag")
    reject("unexpected-proof-policy-assignment", args_change(index, lambda a:
           insert_before_root(a, "--trial=decoy")), "unknown selected package proof flag")
    std_flags_index = face_index("core.theorem")
    reject("extra-standard-unproved", args_change(std_flags_index, lambda a:
           insert_before_root(a, "--unproved-module", "decoy")), "wrong pinned sliced standard theorem face")
    reject("missing-standard-sliced", args_change(std_flags_index, lambda a: a.remove("--sliced")),
           "wrong pinned sliced standard theorem face")
    hash_index = face_index("hash_maker_stated_logic")
    base_id = baseline["producer_records"]["hash_maker_compiler_logic"]["artifact_id"]
    reject("detached-complete-hash-chain", inputs_change(hash_index, lambda ids: ids.remove(base_id)))
    source_record = baseline["producer_records"]["fang_uuid.rtb"]
    source_path = next(p for p in source_record["checked_inputs"] if p.endswith("/src/v7.rt"))
    reject("detached-uuid-body-source", inputs_change(face_index("fang_uuid.rtb"),
           lambda ids: ids.remove(source_record["checked_inputs"][source_path])))
    wrong_side = baseline["producer_records"]["fang_uuid.rti"]["paired_output_id"]
    reject("source-face-self-input", inputs_change(face_index("fang_uuid.rti"), lambda ids: ids.add(wrong_side)))

    # Additional real local proof/spec artifact declared without its named
    # selector must fail even though all required selectors remain present.
    spec_path = spec.split("=", 1)[1]
    spec_id = baseline["producer_records"]["fang_uuid_random.contracts"]["checked_inputs"][spec_path]
    reject("unselected-local-spec-declaration", inputs_change(theorem_index, lambda ids: ids.add(spec_id)))
    if target == "uuid_random_test_harness":
        record = baseline["producer_records"][target + ".crate.theorem"]
        protocol_path = next(p for p in record["checked_inputs"] if p.endswith("/bazel/harness/protocol.rt"))
        reject("detached-actual-harness-protocol", inputs_change(action_index(target + ".crate.theorem"),
               lambda ids: ids.remove(record["checked_inputs"][protocol_path])))

    # Coherent nested source omissions: removing an actual nested source
    # from both the hash script and its declared edge must still fail the
    # independently pinned inventory, even if a direct root source remains.
    for stage in ("compiler_logic", "stated_logic", "logic", "linux_logic"):
        key = "hash_maker_" + stage
        row = baseline["producer_records"][key]
        idx = face_index(key)
        paths = [(name, sid) for name, ids in row["source_ids_by_root"].items() for sid in ids]
        roots = logic_root_specs(Path(baseline["compiler"]["path"]).parent.name, True)
        # LinuxHost has no nested sources at this pin; choose a directly
        # named file there, while exercising nested omission in other layers.
        name, sid = next(((name, sid) for name, sid in paths
                          if "/" in graph.path(sid).removeprefix(roots[name] + "/")), paths[0])
        root = logic_root_specs(Path(baseline["compiler"]["path"]).parent.name, True)[name]
        relative = graph.path(sid).removeprefix(root + "/")
        bad = inputs_change(idx, lambda ids: ids.remove(sid))
        mutated = bad["actions"][idx]
        args = graph.command(graph.actions[idx])
        shell_index = next(i for i, word in enumerate(args) if word.startswith("set -e\nexec > "))
        lines = args[shell_index].splitlines()
        line_index = next(i for i, line in enumerate(lines) if line.startswith(
            "bash external/" + Path(baseline["compiler"]["path"]).parent.name +
            "/bazel/hash_library.sh " + name + " '" + root + "' "))
        prefix, _, rels = lines[line_index].partition("'" + root + "' ")
        relative_paths = rels.split(" ")
        require(relative_paths.count(relative) == 1, "wrong control nested path")
        relative_paths.remove(relative)
        lines[line_index] = prefix + "'" + root + "' " + " ".join(relative_paths)
        args[shell_index] = "\n".join(lines)
        mutated["arguments"] = args
        mutated["paramFiles"] = []
        reject("coherent-missing-nested-hash-source-" + stage, bad)
        # Exact command itself, not just output/dependency names.
        reject("extra-hash-shell-command-" + stage, args_change(idx, lambda a:
            a.__setitem__(shell_index, a[shell_index] + "\necho decoy")))

    logical_sid = next(i for i in baseline["producer_records"]["hash_maker_compiler_logic"][
        "source_ids_by_root"]["std"] if "/Algebra/" in graph.path(i))
    reject("detached-complete-checked-core-logic-source", inputs_change(action_index("checked_logic"),
           lambda ids: ids.remove(logical_sid)))
    reject("detached-complete-checked-linux-logic-source", inputs_change(action_index("checked_linux_logic"),
           lambda ids: ids.remove(logical_sid)))
    reject("detached-complete-verdict-nested-logic-source", inputs_change(verdict_index,
           lambda ids: ids.remove(logical_sid)))
    reject("detached-complete-projection-nested-logic-source", inputs_change(theorem_index,
           lambda ids: ids.remove(logical_sid)))
    for face in ("std.rti", "std.rtb", "std.theorem", "std.contracts"):
        row = baseline["producer_records"][face]
        source_id = next(i for i in row["exact_source_ids"] if graph.path(i).endswith(".rt")
                         and not graph.path(i).endswith("/src/lib.rt"))
        reject("detached-standard-nested-source-" + face, inputs_change(face_index(face),
               lambda ids: ids.remove(source_id)))
    for face in ("std.contracts", "std.theorem"):
        row = baseline["producer_records"][face]
        proof_id = next(i for i in row["selected_antt_source_ids"]
                        if "/" in graph.path(i).split("/" + ("specs" if face.endswith("contracts")
                                                      else "proofs") + "/", 1)[-1]
                        and ("/specs/" in graph.path(i) if face.endswith("contracts")
                             else "/proofs/" in graph.path(i)))
        idx = face_index(face)
        path = graph.path(proof_id)
        bad = inputs_change(idx, lambda ids: ids.remove(proof_id))
        args = graph.command(graph.actions[idx])
        selector = next(v for v in values(args, "--antt") if v.split("=", 1)[1] == path)
        remove_selector(args, selector)
        bad["actions"][idx]["arguments"] = args
        bad["actions"][idx]["paramFiles"] = []
        reject("coherent-missing-standard-antt-" + face, bad)
    real_publish = baseline["producer_records"]["published_executable"]
    pub_idx = face_index("published_executable")
    reject("missing-exact-published-producer", drop_producer("published_executable"))
    reject("detached-published-verdict", inputs_change(pub_idx,
           lambda ids: ids.remove(real_publish["verdict_input_id"])))
    reject("wrong-published-command", args_change(pub_idx, lambda a:
           a.__setitem__(a.index('cp "$1" "$2"'), 'cp "$2" "$1"')))
    reject("wrong-published-input-word", args_change(pub_idx, lambda a:
           a.__setitem__(-2, a[-2] + ".other")))

    # Equivalent argument flattening and reversed action order must not
    # affect the proven relationships. Only argument counts/hashes persist.
    selected_proof_ids = {row["artifact_id"] for row in baseline["producer_records"].values()
                          if row["mnemonic"] in ("RattleTheorem", "RattleContracts",
                                                "RattleTyping", "RattleVerdict")}
    same = copy.deepcopy(value)
    for i, action in enumerate(same["actions"]):
        if selected_proof_ids.intersection(int(v) for v in action.get("outputIds", [])):
            action["arguments"] = graph.command(graph.actions[i])
            action["paramFiles"] = []
    same["actions"].reverse()
    require(verify(same, provider, target, ledger, head) == baseline,
            "equivalent graph changed the record")
    # Arbitrary environment metadata must never enter the retained record.
    hidden = copy.deepcopy(value)
    marker = "fixture-secret-not-an-actual-secret"
    hidden["actions"][verdict_index]["environmentVariables"] = [{"key": "TOKEN", "value": marker}]
    hidden_record = verify(hidden, provider, target, ledger, head)
    require(hidden_record == baseline and marker not in json.dumps(hidden_record),
            "unselected environment escaped the scrubbed record")
    return passed


# Compare real regular files after graph verification. No symlink/pipe
# fallback, no reconstructed executable or attempted execution. The
# checked pinned RattlePublish rule copies the verified verdict bytes.
def equal_streams(left, right, chunk_size=1024 * 1024):
    sha = hashlib.sha256()
    size = 0
    while True:
        a, b = left.read(chunk_size), right.read(chunk_size)
        require(a == b, "published executable differs from exact verdict")
        if not a:
            break
        sha.update(a)
        size += len(a)
    return size, sha.hexdigest()


def executable_comparison(ledger, target):
    published, verdict_file = ledger.parent / target, ledger.parent / (target + ".verdict")
    def regular(path):
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            require(stat.S_ISREG(os.fstat(fd).st_mode), "nonregular conditional executable")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
    with regular(verdict_file) as check, regular(published) as actual:
        expected_size = os.fstat(check.fileno()).st_size
        require(expected_size > 0 and expected_size == os.fstat(actual.fileno()).st_size,
                "different or empty conditional executable")
        size, digest = equal_streams(check, actual)
        require(size == expected_size, "conditional executable changed during comparison")
    return {"bytes": size, "sha256": digest, "byte_equal": True, "both_regular_no_symlinks": True}


def executable_compare_controls():
    sample = b"abc" * 17
    require(equal_streams(io.BytesIO(sample), io.BytesIO(sample), 8) ==
            (len(sample), hashlib.sha256(sample).hexdigest()), "equivalent stream control rejected")
    for bad in (sample[:-1], sample + b"z", sample[:8] + b"z" + sample[9:]):
        try:
            equal_streams(io.BytesIO(sample), io.BytesIO(bad), 8)
        except AssertionError:
            pass
        else:
            raise AssertionError("executable comparator accepted a byte difference")
    return 3


def main():
    if len(sys.argv) != 7:
        raise SystemExit("usage: check-verdict.py PROVIDER TARGET GRAPH.json LEDGER EVIDENCE.json HEAD")
    provider, target, filename, ledgerfile, report, head = sys.argv[1:]
    raw = Path(filename).read_bytes()
    ledger = Path(ledgerfile)
    value = json.loads(raw)
    evidence = verify(value, provider, target, ledger, head)
    evidence["actual_regular_executable_comparison"] = executable_comparison(ledger, target)
    evidence["rejected_executable_compare_controls"] = executable_compare_controls()
    evidence["rejected_checker_controls"] = controls(value, provider, target, ledger, head)
    evidence["rejected_full_ledger_controls"] = ledger_controls(ledger.read_bytes())
    evidence["raw_graph_sha256"] = hashlib.sha256(raw).hexdigest()
    Path(report).write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{provider}/{target}: exact UUID projection, library/program contract and conditional verdict "
          f"producers; ten imports, no fallback; {len(evidence['rejected_checker_controls'])} rejected "
          "checker mutations and equivalent graph accepted", flush=True)


if __name__ == "__main__":
    main()
