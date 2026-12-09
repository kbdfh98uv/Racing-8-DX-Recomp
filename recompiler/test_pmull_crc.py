# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from functools import reduce
from itertools import product
from operator import xor
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

from aarch64 import decode
from cfg import coverage_summary
from emit_c import generate
from test_emit_c import Context, U64, image

PMULL=(0x0ee0e000,0x4ee0e000)
CRC=((0x1ac04000,0x1ac04400,0x1ac04800,0x9ac04c00),
     (0x1ac05000,0x1ac05400,0x1ac05800,0x9ac05c00))
MASK=(1<<64)-1


def reverse(x,width):
    return int(f'{x:0{width}b}'[::-1],2)


def crc_reference(seed,value,width,castagnoli):
    # Divide the direct polynomial using an unbounded integer, then reflect.
    n=8*width
    a=reverse(seed&0xffffffff,32)<<n
    b=reverse(value&((1<<n)-1),n)<<32
    poly=(1<<32)|(0x1edc6f41 if castagnoli else 0x04c11db7)
    r=a^b
    for i in range(r.bit_length()-1,31,-1):
        if r&(1<<i):
            r^=poly<<(i-32)
    return reverse(r,32)


class PmullCrcTests(unittest.TestCase):
    def test_reserved_crc_encodings_and_other_pmull_arrangements(self):
        for opcodes in CRC:
            for ins in opcodes:
                self.assertNotEqual(decode(ins^0x80000000,0).op,'CRC32')
        for opcode in PMULL:
            for size in (0,1,2):
                self.assertNotEqual(decode((opcode&~(3<<22))|(size<<22),0).op,'VPMULL')

    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires C compiler')
    def test_generated_clmul_and_crc_paths(self):
        words=[]; offsets={}
        for rd,rn,rm in product((0,1,31),repeat=3):
            for lane,enc in enumerate(PMULL):
                ins=enc|rd|(rn<<5)|(rm<<16)
                self.assertEqual(decode(ins,0).operands,dict(rd=rd,rn=rn,rm=rm,lane=lane))
                offsets['p',lane,0,rd,rn,rm]=4*len(words)
                words.extend((ins,0xd65f03c0))
            for castagnoli,encs in enumerate(CRC):
                for i,enc in enumerate(encs):
                    ins=enc|rd|(rn<<5)|(rm<<16)
                    self.assertEqual(decode(ins,0).operands,
                                     dict(rd=rd,rn=rn,rm=rm,bytes=1<<i,castagnoli=bool(castagnoli)))
                    offsets['c',1<<i,castagnoli,rd,rn,rm]=4*len(words)
                    words.extend((ins,0xd65f03c0))
        im=image(words)
        code,graph=generate(im,roots=list(offsets.values()))
        self.assertEqual(graph['unsupported'],0)
        self.assertEqual(coverage_summary(im,graph)['recognized_unlowered_slots'],0)
        for cc,portable in product(('gcc','clang'),(False,True)):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc,portable=portable),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                (p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                flags=['-DKART_AOT_DISABLE_PCLMUL','-DKART_AOT_DISABLE_SSE42_CRC'] if portable else []
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                '-march=x86-64','-shared','-fPIC',*flags,
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_set_base(0x10000)

                def run(key,values,banks):
                    start=0x10000+offsets[key]
                    c=Context();c.pc=start;c.chain_budget=1;c.pending_svc=MASK
                    c.n=1;c.c=1;c.fpcr=0x1800000;c.fpsr=0x8000000
                    for j,value in values.items():c.x[j]=value
                    for j,pair in banks.items():c.vreg[j][:]=pair
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpcr,c.fpsr),
                                     (start+4,0,0,1,0,1,0,0x1800000,0x8000000))
                    return c

                rng=random.Random(0x435243)
                for key in offsets:
                    kind,width,castagnoli,rd,rn,rm=key
                    for _ in range(12):
                        values={j:rng.getrandbits(64) for j in (0,1,31)}
                        banks={j:(rng.getrandbits(64),rng.getrandbits(64)) for j in values}
                        c=run(key,values,banks)
                        if kind=='p':
                            a,b=banks[rn][width],banks[rm][width]
                            expected=reduce(xor,(a<<i for i in range(64) if b&(1<<i)),0)
                            self.assertEqual(tuple(c.vreg[rd]),(expected&MASK,expected>>64))
                        else:
                            expected=crc_reference(0 if rn==31 else values[rn],
                                                   0 if rm==31 else values[rm],width,castagnoli)
                            self.assertEqual(c.x[rd],values[31] if rd==31 else expected)
                        for j in values:
                            if kind=='p' or j!=rd:self.assertEqual(c.x[j],values[j])
                            if kind=='c' or j!=rd:self.assertEqual(tuple(c.vreg[j]),banks[j])
                for kind,expect in ((0,0xcbf43926),(1,0xe3069283)):
                    for chunks in ((8,1),(1,2,4,2),(1,)*9):
                        seed=0xffffffff
                        data=b'123456789'
                        for width in chunks:
                            seed=run(('c',width,kind,0,0,1),
                                     {0:seed,1:int.from_bytes(data[:width],'little')},{}).x[0]
                            data=data[width:]
                        self.assertEqual(seed^0xffffffff,expect)
                for lane in (0,1):
                    c=run(('p',lane,0,0,0,1),{},{0:(1<<63,1<<63),1:(1<<63,1<<63)})
                    self.assertEqual(tuple(c.vreg[0]),(0,1<<62))
