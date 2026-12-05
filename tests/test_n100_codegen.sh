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
# Add higher psABI levels only when the host and OS can execute them.
marches=(x86-64)
optional_levels=()
loader=/lib64/ld-linux-x86-64.so.2
if [[ -x "$loader" ]]; then
  loader_caps="$("$loader" --help 2>&1)"
  for level in x86-64-v2 x86-64-v3; do
    if grep -F "$level (supported" <<<"$loader_caps" >/dev/null; then
      marches+=("$level")
      optional_levels+=("$level")
    fi
  done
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
if [[ ${#optional_levels[@]} -gt 0 ]]; then
  suffix=", optional levels tested: ${optional_levels[*]}"
else
  suffix=", no optional ISA level detected"
fi
printf 'PASS: %s synthetic variants (x86-64/SSE2 baseline%s)\n' "$variants" "$suffix"
