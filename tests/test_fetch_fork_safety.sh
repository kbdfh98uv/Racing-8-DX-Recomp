#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Regression test: fetch-fork must never delete or overwrite an existing destination.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
script="$root/packaging/windows/fetch-fork.sh"
tmp="$(mktemp -d)"
trap 'rm -rf -- "$tmp"' EXIT

dest="$tmp/existing"
mkdir -p "$dest"
printf 'keep-me\n' > "$dest/local-work.txt"
if bash "$script" "$dest" >"$tmp/out" 2>&1; then
  echo "FAIL: fetch-fork accepted an existing destination" >&2
  exit 1
fi
grep -q 'Refusing to overwrite existing destination' "$tmp/out"
grep -qx 'keep-me' "$dest/local-work.txt"

# A dangling symlink is also an occupied path and must not be replaced.
ln -s "$tmp/nonexistent-target" "$tmp/dangling"
if bash "$script" "$tmp/dangling" >"$tmp/link-out" 2>&1; then
  echo "FAIL: fetch-fork accepted a dangling symlink destination" >&2
  exit 1
fi
grep -q 'Refusing to overwrite existing destination' "$tmp/link-out"
[[ -L "$tmp/dangling" ]]

echo "PASS: existing directory contents and dangling symlink preserved"
