#!/usr/bin/env bash
# Keep the reference checkout and all Git objects inside this disposable runner.
set -euo pipefail
# Temporary benchmark workspaces live outside the checkout's .bazelversion.
export USE_BAZEL_VERSION=9.3.1
pin=4619a1422b8c93291a7da035fead59bb277fcddf
ref="$RUNNER_TEMP/forge-git"
git init -q "$ref"
git -C "$ref" fetch --no-tags --depth=1 https://github.com/hvckfy/RattleForge.git "$pin"
test "$(git -C "$ref" rev-parse FETCH_HEAD)" = "$pin"
git --version >> "$OUT/inputs.txt"
echo "$pin" >> "$OUT/inputs.txt"
if [[ $1 == git-http ]]; then
    timeout --kill-after=15s 40m python3 -IB packages/fang-git-http/bench/paired.py \
        "$ref" --pairs 4 > "$OUT/samples.jsonl"
    test -s "$OUT/samples.jsonl"
    (cd "$OUT" && sha256sum samples.jsonl > samples.sha256)
    exit 0
fi
sudo apt-get -qq update
sudo apt-get -qq install --no-install-recommends strace
strace --version >> "$OUT/inputs.txt"
python3 -IB packages/rattle-git/bench/test_bench_report.py
if [[ $1 == git-cost ]]; then
    bash .github/package-suite/git.sh 730
    before=f16de548f1004beed0155d31c906d2d727037dfe
    git merge-base --is-ancestor "$before" HEAD
    timeout 70m python3 -IB packages/rattle-git/bench/compare.py "$ref" \
        --base-revision "$before" --raw "$OUT/pairs.csv" --raw-json "$OUT/paired.json" --rounds 2 --samples 100 \
        > "$OUT/summary.csv" 2> >(tee "$OUT/compare.log" >&2)
    test -s "$OUT/pairs.csv"
    test -s "$OUT/summary.csv"
    test -s "$OUT/paired.json"
    python3 -IB packages/rattle-git/bench/test_warm.py
    timeout --kill-after=15s 30m python3 -IB packages/rattle-git/bench/warm.py "$ref" \
        --raw "$OUT/warm.csv" --raw-json "$OUT/warm.json" > "$OUT/warm-summary.csv"
    test -s "$OUT/warm.csv"
    test -s "$OUT/warm.json"
    test -s "$OUT/warm-summary.csv"
    (cd "$OUT" && sha256sum pairs.csv paired.json summary.csv warm.csv warm.json warm-summary.csv > samples.sha256)
    exit 0
fi
timeout 70m python3 -I -B packages/rattle-git/bench/compare.py "$ref" \
    --raw "$OUT/pairs.csv" --raw-json "$OUT/paired.json" --rounds 2 --samples 100 > "$OUT/summary.csv"
test -s "$OUT/pairs.csv"
test -s "$OUT/paired.json"
test -s "$OUT/summary.csv"
(cd "$OUT" && sha256sum pairs.csv paired.json summary.csv > samples.sha256)
