"""Verify the exact native RattleVerdict producer and zero-axiom configuration.

The pinned Bazel analysis graph supplies the real action owner, declared
outputs and command (including parameter files). A missing on-disk ledger
alone is not evidence. This checker is hosted-CI only.
"""
import json
from pathlib import Path
import sys

TARGETS = {
    # Pinned Rattle keeps a separate linked theorem for the test crate.
    "test": ("protocol_test_harness", "fang_postgres.tests.linked-theorem"),
    # A non-sliced shared library supplies its checked typing theorem to
    # a consumer's verdict, not the crate-with-tests linked theorem.
    "backend": ("backend_test", "fang_postgres.typing"),
    "peer": ("peer_test", "fang_postgres.typing"),
}

def check(mode, path):
    owner_name, library_theorem = TARGETS[mode]
    graph = json.loads(path.read_text(encoding="utf-8"))
    actions = graph["actions"]
    if len(actions) != 1:
        raise AssertionError("expected exactly one native PostgreSQL verdict action")
    action = actions[0]
    targets = {int(item["id"]): item["label"] for item in graph["targets"]}
    owner = targets[int(action["targetId"])]
    if owner != "//:" + owner_name or action["mnemonic"] != "RattleVerdict":
        raise AssertionError("unexpected verdict owner or mnemonic")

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

    outputs = [artifact_path(identifier) for identifier in action["outputIds"]]
    verdicts = [output for output in outputs
                if Path(output).name == owner_name + ".verdict"]
    if len(verdicts) != 1 or any(output.endswith(".verdict.axioms") for output in outputs):
        raise AssertionError("unexpected native verdict outputs or declared axiom ledger")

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
            or arguments[1] != "verdict" or flag_value("--output") != verdicts[0]
            or arguments.count("--no-fallback") != 1
            or any(arg == "--axiom" or arg.startswith("--axiom=") for arg in arguments)):
        raise AssertionError("native verdict did not use the checked zero-axiom command")
    flag_value("--checked-logic")
    flag_value("--logic-hashes")
    # The aquery already selects an actual input artifact of the appropriate
    # library theorem. Confirm both exact theorem filenames in the expanded
    # verdict command: a different or detached theorem is insufficient.
    for expected in (library_theorem, owner_name + ".theorem"):
        if sum(Path(arg).name == expected for arg in arguments) != 1:
            raise AssertionError(f"missing or repeated exact verdict theorem {expected}")
    print(f"{owner}: {action['mnemonic']} -> {verdicts[0]}; "
          f"checked {len(arguments)} command arguments, exact library/program theorem, "
          "no fallback, no --axiom and no declared axiom ledger", flush=True)

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in TARGETS:
        raise SystemExit("usage: check_verdict.py test|backend|peer ACTION.json")
    check(sys.argv[1], Path(sys.argv[2]))
