#!/usr/bin/env bash
# Exact conditional verdict and canonical optional provider evidence (hosted only).
set -euo pipefail
mode=${1:?provider mode}
target=${2:?binary target}
test "$mode" = isolated || test "$mode" = system
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
case "$target" in
    jose_test_harness) test "$(pwd -P)" = "$root" ;;
    consumer) test "$(pwd -P)" = "$root/consumer" ;;
    *) exit 1 ;;
esac
test "${RATTLE_COMMIT:?}" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
test "$(cat .bazelversion)" = 9.3.1
cmp .bazelversion "$root/../../.bazelversion"
test "$(bazel --version)" = "bazel 9.3.1"
cmp "$root/expected-axioms.txt" "$root/../fang-crypto/expected-axioms.txt"
evidence="${RUNNER_TEMP:?}/fang-jose-$mode-$target"
test ! -e "$evidence"
install -d -m 700 "$evidence"
raw=$(mktemp -d "$RUNNER_TEMP/fang-jose-review.XXXXXX")
trap 'rm -rf -- "$raw"' EXIT
flags=(--override_module="rattle=$RATTLE_WORKSPACE" "--@fang_openssl_backend//:mode=$mode"
       --sandbox_default_allow_network=false --strip=never)

# The plain native harness sees NAME.tests, not the shared NAME root.
# Explicitly check both actual roots in native CI. The separately linked
# consumer checks the shared JOSE library within its own dependency graph.
roots=("//:$target" "//:${target}_image")
query="deps(//:$target)"
if test "$target" = jose_test_harness; then
    roots+=("//:fang_jose")
    query="deps(//:$target) union deps(//:fang_jose)"
fi
bazel build "${flags[@]}" "${roots[@]}"
bazel aquery "${flags[@]}" --output=jsonproto --include_commandline=true --include_artifacts=true \
    --include_param_files=true "$query" > "$raw/verdict.json"
ledger="bazel-bin/$target.verdict.axioms"
test -s "$ledger"
# RattlePublish's actual output must be a byte-for-byte copy of the
# exact checked conditional executable, not just a graph claim or ELF.
verdict_binary="bazel-bin/$target.verdict"
published_binary="bazel-bin/$target"
test -f "$verdict_binary"
test ! -L "$verdict_binary"
test -f "$published_binary"
test ! -L "$published_binary"
cmp -- "$verdict_binary" "$published_binary"
verdict_sha=$(sha256sum "$verdict_binary" | awk '{print $1}')
[[ "$verdict_sha" =~ ^[0-9a-f]{64}$ ]]
head=$(git -C "$root" rev-parse HEAD)
base=${PR_BASE:-}
[[ "$head" =~ ^[0-9a-f]{40}$ ]]
if test -n "$base"; then [[ "$base" =~ ^[0-9a-f]{40}$ ]]; fi
python3 -I "$root/ci/check_verdict.py" "$mode" "$target" "$raw/verdict.json" "$ledger" \
    "$root/expected-axioms.txt" "$evidence/verdict.json" "$head"
cat "$ledger"
cp "$ledger" "$evidence/verdict.axioms"

bazel cquery "${flags[@]}" --output=starlark --starlark:expr='str(target.label)' \
    "deps(//:$target)" > "$evidence/configured-graph.txt"
python3 -I "$root/../fang-openssl-backend/ci/check_graph.py" "$mode" "$evidence/configured-graph.txt"
bazel aquery "${flags[@]}" --output=text --include_param_files "//:${target}_image" \
    > "$raw/foreign-link-actions.txt"
test -s "$raw/foreign-link-actions.txt"
# Never retain raw action environment or full command lines.
sha256sum "$raw/foreign-link-actions.txt" | awk '{print $1}' > "$evidence/foreign-link-graph-sha256.txt"
for binary in "$target" "${target}_image"; do
    readelf -d "bazel-bin/$binary" > "$evidence/$binary-elf.txt"
    cat "$evidence/$binary-elf.txt"
    sha256sum "bazel-bin/$binary" > "$evidence/$binary-sha256.txt"
    if test "$mode" = isolated; then
        if grep -E '\(NEEDED\).*\[(libssl|libcrypto)[^]]*]' "$evidence/$binary-elf.txt"; then exit 1; fi
    else
        test "$(grep -Ec '\(NEEDED\).*\[(libssl|libcrypto)[^]]*]' "$evidence/$binary-elf.txt")" = 2
        test "$(grep -Ec '\(NEEDED\).*\[libssl[.]so[.]3]' "$evidence/$binary-elf.txt")" = 1
        test "$(grep -Ec '\(NEEDED\).*\[libcrypto[.]so[.]3]' "$evidence/$binary-elf.txt")" = 1
    fi
done
nm --defined-only "bazel-bin/${target}_image" > "$raw/foreign-symbols.txt"
count=$(awk '$NF=="RAND_bytes" {n++} END {print n+0}' "$raw/foreign-symbols.txt")
if test "$mode" = isolated; then
    # Match the existing private provider archive from the actual foreign link graph.
    grep -Fq 'libfang_openssl35_crypto.a' "$raw/foreign-link-actions.txt"
    test "$count" = 1
    printf 'private_crypto_archive=present\nRAND_bytes_defined_count=%s\n' "$count" > "$evidence/foreign-mode.txt"
else
    if grep -Fq 'libfang_openssl35_' "$raw/foreign-link-actions.txt"; then exit 1; fi
    test "$count" = 0
    printf 'private_crypto_archive=absent\nRAND_bytes_defined_count=%s\n' "$count" > "$evidence/foreign-mode.txt"
fi
# Keep only the existing archive/symbol decision and SHA-256 of the full
# foreign link graph. Never retain the raw command/environment, even after
# filtering environment lines. The temporary raw directory is removed.
printf 'head=%s\nbase=%s\nprovider=%s\ntarget=%s\nrattle=%s\nbazel=%s\nverdict_binary_sha256=%s\npublished_matches_verdict=byte-exact\n' \
    "$head" "$base" "$mode" "$target" "$RATTLE_COMMIT" "$(bazel --version)" "$verdict_sha" \
    > "$evidence/association.txt"
# Upload only these ten known artifacts, all before the public synthetic fixture.
for report in association.txt verdict.json verdict.axioms configured-graph.txt \
    foreign-link-graph-sha256.txt foreign-mode.txt "$target-elf.txt" "$target-sha256.txt" \
    "${target}_image-elf.txt" "${target}_image-sha256.txt"; do
    test -s "$evidence/$report"
done
test "$(find "$evidence" -maxdepth 1 -type f | wc -l)" = 10
printf 'Exact ten-import conditional verdict and one %s provider graph checked for %s\n' "$mode" "$target"
