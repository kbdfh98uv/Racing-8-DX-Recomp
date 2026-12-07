#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
kit="$tmp/kit with spaces"; app="$tmp/official app"; profile="$tmp/private profile"
mkdir -p "$kit/tools" "$app" "$profile/config/kartrecomp" "$tmp/bin"
cp "$here/tools/ultimate-n100.sh" "$here/tools/n100-anv-profile.py" "$here/tools/n100-graphics-preset.py" "$kit/tools/"
cat > "$kit/tools/low-spec-use-release.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == "$EXPECT_APP" && "$2" == "$EXPECT_KIT" && "$3" == "$EXPECT_PROFILE" ]]
printf 'mode=%s arch=%s tune=%s batch=%s\n' "$4" "${KARTRECOMP_TARGET_ARCH:-auto}" "${KARTRECOMP_TARGET_TUNE:-default}" "${KARTRECOMP_NATIVE_TEX_BATCH:-unset}"
if [[ "$4" == play-direct ]]; then
  printf 'low-spec=%s device-context=%s effects=%s\n' "${KARTRECOMP_LOW_SPEC:-unset}" "${KARTRECOMP_NATIVE_DEVICE_CONTEXT:-unset}" "${KARTRECOMP_LOW_SPEC_EFFECTS:-unset}"
fi
SH
cat > "$tmp/bin/vulkaninfo" <<'SH'
#!/bin/sh
cat <<'EOF'
GPU0:
    apiVersion = 1.3.280
    vendorID = 0x8086
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    driverID = DRIVER_ID_INTEL_OPEN_SOURCE_MESA
EOF
SH
mkdir -p "$app/usr/lib/kartrecomp/toolchain/bin"
cat > "$app/usr/lib/kartrecomp/toolchain/bin/clang" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$@" > "$FAKE_CLANG_ARGS"
out=
while [[ $# -gt 0 ]]; do
  if [[ "$1" == -o && $# -gt 1 ]]; then out="$2"; shift 2; else shift; fi
done
[[ -n "$out" ]] && : > "$out"
SH
chmod +x "$app/usr/lib/kartrecomp/toolchain/bin/clang"
chmod +x "$tmp/bin/vulkaninfo"
export PATH="$tmp/bin:$PATH" EXPECT_APP="$app" EXPECT_KIT="$kit" EXPECT_PROFILE="$profile" FAKE_CLANG_ARGS="$tmp/clang-args"
run=(bash "$kit/tools/ultimate-n100.sh")
"${run[@]}" --help | grep 'NOT a rebuilt engine'
[[ "$("${run[@]}" check "$app" "$profile")" == 'mode=check arch=auto tune=default batch=unset' ]]
[[ "$("${run[@]}" verify "$app" "$profile")" == 'mode=verify arch=auto tune=default batch=unset' ]]
setup_sse2="$("${run[@]}" setup-sse2 "$app" "$profile" --base "$tmp/base.nsp")"
[[ "$setup_sse2" == 'mode=setup arch=x86-64 tune=gracemont batch=unset' ]]
grep -Fx -- '-march=x86-64' "$FAKE_CLANG_ARGS" >/dev/null
grep -Fx -- '-mtune=gracemont' "$FAKE_CLANG_ARGS" >/dev/null
"${run[@]}" play "$app" "$profile" | grep 'mode=play arch=auto tune=default batch=4'
KARTRECOMP_NATIVE_TEX_BATCH=12 "${run[@]}" play-baseline "$app" "$profile" | grep 'mode=play arch=auto tune=default batch=unset'
if "${run[@]}" play-direct "$app" "$profile"; then echo 'unvalidated direct launch accepted' >&2; exit 1; fi
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" play-direct "$app" "$profile" | grep 'mode=play-direct arch=auto tune=default batch=4'
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" play-direct-baseline "$app" "$profile" | grep 'mode=play-direct arch=auto tune=default batch=unset'
if "${run[@]}" play-direct-low-spec "$app" "$profile"; then echo 'unvalidated low-spec launch accepted' >&2; exit 1; fi
direct="$(KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" KARTRECOMP_LOW_SPEC=0 \
  KARTRECOMP_NATIVE_DEVICE_CONTEXT=0 KARTRECOMP_LOW_SPEC_EFFECTS=original \
  "${run[@]}" play-direct-low-spec "$app" "$profile")"
grep -Fx 'mode=play-direct arch=auto tune=default batch=4' <<< "$direct"
grep -Fx 'low-spec=1 device-context=1 effects=original' <<< "$direct"
for key in KARTRECOMP_LOW_SPEC KARTRECOMP_NATIVE_DEVICE_CONTEXT; do
  printf '%s=0\n' "$key" > "$profile/config/kartrecomp/launch.env"
  if KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" play-direct-low-spec "$app" "$profile" > "$tmp/out" 2>&1; then
    echo "low-spec override accepted: $key" >&2; exit 1
  fi
  grep -Fx "Conflicting launch.env keys; review manually: $key" "$tmp/out"
  grep -Fx "$key=0" "$profile/config/kartrecomp/launch.env"
done
printf 'KARTRECOMP_NATIVE_TEX_BATCH=16\n' > "$profile/config/kartrecomp/launch.env"
if "${run[@]}" play "$app" "$profile"; then echo 'override accepted' >&2; exit 1; fi
rm "$profile/config/kartrecomp/launch.env"
if "${run[@]}" play "$app" "$profile" extra; then echo 'extra arguments accepted' >&2; exit 1; fi
if "${run[@]}" setup "$app" "$profile"; then echo 'missing setup arguments accepted' >&2; exit 1; fi
if "${run[@]}" nope "$app" "$profile"; then echo 'unknown mode accepted' >&2; exit 1; fi
if "${run[@]}" preset-360 "$app" "$profile"; then echo 'unvalidated preset accepted' >&2; exit 1; fi
touch "$profile/.kart-validated-engine"
printf '[Core]\nuse_speed_limit=false\nspeed_limit=200\n[Other]\nkeep=1\n' > "$profile/config/kartrecomp/sdl2-config.ini"
printf 'framegen=builtin\nquality=7\nunknown=keep\nframegen=fsr3\n' > "$profile/config/kartrecomp/kartrecomp_overlay.ini"
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" preset-360 "$app" "$profile"
overlay="$profile/config/kartrecomp/kartrecomp_overlay.ini"
ini="$profile/config/kartrecomp/sdl2-config.ini"
grep -Fx 'quality=4' "$overlay"
grep -Fx 'resolution=1' "$overlay"
grep -Fx 'framegen=off' "$overlay"
[[ "$(grep -c '^framegen=' "$overlay")" == 1 ]]
grep -Fx 'unknown=keep' "$overlay"
grep -Fx 'speed_limit=100' "$ini"
grep -Fx 'use_speed_limit=true' "$ini"
grep -Fx 'keep=1' "$ini"
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" preset-240 "$app" "$profile"
grep -Fx 'quality=5' "$overlay"
grep -Fx 'sharpness=1' "$overlay"
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" preset-360-fast "$app" "$profile"
grep -Fx 'quality=4' "$overlay"
grep -Fx 'sharpness=0' "$overlay"
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" preset-240-fast "$app" "$profile"
grep -Fx 'quality=5' "$overlay"
grep -Fx 'sharpness=0' "$overlay"
grep -Fx 'speed_percent=100' "$overlay"
grep -Fx 'framegen=off' "$overlay"
KARTRECOMP_VALIDATED_ENGINE_DIR="$tmp/mock-engine" "${run[@]}" preset-360 "$app" "$profile"
grep -Fx 'sharpness=1' "$overlay"
echo 'Ultimate N100 wrapper smoke PASS (mock bridge, SSE2 profile and Vulkan probe)'
