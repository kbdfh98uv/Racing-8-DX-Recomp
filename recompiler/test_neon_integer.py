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

class NeonIntegerTests(unittest.TestCase):
    def test_minmax_unary_native(self):
        binary={'SMAX':0x0e206400,'SMIN':0x0e206c00,'UMAX':0x2e206400,'UMIN':0x2e206c00}
        unary={'ABS':0x0e20b800,'NEG':0x2e20b800,'CNT':0x0e205800,
               'NOT':0x2e205800,'CLZ':0x2e204800,'CLS':0x0e204800}
        words=[];forms=[]
        for kind,base in (binary|unary).items():
            for q in (0,1):
                for sz in range(4):
                    total=8<<q;lane=1<<sz
                    valid=(lane<=4 if kind in binary or kind in ('CLZ','CLS') else
                           lane==1 if kind in ('CNT','NOT') else lane<8 or q)
                    for rd in ((0,1,2) if kind in binary else (0,1)):
                        word=base|(q<<30)|(sz<<22)|(1<<5)|rd
                        if kind in binary:word|=2<<16
                        d=decode(word,0)
                        if not valid:
                            self.assertEqual(d.op,'UNSUPPORTED',hex(word));continue
                        expected=dict(rd=rd,rn=1,bytes=total,lane=lane,kind=kind)
                        if kind in binary:expected['rm']=2
                        self.assertEqual((d.op,d.operands),('VMINMAX' if kind in binary else 'VUNARY',expected))
                        forms.append((len(words)*4,kind,total,lane,rd))
                        words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        rng=random.Random(0x4e454f4e)
        def reference(kind,a,b,bits):
            mask=(1<<bits)-1;sign=1<<(bits-1)
            signed=lambda x:(x^sign)-sign
            if kind=='SMAX':v=max(signed(a),signed(b))
            elif kind=='SMIN':v=min(signed(a),signed(b))
            elif kind=='UMAX':v=max(a,b)
            elif kind=='UMIN':v=min(a,b)
            elif kind=='ABS':v=abs(signed(a))
            elif kind=='NEG':v=-a
            elif kind=='CNT':v=a.bit_count()
            elif kind=='NOT':v=~a
            elif kind=='CLZ':v=bits-a.bit_length()
            else:v=bits-(a^mask if a&sign else a).bit_length()-1
            return v&mask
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
                    cases=[(a.to_bytes(lane,'little')*(16//lane),
                            b.to_bytes(lane,'little')*(16//lane)) for a in edge for b in edge]
                    cases.extend((rng.getrandbits(128).to_bytes(16,'little'),
                                  rng.getrandbits(128).to_bytes(16,'little')) for _ in range(32))
                    for a,b in cases:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.vreg[0][:]=(0x1234,0x5678)
                        for reg,raw in ((1,a),(2,b)):
                            c.vreg[reg][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        c.n=1;c.c=1;c.fpsr=0x08000012;c.fpcr=1<<22
                        expected=b''.join(reference(kind,int.from_bytes(a[i:i+lane],'little'),
                                                    int.from_bytes(b[i:i+lane],'little'),bits).to_bytes(lane,'little')
                                          for i in range(0,total,lane)).ljust(16,b'\0')
                        lib.recomp_image_run_slice(C.byref(c))
                        actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                        self.assertEqual((actual,c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                         (expected,0x10000+off+4,0,0,1,0,1,0,0x08000012,1<<22))
                        if rd!=1:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[1]),a)
                        if rd!=2:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[2]),b)

if __name__=='__main__':unittest.main()
