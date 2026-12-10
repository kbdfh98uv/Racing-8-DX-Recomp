# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import random
import shutil
import tempfile
import unittest
from emit_c import generate
from test_emit_c import Context,image
from test_native_performance import compile_source

class FpRegisterTests(unittest.TestCase):
    def test_a57_implemented_fields(self):
        words=[0xd51b4400,0xd53b4401,0xd51b4422,0xd53b4423,0xd65f03c0]
        rng=random.Random(0x413537)
        for guest_cpu in ('cortex-a57',None):
            code,_=generate(image(words),guest_cpu=guest_cpu)
            for cc in ('gcc','clang'):
                if not shutil.which(cc):continue
                with self.subTest(cpu=guest_cpu,cc=cc),tempfile.TemporaryDirectory() as tmp:
                    lib=compile_source(Path(tmp),cc,code,'fpregs.so');lib.recomp_image_set_base(0x10000)
                    fpcr_mask=0x07c00000 if guest_cpu else (1<<64)-1
                    fpsr_mask=0xf800009f if guest_cpu else (1<<64)-1
                    for i in range(260):
                        a,b=(0,0) if i==0 else ((1<<64)-1,(1<<64)-1) if i==1 else (rng.getrandbits(64),rng.getrandbits(64))
                        c=Context();c.pc=0x10000;c.chain_budget=4;c.pending_svc=(1<<64)-1
                        c.x[0]=a;c.x[2]=b;c.n=1;c.c=1
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.fpcr,c.fpsr,c.x[1],c.x[3]),(0,0x10010,a&fpcr_mask,b&fpsr_mask,a&fpcr_mask,b&fpsr_mask))
                        self.assertEqual((c.x[0],c.x[2],c.n,c.z,c.c,c.v),(a,b,1,0,1,0))
                    c=Context();c.pc=0x10004;c.chain_budget=1;c.pending_svc=(1<<64)-1;c.fpcr=(1<<64)-1
                    lib.recomp_image_run_slice(C.byref(c));self.assertEqual(c.x[1],fpcr_mask)
                    c.pc=0x1000c;c.chain_budget=1;c.fpsr=(1<<64)-1
                    lib.recomp_image_run_slice(C.byref(c));self.assertEqual(c.x[3],fpsr_mask)
if __name__=='__main__':unittest.main()
