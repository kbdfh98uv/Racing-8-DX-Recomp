#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import pathlib
import subprocess
import sys
import unittest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "tools/n100-anv-shader-stats.py"
spec = importlib.util.spec_from_file_location("stats", SCRIPT)
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)

class StatsTest(unittest.TestCase):
    def test_formats_and_deduplication(self):
        header = "Native code for fragment (src_hash 0xabc) (sha1 1234)"
        asm = "SIMD16 shader: 25 instructions. 2 loops. 80 cycles. 3:4 spills:fills, 9 sends, mode"
        log = "FS SIMD8 shader: 12 inst, 0 loops, 20 cycles, 0:1 spills:fills, 4 sends, mode"
        other = "CS SIMD32 shader: 70 inst, 1 loops, 99 cycles, 5:6 spills:fills, 10 sends"
        data = stats.summarize([header, asm, header, asm, log, other])
        self.assertEqual(data["identified_variants"], 1)
        rows = {(r["stage_or_shader"], r["simd"]):r for r in data["groups"]}
        self.assertEqual(rows[("fragment", 16)]["records"], 1)
        self.assertEqual(rows[("fragment", 16)]["spills"], 3)
        self.assertEqual(rows[("FS", 8)]["fills"], 1)
        self.assertEqual(rows[("CS", 32)]["estimated_cycles"], 99)
        self.assertEqual(data["unmatched_records"], 0)

    def test_missing_and_unknown_formats(self):
        self.assertEqual(stats.summarize([])["groups"], [])
        self.assertEqual(stats.summarize(["invalid spills:fills"])["unmatched_records"], 1)
        proc = subprocess.run([sys.executable, str(SCRIPT), "-"], input="not a shader\n",
                              text=True, capture_output=True)
        self.assertEqual(proc.returncode, 2)

if __name__ == "__main__":
    unittest.main()
