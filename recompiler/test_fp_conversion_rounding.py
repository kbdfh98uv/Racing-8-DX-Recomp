# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from fractions import Fraction
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image

class FpConversionRoundingTests(unittest.TestCase):
    def test_all_scalar_rounding_modes(self):
        bases=(0x1e200000,0x1e240000,0x1e280000,0x1e300000,0x1e380000)
        words=[];forms=[]
        for mode,base in enumerate(bases):
            for iw in (32,64):
                for fw in (32,64):
                    for signed in (False,True):
                        for rd in (0,31):
                            word=base|((not signed)<<16)|((iw==64)<<31)|((fw==64)<<22)|(1<<5)|rd
                            d=decode(word,0)
                            expected=dict(rd=rd,rn=1,width=iw,fp_width=fw,signed=signed)
                            if mode!=4:expected['rounding']=mode
                            self.assertEqual((d.op,d.operands),('FP_TO_INT' if mode==4 else 'FP_TO_INT_ROUND',expected))
                            forms.append((len(words)*4,mode,iw,fw,signed,rd));words.extend((word,0xd65f03c0))
        for base in bases:
            self.assertEqual(decode(base|0xc00000|0x20,0).op,'UNSUPPORTED')
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x46505654)
        def ref(raw,iw,fw,signed,mode):
            frac,eb,bias=(23,8,127) if fw==32 else (52,11,1023)
            neg=bool(raw>>(fw-1));m=raw&((1<<frac)-1);e=(raw>>frac)&((1<<eb)-1)
            lo,hi=(-(1<<(iw-1)),(1<<(iw-1))-1) if signed else (0,(1<<iw)-1)
            mask=(1<<iw)-1
            if e==(1<<eb)-1:return (0 if m else (lo if neg else hi)&mask),1
            if not e and m:return None
            mag=Fraction((1<<frac)|m)*Fraction(2)**(e-bias-frac) if e else Fraction(0)
            v=-mag if neg else mag
            floor=v.numerator//v.denominator
            ceil=-((-v.numerator)//v.denominator)
            if mode==0:r=round(v)
            elif mode==1:r=int(mag+Fraction(1,2))*(-1 if neg else 1)
            elif mode==2:r=ceil
            elif mode==3:r=floor
            else:r=int(v)
            if not lo<=r<=hi:return min(hi,max(lo,r))&mask,1
            return r&mask,16 if v!=r else 0
        values={}
        for fw in (32,64):
            frac,eb,bias=(23,8,127) if fw==32 else (52,11,1023)
            mask=(1<<fw)-1;sign=1<<(fw-1);inf=((1<<eb)-1)<<frac
            fmt='<f' if fw==32 else '<d'
            raw=lambda v:int.from_bytes(struct.pack(fmt,v),'little')
            cases={0,sign,1,sign|1,inf,inf|1,inf|(1<<(frac-1)),inf|sign}
            for v in (.125,.25,.5,.75,1.5,2.5,3.5,2**31,2**32,2**63,2**64):
                for n in (-1,0,1):
                    x=(raw(v)+n)&mask;cases.update((x,x|sign))
            cases.update(rng.getrandbits(fw) for _ in range(256))
            values[fw]=sorted(cases)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,mode,iw,fw,signed,rd in forms:
                    for raw in values[fw]:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.x[rd]=0x123456789abcdef0;c.vreg[1][:]=(raw,0xaabb)
                        c.n=1;c.c=1;c.fpsr=0x08000002
                        expected=ref(raw,iw,fw,signed,mode)
                        lib.recomp_image_run_slice(C.byref(c))
                        if expected is None:
                            self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),(2,0x10000+off,0x123456789abcdef0,0x08000002))
                        else:
                            value,flags=expected
                            self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),
                                (0,0x10004+off,0x123456789abcdef0 if rd==31 else value,0x08000002|flags))
                        self.assertEqual((c.n,c.z,c.c,c.v,tuple(c.vreg[1])),(1,0,1,0,(raw,0xaabb)))
                    c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.fpcr=1<<22;c.x[rd]=123;c.fpsr=2
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),(2,0x10000+off,123,2))
if __name__=='__main__':unittest.main()
