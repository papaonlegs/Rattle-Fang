"""Pinned source inventories for the exact Rattle 3237c1496/Bazel 9.3.1 graph.

Ordered logical selectors are condensed from the already reviewed #521
pinned source manifest, never from an observed candidate graph. Standard
source/AnTT names are independently sourced from each immutable upstream
library directory tree at that same commit (all 824 src leaves).
"""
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

LOGIC_PINS = {
    "std": (85, "2368f69a78707151d5bbe216f715e169e40e69dad8c4fd9f06f007aa9c974742"),
    "native": (36, "0c2741d74bd429dad724cf644b1dd8b192822ec9f81b0be4fe5f1e233614f835"),
    "collections": (24, "2d27d82af5d45a77d58461a220a1c740e56c85c3759c6530f1b8a69da1c4e192"),
    "seplogic": (194, "75c4296411557f8ef2ee669ad8f745990837f83d8ec62bf12053d780f2f60614"),
    "RattleIntegers": (5, "4f1050d7d5b44d31e3b9df00d8c634b82064cd541a9917d0b0797d9e08344155"),
    "RattleTrees": (6, "fe8496a66acb0d34d53854bfdec36d9c023735958a4bcabefcfad23625edb57d"),
    "RattleIeee": (7, "ca7a7cf6f0487071a7401cf23027c1bf4a055516757cfc2bd8ac33c75b3a156b"),
    "RattleLanguage": (45, "ff1fbd70270f5d6ab6319dd4699611b430c817453912c9513206c2f4113bada7"),
    "RattleTypeCheck": (10, "df890c1cecd3ca6b194e5a766c3a1e385369d4fdecbdbcc0405c872af7fb5b04"),
    "RattleMemory": (6, "7d3c379d757e8820f1259f1eb251f86878fa327b3681e1b47b3c26992c1ccbab"),
    "RattleDenotation": (14, "efb5ff4079c177798b23b15050d32a7cb79340ca80973794307ac1c84a6f9e94"),
    "RattleMachine": (12, "8d33c691e4b9b97b0e4ee129381468918d2bc59f6d5e392414a27bf3ddedd0d2"),
    "RattleGuarantees": (12, "a73d9c60de8ec97fdc24ce38ebf9c240a5fae1d251bbf9eae27a3d50ee1be545"),
    "RattleLinuxInputs": (2, "2702daa5fbde505dcd613bfe40e8430cedb595eb7458103fd4cf2910868b9a1e"),
    "RattleAssembly": (32, "991b75e54d90b1040120d36eb472e5441335086664bc12d94ea808476246fb0a"),
    "RattleRoutines": (4, "9e625e43275bf5ef781932ecceba6b93bd1d0eb430ffb147c066ab395d12b9e8"),
    "RattleCallTable": (27, "bf9c9ea5432d250fb8765bf0dfc170b6dc659f23b27c91468861c5aee9009a0a"),
    "RattleLinux": (10, "df85e9fcbe323431a49a5d39f0d99411d259f6db66b94e6ce9c6bc2b7bb18268"),
    "RattleAssertions": (8, "07a93a2ab8957ac72839cd5d2e2390d4dac93da03c7420fe8f76905b733a363a"),
    "RattleTriples": (24, "e026319cfd9ca8dd0f6e39726f1fb4474524b12e95c55a75079b88ab1d3196c1"),
    "RattleOwnership": (44, "a97645303334144efa549069cead024a0f7f74eaffb115e943f649aee0691cac"),
    "RattleSpecs": (54, "c763a502326f226480923ff664044a856968bc2ebb85bcdffa76786a8640a752"),
    "RattleLinuxSignatures": (4, "ecec71434a576b981a9d3a95fb99b0b5d86f280a97a41be7a138ade5dd2f0b9d"),
    "RattleDescriptions": (60, "f82079ab0f08af0673c90ad601cbf366943b6900740c3ddca4cfc71f99f8b876"),
    "RattleGenerated": (74, "c2ce72016ec7ae530af56e7b28018086d11f1699dbe2cad58f0362e5a21d065c"),
    "RattleSep": (190, "4299945665959d1313ae91ca7bcb3171e16718a5d0dfaf15974620e6aa61e101"),
    "RattleTypes": (66, "20b0bf7df23441f5b84daa8e5214edabb9cc7246073fb8bdcc5b4d8d905c5896"),
    "RattleContracts": (67, "fcb25029302f5aa6a995cf1f04992ecc3fabdcdd1a57e3f23d8e5b155829a140"),
    "RattleStatements": (95, "a7d431153dd5a54b3b0784538fff8b1a6cad7ecc398cc1f35978110e533a41d6"),
    "RattleCoroutines": (12, "4515b3ad49c4327fb55df433b230ce9399361f71b3fd2d6cac13ca35c9e2ef20"),
    "RattleTyping": (95, "ab906cbfccceccaa6cd9c999a1ff8e762986251cda3d50db41997e0a573cf9b2"),
    "RattleFutures": (10, "803d60b5c6bbc63d52035ad8f83e02c89d196c614e98a0be0600f0d8309342db"),
    "RattleGlue": (29, "988157db141fa250e4b63f23b45c9e32c6800ece3e856482ae05c41445566ccd"),
    "reals": (74, "4cf4f000615a953af38c69f823a2aace114fc134c9d870fc8d5ec8e346d0509f"),
    "RattleFloats": (52, "6b43e4c236f1a0c8537f2baa0beb0a41225d646aaf08c07bbbd2377140594f53"),
    "RattleForeign": (4, "d13f0b4b48e62f8cc5a14a2f4a0c8f008efbcdeb8449606c79ddb9fef15b9281"),
    "RattleSwapping": (18, "ad2081ceecf61e1aa00630b33ad38c1ec4a0c393b1d16173f03b747f5147989d"),
    "text": (11, "4d5352a26c621a1f5ece0e551cc3ad71b9b07871a97762ff1af34fbfe8c42f84"),
    "RattleChecker": (206, "71faa5999f21f63e81ebe79f24879b0638ea2bc59ff431631a6bd698f0d100a0"),
    "RattleLinuxDescriptors": (9, "15fab4ccb2205345ecd8fc71186439559da9b9bd0d7593ab1d243215dd5444af"),
    "RattleReordering": (12, "3a18a86b85d5ffb5a90bc6e20b15029af9ed431667669ba57f10de1d24ae4fe9"),
    "RattleLinuxHost": (10, "728f6680002c0a8bca291cbc3928c1b473299336ec81231b46ad4dbaae0cd2c1"),
}

STD_SOURCE_PINS = {
    "access": (1, "9966390df4c445726b66313de21c1a67cf9b5eb838445a4bffdcbdfe0138824c"),
    "alloc": (40, "5d25e316ab3d3fe918795fc24500c67c86a0bffe1f26d27dd0637d48ddca6180"),
    "core": (401, "e38452fd01e3761b4ce16622af70058a639345fe3e6ed1e55d87504cd0d2fd7d"),
    "global": (1, "9966390df4c445726b66313de21c1a67cf9b5eb838445a4bffdcbdfe0138824c"),
    "heap": (28, "9111784eb41e1d5ff3c92a7c1faed98ec4a6db6aacae5577a150cd31d39306e1"),
    "os": (8, "b5fa6dcd498e700d135de42d5914840e26873a3efbeb36bbba68850b6f81114e"),
    "std": (345, "71f3f3bbe45ff362adff6a99e44a8d134d63032a64e58377f34acd3eb07df5f1"),
}
STD_NAMED = {
    "access": {
        "contracts": (8, "735463e514171b0d97eeeb01281c5a946f7b0dd5dae3651ff1ee93ff5ad54e4e"),
        "theorem": (0, "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"),
    },
    "alloc": {
        "contracts": (37, "78b0349954c7a5381336446cf1cbe3b88b272cec966ad2a791d4eb63f85dbe2b"),
        "theorem": (75, "7ab44aef259e2eacb7ac90a9e6ae7f8db28682e910266c71815952ce7ed28158"),
    },
    "core": {
        "contracts": (335, "e2ecdc89e20c2d6d53bd551f1d175f2dfbeb4fa0422b61b6d9af87d40f7dbb03"),
        "theorem": (641, "fadbeba2ef46cc374e0f24ca901d1a23818a8632c7536238a9c0f52d258a6e03"),
    },
    "global": {
        "contracts": (3, "48d867db917eaafa191e9c1d5f091c3ff61e9cbe2ae7c5255de84f6b8eb3a97a"),
        "theorem": (1, "9de0aae2e93732b0a84e97673b263c69e1f8f878e584f2620bca32f25e3e59b5"),
    },
    "heap": {
        "contracts": (28, "4a115408685940458547e27d20103c83b87e970849f8e2e38e371f683218309d"),
        "theorem": (125, "93b4292e3a16894bd68c14eaf0765923cce8639597229b4bb8ccbb1bdf95a244"),
    },
    "os": {
        "contracts": (32, "d051eb8b973a27bf06f35cc33fc48aad69473a7c18373639f04107ada1feb88b"),
        "theorem": (33, "d906a2749704eb50affae389a0209a6cc224c06d61b68db08b85bd056ecbcaad"),
    },
    "std": {
        "contracts": (137, "d1522412a14997ba07c181a24644e92d2addf46008c53bc6b53524b80da1f6c8"),
        "theorem": (401, "a6466dd69e50c2b639960473ba4c8e546862fde9456d4aab56bd9d7191716515"),
    },
}
STD_DIRECT = {
    "core": (), "access": ("core", "os"), "alloc": ("core", "global"),
    "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
    "std": ("core", "access", "alloc", "global", "heap", "os"),
}
STD_DEPTH = {"core": 2, "access": 0, "alloc": 6, "heap": 4, "os": 1, "std": 9}
STD_UNPROVED = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved", "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
}
STD_CONST_EVAL = frozenset(("alloc", "heap", "std"))
