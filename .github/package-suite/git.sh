#!/usr/bin/env bash
# Run one Git/process job from the Fang checkout on the Linux suite runner.
set -euo pipefail
source .github/package-suite/common.sh

if [[ $# != 1 || ! $1 =~ ^(730|731|732)$ ]]; then
    echo 'Usage: bash .github/package-suite/git.sh {730|731|732}' >&2
    exit 2
fi

readonly process_dir="$PWD/packages/rattle-process"
readonly upstream=1d1ea2f641ecc63ecd9c342c7a3858265c6695aa
readonly fork=84a64e1be1fd0897bc4f53e2bfee215a895a7823
test -f "$process_dir/MODULE.bazel"
test "$(git -C "$process_dir" rev-parse HEAD)" = "$upstream"
git --version

show_foreign_verdict() {
    local ledger="bazel-bin/$1.verdict.axioms"
    test -s "$ledger"
    grep -Fq 'axiom rattle_process::ffi::' "$ledger"
    if [[ $2 == https ]]; then
        grep -Fq 'axiom fang_https_openssl::ffi::' "$ledger"
    fi
    cat "$ledger"
}

run_repository_cases() {
    suite_test "$@" //:direct_refs_test
    suite_build "$@" @rattle_git//:rattle_git //:fixture //:inventory //:review
    show_foreign_verdict fixture process
    show_foreign_verdict inventory process
    show_foreign_verdict review process
    timeout --kill-after=15s 5m python3 -IB ../tests/review.py ./bazel-bin/review
    timeout --kill-after=15s 5m python3 ../tests/repositories.py ./bazel-bin/fixture ./bazel-bin/inventory
}

run_transport_cases() {
    local fixture=$3
    suite_build "//:$1" "//:$fixture"
    show_foreign_verdict "$fixture" https
    suite_test "//:$2"
    # Both clients run the plaintext and authenticated TLS cases in sequence.
    timeout --kill-after=15s 10m python3 tests/integration.py "./bazel-bin/$fixture"
}

case "$1" in
    730)
        graph=$(bazel query --override_module="rattle=$RATTLE_WORKSPACE" 'deps(//:fang)')
        if grep -Eq 'rattle_(git|process)|packages/rattle-(git|process)' <<< "$graph"; then
            echo 'Unexpected Git or process dependency in the ordinary Fang graph' >&2
            exit 1
        fi
        cd packages/rattle-git/consumer
        for manifest in MODULE.bazel ../MODULE.bazel; do
            grep -Fq "commit = \"$fork\"" "$manifest"
            grep -Fq 'remote = "https://github.com/hvckfy/rattle-process.git"' "$manifest"
        done
        echo "RattleForge process dependency $fork"
        run_repository_cases
        echo "Fang process submodule $upstream"
        run_repository_cases --override_module="rattle_process=$process_dir"
        ;;
    731)
        cd packages/fang-process-stream
        run_transport_cases fang_process_stream process_stream_test process_fixture
        suite_build //:ready_fixture
        show_foreign_verdict ready_fixture https
        timeout --kill-after=10s 3m python3 -B tests/ready.py ./bazel-bin/ready_fixture
        ;;
    732)
        cd packages/fang-git-http
        run_transport_cases fang_git_http git_http_test git_http_fixture
        suite_build //:ready_fixture
        show_foreign_verdict ready_fixture https
        timeout --kill-after=10s 8m python3 -IB ready-tests/exercise.py ./bazel-bin/ready_fixture
        ;;
esac
