# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from fractions import Fraction
from itertools import product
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
OVERFLOW_NEAREST=(1<<128)-(1<<103)


def fp_value(word):
    return Fraction(struct.unpack('<f',struct.pack('<I',word))[0])


def reference(a,b,sqrt,fpcr=0):
    flags=0
    if fpcr&(1<<24):
        if 0<(a&~SIGN)<0x800000:a&=SIGN;flags|=128
        if 0<(b&~SIGN)<0x800000:b&=SIGN;flags|=128
    amag,bmag=a&~SIGN,b&~SIGN
    nans=[x for x in (a^SIGN,b) if x&~SIGN>INF]
    signaling=[x for x in nans if not x&QUIET]
    if signaling:return (INF|QUIET if fpcr&(1<<25) else signaling[0]|QUIET),flags|1
    if nans:return (INF|QUIET if fpcr&(1<<25) else nans[0]),flags
    if not amag or not bmag:return (0x3fc00000 if sqrt else 0x40000000),flags
    if INF in (amag,bmag):return INF|((a^b^SIGN)&SIGN),flags
    exact=(3-fp_value(a)*fp_value(b))/2 if sqrt else 2-fp_value(a)*fp_value(b)
    if fpcr:
        from test_fp_arith_modes import round_value
        rm=(fpcr>>22)&3
        result,extra=round_value(exact,32,rm,False,SIGN if rm==2 else 0)
        return result,flags|extra
    if not exact:return 0,0
    sign=SIGN if exact<0 else 0
    mag=abs(exact)
    if mag>=OVERFLOW_NEAREST:return sign|INF,0x14
    try:
        center=struct.unpack('<I',struct.pack('<f',float(mag)))[0]
    except OverflowError:
        center=INF-1
    # Choose directly among the closest representable neighbors using the
    # exact rational result, rather than trusting a host double rounding.
    choices=range(max(0,center-1),min(INF-1,center+1)+1)
    nearest=min(choices,key=lambda x:(abs(fp_value(x)-mag),x&1))
    return sign|nearest,0x10 if fp_value(nearest)!=mag else 0


class FpRecipStepTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_native_fused_steps_against_exact_rational_oracle(self):
        cases=[];words=[]
        for sqrt,enc in ((False,0x4e20fc00),(True,0x4ea0fc00)):
            for rd,rn,rm in ((0,1,2),(1,1,2),(2,1,2),(31,31,31)):
                ins=decode(enc|rd|(rn<<5)|(rm<<16),0)
                self.assertEqual((ins.op,ins.operands,ins.flow),
                                 ('VFP_RECIP_STEP',dict(rd=rd,rn=rn,rm=rm,sqrt=sqrt),'next'))
                cases.append((len(words)*4,sqrt,rd,rn,rm))
                words.extend((0x4e20fc00|(int(sqrt)<<23)|rd|(rn<<5)|(rm<<16),0xd65f03c0))
        for word in (0x0e20fc00,0x0ea0fc00,0x4e60fc00,0x4ee0fc00,0x4ea1d800,0x6e20fc00):
            self.assertNotEqual(decode(word,0).op,'VFP_RECIP_STEP',hex(word))
        code,g=generate(image(words),roots=[x[0] for x in cases])
        self.assertEqual(g['unsupported'],0)
        edges=(0,SIGN,1,SIGN|1,0x7fffff,0x800000,0x3f7fffff,0x3f800000,0x3f800001,
               0x3fbfffff,0x3fc00000,0x3fc00001,0x3fffffff,0x40000000,0x40000001,
               0x40400000,0xc0400000,0x7f7fffff,0xff7fffff,INF,INF|SIGN,
               0x7fc01234,0xffc00000,0x7f800001,0xff812345)
        rng=random.Random(0x46555345)
        pairs=list(product(edges,repeat=2))
        for esum in (223,224,225,226,299,300,301,378,379,380,381,382,383,507,508):
            for ae in range(max(1,esum-254),min(254,esum-1)+1,8):
                be=esum-ae
                for am,bm in ((0,0),(0x400000,1),(1,0x400000),(0x7fffff,0x7fffff)):
                    x=(ae<<23)|am;y=(be<<23)|bm
                    pairs.extend(((x,y),(x^SIGN,y)))
        pairs.extend((rng.getrandbits(32),rng.getrandbits(32)) for _ in range(1000))
        while len(pairs)%4:pairs.append((0,0))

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

                def run(offset,sqrt,rd,rn,rm,lanes,fpcr=0):
                    c=Context();pc=0x10000+offset
                    c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.c=1;c.fpsr=0x08000000;c.fpcr=fpcr
                    a,b=zip(*lanes)
                    c.vreg[rd][:]=(0x1234567890abcdef,0xfedcba0987654321)
                    c.vreg[rm][:]=struct.unpack('<2Q',struct.pack('<4I',*b))
                    c.vreg[rn][:]=struct.unpack('<2Q',struct.pack('<4I',*a))
                    before=[tuple(x) for x in c.vreg];flags=c.fpsr
                    if not fpcr&0x100:
                        result=[]
                        for x,y in zip(a,a if rn==rm else b):
                            v,new=reference(x,y,sqrt,fpcr);result.append(v);flags|=new
                        before[rd]=struct.unpack('<2Q',struct.pack('<4I',*result))
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual([tuple(x) for x in c.vreg],before,(sqrt,rd,rn,rm,lanes))
                    self.assertEqual((c.pc,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                     (pc if fpcr&0x100 else pc+4,2 if fpcr&0x100 else 0,1,0,1,0,flags,fpcr))

                for case in cases:
                    for i in range(0,len(pairs),4):
                        run(*case,pairs[i:i+4])
                    for mode in range(1,16):
                        for i in range(0,len(pairs),64):
                            run(*case,pairs[i:i+4],fpcr=mode<<22)
                        run(*case,[(0x40000000,0x3f800000),(0x40400000,0x3f800000),(1,INF),(0x7f800001,1)],fpcr=mode<<22)
                    run(*case,[(1,1),(INF,0),(0x7f800001,0),(0,0)],fpcr=0x100)
