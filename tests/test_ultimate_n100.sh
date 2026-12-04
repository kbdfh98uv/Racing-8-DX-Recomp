#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
kit="$tmp/kit with spaces"; app="$tmp/official app"; profile="$tmp/private profile"
mkdir -p "$kit/tools" "$app" "$profile/config/kartrecomp" "$tmp/bin"
cp "$here/tools/ultimate-n100.sh" "$here/tools/n100-anv-profile.py" "$kit/tools/"
cat > "$kit/tools/low-spec-use-release.sh" <<'SH'
#!/usr/bin/env bash
set -euo pipefail
[[ "$1" == "$EXPECT_APP" && "$2" == "$EXPECT_KIT" && "$3" == "$EXPECT_PROFILE" ]]
printf 'mode=%s batch=%s\n' "$4" "${KARTRECOMP_NATIVE_TEX_BATCH:-unset}"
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
chmod +x "$tmp/bin/vulkaninfo"
export PATH="$tmp/bin:$PATH" EXPECT_APP="$app" EXPECT_KIT="$kit" EXPECT_PROFILE="$profile"
run=(bash "$kit/tools/ultimate-n100.sh")
"${run[@]}" --help | grep 'NOT a rebuilt engine'
[[ "$("${run[@]}" check "$app" "$profile")" == 'mode=check batch=unset' ]]
[[ "$("${run[@]}" verify "$app" "$profile")" == 'mode=verify batch=unset' ]]
"${run[@]}" play "$app" "$profile" | grep 'mode=play batch=4'
KARTRECOMP_NATIVE_TEX_BATCH=12 "${run[@]}" play-baseline "$app" "$profile" | grep 'mode=play batch=unset'
printf 'KARTRECOMP_NATIVE_TEX_BATCH=16\n' > "$profile/config/kartrecomp/launch.env"
if "${run[@]}" play "$app" "$profile"; then echo 'override accepted' >&2; exit 1; fi
rm "$profile/config/kartrecomp/launch.env"
if "${run[@]}" play "$app" "$profile" extra; then echo 'extra arguments accepted' >&2; exit 1; fi
if "${run[@]}" setup "$app" "$profile"; then echo 'missing setup arguments accepted' >&2; exit 1; fi
if "${run[@]}" nope "$app" "$profile"; then echo 'unknown mode accepted' >&2; exit 1; fi
echo 'Ultimate N100 wrapper smoke PASS (mock engine bridge and Vulkan probe)'
