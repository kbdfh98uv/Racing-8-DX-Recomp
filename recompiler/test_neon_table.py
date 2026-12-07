# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,image
from test_native_performance import compile_source

class TableTests(unittest.TestCase):
    def test_table_register_wrap_and_alias(self):
        for word,n,total,count,extend in ((0x0e020020,1,8,1,False),
            (0x4e032020,1,16,2,False),(0x4e0363e0,31,16,4,False),
            (0x0e045020,1,8,3,True),(0x4e021020,1,16,1,True)):
            o=decode(word,0)
            self.assertEqual(o.op,'VTABLE')
            self.assertEqual((o.operands['rn'],o.operands['bytes'],o.operands['count'],o.operands['extend']),
                (n,total,count,extend))
        words=[];forms=[]
        for q in (0,1):
            for count in range(1,5):
                for extend in (0,1):
                    for rn in (1,30,31):
                        for rd in (0,rn,3):
                            rm=3
                            word=0x0e000000|(q<<30)|((count-1)<<13)|(extend<<12)|(rm<<16)|(rn<<5)|rd
                            self.assertEqual(decode(word,0).op,'VTABLE')
                            forms.append((len(words)*4,rd,rn,rm,8<<q,count,extend))
                            words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x54424c)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'table.so');lib.recomp_image_set_base(0x10000)
                for off,rd,rn,rm,total,count,extend in forms:
                    for k in range(20):
                        regs=[rng.randbytes(16) for _ in range(32)]
                        regs[rm]=bytes([0,15,16,31,32,47,48,63,64,127,128,255,1,17,33,49]) if k==0 else rng.randbytes(16)
                        table=b''.join(regs[(rn+j)&31] for j in range(count))
                        want=bytes(table[i] if i<len(table) else regs[rd][j] if extend else 0
                            for j,i in enumerate(regs[rm][:total])).ljust(16,b'\0')
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1;c.n=1;c.fpsr=0x08000010
                        for r,raw in enumerate(regs):c.vreg[r][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        regs[rd]=want
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.chain_budget,c.n,c.fpsr),(0,0x10004+off,0,1,0x08000010))
                        self.assertEqual([b''.join(int(x).to_bytes(8,'little') for x in v) for v in c.vreg],regs)

if __name__=='__main__':unittest.main()
