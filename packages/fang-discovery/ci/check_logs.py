"""Strict source-bound hosted native/AnTT diagnostics admission."""
import re

RAN = r"(?:action cache hit|disk cache hit|remote cache hit|internal|local|worker|(?:processwrapper|linux|darwin)-sandbox)"
PROCESSES = rf"INFO: \d+ process(?:es)?(?:: \d+ {RAN}(?:, \d+ {RAN})*)?\."

# The runner prints one line for each test, and at the end how many passed and failed.
REPORT = re.compile(r"^=+ Test output for //:discovery_test:\n(.*?)^=+\n", re.MULTILINE | re.DOTALL)
RESULT = re.compile(r"(?:ok {6}(fang_discovery::\S+)|FAILED  (fang_discovery::\S+): panicked)")
SUMMARY = re.compile(r"(\d+) passed, (\d+) failed")
# What Bazel prints after the report of a run, whole: nothing may stand between these lines or follow them. The target's
# result goes to standard output and the counts to standard error, so it stands after both counts or before them.
FOUND = (r"INFO: Found 1 test target\.\.\.\nTarget //:discovery_test up-to-date:\n  bazel-bin/discovery_test\.sh\n"
         r"INFO: Elapsed time: [\d.]+s, Critical Path: [\d.]+s\n")
TOO_BIG = (r"(?:There were tests whose specified size is too big\. Use the --test_verbose_timeout_warnings command line option "
           r"to see which ones these are\.\n)?")
BUILT = {True: PROCESSES + r"\nINFO: Build completed, 1 test FAILED, \d+ total actions?\n",
         False: PROCESSES + r"\nINFO: Build completed successfully, \d+ total actions?\n"}
TOLD = {True: r"//:discovery_test +FAILED in [\d.]+s\n  /\S+/testlogs/discovery_test/test\.log\n\nExecuted 1 out of 1 test: 1 fails locally\.\n" + TOO_BIG,
        False: r"//:discovery_test +PASSED in [\d.]+s\n\nExecuted 1 out of 1 test: 1 test passes\.\n" + TOO_BIG}
AFTER = {failed: re.compile(rf"{FOUND}(?:{BUILT[failed]}{TOLD[failed]}|{TOLD[failed]}{BUILT[failed]})\n?") for failed in (False, True)}
# A diagnostic of the compiler: its message, the place, the line of the source there, and a mark below it. Notes follow,
# each indented, up to an empty line.
PLACE = re.compile(r" +--> (\S+?):([1-9][0-9]*):([1-9][0-9]*)")
BAR, EXCERPT, MARK = re.compile(r" +\|"), re.compile(r" *([1-9][0-9]*) \| ?(.*)"), re.compile(r" +\| \^")
NOTE = re.compile(r" {4,}\S.*")
ACTION = re.compile(
    r"ERROR: \S+/BUILD\.bazel:[1-9][0-9]*:[1-9][0-9]*: Checking the theorem of (//:fang_discovery(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
    r"error executing RattleTheorem command \(from _library rule target \1\) .*")
OWNERS = ("//:fang_discovery", "//:fang_discovery.tests")
END = "ERROR: Build did NOT complete successfully"
FOOTER = "found 1 error"
HINT = "Use --sandbox_debug to see verbose messages from the sandbox and retain the sandbox build root for debugging"
# The compiler itself says when memory is short.
MEMORY = re.compile(r"antt: memory is short, so some of the \d+ jobs wait at times: \d+ MiB are left to take\. Under `ulimit -v` or "
                    r"`ulimit -d` each job's stack counts as 1 GiB")
# A line of Bazel's progress: how many actions and tests, then one action by the message of its kind and how it stands, or
# how many run.
TARGETS = r"\d+ targets?(?: and \d+ aspects?)?"
PROGRESS = re.compile(
    r"\[[\d,]+ / [\d,]+\] (?:\d+ / \d+ tests?; )?(?:no actions running|checking cached actions|\d+ actions?(?:, \d+)? running|(?:\[\w+\] )?"
    r"(?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing|RattlePublish|Action|BazelWorkspaceStatusAction|runfiles for|Checking the antt library|Copying|Creating symlink"
    r"|Creating (?:source manifest|runfiles tree)(?: for)?|Writing (?:file|script|repo mapping manifest for)|Executing genrule"
    r"|Symlink\w*|SolibSymlink) \S+(?: \[for tool\])?(?:; Downloading \S+(?:, [\d.]+ [KMG]?i?B(?: / [\d.]+ [KMG]?i?B)?)?)?"
    r"(?:; \d+s(?: [a-z]+(?:-[a-z]+)*(?:, [a-z]+(?:-[a-z]+)*)*)?)?(?: \.\.\. \(\d+ actions?(?:, \d+)? running\))?)")
# A word of trouble anywhere in a line that Bazel prints outside the output of an action or a test. Its count of actions
# that ran without a sandbox, "6 internal", is none.
BROKEN = re.compile(r"(?i)\b(?:fatal|errors?|fail(?:s|ed|ures?)?|panic(?:s|ked)?|thread '|crash(?:es|ed)?|killed|segmentation|"
                    r"traceback|stack overflow|out of memory|\w+error|signal \d+|sig[a-z]{3,4}|time(?:d )?out|terminated|abort\w*|internal (?:compiler )?error|dumped core)\b"
                    r"|^\s*found \d+ errors?|^\s*internal\b|overflowed its stack")
# Every kind of line that Bazel prints before a report or a trial and between the outputs of the actions. A line of any
# other kind refuses the run, and so does one with a word of trouble.
ORDINARY = re.compile(
    rf"\s*|{PROGRESS.pattern}|{MEMORY.pattern}|{PROCESSES}|Computing main repo mapping: (?:Fetching .*)?|Loading: (?:\d+ packages? loaded)?"
    rf"| {{4}}(?:currently loading: |Fetching ).*|Analyzing: (?:target \S+|\d+ targets) \(\d+ packages? loaded(?:, {TARGETS} configured)?\)"
    r"|Starting local Bazel server \([\d.]+\) and connecting to it\.\.\."
    rf"|INFO: (?:|Invocation ID: [\da-f-]{{36}}|Analyzed (?:target \S+|\d+ targets) \(\d+ packages? loaded, {TARGETS} configured\)\."
    r"|Found \d+ (?:test )?targets?\.\.\.|Elapsed time: [\d.]+s, Critical Path: [\d.]+s|Build completed successfully, \d+ total actions?"
    r"|From (?:Checking the [\w-]+ of|Running the [\w-]+ step of|Testing) \S+:)|Target \S+ up-to-date:|  bazel-bin/\S+")
# Two lines more in the summary of a build that proofs refused.
FAILED_BUILD = re.compile(r"Target //:fang_discovery failed to build|Use --verbose_failures to see the command lines of failed build steps\.")
# In a note of a diagnostic the compiler itself uses such words in these two phrases only.
PHRASES = re.compile(r"\bthe goal fails, where it asks for |\bIt did not look into ")
# Elsewhere in a note a word of trouble, of more kinds than above, refuses the run, and so does a note that starts as a
# message of its own. A part of a longer name is not such a word.
INNER = re.compile(r"(?i)(?<![\w.-])(?:fatal|\w*errors?|fail(?:s|ed|ures?|ing)?|panic\w*|crash\w*|killed|segfault|segmentation|traceback|overflow(?:ed)?"
                   r"|out of memory|\w*OutOfMemory\w*|signal|sig[a-z]{3,4}|time(?:d )?-?out|terminated|abort\w*|internal|dumped|\w*exception|unexpected"
                   r"|warning|did not|cannot|could not|unable)(?![\w.-]*\w)|(?:Error|Exception):|^\s*(?:info|debug|thread|rattle|antt|bazel|java)\b[^`]{0,3}[:']")

def unusual(lines):
    """The lines that Bazel does not print in a run without trouble."""
    return [line for line in lines if not ORDINARY.fullmatch(line) or BROKEN.search(line)]


def diagnostics(lines, whose, wrong, read):
    """Exactly one source-bound contract diagnostic, with the canonical singular footer.
    A longer or noncanonical diagnostic envelope is not a targeted rejection."""
    def place_of(shown):
        """The place of a diagnostic, if these four lines are what the compiler prints there."""
        found = [pattern.fullmatch(line) for pattern, line in zip((PLACE, BAR, EXCERPT, MARK), shown)]
        if len(found) != 4 or not all(found):
            return None
        path, line = found[0][1], int(found[0][2])
        column = int(found[0][3])
        if line <= 0 or column != 1:
            return None
        try:
            source = read(path).splitlines()[line - 1]
        except (IndexError, KeyError, OSError):
            return None
        return (path, line, column) if found[2].groups() == (str(line), source) and column <= len(source) else None

    errors, number = [], 0
    while number < len(lines):
        line = lines[number]
        if line == FOOTER:
            if len(errors) != 1:
                raise wrong(f"{whose} reports a one-error footer with {len(errors)} diagnostics")
            return errors, number + 1
        number += 1
        if line.startswith("error: "):
            place = place_of(lines[number:number + 4])
            if not place:
                raise wrong(f"{whose} reports an error without its place in a source: {line}")
            errors.append((line.removeprefix("error: "), *place))
            number += 4
            while number < len(lines) and NOTE.fullmatch(lines[number]) and not INNER.search(PHRASES.sub("", lines[number])):
                number += 1
            if number < len(lines) and lines[number].strip():
                raise wrong(f"unexpected output of {whose}: {lines[number]}")
        elif line.strip() and line != HINT and not MEMORY.fullmatch(line) and (not PROGRESS.fullmatch(line) or BROKEN.search(line)):
            raise wrong(f"unexpected output of {whose}: {line}")
    raise wrong("the output has no end")


def refusals(run, name, read):
    """The diagnostics of each theorem action in a build that proofs refused: {owner: [(message, path, line)]}.

    The output is read whole. Each of the two actions fails once, with exit
    code 1. Its diagnostics follow, no two alike, and then its count of them,
    which must be right. The build fails once, at the end. Any other error, a
    crash, or a diagnostic outside an action's own output refuses the run.
    `read` gives the text of a source as the build had it.
    """
    def wrong(what):
        return AssertionError(f"no targeted proof rejection for {name}: {what}")

    lines, found, number = run.stdout.splitlines(), {}, 0
    if run.returncode != 1:
        raise wrong(f"exit code {run.returncode}")
    while number < len(lines):
        line, number = lines[number], number + 1
        failed = ACTION.fullmatch(line)
        if failed and failed[1] not in found:
            found[failed[1]], taken = diagnostics(lines[number:], failed[1], wrong, read)
            number += taken
        elif line == END:
            if sorted(found) != sorted(OWNERS) or any(rest.strip() for rest in lines[number:]):
                raise wrong(f"both production and test theorem must reject it, and nothing after them: {sorted(found)}")
            return found
        elif line.startswith("INFO: Build completed successfully") or (not FAILED_BUILD.fullmatch(line) and unusual([line])):
            raise wrong(f"unattributed or repeated: {line}")
    raise wrong("the output has no end")



def require_native(run, names):
    if run.returncode != 0:
        raise AssertionError("native target status")
    text = run.stdout
    reports = list(REPORT.finditer(text))
    if len(reports) != 1:
        raise AssertionError("native exact report count")
    report = reports[0]
    if unusual(text[:report.start()].splitlines()):
        raise AssertionError("native unexpected prefix")
    if not AFTER[False].fullmatch(text[report.end():]):
        raise AssertionError("native strict terminal")
    lines = report[1].splitlines()
    if not lines or lines[-1] != f"{len(names)} passed, 0 failed":
        raise AssertionError("native exact summary")
    actual = []
    for line in lines[:-1]:
        m = RESULT.fullmatch(line)
        if not m or not m[1]:
            raise AssertionError("native unexpected test output")
        actual.append(m[1])
    if len(actual) != len(names) or set(actual) != set(names):
        raise AssertionError("native exact test names")
    return actual


def expected_declaration(source, function):
    decl = [(i, line) for i, line in enumerate(source.splitlines(), 1)
            if re.match(r"^pub\(super\) fn " + function + r"\b", line)]
    if len(decl) != 1:
        raise AssertionError("wrong proof declaration anchor")
    return decl[0]


def require_mutation(run, function, source):
    line, _ = expected_declaration(source, function)
    want = ("`policy-" + function + "` has goals that its tactic doesn't prove", "src/policy.rt", line)
    def read(path):
        if path != "src/policy.rt":
            raise KeyError(path)
        return source
    result = refusals(run, function, read)
    if set(result) != set(OWNERS) or any(len(errors) != 1 or errors[0][:3] != want
            or errors[0][3] != 1
            for errors in result.values()):
        raise AssertionError("wrong exact dual-owner goal")
    return {owner: {"goal": want[0], "path": want[1], "line": line, "column": result[owner][0][3], "footer": 1}
            for owner in sorted(result)}


def native_controls(run, names):
    from types import SimpleNamespace
    text = run.stdout
    marker = "ok      " + names[0]
    report = REPORT.search(text)
    assert report is not None
    transforms = (
        text.replace(marker + "\n", "", 1),
        text.replace(marker, marker + "\n" + marker, 1),
        text.replace(marker, marker + " unexpected", 1),
        text.replace("8 passed, 0 failed", "7 passed, 0 failed", 1),
        text.replace("8 passed, 0 failed", "8 passed, 1 failed", 1),
        "[1 / 9] ERROR: unrelated\n" + text,
        "INFO: fatal unexpected\n" + text,
        text + "INFO: fatal unrelated\n",
        text[:report.end()] + "found nope errors\n" + text[report.end():],
        text[:report.start()] + report[0] + text[report.start():],
    )
    for changed in transforms:
        if changed == text:
            raise AssertionError("native no-op control")
        try:
            require_native(SimpleNamespace(returncode=0, stdout=changed), names)
        except AssertionError:
            pass
        else:
            raise AssertionError("native corrupted log accepted")
    return len(transforms)


def mutation_controls(run, function, source):
    from types import SimpleNamespace
    text = run.stdout
    goal = "error: " + "`policy-" + function + "` has goals that its tactic doesn't prove"
    line, _ = expected_declaration(source, function)
    marker = FOOTER
    header = next((line for line in text.splitlines() if ACTION.fullmatch(line)), None)
    if header is None:
        raise AssertionError("missing actual mutation header")
    def altered_header(transform):
        changed, count = re.subn(r"(/BUILD\.bazel:)([1-9][0-9]*):([1-9][0-9]*):",
                                 lambda m: m[1] + transform(m[2], m[3]) + ":", header, count=1)
        if count != 1 or changed == header:
            raise AssertionError("wrong actual header location control anchor")
        return text.replace(header, changed, 1)
    unicode_digits = str.maketrans("0123456789", "\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")
    transforms = (
        text.replace(goal, "error: unrelated", 1),
        text.replace(goal, goal + "\nerror: unrelated", 1),
        text.replace(marker, "found 2 errors", 1),
        text.replace(marker, "found nope errors", 1),
        text.replace(marker, "found 01 error", 1),
        text.replace(marker, "found \u0661 error", 1),
        text.replace(marker, "found 1 errors", 1),
        text.replace(marker, "[1 / 9] error: unrelated\n" + marker, 1),
        text.replace(marker, "[1 / 9] found 2 errors\n" + marker, 1),
        text.replace(marker, "INFO: fatal unrelated\n" + marker, 1),
        text.replace(marker, "found 0 errors\n" + marker, 1),
        text.replace("//:fang_discovery.tests failed:", "//:fang_discovery failed:", 1),
        text.replace("src/policy.rt:", "src/lib.rt:", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:{line}:2", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:0{line}:1", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:{line}:01", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:{line}:\u0661", 1),
        text.replace(f"src/policy.rt:{line}:1", "src/policy.rt:" + str(line).translate(unicode_digits) + ":1", 1),
        altered_header(lambda row, col: "0" + row + ":" + col),
        altered_header(lambda row, col: row + ":0" + col),
        altered_header(lambda row, col: row.translate(unicode_digits) + ":" + col),
        altered_header(lambda row, col: row + ":" + col.translate(unicode_digits)),
        text.replace("| ^\n", "|  ^\n", 1),
        text + "INFO: fatal unrelated\n",
        text.replace(END, END + "\n" + END, 1),
    )
    for changed in transforms:
        if changed == text:
            raise AssertionError("mutation no-op log control")
        try:
            require_mutation(SimpleNamespace(returncode=1, stdout=changed), function, source)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupted dual-owner log accepted")
    if len(transforms) != 25:
        raise AssertionError("wrong exact corrupted mutation log inventory")
    return len(transforms)
