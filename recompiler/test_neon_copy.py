# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image

class NeonCopyTests(unittest.TestCase):
    def test_assembler_encodings(self):
        # Independently assembled with clang --target=aarch64-linux-gnu.
        for word,op,size,index in (
            (0x0e1f2c20,'VSMOV',1,15),(0x0e1e2c20,'VSMOV',2,7),
            (0x4e1f2c20,'VSMOV',1,15),(0x4e1e2c20,'VSMOV',2,7),
            (0x4e1c2c20,'VSMOV',4,3),(0x0e1f0420,'VDUP_LANE',1,15),
            (0x4e1f0420,'VDUP_LANE',1,15),(0x0e1e0420,'VDUP_LANE',2,7),
            (0x0e1c0420,'VDUP_LANE',4,3),(0x4e180420,'VDUP_LANE',8,1)):
            d=decode(word,0)
            self.assertEqual(d.op,op)
            self.assertEqual((d.operands['lane'],d.operands['index']),(size,index))

    def test_copy_native(self):
        words=[];forms=[]
        for op,base in (('VSMOV',0x0e002c00),('VDUP_LANE',0x0e000400)):
            for q in (0,1):
                for imm in range(32):
                    size=imm&-imm
                    index=imm//(2*size) if size else 0
                    valid=size in (1,2,4,8) and ((size<=2 or (q and size==4)) if op=='VSMOV' else (q or size<8))
                    for rd in (0,1,31):
                        word=base|(q<<30)|(imm<<16)|(1<<5)|rd
                        d=decode(word,0)
                        if not valid:
                            self.assertEqual(d.op,'UNSUPPORTED',hex(word));continue
                        expected=dict(rd=rd,rn=1,lane=size,index=index)
                        if op=='VSMOV':expected['width']=64 if q else 32
                        else:expected['bytes']=16 if q else 8
                        self.assertEqual((d.op,d.operands),(op,expected))
                        forms.append((len(words)*4,op,q,size,index,rd))
                        words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        rng=random.Random(0x534d4f56)
        cases=[bytes(16),bytes([255])*16,bytes([128])*16,bytes(range(16))]
        cases.extend(rng.getrandbits(128).to_bytes(16,'little') for _ in range(16))
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,op,q,size,index,rd in forms:
                    for raw in cases:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.vreg[1][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        c.x[31]=0x1122334455667788
                        if rd!=31:c.x[rd]=0xffffffffffffffff
                        c.n=1;c.c=1;c.fpsr=0x08000012;c.fpcr=1<<22
                        lane=raw[index*size:(index+1)*size]
                        lib.recomp_image_run_slice(C.byref(c))
                        if op=='VSMOV':
                            expected=int.from_bytes(lane,'little',signed=True)&((1<<(64 if q else 32))-1)
                            if rd!=31:self.assertEqual(c.x[rd],expected)
                            self.assertEqual(c.x[31],0x1122334455667788)
                        else:
                            expected=(lane*((16 if q else 8)//size)).ljust(16,b'\0')
                            actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                            self.assertEqual(actual,expected)
                        if op=='VSMOV' or rd!=1:
                            self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[1]),raw)
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                         (0x10000+off+4,0,0,1,0,1,0,0x08000012,1<<22))

if __name__=='__main__':unittest.main()
