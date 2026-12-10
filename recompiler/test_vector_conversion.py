# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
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
from test_fp_conversion_rounding import integer_fp_reference


def fmov_lanes(imm):
    exp=1+((imm>>4)&3)-4*((imm>>6)&1)
    val=math.ldexp((-1 if imm&128 else 1)*(1+(imm&15)/16),exp)
    return struct.pack('<f',val)*2


class SimdConversionTests(unittest.TestCase):
    def test_all_fmov_immediate_bit_patterns(self):
        for q in (0,1):
            for imm in range(256):
                word=0x0f00f41f|(q<<30)|((imm&0xe0)<<11)|((imm&31)<<5)
                d=decode(word,0)
                low=int.from_bytes(fmov_lanes(imm),'little')
                self.assertEqual((d.op,d.flow,d.operands),
                                 ('VMOV_IMM','next',dict(rd=31,low=low,high=low if q else 0)))
        for word in (0x2f00f400,0x0f00fc00,0x4f00fc00):
            self.assertNotEqual(decode(word,0).op,'VMOV_IMM')

    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_native_fmov_and_scvtf_lane_values_and_flags(self):
        words=[]; cases=[]
        for enc,width,total in ((0x0e21d800,32,8),(0x4e21d800,32,16),(0x4e61d800,64,16)):
            for rd,rn in ((0,1),(1,1),(31,31)):
                word=enc|(rn<<5)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.flow,d.operands),('VINT_TO_FP','next',
                                 dict(rd=rd,rn=rn,width=width,bytes=total)))
                cases.append((4*len(words),width,total,rd,rn))
                words.extend((word,0xd65f03c0))
        for word in (0x0e61d800,0x4e21dc00,0x6e21d800,0x4e79d800,0x5e21d800):
            self.assertNotEqual(decode(word,0).op,'VINT_TO_FP',hex(word))
        moves=[]
        for q in (0,1):
            for imm in (0,1,15,16,31,32,47,63,64,79,112,127,128,159,192,255):
                moves.append((4*len(words),q,imm))
                words.extend((0x0f00f41f|(q<<30)|((imm&0xe0)<<11)|((imm&31)<<5),0xd65f03c0))
        code,g=generate(image(words),roots=[x[0] for x in cases+moves])
        self.assertEqual(g['unsupported'],0)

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

                def ctx(offset,fpcr):
                    c=Context();c.pc=0x10000+offset;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.c=1;c.fpsr=0x08000001;c.fpcr=fpcr
                    return c

                def verify(c,offset,rd,expected,flags,halted,fpcr):
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual(struct.pack('<2Q',*c.vreg[rd]),expected)
                    self.assertEqual((c.pc,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                     (0x10000+offset+(0 if halted else 4),halted,1,0,1,0,flags,fpcr))

                for off,q,imm in moves:
                    # FMOV copies literal bits independently of rounding and trapping modes.
                    c=ctx(off,0x01800100);c.vreg[31][:]=((1<<64)-1,)*2
                    verify(c,off,31,fmov_lanes(imm)*(1+q)+b'\0'*(8*(1-q)),c.fpsr,0,c.fpcr)
                rng=random.Random(0x534356)
                for off,width,total,rd,rn in cases:
                    ffmt,ifmt=('f','i') if width==32 else ('d','q')
                    lane=width//8
                    lo,hi=-(1<<(width-1)),(1<<(width-1))-1
                    exact=1<<(24 if width==32 else 53)
                    samples=[lo,lo+1,-exact-3,-exact-1,-exact,-1,0,1,
                             exact-1,exact,exact+1,exact+2,exact+3,hi-1,hi]
                    samples.extend(rng.randrange(lo,hi+1) for _ in range(64))
                    n=16//lane
                    for i in range(len(samples)):
                        values=[samples[(i+j)%len(samples)] for j in range(n)]
                        # Exercise all four rounding modes and defined FZ/DN controls and a rejected trap bit.
                        for fpcr in (0,1<<22,2<<22,3<<22,1<<24,1<<25,1<<8):
                            c=ctx(off,fpcr)
                            c.vreg[rd][:]=(0x0123456789abcdef,0xfedcba9876543210)
                            raw=struct.pack('<'+ifmt*n,*values)
                            c.vreg[rn][:]=struct.unpack('<2Q',raw)
                            active=values[:total//lane]
                            rejected=bool(fpcr&(1<<8))
                            ref=[integer_fp_reference(x,width,(fpcr>>22)&3) for x in active]
                            z=b''.join(bits.to_bytes(lane,'little') for bits,_ in ref)
                            inexact=any(flag for _,flag in ref)
                            want=struct.pack('<2Q',*c.vreg[rd]) if rejected else z.ljust(16,b'\0')
                            flags=c.fpsr|(16 if inexact and not rejected else 0)
                            verify(c,off,rd,want,flags,2 if rejected else 0,fpcr)
                            if rd!=rn:self.assertEqual(struct.pack('<2Q',*c.vreg[rn]),raw)
