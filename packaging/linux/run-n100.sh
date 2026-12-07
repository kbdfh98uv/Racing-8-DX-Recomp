#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
shopt -s nullglob
tune=0
elevate=0
case "${1:-}" in
  --tune) tune=1; shift ;;
  --pkexec) tune=1; elevate=1; shift ;;
esac
if (( EUID == 0 )); then
  echo "Run the launcher as your normal user, not root." >&2
  exit 1
fi
launcher="${KARTRECOMP_LAUNCHER:-./kartrecomp}"
[[ -x "$launcher" ]] || { echo "Launcher not executable: $launcher" >&2; exit 1; }
write_sysfs() {
  local file="$1" value="$2"
  [[ -e "$file" ]] || return 0
  if [[ -w "$file" ]]; then
    if printf '%s\n' "$value" > "$file"; then return 0; fi
  elif (( elevate )) && command -v pkexec >/dev/null; then
    if printf '%s\n' "$value" | pkexec /usr/bin/tee "$file" >/dev/null; then return 0; fi
  fi
  printf 'Optional tuning unavailable: %s\n' "$file" >&2
  return 0
}
if (( tune )); then
  for governor in /sys/devices/system/cpu/cpufreq/policy*/scaling_governor; do
    write_sysfs "$governor" performance
  done
  for card in /sys/class/drm/card[0-9]*; do
    [[ -f "$card/device/vendor" && "$(<"$card/device/vendor")" == 0x8086 ]] || continue
    for min in "$card"/gt_min_freq_mhz "$card"/gt/gt*/rps_min_freq_mhz; do
      [[ -f "$min" ]] || continue
      max="${min/min_freq/max_freq}"
      [[ -r "$max" && -r "$min" ]] || continue
      read -r ceiling < "$max" || continue
      read -r current < "$min" || continue
      [[ "$ceiling" =~ ^[0-9]+$ && "$current" =~ ^[0-9]+$ ]] || continue
      # Let the kernel arbitrate CPU/iGPU package power by default.
      # A GPU floor is explicitly opt-in; never raise it automatically.
      target="${KARTRECOMP_N100_GPU_MIN_MHZ:-0}"
      [[ "$target" =~ ^[0-9]{1,4}$ ]] || continue
      target=$((10#$target))
      (( target > 0 )) || continue
      (( target > ceiling )) && target="$ceiling"
      if (( target > current )); then write_sysfs "$min" "$target"; fi
    done
  done
fi
export KARTRECOMP_LOW_SPEC_RT="${KARTRECOMP_LOW_SPEC_RT:-540}"
exec "$launcher" "$@"
