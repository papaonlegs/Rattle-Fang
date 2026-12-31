#!/usr/bin/env bash
# From a Linux checkout after setup-rattle. Supply a fresh output directory.
set -euo pipefail
if [[ $# -lt 1 || $# -gt 2 || $1 != /* ]]; then
    echo 'Usage: bash bench/mixed/run.sh /absolute/output [clean-base-checkout]' >&2
    exit 2
fi
out=$1
base=
if [[ $# == 2 ]]; then
    base=$(git -C "$2" rev-parse --show-toplevel)
    test -z "$(git -C "$base" status --porcelain)"
fi
cd "$(dirname "$0")/../.."
root=$(git rev-parse --show-toplevel)
test "$(uname -sm)" = "Linux x86_64"
test -f "$RATTLE_WORKSPACE/MODULE.bazel"
test "$RATTLE_COMMIT" = 3237c1496bb7566637d2bacf51c67d8c984d4e56
export LC_ALL=C USE_BAZEL_VERSION=9.3.1
test "$(bazel --version)" = "bazel $USE_BAZEL_VERSION"
unset PYTHONOPTIMIZE PYTHONPATH
transport=${TRANSPORT:-both}
provider=${OPENSSL_MODE:-isolated}
case "$transport" in both|tcp|tls) ;; *) exit 2 ;; esac
case "$provider" in isolated|system) ;; *) exit 2 ;; esac
if [[ $transport == tls && -n $base ]]; then
    echo 'The baseline control needs TCP.' >&2
    exit 2
fi
mkdir "$out"
{
    git log -1 --format='%H %T'
    git status --porcelain
    echo "rattle=$RATTLE_COMMIT transport=$transport server_provider=$provider"
    bazel --version
    python3 --version
    uname -a
    lscpu
    if [[ $transport != tcp ]]; then openssl version -a; fi
} > "$out/host.txt"

build() {
    local tree=$1
    shift
    bazel --max_idle_secs=60 build --override_module="rattle=$RATTLE_WORKSPACE" \
        --override_module="fang=$tree" --sandbox_default_allow_network=false \
        --disk_cache="$HOME/.cache/rattle-proofs" "$@"
}

bin=bazel-bin/bench/mixed
profile=(--transport "$transport" --rounds "${ROUNDS:-4}")
if [[ -n $base ]]; then
    mkdir "$out/base"
    git -C "$base" rev-parse HEAD > "$out/base/revision"
    cp bench/mixed/{ordinary.rt,control.rt,BUILD.bazel} "$out/base/"
    build "$base" //bench/mixed:control
    test ! -e "$bin/control.verdict.axioms"
    test ! -L "$bin/control.verdict.axioms"
    install -m 755 "$bin/control" "$out/base/control"
    profile+=(--baseline "$out/base")
fi

targets=()
if [[ $transport != tcp ]]; then
    targets+=(--@fang_openssl_backend//:mode="$provider" //bench/mixed:tls)
fi
if [[ $transport != tls ]]; then
    targets+=(//bench/mixed:control //bench/mixed:tcp)
fi
build "$root" "${targets[@]}"
if [[ $transport != tcp ]]; then
    cp "$bin/tls.verdict.axioms" "$out/"
    if [[ $provider == isolated ]]; then
        cp ../fang-openssl-backend/provenance/source-pin.txt "$out/"
    fi
fi
timeout --kill-after=20s 30m python3 -IB bench/mixed/measure.py "$out/results" "${profile[@]}"
cat "$out/results/summary.md"
