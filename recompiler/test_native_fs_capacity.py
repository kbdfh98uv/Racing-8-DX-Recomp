# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

class NativeFsCapacityTests(unittest.TestCase):
    def test_contributor_native_fs(self):
        source=Path(__file__).resolve().parents[1]/'runtime/kart_runtime/tests/test_native_fs.cpp'
        for cxx in ('g++','clang++'):
            if not shutil.which(cxx):continue
            with self.subTest(cxx=cxx),tempfile.TemporaryDirectory() as tmp:
                out=Path(tmp)/'test'
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-pthread',str(source),'-o',str(out)],check=True)
                subprocess.run([str(out)],check=True)

if __name__=='__main__':unittest.main()
