#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in Intel ANV runtime experiment. Never changes Mesa, Vulkan ICDs or game files."""
import argparse
import json
import os
import re
import subprocess
import sys

# Includes original-engine options plus fork-only controls (ignored by older engines).
CANDIDATE = {
    "KARTRECOMP_UPLOAD_THREADS": "1",
    "KARTRECOMP_SNAP_THREADS": "1",
    "KARTRECOMP_NATIVE_PIPELINE_WORKERS": "2",
    "KARTRECOMP_NATIVE_TEXTURE_WORKERS": "2",
    "KARTRECOMP_NATIVE_PRECOMPILE_WORKERS": "2",
    "KARTRECOMP_NATIVE_TEX_BATCH": "4",
    "KARTRECOMP_NATIVE_LAYOUT_CACHE": "1",
    "KARTRECOMP_NATIVE_READONLY_REUSE": "1",
    "KARTRECOMP_NATIVE_PUSH_REUSE": "1",
}
# The direct CLI does not run Qt's auto-profile. Opt in explicitly without
# changing the existing candidate and baseline used by previous comparisons.
LOW_SPEC_DIRECT = {
    "KARTRECOMP_LOW_SPEC": "1",
    "KARTRECOMP_NATIVE_DEVICE_CONTEXT": "1",
}

# Isolated experiments: apply one switch to the baseline, never silently stack
# unvalidated changes on the normal candidate. Statistics are a separate arm.
EXPERIMENTS = {
    "shader-cse-4": {"KARTRECOMP_NATIVE_SHADER_CSE": "4"},
    "shader-cse-6": {"KARTRECOMP_NATIVE_SHADER_CSE": "6"},
    "shader-cse-7": {"KARTRECOMP_NATIVE_SHADER_CSE": "7"},
    "shader-stats": {"KARTRECOMP_NATIVE_SHADER_CSE_STATS": "1"},
    "module-reuse": {"KARTRECOMP_NATIVE_MODULE_REUSE": "1"},
    "depth-key": {"KARTRECOMP_NATIVE_DEPTH_KEY": "1"},
    "clear-aspects": {"KARTRECOMP_NATIVE_CLEAR_ASPECTS": "1"},
    "batch-image-init": {"KARTRECOMP_NATIVE_BATCH_IMAGE_INIT": "1"},
    "present-full-write": {"KARTRECOMP_NATIVE_PRESENT_FULL_WRITE": "1"},
}

def profile_settings(mode):
    if mode == "baseline":
        return {}
    if mode == "candidate":
        return dict(CANDIDATE)
    if mode == "low-spec-direct":
        return CANDIDATE | LOW_SPEC_DIRECT
    return dict(EXPERIMENTS[mode])

# Clear presence-sensitive switches and isolate other existing experiment knobs.
CLEAR = set(CANDIDATE) | {
    "KARTRECOMP_NATIVE_PREDECODE", "KARTRECOMP_NATIVE_PREDECODE_MIB",
    "KARTRECOMP_NATIVE_TEX_BUDGET_MS", "KARTRECOMP_NATIVE_NOPREFETCH",
    "KARTRECOMP_NATIVE_NOPARALLEL", "KARTRECOMP_NATIVE_NO_BIND_REUSE",
    "KARTRECOMP_FRAMES_IN_FLIGHT", "KARTRECOMP_FRAME_PARTS",
    "KARTRECOMP_PIN", "KARTRECOMP_PIN_RENDER",
    "KARTRECOMP_NATIVE_PREBUILD_SETTLE", "KARTRECOMP_ALWAYS_PREBUILD",
    "KARTRECOMP_NATIVE_FSR_FLIGHT_SETS", "KARTRECOMP_NATIVE_BATCH_IMAGE_INIT",
    "KARTRECOMP_NATIVE_PRESENT_FULL_WRITE",
    "KARTRECOMP_NATIVE_SHADER_CSE", "KARTRECOMP_NATIVE_SHADER_CSE_STATS",
    "KARTRECOMP_NATIVE_MODULE_REUSE", "KARTRECOMP_NATIVE_DEPTH_KEY",
    "KARTRECOMP_NATIVE_CLEAR_ASPECTS",
}
# Do not silently override a user's explicit driver/device selection.
SELECTORS = {"VK_ICD_FILENAMES", "VK_DRIVER_FILES", "VK_ADD_DRIVER_FILES",
             "VK_LOADER_DRIVERS_SELECT", "VK_LOADER_DRIVERS_DISABLE",
             "MESA_VK_DEVICE_SELECT", "MESA_VK_DEVICE_SELECT_FORCE_DEFAULT_DEVICE",
             "DRI_PRIME"}

def launch_conflict_keys(mode):
    return CLEAR | SELECTORS | profile_settings(mode).keys()

def parse_devices(summary):
    devices = []
    current = None
    for line in summary.splitlines():
        match = re.fullmatch(r"\s*GPU(\d+):\s*", line)
        if match:
            current = {"index": int(match.group(1))}
            devices.append(current)
        elif current is not None:
            match = re.fullmatch(r"\s*(apiVersion|vendorID|deviceID|deviceType|deviceName|driverID|driverName|driverInfo)\s*=\s*(.*?)\s*", line)
            if match:
                current[match.group(1)] = match.group(2)
    return devices

def assess(devices):
    hardware = [d for d in devices if d.get("deviceType") != "PHYSICAL_DEVICE_TYPE_CPU"]
    if (len(hardware) != 1 or not devices or hardware[0] is not devices[0] or
            devices[0].get('index') != 0 or len({d.get('index') for d in devices}) != len(devices)):
        return False, "Expected exactly one hardware GPU, listed first; selection is ambiguous otherwise."
    d = hardware[0]
    if (d.get("vendorID", "").lower() != "0x8086" or
            d.get("deviceType") != "PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU" or
            d.get("driverID") != "DRIVER_ID_INTEL_OPEN_SOURCE_MESA"):
        return False, "First hardware GPU is not an Intel integrated GPU with Mesa ANV."
    version = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", d.get("apiVersion", ""))
    if not version or tuple(map(int, version.groups()[:2])) < (1, 3):
        return False, "Device Vulkan API 1.3 or newer is required."
    return True, "ANV candidate detected; presentation and game compatibility remain unverified."

def profile_environment(mode, original):
    env = dict(original)
    for key in CLEAR:
        env.pop(key, None)
    env.update(profile_settings(mode))
    return env

def probe():
    try:
        p = subprocess.run(["vulkaninfo", "--summary"], env=dict(os.environ, LC_ALL="C"),
                           text=True, capture_output=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"eligible": False, "reason": "vulkaninfo failed or unavailable: " + type(exc).__name__, "devices": []}
    devices = parse_devices(p.stdout)
    ok, reason = assess(devices)
    selectors = sorted(SELECTORS.intersection(os.environ))
    if selectors:
        ok, reason = False, "Explicit Vulkan/device selectors are set; run a clean comparison shell."
    return {"eligible": ok, "reason": reason, "devices": devices, "selectors": selectors}

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("probe", "baseline", "candidate", "low-spec-direct", *EXPERIMENTS))
    parser.add_argument("command", nargs=argparse.REMAINDER,
                        help="for a runtime profile: -- command [args]; omit for read-only plan")
    args = parser.parse_args()
    cmd = args.command
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if args.mode == "probe" and cmd:
        parser.error("probe takes no command")
    report = probe()
    report["mode"] = args.mode
    if args.mode != "probe":
        report["set"] = profile_settings(args.mode)
        report["clear"] = sorted(CLEAR - set(report["set"]))
    print(json.dumps(report, indent=2), flush=True)
    if not report["eligible"]:
        return 2
    if not cmd:
        return 0
    print("Runtime experiment only: launch.env may override values; fork-only controls require a rebuilt fork engine.",
          file=sys.stderr, flush=True)
    try:
        os.execvpe(cmd[0], cmd, profile_environment(args.mode, os.environ))
    except OSError as exc:
        print("Cannot execute command: " + str(exc), file=sys.stderr)
        return 2

if __name__ == "__main__":
    sys.exit(main())
