#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Use our CLI with a trusted official release or an explicitly selected validated fork engine.
# No download, stamp override, replacement of official binaries or silent fallback.
set -euo pipefail
die() { printf '%s\n' "$*" >&2; exit 2; }
[[ $# -ge 4 ]] || die "usage: bash tools/low-spec-use-release.sh APPDIR BUILD_DIR PROFILE_DIR setup|verify|build|check|play|play-direct [args...]"
app="$(realpath -e "$1")"
build="$(realpath -e "$2")"
profile="$(realpath -m "$3")"
mode="$4"
shift 4
[[ -d "$app" && -d "$build" ]] || die "AppDir and build directory must exist"
[[ "$profile" != / && "$profile" != "$HOME" && "$profile" != "$app" && "$profile" != "$build" ]] || die "Choose a separate profile directory"
case "$profile/" in
  "$app/"*|"$build/"*) die "Profile must be outside the AppDir and build tree";;
esac
case "$mode" in
  setup|verify|play-direct) tool="$build/app/kartrecomp-setup";;
  build) tool="$build/app/kartrecomp-build";;
  check) tool="$build/app/kartrecomp-setup";;
  play) tool="$app/AppRun";;
  *) die "Unknown mode: $mode";;
esac
engine_dir="$app/usr/bin"
candidate_identity=""
if [[ -n "${KARTRECOMP_VALIDATED_ENGINE_DIR:-}" ]]; then
  engine_dir="$(realpath -e "$KARTRECOMP_VALIDATED_ENGINE_DIR")" || die "Validated engine directory missing"
  [[ -d "$engine_dir" ]] || die "Validated engine directory missing"
  case "$profile/" in "$engine_dir/"*) die "Profile must be outside the engine artifact";; esac
  if [[ -f "$build/ENGINE_PATCHSET.txt" ]]; then
    expected="$(sed -n 's/^candidate_source_sha256=//p' "$build/ENGINE_PATCHSET.txt")"
  else
    source_root="$(cd "$(dirname "$0")/.." && pwd)"
    [[ -f "$source_root/packaging/engine_source_id.py" ]] || die "CLI kit has no source identity"
    expected="$(python3 "$source_root/packaging/engine_source_id.py")"
  fi
  [[ "$expected" =~ ^[0-9a-f]{64}$ ]] || die "Invalid expected engine source identity"
  candidate_identity="$(python3 - "$engine_dir" "$expected" <<'PY'
import hashlib
from pathlib import Path
import re
import sys
root=Path(sys.argv[1])
names={'mk8d-engine','kartrecomp-export','ENGINE_VERSION','ENGINE_SOURCE_SHA256','SOURCE_COMMIT'}
manifest=root/'SHA256SUMS'
if not manifest.is_file() or manifest.is_symlink() or manifest.stat().st_size>4096:
    sys.exit('Missing or invalid engine checksums')
seen={}
for line in manifest.read_text().splitlines():
    m=re.fullmatch(r'([0-9a-f]{64})  ([A-Za-z0-9_.-]+)',line)
    if not m or m[2] not in names or m[2] in seen:
        sys.exit('Invalid engine checksum inventory')
    seen[m[2]]=m[1]
if set(seen)!=names:sys.exit('Incomplete engine checksum inventory')
for name,want in seen.items():
    p=root/name
    if p.is_symlink() or not p.is_file():sys.exit(f'Invalid engine artifact: {name}')
    if name not in ('mk8d-engine','kartrecomp-export') and p.stat().st_size>256:
        sys.exit('Invalid engine metadata')
    h=hashlib.sha256()
    with p.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):h.update(block)
    if h.hexdigest()!=want:sys.exit(f'Engine artifact checksum mismatch: {name}')
if (root/'ENGINE_SOURCE_SHA256').read_text().strip()!=sys.argv[2]:
    sys.exit('Engine source identity does not match the selected CLI kit')
if not re.fullmatch(r'[0-9a-f]{40}',(root/'SOURCE_COMMIT').read_text().strip()):
    sys.exit('Invalid engine source commit')
if not re.fullmatch(r'[0-9a-f]{10}-abi6',(root/'ENGINE_VERSION').read_text().strip()):
    sys.exit('Invalid engine version')
print(sys.argv[2]+':'+seen['mk8d-engine']+':'+seen['kartrecomp-export'])
PY
)" || die "Refusing unverified candidate engine"
  # Force the installed-game path, not a remembered developer checkout.
  export KARTRECOMP_INSTALLED=1
fi
export KARTRECOMP_ENGINE="$engine_dir/mk8d-engine"
export KARTRECOMP_EXPORTER="$engine_dir/kartrecomp-export"
export KARTRECOMP_TOOLCHAIN="$app/usr/lib/kartrecomp/toolchain"
export KARTRECOMP_HOT_LIST="$app/usr/lib/kartrecomp/data/mk8d-3.0.4/hot_blocks.txt"
for exe in "$tool" "$KARTRECOMP_ENGINE" "$KARTRECOMP_EXPORTER" "$KARTRECOMP_TOOLCHAIN/bin/clang"; do
  [[ -f "$exe" && -x "$exe" ]] || die "Missing executable: $exe"
done
[[ -s "$engine_dir/ENGINE_VERSION" ]] || die "Missing selected ENGINE_VERSION"
[[ -s "$KARTRECOMP_HOT_LIST" ]] || die "Missing hot block list"
# Use the selected version file via BuilderPaths::Detect, never overwrite it.
identity_file="$profile/.kart-validated-engine"
if [[ -n "$candidate_identity" ]]; then
  if [[ -e "$identity_file" || -L "$identity_file" ]]; then
    [[ -f "$identity_file" && ! -L "$identity_file" && "$(cat "$identity_file")" == "$candidate_identity" ]] || die "Choose a separate profile for this exact engine/exporter pair"
  else
    [[ ! -e "$profile" || -d "$profile" ]] || die "Invalid profile directory"
    if [[ -d "$profile" && -n "$(find "$profile" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
      die "Choose a new empty candidate profile; never reuse the official profile"
    fi
    (umask 077; mkdir -p "$profile"; set -o noclobber; printf '%s\n' "$candidate_identity" > "$identity_file")
  fi
  printf 'Using validated fork engine stamp: %s (source %s)\n' "$(cat "$engine_dir/ENGINE_VERSION")" "$(cat "$engine_dir/SOURCE_COMMIT")" >&2
else
  [[ ! -e "$identity_file" && ! -L "$identity_file" ]] || die "This profile belongs to a validated fork engine"
  printf 'Using official engine stamp: %s\n' "$(cat "$engine_dir/ENGINE_VERSION")" >&2
fi
# Keep private files and caches under an explicitly chosen profile.
# Do not let RecompLauncher redirect to a different install.
unset RECOMPLAUNCHER_DATA
export XDG_DATA_HOME="$profile/data" XDG_CONFIG_HOME="$profile/config" XDG_CACHE_HOME="$profile/cache"
umask 077
mkdir -p "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME"
# A stored storage selection can redirect outside this profile. Refuse it;
# never silently move or overwrite a separate installation.
[[ ! -e "$XDG_CONFIG_HOME/kartrecomp/storage.txt" && ! -L "$XDG_CONFIG_HOME/kartrecomp/storage.txt" ]] || die "Profile has a storage override; choose a dedicated profile with default storage"
# Optional: resolve only our CLI's libraries using the extracted release.
# The dynamic loader's --library-path is not inherited by engine/compiler children.
runner=("$tool")
if [[ "$mode" != play && "${KARTRECOMP_USE_RELEASE_LIBS:-0}" == 1 ]]; then
  loader=/lib64/ld-linux-x86-64.so.2
  [[ -x "$loader" && -d "$app/usr/lib" ]] || die "Missing x86-64 loader or release library directory"
  runner=("$loader" --library-path "$app/usr/lib" "$tool")
fi
case "$mode" in
  check)
    [[ $# -eq 0 ]] || die "check takes no additional arguments"
    # Check dynamic dependencies, not engine ABI or an actual game boot.
    if [[ "${KARTRECOMP_USE_RELEASE_LIBS:-0}" == 1 ]]; then
      "$loader" --library-path "$app/usr/lib" --list "$tool"
      "$loader" --library-path "$app/usr/lib" --list "$build/app/kartrecomp-build"
    else
      for exe in "$tool" "$build/app/kartrecomp-build"; do
        report="$(ldd "$exe" 2>&1)" || die "Cannot inspect $exe: $report"
        printf '%s\n' "$report"
        [[ "$report" != *"not found"* ]] || die "Unresolved dependency: $exe"
      done
    fi
    ;;
  setup) exec "${runner[@]}" --keep-originals "$@";;
  verify) [[ $# -eq 0 ]] || die "verify takes no additional arguments"; exec "${runner[@]}" verify;;
  build) exec "${runner[@]}" "$@";;
  play) [[ $# -eq 0 ]] || die "play takes no additional arguments"; exec "$tool" play;;
  play-direct) [[ $# -eq 0 ]] || die "play-direct takes no additional arguments"; [[ -n "$candidate_identity" ]] || die "play-direct requires a validated fork engine"; exec "${runner[@]}" play-direct;;
esac
