"""Strict source-bound hosted native/AnTT diagnostics admission."""
import re

RAN = r"(?:action cache hit|disk cache hit|remote cache hit|internal|local|worker|(?:processwrapper|linux|darwin)-sandbox)"
PROCESSES = rf"INFO: \d+ process(?:es)?(?:: \d+ {RAN}(?:, \d+ {RAN})*)?\."

# The runner prints one line for each test, and at the end how many passed and failed.
REPORT = re.compile(r"^=+ Test output for //:session_test:\n(.*?)^=+\n", re.MULTILINE | re.DOTALL)
RESULT = re.compile(r"(?:ok {6}(fang_session::\S+)|FAILED  (fang_session::\S+): panicked)")
SUMMARY = re.compile(r"(\d+) passed, (\d+) failed")
# What Bazel prints after the report of a run, whole: nothing may stand between these lines or follow them. The target's
# result goes to standard output and the counts to standard error, so it stands after both counts or before them.
FOUND = (r"INFO: Found 1 test target\.\.\.\nTarget //:session_test up-to-date:\n  bazel-bin/session_test\.sh\n"
         r"INFO: Elapsed time: [\d.]+s, Critical Path: [\d.]+s\n")
TOO_BIG = (r"(?:There were tests whose specified size is too big\. Use the --test_verbose_timeout_warnings command line option "
           r"to see which ones these are\.\n)?")
BUILT = {True: PROCESSES + r"\nINFO: Build completed, 1 test FAILED, \d+ total actions?\n",
         False: PROCESSES + r"\nINFO: Build completed successfully, \d+ total actions?\n"}
TOLD = {True: r"//:session_test +FAILED in [\d.]+s\n  /\S+/testlogs/session_test/test\.log\n\nExecuted 1 out of 1 test: 1 fails locally\.\n" + TOO_BIG,
        False: r"//:session_test +PASSED in [\d.]+s\n\nExecuted 1 out of 1 test: 1 test passes\.\n" + TOO_BIG}
# Pinned Bazel 9.3.1 observed variants. The one optional completion row
# occurs only between Found and Target (Atuin job 160188599473); its
# canonical positive completed count must equal the actual build footer.
# The two literal empty INFO separators occurred only in the build-first
# order after the build footer and after the test result/size note
# (Atuin job 160074378177, Fang job 160076553671). The existing reverse
# order is observed in Fang job 159901949792. No generic INFO acceptance.
FOUND_LINE = r"INFO: Found 1 test target\.\.\.\n"
COMPLETE = r"(?:\[(?P<complete>[1-9][0-9]{0,19}) / (?P=complete)\] 1 / 1 tests; no actions running\n)?"
SUCCESS_FOUND = FOUND.replace(FOUND_LINE, FOUND_LINE + COMPLETE, 1)
EMPTY_INFO = r"(?:INFO: \n)?"
SUCCESS_FORWARD = BUILT[False] + EMPTY_INFO + TOLD[False] + EMPTY_INFO
AFTER = {
    True: re.compile(rf"{FOUND}(?:{BUILT[True]}{TOLD[True]}|{TOLD[True]}{BUILT[True]})\n?"),
    False: re.compile(rf"{SUCCESS_FOUND}(?:{SUCCESS_FORWARD}|{TOLD[False]}{BUILT[False]})\n?"),
}
# A diagnostic of the compiler: its message, the place, the line of the source there, and a mark below it. Notes follow,
# each indented, up to an empty line.
PLACE = re.compile(r" +--> (\S+?):(\d+):(\d+)")
BAR, EXCERPT, MARK = re.compile(r" +\|"), re.compile(r" *(\d+) \| ?(.*)"), re.compile(r" +\| \^")
NOTE = re.compile(r" {4,}\S.*")
ACTION = re.compile(
    r"ERROR: \S+/BUILD\.bazel:\d+:\d+: Checking the theorem of (//:fang_session(?:\.tests)?) failed: \(Exit 1\): rattle failed: "
    r"error executing RattleTheorem command \(from _library rule target \1\) .*")
OWNERS = ("//:fang_session", "//:fang_session.tests")
END = "ERROR: Build did NOT complete successfully"
FOOTER = re.compile(r"found (\d+) errors?")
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
FAILED_BUILD = re.compile(r"Target //:fang_session failed to build|Use --verbose_failures to see the command lines of failed build steps\.")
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
    """The refusals that a theorem action or the quick trial prints: [(message, path, line)] and how many lines they
    take. No two are alike, each shows the line of the source at its place, and the compiler's count of them ends them."""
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
        counted = FOOTER.fullmatch(line)
        if counted:
            if not errors or len(errors) != int(counted[1]) or len(set(errors)) != len(errors):
                raise wrong(f"{whose} reports {line}, with {len(errors)} at a place in a source")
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



# Native output is a captured UTF-8 LF record stream, not splitlines()
# text with implicit CR/VT/FF/NEL or Unicode line-separator normalization.
NATIVE_NON_LF_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f-\x9f\u2028\u2029]")


def require_native(run, names):
    if run.returncode != 0:
        raise AssertionError("native target status")
    text = run.stdout
    if not text.endswith("\n") or NATIVE_NON_LF_CONTROL.search(text):
        raise AssertionError("native output is not exact LF records")
    reports = list(REPORT.finditer(text))
    if len(reports) != 1:
        raise AssertionError("native exact report count")
    report = reports[0]
    prefix = text[:report.start()].split("\n")
    if any(line.startswith("INFO: Build completed successfully") for line in prefix):
        raise AssertionError("native success terminal before report")
    if unusual(prefix):
        raise AssertionError("native unexpected prefix")
    terminal = text[report.end():]
    matched = AFTER[False].fullmatch(terminal)
    if matched is None:
        raise AssertionError("native strict terminal")
    if (matched["complete"] is not None and
            re.findall(r"(?m)^INFO: Build completed successfully, ([1-9][0-9]{0,19}) total actions?\n",
                       terminal) != [matched["complete"]]):
        raise AssertionError("wrong completed native test action count")
    if not report[1].endswith("\n"):
        raise AssertionError("native report lacks final LF")
    lines = report[1][:-1].split("\n")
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
        text.replace("6 passed, 0 failed", "5 passed, 0 failed", 1),
        text.replace("6 passed, 0 failed", "6 passed, 1 failed", 1),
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
    return len(transforms) + native_terminal_controls(run, names) + native_line_controls(run, names)


def native_line_controls(run, names):
    """Refuse an earlier success footer and non-LF report records in the actual native log."""
    from types import SimpleNamespace
    text = run.stdout
    report = REPORT.search(text)
    assert report is not None
    footer = re.findall(r"(?m)^INFO: Build completed successfully, [0-9]+ total actions?\n", text[report.end():])
    if len(footer) != 1:
        raise AssertionError("wrong actual native success footer anchor")
    first, separator, _ = report[1].partition("\n")
    if separator != "\n" or not first.startswith("ok      "):
        raise AssertionError("wrong actual interior native row anchor")
    offset = report.start(1) + len(first)
    if text[offset:offset+1] != "\n":
        raise AssertionError("wrong actual native LF anchor")
    non_lf = ("\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85",
              "\u2028", "\u2029", "\x00", "\t", "\x1b", "\x7f", "\x80", "\r\n")
    corruptions = [
        (text[:offset] + char + text[offset+1:], "native output is not exact LF records")
        for char in non_lf
    ]
    corruptions += [
        (text[:report.start()] + footer[0] + text[report.start():], "native success terminal before report"),
        (text[:report.start()] + "\v\n" + text[report.start():], "native output is not exact LF records"),
        (text.rstrip("\n"), "native output is not exact LF records"),
    ]
    if len(corruptions) != 18 or len({bad for bad, _ in corruptions}) != 18:
        raise AssertionError("wrong native line control inventory")
    for bad, reason in corruptions:
        if bad == text:
            raise AssertionError("native line control no-op")
        try:
            require_native(SimpleNamespace(returncode=0, stdout=bad), names)
        except AssertionError as error:
            if str(error) != reason:
                raise AssertionError("wrong native line corruption refusal") from None
        else:
            raise AssertionError("corrupt actual native LF/success framing accepted")
    return len(corruptions)


def native_terminal_controls(run, names):
    """Project exact historical terminal envelopes onto the actual six-name report."""
    from types import SimpleNamespace
    report = REPORT.search(run.stdout)
    assert report is not None
    prefix = report[0]
    found = "INFO: Found 1 test target...\n"
    target = "Target //:session_test up-to-date:\n"
    lead = found + target + "  bazel-bin/session_test.sh\nINFO: Elapsed time: 203.303s, Critical Path: 158.25s\n"
    build = ("INFO: 78 processes: 49 disk cache hit, 6 internal, 24 processwrapper-sandbox.\n"
             "INFO: Build completed successfully, 78 total actions\n")
    result = "//:session_test     PASSED in 0.3s\n\nExecuted 1 out of 1 test: 1 test passes.\n"
    size_note = ("There were tests whose specified size is too big. Use the --test_verbose_timeout_warnings "
                 "command line option to see which ones these are.\n")
    empty_info = "INFO: \n"
    complete = "[78 / 78] 1 / 1 tests; no actions running\n"
    basic = prefix + lead + build + result
    observed = prefix + lead + build + empty_info + result + size_note + empty_info
    progress = prefix + lead.replace(found, found + complete, 1) + build + empty_info + result + size_note + empty_info
    positives = (
        basic,
        prefix + lead + result + size_note + build,
        observed,
        prefix + lead + build + empty_info + result,
        prefix + lead + build + result + empty_info,
        progress,
    )
    for accepted in positives:
        require_native(SimpleNamespace(returncode=0, stdout=accepted), names)
    corruptions = (
        observed.replace(empty_info, "INFO: unexpected failure\n", 1),
        observed.removesuffix(empty_info) + "INFO: unexpected failure\n",
        observed.replace(empty_info, empty_info + empty_info, 1),
        observed + empty_info,
        observed.replace(empty_info, "INFO:\n", 1),
        observed.replace(empty_info, "[8 / 9] INFO: \n", 1),
        observed.replace(empty_info, "INFO:  \n", 1),
        prefix + empty_info + lead + build + result,
        progress.replace("[78 / 78]", "[77 / 77]", 1),
        progress.replace("[78 / 78]", "[78 / 77]", 1),
        progress.replace("[78 / 78]", "[0 / 0]", 1),
        progress.replace("[78 / 78]", "[078 / 078]", 1),
        progress.replace("[78 / 78]", "[\u0667\u0668 / \u0667\u0668]", 1),
        progress.replace("1 / 1 tests; no actions running", "0 / 1 tests; no actions running", 1),
        progress.replace("1 / 1 tests; no actions running", "1 / 2 tests; no actions running", 1),
        progress.replace("no actions running", "1 action running", 1),
        progress.replace("no actions running", "fatal: unexpected failure", 1),
        progress.replace(complete, complete.rstrip("\n") + " \n", 1),
        progress.replace(complete, " " + complete, 1),
        progress.replace(complete, complete * 2, 1),
        progress.replace(found + complete, complete + found, 1),
        basic.replace(target, target + complete, 1),
        progress.replace("78 total actions", "77 total actions", 1),
        progress.replace("78 total actions", "078 total actions", 1),
    )
    if len(corruptions) != 24 or len(set(corruptions)) != 24 or set(corruptions).intersection(positives):
        raise AssertionError("wrong native historical terminal control inventory")
    for corrupt in corruptions:
        try:
            require_native(SimpleNamespace(returncode=0, stdout=corrupt), names)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupt historical native terminal accepted")
    try:
        require_native(SimpleNamespace(returncode=1, stdout=basic), names)
    except AssertionError:
        pass
    else:
        raise AssertionError("historical native terminal admitted wrong exit")
    return len(corruptions) + 1


def mutation_controls(run, function, source):
    from types import SimpleNamespace
    text = run.stdout
    goal = "error: " + "`policy-" + function + "` has goals that its tactic doesn't prove"
    line, _ = expected_declaration(source, function)
    marker = "found 1 error"
    transforms = (
        text.replace(goal, "error: unrelated", 1),
        text.replace(goal, goal + "\nerror: unrelated", 1),
        text.replace(marker, "found 2 errors", 1),
        text.replace(marker, "found nope errors", 1),
        text.replace(marker, "[1 / 9] error: unrelated\n" + marker, 1),
        text.replace(marker, "[1 / 9] found 2 errors\n" + marker, 1),
        text.replace(marker, "INFO: fatal unrelated\n" + marker, 1),
        text.replace(marker, "found 0 errors\n" + marker, 1),
        text.replace("//:fang_session.tests failed:", "//:fang_session failed:", 1),
        text.replace("src/policy.rt:", "src/lib.rt:", 1),
        text.replace(f"src/policy.rt:{line}:1", f"src/policy.rt:{line}:2", 1),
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
    return len(transforms)
