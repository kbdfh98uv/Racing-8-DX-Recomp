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


class NativeFixedPointTests(unittest.TestCase):
    def test_scalar_fixed_point_conversions(self):
        words=[];forms=[]
        for iw in (32,64):
            for fw in (32,64):
                for is_signed in (False,True):
                    for scale in range(64):
                        for rn,rd in ((1,0),(31,31)):
                            word=(0x1e180000|((not is_signed)<<16)|((iw==64)<<31)|
                                  ((fw==64)<<22)|(scale<<10)|(rn<<5)|rd)
                            d=decode(word,0);fbits=64-scale
                            if fbits>iw:
                                self.assertEqual(d.op,'UNSUPPORTED')
                                continue
                            self.assertEqual((d.op,d.operands),('FP_TO_FIXED',dict(
                                rd=rd,rn=rn,width=iw,fp_width=fw,signed=is_signed,fbits=fbits)))
                            if fbits in (1,2,8,23,24,31,32,33,52,53,63,64):
                                forms.append((4*len(words),iw,fw,is_signed,fbits,rn,rd))
                                words.extend((word,0xd65f03c0))
        for word in (0x1e98fc20,0x1ed8fc20,0x9ed9fc20,0x1e38fc20):
            self.assertNotEqual(decode(word,0).op,'FP_TO_FIXED')
        code,graph=generate(image(words),roots=[x[0] for x in forms])
        self.assertEqual(graph['unsupported'],0)
        rng=random.Random(0x46585654)
        def as_bits(x,fw):
            return int.from_bytes(struct.pack('<f' if fw==32 else '<d',x),'little')
        randoms={fw:[rng.getrandbits(fw) for _ in range(96)] for fw in (32,64)}
        def cases(iw,fw,fbits):
            frac,eb=(23,8) if fw==32 else (52,11)
            exp=((1<<eb)-1)<<frac;sign=1<<(fw-1)
            vals={0,1,(1<<frac)-1,1<<frac,exp-1,exp,exp|1,exp|(1<<(frac-1))}
            for power in (-fbits-1,-fbits,0,iw-1-fbits,iw-fbits):
                for coefficient in (0.75,1,1.25):
                    point=as_bits(coefficient*2.0**power,fw)
                    vals.update((point-1,point,point+1))
            return sorted({x|s for x in vals for s in (0,sign)}|set(randoms[fw]))
        def reference(raw,iw,fw,signed,fbits):
            sign=raw>>(fw-1)
            frac,eb=(23,8) if fw==32 else (52,11)
            maxexp=(1<<eb)-1
            exp=(raw>>frac)&maxexp;mant=raw&((1<<frac)-1)
            lo,hi=(-(1<<(iw-1)),(1<<(iw-1))-1) if signed else (0,(1<<iw)-1)
            mask=(1<<iw)-1
            if exp==maxexp:return (0 if mant else (lo if sign else hi)&mask),1
            x=struct.unpack('<f' if fw==32 else '<d',raw.to_bytes(fw//8,'little'))[0]
            scaled=Fraction.from_float(x)*2**fbits
            integer=int(scaled)
            if not lo<=integer<=hi:return min(hi,max(lo,integer))&mask,1
            return integer&mask,16 if scaled!=integer else 0

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,iw,fw,signed,fbits,rn,rd in forms:
                    upper=0x87abcdef<<32 if fw==32 else 0;prior=0xfacef00dffee8521;flags=0x08000002
                    for raw in cases(iw,fw,fbits):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.x[rd]=prior;c.vreg[rn][:]=(raw|upper,0xaabb);c.n=1;c.c=1;c.fpsr=flags
                        c.fpcr=(raw&15)<<22
                        value,extra=reference(raw,iw,fw,signed,fbits)
                        if c.fpcr&(1<<24) and 0<(raw&((1<<(fw-1))-1))<1<<(23 if fw==32 else 52):value,extra=0,128
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),
                                         (0,0x10004+off,prior if rd==31 else value,flags|extra),
                                         (iw,fw,signed,fbits,hex(raw)))
                        self.assertEqual((c.n,c.z,c.c,c.v,tuple(c.vreg[rn])),(1,0,1,0,(raw|upper,0xaabb)))
                    for mode in (1<<12,1<<8):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.x[rd]=prior;c.vreg[rn][:]=(1,0xaabb);c.fpsr=flags;c.fpcr=mode
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),(2,0x10000+off,prior,flags))


if __name__=='__main__':unittest.main()
