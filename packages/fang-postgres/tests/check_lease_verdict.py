"""Hosted-only verifier for real native/conditional scoped lease proof chains.

Check producer IDs, input dep sets and the exact expanded command paths. Do
not publish the generic action environment, complete argv, params or raw graph.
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
        return {"owner": self.owner(action), "mnemonic": action["mnemonic"],
                "output": self.path(identifier), "artifact_id": identifier,
                "target_id": int(action["targetId"]), "action_key": action.get("actionKey")}


def flag_value(args, name):
    require(args.count(name) == 1 and not any(arg.startswith(name + "=") for arg in args),
            "missing or repeated flag: " + name)
    index = args.index(name) + 1
    require(index < len(args) and not args[index].startswith("--"), "missing value: " + name)
    return args[index]


def forbidden(args, flags):
    return any(arg == flag or arg.startswith(flag + "=") for arg in args for flag in flags)


REPO = r"@{1,2}rattle(?:[+~][^/]*)?"
PG_REPO = r"@{1,2}fang_postgres(?:[+~][^/]*)?"


def checked_command(graph, action, output_id, step, checked, hashes, conditional=False):
    args = graph.command(action)
    require(len(args) >= 3 and Path(args[0]).name == "rattle" and args[1] == step,
            "wrong exact compiler action")
    require(flag_value(args, "--output") == graph.path(output_id)
            and not forbidden(args, ["--fallback", "--unproved-module"]),
            "unlinked output or disabled proof")
    require(not any(arg.startswith("--no-fallback=") for arg in args), "ambiguous fallback option")
    if step == "verdict":
        require(args.count("--no-fallback") == 1, "verdict not explicitly no-fallback")
    if conditional:
        require(flag_value(args, "--axiom") == "fang_tls_openssl::ffi::*",
                "unexpected foreign scope")
    else:
        require(not forbidden(args, ["--axiom"]), "unexpected axiom")
    flags = {
        "--output": graph.path(output_id),
        "--checked-logic": graph.flag_input(action, args, "--checked-logic", checked),
        "--logic-hashes": graph.flag_input(action, args, "--logic-hashes", hashes),
    }
    return args, flags


def verify(value, mode, ledger=None):
    graph = Graph(value)

    # The pinned rule actually produces Linux logic from linux_logic.hashes,
    # and shared theorem/typing actions use the base checked logic/hash.
    linux, linux_id = graph.producer("checked_linux_logic",
        REPO + r"//bazel:checked_linux_logic", "RattleLogic")
    linux_hash, linux_hash_id = graph.producer("linux_logic.hashes",
        REPO + r"//bazel:linux_logic")
    core, core_id = graph.producer("checked_logic", REPO + r"//bazel:checked_logic", "RattleLogic")
    core_hash, core_hash_id = graph.producer("logic.hashes", REPO + r"//bazel:logic")
    require(linux_hash_id in graph.inputs(linux) and core_id in graph.inputs(linux)
            and core_hash_id in graph.inputs(core) and core_hash_id in graph.inputs(linux_hash),
            "detached checked logic or hash producer")

    pg_theorem, pg_theorem_id = graph.producer("fang_postgres.theorem",
        PG_REPO + r"//:fang_postgres", "RattleTheorem")
    pg_typing, pg_typing_id = graph.producer("fang_postgres.typing",
        PG_REPO + r"//:fang_postgres", "RattleTyping")
    pg_t_args, pg_t_flags = checked_command(graph, pg_theorem, pg_theorem_id,
        "theorem", core_id, core_hash_id)
    pg_y_args, pg_y_flags = checked_command(graph, pg_typing, pg_typing_id,
        "typing", core_id, core_hash_id)
    production_source = graph.source_input(pg_theorem,
        r"(?:.*/)?external/fang_postgres(?:[+~][^/]*)?/src/connection\.rt")
    linked_pg = graph.input_for_argument(pg_typing, pg_y_args, pg_theorem_id)

    records = {
        "linux_logic": graph.describe(linux, linux_id),
        "linux_hash": graph.describe(linux_hash, linux_hash_id),
        "core_logic": graph.describe(core, core_id),
        "core_hash": graph.describe(core_hash, core_hash_id),
        "postgres_theorem": graph.describe(pg_theorem, pg_theorem_id),
        "postgres_typing": graph.describe(pg_typing, pg_typing_id),
    }
    associations = {
        "postgres_theorem_source": production_source,
        "postgres_theorem_checked_flags": pg_t_flags,
        "postgres_typing_checked_flags": pg_y_flags,
        "postgres_typing_theorem_argument": linked_pg,
    }

    if mode == "native":
        owner_name = "lease_api_test"
        own, own_id = graph.producer(owner_name + ".theorem", r"//:lease_api_test", "RattleTheorem")
        own_args, own_flags = checked_command(graph, own, own_id, "theorem", core_id, core_hash_id)
        associations["own_theorem_source"] = graph.source_input(own, r"lease_api\.rt")
        associations["own_theorem_checked_flags"] = own_flags
        records["own_theorem"] = graph.describe(own, own_id)
        approved = None
    else:
        require(mode == "secure", "unknown graph mode")
        owner_name = "secure_backend_test"
        # Conditional rattle_binary builds its own shared .crate typing
        # theorem and links the existing optional secure library.
        own_theorem, own_theorem_id = graph.producer(owner_name + ".crate.theorem",
            r"//:secure_backend_test\.crate", "RattleTheorem")
        own, own_id = graph.producer(owner_name + ".crate.typing",
            r"//:secure_backend_test\.crate", "RattleTyping")
        own_t_args, own_t_flags = checked_command(graph, own_theorem, own_theorem_id,
            "theorem", core_id, core_hash_id)
        own_args, own_flags = checked_command(graph, own, own_id, "typing", core_id, core_hash_id)
        associations["own_theorem_source"] = graph.source_input(own_theorem, r"tests/backend\.rt")
        associations["own_theorem_checked_flags"] = own_t_flags
        associations["own_typing_checked_flags"] = own_flags
        associations["own_typing_theorem_argument"] = graph.input_for_argument(own, own_args, own_theorem_id)
        records["own_theorem"] = graph.describe(own_theorem, own_theorem_id)
        records["own_typing"] = graph.describe(own, own_id)
        secure_theorem, secure_theorem_id = graph.producer("fang_postgres_secure.theorem",
            r"//:fang_postgres_secure", "RattleTheorem")
        secure_typing, secure_typing_id = graph.producer("fang_postgres_secure.typing",
            r"//:fang_postgres_secure", "RattleTyping")
        secure_t_args, secure_t_flags = checked_command(graph, secure_theorem, secure_theorem_id,
            "theorem", core_id, core_hash_id)
        secure_y_args, secure_y_flags = checked_command(graph, secure_typing, secure_typing_id,
            "typing", core_id, core_hash_id)
        associations["secure_theorem_checked_flags"] = secure_t_flags
        associations["secure_typing_checked_flags"] = secure_y_flags
        associations["secure_typing_theorem_argument"] = graph.input_for_argument(
            secure_typing, secure_y_args, secure_theorem_id)
        records["secure_theorem"] = graph.describe(secure_theorem, secure_theorem_id)
        records["secure_typing"] = graph.describe(secure_typing, secure_typing_id)
        approved = secure_typing_id

    verdict, verdict_id = graph.producer(owner_name + ".verdict",
        "//:" + owner_name, "RattleVerdict")
    args, flags = checked_command(graph, verdict, verdict_id, "verdict", linux_id, linux_hash_id,
                                  conditional=(mode == "secure"))
    associations["verdict_checked_flags"] = flags
    associations["verdict_driver_typing_argument"] = graph.input_for_argument(verdict, args, pg_typing_id)
    associations["verdict_own_checked_argument"] = graph.input_for_argument(verdict, args, own_id)
    records["verdict"] = graph.describe(verdict, verdict_id)
    outputs = [graph.path(identifier) for identifier in verdict["outputIds"]]
    axiom_outputs = [path for path in outputs if path.endswith(".verdict.axioms")]
    if mode == "native":
        require(not axiom_outputs and ledger is None, "native verdict declared axioms")
        foreign = []
    else:
        associations["verdict_secure_typing_argument"] = graph.input_for_argument(verdict, args, approved)
        image = flag_value(args, "--image")
        image_ids = [identifier for identifier in graph.inputs(verdict) if graph.path(identifier) == image]
        require(len(image_ids) == 1 and args.count(image) == 1, "detached conditional image")
        associations["conditional_image"] = image
        require(ledger is not None and not ledger.is_symlink() and ledger.is_file()
                and ledger.name == owner_name + ".verdict.axioms"
                and axiom_outputs == [graph.path(verdict_id) + ".axioms"],
                "missing or wrong conditional axiom ledger")
        foreign = sorted(line for line in ledger.read_text(encoding="utf-8").splitlines()
                         if line.startswith("axiom "))
        require(foreign == sorted(f"axiom fang_tls_openssl::ffi::{name}, of the symbol `{name}`" for name in FOREIGN),
                "conditional verdict is not exactly the ten existing approved imports")
    require(len(graph.actions) == len(records), "unexpected extra output producer in selected graph")
    return {"mode": mode, "producers": records, "associations": associations,
            "foreign_ledger_entries": foreign, "declared_outputs": outputs,
            "expanded_argument_count": len(args),
            "expanded_arguments_sha256": hashlib.sha256(
                json.dumps(args, separators=(",", ":")).encode()).hexdigest(),
            "explicit_no_fallback": True, "unproved_module_flags": False}


def verifier_controls(value, mode, ledger):
    # Mutate only copies of the actual graph already verified above. These
    # are evidence-checker negatives, not planted production theorem failures.
    owner = "//:lease_api_test" if mode == "native" else "//:secure_backend_test"
    graph = Graph(value)
    verdict_index = next(i for i, action in enumerate(graph.actions)
                         if graph.owner(action) == owner and action["mnemonic"] == "RattleVerdict")
    own_output = "lease_api_test.theorem" if mode == "native" else "secure_backend_test.crate.typing"

    def producer_index(filename):
        return next(i for i, action in enumerate(graph.actions)
                    if any(Path(graph.path(identifier)).name == filename
                           for identifier in action.get("outputIds", [])))

    cases = []
    for option in ("--fallback=always", "--unproved-module", "--no-fallback=false", "--logic-hashes"):
        changed = copy.deepcopy(value)
        changed["actions"][verdict_index]["arguments"].extend([option, "decoy"] if option in
            ("--unproved-module", "--logic-hashes") else [option])
        cases.append(("insert-" + option, changed))
    for filename in (own_output, "fang_postgres.typing", "checked_linux_logic", "linux_logic.hashes"):
        changed = copy.deepcopy(value)
        del changed["actions"][producer_index(filename)]
        cases.append(("missing-producer-" + filename, changed))
    changed = copy.deepcopy(value)
    changed["actions"][verdict_index]["inputDepSetIds"] = []
    cases.append(("detached-verdict-inputs", changed))
    changed = copy.deepcopy(value)
    index = producer_index("fang_postgres.typing")
    changed["actions"][index]["inputDepSetIds"] = []
    cases.append(("detached-driver-typing-inputs", changed))
    passed = []
    for name, changed in cases:
        try:
            verify(changed, mode, ledger)
        except AssertionError:
            passed.append(name)
        else:
            raise AssertionError("evidence verifier accepted " + name)
    return passed


def main():
    if len(sys.argv) not in (4, 5) or sys.argv[1] not in ("native", "secure"):
        raise SystemExit("usage: check_lease_verdict.py native|secure ACTION.json EVIDENCE.json [VERDICT.axioms]")
    mode = sys.argv[1]
    require((mode == "secure") == (len(sys.argv) == 5), "wrong conditional ledger argument")
    raw = Path(sys.argv[2]).read_bytes()
    ledger = Path(sys.argv[4]) if mode == "secure" else None
    value = json.loads(raw)
    evidence = verify(value, mode, ledger)
    evidence["rejected_evidence_mutations"] = verifier_controls(value, mode, ledger)
    evidence["raw_aquery_sha256"] = hashlib.sha256(raw).hexdigest()
    if ledger is not None:
        evidence["ledger_sha256"] = hashlib.sha256(ledger.read_bytes()).hexdigest()
    Path(sys.argv[3]).write_text(json.dumps(evidence, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    print(f"{mode}: verified exact theorem/typing/logic producers and verdict input identities, "
          "no fallback or unproved module, approved axiom scope only", flush=True)


if __name__ == "__main__":
    main()
