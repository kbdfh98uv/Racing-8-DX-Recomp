# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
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


class NativeMinMaxTests(unittest.TestCase):
    def test_scalar_float_minmax(self):
        words=[];forms=[]
        for minimum in (False,True):
            for number in (False,True):
                for width in (32,64):
                    for rn,rm,rd in ((1,2,0),(31,2,31),(1,31,31),(31,31,31)):
                        word=0x1e204800|(minimum<<12)|(number<<13)|((width==64)<<22)|(rm<<16)|(rn<<5)|rd
                        expected=dict(rn=rn,rm=rm,rd=rd,width=width,minimum=minimum,number=number)
                        d=decode(word,0)
                        self.assertEqual((d.op,d.operands),('FP_MINMAX',expected))
                        forms.append((4*len(words),width,minimum,number,rn,rm,rd))
                        words.extend((word,0xd65f03c0))
        for word in (0x1ee24820,0x1ea24820,0x1e228820,0x4e22f420):
            self.assertNotEqual(decode(word,0).op,'FP_MINMAX')
        code,graph=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(graph['unsupported'],0)
        rng=random.Random(0x4d494e4d)
        pairs={}
        for width,frac,exp in ((32,23,8),(64,52,11)):
            inf=((1<<exp)-1)<<frac;qnan=inf|(1<<(frac-1));sgn=1<<(width-1)
            values=(0,1,(1<<frac)-1,1<<frac,inf-1,inf,qnan,qnan+5,inf+1,qnan-1)
            vals=[v|s for v in values for s in (0,sgn)]
            pairs[width]=[(a,b) for a in vals for b in vals]
            pairs[width].extend((rng.getrandbits(width),rng.getrandbits(width)) for _ in range(256))

        def reference(a,b,width,minimum,number):
            fmt,frac,eb=('<f',23,8) if width==32 else ('<d',52,11)
            inf=((1<<eb)-1)<<frac
            quiet=1<<(frac-1);mask=(1<<(width-1))-1
            an,bn=(a&mask)>inf,(b&mask)>inf
            for raw,has_nan in ((a,an),(b,bn)):
                if has_nan and not raw&quiet:return raw|quiet,1
            if number and an!=bn:return (b if an else a),0
            if an or bn:return (a if an else b),0
            if not (a&mask or b&mask):return (a|b if minimum else a&b),0
            x,y=(struct.unpack(fmt,v.to_bytes(width//8,'little'))[0] for v in (a,b))
            return (a if (x<y if minimum else x>y) else b),0

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,width,minimum,number,rn,rm,rd in forms:
                    upper=0xfeedcafe<<32 if width==32 else 0;flags=0x08000012
                    for a,b in pairs[width]:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.vreg[rn][:]=(a|upper,0xabc)
                        if rm!=rn:c.vreg[rm][:]=(b|upper,0xdef)
                        else:b=a
                        src={r:tuple(c.vreg[r]) for r in (rn,rm) if r!=rd}
                        c.z=1;c.v=1;c.fpsr=flags
                        c.fpcr=((a^b)&31)<<22
                        sign=1<<(width-1);frac=23 if width==32 else 52;inf=((1<<(width-frac-1))-1)<<frac
                        aa,bb=a,b;input_flags=0
                        if c.fpcr&(1<<24):
                            if 0<(aa&~sign)<1<<frac:aa&=sign;input_flags|=128
                            if 0<(bb&~sign)<1<<frac:bb&=sign;input_flags|=128
                        expected,extra=reference(aa,bb,width,minimum,number)
                        if c.fpcr&(1<<25) and (expected&~sign)>inf:expected=inf|(1<<(frac-1))
                        extra|=input_flags
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                            (0,0x10004+off,(expected,0),flags|extra),(width,minimum,number,hex(a),hex(b)))
                        self.assertEqual({r:tuple(c.vreg[r]) for r in src},src)
                        self.assertEqual((c.n,c.z,c.c,c.v),(0,1,0,1))
                    for mode in (2,1<<8):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.fpcr=mode;c.fpsr=flags;c.vreg[rd][:]=(0xabc,0xdef)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                         (2,0x10000+off,(0xabc,0xdef),flags))


if __name__=='__main__':unittest.main()
