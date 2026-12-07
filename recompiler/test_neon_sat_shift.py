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

class NeonSatShiftTests(unittest.TestCase):
    def test_native_saturating_arithmetic_and_variable_shift(self):
        enc={'SQADD':0x0e200c00,'UQADD':0x2e200c00,'SQSUB':0x0e202c00,
             'UQSUB':0x2e202c00,'SSHL':0x0e204400,'USHL':0x2e204400}
        words=[];forms=[]
        for kind,base in enc.items():
            for q in (0,1):
                for sz in range(4):
                    lane=1<<sz;total=8<<q
                    for rd in (0,1,2):
                        word=base|(q<<30)|(sz<<22)|(2<<16)|(1<<5)|rd
                        d=decode(word,0)
                        if lane==8 and not q:
                            self.assertEqual(d.op,'UNSUPPORTED');continue
                        self.assertEqual(d.op,'VSAT' if 'Q' in kind else 'VSHIFT')
                        self.assertEqual(d.operands,dict(rd=rd,rn=1,rm=2,bytes=total,lane=lane,kind=kind))
                        forms.append((len(words)*4,kind,total,lane,rd));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x514e454f)
        def reference(kind,a,b,bits):
            mask=(1<<bits)-1;sign=1<<(bits-1)
            signed=lambda x:(x^sign)-sign
            if kind.endswith('SHL'):
                n=(b&127)-(b&128)
                v=a<<n if n>=0 else (signed(a) if kind=='SSHL' else a)>>(-n)
                return v&mask,False
            s=kind.startswith('S')
            x,y=(signed(a),signed(b)) if s else (a,b)
            v=x+y if kind.endswith('ADD') else x-y
            lo,hi=(-sign,sign-1) if s else (0,mask)
            return min(hi,max(lo,v))&mask,not lo<=v<=hi
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,kind,total,lane,rd in forms:
                    bits=lane*8;sign=1<<(bits-1);mask=(1<<bits)-1
                    edge=(0,1,sign-1,sign,sign+1,mask)
                    shifts=(0,1,bits-1,bits,bits+1,127,128,255,256-bits,255-bits,0xff01)
                    rhs=shifts if kind.endswith('SHL') else edge
                    cases=[(a.to_bytes(lane,'little')*(16//lane),
                            (b&mask).to_bytes(lane,'little')*(16//lane)) for a in edge for b in rhs]
                    cases.extend((rng.getrandbits(128).to_bytes(16,'little'),
                                  rng.getrandbits(128).to_bytes(16,'little')) for _ in range(24))
                    for index,(a,b) in enumerate(cases):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        for reg,raw in ((1,a),(2,b)):
                            c.vreg[reg][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        c.vreg[0][:]=(0x1234,0x5678)
                        c.n=1;c.v=1;c.fpcr=1<<22;c.fpsr=0x12|((index&1)<<27)
                        flags=c.fpsr
                        out=[]
                        for i in range(0,total,lane):
                            v,q=reference(kind,int.from_bytes(a[i:i+lane],'little'),
                                          int.from_bytes(b[i:i+lane],'little'),bits)
                            out.append(v.to_bytes(lane,'little'))
                            if q:flags|=1<<27
                        expected=b''.join(out).ljust(16,b'\0')
                        lib.recomp_image_run_slice(C.byref(c))
                        actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                        self.assertEqual((actual,c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                         (expected,0x10000+off+4,0,0,1,0,0,1,flags,1<<22))
                        if rd!=1:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[1]),a)
                        if rd!=2:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[2]),b)

if __name__=='__main__':unittest.main()
