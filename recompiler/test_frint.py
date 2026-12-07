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

class FrintTests(unittest.TestCase):
    def test_native_scalar_round(self):
        # Assembled with clang --target=aarch64-linux-gnu.
        enc=(0x1e244000,0x1e264000,0x1e24c000,0x1e254000,0x1e25c000,0x1e27c000,0x1e274000)
        forms=[];words=[]
        for mode,base in enumerate(enc):
            for fw in (32,64):
                for rd in (0,1):
                    word=base|((fw==64)<<22)|(1<<5)|rd
                    self.assertEqual(decode(word,0).op,'FP_ROUND')
                    self.assertEqual(decode(word,0).operands,dict(rd=rd,rn=1,width=fw,rounding=mode))
                    forms.append((len(words)*4,mode,fw,rd));words.extend((word,0xd65f03c0))
            self.assertNotEqual(decode(base|0xc00000,0).op,'FP_ROUND')
        code,_=generate(image(words),roots=[x[0] for x in forms])
        rng=random.Random(0x4652494e54)
        def pack(x,fw):return int.from_bytes(struct.pack('<f' if fw==32 else '<d',x),'little')
        def ref(raw,fw,mode,rm):
            frac,eb,bias=(23,8,127) if fw==32 else (52,11,1023)
            sign=1<<(fw-1);negative=bool(raw&sign);m=raw&((1<<frac)-1);ef=(raw>>frac)&((1<<eb)-1)
            quiet=1<<(frac-1)
            if not ef and m:return None
            if ef==(1<<eb)-1:
                return (raw|quiet if m else raw,1 if m and not m&quiet else 0)
            if not ef:return raw,0
            v=Fraction((1<<frac)|m)*Fraction(2)**(ef-bias-frac)
            if negative:v=-v
            exact=mode==6
            if mode>=5:mode=(0,2,3,4)[rm]
            if mode==0:r=round(v)
            elif mode==1:r=int(abs(v)+Fraction(1,2))*(-1 if negative else 1)
            elif mode==2:r=-((-v.numerator)//v.denominator)
            elif mode==3:r=v.numerator//v.denominator
            else:r=int(v)
            # Round-to-integral output is exactly representable in the input format.
            value=pack(float(r),fw) if r else (sign if negative else 0)
            return value,16 if exact and r!=v else 0
        values={}
        for fw in (32,64):
            frac,eb=(23,8) if fw==32 else (52,11)
            sign=1<<(fw-1);inf=((1<<eb)-1)<<frac
            cases={0,sign,1,sign|1,inf,inf|sign,inf|1,inf|sign|1,inf|(1<<(frac-1))|42}
            for x in (.125,.25,.5,.75,1.,1.5,2.5,3.5,4.5,2**frac,2**(frac-1)):
                for delta in (-1,0,1):
                    raw=pack(x,fw)+delta;cases.update((raw,raw|sign))
            cases.update(rng.getrandbits(fw) for _ in range(128))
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
                for off,mode,fw,rd in forms:
                    for rm in range(4):
                        for raw in values[fw]:
                            c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                            c.fpcr=rm<<22;c.fpsr=0x08000002;c.n=1;c.c=1
                            c.vreg[0][:]=(0x1234,0x5678);c.vreg[1][:]=(raw,0xaabb)
                            before=tuple(c.vreg[rd]);want=ref(raw,fw,mode,rm)
                            lib.recomp_image_run_slice(C.byref(c))
                            if want is None:
                                self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                                 (2,0x10000+off,before,0x08000002))
                            else:
                                v,flags=want
                                self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                                 (0,0x10004+off,(v,0),0x08000002|flags))
                            self.assertEqual((c.n,c.z,c.c,c.v,c.fpcr),(1,0,1,0,rm<<22))
                            if rd==0:self.assertEqual(tuple(c.vreg[1]),(raw,0xaabb))
                    c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.fpcr=1<<24;c.fpsr=2;c.vreg[rd][:]=(123,456)
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),(2,0x10000+off,(123,456),2))
if __name__=='__main__':unittest.main()
