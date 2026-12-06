#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Reproduce the CRLF diff vs LF source deletion failure, then verify our
# checkout policy with an actual git checkout using Windows-like autocrlf.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
git init -q "$tmp/original"
git -C "$tmp/original" config user.name Test
git -C "$tmp/original" config user.email test@example.invalid
printf 'first\nsecond\n' > "$tmp/original/file.cpp"
git -C "$tmp/original" add file.cpp
git -C "$tmp/original" commit -qm source
rm "$tmp/original/file.cpp"
git -C "$tmp/original" diff > "$tmp/delete.patch"
git clone -q -c core.autocrlf=false -c core.eol=lf "$tmp/original" "$tmp/target"
sed 's/$/\r/' "$tmp/delete.patch" > "$tmp/crlf.patch"
if git -C "$tmp/target" apply --check "$tmp/crlf.patch" 2>/dev/null; then
  echo 'FAIL: expected CRLF patch to be rejected against LF source' >&2
  exit 1
fi
git init -q "$tmp/patches"
git -C "$tmp/patches" config user.name Test
git -C "$tmp/patches" config user.email test@example.invalid
mkdir -p "$tmp/patches/patches/suyu"
cp "$root/.gitattributes" "$tmp/patches/.gitattributes"
cp "$tmp/delete.patch" "$tmp/patches/patches/suyu/delete.patch"
git -C "$tmp/patches" add .
git -C "$tmp/patches" commit -qm patch
git clone -q -c core.autocrlf=true "$tmp/patches" "$tmp/checkout"
cmp "$tmp/delete.patch" "$tmp/checkout/patches/suyu/delete.patch"
git -C "$tmp/target" apply --check "$tmp/checkout/patches/suyu/delete.patch"
git -C "$tmp/target" apply "$tmp/checkout/patches/suyu/delete.patch"
test ! -e "$tmp/target/file.cpp"
echo 'PASS: LF patch checkout and deletion with Windows-like autocrlf=true'
