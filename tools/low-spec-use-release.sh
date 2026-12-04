#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Use our compiled CLI tools with a trusted, locally extracted official release.
# No download, no engine stamp override, no replacement of official binaries.
set -euo pipefail
die() { printf '%s\n' "$*" >&2; exit 2; }
[[ $# -ge 4 ]] || die "usage: bash tools/low-spec-use-release.sh APPDIR BUILD_DIR PROFILE_DIR setup|verify|build|check|play [args...]"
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
  setup|verify) tool="$build/app/kartrecomp-setup";;
  build) tool="$build/app/kartrecomp-build";;
  check) tool="$build/app/kartrecomp-setup";;
  play) tool="$app/AppRun";;
  *) die "Unknown mode: $mode";;
esac
export KARTRECOMP_ENGINE="$app/usr/bin/mk8d-engine"
export KARTRECOMP_EXPORTER="$app/usr/bin/kartrecomp-export"
export KARTRECOMP_TOOLCHAIN="$app/usr/lib/kartrecomp/toolchain"
export KARTRECOMP_HOT_LIST="$app/usr/lib/kartrecomp/data/mk8d-3.0.4/hot_blocks.txt"
for exe in "$tool" "$KARTRECOMP_ENGINE" "$KARTRECOMP_EXPORTER" "$KARTRECOMP_TOOLCHAIN/bin/clang"; do
  [[ -f "$exe" && -x "$exe" ]] || die "Missing executable: $exe"
done
[[ -s "$app/usr/bin/ENGINE_VERSION" ]] || die "Missing original ENGINE_VERSION"
[[ -s "$KARTRECOMP_HOT_LIST" ]] || die "Missing hot block list"
# Use the original version file via BuilderPaths::Detect, never overwrite it.
printf 'Using official engine stamp: %s\n' "$(cat "$app/usr/bin/ENGINE_VERSION")" >&2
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
esac
