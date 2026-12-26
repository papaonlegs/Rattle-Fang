"""Hosted-only exact opaque token conditional verdict graph witness.

Adapted from the repository's reviewed Apache-2.0 fang-jose/ci/check_verdict.py.
Only the token package, existing crypto/TLS and two exact program roots are scoped.

The retained record consists of selected producer/input identities, finite
checks and hashes; no raw graph, command, argument file or environment.
"""
import copy
import hashlib
import json
from pathlib import Path
import re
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
TARGETS = {"token_test_harness": "external/{rattle}/bazel/harness/plain.rt",
           "consumer": "main.rt"}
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


# Exact source-path inventories from the immutable Rattle 3237c1496
# source trees (41 rehashed upstream Git directory trees), with the
# 27-source call-table root derived from the exact pinned model.lock
# and call_table.bzl's deterministic Lib.antt generation.
PINNED_LOGIC_SOURCES = {
  "std": [
    "Algebra.antt",
    "Algebra/Int.antt",
    "Algebra/Ring.antt",
    "Binary.antt",
    "Bool.antt",
    "Bool/Negation.antt",
    "Circle.antt",
    "Circle/LoopSpace.antt",
    "Circle/Winding.antt",
    "Equiv.antt",
    "Fin.antt",
    "Former.antt",
    "HLevel.antt",
    "HLevel/Hierarchy.antt",
    "HProp.antt",
    "HubSpoke.antt",
    "Identity.antt",
    "Int.antt",
    "Lib.antt",
    "List.antt",
    "List/Base.antt",
    "List/Basic.antt",
    "List/Defs.antt",
    "List/Defs/Forall2.antt",
    "List/Defs/IsChain.antt",
    "List/Defs/IsChainCore.antt",
    "List/Defs/IsChainMore.antt",
    "List/Defs/Lex.antt",
    "List/Defs/LexD.antt",
    "List/Defs/MemD.antt",
    "List/Defs/Nodup.antt",
    "List/Defs/Pairwise.antt",
    "List/Defs/Perm.antt",
    "List/Defs/PermD.antt",
    "List/Defs/Sublist.antt",
    "List/Defs/SublistD.antt",
    "List/Defs/Subperm.antt",
    "List/Defs/SubpermCore.antt",
    "List/Defs/SubpermMore.antt",
    "List/Lemmas.antt",
    "List/Membership.antt",
    "List/More.antt",
    "List/Permutation.antt",
    "Logic.antt",
    "Logic/Dec.antt",
    "Logic/Iff.antt",
    "Logic/Or.antt",
    "M.antt",
    "M/Indexed.antt",
    "M/Indexed/Chain.antt",
    "M/Indexed/Final.antt",
    "M/Indexed/Lambek.antt",
    "Mu.antt",
    "Nat.antt",
    "Nat/Compare.antt",
    "Nat/Fin.antt",
    "Nat/Identity.antt",
    "Option.antt",
    "Ordering.antt",
    "Path.antt",
    "Quot.antt",
    "Quot/Defs.antt",
    "Quot/Defs/Quotient.antt",
    "Quot/Defs/Setoid.antt",
    "Quot/FinMap.antt",
    "Quot/Int.antt",
    "Quot/Lemmas.antt",
    "SetTrunc.antt",
    "Sip.antt",
    "Sip/Binary.antt",
    "Sorted.antt",
    "Sum.antt",
    "Torus.antt",
    "Univalence.antt",
    "W.antt",
    "WellFounded.antt",
    "WellFounded/Base.antt",
    "WellFounded/Defs.antt",
    "WellFounded/Defs/Acc.antt",
    "WellFounded/Defs/InvImage.antt",
    "WellFounded/Defs/Nat.antt",
    "WellFounded/Defs/Subrelation.antt",
    "WellFounded/Defs/WellFounded.antt",
    "WellFounded/PSigma.antt",
    "WellFounded/Prod.antt"
  ],
  "native": [
    "Bits.antt",
    "Bool.antt",
    "Bridge.antt",
    "Compare.antt",
    "Decide.antt",
    "DivMod.antt",
    "Examples.antt",
    "Fin.antt",
    "Gcd.antt",
    "Int.antt",
    "Int/Bridge.antt",
    "Int/Defs.antt",
    "Int/Div.antt",
    "Int/Examples.antt",
    "Int/Order.antt",
    "Int/Parts.antt",
    "Int/Ring.antt",
    "Int/Universal.antt",
    "Laws.antt",
    "Lib.antt",
    "List.antt",
    "Nat.antt",
    "Numerals.antt",
    "OmegaExamples.antt",
    "Rat.antt",
    "Rat/Dec.antt",
    "Rat/Defs.antt",
    "Rat/Examples.antt",
    "Rat/FieldLaws.antt",
    "Rat/Floor.antt",
    "Rat/Frac.antt",
    "Rat/LowestTerms.antt",
    "Rat/Num.antt",
    "Rat/Order.antt",
    "Rat/Universal.antt",
    "Str.antt"
  ],
  "collections": [
    "AddMonoid.antt",
    "Bool.antt",
    "BooleanAlgebra.antt",
    "BoundedOrder.antt",
    "Category.antt",
    "Disjoint.antt",
    "Embedding.antt",
    "Equiv.antt",
    "Finset.antt",
    "Finsupp.antt",
    "Finsupp/Nat.antt",
    "Fintype.antt",
    "Function.antt",
    "Lattice.antt",
    "Lib.antt",
    "List.antt",
    "Logic.antt",
    "Multiset.antt",
    "Nat.antt",
    "Nat/Find.antt",
    "Part.antt",
    "PartialOrder.antt",
    "Quot.antt",
    "Set.antt"
  ],
  "seplogic": [
    "Bi.antt",
    "Bi/Alloc.antt",
    "Bi/Assign.antt",
    "Bi/Assign/Defs.antt",
    "Bi/Assign/Defs/Assigns.antt",
    "Bi/BUpd.antt",
    "Bi/BUpd/AtPcs.antt",
    "Bi/BUpd/AtUra.antt",
    "Bi/Basic.antt",
    "Bi/Basic/AtOp.antt",
    "Bi/Basic/AtPcs.antt",
    "Bi/Basic/Defs.antt",
    "Bi/Basic/Defs/Entailment.antt",
    "Bi/Basic/Defs/Entails.antt",
    "Bi/BigOp.antt",
    "Bi/Class.antt",
    "Bi/Class/Base.antt",
    "Bi/Class/Bi.antt",
    "Bi/Class/Laws.antt",
    "Bi/Class/OverBase.antt",
    "Bi/ClassNotation.antt",
    "Bi/Classes.antt",
    "Bi/Connectives.antt",
    "Bi/Connectives/AtOp.antt",
    "Bi/Connectives/AtPcs.antt",
    "Bi/Connectives/AtUra.antt",
    "Bi/Derived.antt",
    "Bi/Derived/Defs.antt",
    "Bi/Derived/Defs/BiBase.antt",
    "Bi/DerivedLaws.antt",
    "Bi/DerivedLaws/Defs.antt",
    "Bi/DerivedLaws/Defs/BiEntails.antt",
    "Bi/DerivedLaws/Entails.antt",
    "Bi/DerivedLaws2.antt",
    "Bi/DerivedLaws3.antt",
    "Bi/FUpd.antt",
    "Bi/Instance.antt",
    "Bi/Instance/Defs.antt",
    "Bi/Instance/Defs/SepProp.antt",
    "Bi/Instance/Defs/SepPropCore.antt",
    "Bi/Instance/Defs/SepPropMore.antt",
    "Bi/Instance/Lemmas.antt",
    "Bi/Lift.antt",
    "Bi/Lift/Base.antt",
    "Bi/Lift/Defs.antt",
    "Bi/Lift/Defs/IsFactor.antt",
    "Bi/Lift/Defs/Retract.antt",
    "Bi/Lift/Defs/SepProp.antt",
    "Bi/Lift/Defs/StorableL.antt",
    "Bi/Lift/Lemmas.antt",
    "Bi/Lift/Storable.antt",
    "Bi/Model.antt",
    "Bi/Notation.antt",
    "Bi/OwnFold.antt",
    "Bi/Persistently.antt",
    "Bi/Persistently/AtRa.antt",
    "Bi/Persistently/AtUra.antt",
    "Bi/Region.antt",
    "Bi/SProp.antt",
    "Bi/SProp/SepProp.antt",
    "Bi/Sat.antt",
    "Bi/Smoke.antt",
    "Bi/Wsat.antt",
    "Consistency.antt",
    "Consistency/Smoke.antt",
    "Lib.antt",
    "ProofMode.antt",
    "ProofMode/BigOp.antt",
    "ProofMode/Classes.antt",
    "ProofMode/ClassesMake.antt",
    "ProofMode/Expr.antt",
    "ProofMode/Instances.antt",
    "ProofMode/InstancesFrame.antt",
    "ProofMode/InstancesMake.antt",
    "ProofMode/InstancesOwn.antt",
    "ProofMode/InstancesOwn/IsOp.antt",
    "ProofMode/InstancesUpdates.antt",
    "ProofMode/Invariants.antt",
    "ProofMode/Modalities.antt",
    "ProofMode/Modalities/Defs.antt",
    "ProofMode/Modalities/Defs/ModalityAction.antt",
    "ProofMode/ModalityInstances.antt",
    "ProofMode/Region.antt",
    "ProofMode/Smoke.antt",
    "ProofMode/Tactics.antt",
    "ProofMode/Tactics/Apply.antt",
    "ProofMode/Tactics/Assumption.antt",
    "ProofMode/Tactics/Cases.antt",
    "ProofMode/Tactics/Clear.antt",
    "ProofMode/Tactics/Combine.antt",
    "ProofMode/Tactics/ExFalso.antt",
    "ProofMode/Tactics/Exists.antt",
    "ProofMode/Tactics/Frame.antt",
    "ProofMode/Tactics/Have.antt",
    "ProofMode/Tactics/HaveCore.antt",
    "ProofMode/Tactics/Induction.antt",
    "ProofMode/Tactics/Intro.antt",
    "ProofMode/Tactics/LeftRight.antt",
    "ProofMode/Tactics/Mod.antt",
    "ProofMode/Tactics/ModIntro.antt",
    "ProofMode/Tactics/Pure.antt",
    "ProofMode/Tactics/Revert.antt",
    "ProofMode/Tactics/Specialize.antt",
    "ProofMode/Tactics/Split.antt",
    "Ra.antt",
    "Ra/Auth.antt",
    "Ra/Auth/Defs.antt",
    "Ra/Auth/Defs/excl_at.antt",
    "Ra/Basic.antt",
    "Ra/Category.antt",
    "Ra/Category/Defs.antt",
    "Ra/Category/Defs/RaHom.antt",
    "Ra/Category/Defs/UraHom.antt",
    "Ra/Category/PEmpty.antt",
    "Ra/Category/PUnit.antt",
    "Ra/Category/RaCat.antt",
    "Ra/Category/UraCat.antt",
    "Ra/Cocone.antt",
    "Ra/Cocone/Base.antt",
    "Ra/Cocone/Defs.antt",
    "Ra/Cocone/Defs/CompatibleCocone.antt",
    "Ra/Cocone/Defs/ISum.antt",
    "Ra/Cocone/Defs/ISumCore.antt",
    "Ra/Cocone/Defs/ISumMore.antt",
    "Ra/Constructions.antt",
    "Ra/Constructions/Defs.antt",
    "Ra/Constructions/Defs/Emb.antt",
    "Ra/Constructions/Defs/UEmb.antt",
    "Ra/Constructions/Opt.antt",
    "Ra/Constructions/Prod.antt",
    "Ra/Constructions/Sum.antt",
    "Ra/Equiv.antt",
    "Ra/Equiv/UEmb.antt",
    "Ra/IProd.antt",
    "Ra/IndexedSum.antt",
    "Ra/IndexedSum/Base.antt",
    "Ra/IndexedSum/Defs.antt",
    "Ra/IndexedSum/Defs/ISum.antt",
    "Ra/IndexedSum/Defs/ISumCore.antt",
    "Ra/IndexedSum/Defs/ISumMore.antt",
    "Ra/IndexedSum/ISumOpt.antt",
    "Ra/IndexedSum/Lemmas.antt",
    "Ra/Instances.antt",
    "Ra/Instances/AsViewRa.antt",
    "Ra/Instances/Defs.antt",
    "Ra/Instances/Defs/Ag.antt",
    "Ra/Instances/Excl.antt",
    "Ra/Instances/FinsuppNat.antt",
    "Ra/Instances/NatAdd.antt",
    "Ra/Instances/OneShot.antt",
    "Ra/Pcs.antt",
    "Ra/Pcs/Idem.antt",
    "Ra/Region.antt",
    "Ra/Region/Defs.antt",
    "Ra/Region/Defs/Carrier.antt",
    "Ra/Region/Defs/KeyMap.antt",
    "Ra/Region/Defs/Wb.antt",
    "Ra/Share.antt",
    "Ra/Share/Defs.antt",
    "Ra/Share/Defs/PosShare.antt",
    "Ra/Smoke.antt",
    "Ra/TreeShare.antt",
    "Ra/TreeShare/Base.antt",
    "Ra/TreeShare/Defs.antt",
    "Ra/TreeShare/Defs/BinTree.antt",
    "Ra/TreeShare/Defs/PosShare.antt",
    "Ra/TreeShare/Lemmas.antt",
    "Ra/Ura.antt",
    "Sem.antt",
    "Sem/AdequateSem.antt",
    "Sem/CallStack.antt",
    "Sem/CallStack/Defs.antt",
    "Sem/CallStack/Defs/Cfg.antt",
    "Sem/CallStack/Defs/Stack.antt",
    "Sem/FUpd.antt",
    "Sem/Labels.antt",
    "Sem/Prog.antt",
    "Sem/Prog/Hoare.antt",
    "Sem/ProofMode.antt",
    "Sem/SmokeFUpd.antt",
    "Sem/Wpt.antt",
    "Sem/Wpt/Defs.antt",
    "Sem/Wpt/Defs/OrdCont.antt",
    "Sem/Wpt/Frameable.antt",
    "Smoke.antt",
    "Util.antt",
    "Util/Acc.antt",
    "Util/Acc/Option.antt",
    "Util/List.antt",
    "Util/Minimal.antt",
    "Util/Namespace.antt",
    "Util/Progress.antt",
    "Util/SetAlgebra.antt",
    "Util/Smoke.antt"
  ],
  "RattleIntegers": [
    "Integer.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Integer.antt",
    "Proofs/Modulo.antt"
  ],
  "RattleTrees": [
    "Lib.antt",
    "Node.antt",
    "Proofs.antt",
    "Proofs/Tree.antt",
    "Tree.antt",
    "Tree/Encoding.antt"
  ],
  "RattleIeee": [
    "Arithmetic.antt",
    "Bits.antt",
    "Compare.antt",
    "Convert.antt",
    "Float.antt",
    "Lib.antt",
    "Round.antt"
  ],
  "RattleLanguage": [
    "Bits.antt",
    "Bytes.antt",
    "Floats.antt",
    "Layout.antt",
    "Layout/Rules.antt",
    "Layout/Scalars.antt",
    "Layout/Shapes.antt",
    "Lib.antt",
    "Limits.antt",
    "MemoryOp.antt",
    "Operators.antt",
    "Options.antt",
    "Proofs.antt",
    "Proofs/Bytes.antt",
    "Proofs/Copying.antt",
    "Proofs/Copying/Bytes.antt",
    "Proofs/Copying/Scalars.antt",
    "Proofs/Copying/Shapes.antt",
    "Proofs/Copying/Stores.antt",
    "Proofs/EveryLayout.antt",
    "Proofs/Floats.antt",
    "Proofs/Information.antt",
    "Proofs/Layout.antt",
    "Proofs/Options.antt",
    "Proofs/Sizes.antt",
    "Proofs/Usable.antt",
    "Proofs/Usable/Arrangements.antt",
    "Proofs/Usable/Cases.antt",
    "Proofs/Usable/Checks.antt",
    "Proofs/Usable/Conditions.antt",
    "Proofs/Usable/Fields.antt",
    "Proofs/Usable/Inputs.antt",
    "Proofs/Usable/Layouts.antt",
    "Proofs/Usable/Lists.antt",
    "Proofs/Usable/NoTag.antt",
    "Proofs/Usable/Numbers.antt",
    "Proofs/Usable/Plans.antt",
    "Proofs/Usable/Sound.antt",
    "Proofs/Usable/TagInFront.antt",
    "Proofs/Usable/TagInNiche.antt",
    "Proofs/Value.antt",
    "Syntax.antt",
    "Target.antt",
    "Types.antt",
    "Value.antt"
  ],
  "RattleTypeCheck": [
    "Bodies.antt",
    "Headers.antt",
    "Items.antt",
    "Kinds.antt",
    "Lib.antt",
    "OpenTerms.antt",
    "Reports.antt",
    "Rvalues.antt",
    "Scalars.antt",
    "Vectors.antt"
  ],
  "RattleMemory": [
    "Lib.antt",
    "Memory.antt",
    "Proofs.antt",
    "Proofs/Memory.antt",
    "Result.antt",
    "ThreadLocals.antt"
  ],
  "RattleDenotation": [
    "Bulk.antt",
    "Constants.antt",
    "Context.antt",
    "Coroutine.antt",
    "Denotation.antt",
    "Expressions.antt",
    "Intrinsics.antt",
    "Lib.antt",
    "Operations.antt",
    "Platform.antt",
    "Program.antt",
    "Sha256.antt",
    "Tables.antt",
    "Vectors.antt"
  ],
  "RattleMachine": [
    "Fairness.antt",
    "History.antt",
    "Lib.antt",
    "Machine.antt",
    "Proofs.antt",
    "Proofs/Fairness.antt",
    "Proofs/History.antt",
    "Proofs/Messages.antt",
    "Proofs/Progress.antt",
    "Statics.antt",
    "Thread.antt",
    "World.antt"
  ],
  "RattleGuarantees": [
    "Calls.antt",
    "Crates.antt",
    "Guarantee.antt",
    "Index.antt",
    "Lib.antt",
    "Limit.antt",
    "Proofs.antt",
    "Proofs/Endings.antt",
    "Proofs/Termination.antt",
    "Proofs/Threads.antt",
    "Typed.antt",
    "Verified.antt"
  ],
  "RattleLinuxInputs": [
    "Inputs.antt",
    "Lib.antt"
  ],
  "RattleAssembly": [
    "Body.antt",
    "Bytes.antt",
    "Calls.antt",
    "Encoding.antt",
    "Floats.antt",
    "Forms.antt",
    "Lib.antt",
    "Machine.antt",
    "Mnemonics.antt",
    "Mnemonics/Avx512.antt",
    "Mnemonics/Floats.antt",
    "Mnemonics/General.antt",
    "Mnemonics/Places.antt",
    "Mnemonics/Registers.antt",
    "Mnemonics/Vectors.antt",
    "Notation.antt",
    "Operands.antt",
    "Operations.antt",
    "Proofs.antt",
    "Proofs/Areas.antt",
    "Proofs/Bits.antt",
    "Proofs/Fields.antt",
    "Proofs/Filling.antt",
    "Proofs/Floats.antt",
    "Proofs/Lanes.antt",
    "Proofs/Masks.antt",
    "Proofs/Running.antt",
    "Scalar.antt",
    "State.antt",
    "Vector.antt",
    "Wide.antt",
    "WideNotation.antt"
  ],
  "RattleRoutines": [
    "Lib.antt",
    "Pointers.antt",
    "Tree.antt",
    "Verified.antt"
  ],
  "RattleCallTable": [
    "Abi/Commands.antt",
    "Abi/ElfNumbers.antt",
    "Abi/Errno.antt",
    "Abi/Flags.antt",
    "Abi/Lib.antt",
    "Abi/Sysno.antt",
    "Abi/Wait.antt",
    "Base/Bits.antt",
    "Base/Lib.antt",
    "Base/Prelude.antt",
    "Init.antt",
    "Init/Basic.antt",
    "Lib.antt",
    "Linux/External/Checks.antt",
    "Linux/External/Lib.antt",
    "Linux/External/Rows.antt",
    "Linux/External/Signature.antt",
    "Linux/Lib.antt",
    "Machine/Interface.antt",
    "Machine/Lib.antt",
    "Std/BitVec.antt",
    "Std/Fin.antt",
    "Std/Int.antt",
    "Std/Lib.antt",
    "Std/List.antt",
    "Std/Nat.antt",
    "Std/Option.antt"
  ],
  "RattleLinux": [
    "Attributes.antt",
    "Calls.antt",
    "Lib.antt",
    "Messages.antt",
    "Proofs.antt",
    "Row.antt",
    "Rows.antt",
    "SystemCalls.antt",
    "Translation.antt",
    "Vectored.antt"
  ],
  "RattleAssertions": [
    "Algebra.antt",
    "Assertion.antt",
    "Derived.antt",
    "Ghost.antt",
    "Lib.antt",
    "Quantifiers.antt",
    "Shares.antt",
    "Views.antt"
  ],
  "RattleTriples": [
    "Fold.antt",
    "Leading.antt",
    "Lib.antt",
    "Locations.antt",
    "Measure.antt",
    "Memory.antt",
    "Milestones.antt",
    "Obligations.antt",
    "Outside.antt",
    "Permissions.antt",
    "Rule.antt",
    "State.antt",
    "State/Blocks.antt",
    "State/Book.antt",
    "State/Bytes.antt",
    "State/Counting.antt",
    "State/Ledger.antt",
    "State/Messages.antt",
    "State/Reasons.antt",
    "State/Roll.antt",
    "State/Sleep.antt",
    "State/Trace.antt",
    "Tests.antt",
    "Triple.antt"
  ],
  "RattleOwnership": [
    "Alive.antt",
    "Atom.antt",
    "Builtin.antt",
    "Builtin/Simd.antt",
    "Ends.antt",
    "Formula.antt",
    "Formula/Algebras.antt",
    "Formula/Binders.antt",
    "Formula/Carrying.antt",
    "Formula/Forms.antt",
    "Lib.antt",
    "Lifetime.antt",
    "Marking.antt",
    "Meaning.antt",
    "Model.antt",
    "Name.antt",
    "Needs.antt",
    "Observations.antt",
    "Observations/Observing.antt",
    "Observations/Tracking.antt",
    "Place.antt",
    "Place/Alignments.antt",
    "Place/Niches.antt",
    "Place/OwnTags.antt",
    "Place/Pin.antt",
    "Proofs.antt",
    "Proofs/Lifetime.antt",
    "Proofs/Marks.antt",
    "References.antt",
    "Setting.antt",
    "Shift.antt",
    "Slice.antt",
    "Slice/Masks.antt",
    "Source.antt",
    "Stage.antt",
    "Stored.antt",
    "Stored/Marks.antt",
    "Stored/Meaning.antt",
    "Stored/SameName.antt",
    "Stored/Setting.antt",
    "Stored/World.antt",
    "Tokens.antt",
    "Values.antt",
    "Word.antt"
  ],
  "RattleSpecs": [
    "Accounts.antt",
    "Ambient.antt",
    "Bounds.antt",
    "Contract.antt",
    "Crate.antt",
    "Exports.antt",
    "Exports/OneTriple.antt",
    "Forms.antt",
    "Forms/Constants.antt",
    "Forms/Debts.antt",
    "Forms/Facts.antt",
    "Forms/Header.antt",
    "Forms/Needs.antt",
    "Forms/Picking.antt",
    "Lib.antt",
    "Loading.antt",
    "Markers.antt",
    "Marking.antt",
    "Objects.antt",
    "Owing.antt",
    "Proofs.antt",
    "Proofs/Bounds.antt",
    "Proofs/Observed.antt",
    "Proofs/ObservedAtLevels.antt",
    "Proofs/SepAssertion.antt",
    "Proofs/SepDerived.antt",
    "Proofs/SepFold.antt",
    "Proofs/SepGhost.antt",
    "Proofs/SepLeads.antt",
    "Proofs/SepMilestones.antt",
    "Proofs/SepObtaining.antt",
    "Proofs/SepOperationsLedger.antt",
    "Proofs/SepQuantifiers.antt",
    "Proofs/SepRule.antt",
    "Proofs/SepScript.antt",
    "Proofs/SepStateRoll.antt",
    "Proofs/SepTriple.antt",
    "Proofs/SepTripleStarting.antt",
    "Proofs/SepWeaken.antt",
    "Proofs/Spec.antt",
    "Proofs/TypesAlive.antt",
    "Proofs/TypesStoredWorld.antt",
    "Proofs/Updates.antt",
    "Runtime.antt",
    "Spec.antt",
    "Steps.antt",
    "SystemCalls.antt",
    "Tables.antt",
    "Termination.antt",
    "ThisTarget.antt",
    "Thread.antt",
    "Threads.antt",
    "Weakening.antt",
    "Witness.antt"
  ],
  "RattleLinuxSignatures": [
    "Commands.antt",
    "Lib.antt",
    "Shapes.antt",
    "Signatures.antt"
  ],
  "RattleDescriptions": [
    "Callable.antt",
    "Calls.antt",
    "Changing.antt",
    "Clauses.antt",
    "Crate.antt",
    "DataType.antt",
    "Derived.antt",
    "Function.antt",
    "Futures.antt",
    "Generics.antt",
    "Generics/Any.antt",
    "Generics/ByLifetimes.antt",
    "Generics/Ending.antt",
    "Generics/Family.antt",
    "Generics/GenericMethod.antt",
    "Generics/Groups.antt",
    "Generics/Hiding.antt",
    "Generics/Picked.antt",
    "Generics/Promise.antt",
    "Heads.antt",
    "Io.antt",
    "Io/Codec.antt",
    "Io/Inputs.antt",
    "Io/Known.antt",
    "Io/Launched.antt",
    "Io/Models.antt",
    "Io/Owning.antt",
    "Io/Sessions.antt",
    "Io/Started.antt",
    "Io/Tokens.antt",
    "Lib.antt",
    "Linking.antt",
    "Linking/Builtins.antt",
    "Linking/Constant.antt",
    "Linking/Crates.antt",
    "Linking/Finding.antt",
    "Linking/Goals.antt",
    "Linking/HostFacts.antt",
    "Linking/Main.antt",
    "Linking/Marking.antt",
    "Linking/Parts.antt",
    "Linking/ReadOnly.antt",
    "Linking/Refinement.antt",
    "Linking/Sorting.antt",
    "Linking/Starts.antt",
    "Locking.antt",
    "Mode.antt",
    "Pointers.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/IoModels.antt",
    "Prototype.antt",
    "Reader.antt",
    "Rings.antt",
    "Rows.antt",
    "Spec.antt",
    "ThreadLocal.antt",
    "Tuple.antt",
    "Use.antt",
    "Variance.antt"
  ],
  "RattleGenerated": [
    "Copying.antt",
    "Granted.antt",
    "Guards.antt",
    "Instances.antt",
    "Lib.antt",
    "Linking.antt",
    "Logic.antt",
    "Logic/Claims.antt",
    "Logic/Conditions.antt",
    "Logic/Constants.antt",
    "Logic/Contents.antt",
    "Logic/Drops.antt",
    "Logic/Families.antt",
    "Logic/Lifetimes.antt",
    "Logic/Marked.antt",
    "Logic/Members.antt",
    "Logic/OneTriple.antt",
    "Logic/Opaque.antt",
    "Logic/Shown.antt",
    "Logic/Special.antt",
    "Logic/Specs.antt",
    "Logic/Stages.antt",
    "Logic/Types.antt",
    "Logic/Types/Code.antt",
    "Logic/Types/Forms.antt",
    "Logic/Types/Ghosts.antt",
    "Logic/Types/Invariants.antt",
    "Logic/Types/Kept.antt",
    "Logic/Types/Markers.antt",
    "Logic/Types/Pointers.antt",
    "Logic/Types/Rules.antt",
    "Logic/Types/Signatures.antt",
    "Logic/Types/Values.antt",
    "Marking.antt",
    "Never.antt",
    "PointerMethods.antt",
    "Prelude.antt",
    "Prelude/Acquiring.antt",
    "Prelude/Allowed.antt",
    "Prelude/CallNames.antt",
    "Prelude/Locks.antt",
    "Prelude/Raising.antt",
    "Prelude/Runs.antt",
    "Prelude/TotalIf.antt",
    "Prelude/Triples.antt",
    "Proofs.antt",
    "Proofs/FirstValues.antt",
    "Ranges.antt",
    "Rules.antt",
    "Source.antt",
    "Source/Claims.antt",
    "Source/Code.antt",
    "Source/Data.antt",
    "Source/Families.antt",
    "Source/Functions.antt",
    "Source/Futures.antt",
    "Source/GenericMethods.antt",
    "Source/Generics.antt",
    "Source/Lifetimes.antt",
    "Source/Main.antt",
    "Source/MethodRules.antt",
    "Source/Pointers.antt",
    "Source/Traits.antt",
    "Source/Types.antt",
    "StatedFacts.antt",
    "Statics.antt",
    "Statics/Cells.antt",
    "Statics/Constants.antt",
    "Statics/FirstValues.antt",
    "Statics/Integers.antt",
    "Statics/Laws.antt",
    "Statics/Shape.antt",
    "Tables.antt",
    "Terms.antt"
  ],
  "RattleSep": [
    "Adequate.antt",
    "Adequate/Books.antt",
    "Adequate/Calls.antt",
    "Adequate/Count.antt",
    "Adequate/Endless.antt",
    "Adequate/Excuses.antt",
    "Adequate/Fair.antt",
    "Adequate/Findings.antt",
    "Adequate/Limits.antt",
    "Adequate/Machine.antt",
    "Adequate/Mirror.antt",
    "Adequate/Plans.antt",
    "Adequate/Pool.antt",
    "Adequate/Runs.antt",
    "Adequate/Seats.antt",
    "Adequate/Settled.antt",
    "Adequate/Sleepers.antt",
    "Adequate/Thread.antt",
    "Adequate/Traps.antt",
    "Adequate/Watching.antt",
    "Assertion.antt",
    "Conclusion.antt",
    "Cost.antt",
    "Derived.antt",
    "Fold.antt",
    "Ghost.antt",
    "Lib.antt",
    "Measure.antt",
    "Memory.antt",
    "Milestones.antt",
    "Obtaining.antt",
    "Operations.antt",
    "Operations/Algebra.antt",
    "Operations/Allocation.antt",
    "Operations/Atomics.antt",
    "Operations/Attributes.antt",
    "Operations/Blocking.antt",
    "Operations/BufferLists.antt",
    "Operations/Fields.antt",
    "Operations/Ledger.antt",
    "Operations/Ledger/Handing.antt",
    "Operations/Ledger/Joining.antt",
    "Operations/Ledger/Settling.antt",
    "Operations/Messages.antt",
    "Operations/Plain.antt",
    "Operations/Provenance.antt",
    "Operations/Reasons.antt",
    "Operations/Reports.antt",
    "Operations/Requests.antt",
    "Operations/SeqCst.antt",
    "Operations/SystemCalls.antt",
    "Operations/ThreadLocals.antt",
    "Outside.antt",
    "Place.antt",
    "Places.antt",
    "Places/Aggregates.antt",
    "Places/Agreement.antt",
    "Places/Alignments.antt",
    "Places/Arrays.antt",
    "Places/BareTags.antt",
    "Places/Fields.antt",
    "Places/Floats.antt",
    "Places/Laws.antt",
    "Places/Layouts.antt",
    "Places/Niches.antt",
    "Places/Offsets.antt",
    "Places/OwnTags.antt",
    "Places/Padding.antt",
    "Places/Plans.antt",
    "Places/Restricted.antt",
    "Places/Runs.antt",
    "Places/Shapes.antt",
    "Places/Structs.antt",
    "Places/Typing.antt",
    "Places/Variants.antt",
    "Places/Vectors.antt",
    "Proofs.antt",
    "Proofs/Adequacy.antt",
    "Proofs/Claim.antt",
    "Proofs/Closing.antt",
    "Proofs/Elements.antt",
    "Proofs/FairRuns.antt",
    "Proofs/Floats.antt",
    "Proofs/Fold.antt",
    "Proofs/Ieee.antt",
    "Proofs/Ieee/Bits.antt",
    "Proofs/Ieee/Chain.antt",
    "Proofs/Ieee/Class.antt",
    "Proofs/Ieee/Compare.antt",
    "Proofs/Ieee/Digits.antt",
    "Proofs/Ieee/Exact.antt",
    "Proofs/Ieee/Fields.antt",
    "Proofs/Ieee/Fits.antt",
    "Proofs/Ieee/Kept.antt",
    "Proofs/Ieee/Monotone.antt",
    "Proofs/Ieee/Nan.antt",
    "Proofs/Ieee/Nearest.antt",
    "Proofs/Ieee/Numbers.antt",
    "Proofs/Ieee/Order.antt",
    "Proofs/Ieee/Results.antt",
    "Proofs/Ieee/Signs.antt",
    "Proofs/Leads.antt",
    "Proofs/MainThread.antt",
    "Proofs/Model.antt",
    "Proofs/OneStep.antt",
    "Proofs/Operators.antt",
    "Proofs/OrdinaryRuns.antt",
    "Proofs/OrdinarySteps.antt",
    "Proofs/Possible.antt",
    "Proofs/Predicates.antt",
    "Proofs/Requests.antt",
    "Proofs/Rule.antt",
    "Proofs/Runs.antt",
    "Proofs/Sleepers.antt",
    "Proofs/Solution.antt",
    "Proofs/Totality.antt",
    "Proofs/Units.antt",
    "Proofs/Waking.antt",
    "Proofs/Wanted.antt",
    "Proofs/Weaken.antt",
    "Quantifiers.antt",
    "Rule.antt",
    "Script.antt",
    "Signature.antt",
    "State.antt",
    "State/Accessing.antt",
    "State/Addresses.antt",
    "State/Ages.antt",
    "State/Allocating.antt",
    "State/Blocks.antt",
    "State/Blocks/Exposing.antt",
    "State/Book.antt",
    "State/Buffers.antt",
    "State/Bytes.antt",
    "State/Calls.antt",
    "State/Cells.antt",
    "State/Ending.antt",
    "State/Finding.antt",
    "State/Fresh.antt",
    "State/Halves.antt",
    "State/Heap.antt",
    "State/Initial.antt",
    "State/Interpretation.antt",
    "State/Locals.antt",
    "State/Log.antt",
    "State/Messages.antt",
    "State/Model.antt",
    "State/Roll.antt",
    "State/Setbacks.antt",
    "State/Sleep.antt",
    "State/Spans.antt",
    "State/Steps.antt",
    "State/Threads.antt",
    "State/Trace.antt",
    "State/Values.antt",
    "State/Wait.antt",
    "State/Word.antt",
    "Statements.antt",
    "Statements/Accesses.antt",
    "Statements/Aligned.antt",
    "Statements/Constants.antt",
    "Statements/Control.antt",
    "Statements/Conversions.antt",
    "Statements/Copies.antt",
    "Statements/Effects.antt",
    "Statements/Expressions.antt",
    "Statements/Features.antt",
    "Statements/Floats.antt",
    "Statements/Known.antt",
    "Statements/LaneAccesses.antt",
    "Statements/Lanes.antt",
    "Statements/Loops.antt",
    "Statements/Offsets.antt",
    "Statements/Operands.antt",
    "Statements/Pointers.antt",
    "Statements/Restricted.antt",
    "Statements/Rules.antt",
    "Statements/Scalars.antt",
    "Statements/Scopes.antt",
    "Statements/Steps.antt",
    "Statements/Switches.antt",
    "Statements/Symbolic.antt",
    "Statements/Unaligned.antt",
    "Statements/Vectors.antt",
    "Statements/Waiting.antt",
    "Statements/Wide.antt",
    "Triple.antt",
    "Triple/Closed.antt",
    "Triple/Predicates.antt",
    "Typing.antt"
  ],
  "RattleTypes": [
    "Alive.antt",
    "Binders.antt",
    "Builtin.antt",
    "Builtin/Chars.antt",
    "Builtin/Elastic.antt",
    "Builtin/Floats.antt",
    "Builtin/Frozen.antt",
    "Builtin/Mutable.antt",
    "Builtin/Nested.antt",
    "Builtin/Niches.antt",
    "Builtin/Owned.antt",
    "Builtin/Pinned.antt",
    "Builtin/PointerSize.antt",
    "Builtin/Pointers.antt",
    "Builtin/Restricted.antt",
    "Builtin/Shared.antt",
    "Builtin/SharedPinMut.antt",
    "Builtin/SharedPins.antt",
    "Builtin/Simd.antt",
    "Carrying.antt",
    "Carrying/Unchanged.antt",
    "FloatSource.antt",
    "Forms.antt",
    "Formula.antt",
    "Lib.antt",
    "Lifetime.antt",
    "Marking.antt",
    "Marks.antt",
    "Model.antt",
    "Name.antt",
    "Observations.antt",
    "Observing.antt",
    "Pin.antt",
    "Rules.antt",
    "Rules/Algebras.antt",
    "Rules/Borrows.antt",
    "Rules/Held.antt",
    "Rules/Inclusion.antt",
    "Rules/Invariants.antt",
    "Rules/Large.antt",
    "Rules/Loans.antt",
    "Rules/Ownership.antt",
    "Rules/Returns.antt",
    "Rules/Threadless.antt",
    "Rules/Words.antt",
    "SameName.antt",
    "Setting.antt",
    "Slice.antt",
    "Slice/Arrays.antt",
    "Slice/Buffers.antt",
    "Slice/Elements.antt",
    "Slice/Lengths.antt",
    "Slice/Masks.antt",
    "Slice/References.antt",
    "Stage.antt",
    "Stored.antt",
    "Stored/Borrows.antt",
    "Stored/Inclusion.antt",
    "Stored/Invariants.antt",
    "Stored/Loans.antt",
    "Stored/Returns.antt",
    "Stored/Setting.antt",
    "Stored/World.antt",
    "Tracking.antt",
    "Word.antt",
    "World.antt"
  ],
  "RattleContracts": [
    "Ambient.antt",
    "AtomicSteps.antt",
    "Bounds.antt",
    "Contract.antt",
    "Copy.antt",
    "Crate.antt",
    "Forms.antt",
    "Forms/Constants.antt",
    "Forms/Debts.antt",
    "Forms/Facts.antt",
    "Forms/Header.antt",
    "Forms/ImplTrait.antt",
    "Forms/Instead.antt",
    "Forms/IoClauses.antt",
    "Forms/PayingDrop.antt",
    "Forms/RunsMain.antt",
    "Lib.antt",
    "Limits.antt",
    "Link.antt",
    "Main.antt",
    "Markers.antt",
    "Objects.antt",
    "Opaque.antt",
    "Owing.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/Declared.antt",
    "Proofs/Digits.antt",
    "Proofs/Dyn.antt",
    "Proofs/Exports.antt",
    "Proofs/Fields.antt",
    "Proofs/Loading.antt",
    "Proofs/Markers.antt",
    "Proofs/Marking.antt",
    "Proofs/Parts.antt",
    "Proofs/Program.antt",
    "Proofs/Restricted.antt",
    "Proofs/Slices.antt",
    "Proofs/Spec.antt",
    "Proofs/Start.antt",
    "Proofs/Updates.antt",
    "Proofs/WordOps.antt",
    "Returning.antt",
    "Safe.antt",
    "Safe/Borrows.antt",
    "Safe/Control.antt",
    "Safe/Debts.antt",
    "Safe/Indirect.antt",
    "Safe/Places.antt",
    "Safe/TypingContext.antt",
    "Spec.antt",
    "Steps.antt",
    "Theorem.antt",
    "Thread.antt",
    "Threads.antt",
    "Threads/Cells.antt",
    "Threads/Escrows.antt",
    "Threads/Finish.antt",
    "Threads/Joining.antt",
    "Threads/Keys.antt",
    "Threads/Locals.antt",
    "Threads/Spawning.antt",
    "Threads/Start.antt",
    "Threads/Statics.antt",
    "Threads/Winding.antt",
    "Weakening.antt",
    "Witness.antt"
  ],
  "RattleStatements": [
    "Any.antt",
    "Changing.antt",
    "Clauses.antt",
    "Crate.antt",
    "DataType.antt",
    "Generics.antt",
    "Generics/Ending.antt",
    "Generics/GenericMethod.antt",
    "Generics/Promise.antt",
    "Goal.antt",
    "Io.antt",
    "Io/Inputs.antt",
    "Io/Known.antt",
    "Io/Models.antt",
    "Io/Owning.antt",
    "Io/Started.antt",
    "Lib.antt",
    "Linking.antt",
    "Linking/Agreeing.antt",
    "Linking/Alone.antt",
    "Linking/Bare.antt",
    "Linking/Builtins.antt",
    "Linking/Closing.antt",
    "Linking/Crates.antt",
    "Linking/Distinct.antt",
    "Linking/Executable.antt",
    "Linking/Finding.antt",
    "Linking/Headers.antt",
    "Linking/Holdings.antt",
    "Linking/InParts.antt",
    "Linking/Indexing.antt",
    "Linking/Instances.antt",
    "Linking/Launching.antt",
    "Linking/Laws.antt",
    "Linking/Loading.antt",
    "Linking/Main.antt",
    "Linking/Marking.antt",
    "Linking/Parts.antt",
    "Linking/Placing.antt",
    "Linking/Programs.antt",
    "Linking/Sorting.antt",
    "Linking/Splitting.antt",
    "Linking/Staged.antt",
    "Linking/Staged/Locals.antt",
    "Linking/Staged/Program.antt",
    "Linking/Starting.antt",
    "Linking/Statics.antt",
    "Linking/SyncStatics.antt",
    "Linking/Tables.antt",
    "Linking/ThreadLocals.antt",
    "Linking/Variants.antt",
    "Locking.antt",
    "Mode.antt",
    "Pointers.antt",
    "Program.antt",
    "Proofs.antt",
    "Proofs/Allowances.antt",
    "Proofs/Callable.antt",
    "Proofs/Calls.antt",
    "Proofs/Carrying.antt",
    "Proofs/Changing.antt",
    "Proofs/DataType.antt",
    "Proofs/Derived.antt",
    "Proofs/Effects.antt",
    "Proofs/Ending.antt",
    "Proofs/Floors.antt",
    "Proofs/Goals.antt",
    "Proofs/Handing.antt",
    "Proofs/Histories.antt",
    "Proofs/HostFacts.antt",
    "Proofs/Inherited.antt",
    "Proofs/Locking.antt",
    "Proofs/Opening.antt",
    "Proofs/OwnCalls.antt",
    "Proofs/Owning.antt",
    "Proofs/PinFields.antt",
    "Proofs/Pointers.antt",
    "Proofs/Reader.antt",
    "Proofs/Refinement.antt",
    "Proofs/Rows.antt",
    "Proofs/Sessions.antt",
    "Proofs/Settled.antt",
    "Proofs/Spec.antt",
    "Proofs/Supposing.antt",
    "Proofs/Tags.antt",
    "Proofs/ThreadLocal.antt",
    "Proofs/Triples.antt",
    "Proofs/Variance.antt",
    "Prototype.antt",
    "ReadOnly.antt",
    "Rings.antt",
    "Rows.antt",
    "Spec.antt",
    "ThisTarget.antt",
    "Use.antt"
  ],
  "RattleCoroutines": [
    "Calling.antt",
    "Frames.antt",
    "Functions.antt",
    "Labels.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Fields.antt",
    "Proofs/Frames.antt",
    "Proofs/Resuming.antt",
    "Steps.antt",
    "Suspending.antt",
    "Types.antt"
  ],
  "RattleTyping": [
    "ByHand.antt",
    "Cells.antt",
    "Context.antt",
    "Context/Pieces.antt",
    "Context/Releasing.antt",
    "Context/Reserves.antt",
    "Cursor.antt",
    "Entry.antt",
    "Facts.antt",
    "Givens.antt",
    "Holder.antt",
    "Holders.antt",
    "Holders/Arrays.antt",
    "Holders/Data.antt",
    "Holders/Elements.antt",
    "Holders/Local.antt",
    "Holders/Mending.antt",
    "Holders/Objects.antt",
    "Holders/Pair.antt",
    "Holders/Part.antt",
    "Holders/Pinned.antt",
    "Holders/Reference.antt",
    "Holders/Shell.antt",
    "Items.antt",
    "Items/Copying.antt",
    "Items/Fields.antt",
    "Items/Markers.antt",
    "Items/Stages.antt",
    "Lengthening.antt",
    "Lib.antt",
    "Loans.antt",
    "Memory.antt",
    "Proofs.antt",
    "Proofs/Citations.antt",
    "Proofs/Constants.antt",
    "Proofs/Context.antt",
    "Proofs/FloatLanes.antt",
    "Proofs/Formats.antt",
    "Proofs/Holder.antt",
    "Proofs/Inherited.antt",
    "Proofs/Integers.antt",
    "Proofs/Lanes.antt",
    "Proofs/Loans.antt",
    "Proofs/Marked.antt",
    "Proofs/Reserves.antt",
    "Proofs/Scalars.antt",
    "Proofs/Variants.antt",
    "Proofs/Vectors.antt",
    "Proofs/Wide.antt",
    "Ranges.antt",
    "Relaxed.antt",
    "Rules.antt",
    "Rules/Accesses.antt",
    "Rules/Calls.antt",
    "Rules/Calls/Callees.antt",
    "Rules/Calls/Changes.antt",
    "Rules/Control.antt",
    "Rules/Elements.antt",
    "Rules/Elements/Indices.antt",
    "Rules/Elements/Repeats.antt",
    "Rules/Escapes.antt",
    "Rules/Goals.antt",
    "Rules/Lending.antt",
    "Rules/Lending/Guards.antt",
    "Rules/Lending/LentObjects.antt",
    "Rules/Lending/Pinned.antt",
    "Rules/Lending/Pins.antt",
    "Rules/Lifetimes.antt",
    "Rules/Locals.antt",
    "Rules/Marks.antt",
    "Rules/Moves.antt",
    "Rules/Objects.antt",
    "Rules/Openings.antt",
    "Rules/Operators.antt",
    "Rules/Operators/Chars.antt",
    "Rules/Operators/Wide.antt",
    "Rules/Places.antt",
    "Rules/Pointers.antt",
    "Rules/Sealing.antt",
    "Rules/Sequences.antt",
    "Rules/Shared.antt",
    "Rules/Slices.antt",
    "Rules/Stated.antt",
    "Rules/StatedFacts.antt",
    "Rules/Switches.antt",
    "Rules/Variables.antt",
    "Rules/VariantFacts.antt",
    "Rules/Vectors.antt",
    "Rules/Vectors/Arrays.antt",
    "Rules/Vectors/Lanes.antt",
    "Scalars.antt",
    "Shape.antt",
    "Shapes.antt",
    "Skeleton.antt",
    "Values.antt"
  ],
  "RattleFutures": [
    "Entering.antt",
    "Hidden.antt",
    "Lib.antt",
    "Marking.antt",
    "Members.antt",
    "Proofs.antt",
    "Proofs/Members.antt",
    "Proofs/Overlap.antt",
    "Proofs/Polling.antt",
    "Task.antt"
  ],
  "RattleGlue": [
    "Cells.antt",
    "FirstValues.antt",
    "Instances.antt",
    "Items.antt",
    "Lib.antt",
    "Linking.antt",
    "Logic.antt",
    "Logic/Claims.antt",
    "Logic/Conditions.antt",
    "Logic/Contents.antt",
    "Logic/Specs.antt",
    "Logic/Stages.antt",
    "Logic/Types.antt",
    "Logic/Types/Forms.antt",
    "Logic/Types/Markers.antt",
    "PointerMethods.antt",
    "Proofs.antt",
    "Proofs/Claims.antt",
    "Proofs/Granted.antt",
    "Proofs/HiddenPointers.antt",
    "Proofs/Lifetimes.antt",
    "Proofs/Narrowing.antt",
    "Proofs/PointerMethods.antt",
    "Proofs/Rules.antt",
    "Proofs/Tokens.antt",
    "Proofs/Upcasts.antt",
    "Reader.antt",
    "Rings.antt",
    "Shapes.antt"
  ],
  "reals": [
    "Analysis.antt",
    "Analysis/Atan.antt",
    "Analysis/Bisect.antt",
    "Analysis/Connected.antt",
    "Analysis/Continuous.antt",
    "Analysis/Cover.antt",
    "Analysis/Deriv.antt",
    "Analysis/DerivUnique.antt",
    "Analysis/Derivative.antt",
    "Analysis/Examples.antt",
    "Analysis/Exp.antt",
    "Analysis/InfiniteSum.antt",
    "Analysis/Integral.antt",
    "Analysis/Inverse.antt",
    "Analysis/Irrational.antt",
    "Analysis/Limits.antt",
    "Analysis/Log.antt",
    "Analysis/Nets.antt",
    "Analysis/Partial.antt",
    "Analysis/PartialReal.antt",
    "Analysis/Pi.antt",
    "Analysis/Power.antt",
    "Analysis/Root.antt",
    "Analysis/Rules.antt",
    "Analysis/Series.antt",
    "Analysis/Sqrt.antt",
    "Analysis/Subcover.antt",
    "Analysis/Taylor.antt",
    "Analysis/Trig.antt",
    "Dedekind.antt",
    "Dedekind/Add.antt",
    "Dedekind/AddRat.antt",
    "Dedekind/CutOrder.antt",
    "Dedekind/Embed.antt",
    "Dedekind/Inv.antt",
    "Dedekind/InvRat.antt",
    "Dedekind/Lattice.antt",
    "Dedekind/Lim.antt",
    "Dedekind/Mul.antt",
    "Dedekind/MulRat.antt",
    "Dedekind/Real.antt",
    "Dedekind/RealCut.antt",
    "Dedekind/RealField.antt",
    "Dedekind/SupLocated.antt",
    "Dedekind/SupResized.antt",
    "Dedekind/Tends.antt",
    "Field.antt",
    "Field/Approximation.antt",
    "Field/CompleteField.antt",
    "Field/FieldLaws.antt",
    "Field/RatField.antt",
    "Field/Sequence.antt",
    "Field/Size.antt",
    "Field/Solve.antt",
    "Field/Stable.antt",
    "Field/Strict.antt",
    "Field/Sum.antt",
    "Lib.antt",
    "Rational.antt",
    "Rational/Dec.antt",
    "Rational/Frac.antt",
    "Rational/Rat.antt",
    "Rational/RatFacts.antt",
    "Rational/RatLaws.antt",
    "Solver.antt",
    "Solver/Atoms.antt",
    "Solver/Examples.antt",
    "Solver/Linear.antt",
    "Solver/Order.antt",
    "Solver/Ordered.antt",
    "Solver/Poly.antt",
    "Solver/RatSolve.antt",
    "Solver/Ring.antt",
    "Theorems.antt"
  ],
  "RattleFloats": [
    "Cited.antt",
    "Code.antt",
    "Grid.antt",
    "Ieee.antt",
    "Lib.antt",
    "Ordered.antt",
    "Proofs.antt",
    "Proofs/Bounds.antt",
    "Proofs/Closest.antt",
    "Proofs/Compare.antt",
    "Proofs/ErrorFree.antt",
    "Proofs/Exact.antt",
    "Proofs/ExactSteps.antt",
    "Proofs/FloatOps.antt",
    "Proofs/Fractions.antt",
    "Proofs/Held.antt",
    "Proofs/Narrowing.antt",
    "Proofs/Patterns.antt",
    "Proofs/Polys.antt",
    "Proofs/Powers.antt",
    "Proofs/Real.antt",
    "Proofs/Results.antt",
    "Proofs/Root.antt",
    "Proofs/RoundRat.antt",
    "Proofs/Rounding.antt",
    "Proofs/Rounds.antt",
    "Proofs/Scaling.antt",
    "Proofs/Shapes.antt",
    "Proofs/Signed.antt",
    "Proofs/Sizes.antt",
    "Proofs/Sqrt.antt",
    "Proofs/Tracking.antt",
    "Proofs/Twice.antt",
    "Proofs/Using.antt",
    "Proofs/Weights.antt",
    "Proofs/Whole.antt",
    "Report.antt",
    "Rounds.antt",
    "Solve.antt",
    "Solve/Rat.antt",
    "Solve/Real.antt",
    "Solve/Reflect.antt",
    "Solve/Stated.antt",
    "Support.antt",
    "Support/Grid.antt",
    "Support/Integers.antt",
    "Support/Numbers.antt",
    "Support/Scale.antt",
    "Support/Sets.antt",
    "Tracked.antt",
    "Tracking.antt",
    "Value.antt"
  ],
  "RattleForeign": [
    "Lib.antt",
    "Linking.antt",
    "Linking/Program.antt",
    "Verified.antt"
  ],
  "RattleSwapping": [
    "Arguments.antt",
    "Bytes.antt",
    "Entries.antt",
    "Flatness.antt",
    "Forwarding.antt",
    "Layouts.antt",
    "Lib.antt",
    "Linking.antt",
    "Pieces.antt",
    "Places.antt",
    "Reading.antt",
    "Row.antt",
    "Running.antt",
    "Scalars.antt",
    "Shapes.antt",
    "Structs.antt",
    "Stub.antt",
    "Views.antt"
  ],
  "text": [
    "Lib.antt",
    "Text.antt",
    "TextBridge.antt",
    "TextBytes.antt",
    "TextEquality.antt",
    "TextExamples.antt",
    "TextFind.antt",
    "TextLaws.antt",
    "TextLemmas.antt",
    "TextPositions.antt",
    "TextStr.antt"
  ],
  "RattleChecker": [
    "Async.antt",
    "Async/Captures.antt",
    "Async/Citations.antt",
    "Async/Frames.antt",
    "Async/Framing.antt",
    "Async/Function.antt",
    "Async/Hidden.antt",
    "Async/Locking.antt",
    "Async/Lowering.antt",
    "Async/Pins.antt",
    "Async/Recursion.antt",
    "Async/Resuming.antt",
    "Async/Rules.antt",
    "Async/Sending.antt",
    "Async/States.antt",
    "Async/Steps.antt",
    "Checking.antt",
    "Contracts.antt",
    "Function.antt",
    "Function/Bodies.antt",
    "Function/Io.antt",
    "Function/Locking.antt",
    "Generics.antt",
    "Generics/ByLifetimes.antt",
    "Generics/Cycles.antt",
    "Generics/Erasing.antt",
    "Generics/Evidence.antt",
    "Generics/Families.antt",
    "Generics/Generic.antt",
    "Generics/GenericImpls.antt",
    "Generics/GenericRules.antt",
    "Generics/HigherRanked.antt",
    "Generics/Implied.antt",
    "Generics/Inherited.antt",
    "Generics/Meets.antt",
    "Generics/Openings.antt",
    "Generics/Plain.antt",
    "Generics/PlainOpened.antt",
    "Generics/Provisos.antt",
    "Generics/RankedObjects.antt",
    "Generics/Related.antt",
    "Generics/Stored.antt",
    "Generics/Tags.antt",
    "Generics/Unpromised.antt",
    "Goals.antt",
    "Goals/Accounts.antt",
    "Goals/Assuming.antt",
    "Goals/Checks.antt",
    "Goals/Constants.antt",
    "Goals/Counters.antt",
    "Goals/EachItem.antt",
    "Goals/ItemsLeft.antt",
    "Goals/Patterns.antt",
    "Goals/Splits.antt",
    "Goals/Widening.antt",
    "Hands.antt",
    "Invariant.antt",
    "Lib.antt",
    "Lowering.antt",
    "Meaning.antt",
    "Meaning/Keys.antt",
    "Meaning/Objects.antt",
    "Meaning/Pointers.antt",
    "Operators.antt",
    "Places.antt",
    "Places/Outlines.antt",
    "Places/Pinned.antt",
    "Proofs.antt",
    "Proofs/Access.antt",
    "Proofs/Async.antt",
    "Proofs/Async/Captures.antt",
    "Proofs/Async/Creating.antt",
    "Proofs/Async/Earning.antt",
    "Proofs/Async/Frames.antt",
    "Proofs/Async/Function.antt",
    "Proofs/Async/Hidden.antt",
    "Proofs/Async/Locals.antt",
    "Proofs/Async/Locking.antt",
    "Proofs/Async/Overlap.antt",
    "Proofs/Async/Pins.antt",
    "Proofs/Async/Polls.antt",
    "Proofs/Async/Residents.antt",
    "Proofs/Async/Resting.antt",
    "Proofs/Async/Results.antt",
    "Proofs/Async/Resuming.antt",
    "Proofs/Async/Sending.antt",
    "Proofs/Async/States.antt",
    "Proofs/Async/Stops.antt",
    "Proofs/Async/Threadless.antt",
    "Proofs/Constants.antt",
    "Proofs/Constants/Conditions.antt",
    "Proofs/Constants/Holding.antt",
    "Proofs/Constants/Integers.antt",
    "Proofs/Constants/Repeating.antt",
    "Proofs/Constants/Tables.antt",
    "Proofs/Constants/Wide.antt",
    "Proofs/Contracts.antt",
    "Proofs/Contracts/NamedCalls.antt",
    "Proofs/Contracts/Starred.antt",
    "Proofs/Function.antt",
    "Proofs/Function/Exits.antt",
    "Proofs/Function/Io.antt",
    "Proofs/Function/Starting.antt",
    "Proofs/Invariant.antt",
    "Proofs/Invariant/Retyping.antt",
    "Proofs/Invariant/Slots.antt",
    "Proofs/Invariant/Snapshots.antt",
    "Proofs/Invariant/Stored.antt",
    "Proofs/Keyed.antt",
    "Proofs/Locking.antt",
    "Proofs/Locking/Accounts.antt",
    "Proofs/Locking/Changes.antt",
    "Proofs/Locking/Debts.antt",
    "Proofs/Locking/Guards.antt",
    "Proofs/Locking/Held.antt",
    "Proofs/Locking/Ledger.antt",
    "Proofs/Locking/Limits.antt",
    "Proofs/Locking/Paying.antt",
    "Proofs/Locking/Returning.antt",
    "Proofs/Locking/Swaps.antt",
    "Proofs/Objects.antt",
    "Proofs/Operators.antt",
    "Proofs/Paths.antt",
    "Proofs/Paths/Footprints.antt",
    "Proofs/Paths/Ghosts.antt",
    "Proofs/Paths/Indices.antt",
    "Proofs/Paths/Narrowing.antt",
    "Proofs/Paths/Pinned.antt",
    "Proofs/Paths/Ties.antt",
    "Proofs/Paths/Visits.antt",
    "Proofs/Paths/Words.antt",
    "Proofs/Planting.antt",
    "Proofs/Planting/Pinned.antt",
    "Proofs/Readers.antt",
    "Proofs/Regions.antt",
    "Proofs/Soundness.antt",
    "Proofs/Soundness/Blocks.antt",
    "Proofs/Soundness/Checks.antt",
    "Proofs/Soundness/Loops.antt",
    "Proofs/Soundness/Scopes.antt",
    "Proofs/Steps.antt",
    "Proofs/Steps/Addresses.antt",
    "Proofs/Steps/ByHand.antt",
    "Proofs/Steps/Calls.antt",
    "Proofs/Steps/Calls/GhostCalls.antt",
    "Proofs/Steps/Calls/GhostDrops.antt",
    "Proofs/Steps/Data.antt",
    "Proofs/Steps/Drops.antt",
    "Proofs/Steps/Dyns.antt",
    "Proofs/Steps/Dyns/Boxes.antt",
    "Proofs/Steps/Dyns/HiddenFutures.antt",
    "Proofs/Steps/Dyns/Hiding.antt",
    "Proofs/Steps/Dyns/LentDyns.antt",
    "Proofs/Steps/Dyns/Opened.antt",
    "Proofs/Steps/Dyns/Openings.antt",
    "Proofs/Steps/Dyns/Reseating.antt",
    "Proofs/Steps/Escapes.antt",
    "Proofs/Steps/Facts.antt",
    "Proofs/Steps/Flags.antt",
    "Proofs/Steps/Invariants.antt",
    "Proofs/Steps/Lifetimes.antt",
    "Proofs/Steps/Moves.antt",
    "Proofs/Steps/Pins.antt",
    "Proofs/Steps/Pins/Drops.antt",
    "Proofs/Steps/Pins/Fields.antt",
    "Proofs/Steps/Pins/Whole.antt",
    "Proofs/Steps/PrivateFields.antt",
    "Proofs/Steps/Releases.antt",
    "Proofs/Steps/Replanting.antt",
    "Proofs/Steps/Retiring.antt",
    "Proofs/Steps/Scalars.antt",
    "Proofs/Steps/Sealing.antt",
    "Proofs/Steps/Shared.antt",
    "Proofs/Steps/Slices.antt",
    "Proofs/Steps/Slices/Bounds.antt",
    "Proofs/Steps/Slices/Elements.antt",
    "Proofs/Steps/Slices/InEach.antt",
    "Proofs/Steps/Slices/Indexing.antt",
    "Proofs/Steps/Slices/Lengths.antt",
    "Proofs/Steps/Slices/Lent.antt",
    "Proofs/Steps/Slices/Simd.antt",
    "Proofs/Steps/Slices/Vectors.antt",
    "Proofs/Steps/Statics.antt",
    "Proofs/Steps/Statics/StaticCode.antt",
    "Proofs/Steps/Statics/StaticObjects.antt",
    "Proofs/Steps/Wide.antt",
    "Proofs/Steps/Writes.antt",
    "Proofs/Tags.antt",
    "Proofs/Tests.antt",
    "Proofs/Turns.antt",
    "Rules.antt",
    "Rules/ByHand.antt",
    "Rules/Cases.antt",
    "Rules/Damage.antt",
    "Rules/Dyns.antt",
    "Rules/Elementwise.antt",
    "Rules/Flags.antt",
    "Rules/Joins.antt",
    "Rules/Keyed.antt",
    "Rules/StepRules.antt",
    "Rules/Wide.antt",
    "Starred.antt",
    "Steps.antt",
    "Tables.antt",
    "Terms.antt",
    "Tests.antt"
  ],
  "RattleLinuxDescriptors": [
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Checking.antt",
    "Proofs/Seen.antt",
    "Proofs/Steps.antt",
    "Proofs/Streams.antt",
    "Proofs/Unique.antt",
    "Streams.antt",
    "Table.antt"
  ],
  "RattleReordering": [
    "Early.antt",
    "Lib.antt",
    "Proofs.antt",
    "Proofs/Actions.antt",
    "Proofs/Basics.antt",
    "Proofs/Claims.antt",
    "Proofs/Paired.antt",
    "Proofs/Reordered.antt",
    "Proofs/Reports.antt",
    "Proofs/Retraced.antt",
    "Proofs/Trees.antt",
    "Reports.antt"
  ],
  "RattleLinuxHost": [
    "Attributes.antt",
    "Host.antt",
    "Lib.antt",
    "Lists.antt",
    "Loading.antt",
    "Messages.antt",
    "Parameters.antt",
    "Proofs.antt",
    "Queues.antt",
    "Statics.antt"
  ]
}


def logic_root_specs(repo, verdict):
    return {name: ("external/" + repo + "+call_table+call_table/src" if place is None
                   else "external/" + repo + "/" + place)
            for name, place in LOGIC_ROOTS if verdict or name != "RattleLinuxHost"}

# Immutable upstream Git source-tree manifests at Rattle 3237c1496.
# All seven src directory SHAs were independently reconstructed from their
# recursive Git object inventories. Bind every real .rt path and source ID
# (the non-code third-party license entries are not proof source selectors).
STD_SOURCE_TREES = {
    "core": "7906db6ad6762677cf55eb58eea144d6a8df29e9",
    "access": "9babe7a1a1621b126283e0e6c36d3e3be0a1f8b7",
    "alloc": "2a48234a50ff0807aff48d0fea2397136732c3be",
    "global": "5c42bf005ae774240b6f9355a668eebefbeac66b",
    "heap": "011891abaa86f38335ff342ae0ff54724da1f622",
    "os": "7361add6c477ebf3eaca3e7e4cbf85adef242fc1",
    "std": "faa651f841b589bae5880f258139ebc865a06023",
}
STD_SOURCE_PATHS = {
    "core": (
        "algebra.rt",
        "alloc.rt",
        "alloc/allocator.rt",
        "alloc/layout.rt",
        "alloc/zeros.rt",
        "any.rt",
        "any/name.rt",
        "any/outline.rt",
        "any/spelling.rt",
        "any/unknown.rt",
        "array.rt",
        "array/cloning.rt",
        "array/iter.rt",
        "array/steps.rt",
        "array/traits.rt",
        "array/tuples.rt",
        "cell.rt",
        "cell/keyed_cell.rt",
        "cell/lazy_cell.rt",
        "cell/once_cell.rt",
        "cell/plain_cell.rt",
        "cell/ref_cell.rt",
        "cell/ref_cell/object.rt",
        "cell/traits.rt",
        "char.rt",
        "char/ascii.rt",
        "char/convert.rt",
        "char/escape.rt",
        "char/escape/ascii.rt",
        "char/unicode.rt",
        "char/utf16.rt",
        "clone.rt",
        "cmp.rt",
        "cmp/blocks.rt",
        "cmp/empty.rt",
        "cmp/extremes.rt",
        "cmp/pointers.rt",
        "cmp/scalars.rt",
        "cmp/unique.rt",
        "convert.rt",
        "convert/fallible.rt",
        "convert/references.rt",
        "convert/references/objects.rt",
        "default.rt",
        "ffi.rt",
        "ffi/function.rt",
        "future.rt",
        "future/references.rt",
        "future/sources.rt",
        "hash.rt",
        "hash/build.rt",
        "hash/fold.rt",
        "hash/hasher.rt",
        "hash/sip.rt",
        "hint.rt",
        "intrinsics.rt",
        "iter.rt",
        "iter/accumulate.rt",
        "iter/collect.rt",
        "iter/counting.rt",
        "iter/ending.rt",
        "iter/extremes.rt",
        "iter/fallible.rt",
        "iter/filtering.rt",
        "iter/fused.rt",
        "iter/hints.rt",
        "iter/iterator.rt",
        "iter/joining.rt",
        "iter/mapping.rt",
        "iter/order.rt",
        "iter/parts.rt",
        "iter/sources.rt",
        "iter/step.rt",
        "iter/step/integers.rt",
        "iter/tally.rt",
        "iter/traits.rt",
        "iter/until.rt",
        "lang.rt",
        "lang/rust.rt",
        "lang/rust/blocks.rt",
        "lang/rust/bounds.rt",
        "lang/rust/functions.rt",
        "lang/rust/impls.rt",
        "lang/rust/integers.rt",
        "lang/rust/iterators.rt",
        "lang/rust/ranges.rt",
        "lang/rust/slices.rt",
        "lang/rust/traits.rt",
        "lib.rt",
        "macros.rt",
        "marker.rt",
        "mem.rt",
        "mem/bytes.rt",
        "mem/discriminant.rt",
        "mem/manually_drop.rt",
        "mem/maybe_uninit.rt",
        "mem/swapping.rt",
        "mem/unproved.rt",
        "num.rt",
        "num/bits.rt",
        "num/bytes.rt",
        "num/casts.rt",
        "num/constants.rt",
        "num/counting.rt",
        "num/direct.rt",
        "num/elementary.rt",
        "num/elementary/arc.rt",
        "num/elementary/common.rt",
        "num/elementary/double.rt",
        "num/elementary/exact.rt",
        "num/elementary/exp.rt",
        "num/elementary/faithful.rt",
        "num/elementary/faithful/exp.rt",
        "num/elementary/faithful/fitted.rt",
        "num/elementary/faithful/log.rt",
        "num/elementary/faithful/power.rt",
        "num/elementary/faithful/tanh.rt",
        "num/elementary/faithful/trig.rt",
        "num/elementary/faithful/vector.rt",
        "num/elementary/lanes.rt",
        "num/elementary/lanes/edges.rt",
        "num/elementary/lanes/estimates.rt",
        "num/elementary/lanes/estimates/angles.rt",
        "num/elementary/lanes/estimates/exp.rt",
        "num/elementary/lanes/estimates/log.rt",
        "num/elementary/lanes/exp.rt",
        "num/elementary/lanes/floats.rt",
        "num/elementary/lanes/four.rt",
        "num/elementary/lanes/log.rt",
        "num/elementary/lanes/pairs.rt",
        "num/elementary/lanes/trig.rt",
        "num/elementary/lanes/two.rt",
        "num/elementary/lanes/usual.rt",
        "num/elementary/lanes/waves.rt",
        "num/elementary/lanes/wide.rt",
        "num/elementary/log.rt",
        "num/elementary/narrow.rt",
        "num/elementary/narrow/arc.rt",
        "num/elementary/narrow/cube.rt",
        "num/elementary/narrow/exp.rt",
        "num/elementary/narrow/log.rt",
        "num/elementary/narrow/octave.rt",
        "num/elementary/narrow/power.rt",
        "num/elementary/narrow/refined.rt",
        "num/elementary/narrow/trig.rt",
        "num/elementary/nearest.rt",
        "num/elementary/nearest/angle.rt",
        "num/elementary/nearest/arc.rt",
        "num/elementary/nearest/curve.rt",
        "num/elementary/nearest/estimate.rt",
        "num/elementary/nearest/limbs.rt",
        "num/elementary/nearest/marks.rt",
        "num/elementary/nearest/refined.rt",
        "num/elementary/nearest/refined/compare.rt",
        "num/elementary/nearest/refined/estimate.rt",
        "num/elementary/nearest/refined/far.rt",
        "num/elementary/nearest/refined/fraction.rt",
        "num/elementary/nearest/refined/gap.rt",
        "num/elementary/nearest/refined/last.rt",
        "num/elementary/nearest/refined/narrow.rt",
        "num/elementary/nearest/refined/scaled.rt",
        "num/elementary/nearest/refined/search.rt",
        "num/elementary/nearest/roots.rt",
        "num/elementary/nearest/rough.rt",
        "num/elementary/nearest/search.rt",
        "num/elementary/nearest/series.rt",
        "num/elementary/nearest/sines.rt",
        "num/elementary/nearest/unwind.rt",
        "num/elementary/power.rt",
        "num/elementary/powi.rt",
        "num/elementary/quarter_turns.rt",
        "num/elementary/roots.rt",
        "num/elementary/tables.rt",
        "num/elementary/tables/angles.rt",
        "num/elementary/tables/arc.rt",
        "num/elementary/tables/cube.rt",
        "num/elementary/tables/exp.rt",
        "num/elementary/tables/log.rt",
        "num/elementary/tables/narrow_exp.rt",
        "num/elementary/tables/narrow_log.rt",
        "num/elementary/tables/narrow_power.rt",
        "num/elementary/tables/sine.rt",
        "num/elementary/trig.rt",
        "num/endian.rt",
        "num/float_parts.rt",
        "num/float_values.rt",
        "num/floats.rt",
        "num/limits.rt",
        "num/long.rt",
        "num/maybe_nan.rt",
        "num/nonzero.rt",
        "num/nonzero/casts.rt",
        "num/nonzero/signed.rt",
        "num/nonzero/unions.rt",
        "num/nonzero/unsigned.rt",
        "num/overflow.rt",
        "num/partial.rt",
        "num/primitive.rt",
        "num/remainder.rt",
        "num/signed.rt",
        "num/signed/arithmetic.rt",
        "num/signed/dividing.rt",
        "num/signed/mixed.rt",
        "num/signed/ones.rt",
        "num/signed/powers.rt",
        "num/signed/shifts.rt",
        "num/signed/signs.rt",
        "num/signed/unchecked.rt",
        "num/signed/within.rt",
        "num/unsigned.rt",
        "num/unsigned/arithmetic.rt",
        "num/unsigned/carrying.rt",
        "num/unsigned/dividing.rt",
        "num/unsigned/logarithms.rt",
        "num/unsigned/mixed.rt",
        "num/unsigned/ones.rt",
        "num/unsigned/places.rt",
        "num/unsigned/powers.rt",
        "num/unsigned/roots.rt",
        "num/unsigned/shifts.rt",
        "num/unsigned/unchecked.rt",
        "num/wide.rt",
        "num/wrappers.rt",
        "num/wrappers/borrowed.rt",
        "num/wrappers/methods.rt",
        "object.rt",
        "object/calls.rt",
        "object/guard.rt",
        "object/hidden.rt",
        "object/shim.rt",
        "object/tail.rt",
        "object/tail/cells.rt",
        "operations.rt",
        "ops.rt",
        "ops/add.rt",
        "ops/assign.rt",
        "ops/bits.rt",
        "ops/borrowed.rt",
        "ops/borrowed_bits.rt",
        "ops/bounds.rt",
        "ops/div.rt",
        "ops/flow.rt",
        "ops/forwarded.rt",
        "ops/index.rt",
        "ops/mul.rt",
        "ops/neg.rt",
        "ops/range.rt",
        "ops/rem.rt",
        "ops/shl.rt",
        "ops/shr.rt",
        "ops/sub.rt",
        "option.rt",
        "option/combine.rt",
        "option/deref.rt",
        "option/edit.rt",
        "option/expect.rt",
        "option/iter.rt",
        "option/slices.rt",
        "option/unchecked.rt",
        "panicking.rt",
        "patterns.rt",
        "prelude.rt",
        "process.rt",
        "ptr.rt",
        "ptr/accesses.rt",
        "ptr/addresses.rt",
        "ptr/bytes.rt",
        "ptr/casts.rt",
        "ptr/functions.rt",
        "ptr/non_null.rt",
        "ptr/references.rt",
        "ptr/unaligned.rt",
        "result.rt",
        "simd.rt",
        "simd/aliases.rt",
        "simd/assign.rt",
        "simd/blocks.rt",
        "simd/bytes.rt",
        "simd/casts.rt",
        "simd/cmp.rt",
        "simd/division.rt",
        "simd/elementary.rt",
        "simd/exact.rt",
        "simd/floats.rt",
        "simd/integers.rt",
        "simd/lanes.rt",
        "simd/mask.rt",
        "simd/memory.rt",
        "simd/moves.rt",
        "simd/num.rt",
        "simd/prelude.rt",
        "simd/shuffles.rt",
        "simd/vector.rt",
        "simd/views.rt",
        "slice.rt",
        "slice/arrays.rt",
        "slice/ascii.rt",
        "slice/ascii/runs.rt",
        "slice/back_chunks.rt",
        "slice/boundaries.rt",
        "slice/bounds.rt",
        "slice/comparing.rt",
        "slice/copying.rt",
        "slice/disjoint.rt",
        "slice/disjoint/keeping.rt",
        "slice/disjoint/lender.rt",
        "slice/disjoint/pairs.rt",
        "slice/disjoint/unproved.rt",
        "slice/edit.rt",
        "slice/ends.rt",
        "slice/index.rt",
        "slice/iter.rt",
        "slice/loading.rt",
        "slice/moves.rt",
        "slice/nested.rt",
        "slice/parts.rt",
        "slice/patterns.rt",
        "slice/picking.rt",
        "slice/places.rt",
        "slice/search.rt",
        "slice/shrinking.rt",
        "slice/slots.rt",
        "slice/sort.rt",
        "slice/sort/heap.rt",
        "slice/sort/insertion.rt",
        "slice/sort/merge.rt",
        "slice/sort/network.rt",
        "slice/sort/order.rt",
        "slice/sort/pivot.rt",
        "slice/sort/stable.rt",
        "slice/sort/unstable.rt",
        "slice/sortedness.rt",
        "slice/split.rt",
        "slice/split_mut.rt",
        "slice/traits.rt",
        "slice/views.rt",
        "slice/words.rt",
        "slot.rt",
        "str.rt",
        "str/chars.rt",
        "str/edges.rt",
        "str/encodings.rt",
        "str/ends.rt",
        "str/index.rt",
        "str/last_byte.rt",
        "str/lines.rt",
        "str/parse.rt",
        "str/parse/radix.rt",
        "str/parse/radix/wide.rt",
        "str/parse_bool.rt",
        "str/parse_float.rt",
        "str/parse_float/estimate.rt",
        "str/parse_float/exact.rt",
        "str/parse_float/format.rt",
        "str/parse_float/natural.rt",
        "str/parse_float/numeral.rt",
        "str/parse_float/powers.rt",
        "str/parse_float/tie.rt",
        "str/parts.rt",
        "str/parts/reverse.rt",
        "str/pattern.rt",
        "str/print_float.rt",
        "str/print_float/rounded.rt",
        "str/print_float/scaled.rt",
        "str/scanning.rt",
        "str/search.rt",
        "str/split.rt",
        "str/traits.rt",
        "str/utf8.rt",
        "str/utf8/automaton.rt",
        "str/whitespace.rt",
        "sync.rt",
        "sync/atomic.rt",
        "sync/atomic/plain.rt",
        "sync/atomic/updates.rt",
        "sync/keyed_once.rt",
        "sync/set_once.rt",
        "sync/take_once.rt",
        "task.rt",
        "task/handle.rt",
        "third_party.rt",
        "third_party/bisection.rt",
        "third_party/bisection/loops.rt",
        "third_party/memchr.rt",
        "third_party/memchr/two_way.rt",
        "third_party/unicode.rt",
        "third_party/unicode/marks.rt",
        "third_party/unicode/properties.rt",
        "third_party/unicode/tables.rt",
        "time.rt",
        "time/floats.rt",
        "time/operators.rt",
        "time/seconds.rt",
        "tuple.rt",
    ),
    "access": (
        "lib.rt",
    ),
    "alloc": (
        "alloc.rt",
        "alloc/by_layout.rt",
        "alloc/program.rt",
        "alloc/unproved.rt",
        "boxed.rt",
        "boxed/slice.rt",
        "boxed/text.rt",
        "intrinsics.rt",
        "lang.rt",
        "lang/rust.rt",
        "lang/rust/equality.rt",
        "lib.rt",
        "object.rt",
        "object/calls.rt",
        "object/iterators.rt",
        "object/unproved.rt",
        "pin.rt",
        "pin/futures.rt",
        "pin/object.rt",
        "slot.rt",
        "vec.rt",
        "vec/block.rt",
        "vec/bounds.rt",
        "vec/buffer.rt",
        "vec/copying.rt",
        "vec/drain.rt",
        "vec/editing.rt",
        "vec/extending.rt",
        "vec/fallible.rt",
        "vec/gap.rt",
        "vec/growing.rt",
        "vec/into_iter.rt",
        "vec/literal.rt",
        "vec/raw_parts.rt",
        "vec/removing.rt",
        "vec/replacing.rt",
        "vec/shifting.rt",
        "vec/slots.rt",
        "vec/unproved.rt",
        "vec/zeroed.rt",
    ),
    "global": (
        "lib.rt",
    ),
    "heap": (
        "abandoned.rt",
        "abandoned/visits.rt",
        "alloc.rt",
        "alloc/extending.rt",
        "alloc/growing.rt",
        "alloc/kept.rt",
        "alloc/lent.rt",
        "hints.rt",
        "lent.rt",
        "lib.rt",
        "local.rt",
        "local/ending.rt",
        "local/finding.rt",
        "local/zeros.rt",
        "mapping.rt",
        "page.rt",
        "page/remote.rt",
        "page/word.rt",
        "queue.rt",
        "recent.rt",
        "run.rt",
        "segment.rt",
        "segment/lending.rt",
        "shared.rt",
        "size.rt",
        "slots.rt",
        "stack.rt",
        "vacant.rt",
    ),
    "os": (
        "intrinsics.rt",
        "lib.rt",
        "lock.rt",
        "lock/queue.rt",
        "lock/word.rt",
        "semaphore.rt",
        "semaphore/count.rt",
        "thread_local.rt",
    ),
    "std": (
        "alloc.rt",
        "any.rt",
        "backtrace.rt",
        "borrow.rt",
        "borrow/cow.rt",
        "boxed.rt",
        "collections.rt",
        "collections/binary_heap.rt",
        "collections/binary_heap/drain.rt",
        "collections/binary_heap/methods.rt",
        "collections/binary_heap/sifting.rt",
        "collections/btree_map.rt",
        "collections/btree_map/block.rt",
        "collections/btree_map/building.rt",
        "collections/btree_map/by_key.rt",
        "collections/btree_map/by_position.rt",
        "collections/btree_map/cloning.rt",
        "collections/btree_map/edges.rt",
        "collections/btree_map/editing.rt",
        "collections/btree_map/entry.rt",
        "collections/btree_map/equality.rt",
        "collections/btree_map/extracting.rt",
        "collections/btree_map/fallible.rt",
        "collections/btree_map/iter.rt",
        "collections/btree_map/key_range.rt",
        "collections/btree_map/leaves.rt",
        "collections/btree_map/lending.rt",
        "collections/btree_map/merging.rt",
        "collections/btree_map/methods.rt",
        "collections/btree_map/node.rt",
        "collections/btree_map/position.rt",
        "collections/btree_map/ranges.rt",
        "collections/btree_map/raw.rt",
        "collections/btree_map/raw_entry.rt",
        "collections/btree_map/room.rt",
        "collections/btree_map/row.rt",
        "collections/btree_map/runs.rt",
        "collections/btree_map/search.rt",
        "collections/btree_map/shifting.rt",
        "collections/btree_map/sifting.rt",
        "collections/btree_map/sorted.rt",
        "collections/btree_map/walks.rt",
        "collections/btree_set.rt",
        "collections/btree_set/merge.rt",
        "collections/btree_set/methods.rt",
        "collections/focus.rt",
        "collections/halves.rt",
        "collections/hash_key.rt",
        "collections/hash_map.rt",
        "collections/hash_map/by_position.rt",
        "collections/hash_map/cloning.rt",
        "collections/hash_map/disjoint.rt",
        "collections/hash_map/entry.rt",
        "collections/hash_map/equality.rt",
        "collections/hash_map/growing.rt",
        "collections/hash_map/iter.rt",
        "collections/hash_map/lawful.rt",
        "collections/hash_map/lent.rt",
        "collections/hash_map/loose.rt",
        "collections/hash_map/map.rt",
        "collections/hash_map/methods.rt",
        "collections/hash_map/random_state.rt",
        "collections/hash_map/remains.rt",
        "collections/hash_map/sifting.rt",
        "collections/hash_map/slots.rt",
        "collections/hash_set.rt",
        "collections/hash_set/methods.rt",
        "collections/hash_table.rt",
        "collections/hash_table/block.rt",
        "collections/hash_table/cursor.rt",
        "collections/hash_table/growing.rt",
        "collections/hash_table/headed.rt",
        "collections/hash_table/probe.rt",
        "collections/hash_table/window.rt",
        "collections/linked_list.rt",
        "collections/linked_list/blocks.rt",
        "collections/linked_list/extracting.rt",
        "collections/linked_list/iter.rt",
        "collections/linked_list/traits.rt",
        "collections/ord_key.rt",
        "collections/set_operations.rt",
        "collections/vec_deque.rt",
        "collections/vec_deque/capacity.rt",
        "collections/vec_deque/drain.rt",
        "collections/vec_deque/editing.rt",
        "collections/vec_deque/extending.rt",
        "collections/vec_deque/iter.rt",
        "collections/vec_deque/ring.rt",
        "collections/vec_deque/search.rt",
        "env.rt",
        "env/strings.rt",
        "error.rt",
        "error/unproved.rt",
        "ffi.rt",
        "ffi/c_string.rt",
        "ffi/os_string.rt",
        "ffi/views.rt",
        "fmt.rt",
        "fmt/builders.rt",
        "fmt/derived.rt",
        "fmt/duration.rt",
        "fmt/eager.rt",
        "fmt/errors.rt",
        "fmt/float.rt",
        "fmt/float/plain.rt",
        "fmt/formatter.rt",
        "fmt/functions.rt",
        "fmt/integer.rt",
        "fmt/integer/exponent.rt",
        "fmt/integer/wide.rt",
        "fmt/iterators.rt",
        "fmt/numbers.rt",
        "fmt/packed.rt",
        "fmt/pieces.rt",
        "fmt/pointers.rt",
        "fmt/printing.rt",
        "fmt/quoted.rt",
        "fmt/slices.rt",
        "fmt/targets.rt",
        "fmt/text.rt",
        "fmt/values.rt",
        "fmt/wrappers.rt",
        "fs.rt",
        "fs/arguments.rt",
        "fs/attributes.rt",
        "fs/control.rt",
        "fs/create.rt",
        "fs/directory.rt",
        "fs/extended.rt",
        "fs/file.rt",
        "fs/file/access.rt",
        "fs/file/calls.rt",
        "fs/file/offsets.rt",
        "fs/file/other_calls.rt",
        "fs/file/permits.rt",
        "fs/file/shared.rt",
        "fs/links.rt",
        "fs/logged.rt",
        "fs/logged/stream.rt",
        "fs/logged/stream/access.rt",
        "fs/metadata.rt",
        "fs/options.rt",
        "fs/ownership.rt",
        "fs/path.rt",
        "fs/remove.rt",
        "fs/rename.rt",
        "fs/status.rt",
        "fs/system.rt",
        "fs/times.rt",
        "fs/tree.rt",
        "fs/working.rt",
        "guard.rt",
        "intrinsics.rt",
        "io.rt",
        "io/adapters.rt",
        "io/buf_read.rt",
        "io/buf_reader.rt",
        "io/buf_writer.rt",
        "io/cursor.rt",
        "io/error.rt",
        "io/error_kind.rt",
        "io/filling.rt",
        "io/input.rt",
        "io/messages.rt",
        "io/output.rt",
        "io/pipe.rt",
        "io/read.rt",
        "io/seek.rt",
        "io/session.rt",
        "io/shared_stream.rt",
        "io/streams.rt",
        "io/terminal.rt",
        "io/text.rt",
        "io/to_end.rt",
        "io/util.rt",
        "io/vectored.rt",
        "io/vectored/lists.rt",
        "io/vectored/slices.rt",
        "lang.rt",
        "lang/rust.rt",
        "lang/rust/borrow.rt",
        "lang/rust/by_name.rt",
        "lang/rust/collections.rt",
        "lang/rust/collections/binary_heap.rt",
        "lang/rust/collections/btree_map.rt",
        "lang/rust/collections/btree_set.rt",
        "lang/rust/collections/extremes.rt",
        "lang/rust/collections/hash_map.rt",
        "lang/rust/collections/hash_set.rt",
        "lang/rust/collections/queries.rt",
        "lang/rust/collections/set_operations.rt",
        "lang/rust/halves.rt",
        "lang/rust/lists.rt",
        "lang/rust/mixed.rt",
        "lang/rust/queues.rt",
        "lang/rust/sync.rt",
        "lang/rust/sync/condvar.rt",
        "lang/rust/sync/errors.rt",
        "lang/rust/sync/mpsc.rt",
        "lang/rust/sync/mpsc/channel.rt",
        "lang/rust/sync/mpsc/errors.rt",
        "lang/rust/sync/mpsc/signal.rt",
        "lang/rust/sync/mutex.rt",
        "lang/rust/sync/mutex/object.rt",
        "lang/rust/sync/rw_lock.rt",
        "lang/rust/sync/rw_lock/object.rt",
        "lang/rust/thread.rt",
        "lib.rt",
        "macros.rt",
        "net.rt",
        "net/dns.rt",
        "net/dns/exchange.rt",
        "net/dns/message.rt",
        "net/dns/settings.rt",
        "net/encoding.rt",
        "net/ip.rt",
        "net/ipv4.rt",
        "net/ipv6.rt",
        "net/lookup.rt",
        "net/parse.rt",
        "net/show.rt",
        "net/socket.rt",
        "net/socket/address.rt",
        "net/socket/options.rt",
        "net/socket_addr.rt",
        "net/tcp.rt",
        "net/udp.rt",
        "net/unaligned.rt",
        "object.rt",
        "object/cells.rt",
        "object/streams.rt",
        "object/text.rt",
        "object/unproved.rt",
        "os.rt",
        "os/fd.rt",
        "os/fd/files.rt",
        "os/fd/owned.rt",
        "os/linux.rt",
        "os/linux/fs.rt",
        "os/linux/net.rt",
        "os/raw.rt",
        "os/unix.rt",
        "os/unix/net.rt",
        "os/unix/net/address.rt",
        "panic.rt",
        "panic/hook.rt",
        "panic/location.rt",
        "path.rt",
        "path/boxed.rt",
        "path/buffer.rt",
        "path/components.rt",
        "path/cow.rt",
        "path/key.rt",
        "path/queries.rt",
        "path/shared.rt",
        "pin.rt",
        "prelude.rt",
        "process.rt",
        "rc.rt",
        "rc/counts.rt",
        "rc/object.rt",
        "rc/object/counts.rt",
        "rc/object/counts/unproved.rt",
        "rc/raw.rt",
        "rc/weak.rt",
        "rt.rt",
        "rt/expect.rt",
        "shared.rt",
        "shared/weak.rt",
        "signal.rt",
        "slice.rt",
        "slice/cached_keys.rt",
        "slice/copies.rt",
        "slice/sort.rt",
        "slot.rt",
        "string.rt",
        "string/decoding.rt",
        "string/drain.rt",
        "string/editing.rt",
        "string/from_str.rt",
        "string/splicing.rt",
        "string/unproved.rt",
        "sync.rt",
        "sync/arc.rt",
        "sync/arc/adding.rt",
        "sync/arc/counts.rt",
        "sync/arc/object.rt",
        "sync/arc/object/counts.rt",
        "sync/arc/object/counts/unproved.rt",
        "sync/arc/object/forms.rt",
        "sync/arc/raw.rt",
        "sync/arc/weak.rt",
        "sync/barrier.rt",
        "sync/futex.rt",
        "sync/keyed_mutex.rt",
        "sync/lazy_lock.rt",
        "sync/mutex.rt",
        "sync/mutex/at_once.rt",
        "sync/mutex/condvar.rt",
        "sync/mutex/object.rt",
        "sync/once.rt",
        "sync/once_lock.rt",
        "sync/promise.rt",
        "sync/rw_lock.rt",
        "sync/rw_lock/guards.rt",
        "sync/rw_lock/object.rt",
        "sync/tails.rt",
        "targets.rt",
        "task.rt",
        "task/raw.rt",
        "third_party.rt",
        "third_party/digits.rt",
        "third_party/digits/decimal.rt",
        "third_party/equivalent.rt",
        "third_party/equivalent/traits.rt",
        "third_party/llvm_libc.rt",
        "third_party/llvm_libc/error_texts.rt",
        "third_party/parker.rt",
        "third_party/parker/token.rt",
        "thread.rt",
        "thread/builder.rt",
        "thread/current.rt",
        "thread/ending.rt",
        "thread/local_key.rt",
        "thread/orphans.rt",
        "thread/parallelism.rt",
        "thread/scoped.rt",
        "thread/scoped/deferred.rt",
        "thread/scoped/handle.rt",
        "thread/sleeping.rt",
        "time.rt",
        "time/clock.rt",
        "time/instant.rt",
        "time/system.rt",
        "vec.rt",
        "vec/reusing.rt",
    ),
}
# Exact named AnTT inventory independently derived from the same pinned
# seven upstream crate trees (contracts: specs, lemmas, proof Impls;
# shared theorem: proof files). Digest sorted compact JSON rows of
# flag, selector and crate-relative path separated by a tab, as in the
# independently sourced provider V4 inventory, not from observed aquery.
STD_NAMED = {
    "access": {
        "contracts": {
            "count": 8,
            "sha256": "735463e514171b0d97eeeb01281c5a946f7b0dd5dae3651ff1ee93ff5ad54e4e"
        },
        "theorem": {
            "count": 0,
            "sha256": "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
        }
    },
    "alloc": {
        "contracts": {
            "count": 37,
            "sha256": "78b0349954c7a5381336446cf1cbe3b88b272cec966ad2a791d4eb63f85dbe2b"
        },
        "theorem": {
            "count": 75,
            "sha256": "7ab44aef259e2eacb7ac90a9e6ae7f8db28682e910266c71815952ce7ed28158"
        }
    },
    "core": {
        "contracts": {
            "count": 335,
            "sha256": "e2ecdc89e20c2d6d53bd551f1d175f2dfbeb4fa0422b61b6d9af87d40f7dbb03"
        },
        "theorem": {
            "count": 641,
            "sha256": "fadbeba2ef46cc374e0f24ca901d1a23818a8632c7536238a9c0f52d258a6e03"
        }
    },
    "global": {
        "contracts": {
            "count": 3,
            "sha256": "48d867db917eaafa191e9c1d5f091c3ff61e9cbe2ae7c5255de84f6b8eb3a97a"
        },
        "theorem": {
            "count": 1,
            "sha256": "9de0aae2e93732b0a84e97673b263c69e1f8f878e584f2620bca32f25e3e59b5"
        }
    },
    "heap": {
        "contracts": {
            "count": 28,
            "sha256": "4a115408685940458547e27d20103c83b87e970849f8e2e38e371f683218309d"
        },
        "theorem": {
            "count": 125,
            "sha256": "93b4292e3a16894bd68c14eaf0765923cce8639597229b4bb8ccbb1bdf95a244"
        }
    },
    "os": {
        "contracts": {
            "count": 32,
            "sha256": "d051eb8b973a27bf06f35cc33fc48aad69473a7c18373639f04107ada1feb88b"
        },
        "theorem": {
            "count": 33,
            "sha256": "d906a2749704eb50affae389a0209a6cc224c06d61b68db08b85bd056ecbcaad"
        }
    },
    "std": {
        "contracts": {
            "count": 137,
            "sha256": "d1522412a14997ba07c181a24644e92d2addf46008c53bc6b53524b80da1f6c8"
        },
        "theorem": {
            "count": 401,
            "sha256": "a6466dd69e50c2b639960473ba4c8e546862fde9456d4aab56bd9d7191716515"
        }
    }
}
STD_CRATES = frozenset(("core", "access", "alloc", "global", "heap", "os", "std"))

def require_pinned_named_inventory(role, category, prefix, words):
    rows = []
    for arg in words:
        name, sep, path = arg.partition("=")
        require(sep and path.startswith(prefix) and path.endswith(".antt"),
                "wrong pinned standard named selector: " + role + "/" + category)
        relative = path.removeprefix(prefix)
        if category == "contracts" and relative.startswith("specs/"):
            expected = relative.removeprefix("specs/")
        elif category == "contracts" and relative.startswith("lemmas/"):
            expected = "Lemmas/" + relative.removeprefix("lemmas/")
        elif category == "contracts" and (relative == "proofs/Impls.antt"
                                             or relative.startswith("proofs/Impls/")):
            expected = "../" + relative
        elif category == "theorem" and relative.startswith("proofs/"):
            expected = relative.removeprefix("proofs/")
        else:
            raise AssertionError("wrong pinned standard named selector: " + role + "/" + category)
        require(name == expected, "wrong pinned standard named selector: " + role + "/" + category)
        rows.append("\t".join(("--antt", name, relative)))
    expected = STD_NAMED[role][category]
    digest = hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    require(len(rows) == len(set(rows)) == expected["count"] and digest == expected["sha256"],
            "wrong exact pinned standard named inventory: " + role + "/" + category)
    return {"count": len(rows), "sha256": digest}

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

STD_DIRECT = {
    "core": (), "access": ("core", "os"), "alloc": ("core", "global"),
    "global": ("core",), "heap": ("core", "access", "os"), "os": ("core",),
    "std": ("core", "access", "alloc", "global", "heap", "os"),
}
# Existing explicit exclusions in the immutable pinned std BUILD files.
# These are not new token axioms, nor a claim of full standard proof.
STD_UNPROVED = {
    "core": ("any-outline-unproved", "mem-unproved", "object-unproved",
             "slice-disjoint-unproved"),
    "alloc": ("alloc-unproved", "object-unproved", "vec-unproved"),
    "std": ("error-unproved", "object-unproved", "rc-object-counts-unproved",
            "string-unproved", "sync-arc-object-counts-unproved"),
}
STD_CONST_EVAL = frozenset(("alloc", "heap", "std"))
# These extra proof selection/shortcut modes are never used by the
# pinned checked crate steps or linked conditional executable.
PROOF_SHORTCUTS = ("--only", "--trial", "--no-callees", "--records", "--mir")
# The immutable standard library may have pre-existing target conditions.
# For the scoped token/crypto/TLS/program roots, all BUILD selectors remain defaults.
SCOPED_CONDITIONS = ("--feature", "--env", "--edition", "--no-debug-assertions", "--processor")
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
    linux_hash, linux_hash_id = producer("linux_logic.hashes", REPO + r"//bazel:linux_logic", "Action")
    core, core_id = producer("checked_logic", REPO + r"//bazel:checked_logic", "RattleLogic")
    core_hash, core_hash_id = producer("logic.hashes", REPO + r"//bazel:logic", "Action")
    compiler_hash, compiler_hash_id = producer("compiler_logic.hashes",
        REPO + r"//bazel:compiler_logic", "Action")
    stated_hash, stated_hash_id = producer("stated_logic.hashes",
        REPO + r"//bazel:stated_logic", "Action")
    require(linux_hash_id in graph.inputs(linux) and core_id in graph.inputs(linux)
            and core_hash_id in graph.inputs(core) and core_hash_id in graph.inputs(linux_hash)
            and stated_hash_id in graph.inputs(core_hash)
            and compiler_hash_id in graph.inputs(stated_hash),
            "detached checked logic or hash producer")
    records = {name: graph.describe(action, identifier) for name, action, identifier in (
        ("linux_logic", linux, linux_id), ("linux_hash", linux_hash, linux_hash_id),
        ("core_logic", core, core_id), ("core_hash", core_hash, core_hash_id),
        ("stated_hash", stated_hash, stated_hash_id), ("compiler_hash", compiler_hash, compiler_hash_id))}
    checked = {}
    compiler = None
    logic_chain = {}
    module_repos = {}
    direct_interfaces = {
        "fang_tls_openssl": ("core", "std"),
        "fang_crypto": ("core", "fang_tls_openssl", "std"),
        "fang_api_auth": ("core", "fang_crypto", "fang_tls_openssl", "std"),
        "fang_api_auth.tests": ("core", "fang_crypto", "fang_tls_openssl", "std"),
        "token_test_harness.crate": ("core", "fang_api_auth.tests", "std"),
        "consumer.crate": ("core", "fang_api_auth", "std"),
        **STD_DIRECT,
    }
    direct_contracts = {
        "fang_tls_openssl": set(),
        "fang_crypto": {"fang_tls_openssl"},
        "fang_api_auth": {"fang_crypto", "fang_tls_openssl"},
        "fang_api_auth.tests": {"fang_crypto", "fang_tls_openssl"},
        "token_test_harness.crate": {"fang_api_auth.tests"},
        "consumer.crate": {"fang_api_auth"},
    }
    typed_contracts = {
        **direct_contracts,
        "fang_api_auth": {"fang_crypto", "fang_tls_openssl"},
        "token_test_harness.crate": {"fang_api_auth.tests", "fang_crypto", "fang_tls_openssl"},
        "consumer.crate": {"fang_api_auth", "fang_crypto", "fang_tls_openssl"},
    }

    def std_below(crate):
        result = set(STD_DIRECT[crate])
        for direct in STD_DIRECT[crate]:
            result.update(std_below(direct))
        return result

    def expected_contracts(role, name, step):
        if step == "typing":
            return STD_CRATES | typed_contracts[role]
        # At this exact pin every scoped nonstandard library reads all
        # standard contracts plus its direct external contracts; only its
        # shared or linked-test theorem reads its own contracts/records.
        result = STD_CRATES | direct_contracts[role]
        if step == "theorem" and (role != "fang_api_auth.tests" or name.endswith(".linked-theorem")):
            result = result | {role}
        return result

    def expected_location(role, action, identifier, suffix, mnemonic):
        owner = graph.owner(action)
        repository = Path(compiler[0]).parent.name
        if role in STD_CRATES:
            expected_owner = "@@" + repository + "//library/" + role + ":" + role
            folder = directory / "external" / repository / "library" / role
        elif role == target + ".crate" or (
                target == "token_test_harness" and role in ("fang_api_auth", "fang_api_auth.tests")):
            expected_owner = "//:" + role
            folder = directory
        else:
            require(role in ("fang_tls_openssl", "fang_crypto", "fang_api_auth"),
                    "unexpected scoped producer crate")
            matched = re.fullmatch(r"@@?(" + re.escape(role) + r"(?:[+~][^/]*)?)//:" + re.escape(role), owner)
            require(matched is not None, "wrong canonical scoped external module")
            repo = matched.group(1)
            require(module_repos.setdefault(role, repo) == repo, "different canonical module repository")
            expected_owner = "@@" + repo + "//:" + role
            folder = directory / "external" / repo
        normalized = "@@" + owner.lstrip("@") if owner.startswith("@") else owner
        require(normalized == expected_owner and action["mnemonic"] == mnemonic
                and graph.path(identifier) == str(folder / (role + suffix))
                and output_producers.get(identifier) == [action],
                "wrong exact scoped producer identity/location")
        return folder

    def source_inventory(role, action, root):
        source_ids = {i for i in graph.inputs(action) if graph.path(i).endswith(".rt")}
        if role in STD_CRATES:
            # Do not let a coordinated deletion from interface/body/theorem
            # graphs masquerade as an internally consistent pinned crate.
            prefix = str(Path(root).parent) + "/"
            paths = [prefix + rel for rel in STD_SOURCE_PATHS[role]]
            require(len(paths) == len(set(paths)) and root in paths,
                    "wrong immutable standard source manifest")
            require(source_ids == {declared(action, path, source=True) for path in paths},
                    "wrong pinned standard crate source inventory")
        else:
            if role == "token_test_harness.crate":
                paths = {root, str(Path(root).with_name("protocol.rt"))}
            elif role == "consumer.crate":
                paths = {root}
            else:
                prefix = root.removesuffix("src/lib.rt")
                suffixes = (("src/lib.rt", "src/crypto.rt", "src/ffi.rt") if role == "fang_tls_openssl" else
                    ("src/lib.rt", "src/policy.rt") if role == "fang_crypto" else
                    ("src/lib.rt", "src/policy.rt", "src/tests.rt"))
                paths = {prefix + path for path in suffixes}
            require(source_ids == {declared(action, path, source=True) for path in paths},
                    "wrong exact scoped crate source inventory")
        return sorted(source_ids)

    interface_records = {}
    standard_contract_records = {}

    def selected_interface(role, identifier, action=None):
        interface = output_producers.get(identifier, [])
        require(len(interface) == 1 and interface[0]["mnemonic"] == "RattleInterface",
                "unbound interface producer")
        action = interface[0] if action is None else action
        require(interface == [action], "wrong exact interface producer")
        if identifier in interface_records:
            require(Path(interface_records[identifier]["output"]).name == role + ".rti",
                    "competing exact interface role")
            return interface_records[identifier]
        folder = expected_location(role, action, identifier, ".rti", "RattleInterface")
        path = graph.path(identifier)
        argv = graph.command(action)
        paired = str(folder / (role + ".rtc"))
        ids = path_ids.get(paired, [])
        require(len(ids) == 1 and output_producers.get(ids[0]) == [action]
                and {int(i) for i in action["outputIds"]} == {identifier, ids[0]}
                and flag_value(argv, "--output") == path
                and flag_value(argv, "--codegen-output") == paired
                and argv[0] == compiler[0] and compiler[1] in graph.inputs(action)
                and argv[1] == "interface" and flag_value(argv, "--crate-name") == role.split(".")[0]
                and argv.count("--tests") == int(role == "fang_api_auth.tests")
                and not any(arg.startswith("--tests=") for arg in argv)
                and not forbidden(argv, ["--unproved", "--unproved-module", "--sliced",
                    "--fallback", "--no-fallback", "--axiom", "--if-io-tests", "--baseline",
                    "--checked-logic", "--logic-hashes", "--logic", "--contracts", "--bodies"])
                and not forbidden(argv, PROOF_SHORTCUTS)
                and (role in STD_CRATES or not forbidden(argv, SCOPED_CONDITIONS)),
                "wrong selected exact interface command")
        if role in STD_CRATES:
            require(flag_value(argv, "--library-crates") == role,
                    "wrong exact pinned standard interface library name")
        else:
            require(not forbidden(argv, ["--library-crates"]), "unexpected scoped interface library selector")
        if role in STD_CRATES:
            root = "external/" + Path(compiler[0]).parent.name + "/library/" + role + "/src/lib.rt"
        elif role == "token_test_harness.crate":
            root = TARGETS[target].format(rattle=Path(compiler[0]).parent.name)
        elif role == "consumer.crate":
            root = "main.rt"
        else:
            root = ("external/" + module_repos[role] + "/" if role in module_repos else "") + "src/lib.rt"
        require(argv[-1] == root and argv.count(root) == 1
                and identifier not in graph.inputs(action) and ids[0] not in graph.inputs(action),
                "wrong selected exact interface source/output role")
        src_ids = source_inventory(role, action, root)
        expected_direct = direct_interfaces[role]
        selected = values(argv, "--interface")
        codegen = values(argv, "--codegen-interface")
        require([Path(word).name.removesuffix(".rti") for word in selected] == list(expected_direct),
                "wrong exact ordered dependency interface inventory")
        selected_ids, paired_ids = [], []
        for expected, word in zip(expected_direct, selected):
            iid = declared(action, word)
            dependency = selected_interface(expected, iid)
            selected_ids.append(iid)
            paired_ids.append(dependency["codegen_output_id"])
        require(codegen == [graph.path(i) for i in paired_ids],
                "wrong exact ordered dependency codegen inventory")
        for flag, extension, selected_words, actual_ids, own in (
                ("--interface", ".rti", selected, selected_ids, path),
                ("--codegen-interface", ".rtc", codegen, paired_ids, paired)):
            words = [(i, arg) for i, arg in enumerate(argv) if arg.endswith(extension) and arg != own]
            require([arg for _, arg in words] == selected_words
                    and all(i and argv[i-1] == flag for i, _ in words)
                    and len(actual_ids) == len(set(actual_ids))
                    and set(actual_ids) == {i for i in graph.inputs(action) if graph.path(i).endswith(extension)}
                    and argv.count(own) == 1,
                    "bare, repeated or detached exact dependency interface")
        require_environment(action, MALLOC_ENV, "wrong exact selected interface environment")
        entry = graph.describe(action, identifier)
        entry.update(codegen_output_id=ids[0], exact_source_ids=src_ids,
                     direct_interface_ids=selected_ids, declared_codegen_ids=paired_ids,
                     arguments_sha256=hashlib.sha256(json.dumps(argv, separators=(",", ":")).encode()).hexdigest())
        interface_records[identifier] = entry
        return entry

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
                                         "--if-io-tests", "--sliced", "--baseline"])
                and not forbidden(argv, (*PROOF_SHORTCUTS, *SCOPED_CONDITIONS)),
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
            maker = compiler_producers[0]
            build_source = "external/" + repository + "/build/rattle"
            build_input = declared(maker, build_source, source=True)
            # Bazel 9.3.1 GenRuleBase prepends its exact built-in setup
            # artifact to cmd = "cp $< $@" (Rattle pinned //:bootstrapped).
            setup = "external/bazel_tools/tools/genrule/genrule-setup.sh"
            setup_id = declared(maker, setup, source=True)
            exact_copy = ["/bin/bash", "-c", "source " + setup + "; cp " + build_source + " " + executable]
            require(graph.command(maker) == exact_copy, "wrong exact bootstrapped compiler copy command")
            require(graph.inputs(maker) == {build_input, setup_id}
                    and [int(i) for i in maker["outputIds"]] == [eid]
                    and path_ids[executable] == [eid] and eid not in graph.inputs(maker),
                    "wrong complete bootstrapped compiler input/output closure")
            require_environment(maker, GENRULE_ENV, "wrong exact bootstrapped compiler environment")
            record = graph.describe(maker, eid)
            record["checked_inputs"] = {build_source: build_input, setup: setup_id}
            record["arguments_sha256"] = hashlib.sha256(json.dumps(exact_copy, separators=(",", ":")).encode()).hexdigest()
            records["bootstrapped_compiler"] = record
            validate_logic_chain(repository)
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
        require_environment(action, MALLOC_ENV, "wrong exact selected proof environment")
        outputs = [graph.path(i) for i in action["outputIds"]]
        primary = graph.path(identifier)
        sides = (".below", ".records", ".layouts") if step == "contracts" else (".axioms",) if step == "verdict" else ()
        expected_outputs = {primary, primary + ".cache", *(primary + side for side in sides)}
        require(len(outputs) == len(expected_outputs) and set(outputs) == expected_outputs,
                "wrong complete selected proof output inventory")
        for output in outputs:
            ids = path_ids.get(output, [])
            require(len(ids) == 1 and output_producers.get(ids[0]) == [action]
                    and ids[0] not in graph.inputs(action),
                    "wrong exact selected proof output identity or producer")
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
        # _prover_action adds logic.sources to every crate step as well
        # as the checked-logic producer. Identify those exact declared
        # AnTT source IDs from that producer, not by a broad suffix or
        # directory exclusion. They are distinct from crate named specs.
        selected_logic = logic_chain[step == "verdict"]
        logic_sources = selected_logic["sources"]
        require(values(argv, "--logic") == selected_logic["roots"],
                "wrong exact named logic root selection")
        require(logic_sources <= graph.inputs(action), "detached exact checked logical sources")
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
        role = name.rsplit(".", 1)[0]
        if step != "verdict":
            require(not forbidden(argv, ["--bodies", "--image"])
                    and not any(arg.endswith(".rtb") for arg in argv)
                    and not any(graph.path(i).endswith(".rtb") for i in graph.inputs(action)),
                    "unexpected body/image in scoped proof")
        if step in ("contracts", "theorem", "typing"):
            expected_roles = expected_contracts(role, name, step)
            require({Path(path).name.removesuffix(".contracts") for path in names}
                    == expected_roles and len(names) == len(expected_roles),
                    "wrong exact contract closure")
        if step == "contracts":
            standard = flag_value(argv, "--library-crates").split(",")
            require(len(standard) == len(STD_CRATES) and set(standard) == STD_CRATES,
                    "wrong exact standard library selection")
        else:
            require(not forbidden(argv, ["--library-crates"]), "unexpected standard-library selector")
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
            contract_role = Path(path).name.removesuffix(".contracts")
            expected_location(contract_role, producers[0], cid, ".contracts", "RattleContracts")
            cargv = graph.command(producers[0])
            require(cargv[0] == compiler[0] and compiler[1] in graph.inputs(producers[0])
                    and cargv[1] == "contracts" and flag_value(cargv, "--output") == path
                    and flag_value(cargv, "--crate-name") == contract_role.split(".")[0]
                    and graph.flag_input(producers[0], cargv, "--checked-logic", core_id) == graph.path(core_id)
                    and graph.flag_input(producers[0], cargv, "--logic-hashes", core_hash_id) == graph.path(core_hash_id)
                    and values(cargv, "--logic") == logic_chain[False]["roots"]
                    and logic_chain[False]["sources"] <= graph.inputs(producers[0])
                    and not forbidden(cargv, ["--unproved", "--unproved-module", "--sliced", "--axiom",
                                             "--if-io-tests", "--fallback", "--no-fallback"])
                    and not forbidden(cargv, PROOF_SHORTCUTS)
                    and {graph.path(i) for i in producers[0]["outputIds"]}
                    == {path, path + ".cache", path + ".below", path + ".records", path + ".layouts"},
                    "wrong actual contract producer command or outputs")
            if contract_role in STD_CRATES and cid not in standard_contract_records:
                ca = producers[0]
                require_environment(ca, MALLOC_ENV, "wrong exact pinned standard contract environment")
                root = ("external/" + Path(compiler[0]).parent.name + "/library/"
                        + contract_role + "/src/lib.rt")
                require(flag_value(cargv, "--untracked") == root and cargv[-2:] == ["--untracked", root],
                        "wrong exact pinned standard contract source root")
                src_ids = source_inventory(contract_role, ca, root)
                expected_libs = std_below(contract_role) | {contract_role}
                lib_names = flag_value(cargv, "--library-crates").split(",")
                require(set(lib_names) == expected_libs and len(lib_names) == len(expected_libs),
                        "wrong pinned standard contract library selection")
                c_direct = STD_DIRECT[contract_role]
                c_ifaces = values(cargv, "--interface")
                c_ids, c_layouts = [], []
                require([Path(word).name.removesuffix(".rti") for word in c_ifaces] == list(c_direct),
                        "wrong pinned standard contract direct interfaces")
                for dependency, word in zip(c_direct, c_ifaces):
                    iid = declared(ca, word)
                    c_ids.append(iid)
                    c_layouts.append(selected_interface(dependency, iid)["codegen_output_id"])
                if contract_role not in STD_CONST_EVAL:
                    c_layouts = []
                for flag, extension, selected_ids in (("--interface", ".rti", c_ids),
                        ("--codegen-interface", ".rtc", c_layouts)):
                    scanned = [(i, word) for i, word in enumerate(cargv) if word.endswith(extension)]
                    expected_words = [graph.path(i) for i in selected_ids]
                    require(values(cargv, flag) == expected_words
                            and [word for _, word in scanned] == expected_words
                            and all(i and cargv[i-1] == flag for i, _ in scanned)
                            and set(selected_ids) == {i for i in graph.inputs(ca) if graph.path(i).endswith(extension)},
                            "wrong pinned standard contract selected interfaces")
                dependencies = values(cargv, "--contracts")
                scanned = [(i, word) for i, word in enumerate(cargv)
                           if word.endswith(".contracts") and word != path]
                require([word for _, word in scanned] == dependencies
                        and all(i and cargv[i-1] == "--contracts" for i, _ in scanned)
                        and {Path(word).name.removesuffix(".contracts") for word in dependencies}
                        == std_below(contract_role) and len(dependencies) == len(std_below(contract_role))
                        and cargv.count(path) == 1 and cid not in graph.inputs(ca),
                        "wrong exact pinned standard contract dependency closure")
                dep_ids, below_ids = set(), set()
                for word in dependencies:
                    dep_id = declared(ca, word)
                    claims = output_producers.get(dep_id, [])
                    require(len(claims) == 1, "wrong pinned standard contract dependency producer")
                    dep_role = Path(word).name.removesuffix(".contracts")
                    expected_location(dep_role, claims[0], dep_id, ".contracts", "RattleContracts")
                    below = declared(ca, word + ".below")
                    require(output_producers.get(below) == claims, "wrong pinned standard contract below producer")
                    dep_ids.add(dep_id)
                    below_ids.add(below)
                require(dep_ids == {i for i in graph.inputs(ca) if graph.path(i).endswith(".contracts")}
                        and below_ids == {i for i in graph.inputs(ca) if ".contracts." in Path(graph.path(i)).name}
                        and not any(".contracts." in Path(w).name for w in cargv),
                        "wrong pinned standard contract declared side closure")
                ant = values(cargv, "--antt")
                ant_words = [(i, word) for i, word in enumerate(cargv) if word.endswith(".antt")]
                prefix = str(Path(root).parents[1]) + "/"
                require(not values(cargv, "--spec") and len(ant) == len(set(ant))
                        and [word for _, word in ant_words] == ant
                        and all(i and cargv[i-1] == "--antt" and "=" in word and
                                word.split("=", 1)[1].startswith((prefix+"specs/", prefix+"lemmas/", prefix+"proofs/"))
                                for i, word in ant_words)
                        and {declared(ca, word.split("=", 1)[1], source=True) for word in ant}
                        == {i for i in graph.inputs(ca) if graph.path(i).endswith(".antt")} - logic_chain[False]["sources"],
                        "wrong pinned standard contract named sources")
                named_summary = require_pinned_named_inventory(contract_role, "contracts", prefix, ant)
                standard_entry = graph.describe(ca, cid)
                standard_entry.update(exact_named_antt=named_summary, exact_source_ids=src_ids, direct_interface_ids=c_ids,
                    contract_input_ids=sorted(dep_ids), contract_side_ids=sorted(below_ids),
                    arguments_sha256=hashlib.sha256(json.dumps(cargv, separators=(",", ":")).encode()).hexdigest())
                standard_contract_records[cid] = standard_entry
                records[contract_role + ".contracts"] = standard_entry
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

        if step in ("contracts", "theorem"):
            ordered = values(argv, "--interface")
            require([Path(path).name.removesuffix(".rti") for path in ordered]
                    == list(direct_interfaces[role])
                    and not values(argv, "--codegen-interface"),
                    "wrong exact ordered direct proof interfaces")
            for dependency, path in zip(direct_interfaces[role], ordered):
                selected_interface(dependency, interfaces[path]["id"])
        else:
            require(not interfaces, "unexpected scoped noncrate interface input")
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
            return ".contracts." in Path(path).name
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
                     checked_inputs={}, checked_contract_side_inputs=selected_sides,
                     checked_logic_source_ids=sorted(logic_sources))
        if step == "contracts":
            side_outputs = {}
            for suffix in (".below", ".records", ".layouts"):
                path = graph.path(identifier) + suffix
                ids = path_ids.get(path, [])
                require(len(ids) == 1 and outputs.count(path) == 1
                        and output_producers.get(ids[0]) == [action],
                        "missing or detached contracts side output")
                side_outputs[path] = ids[0]
            require(set(outputs) == {graph.path(identifier), graph.path(identifier) + ".cache",
                                       *side_outputs.keys()},
                    "unexpected scoped contracts output")
            entry["same_producer_contract_side_outputs"] = side_outputs
        else:
            expected_outputs = {graph.path(identifier), graph.path(identifier) + ".cache"}
            if step == "verdict":
                expected_outputs.add(graph.path(identifier) + ".axioms")
            require(set(outputs) == expected_outputs, "unexpected scoped proof output")
        records[name] = entry
        checked[name] = (action, identifier, argv)
        return argv

    def source(name, path, root=False):
        action, _, argv = checked[name]
        identifier = declared(action, path, source=True)
        if root:
            require(flag_value(argv, "--untracked") == path and argv[-2:] == ["--untracked", path],
                    "wrong crate root")
            records[name]["exact_source_ids"] = source_inventory(name.rsplit(".", 1)[0], action, path)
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
        selected = {declared(action, path, source=True) for path in (*antt, *specs)}
        logic_sources = set(records[name]["checked_logic_source_ids"])
        require(not selected.intersection(logic_sources)
                and selected == ({i for i in graph.inputs(action)
                                  if graph.path(i).endswith(".antt")} - logic_sources),
                "declared proof/spec input is unselected")

    def linked(name, other):
        action, _, argv = checked[name]
        _, identifier, _ = checked[other]
        path = graph.input_for_argument(action, argv, identifier)
        i = argv.index(path)
        require(i > 1 and not argv[i - 1].startswith("--"), "wrong positional proof/typing input")
        if name.endswith(".typing"):
            require(argv[-1] == path and {i for i in graph.inputs(action)
                    if graph.path(i).endswith((".theorem", ".typing", ".linked-theorem"))} == {identifier},
                    "wrong shared typing theorem source")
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


    def shared(prefix, crate, owner, root, extra_sources=(), specs=(), proofs=()):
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
        named_files(cn, antt=specs)
        named_files(tn, antt=proofs)
        named_files(yn)
        local_contract(tn, cn, True)
        linked(yn, tn)
        return cn, tn, yn

    def dependency_interface(prefix, crate, owner, root, extra_sources, consumers, tests=False):
        action, identifier = producer(prefix + ".rti", owner, "RattleInterface")
        entry = dict(selected_interface(prefix, identifier, action))
        argv = graph.command(action)
        require(flag_value(argv, "--crate-name") == crate and argv[-1] == root
                and argv.count("--tests") == int(tests), "wrong scoped dependency interface")
        entry["checked_inputs"] = {source: declared(action, source, source=True)
                                   for source in (root, *extra_sources)}
        records[prefix + ".rti"] = entry
        for name in consumers:
            require(records[name]["interfaces"].get(entry["output"], {}).get("id") == identifier,
                    "selected proof omitted dependency interface")

    def external_root(module, crate):
        owner = EXTERNAL.format(re.escape(module), re.escape(crate))
        _, identifier = producer(crate + ".theorem", owner, "RattleTheorem")
        path = Path(graph.path(identifier))
        require(path.parent.parent == directory / "external"
                and re.fullmatch(re.escape(module) + r"(?:[+~][^/]*)?", path.parent.name),
                "external dependency does not use exact repository root")
        return owner, "external/" + path.parent.name + "/"

    tls_owner, tls_root = external_root("fang_tls_openssl", "fang_tls_openssl")
    crypto_owner, crypto_root = external_root("fang_crypto", "fang_crypto")
    tls_sources = (tls_root + "src/crypto.rt", tls_root + "src/ffi.rt")
    crypto_sources = (crypto_root + "src/policy.rt",)
    tls_c, tls_t, tls_y = shared("fang_tls_openssl", "fang_tls_openssl",
                                 tls_owner, tls_root + "src/lib.rt", tls_sources)
    crypto_c, crypto_t, crypto_y = shared(
        "fang_crypto", "fang_crypto", crypto_owner, crypto_root + "src/lib.rt",
        crypto_sources, proofs=(crypto_root + "proofs/Lib.antt",))
    dependency_interface("fang_tls_openssl", "fang_tls_openssl", tls_owner,
                         tls_root + "src/lib.rt", tls_sources, (crypto_c, crypto_t))
    local_contract(crypto_c, tls_c, False)
    local_contract(crypto_t, tls_c, False)
    typing_contract(crypto_y, tls_c)

    if target == "token_test_harness":
        module_owner, module_root = r"//:fang_api_auth", ""
    else:
        module_owner, module_root = external_root("fang_api_auth", "fang_api_auth")
    auth_sources = tuple(module_root + "src/" + name for name in
                         ("policy.rt", "tests.rt"))
    auth_c, auth_t, auth_y = shared(
        "fang_api_auth", "fang_api_auth", module_owner, module_root + "src/lib.rt",
        auth_sources, specs=(module_root + "specs/Lib.antt",),
        proofs=(module_root + "proofs/Lib.antt",))
    dependency_interface("fang_crypto", "fang_crypto", crypto_owner, crypto_root + "src/lib.rt",
                         crypto_sources, (auth_c, auth_t))
    dependency_interface("fang_tls_openssl", "fang_tls_openssl", tls_owner,
                         tls_root + "src/lib.rt", tls_sources, (auth_c, auth_t))
    for dependency in (crypto_c, tls_c):
        local_contract(auth_c, dependency, False)
        local_contract(auth_t, dependency, False)
        typing_contract(auth_y, dependency)

    if target == "token_test_harness":
        test_c, tcid = producer("fang_api_auth.tests.contracts", r"//:fang_api_auth\.tests", "RattleContracts")
        test_t, ttid = producer("fang_api_auth.tests.theorem", r"//:fang_api_auth\.tests", "RattleTheorem")
        test_l, tlid = producer("fang_api_auth.tests.linked-theorem", r"//:fang_api_auth\.tests", "RattleTheorem")
        tc, tt, tl = "fang_api_auth.tests.contracts", "fang_api_auth.tests.theorem", "fang_api_auth.tests.linked-theorem"
        for name, action, identifier, step in ((tc, test_c, tcid, "contracts"),
                                               (tt, test_t, ttid, "theorem"),
                                               (tl, test_l, tlid, "theorem")):
            checked_action(name, action, identifier, step, "fang_api_auth", tests=True)
            source(name, "src/lib.rt", root=True)
            for path in auth_sources:
                source(name, path)
            for dependency in (crypto_c, tls_c):
                local_contract(name, dependency, False)
        for interface_name in ("fang_crypto.rti", "fang_tls_openssl.rti"):
            direct_interface = records[interface_name]
            for name in (tc, tt, tl):
                require(records[name]["interfaces"].get(direct_interface["output"], {}).get("id")
                        == direct_interface["artifact_id"],
                        "selected native tests omitted dependency interface")
        named_files(tc, antt=("specs/Lib.antt",))
        named_files(tt, antt=("proofs/Lib.antt",), specs=("specs/Lib.antt",))
        named_files(tl, antt=("proofs/Lib.antt",))
        local_contract(tl, tc, True)
        own_test_contracts = graph.path(tcid)
        unlinked_inputs = {graph.path(i) for i in graph.inputs(test_t)}
        require(not any(own_test_contracts + suffix in unlinked_inputs
                        for suffix in ("", ".below", ".records", ".layouts")),
                "unlinked tests consume their own generated contracts")
        direct, linked_auth = tc, tl
    else:
        direct, linked_auth = auth_c, auth_y

    own_root = TARGETS[target].format(rattle=Path(compiler[0]).parent.name)
    own_sources = ((str(Path(own_root).with_name("protocol.rt")),)
                   if target == "token_test_harness" else ())
    own_c, own_t, own_y = shared(target + ".crate", target,
                                 r"//:" + re.escape(target) + r"\.crate", own_root, own_sources)
    for dependency in (direct,):
        local_contract(own_c, dependency, False)
        local_contract(own_t, dependency, False)
    for dependency in (direct, crypto_c, tls_c):
        typing_contract(own_y, dependency)
    if target == "token_test_harness":
        dependency_interface("fang_api_auth.tests", "fang_api_auth", r"//:fang_api_auth\.tests", "src/lib.rt",
                             auth_sources, (own_c, own_t), tests=True)
    else:
        dependency_interface("fang_api_auth", "fang_api_auth", module_owner, module_root + "src/lib.rt",
                             auth_sources, (own_c, own_t))

    argv = checked_action(target + ".verdict", verdict, verdict_id, "verdict", target)
    vn = target + ".verdict"
    named_files(vn)
    for dependency in (linked_auth, tls_y, crypto_y, own_y):
        linked(vn, dependency)
    # Pinned verdict consumes the theorem/typing files as positional
    # arguments (no flag), not via a free-floating path. Verify the whole
    # selected positional set and its producer identities, including std.
    positional = [(i, arg) for i, arg in enumerate(argv)
                  if arg.endswith((".theorem", ".linked-theorem", ".typing"))]
    require(len(positional) == len({path for _, path in positional})
            and all(i and not argv[i - 1].startswith("--") for i, _ in positional),
            "repeated or wrongly selected verdict theorem input")
    typed_ids = set()
    for _, path in positional:
        tid = declared(verdict, path)
        owners = output_producers.get(tid, [])
        mnemonic = "RattleTyping" if path.endswith(".typing") else "RattleTheorem"
        require(len(owners) == 1 and owners[0]["mnemonic"] == mnemonic,
                "unbound verdict theorem producer")
        typed_ids.add(tid)
    require(typed_ids == {i for i in graph.inputs(verdict)
                          if graph.path(i).endswith((".theorem", ".linked-theorem", ".typing"))},
            "unselected verdict theorem input")
    records[vn]["positional_theorem_inputs"] = sorted(typed_ids)

    # The pinned #440 consumer and native harness are normal nonbaseline
    # conditional executables, so _hints includes every transitive body.
    # Bind complete actual body selectors and the exact theorem/typing
    # proof set, not just the presence of a handful of local producers.
    proof_roles = STD_CRATES | {"fang_tls_openssl", "fang_crypto", target + ".crate",
        "fang_api_auth.tests" if target == "token_test_harness" else "fang_api_auth"}
    expected_proof_names = {
        role + (".theorem" if role in STD_CRATES else
                ".linked-theorem" if role == "fang_api_auth.tests" else ".typing")
        for role in proof_roles}
    require({Path(graph.path(i)).name for i in typed_ids} == expected_proof_names
            and len(typed_ids) == len(expected_proof_names),
            "wrong exact conditional theorem closure")
    body_words = values(argv, "--bodies")
    scanned_bodies = [(i, word) for i, word in enumerate(argv) if word.endswith(".rtb")]
    require([word for _, word in scanned_bodies] == body_words
            and all(i and argv[i-1] == "--bodies" for i, _ in scanned_bodies)
            and len(body_words) == len(set(body_words)),
            "bare, repeated or wrong conditional bodies selector")
    body_ids = {declared(verdict, word) for word in body_words}
    require(body_ids == {i for i in graph.inputs(verdict) if graph.path(i).endswith(".rtb")}
            and {Path(graph.path(i)).name.removesuffix(".rtb") for i in body_ids} == proof_roles
            and len(body_ids) == len(proof_roles),
            "wrong exact conditional bodies closure")

    def crate_root(role):
        if role in STD_CRATES:
            return ("external/" + Path(compiler[0]).parent.name + "/library/" +
                    role + "/src/lib.rt")
        if role == target + ".crate":
            return own_root
        return ("external/" + module_repos[role] + "/" if role in module_repos else "") + "src/lib.rt"

    bodies_by_role = {}
    for body_id in body_ids:
        path = graph.path(body_id)
        role = Path(path).name.removesuffix(".rtb")
        claims = output_producers.get(body_id, [])
        require(len(claims) == 1, "wrong conditional body producer")
        action = claims[0]
        folder = expected_location(role, action, body_id, ".rtb", "RattleBodies")
        words = graph.command(action)
        export_path = str(folder / (role + ".rtg"))
        export_ids = path_ids.get(export_path, [])
        require(len(export_ids) == 1 and output_producers.get(export_ids[0]) == [action]
                and {int(i) for i in action["outputIds"]} == {body_id, export_ids[0]}
                and words[0] == compiler[0] and compiler[1] in graph.inputs(action)
                and words[1] == "bodies" and flag_value(words, "--crate-name") == role.split(".")[0]
                and flag_value(words, "--output") == path and flag_value(words, "--export-output") == export_path
                and words.count("--tests") == int(role == "fang_api_auth.tests")
                and not any(w.startswith("--tests=") for w in words)
                and not forbidden(words, ["--unproved", "--unproved-module", "--sliced", "--axiom", "--fallback",
                    "--no-fallback", "--if-io-tests", "--baseline", "--checked-logic", "--logic-hashes",
                    "--logic", "--contracts", "--antt", "--spec", "--untracked", "--bodies", "--image"])
                and not forbidden(words, PROOF_SHORTCUTS)
                and (role in STD_CRATES or not forbidden(words, SCOPED_CONDITIONS)),
                "wrong selected conditional body command")
        if role in STD_CRATES:
            require(flag_value(words, "--library-crates") == role,
                    "wrong exact pinned standard body library name")
        else:
            require(not forbidden(words, ["--library-crates"]), "unexpected scoped body library selector")
        root = crate_root(role)
        require(words[-1] == root and words.count(root) == 1,
                "wrong exact conditional body root")
        src_ids = source_inventory(role, action, root)
        direct = direct_interfaces[role]
        direct_words = values(words, "--interface")
        codegen_words = values(words, "--codegen-interface")
        require([Path(word).name.removesuffix(".rti") for word in direct_words] == list(direct),
                "wrong exact conditional body interfaces")
        selected_ids, paired_ids = [], []
        for dependency, word in zip(direct, direct_words):
            iid = declared(action, word)
            selected_ids.append(iid)
            paired_ids.append(selected_interface(dependency, iid)["codegen_output_id"])
        require(codegen_words == [graph.path(i) for i in paired_ids],
                "wrong exact conditional body codegen interfaces")
        for flag, extension, selected_words, actual_ids in (("--interface", ".rti", direct_words, selected_ids),
                ("--codegen-interface", ".rtc", codegen_words, paired_ids)):
            scanned = [(i, word) for i, word in enumerate(words) if word.endswith(extension)]
            require([word for _, word in scanned] == selected_words
                    and all(i and words[i-1] == flag for i, _ in scanned)
                    and set(actual_ids) == {i for i in graph.inputs(action) if graph.path(i).endswith(extension)}
                    and len(actual_ids) == len(set(actual_ids)),
                    "detached or wrong conditional body interfaces")
        # No private contracts, proof or other body may sneak into this
        # compilation step. All dependency codegen is through the exact
        # checked paired interface producer.
        require(not any(".contracts" in Path(graph.path(i)).name
                        or graph.path(i).endswith((".theorem", ".typing", ".linked-theorem", ".rtb"))
                        for i in graph.inputs(action)), "unexpected proof/body input in body producer")
        proof_name = role + (".linked-theorem" if role == "fang_api_auth.tests" else ".theorem")
        if proof_name in records:
            require(src_ids == records[proof_name]["exact_source_ids"],
                    "conditional body differs from source-proved crate")
        if role in STD_CRATES:
            require(role + ".contracts" in records
                    and src_ids == records[role + ".contracts"]["exact_source_ids"]
                    and selected_ids == records[role + ".contracts"]["direct_interface_ids"],
                    "standard body differs from contract source or interface closure")
        require_environment(action, MALLOC_ENV, "wrong exact selected body environment")
        entry = graph.describe(action, body_id)
        entry.update(export_id=export_ids[0], exact_source_ids=src_ids, direct_interface_ids=selected_ids,
                     codegen_interface_ids=paired_ids,
                     arguments_sha256=hashlib.sha256(json.dumps(words, separators=(",", ":")).encode()).hexdigest())
        records[role + ".rtb"] = entry
        bodies_by_role[role] = entry
    records[vn]["conditional_body_ids"] = sorted(body_ids)

    # The seven immutable Rattle standard libraries use their actual
    # sliced theorem and the pinned pre-existing unproved-module lists.
    # Scope is the linked conditional program, not a universal proof of
    # those libraries; reject any added omission or substitute producer.
    for proof_id in typed_ids:
        path = graph.path(proof_id)
        leaf = Path(path).name
        role = leaf.rsplit(".", 1)[0]
        claims = output_producers.get(proof_id, [])
        require(len(claims) == 1, "wrong exact conditional proof producer")
        action = claims[0]
        if role not in STD_CRATES:
            require(leaf in records and records[leaf]["artifact_id"] == proof_id,
                    "wrong exact scoped conditional proof")
            continue
        expected_location(role, action, proof_id, ".theorem", "RattleTheorem")
        require_environment(action, MALLOC_ENV, "wrong exact pinned standard theorem environment")
        words = graph.command(action)
        require(words[0] == compiler[0] and compiler[1] in graph.inputs(action)
                and words[1] == "theorem" and flag_value(words, "--crate-name") == role
                and flag_value(words, "--output") == path
                and {graph.path(i) for i in action["outputIds"]} == {path, path + ".cache"}
                and words.count("--sliced") == 1 and not any(w.startswith("--sliced=") for w in words)
                and sorted(values(words, "--unproved-module")) == sorted(STD_UNPROVED.get(role, ()))
                and not forbidden(words, ["--unproved", "--if-io-tests", "--axiom", "--fallback",
                                          "--no-fallback", "--baseline", "--tests", "--bodies", "--image"])
                and not forbidden(words, PROOF_SHORTCUTS)
                # crate_words includes the standard library's own name
                # for every step; only contracts additionally list the
                # libraries below it. The theorem's own value is valid.
                and flag_value(words, "--library-crates") == role
                and graph.flag_input(action, words, "--checked-logic", core_id) == graph.path(core_id)
                and graph.flag_input(action, words, "--logic-hashes", core_hash_id) == graph.path(core_hash_id)
                and values(words, "--logic") == logic_chain[False]["roots"]
                and logic_chain[False]["sources"] <= graph.inputs(action),
                "wrong exact pinned standard-library theorem")
        root = crate_root(role)
        require(flag_value(words, "--untracked") == root and words[-2:] == ["--untracked", root]
                and source_inventory(role, action, root) == bodies_by_role[role]["exact_source_ids"],
                "detached standard-library source or body producer")
        direct = direct_interfaces[role]
        direct_words = values(words, "--interface")
        require([Path(word).name.removesuffix(".rti") for word in direct_words] == list(direct),
                "wrong ordered pinned standard theorem interfaces")
        direct_ids, paired_ids = [], []
        for dependency, word in zip(direct, direct_words):
            iid = declared(action, word)
            direct_ids.append(iid)
            paired_ids.append(selected_interface(dependency, iid)["codegen_output_id"])
        if role not in STD_CONST_EVAL:
            paired_ids = []
        require(values(words, "--codegen-interface") == [graph.path(i) for i in paired_ids],
                "wrong exact pinned standard theorem codegen interfaces")
        for flag, extension, selected_ids in (("--interface", ".rti", direct_ids),
                ("--codegen-interface", ".rtc", paired_ids)):
            scanned = [(i, word) for i, word in enumerate(words) if word.endswith(extension)]
            require([word for _, word in scanned] == [graph.path(i) for i in selected_ids]
                    and all(i and words[i-1] == flag for i, _ in scanned)
                    and set(selected_ids) == {i for i in graph.inputs(action) if graph.path(i).endswith(extension)},
                    "detached pinned standard theorem interface")
        require(direct_ids == bodies_by_role[role]["direct_interface_ids"],
                "standard proof/body direct interfaces disagree")
        selected_contracts = values(words, "--contracts")
        require({Path(word).name.removesuffix(".contracts") for word in selected_contracts}
                == std_below(role) | {role} and len(selected_contracts) == len(std_below(role)) + 1,
                "wrong exact pinned standard theorem contract closure")
        scanned_contracts = [(i, word) for i, word in enumerate(words) if word.endswith(".contracts")]
        require([word for _, word in scanned_contracts] == selected_contracts
                and all(i and words[i-1] == "--contracts" for i, _ in scanned_contracts),
                "wrong pinned standard contract selection")
        selected_ids, side_ids = set(), set()
        for word in selected_contracts:
            contract_id = declared(action, word)
            selected_ids.add(contract_id)
            claims = output_producers.get(contract_id, [])
            require(len(claims) == 1, "wrong pinned standard contract producer")
            owner_role = Path(word).name.removesuffix(".contracts")
            cp = claims[0]
            expected_location(owner_role, cp, contract_id, ".contracts", "RattleContracts")
            for suffix in ((".below", ".records") if owner_role == role else (".below",)):
                sid = declared(action, word + suffix)
                require(output_producers.get(sid) == [cp], "wrong pinned standard contract side producer")
                side_ids.add(sid)
        require(selected_ids == {i for i in graph.inputs(action) if graph.path(i).endswith(".contracts")}
                and side_ids == {i for i in graph.inputs(action) if ".contracts." in Path(graph.path(i)).name}
                and not any(".contracts." in Path(w).name for w in words),
                "unselected pinned standard contract side")
        # Bind every actual named AnTT proof file distinctly from logical
        # library sources, including nested proof paths in the pin.
        selected_ant = values(words, "--antt")
        require(not values(words, "--spec") and len(selected_ant) == len(set(selected_ant))
                and all("=" in w and w.split("=", 1)[1].startswith(str(Path(root).parents[1]) + "/proofs/")
                        and w.split("=", 1)[1].endswith(".antt") for w in selected_ant),
                "wrong pinned standard named proof sources")
        scanned_ant = [(i, word) for i, word in enumerate(words) if word.endswith(".antt")]
        require([word for _, word in scanned_ant] == selected_ant
                and all(i and words[i-1] == "--antt" for i, _ in scanned_ant)
                and {declared(action, word.split("=", 1)[1], source=True) for word in selected_ant}
                == {i for i in graph.inputs(action) if graph.path(i).endswith(".antt")} - logic_chain[False]["sources"],
                "detached pinned standard named proof sources")
        named_summary = require_pinned_named_inventory(role, "theorem", str(Path(root).parents[1]) + "/", selected_ant)
        entry = graph.describe(action, proof_id)
        entry.update(exact_named_antt=named_summary, exact_source_ids=bodies_by_role[role]["exact_source_ids"],
                     direct_interface_ids=direct_ids, contract_input_ids=sorted(selected_ids),
                     contract_side_ids=sorted(side_ids), pinned_sliced=True,
                     pinned_unproved_modules=sorted(STD_UNPROVED.get(role, ())),
                     arguments_sha256=hashlib.sha256(json.dumps(words, separators=(",", ":")).encode()).hexdigest())
        records[leaf] = entry

    # Finally the exact executable built by the fixture is the pinned
    # publish copy of this verdict, not any sibling executable or image.
    publish, publish_id = producer(target, "//:" + target, "RattlePublish")
    publish_path = graph.path(publish_id)
    publish_argv = graph.command(publish)
    require(publish_path == str(directory / target)
            and {int(i) for i in publish["outputIds"]} == {publish_id}
            and graph.inputs(publish) == {verdict_id}
            and publish_argv == ["/bin/bash", "-c", 'cp "$1" "$2"', "", graph.path(verdict_id), publish_path],
            "publish detached from exact conditional verdict")
    require_environment(publish, {}, "wrong exact conditional publisher environment")
    records["published_executable"] = graph.describe(publish, publish_id)
    records["published_executable"]["arguments_sha256"] = hashlib.sha256(json.dumps(publish_argv, separators=(",", ":")).encode()).hexdigest()
    records[vn]["exact_output_ids"] = {graph.path(i): int(i) for i in verdict["outputIds"]}
    records["published_executable"]["verdict_input_id"] = verdict_id

    image_path = flag_value(argv, "--image")
    require(image_path == str(directory / (target + "_image")), "wrong conditional image path")
    image_id = declared(verdict, image_path)
    images = output_producers.get(image_id, [])
    require(len(images) == 1 and graph.owner(images[0]) == "//:" + target + "_image"
            and images[0]["mnemonic"] == "Rustc"
            and graph.input_for_argument(verdict, argv, image_id) == image_path,
            "wrong exact conditional image producer/input")
    records["image"] = graph.describe(images[0], image_id)
    records[vn]["checked_inputs"][image_path] = image_id
    ledger_path = graph.path(verdict_id) + ".axioms"
    ledger_action, ledger_id = producer(target + ".verdict.axioms", "//:" + target, "RattleVerdict")
    require(ledger_action is verdict and graph.path(ledger_id) == ledger_path,
            "wrong exact ledger producer")
    records["conditional_ledger"] = graph.describe(ledger_action, ledger_id)
    require(ledger.name == target + ".verdict.axioms" and ledger.is_file() and not ledger.is_symlink(),
            "missing or wrong real verdict ledger")
    # Keep the canonical ten headers. A malformed, indented or additional
    # axiom header must not escape matching. The pinned ledger includes
    # explanatory type/declaration text for each existing foreign symbol.
    foreign = ledger_headers(ledger.read_text(encoding="utf-8"))
    return {"head": head, "provider": provider, "target": target,
            "compiler": {"path": compiler[0], "artifact_id": compiler[1]},
            "producer_records": records,
            "interface_producer_records": [interface_records[i] for i in sorted(interface_records)],
            "ledger": {"path": ledger_path, "imports": foreign,
             "sha256": hashlib.sha256(ledger.read_bytes()).hexdigest()},
            "explicit_no_fallback": True, "unproved_or_sliced_flags": False}


# Canonical retained file (not the compiler's console `note:` message):
# exact actual historical consumer cat at old 337b2b74, job158643943662,
# and the same pinned compiler and unchanged ten foreign declarations.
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
    ]
]

def ledger_headers(text):
    lines = [line for line in text.splitlines() if line.strip()]
    require(len(lines) == 1 + 3 * len(AXIOMS) + len(LEDGER_FOOTER)
            and lines[0] == LEDGER_HEADER and lines[-2:] == LEDGER_FOOTER,
            "conditional ledger header, footer or line count mismatch")
    blocks = [lines[i:i+3] for i in range(1, len(lines)-2, 3)]
    require(sorted(blocks) == sorted(LEDGER_BLOCKS)
            and sorted(block[0].split(",")[0].removeprefix("axiom ") for block in blocks) == AXIOMS,
            "conditional ledger declaration or type mismatch")
    return sorted(block[0] for block in blocks)


def controls(value, provider, target, ledger, head):
    graph = Graph(value)
    baseline = verify(value, provider, target, ledger, head)
    passed = []

    def action_index(filename):
        return next(i for i, action in enumerate(graph.actions)
                    if any(Path(graph.path(identifier)).name == filename
                           for identifier in action.get("outputIds", [])))

    def reject(name, bad, expected=None):
        try:
            verify(bad, provider, target, ledger, head)
        except AssertionError as reason:
            if expected is not None:
                require(str(reason) == expected, "wrong negative reason: " + name)
            passed.append(name)
        else:
            raise AssertionError("checker accepted " + name)

    def args_change(index, change):
        bad = copy.deepcopy(value)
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
        bad["depSetOfFiles"].append({"id": new_set, "directArtifactIds": sorted(actual)})
        bad["actions"][index]["inputDepSetIds"] = [new_set]
        return bad

    def remove_selector(args, param):
        i = args.index(param)
        del args[i - 1:i + 1]

    def combined_change(index, edit_words, edit_ids):
        bad = inputs_change(index, edit_ids)
        action = bad["actions"][index]
        action["arguments"] = graph.command(graph.actions[index])
        action["paramFiles"] = []
        edit_words(action["arguments"])
        return bad

    def unique_input(index, path):
        ids = [i for i in graph.inputs(graph.actions[index]) if graph.path(i) == path]
        require(len(ids) == 1, "missing actual control input")
        return ids[0]

    verdict_index = action_index(target + ".verdict")
    theorem_index = action_index("fang_api_auth.theorem")
    contracts_index = action_index("fang_api_auth.contracts")
    typing_index = action_index("fang_api_auth.typing")
    for option in ("--fallback=always", "--unproved-module", "--unproved", "--no-fallback=false",
                   "--if-io-tests", "--sliced", "--axiom", "--logic-hashes"):
        rejected = [option, "decoy"] if option in ("--unproved-module", "--axiom", "--logic-hashes") else [option]
        reject("insert-verdict-" + option, args_change(verdict_index,
               lambda a, r=rejected: a.extend(r)))
    for option in ("--unproved", "--unproved=decoy", "--if-io-tests", "--if-io-tests=decoy",
                   "--axiom", "--fallback", "--no-fallback"):
        reject("insert-theorem-" + option, args_change(theorem_index, lambda a, o=option: a.append(o)))
    # Prohibit both bare and equals forms of each actual proof shortcut
    # in both a scoped theorem and a pinned standard theorem.
    std_theorem_index = action_index("core.theorem")
    for option in PROOF_SHORTCUTS:
        for form in (option, option + "=decoy"):
            reject("scoped-theorem-shortcut-" + form, args_change(theorem_index,
                   lambda a, o=form: a.__setitem__(slice(-2,-2), [o])),
                   "wrong selected proof command: fang_api_auth.theorem")
            reject("standard-theorem-shortcut-" + form, args_change(std_theorem_index,
                   lambda a, o=form: a.__setitem__(slice(-2,-2), [o])),
                   "wrong exact pinned standard-library theorem")
    for flag in SCOPED_CONDITIONS:
        for form in ((flag, "decoy"), (flag + "=decoy",)):
            reject("scoped-theorem-condition-" + form[0], args_change(theorem_index,
                   lambda a, f=form: a.__setitem__(slice(-2,-2), list(f))),
                   "wrong selected proof command: fang_api_auth.theorem")
    for filename in (target + "_image", target + ".crate.typing", "checked_linux_logic",
                     "linux_logic.hashes", "fang_api_auth.theorem", "fang_crypto.typing",
                     "fang_tls_openssl.typing"):
        bad = copy.deepcopy(value)
        del bad["actions"][action_index(filename)]
        reject("missing-producer-" + filename, bad)
    for index,name in ((verdict_index,"verdict"), (typing_index,"auth-typing"), (theorem_index,"auth-theorem")):
        reject("detached-inputs-" + name, inputs_change(index, lambda ids: ids.clear()))
    reject("wrong-axiom-scope", args_change(verdict_index,
           lambda a: a.__setitem__(a.index("--axiom") + 1, "fang_tls_openssl::ffi::*")))
    reject("wrong-verdict-crate", args_change(verdict_index,
           lambda a: a.__setitem__(a.index("--crate-name") + 1, "decoy")))
    primary = baseline["producer_records"]["fang_api_auth.contracts"]
    own_path, own_id = primary["output"], primary["artifact_id"]
    for name,change in (("bare", lambda a: a.append(own_path)),
                        ("selected", lambda a: a.extend(["--contracts", own_path])),
                        ("repeated", lambda a: a.extend(["--output", own_path])),
                        ("wrong-role", lambda a: a.__setitem__(a.index("--output"), "--contracts"))):
        reject("own-contract-output-" + name, args_change(contracts_index, change))
    reject("own-contract-output-as-input", inputs_change(contracts_index, lambda ids: ids.add(own_id)),
           "wrong exact selected proof output identity or producer")
    argv = graph.command(graph.actions[theorem_index])
    crypto = baseline["producer_records"]["fang_crypto.contracts"]
    cp = crypto["output"]
    tls_contract_path = baseline["producer_records"]["fang_tls_openssl.contracts"]["output"]
    require(own_path in argv and cp in argv and tls_contract_path in argv,
            "missing expected actual token contracts selectors")
    for path in (own_path, cp, tls_contract_path):
        reject("bare-contract-" + Path(path).name, args_change(theorem_index,
               lambda a, p=path: a.pop(a.index(p)-1)), "bare, repeated or incorrectly selected contracts")
        reject("unselected-contract-input-" + Path(path).name, args_change(theorem_index,
               lambda a, p=path: remove_selector(a,p)), "wrong exact contract closure")
    reject("extra-unapproved-contract-word", args_change(theorem_index, lambda a: a.append("external/unselected.contracts")),
           "bare, repeated or incorrectly selected contracts")
    for suffix in (".below", ".records", ".layouts"):
        side = primary["same_producer_contract_side_outputs"][own_path + suffix]
        bad = copy.deepcopy(value)
        bad["actions"][contracts_index]["outputIds"] = [
            i for i in bad["actions"][contracts_index]["outputIds"] if int(i) != side]
        reject("missing-local-side-producer-" + suffix, bad, "wrong complete selected proof output inventory")
    for suffix in (".below", ".records"):
        path = own_path + suffix
        sid = primary["same_producer_contract_side_outputs"][path]
        reject("detached-local-side-input-" + suffix, inputs_change(theorem_index, lambda ids, s=sid: ids.remove(s)),
               "detached or ambiguous declared input: " + path)
    crypto_sides = crypto["same_producer_contract_side_outputs"]
    layout_path = cp + ".layouts"
    reject("detached-typed-crypto-layout", inputs_change(typing_index, lambda ids: ids.remove(crypto_sides[layout_path])),
           "detached or ambiguous declared input: " + layout_path)
    reject("extra-typed-crypto-below", inputs_change(typing_index, lambda ids: ids.add(crypto_sides[cp + ".below"])),
           "unexpected or unselected contracts side input")
    reject("extra-theorem-layout", inputs_change(theorem_index,
           lambda ids: ids.add(primary["same_producer_contract_side_outputs"][own_path + ".layouts"])),
           "unexpected or unselected contracts side input")
    reject("bare-theorem-side-argument", args_change(theorem_index, lambda a: a.append(own_path + ".below")),
           "contracts side artifact used as argument")
    # Consistent selector+input omissions used to escape the generic
    # bijection. Use a real standard contract and its real same-producer
    # side ID, not an invented path. TLS is now an actual direct
    # dependency, so cover both a duplicated valid direct selector and
    # a distinct, real but unselected downstream program contract.
    core_path = next(p for p in values(argv, "--contracts") if Path(p).name == "core.contracts")
    core_contract = unique_input(theorem_index, core_path)
    core_side = unique_input(theorem_index, core_path + ".below")
    reject("omit-real-standard-contract-and-side", combined_change(theorem_index,
        lambda a: remove_selector(a, core_path),
        lambda ids: ids.difference_update((core_contract, core_side))), "wrong exact contract closure")
    tls = baseline["producer_records"]["fang_tls_openssl.contracts"]
    tls_path, tls_id = tls["output"], tls["artifact_id"]
    tls_side = tls["same_producer_contract_side_outputs"][tls_path + ".below"]
    require(tls_path in values(argv, "--contracts")
            and {tls_id, tls_side} <= graph.inputs(graph.actions[theorem_index]),
            "missing actual direct TLS contract control")
    reject("duplicate-real-direct-TLS-contract", combined_change(theorem_index,
        lambda a: a.__setitem__(slice(-2,-2), ["--contracts", tls_path]),
        lambda ids: ids.update((tls_id,tls_side))), "bare, repeated or incorrectly selected contracts")
    downstream = baseline["producer_records"][target + ".crate.contracts"]
    downstream_path, downstream_id = downstream["output"], downstream["artifact_id"]
    downstream_side = downstream["same_producer_contract_side_outputs"][downstream_path + ".below"]
    require(downstream_path not in values(argv, "--contracts")
            and not {downstream_id, downstream_side}.intersection(graph.inputs(graph.actions[theorem_index])),
            "wrong actual unselected downstream program contract control")
    reject("add-real-but-unselected-program-contract-and-side", combined_change(theorem_index,
        lambda a: a.__setitem__(slice(-2,-2), ["--contracts", downstream_path]),
        lambda ids: ids.update((downstream_id,downstream_side))), "wrong exact contract closure")
    cache = next(i for i in graph.artifacts if graph.path(i) == own_path + ".cache")
    reject("unexpected-real-contract-cache-as-input", inputs_change(theorem_index, lambda ids: ids.add(cache)),
           "unexpected or unselected contracts side input")
    reject("unexpected-contract-cache-as-selector", args_change(theorem_index, lambda a: a.append(own_path + ".cache")),
           "contracts side artifact used as argument")

    # An additional private output also cannot be invented on the real
    # producer and then consumed, even if its ID/producer are coherent.
    bad = inputs_change(theorem_index, lambda ids: ids.add(max(graph.artifacts) + 1))
    other_id = max(graph.artifacts) + 1
    other_fragment = max(graph.fragments) + 1
    cache_fragment = graph.fragments[int(graph.artifacts[cache]["pathFragmentId"])]
    bad["pathFragments"].append({**cache_fragment, "id": other_fragment,
                                "label": Path(own_path + ".other").name})
    bad["artifacts"].append({"id": other_id, "pathFragmentId": other_fragment})
    bad["actions"][contracts_index]["outputIds"].append(other_id)
    reject("invented-produced-contract-other-side", bad, "wrong complete selected proof output inventory")

    compiler = baseline["producer_records"]["bootstrapped_compiler"]
    compiler_id = compiler["artifact_id"]
    compiler_index = next(i for i, action in enumerate(graph.actions)
                          if compiler_id in map(int, action.get("outputIds", [])))
    bad = copy.deepcopy(value)
    del bad["actions"][compiler_index]
    reject("missing-bootstrapped-compiler-producer", bad, "wrong exact bootstrapped compiler producer")
    compiler_source, source_id = next(iter(compiler["checked_inputs"].items()))
    reject("detached-bootstrapped-compiler-source", inputs_change(compiler_index, lambda ids: ids.remove(source_id)),
           "detached or ambiguous declared input: " + compiler_source)
    for output in ("checked_logic", "checked_linux_logic"):
        index = action_index(output)
        reject("detached-compiler-from-" + output, inputs_change(index, lambda ids: ids.remove(compiler_id)),
               "wrong complete checked logic input closure")
    # The actual selected checked-logic inputs are disjoint from the
    # package proof inventory; a dropped real logic source must fail.
    logic_source_id = baseline["producer_records"]["fang_api_auth.theorem"]["checked_logic_source_ids"][0]
    reject("detached-checked-logic-source",
           inputs_change(theorem_index, lambda ids: ids.remove(logic_source_id)),
           "detached exact checked logical sources")
    index = action_index("checked_linux_logic")
    exec_word = 'exec ' + baseline["compiler"]["path"] + ' "$@"'
    def wrong_logic_command(args):
        i = next(i for i, word in enumerate(args) if exec_word in word)
        require(args[i].count(exec_word) == 1, "wrong compiler command control")
        args[i] = args[i].replace(exec_word, 'exec detached/compiler "$@"')
    reject("wrong-checked-linux-compiler-command", args_change(index, wrong_logic_command),
           "wrong exact checked logic shell or ordered argv")

    # Bind the actual ordered 41/42 --logic roots, the same checked
    # logical input IDs and the real script+base hash producer command.
    for index,name in ((theorem_index, "core"), (verdict_index, "linux")):
        selected_root = values(graph.command(graph.actions[index]), "--logic")[0]
        reject("omit-actual-named-logic-root-" + name, args_change(index,
               lambda a, r=selected_root: remove_selector(a, r)), "wrong exact named logic root selection")
        reject("changed-actual-named-logic-root-" + name, args_change(index,
               lambda a, r=selected_root: a.__setitem__(a.index(r), r + "/other")),
               "wrong exact named logic root selection")
    for record_name, filename in (("compiler_hash", "compiler_logic.hashes"),
            ("stated_hash", "stated_logic.hashes"), ("core_hash", "logic.hashes"),
            ("linux_hash", "linux_logic.hashes")):
        record = baseline["producer_records"][record_name]
        idx = action_index(filename)
        bad = copy.deepcopy(value)
        bad["actions"][idx]["mnemonic"] = "DecoyLogicalHash"
        reject("wrong-hash-mnemonic-" + record_name, bad)
        reject("detached-hash-library-script-" + record_name, inputs_change(idx,
               lambda ids, i=record["script_id"]: ids.remove(i)))
        src = next(iter(record["source_ids_by_root"].values()))[0]
        reject("detached-hash-source-" + record_name, inputs_change(idx,
               lambda ids, i=src: ids.remove(i)))
        digest_path = record["output"]
        source_name = next(iter(record["source_ids_by_root"]))
        place = logic_root_specs(Path(baseline["compiler"]["path"]).parent.name,
                                 record_name == "linux_hash")[source_name]
        rel = graph.path(src).removeprefix(place + "/")
        def drop_pinned_hash_source(words, selected=rel, root=place, output=digest_path):
            i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + output + "\n"))
            lines = words[i].splitlines()
            j = next(j for j, line in enumerate(lines) if " '" + root + "' " in line)
            prefix, rest = lines[j].split(" '" + root + "' ", 1)
            parts = rest.split(" ")
            require(parts.count(selected) == 1, "wrong actual pinned source negative")
            parts.remove(selected)
            lines[j] = prefix + " '" + root + "' " + " ".join(parts)
            words[i] = "\n".join(lines)
        reject("omit-real-pinned-hash-source-and-id-" + record_name, combined_change(idx,
               drop_pinned_hash_source, lambda ids, i=src: ids.remove(i)),
               "wrong exact pinned logical root source inventory")
        def drop_hash_root(words, output=digest_path):
            i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + output + "\n"))
            lines = words[i].splitlines()
            del lines[-1]
            words[i] = "\n".join(lines)
        reject("omitted-hash-root-command-" + record_name, args_change(idx, drop_hash_root),
               "wrong exact logical hash root count")
    for record_name, filename, predecessor_name in (
            ("stated_hash", "stated_logic.hashes", "compiler_hash"),
            ("core_hash", "logic.hashes", "stated_hash"),
            ("linux_hash", "linux_logic.hashes", "core_hash")):
        predecessor = baseline["producer_records"][predecessor_name]["artifact_id"]
        predecessor_path = baseline["producer_records"][predecessor_name]["output"]
        stage_id = baseline["producer_records"][record_name]["artifact_id"]
        stage_path = baseline["producer_records"][record_name]["output"]
        idx = action_index(filename)
        reject("detached-hash-predecessor-" + record_name, inputs_change(idx,
               lambda ids, p=predecessor: ids.remove(p)))
        reject("hash-own-output-as-input-" + record_name, inputs_change(idx,
               lambda ids, p=stage_id: ids.add(p)), "wrong exact logical hash producer output role")
        def drop_stage_cat(words, path=stage_path, prior=predecessor_path):
            i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + path + "\n"))
            old = "cat " + prior + "\n"
            require(words[i].count(old) == 1, "wrong real stage predecessor command")
            words[i] = words[i].replace(old, "", 1)
        reject("omitted-real-hash-predecessor-cat-" + record_name, args_change(idx, drop_stage_cat),
               "detached exact logical hash predecessor")
        def wrong_stage_cat(words, path=stage_path, prior=predecessor_path):
            i = next(i for i, word in enumerate(words) if word.startswith("set -e\nexec > " + path + "\n"))
            old = "cat " + prior + "\n"
            require(words[i].count(old) == 1, "wrong real stage predecessor command")
            words[i] = words[i].replace(old, "cat " + path + "\n", 1)
        reject("wrong-real-hash-predecessor-cat-" + record_name, args_change(idx, wrong_stage_cat),
               "detached exact logical hash predecessor")
    compiler_hash_index = action_index("compiler_logic.hashes")
    false_predecessor = baseline["producer_records"]["stated_hash"]["artifact_id"]
    reject("invented-compiler-hash-predecessor", inputs_change(compiler_hash_index,
           lambda ids: ids.add(false_predecessor)), "unexpected compiler logical hash predecessor")
    logic_id = baseline["producer_records"]["core_logic"]["artifact_id"]
    reject("detached-linux-checked-predecessor", inputs_change(action_index("checked_linux_logic"),
           lambda ids: ids.remove(logic_id)))
    exact_core_logic = baseline["producer_records"]["core_logic"]["output"]
    exact_linux_logic = baseline["producer_records"]["linux_logic"]["output"]
    def wrong_checked_base_copy(words):
        original = "cp -RL " + exact_core_logic + "/. " + exact_linux_logic
        i = next(i for i, word in enumerate(words) if original in word)
        require(words[i].count(original) == 1, "wrong real checked base command")
        words[i] = words[i].replace(original, "cp -RL decoy/. " + exact_linux_logic, 1)
    reject("wrong-real-checked-linux-base-copy", args_change(action_index("checked_linux_logic"),
           wrong_checked_base_copy), "wrong exact checked logic shell or ordered argv")
    reject("detached-logic-producer-source", inputs_change(action_index("checked_logic"),
           lambda ids: ids.remove(logic_source_id)), "wrong exact checked logic roots or source inputs")

    ir = baseline["producer_records"]["fang_crypto.rti"]
    ip, iid = ir["output"], ir["artifact_id"]
    reject("bare-crypto-interface-word", args_change(theorem_index, lambda a: a.append(ip)),
           "bare, repeated or incorrectly selected interface: --interface")
    reject("unselected-crypto-interface-input", args_change(theorem_index, lambda a: remove_selector(a, ip)),
           "declared interface input is unselected: --interface")
    reject("detached-crypto-interface-input", inputs_change(theorem_index, lambda ids: ids.remove(iid)),
           "detached or ambiguous declared input: " + ip)
    bad = copy.deepcopy(value)
    del bad["actions"][action_index("fang_crypto.rti")]
    reject("missing-crypto-interface-producer", bad, "unbound interface producer")
    bad = copy.deepcopy(value)
    bad["actions"][theorem_index]["actionKey"] = "fixture-secret-not-an-actual-secret"
    reject("invalid-retained-action-key", bad, "invalid retained action key")
    core_interface = next(word for word in values(argv, "--interface") if Path(word).name == "core.rti")
    core_interface_id = unique_input(theorem_index, core_interface)
    reject("omit-real-core-interface-and-id", combined_change(theorem_index,
           lambda a: remove_selector(a, core_interface), lambda ids: ids.remove(core_interface_id)),
           "wrong exact ordered direct proof interfaces")
    std_interface = next(row for row in baseline["interface_producer_records"]
                         if Path(row["output"]).name == "os.rti")
    reject("extra-real-but-not-direct-os-interface", combined_change(theorem_index,
           lambda a: a.__setitem__(slice(-2,-2), ["--interface", std_interface["output"]]),
           lambda ids: ids.add(std_interface["artifact_id"])), "wrong exact ordered direct proof interfaces")
    crypto_if_idx = action_index("fang_crypto.rti")
    crypto_if_args = graph.command(graph.actions[crypto_if_idx])
    direct_core = next(w for w in values(crypto_if_args, "--interface") if Path(w).name == "core.rti")
    codegen_core = next(w for w in values(crypto_if_args, "--codegen-interface") if Path(w).name == "core.rtc")
    ci_ids = (unique_input(crypto_if_idx, direct_core), unique_input(crypto_if_idx, codegen_core))
    def drop_core_pair(args):
        remove_selector(args, direct_core)
        remove_selector(args, codegen_core)
    reject("omit-real-dependency-interface-and-codegen-pair", combined_change(crypto_if_idx,
           drop_core_pair, lambda ids: ids.difference_update(ci_ids)), "wrong exact ordered dependency interface inventory")

    proof = values(argv, "--antt")
    require(len(proof) == 1, "wrong control proof inventory")
    proof = proof[0]
    reject("missing-auth-proof-selector", args_change(theorem_index, lambda a: remove_selector(a, proof)),
           "wrong exact proof/spec inventory: --antt")
    reject("detached-auth-proof-selector", args_change(theorem_index,
           lambda a: a.__setitem__(a.index(proof), "Lib.antt=detached/Lib.antt")),
           "wrong exact proof/spec inventory: --antt")
    # The actual pin's crate root is the final --untracked source pair.
    # Keep that genuine pair intact in these controls so they exercise
    # the specified proof/spec selector rejection rather than an earlier
    # unrelated source-root error (actual V6 CI exposed this ordering).
    def before_untracked(arguments, *extra):
        require(len(arguments) >= 2 and arguments[-2] == "--untracked"
                and arguments.count("--untracked") == 1, "wrong real final crate root control")
        arguments[-2:-2] = list(extra)
    reject("repeated-auth-proof-selector", args_change(theorem_index,
           lambda a: before_untracked(a, "--antt", proof)), "wrong exact proof/spec inventory: --antt")
    reject("bare-auth-proof-word", args_change(theorem_index,
           lambda a: before_untracked(a, proof)), "bare or incorrectly selected proof/spec file")
    reject("extra-auth-spec", args_change(theorem_index,
           lambda a: before_untracked(a, "--spec", proof)), "wrong exact proof/spec inventory: --spec")
    reject("ambiguous-auth-proof-equals", args_change(theorem_index,
           lambda a: before_untracked(a, "--antt=" + proof)), "ambiguous flag: --antt")
    # The contract action already has the pinned spec. It may not acquire
    # the actual proof file as an additional spec.
    reject("invented-auth-contract-spec", args_change(contracts_index,
           lambda a: before_untracked(a, "--antt", proof)), "wrong exact proof/spec inventory: --antt")
    def drop_source(name, suffix):
        r = baseline["producer_records"][name]
        inputs = [(p,i) for p,i in r["checked_inputs"].items() if p.endswith(suffix)]
        require(len(inputs) == 1, "missing exact source control: " + suffix)
        path, identifier = inputs[0]
        reject("detached-source-" + name + "-" + suffix,
               inputs_change(action_index(name), lambda ids: ids.remove(identifier)),
               "detached or ambiguous declared input: " + path)
    for name,suffix in (("fang_api_auth.contracts","src/policy.rt"), ("fang_api_auth.contracts","specs/Lib.antt"),
                        ("fang_api_auth.theorem","src/lib.rt"),
                        ("fang_api_auth.theorem","proofs/Lib.antt"), ("fang_crypto.contracts","src/policy.rt"),
                        ("fang_crypto.theorem","proofs/Lib.antt"), ("fang_crypto.rti","src/policy.rt"),
                        ("fang_tls_openssl.contracts","src/crypto.rt"), ("fang_tls_openssl.theorem","src/ffi.rt"),
                        ("fang_tls_openssl.rti","src/crypto.rt")):
        drop_source(name,suffix)
    if target == "token_test_harness":
        for name in ("fang_api_auth.tests.theorem", "fang_api_auth.tests.linked-theorem"):
            drop_source(name, "src/policy.rt")
        drop_source("fang_api_auth.tests.rti", "src/tests.rt")
        drop_source("fang_api_auth.tests.theorem", "specs/Lib.antt")
        drop_source("fang_api_auth.tests.contracts", "specs/Lib.antt")
        idx = action_index("fang_api_auth.tests.theorem")
        reject("test-theorem-missing-selection", args_change(idx, lambda a: a.remove("--tests")))
    else:
        for name,suffix in (("consumer.crate.contracts","main.rt"),
                            ("consumer.crate.theorem","main.rt"),
                            ("fang_api_auth.rti","src/policy.rt")):
            drop_source(name,suffix)

    # The complete real verdict now requires every pinned theorem and
    # body with the exact selected producer and final published copy.
    std_proof = baseline["producer_records"]["core.theorem"]
    std_word, std_id = std_proof["output"], std_proof["artifact_id"]
    reject("omit-real-standard-verdict-proof-and-id", combined_change(verdict_index,
           lambda a: a.remove(std_word), lambda ids: ids.remove(std_id)),
           "wrong exact conditional theorem closure")
    own_extra = baseline["producer_records"][target + ".crate.theorem"]
    reject("add-real-but-unselected-verdict-theorem", combined_change(verdict_index,
           lambda a: a.append(own_extra["output"]), lambda ids: ids.add(own_extra["artifact_id"])),
           "wrong exact conditional theorem closure")
    idx = action_index("core.theorem")
    reject("extra-standard-theorem-exclusion", args_change(idx,
           lambda a: a.__setitem__(slice(-2,-2), ["--unproved-module", "decoy"])),
           "wrong exact pinned standard-library theorem")
    reject("missing-pinned-sliced-standard-selection", args_change(idx, lambda a: a.remove("--sliced")),
           "wrong exact pinned standard-library theorem")
    def drop_own_standard_library(args):
        i = args.index("--library-crates")
        require(args[i+1] == "core", "wrong real standard-library role control")
        del args[i:i+2]
    reject("missing-pinned-standard-theorem-library-name", args_change(idx, drop_own_standard_library),
           "missing or repeated flag: --library-crates")
    reject("wrong-pinned-standard-theorem-library-name", args_change(idx,
           lambda a: a.__setitem__(a.index("--library-crates") + 1, "other")),
           "wrong exact pinned standard-library theorem")
    reject("ambiguous-pinned-standard-theorem-library-name", args_change(idx,
           lambda a: a.__setitem__(slice(-2,-2), ["--library-crates=core"])))
    std_contract_record = baseline["producer_records"]["std.contracts"]
    idx = action_index("std.contracts")
    std_contract_argv = graph.command(graph.actions[idx])
    pinned_core_contract = next(w for w in values(std_contract_argv, "--contracts")
                                if Path(w).name == "core.contracts")
    pinned_core_ids = (unique_input(idx, pinned_core_contract),
                       unique_input(idx, pinned_core_contract + ".below"))
    reject("omit-real-standard-contract-own-dependency", combined_change(idx,
           lambda a: remove_selector(a, pinned_core_contract),
           lambda ids: ids.difference_update(pinned_core_ids)), "wrong exact pinned standard contract dependency closure")
    real_source = std_contract_record["exact_source_ids"][0]
    reject("detached-real-standard-contract-source", inputs_change(idx, lambda ids: ids.remove(real_source)))
    real_body = baseline["producer_records"]["core.rtb"]
    body_word, body_id = real_body["output"], real_body["artifact_id"]
    reject("omit-real-standard-verdict-body-and-id", combined_change(verdict_index,
           lambda a: remove_selector(a, body_word), lambda ids: ids.remove(body_id)),
           "wrong exact conditional bodies closure")
    reject("bare-real-verdict-body", args_change(verdict_index, lambda a: a.append(body_word)),
           "bare, repeated or wrong conditional bodies selector")
    idx = action_index("core.rtb")
    real_source = real_body["exact_source_ids"][0]
    reject("detached-real-body-source", inputs_change(idx, lambda ids: ids.remove(real_source)))
    reject("wrong-actual-body-export-selector", args_change(idx,
           lambda a: a.__setitem__(a.index("--export-output")+1, "decoy.rtg")),
           "wrong selected conditional body command")
    bad = copy.deepcopy(value)
    bad["actions"][idx]["mnemonic"] = "RattleUnproved"
    reject("wrong-real-body-producer-mnemonic", bad)
    real_publish = baseline["producer_records"]["published_executable"]
    idx = action_index(target)
    reject("detached-published-verdict", inputs_change(idx,
           lambda ids: ids.remove(real_publish["verdict_input_id"])), "publish detached from exact conditional verdict")
    def wrong_publish(words):
        i = words.index('cp "$1" "$2"')
        words[i] = 'cp "$2" "$1"'
    reject("reversed-real-publish-copy", args_change(idx, wrong_publish), "publish detached from exact conditional verdict")
    bad = copy.deepcopy(value)
    bad["actions"][idx]["mnemonic"] = "DecoyPublish"
    reject("wrong-real-publish-producer", bad)
    # Exercise exact whole maker/publisher invocation and closed input sets.
    # Preserve otherwise-valid real arguments and IDs in each control.
    maker_indices = [("compiler-copy", compiler_index)]
    for name in ("compiler_logic.hashes", "stated_logic.hashes", "logic.hashes",
                 "linux_logic.hashes", "checked_logic", "checked_linux_logic"):
        maker_indices.append((name, action_index(name)))
    maker_indices.append(("publish", idx))
    extra_id = baseline["producer_records"]["fang_api_auth.contracts"]["artifact_id"]
    for role, maker_index in maker_indices:
        require(extra_id not in graph.inputs(graph.actions[maker_index]), "non-mutating maker input control")
        for form, change in (
                ("no-op-shell", lambda a: a.__setitem__(2, ":")),
                ("early-exit-preserving-command", lambda a: a.__setitem__(2, "exit 0; " + a[2])),
                ("extra-tail-preserving-command", lambda a: a.__setitem__(2, a[2] + "\n:")),
                ("wrong-shell-executable", lambda a: a.__setitem__(0, "/bin/true")),
                ("extra-argv", lambda a: a.append("decoy"))):
            reject("exact-maker-" + role + "-" + form, args_change(maker_index, change))
        reject("extra-maker-input-" + role, inputs_change(maker_index, lambda ids: ids.add(extra_id)))
        bad = copy.deepcopy(value)
        env = bad["actions"][maker_index].setdefault("environmentVariables", [])
        env.append({"key": "TOKEN", "value": "synthetic-unsupported-environment"})
        reject("extra-maker-environment-" + role, bad)
        if env[:-1]:
            bad = copy.deepcopy(value)
            bad["actions"][maker_index]["environmentVariables"].append(
                copy.deepcopy(bad["actions"][maker_index]["environmentVariables"][0]))
            reject("duplicate-maker-environment-" + role, bad)

    # Every pinned std .rt path must survive even a consistent alteration
    # to every actual action's input set (not merely a one-face mismatch).
    for role in sorted(STD_CRATES):
        record = baseline["producer_records"][role + ".contracts"]
        ids = record["exact_source_ids"]
        nonroot = [source for source in ids if not graph.path(source).endswith("/src/lib.rt")]
        removed = nonroot[0] if nonroot else ids[0]
        bad = copy.deepcopy(value)
        occurrences = 0
        for group in bad["depSetOfFiles"]:
            before = list(group.get("directArtifactIds", []))
            remaining = [i for i in before if int(i) != removed]
            occurrences += len(before) - len(remaining)
            if before != remaining:
                group["directArtifactIds"] = remaining
        require(occurrences > 0, "missing actual correlated standard source control")
        reject("correlated-omit-immutable-standard-source-" + role, bad)
        for category in ("contracts", "theorem"):
            if STD_NAMED[role][category]["count"] == 0:
                continue
            named_index = action_index(role + "." + category)
            args = graph.command(graph.actions[named_index])
            selected = values(args, "--antt")[0]
            source = selected.split("=", 1)[1]
            source_id = unique_input(named_index, source)
            reject("correlated-omit-immutable-standard-named-" + role + "-" + category,
                   combined_change(named_index, lambda a, w=selected: remove_selector(a, w),
                                   lambda ids, i=source_id: ids.remove(i)),
                   "wrong exact pinned standard named inventory: " + role + "/" + category)
            reject("rename-immutable-standard-named-" + role + "-" + category,
                   args_change(named_index, lambda a, w=selected, p=source:
                       a.__setitem__(a.index(w), "decoy=" + p)),
                   "wrong pinned standard named selector: " + role + "/" + category)

    # The cache and conditional ledger are actual unique outputs of the
    # selected executable verdict; no duplicate, competing maker or self-input.
    verdict_outputs = baseline["producer_records"][target + ".verdict"]["exact_output_ids"]
    for suffix in (".cache", ".axioms"):
        side = next(i for path, i in verdict_outputs.items() if path.endswith(".verdict" + suffix))
        bad = copy.deepcopy(value)
        bad["actions"][verdict_index]["outputIds"].append(side)
        reject("duplicate-verdict" + suffix, bad)
        bad = copy.deepcopy(value)
        bad["actions"][compiler_index]["outputIds"].append(side)
        reject("competing-verdict" + suffix, bad)
        bad = copy.deepcopy(value)
        bad["actions"][verdict_index]["outputIds"] = [i for i in bad["actions"][verdict_index]["outputIds"]
                                                       if int(i) != side]
        reject("missing-verdict" + suffix, bad)
        reject("self-input-verdict" + suffix, inputs_change(verdict_index, lambda ids, i=side: ids.add(i)))
    hidden_env = copy.deepcopy(value)
    hidden_env["actions"][verdict_index].setdefault("environmentVariables", []).append(
        {"key": "TOKEN", "value": "synthetic-unsupported-environment"})
    reject("unexpected-verdict-environment", hidden_env)

    selected_proof_ids = {row["artifact_id"] for row in baseline["producer_records"].values()
                          if row["mnemonic"] in ("RattleTheorem", "RattleContracts",
                            "RattleTyping", "RattleVerdict", "Action", "RattleLogic", "Genrule", "RattlePublish")}
    same = copy.deepcopy(value)
    for i, action in enumerate(same["actions"]):
        if selected_proof_ids.intersection(int(v) for v in action.get("outputIds", [])):
            action["arguments"] = graph.command(graph.actions[i])
            action["paramFiles"] = []
    same["actions"].reverse()
    require(verify(same, provider, target, ledger, head) == baseline,
            "equivalent graph changed the record")
    hidden = copy.deepcopy(value)
    marker = "fixture-secret-not-an-actual-secret"
    # Arbitrary execution environment is no longer equivalent: it can alter
    # the compiler. A nonexecution metadata field still cannot escape.
    hidden["actions"][verdict_index]["unselectedFixtureMetadata"] = {"marker": marker}
    hidden_record = verify(hidden, provider, target, ledger, head)
    require(hidden_record == baseline and marker not in json.dumps(hidden_record),
            "unselected metadata escaped the scrubbed record")
    raw = ledger.read_text(encoding="utf-8")
    first = ledger_headers(raw)[0]
    for name,mutated in (("extra-ledger-import",raw + "\naxiom decoy::ffi::unknown, of the symbol `unknown`\n"),
                         ("duplicate-ledger-import",raw + "\n" + first + "\n"),
                         ("missing-ledger-import",raw.replace(first,"",1)),
                         ("indented-ledger-import",raw.replace(first," " + first,1)),
                         ("unrelated-ledger-line",raw+"\nnot a foreign declaration\n"),
                         ("missing-real-ledger-header", raw.replace(LEDGER_HEADER, "", 1)),
                         ("wrong-console-only-ledger-header", raw.replace(LEDGER_HEADER, "note: " + LEDGER_HEADER, 1)),
                         ("missing-real-ledger-footer", raw.replace(LEDGER_FOOTER[0], "", 1)),
                         ("missing-real-ledger-caveat", raw.replace(LEDGER_FOOTER[1], "", 1)),
                         ("wrong-real-ledger-type", raw.replace(LEDGER_BLOCKS[0][1], "    // Its type is `fn()`.", 1)),
                         ("wrong-real-ledger-declaration", raw.replace(LEDGER_BLOCKS[0][2], "    pub safe fn fang_tls_open();", 1))):
        require(mutated != raw, "non-mutating ledger control")
        try:
            ledger_headers(mutated)
        except AssertionError:
            passed.append(name)
        else:
            raise AssertionError("checker accepted " + name)
    return passed


def main():
    if len(sys.argv) != 9:
        raise SystemExit("usage: check_verdict.py PROVIDER TARGET GRAPH.json LEDGER APPROVED.txt REPORT.json HEAD BASE")
    provider, target, filename, ledgerfile, approved, report, head, base = sys.argv[1:]
    require(not base or re.fullmatch(r"[0-9a-f]{40}", base) is not None, "invalid source base")
    require(sorted(Path(approved).read_text(encoding="utf-8").splitlines()) == AXIOMS,
            "invalid exact ten-import reference")
    raw = Path(filename).read_bytes()
    ledger = Path(ledgerfile)
    value = json.loads(raw)
    evidence = verify(value, provider, target, ledger, head)
    evidence["rejected_checker_controls"] = controls(value, provider, target, ledger, head)
    evidence["raw_graph_sha256"] = hashlib.sha256(raw).hexdigest()
    evidence["base"] = base or None
    evidence["rattle_commit"] = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
    evidence["standard_source_trees"] = STD_SOURCE_TREES
    evidence["standard_named_inventory"] = STD_NAMED
    evidence["bazel_version"] = "9.3.1"
    Path(report).write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{provider}/{target}: exact token, crypto and program producer chain; ten approved imports, no fallback; "
          f"{len(evidence['rejected_checker_controls'])} rejected checker mutations and equivalent graph accepted",
          flush=True)


if __name__ == "__main__":
    main()
