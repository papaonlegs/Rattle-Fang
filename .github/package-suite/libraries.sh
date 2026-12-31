#!/usr/bin/env bash
set -euo pipefail
source .github/package-suite/common.sh

# The small provider targets have separate import ledgers. Compare both
# sorted lists including duplicate entries and reject an empty verdict.
check_imports() {
    local expected=$1 verdict=$2
    test -s "$verdict"
    LC_ALL=C sort "$expected" > "$RUNNER_TEMP/expected-imports"
    awk '/^axiom / { sub(/,$/, "", $2); print $2 }' "$verdict" |
        LC_ALL=C sort > "$RUNNER_TEMP/actual-imports"
    test -s "$RUNNER_TEMP/actual-imports"
    diff -u "$RUNNER_TEMP/expected-imports" "$RUNNER_TEMP/actual-imports"
}

case "${1:-}" in
    465)
        cd packages/fang-config
        suite_build //:fang_config //:config_consumer
        suite_test //:config_test
        timeout --kill-after=5s 30s ./bazel-bin/config_consumer
        ;;
    669)
        cd packages/fang-workers
        suite_build //:fang_workers
        suite_test //:queue_test
        cd consumer
        suite_test //:completion_test
        ;;
    670)
        cd packages/fang-secrets
        suite_build //:fang_secrets //:secrets_test_harness
        suite_test //:secrets_test //:private_file_test
        check_imports expected-axioms.txt bazel-bin/secrets_test_harness.verdict.axioms
        ;;
    692|735)
        cd packages/fang-crypto
        if [[ $1 == 692 ]]; then
            module=sha256
        else
            module=aes_gcm
        fi
        suite_build "//$module:fang_$module" "//$module:${module}_test_harness"
        suite_test "//$module:${module}_test"
        check_imports "$module/expected-axioms.txt" "bazel-bin/$module/${module}_test_harness.verdict.axioms"
        ;;
    733)
        cd packages/fang-files
        suite_build //:fang_files
        suite_test //:transfer_test
        cd consumer
        suite_build //:consumer
        timeout --kill-after=5s 30s ./bazel-bin/consumer
        ;;
    *)
        echo 'Expected a package issue number (465, 669, 670, 692, 733 or 735).' >&2
        exit 2
        ;;
esac
