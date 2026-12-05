#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
runtime="$root/runtime/kart_runtime"
fetch="$root/packaging/windows/fetch-fork.sh"

[[ -s "$runtime/README.md" ]]
[[ -x "$runtime/tests/build_and_run.sh" ]]
grep -Fq 'runtime="$here/runtime/kart_runtime"' "$fetch"
grep -Fq 'rm -rf -- "$source/src/kart_runtime"' "$fetch"
grep -Fq 'cp -a -- "$runtime/." "$source/src/kart_runtime/"' "$fetch"

tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT
mkdir -p "$tmp/src/kart_runtime"
cp -a -- "$runtime/." "$tmp/src/kart_runtime/"
diff -qr -- "$runtime" "$tmp/src/kart_runtime" >/dev/null

echo "kart_runtime first-party overlay: passed"
