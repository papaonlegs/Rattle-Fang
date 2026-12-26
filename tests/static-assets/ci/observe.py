"""Bind selected hosted application/evidence roles to the pinned Rattle/Bazel graph.

Only sanitized identity/duration receipts leave the isolated evaluator. This is
not an independent validator of every transitive standard or Fang theorem.
"""
import codecs
import copy
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tempfile

TARGET = "//:asset_consumer"
NAME = "asset_consumer"
TARGET_LABELS = {TARGET, "@" + TARGET, "@@" + TARGET}
MAX_EVIDENCE_BYTES = 64 * 1024 * 1024
MAX_EXECUTION_BYTES = 512 * 1024 * 1024
COMPILER_SHA256 = "f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
RATTLE_COMMIT = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
RATTLE_TREE = "9493ee9075eac51400db09d3dbdb5c37357a0a0f"
MALLOC_ENV = {"GLIBC_TUNABLES": "glibc.malloc.top_pad=67108864:glibc.malloc.hugetlb=1:glibc.malloc.tcache_count=1000"}
GENRULE_ENV = {"PATH": "/bin:/usr/bin:/usr/local/bin"}
STD = ("core", "access", "alloc", "global", "heap", "os", "std")
STD_DIRECT = {"core": (), "access": ("core", "os"), "alloc": ("core", "global"),
              "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
              "std": ("core", "access", "alloc", "global", "heap", "os")}
APP_SOURCES = ("src/main.rt", "src/generated.rt")
LOGIC_STAGES = (("compiler_logic", 0, 16, 494, 494),
                ("stated_logic", 16, 37, 1017, 1511),
                ("logic", 37, 41, 238, 1749),
                ("linux_logic", 41, 42, 10, 1759))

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


# Exact immutable pinned source inventories; digest is SHA-256 of
# compact JSON of sorted relative source names. Independently rehashed
# upstream source trees and the generated pinned call-table inventory.
# The complete path sequences in the pinned compiler's actual #526
# provider graph (both modes) match these 42 existing digests in exact
# Bazel order, not merely as sets of filenames (1,759 paths in total).
PINNED_LOGIC_SOURCE_DIGESTS = {
    "std": [
        85,
        "ee5ac2b4b9c87323de9dce782653220801cb445e6c0ade25c49d4511337f8aea"
    ],
    "native": [
        36,
        "6d02a4c3f116d422e58e57ac3de37fcd6e367f1b17aa0f22292bb776d6e65308"
    ],
    "collections": [
        24,
        "bbc480cb1d449d7d14add827762b0a0b8b050dd4a09cf795eb7f1c28857d25a3"
    ],
    "seplogic": [
        194,
        "c61668273eebbf4e0657e8464c5e90a6ddef5f30a095078a8e558b3cb41b765f"
    ],
    "RattleIntegers": [
        5,
        "26f84b69a2f642325b8ea7668b64a028fce23852dc780ff38b33254425ac0a94"
    ],
    "RattleTrees": [
        6,
        "2c496982bb3133a47db0657c0633e643bc6c4a0a5ae84534fd535d70598ece13"
    ],
    "RattleIeee": [
        7,
        "cda9c708f3807577080f78b346f6a3703f170c50097499dc9e8226ce38a344c7"
    ],
    "RattleLanguage": [
        45,
        "d55407af674ac51d7318f4eeb22d714cfadc34960c412ff96ea38ba576c19860"
    ],
    "RattleTypeCheck": [
        10,
        "baf52b1ea7d81c2681ef5f123a3864dd792019e67f3efbc57ebb4f4c01d52dbe"
    ],
    "RattleMemory": [
        6,
        "cb58247752ab198152835901d77bc88ea8e87e3ae15a36e69de46e5dab40fd9c"
    ],
    "RattleDenotation": [
        14,
        "31b8cfac34ea3fa45c3ab4cbf67bae2c6cce98ab4bb05bbed0155d279db993bf"
    ],
    "RattleMachine": [
        12,
        "7d46e67a286dd39c03d1604f9dbfbf9feeca31efddf9f0d3dba569f0cb29eaa6"
    ],
    "RattleGuarantees": [
        12,
        "4eb244602ea4568942e68a8eade21b4652660f7b9fa3f75fabd905d046e19af4"
    ],
    "RattleLinuxInputs": [
        2,
        "39fa8413f9ffd671ca8b9c017fff2504b4b91d8d7b0ac02eb645125aa2b56902"
    ],
    "RattleAssembly": [
        32,
        "b35c99555587ece600b2f24aab0d872edce2d2f513cc94ad32fb1e71ef99ef5a"
    ],
    "RattleRoutines": [
        4,
        "ab9817e5f14f659c7122f997a43aaa31b64453d807f66c558ed12903efabfce3"
    ],
    "RattleCallTable": [
        27,
        "13e1875d70c9f5b384d5c74178070d31f75283a384dbdab8c1b36d079173bcf4"
    ],
    "RattleLinux": [
        10,
        "87bf7e8a3fe96c7f9c2aaae9bc9e0e20e53cc069df3bba9e7d596b55323eb457"
    ],
    "RattleAssertions": [
        8,
        "6e76fb42ceb601ce92ab07db9dd1acb130481a0c98e3f42c5ed7eccf990e90d4"
    ],
    "RattleTriples": [
        24,
        "f6d9ee10eb2494cb2394c8af804c096545e27df72d586bb6ef49fc5dae0c2fb8"
    ],
    "RattleOwnership": [
        44,
        "a067ce44ccee432c351ac28e4ef1cc88496f9391457743a9002171c8ffb082a0"
    ],
    "RattleSpecs": [
        54,
        "2d07e186544265c0365411f65355bbfc0bfb9cd084ee83f4e1e0373873961f76"
    ],
    "RattleLinuxSignatures": [
        4,
        "5980997fe28ee24498c9008336d4a62abd1cc081bda63e317d42da2e426b8699"
    ],
    "RattleDescriptions": [
        60,
        "cf1754a895ad61c8296298a0e26bde748f70bdb179956f167ddafd0a86065d3d"
    ],
    "RattleGenerated": [
        74,
        "627a0c1b58e7599c74188879507944e1e9d4de8684931e4cb41c82e9229301c6"
    ],
    "RattleSep": [
        190,
        "7bd824e2d7cbe2b236f0b064f4bfb4eaa0697b833c3eacdf3764290e08b45161"
    ],
    "RattleTypes": [
        66,
        "1a6985371f8d955500092cf19f750412556a80ed911650bb5c8e5048ac206231"
    ],
    "RattleContracts": [
        67,
        "0497a91b18e38f1d0c6a4675188c3f26f38da2a8ba713ba78ab73fa901206fa1"
    ],
    "RattleStatements": [
        95,
        "fa1438727709c28032602699677ca8faaa80da073d8f865877b92d2f27391b87"
    ],
    "RattleCoroutines": [
        12,
        "223ba2a603bcc4e8adf3ddfd8dda82028475dfbfc688b171cf0bf26b8bb9cb29"
    ],
    "RattleTyping": [
        95,
        "da1a1149b7c05e21f799f028ee60372e8b3b9393a2aa69d7562b56c4d9672b4b"
    ],
    "RattleFutures": [
        10,
        "d0f3c56b874ed8209e3852ee35bd793b942ff57b7164c49d075da56f658b5c68"
    ],
    "RattleGlue": [
        29,
        "d18f4ce94c86b2f7b1ca57bb12b9677e025f7b7f05f87b63af3f2ea77e91cd7e"
    ],
    "reals": [
        74,
        "b6b4b90c577e0a8f0c78f1ac074d56c5b1bb3fc93c713b0f5022a489eb82f2e6"
    ],
    "RattleFloats": [
        52,
        "58f26a870952f0c92f16722e9c4e284247747e0c5df09ed4f43610b0ff330e1a"
    ],
    "RattleForeign": [
        4,
        "1fc35f04ccfb3c45a71b1e643b1778a023cd2d886c262e276f130040b2368b6e"
    ],
    "RattleSwapping": [
        18,
        "f39008fdfff503d0a4e9d09b97918624dc1a766c0441f1d4e8d5aa1935c967d7"
    ],
    "text": [
        11,
        "7dc5274eb5666b2c282705a9ceadbd2db1fd1d0620c33970bff5483559b067c2"
    ],
    "RattleChecker": [
        206,
        "e36c26c6f13d8b4a650b99896345781b16e6ced8051063f137fd608fd5df5285"
    ],
    "RattleLinuxDescriptors": [
        9,
        "e0daf0fc6af21d8cab07154baae52ccecd7ef7767ccf5c9b3f6f91ad0d7b449d"
    ],
    "RattleReordering": [
        12,
        "bfe6d2e2b45c43921352ac13108e6350866b9ad60a718a617a8edb8a26675416"
    ],
    "RattleLinuxHost": [
        10,
        "9258d42514844e6b597124cce5df7977a8d768d5bf46272752c04c14658b5a17"
    ]
}

GENERATED_CALL_TABLE = {
  "Abi/Commands.antt": [
    23346,
    "c732ebcb151654d5940248e7a5e1bd581a5625d2320e96ef9c1753524c940227",
    "49478f8bb7da882f52e07f5387875cf087328d07"
  ],
  "Abi/ElfNumbers.antt": [
    2544,
    "c26979a90e6bc19e9826bc8afde743506aacaeb691b7f27a1e636c11f9e8f29b",
    "c16b868f83515fbd0cf1169aeef425e1b9f313ad"
  ],
  "Abi/Errno.antt": [
    1731,
    "d15e67e8f89bdf40372030cfe0e3f04e0b880f4de5fa9bb32a94a17736084d7a",
    "7a07b77e2dae6c5fe411dfbe8ec232465bb87cb6"
  ],
  "Abi/Flags.antt": [
    10311,
    "5009f8be312ef5323a641587d1aff14493fe92a136ecedb17646aa4ba79be3f6",
    "c9065fcfcb1dc92eb04521794b49d38b59d122e9"
  ],
  "Abi/Lib.antt": [
    91,
    "2c0f80d2ac9d157bd52e2c38a70dc418d03c5bc5880896e617d85d7faa0de3e6",
    "a8c7e17a5b623b41c45753fdad531db920595488"
  ],
  "Abi/Sysno.antt": [
    11095,
    "de2bdc1a08464efb775cb804aeeeb0951ee42386c67b10f47433e82c725a9ea3",
    "34c00a6663c3e0ea9fd01090e287fbd6822f9089"
  ],
  "Abi/Wait.antt": [
    1051,
    "f7c291ffc1a80eacc347dad99acd44b97b9d0214215c48bda0fe8fcf65e7e99f",
    "a67b3c10d6bb1791eeb97bed1504f8f1b78eb1a0"
  ],
  "Base/Bits.antt": [
    4155,
    "6f38213620fa0aff6ac404fc6814ebd0ea4bfaa2614132d82817acba6f24a2b2",
    "f0f89ea62e40d463d7d839bae80170a3c5576597"
  ],
  "Base/Lib.antt": [
    29,
    "8626dc32d3594d530c703c42f1702c14f54e7df9d4658a97f607808d72c112e9",
    "82358b113d7fda7465d4204f98151c4a6fce7922"
  ],
  "Base/Prelude.antt": [
    1052,
    "bf86b64d9f5bf285afc89016e2ba5eab4a1d8397c0e080dcbbec0c437060bf29",
    "e1a90b496d87921c050cf7f0ec8e0591a58d0c4a"
  ],
  "Init.antt": [
    1127,
    "c79ebf14f95d4f0e0c1f3a843b8a868e59e76fb77c4c71addabca2f3d96d2fd1",
    "16d8578824bc765a4fdc8a64953028268f73eb0b"
  ],
  "Init/Basic.antt": [
    3314,
    "2363cfd95ca8a2c5b2ec4bb91fe4872e15f1138e0197befca49818b8052bd52b",
    "d327730bb0d37038822675c4c73e442004c14af4"
  ],
  "Lib.antt": [
    80,
    "c567a0517321214dd91c47e108af6859e57506de61e4c98cfc7aa271f10119d9",
    "258c6b6ce8621dc66d7ff084c6b29e8366662bc6"
  ],
  "Linux/External/Checks.antt": [
    2317,
    "6227565285cfdf66bb61dfbdea96631ef1ad38ac7153136239d849aebb293f5a",
    "42c9367827518b986cd6cdb22be4643b9bd4e82c"
  ],
  "Linux/External/Lib.antt": [
    46,
    "b3ca3f0b27dc5afe6205ebd80d724b0a62b7da25bd4e60afd0c0b3e4666e1626",
    "785ee7cf3815958d6586be863acb3fe4532db5df"
  ],
  "Linux/External/Rows.antt": [
    63419,
    "9f6914d0ef491df84a97c6f7ba6f33c373aa4314cf243524fbbbd446d5b9c6f0",
    "2b9dad71b17540291fb166d3c2eb396eeb71f253"
  ],
  "Linux/External/Signature.antt": [
    14939,
    "15073d858ca76e59629eae2790e84e5f5885799561e61c026a1054099bf65da3",
    "424abe6bfd37545a3ee2f281535682a36f8bb4e2"
  ],
  "Linux/Lib.antt": [
    17,
    "a79b4103b3f4ae31c1152274276d4e2c97fb58b22ce122e8bf0d42c8922f1fed",
    "5f40799a06e1871ea56dfb3dcd2d1ca706ae9636"
  ],
  "Machine/Interface.antt": [
    2011,
    "d61693f57e7251c88ee5ba73b140e411d9dcb1edfbeb88d1e65b08cf407cf6ff",
    "583a9185a57a5f90feb20956f574c290ae30898b"
  ],
  "Machine/Lib.antt": [
    18,
    "5ce7fa07798c26a95b410f89fd37f3ab99fbdc5c2bce7960e4074d5c6fd6d15e",
    "13f76550fe3278ca5c96e14145b9369ef7e0fcdf"
  ],
  "Std/BitVec.antt": [
    5861,
    "3501f6d8f0a94c5324b8b08eaf30f1bed6c901c7911e32bfe5aa9bb1bb6ef5cf",
    "39aec3267e25ac4804fa7c65646f6cbbfab8fd5b"
  ],
  "Std/Fin.antt": [
    1120,
    "ed7716d57baa308b4d0d690b7b92ece7bcf3fc99000ac7a028b8ecc41e68ee8c",
    "3f3a53df89dbb89fd75bc135eb5e419af09c0e5d"
  ],
  "Std/Int.antt": [
    2013,
    "c5eb8d941f03c46b4dc91cc44616fb9204d3134b2b74d7c72a4bdb1881a5fd4b",
    "92ec81fc22ac30a507c3fe0d823ed3aad53ae5e6"
  ],
  "Std/Lib.antt": [
    79,
    "3c52ebac963e4cc4e95f84dec9c0382c16cd1130a220b5e3936f62cc3b889379",
    "cc2dea60295512d6791049351a309a0227fd6752"
  ],
  "Std/List.antt": [
    6267,
    "07033b7c41b70964d5a24da34fba03811f33185cae3dc0cd356b14a88c0872fb",
    "5d3f7d0075e9c9b6463e514f6e84822a88ccfd87"
  ],
  "Std/Nat.antt": [
    3298,
    "06c9bbf6cd9c2e9b0a287d4c16e57b759a264bafbfee6f3c66fb60835f86836d",
    "d305b49fe3b903e5e50973150c72e9dc4fe2a9ef"
  ],
  "Std/Option.antt": [
    1291,
    "427c95cc268d7ced84e752f09e2a7e32bac1aac1fdf8cda40dfc01307e4d0279",
    "a71432e527302e313a5f688743966cde814732d6"
  ]
}


def require(condition, reason="invalid exact embedded asset build evidence"):
    if not condition:
        raise AssertionError(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def compact(value):
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def digest_path(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 512 * 1024 * 1024)
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def blob_sha(path):
    return git_blob_bytes(path.read_bytes())


def under(path, root):
    return path.resolve(strict=True).is_relative_to(root.resolve(strict=True))


def unique_pairs(items):
    result = {}
    for key, value in items:
        require(key not in result, "duplicate build evidence field")
        result[key] = value
    return result


def invalid_constant(_):
    raise AssertionError("invalid build evidence number")


def finite_float(value):
    parsed = float(value)
    require(math.isfinite(parsed), "invalid build evidence number")
    return parsed


DECODER = json.JSONDecoder(object_pairs_hook=unique_pairs, parse_constant=invalid_constant,
                           parse_float=finite_float)


def read_limited(path):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= MAX_EVIDENCE_BYTES)
    return path.read_bytes()


def json_value(raw):
    return DECODER.decode(raw.decode("utf-8", errors="strict"))


def json_stream(raw):
    text = raw.decode("utf-8", errors="strict")
    at = 0
    while at < len(text):
        while at < len(text) and text[at].isspace():
            at += 1
        if at == len(text):
            break
        value, at = DECODER.raw_decode(text, at)
        require(type(value) is dict, "nonobject execution log record")
        yield value


def execution_records(path, graph, roles):
    # The pinned MessageOutputStreamWrapper.JsonOutputStreamWrapper writes
    # concatenated, pretty-printed JSON objects without a record delimiter.
    # Do not infer the record boundary from a line break.
    require(path.is_file() and not path.is_symlink()
            and 0 < path.stat().st_size <= MAX_EXECUTION_BYTES, "invalid actual execution log size")
    digest = hashlib.sha256()
    wanted = {graph.path(number): name for name, number in roles.items()}
    selected = {}
    decoder = codecs.getincrementaldecoder("utf-8")("strict")
    pending = ""
    with path.open("rb") as stream:
        while True:
            raw = stream.read(1024 * 1024)
            digest.update(raw)
            pending += decoder.decode(raw, final=not raw)
            at = 0
            while at < len(pending):
                while at < len(pending) and pending[at].isspace():
                    at += 1
                if at == len(pending):
                    break
                try:
                    record, end = DECODER.raw_decode(pending, at)
                except json.JSONDecodeError:
                    require(bool(raw), "incomplete or malformed actual execution log")
                    break
                require(type(record) is dict and end - at <= MAX_EVIDENCE_BYTES,
                        "invalid actual execution record")
                at = end
                outputs = record.get("listedOutputs", [])
                require(type(outputs) is list and all(type(value) is str for value in outputs))
                names = set(outputs).intersection(wanted)
                if not names:
                    continue
                require(len(names) == 1, "competing measured spawn roles")
                role = wanted[names.pop()]
                require(role not in selected, "duplicate measured spawn")
                selected[role] = record
            pending = pending[at:]
            require(len(pending) <= MAX_EVIDENCE_BYTES, "excessive actual execution record")
            if not raw:
                require(not pending.strip(), "trailing malformed actual execution record")
                break
    require(set(selected) == set(roles), "missing actual measured spawn")
    return selected, digest.hexdigest()


class Graph:
    def __init__(self, value):
        self.actions = value["actions"]
        self.artifacts = self.index(value["artifacts"])
        self.fragments = self.index(value["pathFragments"])
        self.targets = self.index(value["targets"])
        self.dep_sets = self.index(value["depSetOfFiles"])
        self.paths, self.dep_cache, self.input_cache = {}, {}, {}
        self.claims, self.path_ids = {}, {}
        for number in self.artifacts:
            self.path_ids.setdefault(self.path(number), set()).add(number)
        for action in self.actions:
            for number in action.get("outputIds", []):
                number = int(number)
                self.claims.setdefault(self.path(number), []).append((number, action))

    @staticmethod
    def index(rows):
        result = {}
        for row in rows:
            number = int(row["id"])
            require(number > 0 and number not in result, "competing graph IDs")
            result[number] = row
        return result

    def path(self, number):
        number = int(number)
        if number in self.paths:
            return self.paths[number]
        fragment = int(self.artifacts[number]["pathFragmentId"])
        seen, parts = set(), []
        while fragment:
            require(fragment not in seen and fragment in self.fragments, "invalid graph path")
            seen.add(fragment)
            row = self.fragments[fragment]
            label = row["label"]
            require(type(label) is str and label not in ("", ".", "..") and "/" not in label
                    and "\\" not in label, "invalid graph path fragment")
            parts.append(label)
            fragment = int(row.get("parentId", 0))
        result = "/".join(reversed(parts))
        require(bool(result))
        self.paths[number] = result
        return result

    def tree(self, number):
        value = self.artifacts[number].get("isTreeArtifact", False)
        require(type(value) is bool, "invalid configured artifact kind")
        return value

    def owner(self, action):
        return self.targets[int(action["targetId"])]["label"]

    def output_ids(self, action):
        ids = [int(number) for number in action.get("outputIds", [])]
        require(len(ids) == len(set(ids)) and len(ids) == len({self.path(i) for i in ids}),
                "competing output identifiers")
        return set(ids)

    def inputs(self, action):
        if id(action) in self.input_cache:
            return self.input_cache[id(action)]

        def visit(number, active):
            number = int(number)
            require(number not in active, "cyclic execution input collection")
            if number not in self.dep_cache:
                row = self.dep_sets[number]
                values = {int(item) for item in row.get("directArtifactIds", [])}
                for child in row.get("transitiveDepSetIds", []):
                    values.update(visit(child, active | {number}))
                self.dep_cache[number] = values
            return self.dep_cache[number]

        values = set()
        for number in action.get("inputDepSetIds", []):
            values.update(visit(number, set()))
        require(len(values) == len({self.path(i) for i in values}), "competing exact input path IDs")
        self.input_cache[id(action)] = values
        return values

    def declared(self, action, path):
        ids = self.path_ids.get(path, set())
        require(len(ids) == 1 and ids <= self.inputs(action), "detached exact configured input ID")
        return next(iter(ids))

    def source(self, action, path):
        number = self.declared(action, path)
        require(not self.claims.get(path) and not self.tree(number), "original source has competing producer")
        return number

    def producer(self, number):
        path = self.path(number)
        matches = self.claims.get(path, [])
        require(self.path_ids.get(path) == {number} and len(matches) == 1
                and matches[0][0] == number, "missing or competing producer identifier")
        return matches[0][1]

    def product(self, path, mnemonic, owner, tree=False):
        matches = self.claims.get(path, [])
        require(len(matches) == 1, "missing or competing configured producer")
        number, action = matches[0]
        require(self.producer(number) is action and self.tree(number) is tree
                and action["mnemonic"] == mnemonic and self.owner(action).lstrip("@") == owner,
                "wrong configured producer kind, owner or mnemonic")
        return number, action

    def family(self, number, action, sides=()):
        ids = {number}
        for path, is_tree in sides:
            side, producer = self.product(path, action["mnemonic"], self.owner(action).lstrip("@"), is_tree)
            require(producer is action, "side artifact has different exact producer")
            ids.add(side)
        require(len(ids) == len(sides) + 1 and ids == self.output_ids(action),
                "wrong complete configured artifact family")


def graph_argv(action):
    # The pinned direct rules do not call use_param_file. The only relevant
    # upstream parameter-file wrappers are checked=take/record, which are
    # expressly outside this experiment. Reject every unexpected declaration
    # or @ reference rather than matching an unrelated raw spawn to expanded
    # analysis words or assuming the bytes of a virtual parameter file.
    argv = action.get("arguments", [])
    require(type(argv) is list and bool(argv) and all(type(word) is str for word in argv)
            and not action.get("paramFiles", []) and not any(word.startswith("@") for word in argv),
            "unsupported or detached exact application command parameters")
    return argv


def environment(rows, key, expected):
    require(type(rows) is list and all(type(row) is dict and set(row) == {key, "value"}
            and type(row[key]) is str and type(row["value"]) is str for row in rows),
            "wrong exact action environment format")
    names = [row[key] for row in rows]
    require(len(names) == len(set(names)) and {row[key]: row["value"] for row in rows} == expected,
            "wrong exact action environment")


def action_environment(action, expected):
    environment(action.get("environmentVariables", []), "key", expected)


def split_words(argv, leading, valued, switches):
    # Allow only the enumerated exact option grammar, with no variants,
    # duplicate selections or late flags after positional proof selectors.
    require(argv[:len(leading)] == leading, "wrong exact compiler launch")
    words, flags, seen = {}, [], set()
    index = len(leading)
    while index < len(argv):
        word = argv[index]
        if word in valued:
            require(index + 1 < len(argv) and not argv[index + 1].startswith("-"),
                    "missing exact selected flag value")
            words.setdefault(word, []).append(argv[index + 1])
            index += 2
        elif word in switches:
            require(word not in seen, "duplicate exact switch")
            flags.append(word)
            seen.add(word)
            index += 1
        else:
            require(not word.startswith("-") and all(not value.startswith("-") for value in argv[index:]),
                    "unsupported or weakened exact compiler option")
            break
    return words, set(flags), argv[index:]


def exact_values(words, expected, unordered=()):
    require(set(words) == set(expected), "missing or unexpected exact option")
    for flag, values in expected.items():
        actual = words[flag]
        require(len(actual) == len(set(actual)) and
                (set(actual) == set(values) if flag in unordered else actual == values),
                "wrong exact option selection")


def roots_for_stage(external, upto):
    return [(name, "external/rattle++call_table+call_table/src" if place is None
             else external + "/" + place) for name, place in LOGIC_ROOTS[:upto]]


def validate_graph(value):
    graph = Graph(value)
    root_matches = [path for path, items in graph.claims.items() if PurePosixPath(path).name == NAME + ".verdict"
                    and any(graph.owner(action) in TARGET_LABELS for _, action in items)]
    require(len(root_matches) == 1, "missing or competing application configuration")
    prefix = PurePosixPath(root_matches[0]).parent
    require(len(prefix.parts) == 3 and prefix.parts[0] == "bazel-out" and prefix.parts[2] == "bin")
    external = str(prefix / "external/rattle+")
    source_root = "external/rattle+"
    compiler_path = external + "/rattle"
    compiler, maker = graph.product(compiler_path, "Genrule", "rattle+//:bootstrapped")
    build_source = source_root + "/build/rattle"
    setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
    originals = [graph.source(maker, path) for path in (build_source, setup)]
    graph.family(compiler, maker)
    require(graph.inputs(maker) == set(originals) and graph_argv(maker) ==
            ["/bin/bash", "-c", "source " + setup + "; cp " + build_source + " " + compiler_path],
            "wrong exact compiler Genrule inputs or command")
    action_environment(maker, GENRULE_ENV)

    source_ids, source_names, logic, logic_records = set(), set(), {}, {}
    script = source_root + "/bazel/hash_library.sh"
    predecessor = None
    for stage, start, end, added_count, cumulative in LOGIC_STAGES:
        path = external + "/bazel/" + stage + ".hashes"
        hid, action = graph.product(path, "Action", "rattle+//bazel:" + stage)
        graph.family(hid, action)
        argv = graph_argv(action)
        prefix_text = "set -e\nexec > " + path + "\n"
        require(len(argv) == 3 and argv[:2] == ["/bin/bash", "-c"] and argv[2].startswith(prefix_text)
                and len(argv[2]) <= 64000, "wrong exact logical hash action shell")
        commands = argv[2][len(prefix_text):].split("\n")
        if predecessor is not None:
            require(commands[0] == "cat " + graph.path(predecessor), "wrong exact logical hash predecessor")
            commands = commands[1:]
        names = roots_for_stage(source_root, end)[start:end]
        require(len(commands) == len(names), "wrong exact logical hash action root count")
        staged, staged_names = set(), set()
        for line, (name, place) in zip(commands, names):
            command_prefix = "bash " + script + " " + name + " '" + place + "' "
            require(line.startswith(command_prefix), "wrong exact named logical hash root")
            relpaths = line[len(command_prefix):].split(" ")
            count, digest = PINNED_LOGIC_SOURCE_DIGESTS[name]
            require(len(relpaths) == len(set(relpaths)) == count and sha(compact(relpaths)) == digest
                    and all(rel.endswith(".antt") and all(part.replace("_", "").isalnum()
                        for part in rel[:-5].split("/")) for rel in relpaths), "wrong exact logical source inventory")
            paths = [place + "/" + rel for rel in relpaths]
            ids = {graph.source(action, item) for item in paths}
            require(len(ids) == count and not staged.intersection(ids), "competing logical source artifacts")
            staged.update(ids); staged_names.update(paths)
        script_id = graph.source(action, script)
        require(len(staged) == added_count and not staged.intersection(source_ids)
                and graph.inputs(action) == staged | {script_id} | ({predecessor} if predecessor is not None else set()),
                "wrong complete logical hash input closure")
        action_environment(action, {})
        source_ids.update(staged); source_names.update(staged_names)
        require(len(source_ids) == len(source_names) == cumulative)
        logic_records[stage] = {"output_id": hid, "script_id": script_id, "predecessor_id": predecessor,
                                "added_sources": added_count, "total_sources": cumulative,
                                "command_sha256": sha(compact(argv))}
        if stage in ("logic", "linux_logic"):
            logic[stage] = {"hash": hid, "sources": set(source_ids),
                            "roots": [name + "=" + place for name, place in roots_for_stage(source_root, end)]}
        predecessor = hid

    base = None
    for stage, checked in (("logic", "checked_logic"), ("linux_logic", "checked_linux_logic")):
        path = external + "/bazel/" + checked
        lid, action = graph.product(path, "RattleLogic", "rattle+//bazel:" + checked, True)
        graph.family(lid, action)
        info = logic[stage]
        commands = ["set -e"]
        if base is not None:
            previous = graph.path(base)
            commands += ["cp -RL " + previous + "/. " + path, "chmod -R u+w " + path]
        commands.append('exec ' + compiler_path + ' "$@"')
        argv = ["/bin/bash", "-c", "\n".join(commands), "", "logic", "--crate-name", checked,
                "--output", path, "--threads", "12", "--logic-hashes", graph.path(info["hash"])]
        argv += [word for root in info["roots"] for word in ("--logic", root)]
        require(graph_argv(action) == argv and graph.inputs(action) ==
                info["sources"] | {compiler, info["hash"]} | ({base} if base is not None else set()),
                "wrong complete configured checked logic command or inputs")
        action_environment(action, MALLOC_ENV)
        info["checked"] = lid
        logic_records[checked] = {"output_id": lid, "hash_id": info["hash"], "compiler_id": compiler,
                                  "predecessor_id": base, "source_count": len(info["sources"]),
                                  "command_sha256": sha(compact(argv))}
        base = lid

    # These are the exact chosen dependency outputs, not an assertion that
    # this evaluation revalidates every transitive library producer.
    def place(crate, suffix):
        if crate == NAME:
            return str(prefix / (NAME + suffix)), TARGET
        if crate == "fang":
            return str(prefix / "external/fang+" / ("fang" + suffix)), "fang+//:fang"
        require(crate in STD)
        return external + "/library/" + crate + "/" + crate + suffix, "rattle+//library/" + crate + ":" + crate

    def role(crate, suffix, mnemonic):
        path, owner = place(crate, suffix)
        return graph.product(path, mnemonic, owner)

    def rid(crate, suffix, mnemonic):
        return role(crate, suffix, mnemonic)[0]

    crates = [*STD, "fang"]
    direct = ("core", "fang", "std")
    interfaces, codegen_interfaces = [], []
    for crate in direct:
        interface, action = role(crate, ".rti", "RattleInterface")
        graph.family(interface, action, [(place(crate, ".rtc")[0], False)])
        layout, layout_action = role(crate, ".rtc", "RattleInterface")
        require(layout_action is action and layout != interface, "detached exact direct codegen layout producer")
        interfaces.append(interface)
        codegen_interfaces.append(layout)
    contracts, passed, dep_proofs, body_hints = [], [], {}, {}
    for crate in crates:
        contract, action = role(crate, ".contracts", "RattleContracts")
        cpath = graph.path(contract)
        graph.family(contract, action, [(cpath + extension, extension == ".cache")
                                         for extension in (".below", ".records", ".layouts", ".cache")])
        contracts.append(contract)
        passed.append(rid(crate, ".contracts.below", "RattleContracts"))
        suffix = ".theorem" if crate in STD else ".typing"
        proof, action = role(crate, suffix, "RattleTheorem" if crate in STD else "RattleTyping")
        graph.family(proof, action, [(graph.path(proof) + ".cache", True)])
        dep_proofs[crate] = proof
        body, action = role(crate, ".rtb", "RattleBodies")
        graph.family(body, action, [(place(crate, ".rtg")[0], False)])
        body_hints[crate] = body

    body, body_action = role(NAME, ".rtb", "RattleBodies")
    export = rid(NAME, ".rtg", "RattleBodies")
    graph.family(body, body_action, [(graph.path(export), False)])
    own_sources = {graph.source(body_action, path) for path in APP_SOURCES}
    argv = graph_argv(body_action)
    words, flags, positional = split_words(argv, [compiler_path, "bodies"],
        {"--crate-name", "--threads", "--output", "--interface", "--codegen-interface", "--export-output"}, set())
    exact_values(words, {"--crate-name": [NAME], "--threads": ["1"], "--output": [graph.path(body)],
                         "--interface": [graph.path(i) for i in interfaces],
                         "--codegen-interface": [graph.path(i) for i in codegen_interfaces],
                         "--export-output": [graph.path(export)]})
    # _compile reads all direct dependency layouts for bodies; this is
    # distinct from proof _for_constants (the application's const_eval
    # is false, so its theorem below must not take these layout flags).
    require(not flags and positional == ["src/main.rt"] and graph.inputs(body_action) ==
            own_sources | set(interfaces) | set(codegen_interfaces) | {compiler},
            "wrong exact application bodies/source graph")
    action_environment(body_action, MALLOC_ENV)

    theorem, theorem_action = role(NAME, ".theorem", "RattleTheorem")
    graph.family(theorem, theorem_action, [(graph.path(theorem) + ".cache", True)])
    body_hints[NAME] = body
    for step, number, action, stage in (
            ("theorem", theorem, theorem_action, "logic"),
            ("verdict", *role(NAME, ".verdict", "RattleVerdict"), "linux_logic")):
        info = logic[stage]
        if step == "verdict":
            verdict, verdict_action = number, action
            graph.family(number, action, [(graph.path(number) + ".cache", True)])
        argv = graph_argv(action)
        base_words = {"--crate-name": [NAME], "--output": [graph.path(number)], "--threads": ["12"],
                      "--logic-hashes": [graph.path(info["hash"])], "--logic": info["roots"],
                      "--checked-logic": [graph.path(info["checked"])]}
        expected_inputs = info["sources"] | {compiler, info["hash"], info["checked"]}
        if step == "theorem":
            base_words.update({"--interface": [graph.path(i) for i in interfaces],
                               "--contracts": [graph.path(i) for i in contracts],
                               "--untracked": ["src/main.rt"]})
            words, flags, positional = split_words(argv, [compiler_path, step], set(base_words), set())
            exact_values(words, base_words, {"--contracts"})
            require(not flags and not positional and argv[-2:] == ["--untracked", "src/main.rt"]
                    and {graph.source(action, path) for path in APP_SOURCES} == own_sources,
                    "wrong exact application theorem source/root selector")
            expected_inputs |= own_sources | set(interfaces) | set(contracts) | set(passed)
        else:
            base_words["--bodies"] = [graph.path(i) for i in body_hints.values()]
            words, flags, positional = split_words(argv, [compiler_path, step], set(base_words), {"--no-fallback"})
            exact_values(words, base_words, {"--bodies"})
            proof_paths = {graph.path(i): crate for crate, i in dep_proofs.items()}
            require(flags == {"--no-fallback"} and len(positional) == len(dep_proofs) + 1
                    and positional[-1] == graph.path(theorem)
                    and set(positional[:-1]) == set(proof_paths), "wrong exact final application theorem selector")
            order = {proof_paths[path]: index for index, path in enumerate(positional[:-1])}
            for crate, deps in (STD_DIRECT | {"fang": ("core", "std")}).items():
                require(all(order[dep] < order[crate] for dep in deps), "wrong selected dependency theorem order")
            expected_inputs |= set(body_hints.values()) | set(dep_proofs.values()) | {theorem}
        require(graph.inputs(action) == expected_inputs, "wrong complete application proof input closure")
        action_environment(action, MALLOC_ENV)

    publication, publish_action = role(NAME, "", "RattlePublish")
    graph.family(publication, publish_action)
    require(graph_argv(publish_action) == ["/bin/bash", "-c", 'cp "$1" "$2"', "",
                                         graph.path(verdict), graph.path(publication)]
            and graph.inputs(publish_action) == {verdict}, "wrong exact verdict publication graph")
    action_environment(publish_action, {})
    require(len({compiler, body, export, theorem, verdict, publication}) == 6)
    return {"graph": graph, "prefix": str(prefix), "roles": {"compiler": compiler, "bodies": body,
             "theorem": theorem, "verdict": verdict, "publication": publication},
            "source_names": source_names | {script}, "compiler_source": build_source, "setup": setup,
            "export": export, "logic_records": logic_records,
            "application_sources": sorted(own_sources),
            "body_codegen_ids": dict(zip(direct, codegen_interfaces))}


def git_blob_bytes(value):
    return hashlib.sha1(("blob " + str(len(value)) + "\0").encode() + value).hexdigest()


def tracked_directories(files):
    return {"/".join(name.split("/")[:i]) for name in files
            for i in range(1,len(name.split("/")))}


def resolved_source(root, files, directories, logical, allow_links):
    # Verify the committed logical name, each link's actual relative Git
    # blob, and the final independently pinned ordinary leaf. Directory
    # aliases (e.g. rattle/antt/lib) may only traverse the same full
    # upstream checkout. Never normalize ".." across a symlink.
    root = Path(root).resolve(strict=True)
    require(isinstance(logical,str) and logical and re.fullmatch(r"[A-Za-z0-9._+/-]+",logical)
            and all(part not in ("",".","..") for part in logical.split("/")),
            "invalid pinned source logical path")
    pending, canonical, links, seen = logical.split("/"), [], [], set()
    while pending:
        part = pending.pop(0)
        if part == "..":
            require(bool(canonical), "pinned source link escapes repository")
            canonical.pop()
            continue
        if part == ".":
            continue
        relative = "/".join(canonical+[part])
        actual = root/relative
        entry = files.get(relative)
        if entry is None and relative in directories:
            require(bool(pending) and not actual.is_symlink() and actual.is_dir(),
                    "detached pinned ordinary parent")
            canonical.append(part)
            continue
        require(entry is not None, "unbound pinned source leaf or link")
        mode, sha, kind = entry
        require(kind=="blob" and mode in ("100644","100755","120000"),
                "unexpected pinned source mode")
        if mode=="120000":
            require(allow_links and actual.is_symlink() and relative not in seen and len(seen)<64,
                    "unapproved or cyclic pinned source link")
            seen.add(relative)
            target=os.readlink(actual)
            require(target and not target.startswith("/") and "\\" not in target
                    and re.fullmatch(r"[A-Za-z0-9._+/-]+",target)
                    and git_blob_bytes(target.encode("utf-8"))==sha,
                    "unsafe or different pinned source link bytes")
            parts=target.split("/")
            require(all(parts), "invalid pinned source link components")
            links.append({"path":relative,"mode":mode,"blob":sha,"target":target})
            pending=parts+pending
            continue
        require(not pending and actual.is_file() and not actual.is_symlink()
                and under(actual,root) and blob_sha(actual)==sha
                and bool(actual.stat().st_mode & 0o111)==(mode=="100755"),
                "wrong pinned final ordinary source bytes/mode")
        # Must reach the exact final leaf, not another same-content file.
        require((root/logical).resolve(strict=True)==actual and (root/logical).samefile(actual),
                "detached exact resolved source identity")
        return {"logical":logical,"links":links,
                "resolved":{"path":relative,"mode":mode,"blob":sha},"sha256":digest_path(actual)}
    raise AssertionError("pinned source link resolved to directory")



def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], timeout=30, stderr=subprocess.PIPE)


class SourceIdentity:
    """Verify the exact selected Rattle logic inputs, including tracked link chains."""
    def __init__(self, cwd, execroot, output_base, rattle, fang):
        self.cwd, self.execroot, self.output_base = cwd, execroot, output_base
        self.rattle, self.fang = rattle, fang
        self.root = Path(git(rattle, "rev-parse", "--show-toplevel").decode().strip()).resolve(strict=True)
        require(rattle == self.root / "rattle"
                and git(self.root, "rev-parse", "HEAD").strip().decode() == RATTLE_COMMIT
                and git(self.root, "rev-parse", "HEAD^{tree}").strip().decode() == RATTLE_TREE
                and not git(self.root, "status", "--porcelain", "--untracked-files=no"),
                "wrong exact independently checked upstream root")
        raw = git(self.root, "ls-tree", "-r", "-z", RATTLE_COMMIT)
        self.files = {}
        for entry in raw.split(b"\0"):
            if not entry:
                continue
            description, path = entry.split(b"\t", 1)
            mode, kind, blob = description.decode("ascii").split(" ")
            name = path.decode("utf-8", "strict")
            require(name not in self.files)
            self.files[name] = (mode, blob, kind)
        self.dirs = tracked_directories(self.files)
        self.cache = {}
        for alias, expected in (("rattle+", rattle), ("fang+", fang)):
            actual = execroot / "external" / alias
            require(actual.resolve(strict=True) == expected
                    and (output_base / "external" / alias).resolve(strict=True) == expected,
                    "detached exact configured local module root")
        self.table_name = "rattle++call_table+call_table"
        self.table = (output_base / "external" / self.table_name).resolve(strict=True)
        require(self.table.is_dir() and under(self.table, output_base / "external")
                and (execroot / "external" / self.table_name).resolve(strict=True) == self.table,
                "wrong exact generated call-table root")

    def verify(self, path):
        if path in self.cache:
            return self.cache[path]
        actual = self.execroot / path
        if path.startswith("external/rattle+/"):
            rel = path.removeprefix("external/rattle+/")
            pinned = resolved_source(self.root, self.files, self.dirs, "rattle/" + rel, True)
            require(actual.is_file() and actual.samefile(self.root / pinned["resolved"]["path"]),
                    "detached actual pinned logic path")
            receipt = {"path": path, "sha256": pinned["sha256"],
                       "resolved_blob": pinned["resolved"]["blob"],
                       "link_chain": pinned["links"]}
        else:
            prefix = "external/" + self.table_name + "/src/"
            require(path.startswith(prefix), "unexpected logical source alias")
            relative = path.removeprefix(prefix)
            require(relative in GENERATED_CALL_TABLE, "unexpected generated logical source")
            leaf = self.table / "src" / relative
            ordinary = [self.table / "src"]
            for part in PurePosixPath(relative).parts[:-1]:
                ordinary.append(ordinary[-1] / part)
            require(all(parent.is_dir() and not parent.is_symlink() for parent in ordinary)
                    and leaf.is_file() and not leaf.is_symlink() and actual.samefile(leaf),
                    "detached generated logical source root")
            raw = read_limited(leaf)
            size, digest, blob = GENERATED_CALL_TABLE[relative]
            require(len(raw) == size and sha(raw) == digest and git_blob_bytes(raw) == blob,
                    "wrong exact generated logical source bytes")
            receipt = {"path": path, "sha256": digest, "resolved_blob": blob, "link_chain": []}
        self.cache[path] = receipt
        return receipt

    def logic_receipt(self, names):
        rows = [self.verify(name) for name in sorted(names)]
        prefix = "external/" + self.table_name + "/src/"
        require({name.removeprefix(prefix) for name in names if name.startswith(prefix)} ==
                set(GENERATED_CALL_TABLE), "incomplete generated logical source inventory")
        return {"source_count": len(rows) - 1, "generated_source_count": len(GENERATED_CALL_TABLE),
                "checked_source_identity_sha256": sha(compact(rows))}


def file_identity(path, nonempty=True):
    require(path.is_file() and not path.is_symlink() and path.stat().st_size <= 512 * 1024 * 1024,
            "missing exact materialized ordinary file")
    size = path.stat().st_size
    require(not nonempty or size > 0, "empty selected materialized file")
    return {"bytes": size, "sha256": digest_path(path)}


def bind_digest(rows, path, expected):
    require(type(rows) is list)
    matches = [row for row in rows if row.get("path") == path]
    require(len(matches) == 1 and not matches[0].get("symlinkTargetPath", ""),
            "missing exact ordinary execution byte identity")
    digest = matches[0].get("digest")
    require(type(digest) is dict and digest.get("hashFunctionName") == "SHA-256",
            "wrong exact execution digest algorithm")
    size = digest.get("sizeBytes")
    require(type(size) is int or type(size) is str and re.fullmatch(r"0|[1-9][0-9]*", size),
            "invalid selected execution byte size")
    require(digest.get("hash") == expected["sha256"] and int(size) == expected["bytes"],
            "detached selected execution bytes")
    return expected


def output_file(cwd, execroot, prefix, path, alias=True):
    configured = execroot / prefix
    require(configured.is_dir() and not configured.is_symlink()
            and configured.resolve(strict=True) == configured
            and (cwd / "bazel-out").resolve(strict=True) == (execroot / "bazel-out").resolve(strict=True)
            and (cwd / "bazel-bin").resolve(strict=True) == configured,
            "wrong actual configured output directory")
    actual = execroot / path
    require(under(actual, configured) and actual.resolve(strict=True) == actual
            and actual.is_file() and not actual.is_symlink() and (cwd / path).samefile(actual),
            "detached exact configured output bytes")
    if alias:
        other = cwd / "bazel-bin" / PurePosixPath(path).name
        require(actual.parent == configured and other.is_file() and not other.is_symlink()
                and other.samefile(actual), "detached exact user-visible output alias")
    return actual


def duration(value):
    require(type(value) is str)
    match = re.fullmatch(r"(0|[1-9][0-9]*)(?:\.([0-9]{1,9}))?s", value)
    require(match is not None, "invalid exact subprocess wall duration")
    return int(match.group(1)) * 1_000_000_000 + int((match.group(2) or "").ljust(9, "0"))


def expanded_file_roster(graph, identifiers, rows):
    # The logger recursively flattens tree artifacts. Every ordinary
    # declared input/output must appear once; only descendants of exact
    # declared tree IDs can supplement them. An empty tree has no leaf row.
    require(type(rows) is list and all(type(row) is dict and type(row.get("path")) is str
                                     for row in rows), "malformed expanded spawn file collection")
    ordinary = {graph.path(i) for i in identifiers if not graph.tree(i)}
    trees = {graph.path(i) for i in identifiers if graph.tree(i)}
    paths = [row["path"] for row in rows]
    require(len(paths) == len(set(paths)) and ordinary <= set(paths),
            "missing or competing exact ordinary spawn path")
    for path in paths:
        require(path and all(part not in ("", ".", "..") for part in path.split("/"))
                and "\\" not in path, "invalid expanded execution path")
        require(path in ordinary or any(path.startswith(tree + "/") for tree in trees),
                "unexpected exact expanded spawn path")


def check_spawn(graph, role, number, record, required_inputs, required_outputs):
    action = graph.producer(number)
    require(record.get("targetLabel", "").lstrip("@") == graph.owner(action).lstrip("@")
            and record.get("mnemonic") == action["mnemonic"], "detached actual spawn role")
    argv = graph_argv(action)
    require(record.get("commandArgs") == argv, "actual spawned compiler command differs from exact graph")
    expected = GENRULE_ENV if role == "compiler" else {} if role == "publication" else MALLOC_ENV
    action_environment(action, expected)
    environment(record.get("environmentVariables", []), "name", expected)
    output_ids = graph.output_ids(action)
    listed = record.get("listedOutputs", [])
    require(type(listed) is list and len(listed) == len(set(listed))
            and set(listed) == {graph.path(i) for i in output_ids}
            and record.get("runner") in ("processwrapper-sandbox", "linux-sandbox", "local", "worker")
            and record.get("cacheHit", False) is False and record.get("status", "") == ""
            and type(record.get("exitCode", 0)) is int and record.get("exitCode", 0) == 0,
            "missing uncached successful exact selected spawn")
    inputs, outputs = record.get("inputs", []), record.get("actualOutputs", [])
    expanded_file_roster(graph, graph.inputs(action), inputs)
    expanded_file_roster(graph, output_ids, outputs)
    metrics = record.get("metrics", {})
    elapsed = duration(metrics["executionWallTime"]) if "executionWallTime" in metrics else None
    if role in ("theorem", "verdict"):
        require(elapsed is not None and elapsed > 0, "no measured actual proof spawn duration")
    in_receipts = {name: {"artifact_id": graph.declared(action, path), **bind_digest(inputs, path, identity)}
                   for name, (path, identity) in required_inputs.items()}
    out_receipts = {}
    for name, (path, identity) in required_outputs.items():
        ids = graph.path_ids.get(path, set())
        require(len(ids) == 1 and ids <= output_ids, "detached exact execution output ID")
        out_id = next(iter(ids))
        require(graph.producer(out_id) is action and not graph.tree(out_id),
                "wrong actual ordinary output producer")
        out_receipts[name] = {"artifact_id": out_id, **bind_digest(outputs, path, identity)}
    return {"role": role, "artifact_id": number, "mnemonic": action["mnemonic"],
            "runner": record["runner"], "execution_wall_ns": elapsed,
            "command_sha256": sha(compact(argv)), "input_id_sha256": sha(compact(sorted(graph.inputs(action)))),
            "output_ids": sorted(output_ids), "validated_input_bytes": in_receipts,
            "validated_output_bytes": out_receipts}


def controls_graph(value, result):
    original = result["graph"]
    roles = result["roles"]
    # Mutate exact captured graph owners/IDs/argv without executing any
    # modified compiler action or altering any build output.
    def action_index(role):
        return next(i for i, action in enumerate(original.actions) if action is original.producer(roles[role]))

    def control(label, edit):
        changed = copy.deepcopy(value)
        edit(changed)
        try:
            validate_graph(changed)
        except AssertionError:
            return label
        raise AssertionError("corrupt actual graph control accepted: " + label)

    def args(role, edit):
        return lambda graph: edit(graph["actions"][action_index(role)]["arguments"])

    def after(words, flag, value):
        words[words.index(flag) + 1] = value

    def replace_inputs(data, role, ids):
        action = data["actions"][action_index(role)]
        new_id = max(int(row["id"]) for row in data["depSetOfFiles"]) + 1
        data["depSetOfFiles"].append({"id": new_id, "directArtifactIds": sorted(ids),
                                      "transitiveDepSetIds": []})
        action["inputDepSetIds"] = [new_id]

    body_action = original.producer(roles["bodies"])
    theorem_action = original.producer(roles["theorem"])
    generated = original.declared(theorem_action, "src/generated.rt")
    theorem_cache = next(i for i in original.output_ids(theorem_action) if i != roles["theorem"])
    verdict_action = original.producer(roles["verdict"])
    theorem_path = original.path(roles["theorem"])
    body_path = original.path(roles["bodies"])
    layouts = list(result["body_codegen_ids"].values())
    codegen_paths = [original.path(i) for i in layouts]

    def competing(data):
        data["actions"].append(copy.deepcopy(data["actions"][action_index("theorem")]))

    def detached_source(data):
        fake = copy.deepcopy(data["actions"][action_index("bodies")])
        fake["outputIds"] = [generated]
        data["actions"].append(fake)

    def duplicate_source_id(data):
        next_id = max(int(row["id"]) for row in data["artifacts"]) + 1
        artifact = copy.deepcopy(next(row for row in data["artifacts"] if int(row["id"]) == generated))
        artifact["id"] = next_id
        data["artifacts"].append(artifact)
        replace_inputs(data, "theorem", original.inputs(theorem_action) - {generated} | {next_id})

    def tree_kind(data):
        row = next(row for row in data["artifacts"] if int(row["id"]) == theorem_cache)
        row["isTreeArtifact"] = False

    def extra_env(data):
        data["actions"][action_index("verdict")].setdefault("environmentVariables", []).append(
            {"key": "UNEXPECTED_TEST_ENV", "value": "synthetic"})

    def duplicate_params(data):
        data["actions"][action_index("theorem")]["paramFiles"] = [
            {"execPath": "unused.params", "arguments": ["synthetic"]}]

    def detach_logic_hash(data):
        action = next(row for row in data["actions"] if int(result["logic_records"]["linux_logic"]["output_id"])
                      in {int(i) for i in row.get("outputIds", [])})
        words = action["arguments"]
        words[2] = words[2].replace("cat ", "echo ", 1)

    def detach_logic_source(data):
        action = next(row for row in data["actions"] if int(result["logic_records"]["logic"]["output_id"])
                      in {int(i) for i in row.get("outputIds", [])})
        producer = original.producer(result["logic_records"]["logic"]["output_id"])
        ids = original.inputs(producer)
        selected = next(i for i in ids if original.path(i).endswith(".antt"))
        new_id = max(int(row["id"]) for row in data["depSetOfFiles"]) + 1
        data["depSetOfFiles"].append({"id": new_id, "directArtifactIds": sorted(ids - {selected})})
        action["inputDepSetIds"] = [new_id]

    def detach_checked_logic(data):
        action = next(row for row in data["actions"] if result["logic_records"]["checked_linux_logic"]["output_id"]
                      in {int(i) for i in row.get("outputIds", [])})
        action["arguments"][2] = "set -e\ntrue"

    def wrong_pub_input(data):
        replace_inputs(data, "publication", {roles["theorem"]})

    def correlated_codegen(data):
        words = data["actions"][action_index("bodies")]["arguments"]
        position = words.index(codegen_paths[0])
        require(words[position - 1] == "--codegen-interface")
        del words[position - 1:position + 1]
        replace_inputs(data, "bodies", original.inputs(body_action) - {layouts[0]})

    def reordered_codegen(words):
        first, second = (words.index(path) for path in codegen_paths[:2])
        words[first], words[second] = words[second], words[first]

    def codegen_kind(data):
        row = next(row for row in data["artifacts"] if int(row["id"]) == layouts[0])
        row["isTreeArtifact"] = True

    edits = [
        ("competing-theorem", competing), ("generated-source-producer", detached_source),
        ("generated-source-id", duplicate_source_id),
        ("missing-generated-source", lambda d: replace_inputs(d, "theorem", original.inputs(theorem_action) - {generated})),
        ("missing-body-source", lambda d: replace_inputs(d, "bodies", original.inputs(body_action) - {generated})),
        ("missing-body-codegen-input", lambda d: replace_inputs(d, "bodies", original.inputs(body_action) - {layouts[0]})),
        ("correlated-body-codegen-detach", correlated_codegen),
        ("reordered-body-codegen", args("bodies", reordered_codegen)),
        ("duplicate-body-codegen", args("bodies", lambda w: w.__setitem__(slice(-1, -1),
                                                ["--codegen-interface", codegen_paths[0]]))),
        ("wrong-codegen-artifact-kind", codegen_kind),
        ("unexpected-theorem-codegen", args("theorem", lambda w: w.__setitem__(slice(-2, -2),
                                                ["--codegen-interface", codegen_paths[0]]))),
        ("wrong-cache-kind", tree_kind),
        ("duplicate-theorem-cache", lambda d: d["actions"][action_index("theorem")]["outputIds"].append(theorem_cache)),
        ("extra-theorem-output", lambda d: d["actions"][action_index("theorem")]["outputIds"].append(roles["bodies"])),
        ("missing-theorem-cache", lambda d: d["actions"][action_index("theorem")].update({"outputIds": [roles["theorem"]]})),
        ("wrong-main-selector", args("theorem", lambda w: after(w, "--untracked", "src/generated.rt"))),
        ("wrong-theorem-compiler", args("theorem", lambda w: w.__setitem__(0, "other-compiler"))),
        ("wrong-final-theorem", args("verdict", lambda w: w.__setitem__(-1, body_path))),
        ("duplicate-final-theorem", args("verdict", lambda w: w.append(theorem_path))),
        ("side-theorem-selector", args("verdict", lambda w: w.insert(len(w) - 1, theorem_path + ".cache"))),
        ("missing-theorem-input", lambda d: replace_inputs(d, "verdict", original.inputs(verdict_action) - {roles["theorem"]})),
        ("missing-body-input", lambda d: replace_inputs(d, "verdict", original.inputs(verdict_action) - {roles["bodies"]})),
        ("wrong-own-body-selector", args("verdict", lambda w: w.__setitem__(w.index(body_path), theorem_path))),
        ("missing-no-fallback", args("verdict", lambda w: w.remove("--no-fallback"))),
        ("duplicate-no-fallback", args("verdict", lambda w: w.insert(2, "--no-fallback"))),
        ("unexpected-environment", extra_env), ("unused-params", duplicate_params),
        ("detached-hash-predecessor", detach_logic_hash), ("omitted-logic-source", detach_logic_source),
        ("wrong-checked-logic-launch", detach_checked_logic), ("wrong-publication-input", wrong_pub_input),
        ("wrong-publication-selector", args("publication", lambda w: w.__setitem__(-2, theorem_path))),
    ]
    for bad in ("--fallback", "--fallback=true", "--no-fallback=false", "--unproved=true",
                "--unproved-module=assets", "--sliced", "--axiom=assets",
                "--if-io-tests", "--baseline"):
        edits.append(("flag-" + bad, args("verdict", lambda w, flag=bad: w.insert(2, flag))))
    # Explicitly retain the same positive configured graph under table order
    # reversal, rather than tying records to incidental table positions.
    equivalent = copy.deepcopy(value)
    for key in ("actions", "artifacts", "pathFragments", "targets", "depSetOfFiles"):
        equivalent[key].reverse()
    same = validate_graph(equivalent)
    require(same["roles"] == roles and same["logic_records"] == result["logic_records"]
            and same["source_names"] == result["source_names"]
            and same["body_codegen_ids"] == result["body_codegen_ids"], "equivalent graph changed exact roles")
    names = [control(label, edit) for label, edit in edits]
    require(len(names) == len(set(names)) == 41)
    return {"checked_refusals": len(names), "equivalent_reordered_graph": True}


def controls_spawn(graph, records, bindings):
    def control(role, edit):
        changed = copy.deepcopy(records[role])
        edit(changed)
        number, selected_inputs, selected_outputs = bindings[role]
        try:
            check_spawn(graph, role, number, changed, selected_inputs, selected_outputs)
        except AssertionError:
            return
        raise AssertionError("corrupt actual selected spawn control accepted")

    def bad_digest(role, direction, selected):
        number, inputs, outputs = bindings[role]
        path, _ = (inputs if direction == "inputs" else outputs)[selected]
        def edit(record):
            entry = next(row for row in record[direction] if row["path"] == path)
            entry["digest"]["hash"] = "0" * 64
        return edit

    def wrong_environment(record):
        record.setdefault("environmentVariables", []).append({"name": "UNEXPECTED_TEST_ENV", "value": "synthetic"})

    edits = [
        ("compiler", bad_digest("compiler", "inputs", "pinned_source")),
        ("compiler", bad_digest("compiler", "actualOutputs", "compiler")),
        ("bodies", bad_digest("bodies", "inputs", "generated")),
        ("bodies", bad_digest("bodies", "inputs", "core_codegen_layout")),
        ("bodies", lambda r: r["inputs"].remove(next(row for row in r["inputs"]
             if row["path"] == bindings["bodies"][1]["fang_codegen_layout"][0]))),
        ("bodies", lambda r: r["commandArgs"].__setitem__(
             r["commandArgs"].index("--codegen-interface") + 1, "wrong-codegen-layout")),
        ("bodies", bad_digest("bodies", "actualOutputs", "bodies")),
        ("theorem", bad_digest("theorem", "inputs", "main")),
        ("theorem", bad_digest("theorem", "inputs", "generated")),
        ("theorem", bad_digest("theorem", "inputs", "compiler")),
        ("theorem", bad_digest("theorem", "actualOutputs", "theorem")),
        ("verdict", bad_digest("verdict", "inputs", "theorem")),
        ("verdict", bad_digest("verdict", "inputs", "bodies")),
        ("verdict", bad_digest("verdict", "inputs", "compiler")),
        ("verdict", bad_digest("verdict", "actualOutputs", "verdict")),
        ("publication", bad_digest("publication", "inputs", "verdict")),
        ("publication", bad_digest("publication", "actualOutputs", "publication")),
        ("theorem", lambda r: r["commandArgs"].insert(2, "--unproved=true")),
        ("verdict", lambda r: r["commandArgs"].__setitem__(-1, "wrong-theorem")),
        ("verdict", wrong_environment),
        ("compiler", wrong_environment),
        ("theorem", lambda r: r.update({"runner": "disk cache hit"})),
        ("verdict", lambda r: r.update({"cacheHit": True})),
        ("publication", lambda r: r.update({"exitCode": 1})),
        ("publication", lambda r: r.update({"status": "NON_ZERO_EXIT"})),
        ("verdict", lambda r: r.update({"targetLabel": "//:other"})),
        ("theorem", lambda r: r["listedOutputs"].append("detached-output")),
        ("theorem", lambda r: r["inputs"].append(copy.deepcopy(r["inputs"][0]))),
        ("publication", lambda r: r["actualOutputs"].append({"path": "unlisted-file"})),
    ]
    for role, edit in edits:
        control(role, edit)
    # List ordering can differ while exact bytes and selected identity do
    # not. Actual argv order is intentionally never reordered.
    for role, record in records.items():
        equivalent = copy.deepcopy(record)
        for key in ("inputs", "actualOutputs", "listedOutputs", "environmentVariables"):
            equivalent[key] = list(reversed(equivalent.get(key, [])))
        number, selected_inputs, selected_outputs = bindings[role]
        require(check_spawn(graph, role, number, equivalent, selected_inputs, selected_outputs) ==
                check_spawn(graph, role, number, record, selected_inputs, selected_outputs),
                "equivalent actual spawn changed selected byte identity")
    require(len(edits) == 29)
    return {"checked_refusals": len(edits), "equivalent_reordered_spawn_files": True}


def observe(cwd, execroot, output_base, rattle, fang, graph_file, exec_file, compiler_file, controls=False):
    graph_raw = read_limited(graph_file)
    value = json_value(graph_raw)
    result = validate_graph(value)
    graph, roles, prefix = result["graph"], result["roles"], result["prefix"]
    pin = SourceIdentity(cwd, execroot, output_base, rattle, fang)
    logic_bytes = pin.logic_receipt(result["source_names"])
    selected = execution_records(exec_file, graph, {name: number for name, number in roles.items() if name != "compiler"})
    compiler_records = execution_records(compiler_file, graph, {"compiler": roles["compiler"]})
    records = selected[0] | compiler_records[0]
    paths = {name: graph.path(number) for name, number in roles.items()}
    materialized = {name: output_file(cwd, execroot, prefix, path, alias=name != "compiler")
                    for name, path in paths.items()}
    identities = {name: file_identity(path) for name, path in materialized.items()}
    export_path = graph.path(result["export"])
    export_identity = file_identity(output_file(cwd, execroot, prefix, export_path), nonempty=False)
    codegen_identities = {}
    for crate, number in result["body_codegen_ids"].items():
        path = graph.path(number)
        codegen_identities[crate + "_codegen_layout"] = (
            path, file_identity(output_file(cwd, execroot, prefix, path, alias=False), nonempty=False))
    actual_source, actual_setup = execroot / result["compiler_source"], execroot / result["setup"]
    require(actual_source.resolve(strict=True) == rattle / "build/rattle"
            and actual_source.samefile(rattle / "build/rattle")
            and actual_setup.is_file() and under(actual_setup, output_base / "external/bazel_tools")
            and actual_setup.samefile(output_base / result["setup"]),
            "wrong actual pinned compiler or Bazel setup source")
    compiler_source = file_identity(actual_source)
    require(compiler_source == identities["compiler"] and compiler_source["sha256"] == COMPILER_SHA256,
            "detached exact materialized pinned compiler bytes")
    setup = file_identity(actual_setup)
    source_identity = {}
    for name, source in zip(("main", "generated"), APP_SOURCES):
        actual = cwd / source
        require((execroot / source).samefile(actual) and actual.resolve(strict=True) == actual,
                "detached actual original application source")
        source_identity[name] = (source, file_identity(actual))

    a, b = materialized["verdict"], materialized["publication"]
    require(not a.samefile(b) and bool(a.stat().st_mode & 0o111) and bool(b.stat().st_mode & 0o111),
            "detached materialized native copy")
    for ledger in (cwd / "bazel-bin" / (NAME + ".verdict.axioms"), a.parent / (NAME + ".verdict.axioms")):
        require(not ledger.is_symlink() and (not ledger.exists() or
                ledger.is_file() and ledger.stat().st_size == 0), "nonempty app axiom ledger")
    native = read_limited(b)
    require(len(native) >= 64 and native == read_limited(a) and native[:6] == b"\x7fELF\x02\x01"
            and native[18:20] == b"\x3e\x00" and identities["verdict"] == identities["publication"],
            "different actual native executable bytes")

    def artifact(name):
        return paths[name], identities[name]

    bindings = {
        "compiler": (roles["compiler"], {"pinned_source": (result["compiler_source"], compiler_source),
                                          "bazel_setup": (result["setup"], setup)}, {"compiler": artifact("compiler")}),
        "bodies": (roles["bodies"], source_identity | codegen_identities | {"compiler": artifact("compiler")},
                   {"bodies": artifact("bodies"), "export": (export_path, export_identity)}),
        "theorem": (roles["theorem"], source_identity | {"compiler": artifact("compiler")},
                    {"theorem": artifact("theorem")}),
        "verdict": (roles["verdict"], {name: artifact(name) for name in ("compiler", "bodies", "theorem")},
                    {"verdict": artifact("verdict")}),
        "publication": (roles["publication"], {"verdict": artifact("verdict")}, {"publication": artifact("publication")}),
    }
    receipts = {name: check_spawn(graph, name, binding[0], records[name], binding[1], binding[2])
                for name, binding in bindings.items()}
    # Both producer and consumer receipts refer to the same exact graph
    # artifact ID and identical independently materialized bytes.
    for previous, following, artifact_name in (("compiler", "bodies", "compiler"),
            ("compiler", "theorem", "compiler"), ("compiler", "verdict", "compiler"),
            ("bodies", "verdict", "bodies"), ("theorem", "verdict", "theorem"),
            ("verdict", "publication", "verdict")):
        require(receipts[previous]["validated_output_bytes"][artifact_name] ==
                receipts[following]["validated_input_bytes"][artifact_name],
                "detached selected measured producer/consumer byte lineage")
    for name in ("main", "generated"):
        require(receipts["bodies"]["validated_input_bytes"][name] ==
                receipts["theorem"]["validated_input_bytes"][name],
                "detached selected original source byte lineage")
    tested = {"graph": controls_graph(value, result), "spawn": controls_spawn(graph, records, bindings)} if controls else None
    return {"graph_sha256": sha(graph_raw), "execution_log_sha256": selected[1],
            "compiler_execution_log_sha256": compiler_records[1],
            "main_sha256": source_identity["main"][1]["sha256"], "generated_sha256": source_identity["generated"][1]["sha256"],
            "native_sha256": sha(native), "native_bytes": len(native),
            "compiler_sha256": COMPILER_SHA256, "no_fallback": True, "zero_axiom_ledger": True,
            "verdict_publication_equal": True, "logic_sources": logic_bytes,
            "logic_producers": result["logic_records"], "body_codegen_layout_ids": result["body_codegen_ids"],
            "theorem_execution_wall_ns": receipts["theorem"]["execution_wall_ns"],
            "verdict_execution_wall_ns": receipts["verdict"]["execution_wall_ns"],
            "app_spawns": [receipts[name] for name in ("compiler", "bodies", "theorem", "verdict", "publication")],
            "actual_evidence_controls": tested}


def fixtures():
    # Finite evidence grammar controls only. Never present these as proofs.
    require(duration("0.013s") == 13_000_000 and duration("2.001000001s") == 2_001_000_001)
    require(list(json_stream(b'{\n"mnemonic":"RattleTheorem"\n}{\n"cacheHit":false\n}'))
            == [{"mnemonic": "RattleTheorem"}, {"cacheHit": False}])
    raw = b"actual bytes"
    identity = {"bytes": len(raw), "sha256": sha(raw)}
    item = {"path": "src/generated.rt", "digest": {"hash": sha(raw), "sizeBytes": str(len(raw)),
                                                  "hashFunctionName": "SHA-256"}}
    require(bind_digest([item], "src/generated.rt", identity) == identity)
    words, flags, tail = split_words(["compiler", "verdict", "--bodies", "x", "--no-fallback", "theorem"],
                                      ["compiler", "verdict"], {"--bodies"}, {"--no-fallback"})
    require(words == {"--bodies": ["x"]} and flags == {"--no-fallback"} and tail == ["theorem"])
    environment([{"name": "GLIBC_TUNABLES", "value": MALLOC_ENV["GLIBC_TUNABLES"]}], "name", MALLOC_ENV)
    require(graph_argv({"arguments": ["compiler", "theorem"]}) == ["compiler", "theorem"])
    bad = [
        lambda: duration("NaN"), lambda: duration("-1s"), lambda: duration("1.0000000001s"),
        lambda: list(json_stream(b'{"cacheHit":true,"cacheHit":false}')),
        lambda: list(json_stream(b'{"duration":NaN}')), lambda: list(json_stream(b'{"duration":1e309}')),
        lambda: list(json_stream(b'[]')), lambda: bind_digest([], "src/generated.rt", identity),
        lambda: bind_digest([item, item], "src/generated.rt", identity),
        lambda: bind_digest([item], "src/generated.rt", {"bytes": len(raw), "sha256": sha(b"other bytes")}),
        lambda: bind_digest([{"path": "src/generated.rt", "digest": {"hash": sha(raw),
                            "sizeBytes": float(len(raw)), "hashFunctionName": "SHA-256"}}], "src/generated.rt", identity),
        lambda: bind_digest([{"path": "src/generated.rt", "digest": {"hash": sha(raw),
                            "sizeBytes": len(raw), "hashFunctionName": "SHA-1"}}], "src/generated.rt", identity),
        lambda: split_words(["compiler", "verdict", "--no-fallback=false", "theorem"],
                            ["compiler", "verdict"], set(), {"--no-fallback"}),
        lambda: split_words(["compiler", "verdict", "--no-fallback", "--no-fallback", "theorem"],
                            ["compiler", "verdict"], set(), {"--no-fallback"}),
        lambda: split_words(["compiler", "verdict", "theorem", "--no-fallback"],
                            ["compiler", "verdict"], set(), {"--no-fallback"}),
        lambda: exact_values({"--bodies": ["x", "x"]}, {"--bodies": ["x"]}, {"--bodies"}),
        lambda: environment([{"name": "UNEXPECTED_TEST_ENV", "value": "synthetic"}], "name", {}),
        lambda: environment([{"name": "TEST", "value": "fixed"}, {"name": "TEST", "value": "fixed"}],
                            "name", {"TEST": "fixed"}),
        lambda: graph_argv({"arguments": ["compiler", "@foo.params"]}),
        lambda: graph_argv({"arguments": ["compiler"], "paramFiles": [{"execPath": "foo", "arguments": ["fake"]}]}),
    ]
    # Exercise the actual streaming reader on the exact pinned concatenated
    # format across its chunk boundary, not a second simplified parser.
    class FixtureGraph:
        @staticmethod
        def path(number):
            return "selected" if number == 1 else "other"

    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "execution.json"
        record = {"listedOutputs": ["selected"], "padding": "x" * (1024 * 1024)}
        value = (json.dumps(record, indent=2) + json.dumps({"listedOutputs": ["other"]}, indent=2)).encode()
        path.write_bytes(value)
        parsed, digest = execution_records(path, FixtureGraph(), {"test": 1})
        require(parsed == {"test": record} and digest == sha(value))

        def malformed(raw):
            path.write_bytes(raw)
            execution_records(path, FixtureGraph(), {"test": 1})

        for raw in (b'{"listedOutputs":["other"]}', b'{"listedOutputs":["selected"]}{"listedOutputs":["selected"]}',
                    b'{"listedOutputs":["selected"]}{', b'{"listedOutputs":["selected","other"],"listedOutputs":[]}',
                    b'{"listedOutputs":["selected"]}\xff'):
            try:
                malformed(raw)
            except (AssertionError, UnicodeDecodeError):
                pass
            else:
                raise AssertionError("corrupt actual execution stream accepted")
    refused = 0
    for control in bad:
        try:
            control()
        except AssertionError:
            refused += 1
        else:
            raise AssertionError("corrupt build evidence format accepted")
    require(refused == 20)
    print("Embedded asset build evidence finite format refusals: 20; streaming refusals: 5")


if __name__ == "__main__":
    fixtures()
