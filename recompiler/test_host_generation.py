# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

class HostGenerationTests(unittest.TestCase):
    def test_static_host_generation_lifecycle(self):
        source=Path(__file__).with_name('host_generation_test.cpp')
        for cxx in ('g++','clang++'):
            if not shutil.which(cxx):continue
            with self.subTest(cxx=cxx),tempfile.TemporaryDirectory() as tmp:
                out=Path(tmp)/'test'
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror',
                                str(source),'-o',str(out)],check=True)
                subprocess.run([str(out)],check=True)
if __name__=='__main__':unittest.main()
