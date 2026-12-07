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

class NeonImmediateShiftTests(unittest.TestCase):
    def test_all_legal_immediates_and_native_edges(self):
        enc={'SHL':0x0f005400,'SSHR':0x0f000400,'USHR':0x2f000400,
             'SRSHR':0x0f002400,'URSHR':0x2f002400,'SSRA':0x0f001400,
             'USRA':0x2f001400,'SRSRA':0x0f003400,'URSRA':0x2f003400,
             'SLI':0x2f005400,'SRI':0x2f004400}
        forms=[];words=[]
        for kind,base in enc.items():
            left=kind in ('SHL','SLI')
            for q in (0,1):
                for imm in range(128):
                    word=base|(q<<30)|(imm<<16)|(1<<5)
                    d=decode(word,0)
                    if imm<8:
                        # immh=0 belongs to a different instruction class.
                        self.assertNotEqual(d.op,'VSHIFT_IMM');continue
                    bits=1<<(imm.bit_length()-1)
                    if bits==64 and not q:
                        self.assertNotEqual(d.op,'VSHIFT_IMM');continue
                    amount=imm-bits if left else bits*2-imm
                    self.assertEqual((d.op,d.operands),('VSHIFT_IMM',dict(rd=0,rn=1,
                        lane=bits//8,bytes=8<<q,kind=kind,amount=amount)))
                    # Exercise boundary and middle counts natively; all counts
                    # are decoded above without making enormous test libraries.
                    if amount not in ({0,1,bits//2,bits-1} if left else {1,bits//2,bits-1,bits}):continue
                    for rd in (0,1):
                        forms.append((len(words)*4,kind,bits//8,8<<q,amount,rd))
                        words.extend((word|rd,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x53484946)
        def ref(kind,a,d,n,bits):
            mask=(1<<bits)-1
            if kind=='SHL':v=a<<n
            elif kind=='SLI':v=(a<<n)|(d&((1<<n)-1))
            elif kind=='SRI':v=(a>>n)|(d&(mask^(mask>>n)))
            else:
                if kind.startswith('S') and a&(1<<(bits-1)):a-=1<<bits
                v=(a+((1<<(n-1)) if 'RSHR' in kind or 'RSRA' in kind else 0))>>n
                if kind.endswith('RA'):v+=d
            return v&mask
        for cc,scalar in ((cc,s) for cc in ('gcc','clang') for s in (False,True)):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                *(['-DKART_AOT_SCALAR_SHIFT'] if scalar else []),str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,kind,lane,total,n,rd in forms:
                    bits=lane*8;sign=1<<(bits-1);mask=(1<<bits)-1
                    cases=[(v.to_bytes(lane,'little')*(16//lane),bytes(range(16)))
                           for v in (0,1,sign-1,sign,sign+1,mask)]
                    cases.extend((rng.getrandbits(128).to_bytes(16,'little'),
                                  rng.getrandbits(128).to_bytes(16,'little')) for _ in range(12))
                    for a,d in cases:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        for reg,raw in ((0,d),(1,a)):
                            c.vreg[reg][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        old=a if rd==1 else d
                        c.n=1;c.c=1;c.fpsr=0x08000012;c.fpcr=1<<22
                        expected=b''.join(ref(kind,int.from_bytes(a[i:i+lane],'little'),
                            int.from_bytes(old[i:i+lane],'little'),n,bits).to_bytes(lane,'little')
                            for i in range(0,total,lane)).ljust(16,b'\0')
                        lib.recomp_image_run_slice(C.byref(c))
                        actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                        self.assertEqual((actual,c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                            (expected,0x10000+off+4,0,0,1,0,1,0,0x08000012,1<<22))
                        other=1-rd
                        self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[other]),
                                         a if other==1 else d)
if __name__=='__main__':unittest.main()
