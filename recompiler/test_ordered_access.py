# SPDX-License-Identifier: GPL-3.0-or-later
"""Generated ordinary and ordered scalar memory; O0 torn-read regressions."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from emit_c import generate
from test_emit_c import image

class OrderedAccessTests(unittest.TestCase):
    def test_native_message_passing_and_single_copy_atomicity(self):
        self.check_access(True)

    def test_ordinary_scalar_single_copy_atomicity(self):
        self.check_access(False)

    def check_access(self, ordered):
        words=[]
        load,store=(0x08dffc20,0x089ffc20) if ordered else (0x39400020,0x39000020)
        for k in range(4):
            words.extend((load|(k<<30),0xd65f03c0,store|(k<<30),0xd65f03c0))
        code,_=generate(image(words),roots=list(range(0,len(words)*4,8)),
                        production_candidate=True,guest_cpu='cortex-a57')
        self.assertEqual(code.count('aot_ordered_load' if ordered else 'aot_load(c,'),4)
        self.assertEqual(code.count('aot_ordered_store' if ordered else 'aot_store(c,'),4)
        here=Path(__file__).resolve().parent
        for cc,cxx in (('gcc','g++'),('clang','clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):continue
            for opt in ('-O0','-O2'):
                with self.subTest(cc=cc,opt=opt),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp);(p/'image.c').write_text(code)
                    subprocess.run([cc,'-std=c11',opt,'-march=x86-64','-fno-fast-math','-ffp-contract=off',
                        '-I'+str(here),'-c',str(p/'image.c'),'-o',str(p/'image.o')],check=True)
                    subprocess.run([cxx,'-std=c++20','-O2','-pthread','-I'+str(here.parent/'runtime/kart_runtime'),
                        *([] if ordered else ['-DKART_TEST_ORDINARY']),
                        str(here/'ordered_access_fixture.cpp'),str(p/'image.o'),'-o',str(p/'test')],check=True)
                    subprocess.run([str(p/'test')],check=True,timeout=30)

if __name__=='__main__':unittest.main()
