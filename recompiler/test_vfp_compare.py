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


SAMPLES=(0,0x80000000,1,0x80000001,0x007fffff,0x807fffff,0x00800000,0x80800000,
         0x3f800000,0xbf800000,0x40000000,0xc0000000,0x7f7fffff,0xff7fffff,
         0x7f800000,0xff800000,0x7fc12345,0xffc00000,0x7f800001,0xffbfffff)


def ref(a,b,op):
    def classification(x):
        m=x&0x7fffffff
        if m<=0x7f800000:return 0
        return 1 if x&0x400000 else 2
    kinds=(classification(a),classification(b))
    if any(kinds):return 0,2 in kinds or op!=0
    x,y=struct.unpack('<2f',struct.pack('<2I',a,b))
    return 0xffffffff if (x==y,x>y,x>=y,x<y)[op] else 0,False


class VectorCompareTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_generated_vector_comparisons_and_guest_status(self):
        words=[]; cases=[]
        for enc,total,kind,zero in ((0x4ea0d800,16,0,True),(0x6ea0c800,16,2,True),
                                     (0x4ea0e800,16,3,True),(0x2ea0e400,8,1,False),
                                     (0x6ea0e400,16,1,False),(0x6e20e400,16,2,False)):
            for rd,rn,rm0 in ((0,1,2),(1,1,2),(2,1,2),(0,1,1),(31,31,31)):
                rm=0 if zero else rm0
                w=enc|(rn<<5)|rd|(rm<<16)
                d=decode(w,0)
                self.assertEqual((d.op,d.flow,d.operands),('VFP_COMPARE','next',
                                 dict(rd=rd,rn=rn,rm=rm,bytes=total,cmp=kind,zero=zero)))
                cases.append((4*len(words),total,kind,zero,rd,rn,rm))
                words.extend((w,0xd65f03c0))
        for w in (0x2ee0e400,0x0ea0d800,0x4ee0d800,0x6eb0c800,0x6ea0d400,0x7ea0e400):
            self.assertNotEqual(decode(w,0).op,'VFP_COMPARE',hex(w))
        code,g=generate(image(words),roots=[c[0] for c in cases])
        self.assertEqual(g['unsupported'],0)
        code+="""
unsigned run_with_host_mode(GuestContext *c,unsigned mode) {
    const unsigned saved=_mm_getcsr();
    _mm_setcsr(mode);
    recomp_image_run_slice(c);
    const unsigned result=_mm_getcsr();
    _mm_setcsr(saved);
    return result;
}
"""
        rng=random.Random(0x56434d50)
        samples=[((a,b,0x7f800001,0xffc00000),(b,a,0,0)) for a in SAMPLES for b in SAMPLES]
        samples.extend((tuple(rng.getrandbits(32) for _ in range(4)),
                        tuple(rng.getrandbits(32) for _ in range(4))) for _ in range(32))
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as d:
                p=Path(d);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64',
                                '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000)
                lib.run_with_host_mode.argtypes=[C.POINTER(Context),C.c_uint]
                lib.run_with_host_mode.restype=C.c_uint

                def run(off,total,op,zero,rd,rn,rm,a,b,fpcr=0,host=0x9fc4):
                    pc=0x10000+off
                    c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.z=1;c.v=1;c.fpcr=fpcr;c.fpsr=0x08000010
                    c.vreg[rd][:]=(0x8877665544332211,0x1122334455667788)
                    if not zero:c.vreg[rm][:]=struct.unpack('<2Q',struct.pack('<4I',*b))
                    c.vreg[rn][:]=struct.unpack('<2Q',struct.pack('<4I',*a))
                    if rn==rm:b=a
                    before=[tuple(v) for v in c.vreg]
                    lanes=total//4
                    def flush(x):
                        return x&0x80000000 if fpcr&(1<<24) and 0<(x&0x7fffffff)<0x00800000 else x
                    inputs=[(a[i],0 if zero else b[i]) for i in range(lanes)]
                    passed=[ref(flush(x),flush(y),op) for x,y in inputs]
                    expected_fpsr=c.fpsr
                    rejected=bool(fpcr&~0x07c00000)
                    if not rejected:
                        if any(flush(x)!=x or flush(y)!=y for x,y in inputs):expected_fpsr|=0x80
                        output=[v for v,_ in passed]+[0]*(4-lanes)
                        before[rd]=struct.unpack('<2Q',struct.pack('<4I',*output))
                        expected_fpsr|=any(inv for _,inv in passed)
                    self.assertEqual(lib.run_with_host_mode(C.byref(c),host),host)
                    self.assertEqual([tuple(v) for v in c.vreg],before)
                    self.assertEqual((c.pc,c.halted,c.fpsr,c.n,c.z,c.c,c.v,c.fpcr),
                                     (pc if rejected else pc+4,2 if rejected else 0,expected_fpsr,1,1,0,1,fpcr))

                for case in cases:
                    for i,(a,b) in enumerate(samples):
                        run(*case,a,b,host=(0x1f80 if i%2 else 0x9fc4))
                    for mode in (1<<22,2<<22,3<<22,1<<25,1<<26,1<<24,(1<<24)|(1<<25)):
                        for a,b in samples[::31]:run(*case,a,b,fpcr=mode)
                    run(*case,(0,0,1,0x80000001),(0,0,0,0),fpcr=1<<24)
                    run(*case,(1,0x80000001,0,0),(0,0,0,0),fpcr=1<<24)
                    run(*case,*samples[-1],fpcr=1<<8)
