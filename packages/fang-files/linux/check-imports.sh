#!/usr/bin/env bash
# Require exactly the expected conditional imports in a built foreign image.
set -euo pipefail
verdict=${1:?expected a verdict.axioms path}
test -s "$verdict"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
awk '/^axiom / {sub(/,$/,"",$2); print $2}' "$verdict" | LC_ALL=C sort -u > "$work/actual"
cat > "$work/expected" <<'LIST'
fang_files_linux::ffi::fang_files_close
fang_files_linux::ffi::fang_files_create
fang_files_linux::ffi::fang_files_publish
fang_files_linux::ffi::fang_files_read
fang_files_linux::ffi::fang_files_root
fang_files_linux::ffi::fang_files_seal
fang_files_linux::ffi::fang_files_snapshot
fang_files_linux::ffi::fang_files_write
LIST
diff -u "$work/expected" "$work/actual"
