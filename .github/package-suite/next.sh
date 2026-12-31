#!/usr/bin/env bash
set -euo pipefail
source .github/package-suite/common.sh
case "$1" in
    core)
        suite_test //:protocol_test //tests:exchange_loopback_test
        cd tests/completion-atuin
        suite_build //:completion_atuin
        archive="$RUNNER_TEMP/atuin-18.29.0-x86_64-unknown-linux-gnu.tar.gz"
        curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
            --retry 2 --max-time 120 --max-filesize 67108864 --output "$archive" \
            https://github.com/atuinsh/atuin/releases/download/v18.29.0/atuin-x86_64-unknown-linux-gnu.tar.gz
        # The oracle checks the archive digest before extracting its one ELF member.
        timeout --kill-after=5s 120s python3 -I oracle.py ./bazel-bin/completion_atuin --client-archive "$archive" ;;
    https)
        cd packages/fang-https-openssl
        suite_build --@fang_openssl_backend//:mode=system //:https_fixture
        suite_test --@fang_openssl_backend//:mode=system //:https_unit_test
        timeout 180 python3 tests/https_integration.py ./bazel-bin/https_fixture ;;
    git) bash .github/package-suite/git.sh 730 ;;
    process-stream) bash .github/package-suite/git.sh 731 ;;
    git-http) bash .github/package-suite/git.sh 732 ;;
    jobs) bash .github/package-suite/services.sh 734 ;;
    workers) bash .github/package-suite/libraries.sh 669 ;;
    secrets) bash .github/package-suite/libraries.sh 670 ;;
    postgres) bash .github/package-suite/database.sh 668 ;;
    resilience)
        cd packages/fang-resilience
        suite_test //:policy_test
        cd example
        suite_build //:resilience_example
        timeout 50s python3 -I -B ../tests/peer.py ./bazel-bin/resilience_example
        cd ../transfer
        suite_build //:transfer
        grep -F 'axiom rattle_process::ffi::' bazel-bin/transfer.verdict.axioms
        timeout --kill-after=10s 90s python3 -I -B client.py ./bazel-bin/transfer ;;
    files)
        cd packages/fang-files
        suite_test //:transfer_test
        cd linux
        suite_test //:confinement_test
        suite_build //:storage
        bash check-imports.sh bazel-bin/storage.verdict.axioms
        timeout 90s python3 -I -B tests/storage.py
        cd ../http
        suite_build //:routes //bench:memory
        bash ../linux/check-imports.sh bazel-bin/routes.verdict.axioms
        timeout 30s python3 -I -B bench/memory.py
        timeout 90s python3 -I -B tests/routes.py
        cd ../ready
        suite_test //:ready_test
        cd consumer
        suite_build --@fang_openssl_backend//:mode=system //:transfers
        ledger=bazel-bin/transfers.verdict.axioms
        grep -F 'axiom fang_https_openssl::ffi::' "$ledger"
        grep -v '^axiom fang_https_openssl::ffi::' "$ledger" > "$RUNNER_TEMP/transfers.storage"
        bash ../../linux/check-imports.sh "$RUNNER_TEMP/transfers.storage"
        timeout --kill-after=10s 12m python3 -IB integration.py ./bazel-bin/transfers ;;
    config)
        cd packages/fang-config
        suite_test //:config_test
        suite_build //:config_consumer //:structured_consumer
        ./bazel-bin/config_consumer
        /usr/bin/python3 -I tests/structured.py ;;
    discovery)
        cd packages/fang-discovery
        suite_test //weighted:weighted_test
        suite_build //weighted/bench:selection
        ./bazel-bin/weighted/bench/selection ;;
    auth)
        cd packages/fang-auth
        suite_build //:fang_auth //:roles
        suite_test //:auth_test
        timeout 30 ./bazel-bin/roles ;;
    mcp)
        cd packages/fang-mcp
        suite_test //:mcp_test
        suite_build //:forge_fixture
        timeout 90s python3 -IB tests/forge.py ./bazel-bin/forge_fixture
        cd ../../tools/fang-dev-mcp
        suite_build //:dev_mcp
        timeout 90 python3 -I client.py ./bazel-bin/dev_mcp ;;
    mysql)
        (cd packages/fang-sql && suite_test //:builder_test)
        cd packages/fang-sql/mysql
        suite_test --@fang_openssl_backend//:mode=system //:adapter_test
        suite_build --@fang_openssl_backend//:mode=system //:backend_test
        bash ../../fang-mysql/ci/check-verdict.sh bazel-bin/backend_test.verdict.axioms
        bash tests/backend.sh --bench ;;
    *) exit 2 ;;
esac
