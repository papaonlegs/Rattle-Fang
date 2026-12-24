"""Bind Fang's native verdicts to the actions that made their inputs.

Hosted CI only. `bazel aquery --output=jsonproto` over `deps()` of the tested
targets gives every action with its owner, its outputs, its inputs and its
whole command. This checker follows artifact ids through that graph. A file
name, a path in a command or a missing ledger alone is not evidence.

It checks two chains, each from the sources of a proof to a verdict:

    tests       contracts of the library with its tests -> its theorem alone,
                and its linked theorem -> the harness's theorem -> its verdict
    production  contracts of the library -> its theorem -> its typing
                -> the program's theorem -> its verdict

Of every file that a chain names it requires:

- one artifact with that exact path below the one output directory, and one
  action in the whole graph that produces it, of the expected owner and kind;
- that action runs the one compiler, which is its input and which the
  compiler's repository produces, with the checked logic and the logic hashes
  of its step, which are its inputs too; its command is read whole: every
  flag is of a known list, each takes its value, and none lets the step skip
  or weaken a proof;
- it reads the very artifacts that the earlier actions of the chain produce,
  takes each where its step takes one, and reads no other file of that name;
- it is the step of the expected crate and starts from the expected root
  file, and the actions of the library read the named sources: the code, its
  specifications and its proofs, each under its own name;
- its command has each flag without a value the number of times that its
  place in the chain needs: `--tests` once for the library with its tests and
  never for the production library or a program, `--untracked` once, as the
  word before the root file, `--no-fallback` once for a verdict;
- a verdict takes the checked Linux logic and its hashes, every other step
  the checked logic and its hashes, each made by its own target of the
  compiler's repository, the checked logic by an action that reads the
  compiler and those hashes; every source root of the logic is in the
  compiler's repository, and the steps of one kind take the same roots.

What the action that writes the hashes reads is not examined.

With `--record` it writes what it bound, and no command. For each of the ten
actions the record has the count and the SHA-256 of its whole command, how
often each flag occurs, and what the checker compared with an expected value:
the target, the kind of action, the crate, and the output, root, sources,
compiler, logic and earlier files of the chain, each as a path below the
output directory or the workspace with the id of the artifact in the graph.
It also has the makers of the compiler and the logic (the repository of
each, and the target and kind of action where the checker names them), the
count and SHA-256 of each kind of step's logic roots, the SHA-256 of the graph, the head and
the base commit, and the pinned versions that the workflow gives. A value
that the checker did not compare, such as the value of another flag, a logic
root's name, the name of the build configuration, the target that made the
compiler or an environment variable, is in a digest or nowhere. The record is
refused if any text in it is not a name, a label, a flag or a relative path.
That is the record to keep, in place of the whole graph.

Which commit the compiler's repository is at is not in the graph: the
workflow pins it and gives it to the record.
"""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import subprocess


# One produced file of a chain: its path below the output directory; the only
# target and kind of action that may produce it; the word after the compiler
# in its command; its crate; the root file it starts from, if it reads
# sources; the earlier files its command names once, each with its flag, or
# None for a plain word; the earlier files it reads without naming them; its
# sources, each with the flag that names it in the command, or None for one
# that is only read; and the flags without a value that its command has, each
# exactly once.
Link = collections.namedtuple("Link", "output owner mnemonic command crate root reads beside sources plain")

# The canonical name of the module `rattle` in a Bazel 9 workspace: the
# repository that makes the compiler, its logic and the theorems of its library.
COMPILER_REPOSITORY = "rattle+"
HARNESS_ROOT = f"external/{COMPILER_REPOSITORY}/bazel/harness/plain.rt"

# Flags with which the pinned compiler proves less: another try with fewer
# optimizations, a declared axiom, a module or a whole crate left unproved,
# a harness that ends at once when it finds no test with input or output, and
# a verdict over a slice of a crate. `--no-fallback` takes no value.
FORBIDDEN = ("--fallback", "--no-fallback=", "--axiom", "--unproved-module", "--unproved", "--if-io-tests",
             "--sliced")

# Every flag that the pinned rules give each step of these chains. All but
# three take one value.
PLAIN = {"--tests", "--untracked", "--no-fallback"}
COMMON = {"--crate-name", "--output", "--threads", "--logic", "--logic-hashes", "--checked-logic"}
ALLOWED = {
    "contracts": COMMON | {"--library-crates", "--tests", "--interface", "--codegen-interface", "--contracts",
                           "--antt", "--untracked"},
    "theorem": COMMON | {"--tests", "--interface", "--codegen-interface", "--contracts", "--antt", "--spec",
                         "--untracked"},
    "typing": COMMON | {"--contracts"},
    "verdict": COMMON | {"--bodies", "--no-fallback"},
}
OUTPUT_DIRECTORY = re.compile(r"bazel-out/[^/]+/bin")

# `logic_for` of the pinned rules: a verdict takes the checked Linux logic, and
# every other step the checked logic. For each of the two: where the checked
# logic and its hashes are below the compiler's repository, and the target and
# kind of action of that repository that makes each.
LOGIC = {
    True: {"--checked-logic": ("bazel/checked_linux_logic", "//bazel:checked_linux_logic", "RattleLogic"),
           "--logic-hashes": ("bazel/linux_logic.hashes", "//bazel:linux_logic", None)},
    False: {"--checked-logic": ("bazel/checked_logic", "//bazel:checked_logic", "RattleLogic"),
            "--logic-hashes": ("bazel/logic.hashes", "//bazel:logic", None)},
}


# What the record may keep as text: a label, a flag, or a name or relative path.
RECORD_FORMAT = "fang-proof-chains-2"
NAMES = r"[A-Za-z0-9_+.-]+(?:/[A-Za-z0-9_+.-]+)*"
KEPT = re.compile(rf"(?:@@[A-Za-z0-9_+.-]+)?//(?:{NAMES})?:{NAMES}|--[a-z-]+=?|{NAMES}")
COMMIT = re.compile(r"[0-9a-f]{40}")


def digest(words):
    """One SHA-256 of a list of words: each in UTF-8, followed by a zero byte."""
    found = hashlib.sha256()
    for word in words:
        found.update(word.encode("utf-8") + b"\0")
    return found.hexdigest()


def scrubbed(value, place="the record"):
    """The value as the record may keep it: counts, and text that is a name, a label, a flag or a relative path.

    Anything else is refused, without repeating it.
    """
    if isinstance(value, dict):
        return {scrubbed(key, place): scrubbed(item, f"{place}, {key}") for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrubbed(item, place) for item in value]
    if value is None or isinstance(value, int):
        return value
    if (not isinstance(value, str) or len(value) > 200 or not KEPT.fullmatch(value)
            or ".." in value.split("/")):
        raise AssertionError(f"{place} would keep text that is not a name, a label, a flag or a relative path")
    return value


def commit(value, what):
    if not COMMIT.fullmatch(value or ""):
        raise AssertionError(f"the {what} of the record is not a full commit id")
    return value


def chains(code, specs, proofs, root="src/lib.rt", harness="protocol_test_harness",
           program="tests/exchange_loopback", program_root="tests/exchange.rt"):
    """The two chains for these sources, the root harness and the program at `program`."""
    code = tuple((None, path) for path in code)
    proofs = tuple(("--antt", path) for path in proofs)
    package, _, name = program.rpartition("/")
    owner = f"//{package}:{name}"
    tested, rooted, final = ("--tests", "--untracked"), ("--untracked",), ("--no-fallback",)
    return {
        "tests": (
            Link("fang.tests.contracts", "//:fang.tests", "RattleContracts", "contracts", "fang", root, (), (),
                 code + tuple(("--antt", path) for path in specs), tested),
            Link("fang.tests.theorem", "//:fang.tests", "RattleTheorem", "theorem", "fang", root, (), (),
                 code + tuple(("--spec", path) for path in specs) + proofs, tested),
            Link("fang.tests.linked-theorem", "//:fang.tests", "RattleTheorem", "theorem", "fang", root,
                 (("--contracts", "fang.tests.contracts"),),
                 ("fang.tests.contracts.below", "fang.tests.contracts.records"), code + proofs, tested),
            Link(harness + ".theorem", "//:" + harness, "RattleTheorem", "theorem", harness, HARNESS_ROOT,
                 (("--contracts", "fang.tests.contracts"),), ("fang.tests.contracts.below",), (), rooted),
            Link(harness + ".verdict", "//:" + harness, "RattleVerdict", "verdict", harness, None,
                 ((None, "fang.tests.linked-theorem"), (None, harness + ".theorem")), (), (), final),
        ),
        "production": (
            Link("fang.contracts", "//:fang", "RattleContracts", "contracts", "fang", root, (), (),
                 code + tuple(("--antt", path) for path in specs), rooted),
            Link("fang.theorem", "//:fang", "RattleTheorem", "theorem", "fang", root,
                 (("--contracts", "fang.contracts"),), ("fang.contracts.below", "fang.contracts.records"),
                 code + proofs, rooted),
            Link("fang.typing", "//:fang", "RattleTyping", "typing", "fang", None, ((None, "fang.theorem"),), (), (),
                 ()),
            Link(program + ".theorem", owner, "RattleTheorem", "theorem", name, program_root,
                 (("--contracts", "fang.contracts"),), ("fang.contracts.below",), (), rooted),
            Link(program + ".verdict", owner, "RattleVerdict", "verdict", name, None,
                 ((None, "fang.typing"), (None, program + ".theorem")), (), (), final),
        ),
    }


def index(rows, value):
    result = {int(row["id"]): value(row) for row in rows}
    if len(result) != len(rows):
        raise AssertionError("duplicate action graph id")
    return result


class Graph:
    """Bazel's action graph, with its ids resolved."""

    def __init__(self, graph):
        self.targets = index(graph["targets"], lambda row: row["label"])
        fragments = index(graph["pathFragments"], lambda row: row)
        artifacts = index(graph["artifacts"], lambda row: int(row["pathFragmentId"]))
        self.sets = index(graph.get("depSetOfFiles", []), lambda row: row)
        self.actions = graph["actions"]

        resolved = {}

        def path(fragment):
            """A fragment's whole path. Each fragment is resolved once."""
            trail = []
            while fragment and fragment not in resolved:
                if fragment in trail:
                    raise AssertionError("cyclic artifact path")
                trail.append(fragment)
                fragment = int(fragments[fragment].get("parentId", 0))
            found = resolved[fragment] if fragment else ""
            for item in reversed(trail):
                found = (found + "/" if found else "") + fragments[item]["label"]
                resolved[item] = found
            return found

        self.paths = {identifier: path(fragment) for identifier, fragment in artifacts.items()}
        self.producers = collections.defaultdict(list)
        for action in self.actions:
            for identifier in action.get("outputIds", []):
                self.producers[int(identifier)].append(action)

    def owner(self, action):
        return self.targets[int(action["targetId"])]

    def inputs(self, action):
        """The ids of every artifact the action reads, through its nested input sets."""
        found, seen, pending = set(), set(), [int(item) for item in action.get("inputDepSetIds", [])]
        while pending:
            identifier = pending.pop()
            if identifier in seen:
                continue
            seen.add(identifier)
            item = self.sets[identifier]
            found.update(int(value) for value in item.get("directArtifactIds", []))
            pending.extend(int(value) for value in item.get("transitiveDepSetIds", []))
        return found

    def arguments(self, action):
        """The whole command, with every parameter file put in its place."""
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
                        raise AssertionError(f"unresolved or cyclic action parameter file: {name}")
                    yield from expand(params[name], seen | {name})
                else:
                    yield arg

        return list(expand(action["arguments"], set()))

    def only_artifact(self, path, what):
        found = [identifier for identifier, value in self.paths.items() if value == path]
        if len(found) != 1:
            raise AssertionError(f"missing or repeated artifact of {what}: {path}")
        return found[0]

    def only_producer(self, identifier, what):
        found = self.producers.get(identifier, [])
        if len(found) != 1:
            raise AssertionError(f"missing or competing producer of {what}: {self.paths[identifier]}")
        return found[0]


def base(path):
    return path.rsplit("/", 1)[-1]


def parse(link, arguments):
    """The options of a command, each with its value, and its plain words, after the compiler and the step."""
    for arg in arguments:
        if any(arg == flag or arg.startswith(flag if flag.endswith("=") else flag + "=") for flag in FORBIDDEN):
            raise AssertionError(f"{link.output} is made with {arg}")
    options, words, rest = [], [], iter(arguments[2:])
    for arg in rest:
        if not arg.startswith("-"):
            words.append(arg)
        elif arg not in ALLOWED[link.command]:
            raise AssertionError(f"{link.output} is made with the unexpected flag {arg}")
        elif arg in PLAIN:
            options.append((arg, None))
        else:
            value = next(rest, None)
            if value is None or value.startswith("-"):
                raise AssertionError(f"{arg} has no value in the command of {link.output}")
            options.append((arg, value))
    for flag in sorted(PLAIN):
        wanted = 1 if flag in link.plain else 0
        if options.count((flag, None)) != wanted:
            raise AssertionError(f"{link.output} needs {flag} {wanted} times")
    return options, words


def only_value(link, options, flag):
    found = [value for name, value in options if name == flag]
    if len(found) != 1:
        raise AssertionError(f"missing or repeated flag {flag} of {link.output}")
    return found[0]


def read_by_id(graph, inputs, identifier, what):
    """The action reads this very artifact, and no other file of its name."""
    path = graph.paths[identifier]
    if identifier not in inputs:
        raise AssertionError(f"{what} is not an input of its action: {path}")
    ending = "/" + base(path)
    if [other for other in inputs if other != identifier and ("/" + graph.paths[other]).endswith(ending)]:
        raise AssertionError(f"a second input has the name of {what}: {base(path)}")


def named_once(graph, arguments, identifier, what):
    """The command names this artifact's path once, and no other path of its name."""
    path = graph.paths[identifier]
    if [arg for arg in arguments if base(arg) == base(path)] != [path]:
        raise AssertionError(f"{what} is missing, repeated or replaced in the command: {path}")


def check_sources(graph, link, inputs, options):
    for flag, source in link.sources:
        identifier = graph.only_artifact(source, "a source")
        if identifier not in inputs or graph.producers.get(identifier):
            raise AssertionError(f"{link.output} does not read the source {source}")
        if flag:
            name = source.split("/", 1)[1]
            if [value for given, value in options if given == flag and value.startswith(name + "=")] != [
                    f"{name}={source}"]:
                raise AssertionError(f"{link.output} does not take {source} as {flag} {name}")


def check_words(graph, link, inputs, options, words, produced, library):
    """The step is of its crate, and its plain words are its root or the earlier files that it takes."""
    if only_value(link, options, "--crate-name") != link.crate:
        raise AssertionError(f"{link.output} is not a step of the crate {link.crate}")
    expected = [link.root] if link.root else []
    expected += [graph.paths[produced[name]] for flag, name in link.reads if flag is None]
    own = [word for word in words if not word.startswith(library)]
    if own != expected or (len(own) != len(words) and link.command != "verdict"):
        raise AssertionError(f"unexpected plain words in the command of {link.output}: {own}")
    for flag, name in link.reads:
        if flag and options.count((flag, graph.paths[produced[name]])) != 1:
            raise AssertionError(f"{name} for {link.output} is not given once as {flag}")
    if link.root:
        root = graph.only_artifact(link.root, "a root")
        if root not in inputs or graph.producers.get(root):
            raise AssertionError(f"{link.output} does not read its root {link.root}")
    # A verdict also takes the theorems of the compiler's library, which that repository makes.
    for word in words:
        if word.startswith(library):
            theorem = graph.only_artifact(word, "a library theorem")
            action = graph.only_producer(theorem, "a library theorem")
            if (theorem not in inputs or action["mnemonic"] not in ("RattleTheorem", "RattleTyping")
                    or not graph.owner(action).startswith(f"@@{COMPILER_REPOSITORY}//")):
                raise AssertionError(f"{link.output} takes {word}, which is not a theorem of the compiler's library")


def check_chain(graph, links, shared):
    """Check one chain and return what it bound.

    `shared` collects the compiler and the logic that the chains must agree on.
    """
    verdict = links[-1]
    if verdict.command != "verdict":
        raise AssertionError("a chain ends in its verdict")

    def below_an_output_directory(output):
        return [path for path in graph.paths.values()
                if path.endswith("/" + output) and OUTPUT_DIRECTORY.fullmatch(path[:-len(output) - 1])]

    found = below_an_output_directory(verdict.output)
    if len(found) != 1:
        raise AssertionError(f"missing, repeated or relocated output: {verdict.output}")
    directory = found[0][:-len(verdict.output) - 1]
    if shared.setdefault("directory", directory) != directory:
        raise AssertionError(f"{verdict.output} is in another output directory: {directory}")
    if any(base(path) == base(verdict.output) + ".axioms" for path in graph.paths.values()):
        raise AssertionError(f"declared axiom ledger of {verdict.output}")

    def at(identifier, **more):
        """A file as the record keeps it: its path below the output directory or the workspace, and its id."""
        path = graph.paths[identifier]
        return {"path": path[len(directory) + 1:] if path.startswith(directory + "/") else path,
                "id": identifier, **more}

    produced, record = {}, []
    for link in links:
        # Another configuration may not produce a file of the chain either.
        if below_an_output_directory(link.output) != [directory + "/" + link.output]:
            raise AssertionError(f"missing, repeated or relocated output: {link.output}")
        identifier = graph.only_artifact(directory + "/" + link.output, link.output)
        action = graph.only_producer(identifier, link.output)
        if (graph.owner(action), action["mnemonic"]) != (link.owner, link.mnemonic):
            raise AssertionError(
                f"unexpected producer of {link.output}: {graph.owner(action)} {action['mnemonic']}")
        arguments, inputs = graph.arguments(action), graph.inputs(action)
        if len(arguments) < 3 or base(arguments[0]) != "rattle" or arguments[1] != link.command:
            raise AssertionError(f"wrong command or output of {link.output}")
        options, words = parse(link, arguments)
        if only_value(link, options, "--output") != graph.paths[identifier]:
            raise AssertionError(f"wrong command or output of {link.output}")
        outputs = {graph.paths[int(output)]: int(output) for output in action["outputIds"]}
        if any(path.endswith(".axioms") for path in outputs):
            raise AssertionError(f"declared axiom ledger of {link.output}")

        # The compiler and the checked logic are inputs, by id. Every action has the same compiler,
        # and every action of one kind the same logic.
        tools = {"compiler": (arguments[0], "compiler"),
                 "--checked-logic": (only_value(link, options, "--checked-logic"), link.mnemonic),
                 "--logic-hashes": (only_value(link, options, "--logic-hashes"), link.mnemonic)}
        roots = tuple(value for flag, value in options if flag == "--logic")
        for value in roots:
            place = value.partition("=")[2].split("/")
            if (len(place) < 3 or place[0] != "external"
                    or not (place[1] == COMPILER_REPOSITORY or place[1].startswith(COMPILER_REPOSITORY + "+"))):
                raise AssertionError(f"{link.output} takes a logic root outside the compiler's repository: {value}")
        if not roots or shared.setdefault("roots", {}).setdefault(link.command == "verdict", roots) != roots:
            raise AssertionError(f"{link.output} has other logic roots than the other steps of its kind")
        for what, (place, _, _) in LOGIC[link.command == "verdict"].items():
            if tools[what][0] != f"{directory}/external/{COMPILER_REPOSITORY}/{place}":
                raise AssertionError(f"{link.output} does not take the {what} of its step: {tools[what][0]}")
        bound = {}
        for what, (path, kind) in tools.items():
            tool = bound[what] = graph.only_artifact(path, what)
            read_by_id(graph, inputs, tool, f"the {what} of {link.output}")
            named_once(graph, arguments, tool, f"the {what} of {link.output}")
            if shared.setdefault((what, kind), tool) != tool:
                raise AssertionError(f"{link.output} has another {what}: {path}")

        reads = tuple(name for _, name in link.reads)
        for name in reads + link.beside:
            graph.only_producer(produced[name], name)
            read_by_id(graph, inputs, produced[name], f"{name} for {link.output}")
        for name in reads:
            named_once(graph, arguments, produced[name], f"{name} for {link.output}")
        check_sources(graph, link, inputs, options)
        check_words(graph, link, inputs, options, words, produced, f"{directory}/external/{COMPILER_REPOSITORY}/")
        if link.root and arguments[arguments.index("--untracked") + 1:][:1] != [link.root]:
            raise AssertionError(f"--untracked does not stand before the root of {link.output}")
        for path, output in outputs.items():
            produced[path[len(directory) + 1:]] = output
        print(f"{link.owner}: {link.mnemonic} -> {graph.paths[identifier]}; {len(arguments)} arguments; reads "
              + (", ".join(reads + link.beside) or "no earlier file of its chain")
              + (" and " + ", ".join(source for _, source in link.sources) if link.sources else ""), flush=True)
        # What was compared with an expected value, and the digest of the rest. No command is kept.
        record.append({
            "output": at(identifier), "owner": link.owner, "mnemonic": link.mnemonic, "step": link.command,
            "crate": link.crate, "arguments": {"count": len(arguments), "sha256": digest(arguments)},
            "flags": dict(sorted(collections.Counter(flag for flag, _ in options).items())),
            "compiler": at(bound["compiler"]), "checked_logic": at(bound["--checked-logic"]),
            "logic_hashes": at(bound["--logic-hashes"]),
            "logic_roots": {"count": len(roots), "sha256": digest(roots)},
            "root": at(graph.only_artifact(link.root, "a root")) if link.root else None,
            "reads": [at(produced[name], **{"as": flag or "word"}) for flag, name in link.reads]
                     + [at(produced[name], **{"as": "input"}) for name in link.beside],
            "sources": [at(graph.only_artifact(source, "a source"), **{"as": flag or "input"})
                        for flag, source in link.sources]})
    return record


def check_tools(graph, shared):
    """The compiler's repository makes the compiler and the logic, each with one action of its own target."""
    directory = shared["directory"]
    compiler, repository = graph.paths[shared["compiler", "compiler"]], COMPILER_REPOSITORY
    if compiler != f"{directory}/external/{repository}/rattle":
        raise AssertionError(f"unexpected compiler: {compiler}")
    pinned = {f"{directory}/external/{repository}/{place}": (what, label, mnemonic)
              for step in LOGIC.values() for what, (place, label, mnemonic) in step.items()}
    made, tools = {}, {key: tool for key, tool in shared.items() if isinstance(key, tuple)}
    for key, tool in tools.items():
        if tool in made:
            continue
        path = graph.paths[tool]
        action = graph.only_producer(tool, key[0])
        if (not path.startswith(f"{directory}/external/{repository}/")
                or not graph.owner(action).startswith(f"@@{repository}//")):
            raise AssertionError(f"the {key[0]} is not of the compiler's repository: {path}")
        if key[0] != "compiler":
            what, label, mnemonic = pinned.get(path, (None, None, None))
            if (what != key[0] or graph.owner(action) != f"@@{repository}{label}"
                    or (mnemonic and action["mnemonic"] != mnemonic)):
                raise AssertionError(
                    f"the {key[0]} is not made by its target: {path}, {graph.owner(action)} ({action['mnemonic']})")
        # The record keeps of a maker what was compared: its repository always, its target and its kind of
        # action where the table above names them. The lines below print the rest, which the record does not keep.
        made[tool] = {"path": path, "id": tool, "repository": repository,
                      "said": (graph.owner(action), action["mnemonic"])}
        if key[0] != "compiler":
            made[tool] |= {"owner": graph.owner(action)} | ({"mnemonic": mnemonic} if mnemonic else {})
    if sorted(row["path"] for row in made.values()) != sorted([compiler, *pinned]):
        raise AssertionError("the chains do not use the compiler and both logics with their hashes")
    for kind in sorted({key[1] for key in tools if key[0] == "--checked-logic"}):
        # The compiler checked the logic, against the very hashes that the step takes.
        checked, hashes = tools["--checked-logic", kind], tools["--logic-hashes", kind]
        read = graph.inputs(graph.only_producer(checked, "--checked-logic"))
        if tools["compiler", "compiler"] not in read:
            raise AssertionError(f"the checked logic of {kind} was not made by the compiler")
        if hashes not in read:
            raise AssertionError(f"the checked logic of {kind} was not checked against its hashes")
    made = sorted(made.values(), key=lambda row: row["path"])
    for row in made:
        print(f"{row['path']}, made by {row['said'][0]} ({row['said'][1]})", flush=True)
    return [{key: value for key, value in row.items() if key != "said"} | {"path": row["path"][len(directory) + 1:]}
            for row in made]


def check(graph, wanted):
    """Check both chains and return the record of what they were bound to."""
    graph, shared = Graph(graph), {}
    bound = {name: check_chain(graph, links, shared) for name, links in wanted.items()}
    tools = check_tools(graph, shared)
    print(f"checked {' and '.join(wanted)}: every file by artifact id below {shared['directory']}, each flag "
          "without a value the number of times its step needs, the logic of each step, known flags with their "
          "values only, none of " + ", ".join(FORBIDDEN) + ", and no declared axiom ledger", flush=True)
    # Of the output directory only the form is checked, so the record has the paths below it and not its name.
    return scrubbed({"format": RECORD_FORMAT, "chains": bound, "tools": tools, "refused_flags": list(FORBIDDEN),
                     "actions_in_graph": len(graph.actions)})


def checked_out():
    """The commit of the checkout that this file is in."""
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1], check=True,
                          stdout=subprocess.PIPE, text=True, timeout=60).stdout.strip()


def whole_record(found, raw, head, base, pins, checkout):
    """The record to keep: what was bound, the graph it was read from, the two commits and the pinned versions."""
    if commit(head, "head") != checkout:
        raise AssertionError("the head of the record is not the commit that is checked out")
    toolchain = dict(pin.partition("=")[::2] for pin in pins)
    if len(toolchain) != len(pins) or not all(toolchain.values()):
        raise AssertionError("each pinned version is given once, as NAME=VERSION")
    return scrubbed(found | {"head": head, "base": commit(base, "base"), "toolchain": toolchain,
                             "graph_sha256": hashlib.sha256(raw).hexdigest()})


def parser(description):
    result = argparse.ArgumentParser(description=description)
    result.add_argument("graph", type=Path)
    result.add_argument("--code", action="append", default=[], required=True)
    result.add_argument("--spec", action="append", default=[], required=True)
    result.add_argument("--proof", action="append", default=[], required=True)
    result.add_argument("--record", type=Path, help="write what was bound here, as JSON, without any command")
    result.add_argument("--head", help="with --record: the commit that is checked out")
    result.add_argument("--base", help="with --record: the commit that the head is compared with")
    result.add_argument("--toolchain", action="append", default=[], metavar="NAME=VERSION",
                        help="with --record: a pinned version to name in it")
    return result


if __name__ == "__main__":
    args = parser(__doc__).parse_args()
    raw = args.graph.read_bytes()
    found = check(json.loads(raw.decode("utf-8")), chains(args.code, args.spec, args.proof))
    if args.record:
        # The record names the graph it was read from, which is not kept.
        whole = whole_record(found, raw, args.head, args.base, args.toolchain, checked_out())
        args.record.write_text(json.dumps(whole, indent=1, sort_keys=True) + "\n", encoding="utf-8")
