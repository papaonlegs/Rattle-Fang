#!/usr/bin/env bash
# Test the committed RSS diagnostic with the benchmark helpers of its exact original commit.
# The helpers of this checkout may change, but the diagnostic must refuse any others.
set -euo pipefail
export GIT_NO_REPLACE_OBJECTS=1
commit=14c820e3206cb9e540116cc9311a23e92b488ef9
tree=e7251b02428ac109613835bf053edd75a74cb4a1
# This later commit has the same helpers in a different tree, so their hashes cannot tell it from the original.
other=f70b6f570f7e798e04aa18d544b4a60d7c736b43

is_original() {
  [[ "$(git -C "$1" rev-parse 'HEAD^{commit}')" == "$commit" && "$(git -C "$1" rev-parse 'HEAD^{tree}')" == "$tree" ]]
}

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"
harness="$(mktemp -d "${RUNNER_TEMP:-/tmp}/rss-tests.XXXXXX")"
# A separate repository keeps the history and the worktrees of this checkout unchanged.
git init --quiet "$harness"
git -C "$harness" fetch --quiet --no-tags --depth=1 "https://github.com/${GITHUB_REPOSITORY:-hvckfy/Rattle-Fang}" "$commit" "$other"

git -C "$harness" diff --exit-code "$commit" "$other" -- benchmarks/run.py benchmarks/controlled.py tools/fang-prof/fang_prof.py
git -C "$harness" checkout --quiet --detach "$other"
if is_original "$harness"; then
  echo "A different commit with the same helpers was accepted." >&2
  exit 1
fi
git -C "$harness" checkout --quiet --detach "$commit"
if ! is_original "$harness"; then
  echo "The harness is not the original commit and tree." >&2
  exit 1
fi

# Copy the committed files, never the working tree: a symbolic link, also as the parent directory, is not a regular blob.
for name in rss_diagnostic.py test_rss_diagnostic.py rss_ci.py; do
  entry="$(git ls-tree HEAD -- "benchmarks/$name")"
  if [[ "$entry" != "100644 blob "* ]]; then
    echo "benchmarks/$name is not a regular committed file." >&2
    exit 1
  fi
  git cat-file blob "HEAD:benchmarks/$name" > "$harness/benchmarks/$name"
done
# The diagnostic must name the same original commit and tree.
python3 -I - "$harness/benchmarks" "$commit" "$tree" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import rss_diagnostic
if (rss_diagnostic.HEAD, rss_diagnostic.TREES["head"]) != tuple(sys.argv[2:]):
    raise SystemExit("The RSS diagnostic names a different original commit or tree.")
PY
python3 -I "$harness/benchmarks/test_rss_diagnostic.py"
