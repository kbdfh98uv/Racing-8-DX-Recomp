# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from itertools import product
import math
import random
import struct
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,image
from test_narrow_prefetch import BASE,CCS,MASK,compiled


def unpack(words,bits):
    return struct.unpack('<'+('4I' if bits==32 else '2Q'),struct.pack('<2Q',*words))


def pack(words,bits):
    return struct.unpack('<2Q',struct.pack('<'+('4I' if bits==32 else '2Q'),*words))


def trunc_reference(bits,raw,signed):
    fmt='f' if bits==32 else 'd'
    f,=struct.unpack('<'+fmt,raw.to_bytes(bits//8,'little'))
    lo,hi=(-(1<<(bits-1)),(1<<(bits-1))-1) if signed else (0,(1<<bits)-1)
    if math.isnan(f):return 0,1
    if math.isinf(f):return (lo if f<0 else hi)&((1<<bits)-1),1
    n=math.trunc(f)
    if n<lo or n>hi:return min(hi,max(lo,n))&((1<<bits)-1),1
    return n&((1<<bits)-1),0x10 if n!=f else 0


@unittest.skipUnless(CCS,'requires a C compiler')
class IndexedMathTests(unittest.TestCase):
    def test_indexed_mul_q_alias_and_widening_wrap(self):
        words=[];forms=[]
        for acc,q,index,rd,rn,rm in product((False,True),(False,True),range(4),(0,31),(0,31),(0,31)):
            word=(0x0f802000 if acc else 0x0f808000)|(q<<30)|((index&1)<<21)|((index>>1)<<11)|(rm<<16)|(rn<<5)|rd
            d=decode(word,0)
            self.assertEqual((d.op,d.operands),('VMUL_ELEMENT_S',
                         dict(rd=rd,rn=rn,rm=rm,index=index,q=q,accumulate=acc)))
            forms.append((4*len(words),acc,q,index,rd,rn,rm))
            words.extend((word,0xd65f03c0))
        for word in (0x0f002000,0x0fc08000,0x4f408000,0x2f808000,0x0f803000):
            self.assertNotEqual(decode(word,0).op,'VMUL_ELEMENT_S',hex(word))
        code,g=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(g['unsupported'],0)
        for cc,scalar in product(CCS,(False,True)):
            with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code,scalar)
                rng=random.Random(0x534d)
                for off,acc,q,index,rd,rn,rm in forms:
                    for i in range(10):
                        x={j:(0x80000000,0x7fffffff,0xffffffff,0x12345678) if i==0 else
                             tuple(rng.getrandbits(32) for _ in range(4)) for j in (0,31)}
                        c=Context();c.pc=BASE+off;c.chain_budget=1;c.pending_svc=MASK
                        c.fpsr=0x8000010;c.fpcr=0x400000;c.n=1;c.c=1;c.x[rd]=MASK
                        for j in x:c.vreg[j][:]=pack(x[j],32)
                        b=x[rm][index]
                        if acc:
                            sx=lambda y:y-(1<<32) if y&(1<<31) else y
                            a=x[rn][2:] if q else x[rn][:2]
                            expected=tuple((s+sx(z)*sx(b))&MASK for s,z in zip(pack(x[rd],32),a))
                        else:
                            v=[(a*b)&0xffffffff for a in x[rn][:(4 if q else 2)]]
                            expected=pack((v+[0,0])[:4],32)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual(tuple(c.vreg[rd]),expected,(acc,q,index,rd,rn,rm))
                        for j in x:
                            if rd!=j:self.assertEqual(unpack(c.vreg[j],32),x[j])
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.fpsr,c.fpcr,c.n,c.z,c.c,c.v,c.x[rd]),
                                         (BASE+off+4,0,0,0x8000010,0x400000,1,0,1,0,MASK))

    def test_vector_truncation_specials_and_sticky_exceptions(self):
        words=[];forms=[]
        for bits,total,sgn,(rd,rn) in product((32,64),(8,16),(False,True),((0,1),(1,1),(31,31))):
            word=0x0ea1b800|((bits==64)<<22)|((total==16)<<30)|((not sgn)<<29)|(rn<<5)|rd
            d=decode(word,0)
            if bits==64 and total==8:
                self.assertEqual(d.op,'UNSUPPORTED');continue
            self.assertEqual((d.op,d.operands),('VFP_TO_INT_Z',
                             dict(rd=rd,rn=rn,width=bits,bytes=total,signed=sgn)))
            forms.append((4*len(words),bits,total,sgn,rd,rn))
            words.extend((word,0xd65f03c0))
        for word in (0x0ea1b400,0x0ea0b800,0x5ea1b800,0x4ea1bc00):
            self.assertNotEqual(decode(word,0).op,'VFP_TO_INT_Z',hex(word))
        code,g=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(g['unsupported'],0)
        for cc in CCS:
            with tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                rng=random.Random(0x46505a)
                for off,bits,total,sgn,rd,rn in forms:
                    active=total*8//bits; lanes=128//bits
                    p=lambda n:int.from_bytes(struct.pack('<'+('f' if bits==32 else 'd'),n),'little')
                    sign=1<<(bits-1); inf=p(math.inf)
                    vals=[0,sign,1,sign|1,inf-1,sign|(inf-1),inf,sign|inf,inf|1,inf|(1<<(22 if bits==32 else 51)),
                          *map(p,(-0.75,-1.25,-17.5,17.5,0.5,1,2**(bits-1),-2**(bits-1),2**bits))]
                    cases=[tuple(vals[(j+i)%len(vals)] for i in range(lanes)) for j in range(len(vals))]
                    cases.extend(tuple(rng.getrandbits(bits) for _ in range(lanes)) for _ in range(35))
                    for j,src in enumerate(cases):
                        c=Context();c.pc=BASE+off;c.chain_budget=1;c.pending_svc=MASK
                        c.fpsr=0x8000000|(j&1);c.n=1;c.v=1
                        c.vreg[rd][:]=(MASK,MASK);c.vreg[rn][:]=pack(src,bits)
                        before=tuple(c.vreg[rd]);flags=c.fpsr
                        c.fpcr=(j%16)<<22
                        if j%11==0:c.fpcr|=1<<8
                        outputs=[]
                        for raw in src[:active]:
                            n,exc=trunc_reference(bits,raw,sgn)
                            if c.fpcr&(1<<24) and 0<(raw&~sign)<1<<(23 if bits==32 else 52):n,exc=0,128
                            outputs.append(n);flags|=exc
                        lib.recomp_image_run_slice(C.byref(c))
                        if c.fpcr&(1<<8):
                            self.assertEqual((c.halted,c.pc,c.fpsr,tuple(c.vreg[rd])),
                                             (2,BASE+off,0x8000000|(j&1),before))
                        else:
                            self.assertEqual((c.halted,c.pc,c.fpsr,unpack(c.vreg[rd],bits)),
                                             (0,BASE+off+4,flags,tuple(outputs+[0]*(lanes-active))),
                                             (bits,sgn,src))
                        self.assertEqual((c.n,c.z,c.c,c.v),(1,0,0,1))
                        if rd!=rn:self.assertEqual(unpack(c.vreg[rn],bits),src)
