#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Synthetic code generation only; not a performance or engine test.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
if [[ "$(uname -m)" != x86_64 ]]; then
  echo "SKIP: x86-64 host required"
  exit 0
fi
loader=/lib64/ld-linux-x86-64.so.2
if [[ ! -x "$loader" ]] || ! "$loader" --help | grep 'x86-64-v3 (supported' >/dev/null; then
  echo "SKIP: x86-64-v3 execution support not confirmed"
  exit 0
fi
for cc in clang gcc; do
  command -v "$cc" >/dev/null
  for opt in 0 2 3; do
    for tune in baseline generic gracemont alderlake; do
      flags=()
      if [[ "$tune" != baseline ]]; then flags=(-mtune="$tune"); fi
      exe="$tmp/$cc-$opt-$tune"
      "$cc" -O"$opt" -march=x86-64-v3 -fno-fast-math -ffp-contract=off "${flags[@]}" "$here/n100_codegen_smoke.c" -o "$exe"
      result="$("$exe")"
      printf '%s -O%s %s checksum=%s\n' "$cc" "$opt" "$tune" "$result"
      [[ "$result" == 1e7fed2c ]]
      size "$exe"
    done
  done
done
echo "PASS: 24 synthetic variants"
