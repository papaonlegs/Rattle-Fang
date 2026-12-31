#!/usr/bin/env bash
# Manual GitHub-hosted profile. The checkout already contains both commits.
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^[0-9a-f]{40}$ || $2 != /* ]]; then
    echo 'Usage: transport-measure.sh FULL_BASE_SHA /absolute/artifact/directory' >&2
    exit 2
fi
: "${RUNNER_TEMP:?GitHub-hosted Ubuntu runner required}"
: "${RATTLE_WORKSPACE:?setup-rattle must provide checked sources}"
test "$RATTLE_COMMIT" = 3237c1496bb7566637d2bacf51c67d8c984d4e56
test -d "$RATTLE_WORKSPACE"
test "$(uname -sm)" = "Linux x86_64"
export LC_ALL=C USE_BAZEL_VERSION=9.3.1 PYTHONDONTWRITEBYTECODE=1
unset PYTHONOPTIMIZE PYTHONPATH
test "$(bazel --version)" = "bazel $USE_BAZEL_VERSION"
readonly base="$1" out="$2"
readonly candidate=$(git rev-parse --verify HEAD)
test "$candidate" = "$GITHUB_SHA"
test "$base" != "$candidate"
test "$(git rev-parse --verify "$base^{commit}")" = "$base"
git merge-base --is-ancestor "$base" "$candidate"
readonly process=1d1ea2f641ecc63ecd9c342c7a3858265c6695aa
for revision in "$base" "$candidate"; do
    test "$(git rev-parse "$revision:packages/rattle-process")" = "$process"
done
mkdir -p "$out"
test ! -e "$out/samples.jsonl"
work=$(mktemp -d "$RUNNER_TEMP/fang-transport.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
readonly bench="$work/candidate/packages/fang-https-openssl/bench"

{
    echo "base=$base"
    echo "candidate=$candidate"
    echo "run=$GITHUB_RUN_ID attempt=$GITHUB_RUN_ATTEMPT image=${ImageOS:-unknown} version=${ImageVersion:-unknown}"
    echo "Rattle=$RATTLE_COMMIT process=$process provider=isolated optimization=o3"
    echo 'Five paired rounds, two transports, separate processes and loopback clients'
    git log -1 --format='%H %T' "$base"
    git log -1 --format='%H %T' "$candidate"
    git --version
    bazel --version
    openssl version -a
    python3 -I -B -c 'import ssl,sys; print(sys.version, ssl.OPENSSL_VERSION)'
    /usr/bin/head --version
    sha256sum /usr/bin/head "$(command -v rattle)"
    uname -a
    lscpu
    ulimit -n
    # Hosted VMs do not always expose limits at the cgroup v2 root.
    # Retain the effective affinity and label missing observations explicitly.
    grep -E '^(Cpus_allowed_list|Mems_allowed_list):' /proc/self/status
    grep '^MemTotal:' /proc/meminfo
    for metric in cpu.max memory.max; do
        if [[ -r /sys/fs/cgroup/$metric ]]; then
            printf 'cgroup_root_%s=' "$metric"
            cat "/sys/fs/cgroup/$metric"
        else
            printf 'cgroup_root_%s=unavailable\n' "$metric"
        fi
    done
} > "$out/transport-inputs.txt"

# git archive omits gitlink contents. Resolve exactly the same recorded
# upstream source for both builds, even on a checkout without submodules.
mkdir "$work/base" "$work/candidate" "$work/process"
git archive "$base" | tar -xf - -C "$work/base"
git archive "$candidate" | tar -xf - -C "$work/candidate"
# Use a single public-key verifier for both builds, even if the older
# checkout needs a signing agent on a path too long for its socket.
provider=packages/fang-openssl-backend
verifier=$provider/provenance/verify-source.sh
git diff --exit-code "$base" "$candidate" -- "$provider/" \
    ":(exclude)$provider/README.md" ":(exclude)$verifier"
printf 'base verifier %s\ncandidate verifier %s\n' \
    "$(git rev-parse "$base:$verifier")" "$(git rev-parse "$candidate:$verifier")" >> "$out/transport-inputs.txt"
cp "$work/candidate/$verifier" "$work/base/$verifier"
echo "both builds use candidate verifier" >> "$out/transport-inputs.txt"
if [[ -f packages/rattle-process/MODULE.bazel ]] &&
    [[ $(git -C packages/rattle-process rev-parse HEAD) == "$process" ]]; then
    git -C packages/rattle-process archive "$process" | tar -xf - -C "$work/process"
else
    git init -q "$work/upstream"
    git -C "$work/upstream" fetch --no-tags --depth=1 https://github.com/papaonlegs/rattle-process.git "$process"
    test "$(git -C "$work/upstream" rev-parse FETCH_HEAD)" = "$process"
    git -C "$work/upstream" archive "$process" | tar -xf - -C "$work/process"
fi
test -s "$work/process/MODULE.bazel"
(cd "$bench" && sha256sum common.rt base.rt candidate.rt target.bazel measure.py ../tests/https_integration.py) \
    > "$out/harness.sha256"

build_variant() (
    local role=$1
    cd "$work/$role/packages/fang-process-stream"
    test "$(cat .bazelversion)" = "$USE_BAZEL_VERSION"
    grep -Fq "$RATTLE_COMMIT" MODULE.bazel
    cat "$bench/common.rt" "$bench/$role.rt" > transport_bench.rt
    printf '\n' >> BUILD.bazel
    cat "$bench/target.bazel" >> BUILD.bazel
    bazel --batch build --override_module="rattle=$RATTLE_WORKSPACE" \
        --override_module="rattle_process=$work/process" \
        --@fang_openssl_backend//:mode=isolated \
        --disk_cache="$HOME/.cache/rattle-proofs" --sandbox_default_allow_network=false \
        //:transport_bench
    local ledger=bazel-bin/transport_bench.verdict.axioms
    test -s "$ledger"
    grep -Fq 'axiom rattle_process::ffi::' "$ledger"
    grep -Fq 'axiom fang_https_openssl::ffi::' "$ledger"
    cp "$ledger" "$out/$role.verdict.axioms"
    cp -L bazel-bin/transport_bench "$work/$role-server"
    sha256sum transport_bench.rt BUILD.bazel bazel-bin/transport_bench > "$out/$role.sha256"
    cp ../fang-openssl-backend/provenance/source-pin.txt "$out/$role.provider.txt"
)
build_variant base
build_variant candidate
cmp "$out/base.provider.txt" "$out/candidate.provider.txt"
timeout --kill-after=20s 25m python3 -I -B "$bench/measure.py" \
    "$base" "$candidate" "$work/base-server" "$work/candidate-server" "$out"
test -s "$out/samples.jsonl"
test -s "$out/summary.json"
test -s "$out/summary.md"
(cd "$out" && sha256sum samples.jsonl summary.json summary.md > transport.sha256)
cat "$out/summary.md"
if [[ -n ${GITHUB_STEP_SUMMARY:-} ]]; then cat "$out/summary.md" >> "$GITHUB_STEP_SUMMARY"; fi
