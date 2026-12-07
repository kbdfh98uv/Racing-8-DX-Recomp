#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/n100-anv-profile.py"
spec = importlib.util.spec_from_file_location("profile", SCRIPT)
profile = importlib.util.module_from_spec(spec)
spec.loader.exec_module(profile)
ANV = """GPU0:
    apiVersion = 1.3.280
    vendorID = 0x8086
    deviceID = 0x46d1
    deviceType = PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
    deviceName = Intel(R) Graphics (ADL-N)
    driverID = DRIVER_ID_INTEL_OPEN_SOURCE_MESA
    driverInfo = Mesa test
"""
CPU = """GPU1:
    apiVersion = 1.3.280
    vendorID = 0x10005
    deviceType = PHYSICAL_DEVICE_TYPE_CPU
    driverID = DRIVER_ID_MESA_LLVMPIPE
"""

class ProfileTest(unittest.TestCase):
    def test_anv_with_optional_cpu_device(self):
        for summary in (ANV, ANV + CPU):
            self.assertTrue(profile.assess(profile.parse_devices(summary))[0])

    def test_reject_wrong_driver_vendor_type_or_api(self):
        for old, new in (("0x8086", "0x1002"), ("INTEGRATED_GPU", "DISCRETE_GPU"),
                         ("INTEL_OPEN_SOURCE_MESA", "MESA_LLVMPIPE"), ("1.3.280", "1.2.999"),
                         ("1.3.280", "unknown")):
            self.assertFalse(profile.assess(profile.parse_devices(ANV.replace(old, new)))[0])

    def test_reject_ambiguous_or_missing_devices(self):
        for summary in ("", CPU, ANV + ANV.replace("GPU0:", "GPU1:"), CPU + ANV,
                        ANV.replace("GPU0:", "GPU2:"), ANV + CPU.replace("GPU1:", "GPU0:")):
            self.assertFalse(profile.assess(profile.parse_devices(summary))[0])

    def test_profile_is_reversible_and_preserves_environment(self):
        original = dict.fromkeys(profile.CLEAR, "inherited")
        original["PATH"] = "/bin"
        original["XDG_CACHE_HOME"] = "/private/cache"
        base = profile.profile_environment("baseline", original)
        candidate = profile.profile_environment("candidate", original)
        self.assertEqual(base, {"PATH": "/bin", "XDG_CACHE_HOME": "/private/cache"})
        self.assertEqual(candidate, base | profile.CANDIDATE)
        self.assertEqual(original["KARTRECOMP_NATIVE_PREDECODE"], "inherited")
        self.assertEqual(profile.profile_environment("baseline", candidate), base)

    def test_low_spec_direct_opts_in_without_changing_legacy_modes(self):
        flags = {"KARTRECOMP_LOW_SPEC": "0", "KARTRECOMP_NATIVE_DEVICE_CONTEXT": "0"}
        original = flags | {"KARTRECOMP_LOW_SPEC_EFFECTS": "original", "KARTRECOMP_LOW_SPEC_RT": "720"}
        direct = profile.profile_environment("low-spec-direct", original)
        self.assertEqual(direct, original | profile.CANDIDATE | profile.LOW_SPEC_DIRECT)
        self.assertEqual(profile.profile_environment("candidate", original), original | profile.CANDIDATE)
        self.assertEqual(profile.profile_environment("baseline", original), original)
        self.assertTrue(flags.keys() <= profile.launch_conflict_keys("low-spec-direct"))
        self.assertFalse(flags.keys() & profile.launch_conflict_keys("candidate"))

    def test_isolated_experiments(self):
        original = dict.fromkeys(profile.CLEAR, "inherited")
        original["PATH"] = "/bin"
        for mode, settings in profile.EXPERIMENTS.items():
            with self.subTest(mode=mode):
                self.assertEqual(len(settings), 1)
                self.assertTrue(set(settings).issubset(profile.CLEAR))
                self.assertEqual(profile.profile_environment(mode, original),
                                 {"PATH": "/bin"} | settings)
                self.assertEqual(profile.profile_environment("baseline",
                                 profile.profile_environment(mode, original)), {"PATH": "/bin"})
                self.assertEqual(profile.profile_settings(mode), settings)

    def test_explicit_selector_and_probe_failure(self):
        with patch.dict(os.environ, {"DRI_PRIME": "1"}, clear=True), patch.object(
                profile.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, ANV, "")):
            self.assertFalse(profile.probe()["eligible"])
        with patch.object(profile.subprocess, "run", side_effect=FileNotFoundError):
            self.assertFalse(profile.probe()["eligible"])
        with patch.object(profile.subprocess, "run", side_effect=subprocess.TimeoutExpired("vulkaninfo", 20)):
            self.assertFalse(profile.probe()["eligible"])

    def test_actual_cli_exec_and_failed_probe(self):
        with tempfile.TemporaryDirectory() as temp:
            fake = Path(temp) / "vulkaninfo"
            fake.write_text("#!/bin/sh\ncat <<'EOF'\n" + ANV + "EOF\n")
            fake.chmod(0o755)
            env = {k: v for k, v in os.environ.items() if k not in profile.SELECTORS}
            env["PATH"] = temp + os.pathsep + env["PATH"]
            env["KARTRECOMP_NATIVE_PREDECODE"] = "1"
            cmd = [sys.executable, str(SCRIPT), "candidate", "--", sys.executable, "-c",
                   "import os; assert os.environ['KARTRECOMP_NATIVE_TEX_BATCH']=='4'; "
                   "assert 'KARTRECOMP_NATIVE_PREDECODE' not in os.environ; print('child PASS')"]
            p = subprocess.run(cmd, env=env, text=True, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn("child PASS", p.stdout)
            for mode, settings in profile.EXPERIMENTS.items():
                key, value = next(iter(settings.items()))
                child = "import os; assert os.environ[" + repr(key) + "]==" + repr(value) + "; assert 'KARTRECOMP_NATIVE_TEX_BATCH' not in os.environ; print('isolated PASS')"
                experiment = subprocess.run([sys.executable, str(SCRIPT), mode, "--",
                                             sys.executable, "-c", child],
                                            env=env, text=True, capture_output=True)
                self.assertEqual(experiment.returncode, 0, experiment.stderr)
                self.assertIn("isolated PASS", experiment.stdout)
            env["DRI_PRIME"] = "1"
            p = subprocess.run(cmd, env=env, text=True, capture_output=True)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn("child PASS", p.stdout)

if __name__ == "__main__":
    unittest.main()
