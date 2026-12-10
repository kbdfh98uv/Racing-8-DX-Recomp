# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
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


class NativeFpPairsSignTests(unittest.TestCase):
    def test_pair_add_and_vector_sign(self):
        words=[];pairs=[];signs=[]
        for base,width,total,scalar in ((0x2e20d400,32,8,False),(0x6e20d400,32,16,False),
                                       (0x6e60d400,64,16,False),(0x7e30d800,32,4,True),
                                       (0x7e70d800,64,8,True)):
            for rn,rm,rd in ((1,2,0),(31,2,31),(1,31,31)):
                rm=0 if scalar else rm
                word=base|((rm<<16) if not scalar else 0)|(rn<<5)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.operands),('VFP_PAIR_ADD',
                    dict(rd=rd,rn=rn,rm=rm,width=width,bytes=total,scalar=scalar)))
                pairs.append((4*len(words),width,total,scalar,rn,rm,rd))
                words.extend((word,0xd65f03c0))
        for base,width,total in ((0x0ea0f800,32,8),(0x4ea0f800,32,16),(0x4ee0f800,64,16)):
            for negate in (False,True):
                for rn,rd in ((1,0),(31,31)):
                    word=base|(int(negate)<<29)|(rn<<5)|rd
                    d=decode(word,0)
                    self.assertEqual((d.op,d.operands),('VFP_SIGN',
                        dict(rd=rd,rn=rn,width=width,bytes=total,negate=negate)))
                    signs.append((4*len(words),width,total,negate,rn,rd))
                    words.extend((word,0xd65f03c0))
        for word in (0x2e60d400,0x7e70d820|(1<<23),0x0ee0f820,0x2ee0f820):
            self.assertNotIn(decode(word,0).op,('VFP_PAIR_ADD','VFP_SIGN'))
        code,graph=generate(image(words),roots=[f[0] for f in pairs+signs])
        self.assertEqual(graph['unsupported'],0)
        rng=random.Random(0x46504149)

        def set_bits(c,r,width,vals):
            fmt='<'+('I' if width==32 else 'Q')*len(vals)
            c.vreg[r][:]=struct.unpack('<2Q',struct.pack(fmt,*vals).ljust(16,b'\0'))
        def bits(c,r,width):
            return struct.unpack('<4I' if width==32 else '<2Q',struct.pack('<2Q',*c.vreg[r]))
        def pack(value,width):
            return int.from_bytes(struct.pack('<f' if width==32 else '<d',value),'little')
        def as_float(raw,width):
            return struct.unpack('<f' if width==32 else '<d',raw.to_bytes(width//8,'little'))[0]
        def context(off):
            c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
            c.n=1;c.v=1;c.fpsr=0x08000002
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
                for off,width,total,scalar,rn,rm,rd in pairs:
                    count=128//width;lanes=total*8//width;sign=1<<(width-1)
                    for trial in range(48):
                        a=[pack(rng.randrange(-128,128)/16,width) for _ in range(count)]
                        b=[pack(rng.randrange(-128,128)/16,width) for _ in range(count)]
                        if trial==0:a[:2]=[sign,sign];b[:2]=[sign,0]
                        c=context(off);set_bits(c,rn,width,a)
                        if not scalar:set_bits(c,rm,width,b)
                        if rd not in (rn,rm):c.vreg[rd][:]=((1<<64)-1,12345)
                        inputs=a[:2] if scalar else a[:lanes]+b[:lanes]
                        want=[pack(as_float(x,width)+as_float(y,width),width)
                              for x,y in zip(inputs[::2],inputs[1::2])]
                        src={r:tuple(c.vreg[r]) for r in (rn,rm) if r!=rd}
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.fpsr),(0,0x10004+off,0x08000002))
                        self.assertEqual(bits(c,rd,width),tuple(want+[0]*(count-lanes)))
                        self.assertEqual({r:tuple(c.vreg[r]) for r in src},src)
                    frac=23 if width==32 else 52
                    inf=((1<<(width-frac-1))-1)<<frac;sNaN=inf|7;quiet=1<<(frac-1)
                    c=context(off)
                    set_bits(c,rn,width,[sNaN,0]+[0]*(count-2))
                    if not scalar:set_bits(c,rm,width,[0]*count)
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,bits(c,rd,width)[0],c.fpsr),(0,sNaN|quiet,0x08000003))
                    for blocked in ('fpcr','subnormal'):
                        c=context(off);set_bits(c,rn,width,[sNaN,0]+[0]*(count-2))
                        if not scalar:set_bits(c,rm,width,[0]*count)
                        if blocked=='fpcr':c.fpcr=1<<22
                        elif scalar:set_bits(c,rn,width,[sNaN,1]+[0]*(count-2))
                        else:set_bits(c,rm,width,[1]+[0]*(count-1))
                        before=tuple(c.vreg[rd])
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                         (2,0x10000+off,before,0x08000002))
                for off,width,total,negate,rn,rd in signs:
                    count=128//width;lanes=total*8//width;sign=1<<(width-1)
                    frac=23 if width==32 else 52
                    sNaN=(((1<<(width-frac-1))-1)<<frac)|1
                    samples=[0,sign,1,sign|1,sNaN,sign|sNaN,*[rng.getrandbits(width) for _ in range(32)]]
                    for i in range(len(samples)):
                        vals=[samples[(i+j)%len(samples)] for j in range(count)]
                        c=context(off);set_bits(c,rn,width,vals)
                        want=[(x^sign if negate else x&~sign) for x in vals[:lanes]]
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,bits(c,rd,width),c.fpsr),
                            (0,0x10004+off,tuple(want+[0]*(count-lanes)),0x08000002))
                        self.assertEqual((c.n,c.z,c.c,c.v),(1,0,0,1))
                        if rn!=rd:self.assertEqual(bits(c,rn,width),tuple(vals))
                    for mode in (1<<22,2<<22,3<<22,1<<24,1<<25,1<<26,1<<8,1<<15,0x07c09f00):
                        c=context(off);c.fpcr=mode;set_bits(c,rn,width,[sign|sNaN]*count)
                        want=sNaN
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,bits(c,rd,width),c.fpsr,c.fpcr),
                            (0,0x10004+off,tuple([want]*lanes+[0]*(count-lanes)),0x08000002,mode))
                    c=context(off);c.fpcr=2;set_bits(c,rn,width,[sNaN]*count)
                    before=tuple(c.vreg[rd])
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                     (2,0x10000+off,before,0x08000002))


if __name__=='__main__':unittest.main()
