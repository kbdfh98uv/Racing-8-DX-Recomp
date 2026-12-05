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
# x86-64 is the mandatory baseline (SSE2 is part of the x86-64 ABI).
# Test x86-64-v3 only when the host can execute it; it is an optional AVX2/BMI2/FMA tier.
marches=(x86-64)
loader=/lib64/ld-linux-x86-64.so.2
v3_supported=0
if [[ -x "$loader" ]] && "$loader" --help 2>&1 | grep -F 'x86-64-v3 (supported' >/dev/null; then
  marches+=(x86-64-v3)
  v3_supported=1
fi
variants=0
for cc in clang gcc; do
  command -v "$cc" >/dev/null
  for march in "${marches[@]}"; do
    for opt in 0 2 3; do
      for tune in baseline generic gracemont alderlake; do
        flags=()
        if [[ "$tune" != baseline ]]; then flags=(-mtune="$tune"); fi
        exe="$tmp/$cc-$march-$opt-$tune"
        "$cc" -O"$opt" -march="$march" -fno-fast-math -ffp-contract=off "${flags[@]}" "$here/n100_codegen_smoke.c" -o "$exe"
        result="$("$exe")"
        printf '%s -march=%s -O%s %s checksum=%s\n' "$cc" "$march" "$opt" "$tune" "$result"
        [[ "$result" == 1e7fed2c ]]
        size "$exe"
        ((variants += 1))
      done
    done
  done
done
if [[ "$v3_supported" -eq 1 ]]; then
  suffix=', x86-64-v3 optional'
else
  suffix='; x86-64-v3 unavailable'
fi
printf 'PASS: %s synthetic variants (x86-64/SSE2 baseline%s)\n' "$variants" "$suffix"
