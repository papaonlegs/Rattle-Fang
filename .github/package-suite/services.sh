#!/usr/bin/env bash
# Dispatch one hosted package job from the repository root.
set -euo pipefail
source .github/package-suite/common.sh

case "${1:-}" in
    387)
        cd packages/fang-otel
        suite_build //metrics:fang_otel_metrics
        suite_test //metrics:metrics_test

        cd metrics/consumer
        suite_build //:metrics_example
        collector="$(command -v otelcol-contrib)"
        # The fixture starts the pinned collector separately for each temporality.
        timeout --kill-after=5s 120s python3 -I collector.py "$collector" "$PWD/bazel-bin/metrics_example"
        ;;
    388)
        cd packages/fang-discovery
        suite_build //ttl:fang_discovery_ttl
        suite_test //ttl:ttl_test

        cd ttl/consumer
        suite_build //:ttl_consumer
        timeout --kill-after=5s 30s python3 -I service.py "$PWD/bazel-bin/ttl_consumer"
        ;;
    391)
        cd packages/fang-sql
        suite_build //:fang_sql
        suite_test //:builder_test

        cd sqlite
        suite_build //:fang_sql_sqlite
        cd ../tests/sqlite
        suite_build //:sqlite_consumer
        bash ../../../fang-sqlite/ci/check-verdict.sh bazel-bin/sqlite_consumer.verdict.axioms consumer
        timeout --kill-after=5s 60s ./bazel-bin/sqlite_consumer
        ;;
    734)
        cd packages/fang-jobs
        suite_build //:fang_jobs
        suite_test //:jobs_test

        cd sqlite
        suite_build //:fang_jobs_sqlite
        suite_test //:queue_test

        cd ../examples/reports
        suite_build //:reports
        bash ../../../fang-sqlite/ci/check-verdict.sh bazel-bin/reports.verdict.axioms consumer
        # The restart and lease recovery scenario requires a fresh on-disk database.
        reports_dir="$(mktemp -d "${RUNNER_TEMP:?}/fang-reports.XXXXXXXX")"
        trap 'rm -rf -- "$reports_dir"' EXIT
        timeout --kill-after=5s 90s ./bazel-bin/reports "$reports_dir/jobs.db"
        test -s "$reports_dir/jobs.db"
        ;;
    *)
        printf '%s\n' 'Expected a package issue number (387, 388, 391 or 734).' >&2
        exit 2
        ;;
esac
