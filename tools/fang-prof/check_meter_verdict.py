"""Verify the exact native RattleVerdict producer and zero-axiom configuration.

The pinned Bazel analysis graph supplies the real action owner, declared
outputs and command (including parameter files). A missing on-disk ledger
alone is not evidence. This checker is hosted-CI only.
"""
import json
from pathlib import Path
import sys

TARGETS = {
    # The pinned test crate has its own linked theorem.
    "meter_test_harness": ("fang_prof.tests.linked-theorem", "//:fang_prof.tests", "RattleTheorem"),
    "meter_test_io_harness": ("fang_prof.tests.linked-theorem", "//:fang_prof.tests", "RattleTheorem"),
    # A non-sliced shared library supplies its actual checked typing theorem.
    "profile_fixture": ("fang_prof.typing", "//:fang_prof", "RattleTyping"),
}


def check(mode, path):
    owner_name = mode
    library_theorem, library_owner, library_step = TARGETS[mode]
    graph = json.loads(path.read_text(encoding="utf-8"))
    targets = {int(item["id"]): item["label"] for item in graph["targets"]}
    owner = "//:" + owner_name
    fragments = {int(item["id"]): item for item in graph["pathFragments"]}
    artifacts = {int(item["id"]): int(item["pathFragmentId"])
                 for item in graph["artifacts"]}

    def artifact_path(identifier):
        parts, seen = [], set()
        fragment = artifacts[int(identifier)]
        while fragment:
            if fragment in seen:
                raise AssertionError("cyclic action output path")
            seen.add(fragment)
            item = fragments[fragment]
            parts.append(item["label"])
            fragment = int(item.get("parentId", 0))
        return "/".join(reversed(parts))

    # A full deps() action graph also contains unrelated build/test actions,
    # and a single library target can produce both an ordinary and a linked
    # theorem. Index output claims across the ENTIRE graph before checking
    # owners. An incidental action is harmless only if it claims none of
    # the exact required output names or the prohibited axiom ledger.
    names = {
        owner_name + ".verdict": (owner, "RattleVerdict"),
        library_theorem: (library_owner, library_step),
        owner_name + ".theorem": (owner, "RattleTheorem"),
    }
    claims = {name: [] for name in names}
    for item in graph["actions"]:
        for identifier in item.get("outputIds", []):
            output = artifact_path(identifier)
            name = Path(output).name
            if name == owner_name + ".verdict.axioms":
                raise AssertionError("declared native verdict axiom ledger")
            if name in claims:
                claims[name].append((item, int(identifier), output))

    for name, expected in names.items():
        found = claims[name]
        if len(found) != 1:
            raise AssertionError(f"missing or competing producer of exact native output {name}")
        item, _, _ = found[0]
        actual = (targets[int(item["targetId"])], item["mnemonic"])
        if actual != expected:
            raise AssertionError(f"unexpected producer of {name}: {actual}")

    action, _, verdict_output = claims[owner_name + ".verdict"][0]
    outputs = [artifact_path(identifier) for identifier in action["outputIds"]]
    if any(output.endswith(".verdict.axioms") for output in outputs):
        raise AssertionError("unexpected native verdict outputs or declared axiom ledger")
    directory = Path(verdict_output).parent
    if (len(directory.parts) != 3 or directory.parts[0] != "bazel-out"
            or directory.parts[-1] != "bin"):
        raise AssertionError("unexpected native verdict output directory")

    params = {}
    for item in action.get("paramFiles", []):
        name = item["execPath"]
        if name in params:
            raise AssertionError("duplicate action parameter file")
        params[name] = item["arguments"]

    def expand(arguments, seen):
        for arg in arguments:
            if arg.startswith("@"):
                name = arg[1:]
                if name not in params or name in seen:
                    raise AssertionError("unresolved or cyclic action parameter file")
                yield from expand(params[name], seen | {name})
            else:
                yield arg

    arguments = list(expand(action["arguments"], set()))

    def flag_value(flag):
        if arguments.count(flag) != 1:
            raise AssertionError(f"missing or repeated verdict flag {flag}")
        index = arguments.index(flag) + 1
        if index >= len(arguments) or arguments[index].startswith("--"):
            raise AssertionError(f"missing value for verdict flag {flag}")
        return arguments[index]

    if (len(arguments) < 3 or Path(arguments[0]).name != "rattle"
            or arguments[1] != "verdict" or flag_value("--output") != verdict_output
            or arguments.count("--no-fallback") != 1
            or any(arg == "--fallback" or arg.startswith(("--fallback=", "--no-fallback="))
                   for arg in arguments)
            or any(arg == "--axiom" or arg.startswith("--axiom=") for arg in arguments)):
        raise AssertionError("native verdict did not use the checked zero-axiom command")
    flag_value("--checked-logic")
    flag_value("--logic-hashes")
    # Resolve actual direct/transitive action-input artifacts through the
    # pinned analysis graph. The command must name each exact theorem input,
    # not an arbitrary path ending in an expected filename.
    sets = {int(item["id"]): item for item in graph["depSetOfFiles"]}
    inputs = set()
    seen_sets = set()

    def visit(identifier):
        identifier = int(identifier)
        if identifier in seen_sets:
            return
        seen_sets.add(identifier)
        dep_set = sets[identifier]
        inputs.update(int(item) for item in dep_set.get("directArtifactIds", []))
        for child in dep_set.get("transitiveDepSetIds", []):
            visit(child)

    for identifier in action["inputDepSetIds"]:
        visit(identifier)
    # Resolve each expected theorem from its exact producer's outputs.
    # All three targets live in the same root package and configuration:
    # the theorem paths must be siblings of the actual native verdict.
    for expected in (library_theorem, owner_name + ".theorem"):
        _, produced_id, produced_path = claims[expected][0]
        expected_path = str(directory / expected)
        declared = {item for item in inputs if Path(artifact_path(item)).name == expected}
        named = [arg for arg in arguments if Path(arg).name == expected]
        if produced_path != expected_path or declared != {produced_id} or named != [expected_path]:
            raise AssertionError(f"missing, repeated, relocated or detached exact verdict theorem {expected}")
    print(f"{owner}: {action['mnemonic']} -> {verdict_output}; "
          f"checked {len(arguments)} command arguments, exact producer-owned library/program theorem inputs, "
          "no fallback, no --axiom and no declared axiom ledger", flush=True)

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in TARGETS:
        raise SystemExit("usage: check_meter_verdict.py TARGET ACTION.json")
    check(sys.argv[1], Path(sys.argv[2]))
