"""Finite controls for `check_proof_graph.py`.

Each control alters one thing in an action graph that the checker accepts,
and the checker must refuse it for the stated reason. Equivalent graphs and
the restored one must be accepted. Without arguments the controls run on a
small graph built here. With a graph file and its sources they run on that
graph: hosted CI gives them the real one.
"""
import contextlib
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import unittest

_SPEC = importlib.util.spec_from_file_location(
    "check_proof_graph", Path(__file__).with_name("check_proof_graph.py"))
checker = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(checker)

HARNESS, PROGRAM = "protocol_test_harness", "tests/exchange_loopback"
ROOT, PROGRAM_ROOT = "src/lib.rt", "tests/exchange.rt"
BIN = "bazel-out/k8-fastbuild/bin"
RATTLE = BIN + "/external/rattle+"
CODE, SPECS, PROOFS = ["src/protocol/head_lines.rt"], ["specs/HeadLines.antt", "specs/Lib.antt"], [
    "proofs/HeadLines.antt", "proofs/Lib.antt"]


def small_graph():
    """A graph with the shape of the real one: the compiler, two logics and the ten actions of the chains."""
    graph = {"targets": [], "pathFragments": [], "artifacts": [], "depSetOfFiles": [], "actions": []}
    ids, artifacts, targets, fragments = iter(range(1, 100000)), {}, {}, {}

    def artifact(path):
        if path not in artifacts:
            parent = 0
            for label in path.split("/"):
                if (parent, label) not in fragments:
                    fragments[parent, label] = next(ids)
                    row = {"id": fragments[parent, label], "label": label}
                    graph["pathFragments"].append(row | ({"parentId": parent} if parent else {}))
                parent = fragments[parent, label]
            artifacts[path] = next(ids)
            graph["artifacts"].append({"id": artifacts[path], "pathFragmentId": parent})
        return artifacts[path]

    def action(owner, mnemonic, outputs, inputs, arguments):
        if owner not in targets:
            targets[owner] = next(ids)
            graph["targets"].append({"id": targets[owner], "label": owner})
        # As Bazel does, the inputs come in a set of sets.
        inner, outer = next(ids), next(ids)
        graph["depSetOfFiles"] += [
            {"id": inner, "directArtifactIds": [artifact(path) for path in inputs[1:]]},
            {"id": outer, "directArtifactIds": [artifact(path) for path in inputs[:1]], "transitiveDepSetIds": [inner]}]
        graph["actions"].append({"targetId": targets[owner], "mnemonic": mnemonic, "arguments": arguments,
                                 "inputDepSetIds": [outer], "outputIds": [artifact(path) for path in outputs]})

    compiler = RATTLE + "/rattle"
    action("@@rattle+//:bootstrapped", "Genrule", [compiler], ["external/rattle+/build/rattle"], ["/bin/bash", "-c", ""])
    for kind in ("", "linux_"):
        hashes, checked = f"{RATTLE}/bazel/{kind}logic.hashes", f"{RATTLE}/bazel/checked_{kind}logic"
        action(f"@@rattle+//bazel:{kind}logic", "Action", [hashes], ["external/rattle+/library/Prim.antt"], ["hash"])
        action(f"@@rattle+//bazel:checked_{kind}logic", "RattleLogic", [checked], [compiler, hashes], ["check"])

    library = RATTLE + "/library/std/std.theorem"
    action("@@rattle+//library/std:std", "RattleTheorem", [library], [compiler], [compiler, "theorem"])

    def step(owner, mnemonic, command, crate, output, named=(), read=(), sources=(), more=(), beside=(), root=None):
        kind = "linux_" if command == "verdict" else ""
        hashes, checked = f"{RATTLE}/bazel/{kind}logic.hashes", f"{RATTLE}/bazel/checked_{kind}logic"
        arguments = [compiler, command, "--crate-name", crate, "--output", f"{BIN}/{output}", "--threads", "4",
                     "--logic-hashes", hashes, "--checked-logic", checked, "--logic",
                     "Prim=external/rattle+/library", *more]
        arguments += ["--logic", "Linux=external/rattle++linux+linux/src"] if command == "verdict" else []
        for flag, source in sources:
            arguments += [flag, source.split("/", 1)[1] + "=" + source] if flag else []
        for flag, name in named:
            arguments += [flag, f"{BIN}/{name}"] if flag else []
        arguments += ["--untracked", root] if root else []
        arguments += [library] if command == "verdict" else []
        arguments += [f"{BIN}/{name}" for flag, name in named if not flag]
        inputs = [compiler, hashes, checked, "external/rattle+/library/Prim.antt"]
        inputs += [f"{BIN}/{name}" for _, name in named] + [f"{BIN}/{name}" for name in read]
        inputs += ([root] if root else []) + ([library] if command == "verdict" else [])
        action(owner, mnemonic, [f"{BIN}/{output}"] + [f"{BIN}/{name}" for name in beside],
               inputs + [source for _, source in sources], arguments)

    code = [(None, path) for path in CODE]
    specs, proofs = [("--antt", path) for path in SPECS], [("--antt", path) for path in PROOFS]
    for crate, owner, tests in (("fang.tests", "//:fang.tests", ["--tests"]), ("fang", "//:fang", [])):
        step(owner, "RattleContracts", "contracts", "fang", crate + ".contracts", sources=code + specs, more=tests,
             root=ROOT, beside=[crate + ".contracts.below", crate + ".contracts.records", crate + ".contracts.cache"])
    step("//:fang.tests", "RattleTheorem", "theorem", "fang", "fang.tests.theorem", more=["--tests"], root=ROOT,
         sources=code + [("--spec", path) for path in SPECS] + proofs, beside=["fang.tests.theorem.cache"])
    step("//:fang.tests", "RattleTheorem", "theorem", "fang", "fang.tests.linked-theorem", more=["--tests"],
         named=[("--contracts", "fang.tests.contracts")], sources=code + proofs, root=ROOT,
         read=["fang.tests.contracts.below", "fang.tests.contracts.records"])
    step("//:fang", "RattleTheorem", "theorem", "fang", "fang.theorem", named=[("--contracts", "fang.contracts")],
         read=["fang.contracts.below", "fang.contracts.records"], sources=code + proofs, root=ROOT)
    step("//:fang", "RattleTyping", "typing", "fang", "fang.typing", named=[(None, "fang.theorem")])
    package, _, name = PROGRAM.rpartition("/")
    for crate, owner, library_crate, linked, root in (
            (HARNESS, "//:" + HARNESS, "fang.tests", "fang.tests.linked-theorem", checker.HARNESS_ROOT),
            (PROGRAM, f"//{package}:{name}", "fang", "fang.typing", PROGRAM_ROOT)):
        step(owner, "RattleTheorem", "theorem", crate.rpartition("/")[2], crate + ".theorem", root=root,
             named=[("--contracts", library_crate + ".contracts")], read=[library_crate + ".contracts.below"])
        step(owner, "RattleVerdict", "verdict", crate.rpartition("/")[2], crate + ".verdict", more=["--no-fallback"],
             named=[(None, linked), (None, crate + ".theorem")], beside=[crate + ".verdict.cache"])
    return graph


class Edit:
    """A copy of a graph to alter, with what a control needs to find its place."""

    def __init__(self, text):
        self.raw = json.loads(text)
        self.view = checker.Graph(self.raw)
        ending = "/fang.typing"
        self.directory = next(path[:-len(ending)] for path in self.view.paths.values() if path.endswith(ending)
                              and checker.OUTPUT_DIRECTORY.fullmatch(path[:-len(ending)]))
        self.last = max(int(row["id"]) for rows in ("targets", "pathFragments", "artifacts", "depSetOfFiles")
                        for row in self.raw[rows])

    def fresh(self):
        self.last += 1
        return self.last

    def path(self, output):
        return f"{self.directory}/{output}"

    def artifact(self, path):
        return self.view.only_artifact(path, "the control")

    def action(self, output):
        return self.view.only_producer(self.artifact(self.path(output)), "the control")

    def arguments(self, output):
        """The action's command, in one list that a control may change."""
        action = self.action(output)
        if "paramFiles" in action:
            action["arguments"] = self.view.arguments(action)
            del action["paramFiles"]
        return action["arguments"]

    def inputs(self, output):
        """The action's inputs, in one set of its own that a control may change."""
        action = self.action(output)
        row = {"id": self.fresh(), "directArtifactIds": sorted(self.view.inputs(action))}
        self.raw["depSetOfFiles"].append(row)
        self.view.sets[row["id"]] = row
        action["inputDepSetIds"] = [row["id"]]
        return row["directArtifactIds"]

    def new(self, path):
        parent = 0
        for label in path.split("/"):
            row = {"id": self.fresh(), "label": label}
            self.raw["pathFragments"].append(row | ({"parentId": parent} if parent else {}))
            parent = row["id"]
        identifier = self.fresh()
        self.raw["artifacts"].append({"id": identifier, "pathFragmentId": parent})
        self.view.paths[identifier] = path
        return identifier

    def target(self, label):
        for row in self.raw["targets"]:
            if row["label"] == label:
                return row["id"]
        self.raw["targets"].append({"id": self.fresh(), "label": label})
        return self.last

    def tool(self, output, flag):
        arguments = self.arguments(output)
        return arguments[0] if flag == "compiler" else arguments[arguments.index(flag) + 1]


def owner(output, label):
    return lambda edit: edit.action(output).__setitem__("targetId", edit.target(label))


def flags(output, *words):
    return lambda edit: edit.arguments(output).extend(words)


def unread(output, name):
    """The action no longer has this earlier file of the chain as an input."""
    return lambda edit: edit.inputs(output).remove(edit.artifact(edit.path(name)))


def unread_source(output, source):
    return lambda edit: edit.inputs(output).remove(edit.artifact(source))


def renamed(output, old, new):
    """The command names another path. `{}` stands for the output directory."""
    def change(edit):
        arguments = edit.arguments(output)
        arguments[arguments.index(old.format(edit.directory))] = new.format(edit.directory)
    return change


def given_as(output, path, flag):
    """The command gives this file under another flag. `{}` stands for the output directory."""
    def change(edit):
        arguments = edit.arguments(output)
        arguments[arguments.index(path.format(edit.directory)) - 1] = flag
    return change


def inserted(output, before, word):
    def change(edit):
        arguments = edit.arguments(output)
        arguments.insert(arguments.index(before.format(edit.directory)), word)
    return change


def valued(output, flag, value):
    def change(edit):
        arguments = edit.arguments(output)
        arguments[arguments.index(flag) + 1] = value
    return change


def extra_theorem(output, path, made_by=None):
    """The verdict takes and reads one more theorem, which the named target makes, or no action."""
    def change(edit):
        theorem = edit.new(path.format(edit.directory))
        edit.inputs(output).append(theorem)
        edit.arguments(output).append(path.format(edit.directory))
        if made_by:
            edit.raw["actions"].append({"targetId": edit.target(made_by), "mnemonic": "RattleTheorem",
                                        "arguments": ["/bin/true"], "inputDepSetIds": [], "outputIds": [theorem]})
    return change


def foreign_tools(outputs):
    """Every step runs a compiler of another repository, which a target of that repository makes."""
    def change(edit):
        path = edit.path("external/evil+/rattle")
        for output in outputs:
            other_tool(output, "compiler", path)(edit)
        edit.raw["actions"].append({
            "targetId": edit.target("@@evil+//:bootstrapped"), "mnemonic": "Genrule", "arguments": ["/bin/true"],
            "inputDepSetIds": [], "outputIds": [edit.artifact(path)]})
    return change


def instead(output, wanted, other):
    """The action reads and names another file of the chain in place of the wanted one."""
    def change(edit):
        inputs, arguments = edit.inputs(output), edit.arguments(output)
        inputs.remove(edit.artifact(edit.path(wanted)))
        inputs.append(edit.artifact(edit.path(other)))
        arguments[arguments.index(edit.path(wanted))] = edit.path(other)
    return change


def second_input(output, path):
    return lambda edit: edit.inputs(output).append(edit.new(path))


def twin(output):
    """A second action claims the same output."""
    return lambda edit: edit.raw["actions"].append(dict(edit.action(output)))


def other_tool(output, flag, path):
    """The action runs with another compiler or logic, which is its input too."""
    def change(edit):
        arguments, inputs = edit.arguments(output), edit.inputs(output)
        old = edit.tool(output, flag)
        new = path(old) if callable(path) else path.format(edit.directory)
        inputs.remove(edit.artifact(old))
        found = [identifier for identifier, value in edit.view.paths.items() if value == new]
        inputs.append(found[0] if found else edit.new(new))
        arguments[arguments.index(old)] = new
    return change


def untooled(output, flag):
    return lambda edit: edit.inputs(output).remove(edit.artifact(edit.tool(output, flag)))


def unchecked(output):
    """The checked logic of this action was made without the hashes that the action takes."""
    def change(edit):
        checked = edit.view.only_producer(edit.artifact(edit.tool(output, "--checked-logic")), "the control")
        row = {"id": edit.fresh(), "directArtifactIds": sorted(
            edit.view.inputs(checked) - {edit.artifact(edit.tool(output, "--logic-hashes"))})}
        edit.raw["depSetOfFiles"].append(row)
        checked["inputDepSetIds"] = [row["id"]]
    return change


def own_compiler(output):
    def change(edit):
        compiler = edit.view.only_producer(edit.artifact(edit.tool(output, "compiler")), "the control")
        compiler["targetId"] = edit.target("//:fang")
    return change


def swapped_logic(outputs, flags_of_tools=("--checked-logic", "--logic-hashes")):
    """Each of these steps takes, and reads, the logic or the hashes of the other kind of step."""
    def other(old):
        return old.replace("linux_", "") if "linux_" in old else old.replace("logic", "linux_logic")

    def change(edit):
        for output in outputs:
            for flag in flags_of_tools:
                other_tool(output, flag, other)(edit)
    return change


def maker(output, flag, label=None, mnemonic=None):
    """Another target, or another kind of action, makes the logic or the hashes that this step takes."""
    def change(edit):
        action = edit.view.only_producer(edit.artifact(edit.tool(output, flag)), "the control")
        if label:
            action["targetId"] = edit.target(label)
        if mnemonic:
            action["mnemonic"] = mnemonic
    return change


def moved_untracked(output, before=None):
    """`--untracked` stands at the end of the command, or before another word of it."""
    def change(edit):
        arguments = edit.arguments(output)
        arguments.remove("--untracked")
        arguments.insert(arguments.index(before) if before else len(arguments), "--untracked")
    return change


def logic_root(output, place):
    """The first source root of the step's logic is elsewhere."""
    def change(edit):
        arguments = edit.arguments(output)
        at = arguments.index("--logic") + 1
        arguments[at] = arguments[at].partition("=")[0] + "=" + place
    return change


def without_tool(output, flag, tool):
    """The action that makes this step's logic does not read the compiler, or the hashes."""
    def change(edit):
        made = edit.tool(output, flag)[len(edit.directory) + 1:]
        edit.inputs(made).remove(edit.artifact(edit.tool(output, tool)))
    return change


def without(output, flag):
    return lambda edit: edit.arguments(output).remove(flag)


def ledger(output):
    return lambda edit: edit.action(output)["outputIds"].append(edit.new(edit.path(output) + ".axioms"))


def written(source):
    """An action of the build writes what should be a source."""
    return lambda edit: edit.raw["actions"].append({
        "targetId": edit.target("//:written"), "mnemonic": "Genrule", "arguments": ["/bin/true"],
        "inputDepSetIds": [], "outputIds": [edit.artifact(source)]})


def claimed(name):
    """A second action claims a file that the chain reads without naming it."""
    return lambda edit: edit.raw["actions"].append({
        "targetId": edit.target("//:fang.tests"), "mnemonic": "RattleContracts", "arguments": ["/bin/true"],
        "inputDepSetIds": [], "outputIds": [edit.artifact(edit.path(name))]})


def unmade(output):
    def change(edit):
        action = edit.action(output)
        action["outputIds"] = [item for item in action["outputIds"] if int(item) != edit.artifact(edit.path(output))]
    return change


def controls(code, specs, proofs):
    """Each control: its name, a part of the reason the checker must give, and the change."""
    verdict, harness = PROGRAM + ".verdict", HARNESS + ".verdict"
    proof, spec = proofs[0], specs[0]
    outputs = ("fang.tests.contracts", "fang.tests.theorem", "fang.tests.linked-theorem", HARNESS + ".theorem",
               harness, "fang.contracts", "fang.theorem", "fang.typing", PROGRAM + ".theorem", verdict)
    std = "{}/external/rattle+/library/std/std.theorem"
    mapped = proof.split("/", 1)[1] + "=" + proof
    found = [
        # Owners and producers.
        ("the library with tests owns the production theorem", "unexpected producer of fang.theorem",
         owner("fang.theorem", "//:fang.tests")),
        ("the production library owns the linked test theorem", "unexpected producer of fang.tests.linked-theorem",
         owner("fang.tests.linked-theorem", "//:fang")),
        ("the production library owns the test theorem", "unexpected producer of fang.tests.theorem",
         owner("fang.tests.theorem", "//:fang")),
        ("another target owns the typing", "unexpected producer of fang.typing", owner("fang.typing", "//:other")),
        ("another harness owns the harness's verdict", f"unexpected producer of {harness}",
         owner(harness, "//:protocol_test_io_harness")),
        ("another program owns the production verdict", f"unexpected producer of {verdict}",
         owner(verdict, "//tests:other")),
        ("a theorem step makes the typing", "unexpected producer of fang.typing",
         lambda edit: edit.action("fang.typing").__setitem__("mnemonic", "RattleTheorem")),
        ("a second action makes the typing", "competing producer of fang.typing", twin("fang.typing")),
        ("a second action makes the production theorem", "competing producer of fang.theorem", twin("fang.theorem")),
        ("a second action makes the production verdict", f"competing producer of {verdict}", twin(verdict)),
        ("a second action makes the harness's verdict", f"competing producer of {harness}", twin(harness)),
        ("a second action makes the test contracts' records", "competing producer of fang.tests.contracts.records",
         claimed("fang.tests.contracts.records")),
        ("a second action makes what the production contracts pass on", "competing producer of fang.contracts.below",
         claimed("fang.contracts.below")),
        ("no action makes the test contracts", "competing producer of fang.tests.contracts",
         unmade("fang.tests.contracts")),
        ("a second configuration has a typing", "relocated output: fang.typing",
         lambda edit: edit.new("bazel-out/k8-opt/bin/fang.typing")),
        ("a second configuration has a production verdict", f"relocated output: {verdict}",
         lambda edit: edit.new(f"bazel-out/k8-opt/bin/{verdict}")),
        # Detached inputs: the chain is cut, or goes through another file.
        ("the production verdict does not read the typing", f"fang.typing for {verdict} is not an input",
         unread(verdict, "fang.typing")),
        ("the production verdict names a typing elsewhere", f"fang.typing for {verdict} is missing, repeated or replaced",
         renamed(verdict, "{}/fang.typing", "detached/fang.typing")),
        ("the production verdict reads a second typing", "a second input has the name of fang.typing",
         second_input(verdict, "detached/fang.typing")),
        ("the production verdict reads the theorem in place of the typing", f"fang.typing for {verdict} is not an input",
         instead(verdict, "fang.typing", "fang.theorem")),
        ("the production verdict does not read its program's theorem",
         f"{PROGRAM}.theorem for {verdict} is not an input", unread(verdict, PROGRAM + ".theorem")),
        ("the typing does not read the production theorem", "fang.theorem for fang.typing is not an input",
         unread("fang.typing", "fang.theorem")),
        ("the typing reads the test theorem", "fang.theorem for fang.typing is not an input",
         instead("fang.typing", "fang.theorem", "fang.tests.theorem")),
        ("the production theorem does not read its contracts", "fang.contracts for fang.theorem is not an input",
         unread("fang.theorem", "fang.contracts")),
        ("the production theorem reads the test contracts", "fang.contracts for fang.theorem is not an input",
         instead("fang.theorem", "fang.contracts", "fang.tests.contracts")),
        ("the production theorem does not read its contracts' records",
         "fang.contracts.records for fang.theorem is not an input", unread("fang.theorem", "fang.contracts.records")),
        ("the program's theorem does not read the library's contracts",
         f"fang.contracts for {PROGRAM}.theorem is not an input", unread(PROGRAM + ".theorem", "fang.contracts")),
        ("the harness's verdict does not read the linked theorem",
         f"fang.tests.linked-theorem for {harness} is not an input", unread(harness, "fang.tests.linked-theorem")),
        ("the harness's verdict reads the theorem that is not linked",
         f"fang.tests.linked-theorem for {harness} is not an input",
         instead(harness, "fang.tests.linked-theorem", "fang.tests.theorem")),
        ("the harness's verdict reads the production typing", f"fang.tests.linked-theorem for {harness} is not an input",
         instead(harness, "fang.tests.linked-theorem", "fang.typing")),
        ("the harness's verdict does not read its own theorem", f"{HARNESS}.theorem for {harness} is not an input",
         unread(harness, HARNESS + ".theorem")),
        ("the harness's verdict names its theorem twice", f"{HARNESS}.theorem for {harness} is missing, repeated",
         lambda edit: edit.arguments(harness).append(edit.path(HARNESS + ".theorem"))),
        ("the linked theorem does not read its contracts' records",
         "fang.tests.contracts.records for fang.tests.linked-theorem is not an input",
         unread("fang.tests.linked-theorem", "fang.tests.contracts.records")),
        ("the harness's theorem reads the production contracts",
         f"fang.tests.contracts for {HARNESS}.theorem is not an input",
         instead(HARNESS + ".theorem", "fang.tests.contracts", "fang.contracts")),
        # Sources.
        ("the production theorem does not read the proofs", f"fang.theorem does not read the source {proof}",
         unread_source("fang.theorem", proof)),
        ("the linked test theorem does not read the proofs", f"fang.tests.linked-theorem does not read the source {proof}",
         unread_source("fang.tests.linked-theorem", proof)),
        ("the test theorem does not read the proofs", f"fang.tests.theorem does not read the source {proof}",
         unread_source("fang.tests.theorem", proof)),
        ("the production theorem does not read the code", f"fang.theorem does not read the source {code[0]}",
         unread_source("fang.theorem", code[0])),
        ("the production contracts do not read the specification", f"fang.contracts does not read the source {spec}",
         unread_source("fang.contracts", spec)),
        ("the test contracts do not read the specification", f"fang.tests.contracts does not read the source {spec}",
         unread_source("fang.tests.contracts", spec)),
        ("another file has the proofs' name in the production theorem", f"fang.theorem does not take {proof} as --antt",
         renamed("fang.theorem", mapped, proof.split("/", 1)[1] + "=detached/" + proof)),
        ("a second file has the proofs' name in the production theorem", f"fang.theorem does not take {proof} as --antt",
         flags("fang.theorem", "--antt", proof.split("/", 1)[1] + "=detached/" + proof)),
        ("the test theorem takes the specification as a proof", f"fang.tests.theorem does not take {spec} as --spec",
         lambda edit: (lambda arguments: arguments.__setitem__(
             arguments.index(spec.split("/", 1)[1] + "=" + spec) - 1, "--antt"))(edit.arguments("fang.tests.theorem"))),
        ("an action of the build writes the proofs", f"fang.tests.theorem does not read the source {proof}",
         written(proof)),
        # Crates, roots and the place of each file in its command.
        ("the production theorem is a step of another crate", "fang.theorem is not a step of the crate fang",
         valued("fang.theorem", "--crate-name", "other")),
        ("the harness's verdict is a step of another crate", f"{harness} is not a step of the crate {HARNESS}",
         valued(harness, "--crate-name", "protocol_test_io_harness")),
        ("the typing takes a second plain word", "unexpected plain words in the command of fang.typing",
         flags("fang.typing", "detached/extra.theorem")),
        ("the production verdict takes the typing as bodies", f"unexpected plain words in the command of {verdict}",
         inserted(verdict, "{}/fang.typing", "--bodies")),
        ("the production verdict takes its two theorems in the other order",
         f"unexpected plain words in the command of {verdict}",
         lambda edit: (lambda arguments: arguments.append(arguments.pop(arguments.index(edit.path("fang.typing")))))(
             edit.arguments(verdict))),
        ("the production theorem takes its contracts as an interface",
         "fang.contracts for fang.theorem is not given once as --contracts",
         given_as("fang.theorem", "{}/fang.contracts", "--interface")),
        ("the harness's theorem takes the test contracts as an interface",
         f"fang.tests.contracts for {HARNESS}.theorem is not given once as --contracts",
         given_as(HARNESS + ".theorem", "{}/fang.tests.contracts", "--interface")),
        ("a flag stands where the production verdict needs a value", f"--bodies has no value in the command of {verdict}",
         inserted(verdict, "--no-fallback", "--bodies")),
        ("the production verdict takes a theorem of the project as a library's",
         f"unexpected plain words in the command of {verdict}", extra_theorem(verdict, "{}/other.theorem", "//:other")),
        ("the production verdict takes a library theorem that no action makes",
         "missing or competing producer of a library theorem",
         extra_theorem(verdict, "{}/external/rattle+/library/other/other.theorem")),
        ("the production verdict takes a library theorem that the project makes",
         "which is not a theorem of the compiler's library",
         extra_theorem(verdict, "{}/external/rattle+/library/other/other.theorem", "//:fang")),
        ("the harness's verdict does not read a library theorem that it takes",
         "which is not a theorem of the compiler's library",
         lambda edit: edit.inputs(harness).remove(edit.artifact(std.format(edit.directory)))),
        # The compiler and the logic.
        ("every step runs a compiler of another repository", "unexpected compiler", foreign_tools(outputs)),
        ("the production verdict runs another compiler", f"{verdict} has another compiler",
         other_tool(verdict, "compiler", "{}/external/other+/rattle")),
        ("the production theorem runs another program", "wrong command or output of fang.theorem",
         other_tool("fang.theorem", "compiler", "{}/external/rattle+/prover")),
        ("the compiler is not an input of the typing", "the compiler of fang.typing is not an input",
         untooled("fang.typing", "compiler")),
        ("the project makes its own compiler", "the compiler is not of the compiler's repository",
         own_compiler(verdict)),
        ("the production theorem takes the checked logic of a verdict",
         "fang.theorem does not take the --checked-logic of its step", swapped_logic(["fang.theorem"], ["--checked-logic"])),
        ("the production verdict takes a logic from elsewhere", f"{verdict} does not take the --checked-logic of its step",
         other_tool(verdict, "--checked-logic", "{}/external/other+/bazel/checked_linux_logic")),
        ("both verdicts take a logic that no action makes", f"{harness} does not take the --checked-logic of its step",
         lambda edit: [other_tool(output, "--checked-logic", "{}/external/other+/bazel/checked_linux_logic")(edit)
                       for output in (harness, verdict)]),
        ("the typing takes hashes that no action makes", "fang.typing does not take the --logic-hashes of its step",
         other_tool("fang.typing", "--logic-hashes", "{}/external/other+/bazel/logic.hashes")),
        # The logic of each step, when every step of a kind agrees on the wrong one.
        ("both verdicts take the logic and the hashes of the other steps",
         f"{harness} does not take the --checked-logic of its step", swapped_logic([harness, verdict])),
        ("every step but the verdicts takes the Linux logic and its hashes",
         "fang.tests.contracts does not take the --checked-logic of its step",
         swapped_logic([output for output in outputs if not output.endswith(".verdict")])),
        ("both verdicts take the hashes of the other steps", f"{harness} does not take the --logic-hashes of its step",
         swapped_logic([harness, verdict], ["--logic-hashes"])),
        ("every theorem takes the Linux logic and its hashes",
         "fang.tests.theorem does not take the --checked-logic of its step",
         swapped_logic([output for output in outputs if output.endswith("theorem")])),
        ("the typing takes the hashes of a verdict", "fang.typing does not take the --logic-hashes of its step",
         swapped_logic(["fang.typing"], ["--logic-hashes"])),
        ("another target of the compiler's repository checks the verdicts' logic",
         "the --checked-logic is not made by its target", maker(verdict, "--checked-logic", "@@rattle+//bazel:other")),
        ("the target of the other steps' logic checks the verdicts' logic",
         "the --checked-logic is not made by its target",
         maker(verdict, "--checked-logic", "@@rattle+//bazel:checked_logic")),
        ("the target of the Linux hashes writes the other steps' hashes",
         "the --logic-hashes is not made by its target",
         maker("fang.theorem", "--logic-hashes", "@@rattle+//bazel:linux_logic")),
        ("the verdicts' checked logic is made without the compiler", "was not made by the compiler",
         without_tool(verdict, "--checked-logic", "compiler")),
        ("the other steps' checked logic is made without the compiler", "was not made by the compiler",
         without_tool("fang.theorem", "--checked-logic", "compiler")),
        ("the production theorem takes a logic root outside the compiler's repository",
         "fang.theorem takes a logic root outside the compiler's repository",
         logic_root("fang.theorem", "detached/logic")),
        ("the production verdict takes a logic root of another repository",
         f"{verdict} takes a logic root outside the compiler's repository",
         logic_root(verdict, "external/other+/logic/src")),
        ("the harness's verdict takes one more logic root, outside the compiler's repository",
         f"{harness} takes a logic root outside the compiler's repository",
         flags(harness, "--logic", "Other=detached/logic")),
        ("the typing alone takes one more logic root of the compiler's repository",
         "fang.typing has other logic roots than the other steps of its kind",
         flags("fang.typing", "--logic", "Other=external/rattle+/logic/other/src")),
        ("the production verdict alone takes another logic root of the compiler's repository",
         f"{verdict} has other logic roots than the other steps of its kind",
         logic_root(verdict, "external/rattle+/logic/other/src")),
        ("an action of another kind makes the checked logic of the other steps",
         "the --checked-logic is not made by its target", maker("fang.typing", "--checked-logic", mnemonic="Genrule")),
        ("the checked logic is not an input of the production verdict",
         f"the --checked-logic of {verdict} is not an input", untooled(verdict, "--checked-logic")),
        ("the logic hashes are not an input of the production theorem",
         "the --logic-hashes of fang.theorem is not an input", untooled("fang.theorem", "--logic-hashes")),
        ("the verdicts' logic was checked without their hashes", "was not checked against its hashes",
         unchecked(verdict)),
        # Commands.
        ("the production verdict is a typing step", f"wrong command or output of {verdict}",
         lambda edit: edit.arguments(verdict).__setitem__(1, "typing")),
        ("the typing writes elsewhere", "wrong command or output of fang.typing",
         renamed("fang.typing", "{}/fang.typing", "{}/other.typing")),
        ("the production verdict has no --no-fallback", f"{verdict} needs --no-fallback 1 times",
         lambda edit: edit.arguments(verdict).remove("--no-fallback")),
        ("the harness's verdict has no --no-fallback", f"{harness} needs --no-fallback 1 times",
         lambda edit: edit.arguments(harness).remove("--no-fallback")),
        ("the production verdict has --no-fallback twice", f"{verdict} needs --no-fallback 1 times",
         flags(verdict, "--no-fallback")),
        ("the test theorem has --tests twice", "fang.tests.theorem needs --tests 1 times",
         flags("fang.tests.theorem", "--tests")),
        ("the production theorem has --untracked twice", "fang.theorem needs --untracked 1 times",
         flags("fang.theorem", "--untracked")),
        ("--untracked stands after the root of the production theorem",
         "--untracked does not stand before the root of fang.theorem", moved_untracked("fang.theorem")),
        ("--untracked stands before the crate's name in the harness's theorem",
         f"--untracked does not stand before the root of {HARNESS}.theorem",
         moved_untracked(HARNESS + ".theorem", "--crate-name")),
        ("--untracked stands before another word of the test contracts",
         "--untracked does not stand before the root of fang.tests.contracts",
         moved_untracked("fang.tests.contracts", "--output")),
        ("the typing has a flag that is not of its step", "fang.typing is made with the unexpected flag --trusted",
         flags("fang.typing", "--trusted")),
        ("the production verdict has a short flag that is not of its step",
         f"{verdict} is made with the unexpected flag -O0", flags(verdict, "-O0")),
        ("the production verdict declares an axiom ledger", f"declared axiom ledger of {verdict}", ledger(verdict)),
        ("the harness's verdict declares an axiom ledger", f"declared axiom ledger of {harness}", ledger(harness)),
    ]
    weakening = (("--fallback",), ("--fallback=true",), ("--no-fallback=false",), ("--axiom", "Prim.Axiom.lem"),
                 ("--axiom=Prim.Axiom.lem",), ("--unproved-module", "protocol-head_lines"),
                 ("--unproved-module=protocol-head_lines",), ("--unproved",),
                 ("--if-io-tests", "fang.tests.rti"), ("--sliced",))
    for output, root in (("fang.tests.contracts", ROOT), ("fang.tests.theorem", ROOT), ("fang.tests.linked-theorem", ROOT),
                         (HARNESS + ".theorem", checker.HARNESS_ROOT), ("fang.contracts", ROOT), ("fang.theorem", ROOT),
                         (PROGRAM + ".theorem", PROGRAM_ROOT)):
        found.append((f"{output} starts from another root", f"unexpected plain words in the command of {output}",
                      renamed(output, root, "detached/root.rt")))
        found.append((f"{output} does not read its root", f"{output} does not read its root {root}",
                      unread_source(output, root)))
    # Each flag without a value, missing where its step needs it and present where it does not.
    tested = ("fang.tests.contracts", "fang.tests.theorem", "fang.tests.linked-theorem")
    unrooted = ("fang.typing", harness, verdict)
    for output in outputs:
        if output in tested:
            found.append((f"{output} has no --tests", f"{output} needs --tests 1 times", without(output, "--tests")))
        else:
            found.append((f"{output} has --tests", f"{output} is made with the unexpected flag --tests"
                          if output in unrooted else f"{output} needs --tests 0 times", flags(output, "--tests")))
        if output in unrooted:
            found.append((f"{output} has --untracked", f"{output} is made with the unexpected flag --untracked",
                          flags(output, "--untracked")))
        else:
            found.append((f"{output} has no --untracked", f"{output} needs --untracked 1 times",
                          without(output, "--untracked")))
        if not output.endswith(".verdict"):
            found.append((f"{output} has --no-fallback", f"{output} is made with the unexpected flag --no-fallback",
                          flags(output, "--no-fallback")))
    for output in outputs:
        for words in weakening:
            found.append((f"{output} is made with {' '.join(words)}", f"{output} is made with {words[0]}",
                          flags(output, *words)))
    return found


def reversed_actions(edit):
    edit.raw["actions"].reverse()


def nested_inputs(edit):
    """Every action's inputs go one set deeper."""
    for action in edit.raw["actions"]:
        row = {"id": edit.fresh(), "transitiveDepSetIds": list(action.get("inputDepSetIds", []))}
        edit.raw["depSetOfFiles"].append(row)
        action["inputDepSetIds"] = [row["id"]]


def parameter_files(edit):
    """Every compiler command takes all but its first two words from a parameter file."""
    for action in edit.raw["actions"]:
        if action["mnemonic"].startswith("Rattle") and len(action["arguments"]) > 2 and "paramFiles" not in action:
            action["paramFiles"] = [{"execPath": "words.params", "arguments": action["arguments"][2:]}]
            action["arguments"] = action["arguments"][:2] + ["@words.params"]


def unrelated_action(edit):
    """Another harness may end at once without tests, and have its own files of other names."""
    row = {"id": edit.fresh(), "directArtifactIds": [edit.artifact(edit.path("fang.tests.linked-theorem"))]}
    edit.raw["depSetOfFiles"].append(row)
    edit.raw["actions"].append({
        "targetId": edit.target("//:another_io_harness"), "mnemonic": "RattleVerdict",
        "arguments": ["rattle", "verdict", "--if-io-tests", "x", "--fallback", "--axiom", "Prim.Axiom.lem"],
        "inputDepSetIds": [row["id"]], "outputIds": [edit.new(edit.path("another_io_harness.verdict"))]})


EQUIVALENT = (("the actions in the opposite order", reversed_actions), ("every input one set deeper", nested_inputs),
              ("commands in parameter files", parameter_files), ("an unrelated weaker verdict", unrelated_action))


def accepted(graph, wanted):
    """The record of a graph that the checker accepts."""
    with contextlib.redirect_stdout(io.StringIO()):
        return checker.check(graph, wanted)


# Text that the record's own guard would let through, so that only not copying it keeps it out.
MARKER = "kept-nowhere-91f2c7"


def threads(output):
    """A value that the checker does not compare is another one: the number of threads."""
    def change(edit):
        arguments = edit.arguments(output)
        if "--threads" in arguments:
            arguments[arguments.index("--threads") + 1] = MARKER
        else:
            arguments[2:2] = ["--threads", MARKER]
    return change


def environment(output):
    return lambda edit: edit.action(output).__setitem__("environmentVariables", [{"key": "TOKEN", "value": MARKER}])


def root_names(outputs):
    """Every step of one kind takes its first logic root under another name."""
    def change(edit):
        for output in outputs:
            arguments = edit.arguments(output)
            at = arguments.index("--logic") + 1
            arguments[at] = MARKER + "=" + arguments[at].partition("=")[2]
    return change


def configuration(edit):
    """The build configuration has another name, everywhere."""
    name = edit.directory.split("/")[1]
    renamed = json.loads(json.dumps(edit.raw).replace(name, MARKER))
    edit.raw.clear()
    edit.raw.update(renamed)


def texts(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from texts(item)
    elif isinstance(value, list):
        for item in value:
            yield from texts(item)
    elif isinstance(value, str):
        yield value


def record_controls(graph, code, specs, proofs, say=lambda line: None):
    """What the record keeps of an accepted graph: no command, and nothing that the checker did not compare."""
    wanted, text = checker.chains(code, specs, proofs), json.dumps(graph)

    def rows(record):
        return {row["output"]["path"]: row for chain in record["chains"].values() for row in chain}

    plain = accepted(json.loads(text), wanted)
    view, directory = checker.Graph(json.loads(text)), Edit(text).directory
    for output, row in rows(plain).items():
        arguments = view.arguments(view.only_producer(row["output"]["id"], output))
        if view.paths[row["output"]["id"]] != f"{directory}/{output}":
            raise AssertionError(f"the record names another artifact as {output}")
        if row["arguments"] != {"count": len(arguments), "sha256": hashlib.sha256(
                b"".join(arg.encode("utf-8") + b"\0" for arg in arguments)).hexdigest()}:
            raise AssertionError(f"the record does not have the count and the digest of the command of {output}")
        for file in [row[name] for name in ("compiler", "checked_logic", "logic_hashes", "root") if row[name]] + [
                *row["reads"], *row["sources"]]:
            if view.paths[file["id"]] not in (file["path"], f"{directory}/{file['path']}"):
                raise AssertionError(f"the record names another artifact as {file['path']} for {output}")
    # A label starts with two slashes, or with the name of its repository.
    if any((found.startswith("/") and not found.startswith("//")) or found.startswith("bazel-out")
           or " " in found for found in texts(plain)):
        raise AssertionError("the record keeps a path that is not relative, or other text")
    for row in plain["tools"]:
        if view.paths[row["id"]] != f"{directory}/{row['path']}":
            raise AssertionError(f"the record names another artifact as {row['path']}")
    say(f"the record of the unchanged graph has {len(rows(plain))} commands as a count and a digest, and each "
        "file by a relative path and its id")

    # An equivalent graph binds the same: a command in parameter files has the digest of the whole command.
    for name, change in EQUIVALENT:
        edit = Edit(text)
        change(edit)
        record = accepted(edit.raw, wanted)
        if record | {"actions_in_graph": 0} != plain | {"actions_in_graph": 0}:
            raise AssertionError(f"the record differs for an equivalent graph: {name}")
        say(f"the same record: {name}")

    outputs = sorted(rows(plain))
    kinds = [[output for output in outputs if (rows(plain)[output]["step"] == "verdict") == final]
             for final in (True, False)]
    # Each case: what is altered, which commands it is in, and which digests it must and may change there.
    cases = [(f"{output} has another number of threads", threads(output), [output], {"arguments"}, set())
             for output in outputs]
    cases += [(f"{output} runs with one more environment variable", environment(output), [], set(), set())
              for output in outputs]
    cases += [("the verdicts take a logic root under another name", root_names(kinds[0]), kinds[0],
               {"arguments", "logic_roots"}, set()),
              ("the other steps take a logic root under another name", root_names(kinds[1]), kinds[1],
               {"arguments", "logic_roots"}, set()),
              ("another target of its repository makes the compiler",
               maker(outputs[0], "compiler", label=f"@@{checker.COMPILER_REPOSITORY}//{MARKER}:made"), [], set(),
               set()),
              ("another kind of action makes the compiler", maker(outputs[0], "compiler", mnemonic=MARKER), [],
               set(), set()),
              ("the build configuration has another name", configuration, outputs, {"arguments"}, {"logic_roots"})]
    cases += [(f"another kind of action makes the hashes of the logic of {kind[0]}",
               maker(kind[0], "--logic-hashes", mnemonic=MARKER), [], set(), set()) for kind in kinds]
    for name, change, changed, must, may in cases:
        edit = Edit(text)
        change(edit)
        if MARKER not in json.dumps(edit.raw):
            raise AssertionError(f"nothing was altered: {name}")
        record = accepted(edit.raw, wanted)
        if MARKER in json.dumps(record):
            raise AssertionError(f"the record keeps text that the checker did not compare: {name}")
        if record | {"chains": None} != plain | {"chains": None} or list(record["chains"]) != list(plain["chains"]):
            raise AssertionError(f"{name}: the record differs outside the commands")
        for output, row in rows(record).items():
            differs = {key for key in row if row[key] != rows(plain)[output][key]}
            least, most = (must, must | may) if output in changed else (set(), set())
            if not least <= differs <= most:
                raise AssertionError(f"{name}: the record of {output} differs in {sorted(differs)}, "
                                     f"not in {sorted(least)} to {sorted(most)}")
        say(f"scrubbed: {name}: not in the record, which "
            + (f"differs only in the digest of {' and of '.join(sorted(must | may))}" if must else "is the same"))
    return len(cases)


def run_controls(graph, code, specs, proofs, say=lambda line: None):
    """Require each control to be refused for its reason, and each equivalent graph to be accepted."""
    wanted, text = checker.chains(code, specs, proofs), json.dumps(graph)
    accepted(graph, wanted)
    found = controls(code, specs, proofs)
    if len({name for name, _, _ in found}) != len(found):
        raise AssertionError("two controls have one name")
    for name, reason, change in found:
        edit = Edit(text)
        change(edit)
        try:
            accepted(edit.raw, wanted)
        except AssertionError as error:
            if reason not in str(error):
                raise AssertionError(f"{name}: refused for another reason: {error}") from None
            say(f"refused: {name}: {error}")
        else:
            raise AssertionError(f"accepted: {name}")
    for name, change in EQUIVALENT:
        edit = Edit(text)
        change(edit)
        accepted(edit.raw, wanted)
        say(f"accepted: {name}")
    accepted(json.loads(text), wanted)
    say(f"accepted: the unchanged graph, after {len(found)} refused controls")
    record_controls(graph, code, specs, proofs, say)
    return len(found)


class ProofGraphTests(unittest.TestCase):
    def test_the_small_graph_has_both_chains(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            checker.check(small_graph(), checker.chains(CODE, SPECS, PROOFS))
        for line in ("//:fang: RattleTyping -> bazel-out/k8-fastbuild/bin/fang.typing",
                     f"//:{HARNESS}: RattleVerdict", "//tests:exchange_loopback: RattleVerdict",
                     "made by @@rattle+//:bootstrapped (Genrule)"):
            self.assertIn(line, output.getvalue())

    def test_each_control_is_refused_for_its_reason(self):
        lines = []
        count = run_controls(small_graph(), CODE, SPECS, PROOFS, lines.append)
        self.assertEqual(count, 240)
        self.assertEqual(sum(line.startswith("refused: ") for line in lines), count)
        self.assertEqual(sum(line.startswith("accepted: ") for line in lines), len(EQUIVALENT) + 1)

    def test_the_record_keeps_no_command_and_nothing_that_was_not_compared(self):
        lines = []
        self.assertEqual(record_controls(small_graph(), CODE, SPECS, PROOFS, lines.append), 27)
        self.assertEqual(sum(line.startswith("scrubbed: ") for line in lines), 27)
        record = accepted(small_graph(), checker.chains(CODE, SPECS, PROOFS))
        self.assertEqual(record["format"], "fang-proof-chains-2")
        for chain in record["chains"].values():
            for row in chain:
                self.assertEqual(sorted(row["arguments"]), ["count", "sha256"])
                self.assertTrue(all(isinstance(count, int) for count in row["flags"].values()))

    def test_text_of_another_form_is_not_kept(self):
        kept = {"path": "external/rattle+/bazel/logic.hashes", "owner": "@@rattle+//bazel:logic", "target": "//:fang",
                "flag": "--no-fallback=", "id": 7, "none": None, "rows": [{"sha256": "0" * 64}]}
        self.assertEqual(checker.scrubbed(kept), kept)
        for other in ("/home/runner/work/secret", "two words", "TOKEN=value", "a/../b", "x" * 201, 1.5, b"bytes",
                      "line\nbreak", "", "////etc/passwd:x", "@@rattle+///etc:x", "//a:/b", "a//b"):
            for value in (other, {"key": other}, [other], {"rows": [{"deep": other}]}):
                with self.assertRaisesRegex(AssertionError, "would keep text that is not a name") as raised:
                    checker.scrubbed(value)
                if isinstance(other, str) and len(other) > 3:
                    self.assertNotIn(other, str(raised.exception))
        with self.assertRaisesRegex(AssertionError, "would keep text that is not a name"):
            checker.scrubbed({"two words": 1})

    def test_the_whole_record_names_the_checked_out_head_the_base_and_the_pins(self):
        found = accepted(small_graph(), checker.chains(CODE, SPECS, PROOFS))
        head, base, pins = "a" * 40, "b" * 40, ["rattle=" + "c" * 40, "bazel=9.3.1"]
        whole = checker.whole_record(found, b"graph", head, base, pins, head)
        self.assertEqual((whole["head"], whole["base"], whole["toolchain"]),
                         (head, base, {"rattle": "c" * 40, "bazel": "9.3.1"}))
        self.assertEqual(whole["graph_sha256"], hashlib.sha256(b"graph").hexdigest())
        self.assertEqual(whole["chains"], found["chains"])
        for arguments, reason in (
                ((head, base, pins, "d" * 40), "is not the commit that is checked out"),
                ((head[:7], base, pins, head[:7]), "the head of the record is not a full commit id"),
                ((None, base, pins, head), "the head of the record is not a full commit id"),
                ((head, "master", pins, head), "the base of the record is not a full commit id"),
                ((head, None, pins, head), "the base of the record is not a full commit id"),
                ((head, base, ["rattle"], head), "each pinned version is given once"),
                ((head, base, ["rattle=1", "rattle=2"], head), "each pinned version is given once"),
                ((head, base, ["rattle=two words"], head), "would keep text that is not a name")):
            with self.assertRaisesRegex(AssertionError, reason):
                checker.whole_record(found, b"graph", *arguments)

    def test_a_control_that_changes_nothing_is_reported(self):
        graph = small_graph()
        original = controls

        def with_an_empty_control(code, specs, proofs):
            return [("nothing changes", "no reason", lambda edit: None)]

        globals()["controls"] = with_an_empty_control
        try:
            with self.assertRaisesRegex(AssertionError, "accepted: nothing changes"):
                run_controls(graph, CODE, SPECS, PROOFS)
        finally:
            globals()["controls"] = original

    def test_a_refusal_for_another_reason_is_reported(self):
        original = controls

        def with_a_wrong_reason(code, specs, proofs):
            return [("a wrong reason", "not this", owner("fang.typing", "//:other"))]

        globals()["controls"] = with_a_wrong_reason
        try:
            with self.assertRaisesRegex(AssertionError, "a wrong reason: refused for another reason"):
                run_controls(small_graph(), CODE, SPECS, PROOFS)
        finally:
            globals()["controls"] = original

    def test_a_graph_without_a_chain_file_is_refused(self):
        graph = small_graph()
        graph["actions"] = [action for action in graph["actions"] if action["mnemonic"] != "RattleTyping"]
        with self.assertRaisesRegex(AssertionError, "missing or competing producer of fang.typing"):
            accepted(graph, checker.chains(CODE, SPECS, PROOFS))

    def test_ids_may_be_text_but_not_repeated(self):
        graph = json.loads(json.dumps(small_graph()), parse_int=str)
        accepted(graph, checker.chains(CODE, SPECS, PROOFS))
        graph["artifacts"].append(dict(graph["artifacts"][0]))
        with self.assertRaisesRegex(AssertionError, "duplicate action graph id"):
            accepted(graph, checker.chains(CODE, SPECS, PROOFS))


if __name__ == "__main__":
    if len(sys.argv) == 1:
        unittest.main()
    args = checker.parser(__doc__).parse_args()
    run_controls(json.loads(args.graph.read_text(encoding="utf-8")), args.code, args.spec, args.proof,
                 lambda line: print(line, flush=True))
