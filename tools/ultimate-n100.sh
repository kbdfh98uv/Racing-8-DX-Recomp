#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Experimental N100 CLI kit, using the user's trusted matching original release.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
kit="$(cd "$here/.." && pwd)"
die() { printf '%s\n' "$*" >&2; exit 2; }
usage() {
  cat <<'HELP'
ULTIMATE N100 — experimental CLI kit (NOT a rebuilt engine)
Usage: bash tools/ultimate-n100.sh MODE APPDIR PROFILE [setup options]
  check           inspect CLI dependencies with the existing release bridge
  preflight       read-only RAM/disk/CPU and Intel ANV snapshot
  preset-360      save 720p output / 360p internal, FSR1, no FG (game stopped)
  preset-240      save 720p output / 240p internal, FSR1, no FG (game stopped)
  preset-360-fast save 360p internal / 720p output, FSR1 EASU only, no sharpening
  preset-240-fast save 240p internal / 720p output, FSR1 EASU only, no sharpening
  setup           explicit x86-64-v3 + Gracemont, hot O3/cold O0
  setup-sse2      explicit x86-64/SSE2 + Gracemont, hot O3/cold O0
  setup-baseline  host-detected ISA with the compiler's default scheduling tune
  verify          mandatory static test boot on the same release
  play            candidate Intel ANV runtime profile
  play-baseline   clean baseline of the same runtime controls
  play-direct     validated fork engine, no resident Qt launcher (clean single player)
  play-direct-baseline  same direct engine, baseline runtime controls
  play-direct-low-spec  direct engine with the low-spec renderer profile explicitly enabled
Optional KARTRECOMP_VALIDATED_ENGINE_DIR selects a matching, checksum-verified fork engine/exporter artifact.
Use separate private profiles for build variants. No game data included.
HELP
}
if [[ $# -eq 0 || "${1:-}" == --help ]]; then usage; exit 0; fi
[[ $# -ge 3 ]] || die "Expected MODE APPDIR PROFILE; see --help"
mode="$1"; app="$(realpath -e "$2")"; profile="$(realpath -m "$3")"; shift 3
[[ -d "$app" ]] || die "APPDIR must be an extracted trusted official release"
bridge=(bash "$here/low-spec-use-release.sh" "$app" "$kit" "$profile")
case "$mode" in
  check|verify) [[ $# -eq 0 ]] || die "Unexpected extra arguments"; exec "${bridge[@]}" "$mode";;
  preset-360|preset-240|preset-360-fast|preset-240-fast)
    [[ $# -eq 0 ]] || die "Unexpected extra arguments"
    [[ -n "${KARTRECOMP_VALIDATED_ENGINE_DIR:-}" && -f "$profile/.kart-validated-engine" ]] || die "Run Setup with a validated engine before setting a preset"
    "${bridge[@]}" check >/dev/null
    quality=4
    [[ "$mode" != preset-240 && "$mode" != preset-240-fast ]] || quality=5
    preset_args=()
    [[ "$mode" != *-fast ]] || preset_args+=(--fast)
    exec python3 "$here/n100-graphics-preset.py" "$profile" "$quality" "${preset_args[@]}"
    ;;
  preflight)
    [[ $# -eq 0 ]] || die "Unexpected extra arguments"
    python3 "$here/low-spec-metrics.py" preflight --profile "$profile"
    exec python3 "$here/n100-anv-profile.py" probe
    ;;
  setup|setup-sse2|setup-baseline)
    [[ $# -gt 0 ]] || die "Provide private Setup inputs; see docs/ULTIMATE_N100.md"
    # Every variant still requires an x86-64 glibc host for the mandatory native-module test boot.
    loader=/lib64/ld-linux-x86-64.so.2
    [[ "$(uname -m)" == x86_64 && -x "$loader" ]] || die "x86-64 glibc host required"
    cc="$app/usr/lib/kartrecomp/toolchain/bin/clang"
    [[ -x "$cc" ]] || die "Original bundled compiler missing"

    unset KARTRECOMP_EXTRA_CFLAGS KARTRECOMP_EXTRA_LDFLAGS KARTRECOMP_NO_FAST_CODE KARTRECOMP_NO_DIRECT_MEM KARTRECOMP_DIRECT_MEM KARTRECOMP_NO_REGIONS KARTRECOMP_NO_PGO KARTRECOMP_TARGET_ARCH KARTRECOMP_TARGET_TUNE
    export KARTRECOMP_HOT_OPT=-O3 KARTRECOMP_COLD_OPT=-O0
    probe_arch=x86-64
    flags=()
    case "$mode" in
      setup)
        # Candidate: verify the complete optional ISA level before forcing it.
        "$loader" --help | grep 'x86-64-v3 (supported' >/dev/null || die "Build host x86-64-v3 support not confirmed"
        export KARTRECOMP_TARGET_ARCH=x86-64-v3 KARTRECOMP_TARGET_TUNE=gracemont
        probe_arch=x86-64-v3
        flags=(-mtune=gracemont)
        ;;
      setup-sse2)
        # Compatibility baseline: same Gracemont tuning, but only the x86-64/SSE2 ISA.
        export KARTRECOMP_TARGET_ARCH=x86-64 KARTRECOMP_TARGET_TUNE=gracemont
        flags=(-mtune=gracemont)
        ;;
      setup-baseline)
        # Leave ISA auto-detection and scheduling tune at the matching release defaults.
        ;;
    esac
    tmp="$(mktemp -d)"
    trap 'rm -rf "$tmp"' EXIT
    "$cc" -x c -c /dev/null -o "$tmp/check.o" -march="$probe_arch" "${flags[@]}" -O3 -fno-fast-math -ffp-contract=off || die "Bundled compiler rejected target"
    rm -rf "$tmp"; trap - EXIT
    # Keep original inputs, run the original strict verifier, and prepare GPU caches locally later.
    exec "${bridge[@]}" setup --skip-pipeline-precompile "$@"
    ;;
  play|play-baseline|play-direct|play-direct-baseline|play-direct-low-spec)
    [[ $# -eq 0 ]] || die "Unexpected extra arguments"
    variant=candidate
    case "$mode" in
      *-baseline) variant=baseline ;;
      play-direct-low-spec) variant=low-spec-direct ;;
    esac
    # A launcher-file override can silently supersede the process-local profile.
    # Reject conflicting settings without editing the private profile.
    python3 - "$here" "$profile" "$variant" <<'PY'
import importlib.util
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location("anv", Path(sys.argv[1]) / "n100-anv-profile.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
p = Path(sys.argv[2]) / "config/kartrecomp/launch.env"
if p.is_file():
    keys = {line.split("=", 1)[0].strip() for line in p.read_text().splitlines()
            if "=" in line and not line.lstrip().startswith("#")}
    conflicts = sorted(keys & mod.launch_conflict_keys(sys.argv[3]))
    if conflicts:
        sys.exit("Conflicting launch.env keys; review manually: " + ", ".join(conflicts))
PY
    action=play
    case "$mode" in
      play-direct*) [[ -n "${KARTRECOMP_VALIDATED_ENGINE_DIR:-}" ]] || die "Direct launch requires KARTRECOMP_VALIDATED_ENGINE_DIR"; action=play-direct;;
    esac
    exec python3 "$here/n100-anv-profile.py" "$variant" -- "${bridge[@]}" "$action"
    ;;
  *) die "Unknown mode: $mode";;
esac
