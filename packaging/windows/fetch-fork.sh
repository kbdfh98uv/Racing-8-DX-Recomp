#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# fetch-fork.sh <dir>: fetch the pinned Suyu fork and apply our patches into a NEW directory.
# Never remove or overwrite an existing checkout: it may contain local work.
set -euo pipefail

usage() {
  echo "usage: $0 <new-empty-destination>" >&2
  exit 2
}
[[ $# -eq 1 && -n "${1:-}" ]] || usage

dir="$1"
here="$(cd "$(dirname "$0")/../.." && pwd)"
repo=https://github.com/dougchansan/suyu-v0.0.4.git
sha=5949cab3ba93233ddd1c319bfc6f010f6cfa910a

# Resolve the parent without resolving the final component: a dangling symlink at
# the destination must also be treated as an existing path and never replaced.
parent_arg="$(dirname "$dir")"
base="$(basename "$dir")"
mkdir -p -- "$parent_arg"
parent="$(cd "$parent_arg" && pwd)"
target="$parent/$base"
if [[ -e "$target" || -L "$target" ]]; then
  printf 'Refusing to overwrite existing destination: %s\n' "$target" >&2
  printf 'Choose a new, unused path; existing checkouts are never deleted.\n' >&2
  exit 2
fi

# Work in a private sibling directory. A failed clone/patch leaves the requested
# destination untouched; only this script-created temporary directory is cleaned.
tmp="$(mktemp -d "$parent/.fetch-fork.XXXXXX")"
trap 'rm -rf -- "$tmp"' EXIT
source="$tmp/source"

git clone --filter=blob:none --no-checkout -c core.autocrlf=false -c core.eol=lf "$repo" "$source"
git -C "$source" checkout --quiet "$sha"
git -C "$source" submodule update --init --recursive --depth 1
for p in "$here"/patches/suyu/*.patch; do
  echo "applying $(basename "$p")"
  git -C "$source" apply --whitespace=nowarn "$p"
done

# kart_runtime is first-party source in this repository. The historical integration
# patch also carried an identical copy; replace that copy with the canonical tree
# before building so future runtime changes do not need to be edited inside a diff.
runtime="$here/runtime/kart_runtime"
[[ -d "$runtime" ]] || { echo "Missing first-party runtime source: $runtime" >&2; exit 1; }
rm -rf -- "$source/src/kart_runtime"
mkdir -p -- "$source/src/kart_runtime"
cp -a -- "$runtime/." "$source/src/kart_runtime/"
diff -qr -- "$runtime" "$source/src/kart_runtime" >/dev/null


# The engine's strict-static loader is required by CMake and suyu.cpp.
# A clean checkout must contain the real implementation, not a generated stub.
missing=()
for f in src/frontend_common/kart_static_recomp.cpp src/frontend_common/kart_static_recomp.h src/kartrecomp_static_recomp.cmake; do
  [[ -s "$source/$f" ]] || missing+=("$f")
done
if (("${#missing[@]}")); then
  printf 'Missing required strict-static engine source: %s\n' "${missing[*]}" >&2
  printf 'Pinned revision: %s. Obtain the matching authored source; do not bypass module validation.\n' "$sha" >&2
  exit 1
fi

# -T prevents a concurrently-created destination directory from turning this
# move into a nested copy. The destination must still be absent at commit time.
if [[ -e "$target" || -L "$target" ]]; then
  printf 'Destination appeared during fetch; refusing to overwrite: %s\n' "$target" >&2
  exit 2
fi
mv -T -- "$source" "$target"
printf 'Prepared patched Suyu tree at %s\n' "$target"
