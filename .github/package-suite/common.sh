#!/usr/bin/env bash
# Sourced from the checkout root by the hosted package jobs.
set -euo pipefail

: "${RATTLE_WORKSPACE:?setup-rattle must provide checked sources}"
: "${RUNNER_TEMP:?use the hosted workflow}"
export USE_BAZEL_VERSION=9.3.1
unset PYTHONOPTIMIZE

suite_bazel() {
    local command=$1
    shift
    if [[ -f .bazelversion && $(<.bazelversion) != "$USE_BAZEL_VERSION" ]]; then
        echo "Unexpected Bazel version in $PWD" >&2
        return 1
    fi
    printf '\n[%s] bazel %s %s\n' "$PWD" "$command" "$*"
    bazel --max_idle_secs=60 "$command" \
        --override_module="rattle=$RATTLE_WORKSPACE" \
        --disk_cache="$HOME/.cache/rattle-proofs" \
        --sandbox_default_allow_network=false --keep_going "$@"
}

suite_build() {
    suite_bazel build "$@"
}

suite_test() {
    suite_bazel test --nocache_test_results --test_output=errors "$@"
}
