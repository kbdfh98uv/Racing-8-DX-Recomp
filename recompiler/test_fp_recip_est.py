# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from fractions import Fraction
from functools import lru_cache
import math
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image


SIGN=0x80000000
INF=0x7f800000
QUIET=0x00400000


@lru_cache(maxsize=None)
def root_bucket(divisor):
    # Direct monotone reference, independent of the native precomputed table.
    k=512
    while divisor*(k+1)**2<2**28:
        k+=1
    return (k+1)//2


def reference(x,sqrt,fpcr=0):
    sign,mag=x&SIGN,x&~SIGN
    if mag>INF:return (INF|QUIET if fpcr&(1<<25) else x|QUIET),0 if x&QUIET else 1
    if fpcr&(1<<24) and 0<mag<0x800000:return sign|INF,0x82
    if not mag:return sign|INF,2
    if sqrt and sign:return INF|QUIET,1
    if mag==INF:return sign,0
    value=struct.unpack('<f',struct.pack('<I',mag))[0]
    if not sqrt and value<2.0**-128:
        rm=(fpcr>>22)&3;to_inf=rm==0 or (rm==1 and not sign) or (rm==2 and sign)
        return sign|(INF if to_inf else INF-1),0x14
    if not sqrt and fpcr&(1<<24) and value>=2.0**126:return sign,8
    frac,fe=math.frexp(value)
    e=fe+126
    if sqrt:
        if e%2:
            scaled=math.floor(256*frac)
            divisor=2*scaled+1
        else:
            scaled=math.floor(512*frac)
            divisor=2*((scaled//2)*2+1)
        result=math.ldexp(root_bucket(divisor),(380-e)//2-135)
    else:
        scaled=math.floor(512*frac)
        estimate=round(Fraction(2**18,2*scaled+1))
        result=math.ldexp(estimate,118-e)
    return sign|struct.unpack('<I',struct.pack('<f',result))[0],0


class FpRecipEstimateTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_estimate_buckets_and_guest_flags_in_generated_code(self):
        cases=[];words=[]
        for sqrt,base in ((False,0x4ea1d800),(True,0x6ea1d800)):
            for rd,rn in ((0,1),(1,1),(31,31)):
                w=base|(rn<<5)|rd;ins=decode(w,0)
                self.assertEqual((ins.op,ins.operands,ins.flow),
                                 ('VFP_RECIP_EST',dict(rd=rd,rn=rn,sqrt=sqrt),'next'))
                cases.append((len(words)*4,sqrt,rd,rn))
                words.extend((w,0xd65f03c0))
        for word in (0x0ea1d800,0x2ea1d800,0x4ee1d800,0x6ee1d800,0x4ea0d800,0x4ea1dc00):
            self.assertNotEqual(decode(word,0).op,'VFP_RECIP_EST',hex(word))
        code,g=generate(image(words),roots=[x[0] for x in cases])
        self.assertEqual(g['unsupported'],0)
        # Both exponent parities, all 256 fraction buckets and their upper edges.
        samples=[(exp<<23)|(bucket<<15)|tail for exp in (1,2,126,127,252,253,254)
                 for bucket in range(256) for tail in (0,0x7fff)]
        samples += [0,1,0x1fffff,0x200000,0x200001,0x3fffff,0x400000,0x7fffff,
                    INF,0x7f800001,0x7fbfffff,0x7fc00000,0x7fffffff]
        samples += [(1<<i)|tail for i in range(23) for tail in (0,(1<<i)-1)]
        samples += [x|SIGN for x in samples[-59:]]
        rng=random.Random(0x52455354)
        samples.extend(rng.getrandbits(32) for _ in range(512))
        while len(samples)%4:samples.append(0)

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64',
                                '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_set_base(0x10000)

                def run(offset,sqrt,rd,rn,lanes,fpcr=0):
                    c=Context();pc=0x10000+offset
                    c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.c=1;c.fpsr=0x08000000;c.fpcr=fpcr
                    c.vreg[rd][:]=(0x1234567890abcdef,0xfedcba0987654321)
                    c.vreg[rn][:]=struct.unpack('<2Q',struct.pack('<4I',*lanes))
                    before=[tuple(x) for x in c.vreg];flags=c.fpsr
                    if not fpcr&0x100:
                        result=[]
                        for word in lanes:
                            v,new=reference(word,sqrt,fpcr);result.append(v);flags|=new
                        before[rd]=struct.unpack('<2Q',struct.pack('<4I',*result))
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual([tuple(x) for x in c.vreg],before,(sqrt,rd,rn,lanes))
                    self.assertEqual((c.pc,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                     (pc if fpcr&0x100 else pc+4,2 if fpcr&0x100 else 0,1,0,1,0,flags,fpcr))

                for case in cases:
                    for i in range(0,len(samples),4):
                        run(*case,samples[i:i+4])
                    for mode in range(16):
                        for i in range(0,len(samples),64):
                            run(*case,samples[i:i+4],fpcr=mode<<22)
                        for lanes in ([0,1,SIGN|1,0x7f800001],[0x7e800000,0xfe800000,0x1fffff,0x801fffff]):
                            run(*case,lanes,fpcr=mode<<22)
                    run(*case,[0,1,0x7f800001,SIGN|INF],fpcr=0x100)
