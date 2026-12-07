#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Test the release bridge with synthetic files only, never game data.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
app="$tmp/release with spaces"
build="$tmp/our build"
profile="$tmp/private profile"
mkdir -p "$app/usr/bin" "$app/usr/lib/kartrecomp/toolchain/bin" "$app/usr/lib/kartrecomp/data/mk8d-3.0.4" "$build/app"
printf 'original-abi6\n' > "$app/usr/bin/ENGINE_VERSION"
printf 'blk_test\n' > "$app/usr/lib/kartrecomp/data/mk8d-3.0.4/hot_blocks.txt"
for f in "$app/usr/bin/mk8d-engine" "$app/usr/bin/kartrecomp-export" "$app/usr/lib/kartrecomp/toolchain/bin/clang"; do
  printf '#!/bin/sh\nexit 0\n' > "$f"
  chmod +x "$f"
done
cat > "$build/app/kartrecomp-setup" <<'SH'
#!/bin/bash
set -eu
[[ "$KARTRECOMP_ENGINE" == "${EXPECT_ENGINE_DIR:-$EXPECT_APP/usr/bin}/mk8d-engine" ]]
[[ "$KARTRECOMP_EXPORTER" == "${EXPECT_ENGINE_DIR:-$EXPECT_APP/usr/bin}/kartrecomp-export" ]]
[[ "$XDG_DATA_HOME" == "$EXPECT_PROFILE/data" ]]
[[ "$XDG_CONFIG_HOME" == "$EXPECT_PROFILE/config" ]]
[[ "$XDG_CACHE_HOME" == "$EXPECT_PROFILE/cache" ]]
[[ -z "${RECOMPLAUNCHER_DATA+x}" ]]
printf '%s\n' "$@"
SH
chmod +x "$build/app/kartrecomp-setup"
export EXPECT_APP="$app" EXPECT_PROFILE="$profile"
bridge="$here/tools/low-spec-use-release.sh"
out="$(RECOMPLAUNCHER_DATA=/wrong bash "$bridge" "$app" "$build" "$profile" setup --base 'private base.nsp')"
[[ "$out" == $'--keep-originals\n--base\nprivate base.nsp' ]]
[[ "$(bash "$bridge" "$app" "$build" "$profile" verify)" == verify ]]
[[ "$(cat "$app/usr/bin/ENGINE_VERSION")" == original-abi6 ]]
cp "$build/app/kartrecomp-setup" "$app/AppRun"
[[ "$(bash "$bridge" "$app" "$build" "$profile" play)" == play ]]
if bash "$bridge" "$app" "$build" "$profile" play --unexpected; then echo "extra play arguments accepted" >&2; exit 1; fi
mkdir -p "$profile/config/kartrecomp"
printf '/outside\n' > "$profile/config/kartrecomp/storage.txt"
if bash "$bridge" "$app" "$build" "$profile" verify; then echo "storage override accepted" >&2; exit 1; fi
rm "$profile/config/kartrecomp/storage.txt"
if bash "$bridge" "$app" "$build" "$app/private" verify; then echo "nested profile accepted" >&2; exit 1; fi
# Real bridge selection with synthetic trusted artifact files.
candidate="$tmp/validated fork"; mkdir "$candidate"
cp "$app/usr/bin/mk8d-engine" "$app/usr/bin/kartrecomp-export" "$candidate/"
printf '1234567890-abi6\n' > "$candidate/ENGINE_VERSION"
source_id="$(printf '%064d' 1)"
printf '%s\n' "$source_id" > "$candidate/ENGINE_SOURCE_SHA256"
printf '%040d\n' 1 > "$candidate/SOURCE_COMMIT"
printf 'candidate_source_sha256=%s\n' "$source_id" > "$build/ENGINE_PATCHSET.txt"
(cd "$candidate" && sha256sum mk8d-engine kartrecomp-export ENGINE_VERSION ENGINE_SOURCE_SHA256 SOURCE_COMMIT > SHA256SUMS)
export KARTRECOMP_VALIDATED_ENGINE_DIR="$candidate" EXPECT_ENGINE_DIR="$candidate"
if bash "$bridge" "$app" "$build" "$profile" verify; then echo 'official profile reused' >&2; exit 1; fi
export EXPECT_PROFILE="$tmp/candidate profile"
[[ "$(bash "$bridge" "$app" "$build" "$EXPECT_PROFILE" setup --base private)" ==  "$bridge" "$app" "$build" "$profile" verify; then echo "missing stamp accepted" >&2; exit 1; fi
echo PASS
--keep-originals\n--base\nprivate' ]]
[[ "$(bash "$bridge" "$app" "$build" "$EXPECT_PROFILE" play)" == play ]]
if KARTRECOMP_VALIDATED_ENGINE_DIR= bash "$bridge" "$app" "$build" "$EXPECT_PROFILE" verify; then echo 'candidate profile used with official engine' >&2; exit 1; fi
printf 'tampered\n' >> "$candidate/mk8d-engine"
if bash "$bridge" "$app" "$build" "$EXPECT_PROFILE" verify; then echo 'tampered engine accepted' >&2; exit 1; fi
unset KARTRECOMP_VALIDATED_ENGINE_DIR EXPECT_ENGINE_DIR
export EXPECT_PROFILE="$profile"
rm "$app/usr/bin/ENGINE_VERSION"
if bash "$bridge" "$app" "$build" "$profile" verify; then echo "missing stamp accepted" >&2; exit 1; fi
echo PASS
