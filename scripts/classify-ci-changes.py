"""Reuse exact PR-head job results only across irrelevant first-parent changes."""

import argparse
import json
import os
import re
import runpy
import subprocess
from pathlib import Path


JOBS = {
    "exchange": ("exchange.yml", "exchange"),
    "consumer": ("exchange.yml", "consumer"),
    "baseline": ("rattle-baseline.yml", "Verify the Rattle runtime prerequisites"),
    "benchmark": ("benchmarks.yml", "benchmark"),
}
SCAN_LIMIT = 8
# Shared/policy inputs run the full legacy matrix; benchmark-specific
# changes retain the existing explicit label and prior-evidence handling.
SERVER_IO = {"src/server.rt", "src/pool.rt", "src/readiness.rt", "src/stream.rt", "src/buffered_body.rt"}


def policy_path(path):
    return (path.startswith((".github/", "scripts/"))
            or (path.startswith("tests/") and not path.endswith(".rt"))
            or "/ci/" in path or "/provenance/" in path
            or path.rsplit("/", 1)[-1] == "expected-axioms.txt")


def benchmark_path(path):
    return (path.startswith(("benchmarks/", "MODULE.bazel", ".bazel")) or path in SERVER_IO
            or path == ".github/workflows/benchmarks.yml")


def regular_path(path):
    return (re.fullmatch(r"[A-Za-z0-9_./+@-]{1,512}", path) is not None
            and not path.startswith(("/", "-"))
            and all(part not in ("", ".", "..", ".git") for part in path.split("/")))


def classify(paths):
    checks = dict.fromkeys(JOBS, False)
    for path in paths:
        if not regular_path(path):
            return dict.fromkeys(JOBS, True)
        name = path.rsplit("/", 1)[-1]
        if (policy_path(path) or name in {".gitattributes", "AGENTS.md", "CONTRIBUTING.md",
                                        "CODE_STYLE.md", "BUILD", "BUILD.bazel", "MODULE.bazel", "MODULE.bazel.lock",
                                        "WORKSPACE", "WORKSPACE.bazel", "REPO.bazel"}
                or name.startswith(".bazel") or name.endswith((".bzl", ".bazel"))
                or path.startswith(("src/", "proofs/", "specs/"))
                or (path.startswith("tests/") and not path.endswith(".rt"))):
            return dict.fromkeys(JOBS, True)
        if (path.startswith("site/") or
                (path.startswith("docs/") and path.lower().endswith((".md", ".mdx")))
                or path in {"README.md", "CHANGELOG.md", "PLAN.md", "LICENSE"}):
            continue
        if benchmark_path(path):
            checks["benchmark"] = True
        elif path.startswith("tests/consumer/"):
            checks["consumer"] = True
        elif path.startswith("tests/"):
            checks["exchange"] = True
        else:
            # Unknown or unproven isolation is never a skipped required
            # job. The exact optional dependency policy may narrow only
            # a demonstrated independent module change below.
            return dict.fromkeys(JOBS, True)
    return checks


def has_optional_paths(paths):
    return any(path.startswith(("packages/", "tools/fang-protoc/", "tools/fang-migrate/"))
               for path in paths)


def exact_policy():
    # run-ci-classifier.sh materializes this sibling strictly from the
    # same PR-base Git commit; no import from the PR checkout.
    return runpy.run_path(str(Path(__file__).with_name("ci-impact.py")))


def readme_rattle_sample(revision):
    """Return the sole sample recognized by the consumer, or None if ambiguous."""
    result = subprocess.run(
        ["git", "--no-replace-objects", "show", f"{revision}:README.md"],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    if result.returncode:
        return None
    try:
        text = result.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None

    # Match Path.read_text() newline handling in the consumer before applying
    # the same literal delimiters used by check-app-example.py.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    marker = "```rattle\n"
    if text.count(marker) != 1:
        return None

    sample = text.split(marker, 1)[1].split("```", 1)
    if len(sample) != 2:
        return None
    return marker + sample[0] + "```"


def git(*args):
    return subprocess.check_output(["git", "--no-replace-objects", *args])


def paths_between(left, right):
    data = git("diff", "--name-only", "-z", "--no-renames", "--no-ext-diff", "--no-textconv",
               "--ignore-submodules=none", left, right, "--")
    return [os.fsdecode(path) for path in data.split(b"\0") if path]


def affected(left, right):
    try:
        policy = exact_policy()
        original, candidate = policy["inventory"](left), policy["inventory"](right)
        paths = policy["exact_diff"](left, right, original, candidate)
        checks = classify(paths)
        if has_optional_paths(paths):
            # Only the exact reviewed independent package closure may
            # omit root checks. Missing/changed dependency evidence runs
            # all. For every legacy pair (including docs and reuse), the
            # actual regular modes/blob IDs and both path endpoints were
            # checked above; no name-only invalid diff may become a skip.
            decision = policy["plan"](left, right)
            independent = decision.get("root_safe") is True and decision.get("full") is False
            checks = dict.fromkeys(JOBS, not independent)
    except (ValueError, KeyError, TypeError, UnicodeError, OSError, subprocess.SubprocessError):
        return dict.fromkeys(JOBS, True)
    if "README.md" in paths and (
        (sample := readme_rattle_sample(left)) is None or sample != readme_rattle_sample(right)
    ):
        checks["consumer"] = True
    return checks


def require(condition):
    if not condition:
        raise ValueError("unusable evidence")


def positive_id(value):
    require(type(value) is int and value > 0)
    return value


def api(endpoint):
    return json.loads(subprocess.check_output(
        ["gh", "api", endpoint], timeout=12, stderr=subprocess.DEVNULL,
    ))


def complete_list(payload, key):
    items = payload[key]
    require(isinstance(items, list) and type(payload["total_count"]) is int
            and payload["total_count"] == len(items) and len(items) < 100)
    return items


def prior_jobs(get, repository, pr, sha, workflow):
    prefix = f"repos/{repository}/actions"
    query = f"{prefix}/workflows/{workflow}/runs?event=pull_request&head_sha={sha}&per_page=100"
    runs = complete_list(get(query), "workflow_runs")
    require(len(runs) == 1)
    run = runs[0]
    run_id = positive_id(run["id"])
    attempt = positive_id(run["run_attempt"])
    require(run["event"] == "pull_request" and run["status"] == "completed"
            and run["conclusion"] == "success" and run["head_sha"] == sha
            and run["path"] == f".github/workflows/{workflow}"
            and run["repository"]["full_name"] == repository
            and positive_id(run["head_repository"]["id"]) == pr["head"]["repo"]["id"]
            and run["head_branch"] == pr["head"]["ref"])
    links = run["pull_requests"]
    require(isinstance(links, list) and len(links) == 1 and positive_id(links[0]["number"]) == pr["number"])
    for side, expected_sha in (("base", pr["base"]["sha"]), ("head", sha)):
        ref = links[0][side]
        require(ref["sha"] == expected_sha and positive_id(ref["repo"]["id"]) == pr[side]["repo"]["id"]
                and ref["ref"] == pr[side]["ref"])

    jobs = complete_list(get(f"{prefix}/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"), "jobs")
    results = {}
    for key, (file, name) in JOBS.items():
        if file != workflow:
            continue
        matches = [job for job in jobs if job["name"] == name]
        require(len(matches) == 1)
        job = matches[0]
        require(positive_id(job["run_id"]) == run_id and positive_id(job["run_attempt"]) == attempt
                and job["head_sha"] == sha and job["status"] == "completed"
                and job["conclusion"] in ("success", "skipped"))
        if job["conclusion"] == "success":
            require(job["labels"] == ["ubuntu-24.04"] and job["runner_group_name"] == "GitHub Actions")
        results[key] = job["conclusion"]
    # Do not use an older attempt if a rerun started during the jobs lookup.
    require(get(query) == {"total_count": 1, "workflow_runs": [run]})
    return run_id, attempt, results


def select(base, head, event, repository, workflow, get):
    evidence = []
    pr = event["pull_request"]
    require(pr["base"]["sha"] == base and pr["head"]["sha"] == head
            and pr["base"]["ref"] == "master"
            and pr["base"]["repo"]["full_name"] == repository)
    positive_id(pr["number"])
    for side in ("base", "head"):
        positive_id(pr[side]["repo"]["id"])
        require(isinstance(pr[side]["ref"], str) and pr[side]["ref"])
    common, = git("merge-base", "--all", base, head).decode().splitlines()
    if common != base:
        # A stale/diverged PR candidate is not the same dependency pair.
        # Full required gates also apply to docs-only divergent changes.
        return dict.fromkeys(JOBS, True)
    paths = paths_between(base, head)
    applicable = affected(base, head)
    if any(policy_path(path) for path in paths):
        return applicable

    # A newly opened or reopened PR can be classified from its complete
    # merge-base diff without requiring historical job evidence.
    if event["action"] != "synchronize":
        return applicable
    require(event["after"] == head)
    pending = {key for key, (file, _) in JOBS.items()
               if file == workflow and applicable[key]}
    if not pending:
        return applicable

    history = git("rev-list", "--first-parent", "--parents", f"--max-count={SCAN_LIMIT + 1}",
                  head).decode().splitlines()
    commits = [line.split() for line in history]
    before = event["before"]
    # Only a former event head is a starting point. Never search past a rewrite
    # for some unrelated older green run. Merges are verified afresh.
    start = [row[0] for row in commits[1:]].index(before) + 1
    require(all(len(row) == 2 for row in commits[:start]))
    decisions = applicable.copy()
    for index in range(start, len(commits)):
        candidate = commits[index][0]
        for key, changed in affected(candidate, head).items():
            if changed:
                pending.discard(key)
        if not pending or candidate == common:
            break
        run_id, attempt, results = prior_jobs(get, repository, pr, candidate, workflow)
        for key in sorted(pending.copy()):
            if results[key] == "success":
                evidence.append(f"{key}: reuse PR #{pr['number']} head {candidate}, run {run_id}, attempt {attempt}")
                decisions[key] = False
                pending.remove(key)
        if not pending or len(commits[index]) != 2:
            break
    for line in evidence:
        print(line)
    return decisions


def decisions(base, head, event, repository, workflow, get=api):
    try:
        return select(base, head, event, repository, workflow, get)
    except (ValueError, KeyError, TypeError, IndexError, OSError, subprocess.SubprocessError):
        print("No conclusive prior PR job evidence; running checks.")
        return dict.fromkeys(JOBS, True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base")
    parser.add_argument("head")
    args = parser.parse_args()
    if not all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in (args.base, args.head)):
        parser.error("base and head must be full commit SHAs")

    checks = decisions(args.base, args.head, json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_bytes()),
                       os.environ["GITHUB_REPOSITORY"], os.environ["CI_WORKFLOW"])
    outputs = "".join(f"{name}={str(value).lower()}\n" for name, value in checks.items())
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        file.write(outputs)


if __name__ == "__main__":
    main()
