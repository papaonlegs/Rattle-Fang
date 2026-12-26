#!/usr/bin/env bash
# Exact conditional verdict and canonical optional provider evidence (hosted only).
set -euo pipefail
mode=${1:?provider mode}
target=${2:?binary target}
test "$mode" = isolated || test "$mode" = system
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
case "$target" in
    token_test_harness) test "$(pwd -P)" = "$root" ;;
    consumer) test "$(pwd -P)" = "$root/consumer" ;;
    *) exit 1 ;;
esac
test "${RATTLE_COMMIT:?}" = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
test "$(cat .bazelversion)" = 9.3.1
cmp .bazelversion "$root/../../.bazelversion"
test "$(bazel --version)" = "bazel 9.3.1"
cmp "$root/expected-axioms.txt" "$root/../fang-crypto/expected-axioms.txt"
evidence="${RUNNER_TEMP:?}/fang-api-auth-$mode-$target"
test ! -e "$evidence"
install -d -m 700 "$evidence"
raw=$(mktemp -d "$RUNNER_TEMP/fang-api-auth-review.XXXXXX")
trap 'rm -rf -- "$raw"' EXIT
flags=(--override_module="rattle=$RATTLE_WORKSPACE" "--@fang_openssl_backend//:mode=$mode"
       --sandbox_default_allow_network=false --strip=never
       "--remote_download_regex=^bazel-out/[^/]+/bin/${target}([.]verdict([.]axioms)?)?$")

# The plain native harness sees NAME.tests, not the shared NAME root.
# Explicitly check both actual roots in native CI. The separately linked
# consumer checks the shared token library within its own dependency graph.
roots=("//:$target" "//:${target}_image")
query="deps(//:$target)"
if test "$target" = token_test_harness; then
    roots+=("//:fang_api_auth")
    query="deps(//:$target) union deps(//:fang_api_auth)"
fi
bazel build "${flags[@]}" "${roots[@]}"
bazel aquery "${flags[@]}" --output=jsonproto --include_commandline=true --include_artifacts=true \
    --include_param_files=true "$query" > "$raw/verdict.json"
ledger="bazel-bin/$target.verdict.axioms"
test -f "$ledger"
test ! -L "$ledger"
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
test "$head" = "${EXPECTED_HEAD:?}"
base=${PR_BASE:-}
[[ "$head" =~ ^[0-9a-f]{40}$ ]]
if test -n "$base"; then [[ "$base" =~ ^[0-9a-f]{40}$ ]]; fi
python3 -I "$root/ci/check_verdict.py" "$mode" "$target" "$raw/verdict.json" "$ledger" \
    "$root/expected-axioms.txt" "$evidence/verdict.json" "$head" "$base"
cat "$ledger"
cp "$ledger" "$evidence/verdict.axioms"

bazel cquery "${flags[@]}" --output=starlark --starlark:expr='str(target.label)' \
    "deps(//:$target)" > "$raw/configured-graph.txt"
python3 -I "$root/../fang-openssl-backend/ci/check_graph.py" "$mode" "$raw/configured-graph.txt"
# Retain only the validated provider decision and hash, not the full label set.
printf 'selected_provider=%s\nvalidated_provider_count=1\nconfigured_labels_sha256=%s\n' \
    "$mode" "$(sha256sum "$raw/configured-graph.txt" | awk '{print $1}')" > "$evidence/provider-graph.txt"
bazel aquery "${flags[@]}" --output=text --include_param_files "//:${target}_image" \
    > "$raw/foreign-link-actions.txt"
test -s "$raw/foreign-link-actions.txt"
# Never retain raw action environment or full command lines.
sha256sum "$raw/foreign-link-actions.txt" | awk '{print $1}' > "$evidence/foreign-link-graph-sha256.txt"
for binary in "$target" "${target}_image"; do
    elf="$raw/$binary-elf.txt"
    readelf -d "bazel-bin/$binary" > "$elf"
    test -s "$elf"
    sha256sum "bazel-bin/$binary" > "$evidence/$binary-sha256.txt"
    count=$(awk '/\(NEEDED\).*\[(libssl|libcrypto)[^]]*]/{n++} END {print n+0}' "$elf")
    ssl=$(awk '/\(NEEDED\).*\[libssl[.]so[.]3]/{n++} END {print n+0}' "$elf")
    crypto=$(awk '/\(NEEDED\).*\[libcrypto[.]so[.]3]/{n++} END {print n+0}' "$elf")
    if test "$mode" = isolated; then
        test "$count" = 0
        test "$ssl" = 0
        test "$crypto" = 0
    else
        test "$count" = 2
        test "$ssl" = 1
        test "$crypto" = 1
    fi
    # Keep only allowlisted facts and a hash of the raw dynamic-section output.
    printf 'openssl_needed_count=%s\nlibssl_so_3_count=%s\nlibcrypto_so_3_count=%s\nreadelf_sha256=%s\n' \
        "$count" "$ssl" "$crypto" "$(sha256sum "$elf" | awk '{print $1}')" > "$evidence/$binary-elf-facts.txt"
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
# Run the actual proved publication (native test or independent consumer)
# before retaining the exact synthetic fixture binaries. No generated token
# stdout or secret material enters artifacts; independent.py captures output.
if test "$target" = token_test_harness; then
    python3 -I "$root/tests/check_policy_proofs.py" native "$mode" "$evidence/native.json"
else
    python3 -I "$root/tests/independent.py" "$published_binary"
    printf 'independent_fixed_generated_cli_api_digest_oracle=passed\n' > "$evidence/independent.txt"
fi
# The check may have reconfigured the action cache; match the earlier proved
# bytes again, then retain actual binaries for independent byte replay.
test -f "$verdict_binary" && test ! -L "$verdict_binary"
test -f "$published_binary" && test ! -L "$published_binary"
cmp -- "$verdict_binary" "$published_binary"
test "$(sha256sum "$verdict_binary" | awk '{print $1}')" = "$verdict_sha"
install -m 600 "$verdict_binary" "$evidence/checked.verdict"
install -m 600 "$published_binary" "$evidence/published.bin"
cmp -- "$evidence/checked.verdict" "$evidence/published.bin"
for report in association.txt verdict.json verdict.axioms provider-graph.txt \
    foreign-link-graph-sha256.txt foreign-mode.txt "$target-elf-facts.txt" "$target-sha256.txt" \
    "${target}_image-elf-facts.txt" "${target}_image-sha256.txt" checked.verdict published.bin; do
    test -s "$evidence/$report"
done
test "$(find "$evidence" -maxdepth 1 -type f | wc -l)" = 13
printf 'Exact ten-import conditional verdict and one %s provider graph checked for %s\n' "$mode" "$target"
