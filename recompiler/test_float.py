# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import struct
import tempfile
from pathlib import Path
import shutil
import subprocess
import unittest
from test_emit_c import Context,image,U64
from emit_c import generate
from aarch64 import decode

def bits(f):return struct.unpack('<Q',struct.pack('<d',f))[0]

class FloatingTests(unittest.TestCase):
    def test_scalar_decode(self):
        for word,op in [(0x1e222820,'FP_BINARY'),(0x1e622820,'FP_BINARY'),(0x1e223820,'FP_BINARY'),
                        (0x1e620820,'FP_BINARY'),(0x1e621820,'FP_BINARY'),(0x1e61c020,'FP_UNARY'),
                        (0x1e20c020,'FP_UNARY'),(0x1e614020,'FP_UNARY'),(0x1e622020,'FP_COMPARE'),
                        (0x1e222030,'FP_COMPARE'),(0x1e602028,'FP_COMPARE'),(0x1e620c20,'FP_SELECT')]:
            with self.subTest(word=hex(word)):self.assertEqual(decode(word,0).op,op)
    def test_native_scalar(self):
        # FADD, FDIV, FCMP as separately addressable compiled entries.
        code,_=generate(image([0x1e622820,0x1e621820,0x1e622020,0xd65f03c0]))
        for cc in (x for x in ('gcc','clang') if shutil.which(x)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                def step(off,a,b,fpcr=0):
                    c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                    c.vreg[1][0]=a;c.vreg[2][0]=b;c.vreg[0][1]=123;c.fpcr=fpcr
                    lib.recomp_image_run_slice(C.byref(c));return c
                c=step(0,bits(1.5),bits(2.25))
                self.assertEqual((c.vreg[0][0],c.vreg[0][1],c.fpsr,c.halted),(bits(3.75),0,0,0))
                c=step(4,bits(1.0),bits(0.0))
                self.assertEqual((c.vreg[0][0],c.fpsr,c.halted),(bits(float('inf')),2,0))
                c=step(4,bits(0.0),bits(0.0))
                self.assertEqual((c.vreg[0][0],c.fpsr),(0x7ff8000000000000,1))
                c=step(0,0x7ff0000000000042,bits(1.0))
                self.assertEqual((c.vreg[0][0],c.fpsr),(0x7ff8000000000042,1))
                c=step(8,bits(-1.0),bits(0.0))
                self.assertEqual((c.n,c.z,c.c,c.v),(1,0,0,0))
                c=step(8,bits(-0.0),bits(0.0))
                self.assertEqual((c.n,c.z,c.c,c.v),(0,1,1,0))
                for a,b,fpcr in [(1,bits(1.0),0),(bits(1.0),bits(1.0),1<<22)]:
                    c=step(0,a,b,fpcr)
                    self.assertEqual((c.pc,c.halted,c.vreg[0][1]),(0x10000,2,123))
if __name__=='__main__':unittest.main()
