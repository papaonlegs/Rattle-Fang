#!/usr/bin/env bash
# Build the same loopback generator for every HTTP/1 benchmark arm.
set -euo pipefail
out=$(realpath -m "${1:?expected output binary path}")
cd "$(dirname "$0")"
cc -std=c11 -D_GNU_SOURCE -O3 -Wall -Wextra -Werror -pthread main.c http.c options.c -o "$out"
"$out" --version
CLIENT_BINARY="$out" python3 -IB -m unittest discover -s . -p 'test_*.py'
