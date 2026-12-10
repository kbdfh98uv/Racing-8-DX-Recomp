# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image


class NativeFloatNegCompareTests(unittest.TestCase):
    def test_scalar_negated_multiply_and_conditional_compare(self):
        words=[];forms=[];compares=[]
        for width in (32,64):
            mode=(width==64)<<22
            for rn,rm,rd in ((1,2,0),(31,2,31),(1,31,31)):
                word=0x1e208800|mode|(rm<<16)|(rn<<5)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.operands),('FP_BINARY',dict(rd=rd,rn=rn,rm=rm,width=width,kind='FNMUL')))
                forms.append((4*len(words),width,rn,rm,rd))
                words.extend((word,0xd65f03c0))
            for cond in range(16):
                for signal in (False,True):
                    rn=31 if cond&1 else 1;rm=2;nzcv=15-cond
                    word=0x1e200400|mode|(rm<<16)|(cond<<12)|(rn<<5)|(signal<<4)|nzcv
                    d=decode(word,0)
                    self.assertEqual((d.op,d.operands),('FP_CCMP',dict(
                        rn=rn,rm=rm,width=width,cond=cond,nzcv=nzcv,signal=signal)))
                    compares.append((4*len(words),width,rn,rm,cond,nzcv,signal))
                    words.extend((word,0xd65f03c0))
        for w in (0x1ee28820,0x1ea28820,0x1ee20420,0x1ea20420):
            self.assertNotIn(decode(w,0).op,{'FP_CCMP','FP_BINARY'})
        code,g=generate(image(words),roots=[f[0] for f in forms+compares])
        self.assertEqual(g['unsupported'],0)

        def bits(width):
            frac,eb=(23,8) if width==32 else (52,11)
            sign=1<<(width-1);inf=((1<<eb)-1)<<frac;quiet=1<<(frac-1)
            one=((1<<(eb-1))-1)<<frac;two=one+(1<<frac);tiny=1<<frac
            return sign,inf,quiet,one,two,tiny

        def condition(cond,nzcv):
            n,z,c,v=(bool(nzcv&(1<<i)) for i in (3,2,1,0))
            return (z,not z,c,not c,n,not n,v,not v,c and not z,
                    not c or z,n==v,n!=v,not z and n==v,z or n!=v,True,True)[cond]

        def put_flags(c,value):
            c.n,c.z,c.c,c.v=((value>>i)&1 for i in (3,2,1,0))

        def get_flags(c):
            return c.n<<3|c.z<<2|c.c<<1|c.v

        def context(off):
            c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
            c.fpsr=0x08000002
            return c

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,width,rn,rm,rd in forms:
                    sign,inf,quiet,one,two,tiny=bits(width)
                    upper=0xaa551122<<32 if width==32 else 0
                    cases=((one,two,0,two^sign,0),(one^sign,two,0,two,0),
                           (0,two,0,sign,0),(sign,two,0,0,0),
                           (inf,one,0,inf^sign,0),(inf,0,0,inf|quiet|sign,1),
                           (inf|quiet|7,one,0,inf|quiet|7|sign,0),
                           (one,inf|quiet|7|sign,0,inf|quiet|7,0),
                           (inf|quiet|7,inf|3|sign,0,inf|quiet|3,1),
                           (inf|3,inf|5,0,inf|quiet|3|sign,1),
                           (inf-1,two,0,inf|sign,20),(one+1,one+1,0,(one+2)|sign,16),
                           (tiny,one-tiny,0,(tiny>>1)|sign,0),(1,one,0,1|sign,0),(one,one,1<<22,one|sign,0),
                           (one,one,1<<8,None,0))
                    for a,b,fpcr,want,extra in cases:
                        c=context(off);c.fpcr=fpcr;put_flags(c,9)
                        c.vreg[rn][:]=(a|upper,0xaabb);c.vreg[rm][:]=(b|upper,0xccdd)
                        if rd not in (rn,rm):c.vreg[rd][:]=(0x7788,0xaabb)
                        before=tuple(c.vreg[rd]);src={r:tuple(c.vreg[r]) for r in (rn,rm) if r!=rd}
                        lib.recomp_image_run_slice(C.byref(c))
                        expected=(2,0x10000+off,before,0x08000002) if want is None else (
                            0,0x10004+off,(want,0),0x08000002|extra)
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),expected,(width,hex(a),hex(b)))
                        self.assertEqual(get_flags(c),9)
                        self.assertEqual({r:tuple(c.vreg[r]) for r in src},src)

                for off,width,rn,rm,cond,nzcv,signal in compares:
                    sign,inf,quiet,one,two,_=bits(width)
                    cases=((one,two,0,8,0),(two,one,0,2,0),(sign,0,0,6,0),
                           (inf|quiet|1,one,0,3,int(signal)),(one,inf|5,0,3,1),
                           (1,one,0,8,0),(inf|5,one,1<<25,3,1),
                           (1,0,0,2,0),(sign|1,0,0,8,0),
                           (1,0,1<<24,6,0x80),(sign|1,1,1<<24,6,0x80),
                           (1,inf|quiet,1<<24,3,0x80|int(signal)),
                           (one,two,3<<22,8,0),(one,two,1<<8,None,0))
                    for initial in range(16):
                        for a,b,fpcr,want,extra in cases:
                            c=context(off);put_flags(c,initial);c.fpcr=fpcr
                            c.vreg[rn][:]=(a,0xaabb);c.vreg[rm][:]=(b,0xccdd)
                            lib.recomp_image_run_slice(C.byref(c))
                            if not condition(cond,initial):expected=(0,0x10004+off,nzcv,0x08000002)
                            elif want is None:expected=(2,0x10000+off,initial,0x08000002)
                            else:expected=(0,0x10004+off,want,0x08000002|extra)
                            self.assertEqual((c.halted,c.pc,get_flags(c),c.fpsr),expected,(width,cond,initial))
                            self.assertEqual((tuple(c.vreg[rn]),tuple(c.vreg[rm])),((a,0xaabb),(b,0xccdd)))


if __name__=='__main__':unittest.main()
