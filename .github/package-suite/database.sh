#!/usr/bin/env bash
# Run from the checkout root on a fresh package-suite Linux runner.
set -euo pipefail
source .github/package-suite/common.sh

readonly db_root="$PWD"
readonly db_postgres_image='postgres:17.6-bookworm@sha256:f3bd19c606e442c3d7bdfa8002e03fe260a1023351e0ea4598032022b68dd6e3'
readonly db_mysql_image='mysql:8.4.13.1@sha256:5f6879400661ce93f2d9080c9855cb8b3e2a65b1a509986abb21e78f44268b00'
readonly db_mariadb_image='mariadb:11.8.10-noble@sha256:8ae188b3e7aef0a748fdaa35dbb6274e3c5ebbc0b21a33aca97077f8d52143a5'
readonly db_provider='--@fang_openssl_backend//:mode=system'

db_temp=$(mktemp -d "$RUNNER_TEMP/package-database.XXXXXXXX")
readonly db_temp

# The only IDs on this list come from docker run --cidfile in our private
# directory. Also remove the images' anonymous data volumes on failure.
db_cleanup() {
    local status=$? file id
    trap - EXIT
    for file in "$db_temp"/*.cid; do
        [[ -s "$file" ]] || continue
        id=$(<"$file")
        if [[ "$id" =~ ^[0-9a-f]{64}$ ]]; then
            if ! docker rm --force --volumes "$id" >/dev/null; then
                echo "Could not remove database fixture" >&2
                status=1
            fi
        fi
    done
    rm -rf -- "$db_temp"
    exit "$status"
}
trap db_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

db_start_postgres() {
    local profile=$1 file id
    local -a options=(--detach --memory=1g --pids-limit=256
        --env POSTGRES_USER=fang --env POSTGRES_DB=fang)
    docker pull --platform linux/amd64 "$db_postgres_image"
    docker run "${options[@]}" --cidfile "$db_temp/trust.cid" \
        --publish 127.0.0.1:15432:5432 --env POSTGRES_HOST_AUTH_METHOD=trust "$db_postgres_image"
    if [[ "$profile" == driver ]]; then
        # The driver also verifies rejection of authentication challenges.
        local password
        password=$(openssl rand -hex 32)
        echo "::add-mask::$password"
        POSTGRES_PASSWORD="$password" docker run "${options[@]}" --cidfile "$db_temp/auth.cid" \
            --publish 127.0.0.1:15433:5432 --env POSTGRES_PASSWORD \
            --env POSTGRES_HOST_AUTH_METHOD=scram-sha-256 "$db_postgres_image"
    fi
    for file in "$db_temp"/*.cid; do
        id=$(<"$file")
        timeout 90s bash -c '
            until docker exec "$1" pg_isready -q -h 127.0.0.1 -U fang -d fang; do sleep 1; done
        ' bash "$id"
    done
}

db_transactions() {
    cd "$db_root/packages/fang-postgres"
    suite_build //:fang_postgres //:peer_test //:backend_test
    suite_test //:protocol_test
    timeout 60s ./bazel-bin/peer_test
    db_start_postgres driver
    timeout 90s ./bazel-bin/backend_test
}

db_uuid_postgres() {
    cd "$db_root/packages/fang-uuid/postgres"
    suite_build //:fang_uuid_postgres //:backend_test
    suite_test //:adapter_test
    db_start_postgres adapter
    timeout 60s ./bazel-bin/backend_test
}

db_uuid_codec() {
    cd "$db_root/packages/fang-uuid"
    suite_build //:fang_uuid
    suite_test //:uuid_test

    cd "$db_root/packages/fang-uuid/tests/consumer"
    suite_build //:uuid_fixture //:uuid_v7_fixture
    python3 -I ../compare_uuid.py bazel-bin/uuid_fixture
    python3 -I ../compare_v7.py bazel-bin/uuid_v7_fixture

    cd "$db_root/packages/fang-uuid/json"
    suite_build //:fang_uuid_json
    suite_test //:adapter_test

    # The native harness includes the UUIDv4 layout, provider success and
    # injected partial-fill failure cases. Keep the provider graph check.
    cd "$db_root/packages/fang-uuid-random"
    suite_build "$db_provider" --strip=never //:fang_uuid_random
    suite_test "$db_provider" --strip=never //:uuid_random_test
    bash ci/check-provider.sh system uuid_random_test_harness
}

db_uuid_sqlite() {
    cd "$db_root/packages/fang-uuid/sqlite"
    suite_build //:fang_uuid_sqlite //:roundtrip
    bash ../../fang-sqlite/ci/check-verdict.sh bazel-bin/roundtrip.verdict.axioms consumer
    # The linked SQLite engine creates and closes a fresh in-memory database.
    timeout 60s ./bazel-bin/roundtrip
}

# Create only short-lived fixture credentials and a private CA. The client
# verifies localhost and the server requires TLS on all TCP connections.
db_mysql_material() {
    local dir=$1 engine=$2 password root_password
    umask 077
    install -d -m 700 "$dir"
    install -d -m 755 "$dir/certs" "$dir/init"
    password=$(openssl rand -hex 32)
    root_password=$(openssl rand -hex 32)
    echo "::add-mask::$password"
    echo "::add-mask::$root_password"
    printf '%s' "$password" > "$dir/password-client"
    printf '%s' "$root_password" > "$dir/password-root"
    if [[ "$engine" == mysql ]]; then
        printf "CREATE USER 'fang'@'%%' IDENTIFIED WITH caching_sha2_password BY '%s' REQUIRE SSL;\n" \
            "$password" > "$dir/init/user.sql"
    else
        printf "CREATE USER 'fang'@'%%' IDENTIFIED VIA caching_sha2_password USING PASSWORD('%s') REQUIRE SSL;\n" \
            "$password" > "$dir/init/user.sql"
    fi
    printf "GRANT SELECT, INSERT, CREATE TEMPORARY TABLES ON fang.* TO 'fang'@'%%';\n" >> "$dir/init/user.sql"
    openssl req -x509 -newkey rsa:2048 -nodes -days 1 -sha256 -subj '/CN=Fang UUID fixture CA' \
        -addext 'basicConstraints=critical,CA:TRUE' -addext 'keyUsage=critical,keyCertSign,cRLSign' \
        -keyout "$dir/ca.key" -out "$dir/ca.pem" >/dev/null 2>&1
    openssl req -new -newkey rsa:2048 -nodes -sha256 -subj '/CN=localhost' \
        -keyout "$dir/certs/server.key" -out "$dir/server.csr" >/dev/null 2>&1
    printf '%s\n' 'subjectAltName=DNS:localhost' 'extendedKeyUsage=serverAuth' \
        'keyUsage=critical,digitalSignature,keyEncipherment' > "$dir/extensions"
    openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.pem" -CAkey "$dir/ca.key" \
        -CAcreateserial -days 1 -sha256 -extfile "$dir/extensions" -out "$dir/certs/server.crt" >/dev/null 2>&1
    install -m 644 "$dir/ca.pem" "$dir/certs/ca.pem"
    chmod 644 "$dir/certs/server.crt"
}

db_mysql_backend() {
    local engine=$1 image=$2 version=$3 dir="$db_temp/$1"
    local uid gid id server prefix
    local -a extra=()
    if [[ "$engine" == mysql ]]; then
        server=mysqld
        prefix=MYSQL
    else
        server=mariadbd
        prefix=MARIADB
        extra=(--plugin-load-add=auth_mysql_sha2)
    fi
    docker pull --platform linux/amd64 "$image"
    db_mysql_material "$dir" "$engine"
    uid=$(docker run --rm --entrypoint id "$image" -u mysql)
    gid=$(docker run --rm --entrypoint id "$image" -g mysql)
    sudo chown "$uid:$gid" "$dir/certs/server.key" "$dir/password-root" "$dir/init/user.sql"
    docker run --detach --cidfile "$dir.cid" --memory=1g --pids-limit=256 \
        --publish 127.0.0.1:13306:3306 \
        --mount "type=bind,source=$dir/certs,target=/certs,readonly" \
        --mount "type=bind,source=$dir/init,target=/docker-entrypoint-initdb.d,readonly" \
        --mount "type=bind,source=$dir/password-root,target=/root-password,readonly" \
        --env "${prefix}_ROOT_PASSWORD_FILE=/root-password" --env "${prefix}_DATABASE=fang" "$image" \
        --ssl-ca=/certs/ca.pem --ssl-cert=/certs/server.crt --ssl-key=/certs/server.key \
        --require-secure-transport=ON "${extra[@]}"
    id=$(<"$dir.cid")
    docker exec "$id" "$server" --version | grep -F "$version"
    # Docker can accept TCP before initialization finishes. Wait for one
    # bounded version-10 greeting on the actual published port, without login.
    timeout 125s python3 -I - <<'PY'
import socket
import time

deadline = time.monotonic() + 120
while time.monotonic() < deadline:
    try:
        with socket.create_connection(("127.0.0.1", 13306), timeout=1) as peer:
            with peer.makefile("rb") as stream:
                header = stream.read(4)
                size = int.from_bytes(header[:3], "little")
                if len(header) == 4 and header[3] == 0 and 40 <= size <= 1024:
                    body = stream.read(size)
                    if len(body) == size and body[0] == 10:
                        break
    except OSError:
        pass
    time.sleep(0.5)
else:
    raise SystemExit("Database did not finish initialization")
PY
    timeout 90s ./bazel-bin/backend_test "$dir/password-client" "$dir/ca.pem" "$version"
    # Release the fixed loopback port before the next engine starts.
    docker rm --force --volumes "$id" >/dev/null
    rm -- "$dir.cid"
}

db_uuid_mysql() {
    cd "$db_root/packages/fang-uuid/mysql"
    suite_build "$db_provider" //:fang_uuid_mysql //:backend_test
    suite_test "$db_provider" //:adapter_test
    bash ../../fang-mysql/ci/check-verdict.sh bazel-bin/backend_test.verdict.axioms
    db_mysql_backend mysql "$db_mysql_image" 8.4.13
    db_mysql_backend mariadb "$db_mariadb_image" 11.8.10
}

case "${1:-}" in
    668) db_transactions ;;
    464-codec) db_uuid_codec ;;
    464-postgres) db_uuid_postgres ;;
    464-mysql) db_uuid_mysql ;;
    464-sqlite) db_uuid_sqlite ;;
    *)
        echo 'Expected 668, 464-codec, 464-postgres, 464-mysql or 464-sqlite' >&2
        exit 2
        ;;
esac
