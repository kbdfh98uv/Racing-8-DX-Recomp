# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import hashlib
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


MASK=(1<<32)-1
ENC=(0x5e004000,0x5e005000,0x5e282800,0x5e006000)
INIT=tuple(int(x,16) for x in '6a09e667 bb67ae85 3c6ef372 a54ff53a 510e527f 9b05688c 1f83d9ab 5be0cd19'.split())
K=tuple(int(x,16) for x in '''
428a2f98 71374491 b5c0fbcf e9b5dba5 3956c25b 59f111f1 923f82a4 ab1c5ed5
d807aa98 12835b01 243185be 550c7dc3 72be5d74 80deb1fe 9bdc06a7 c19bf174
e49b69c1 efbe4786 0fc19dc6 240ca1cc 2de92c6f 4a7484aa 5cb0a9dc 76f988da
983e5152 a831c66d b00327c8 bf597fc7 c6e00bf3 d5a79147 06ca6351 14292967
27b70a85 2e1b2138 4d2c6dfc 53380d13 650a7354 766a0abb 81c2c92e 92722c85
a2bfe8a1 a81a664b c24b8b70 c76c51a3 d192e819 d6990624 f40e3585 106aa070
19a4c116 1e376c08 2748774c 34b0bcb5 391c0cb3 4ed8aa4a 5b9cca4f 682e6ff3
748f82ee 78a5636f 84c87814 8cc70208 90befffa a4506ceb bef9a3f7 c67178f2
'''.split())


def rotate(x,n):
    return ((x<<32)|x)>>n&MASK


def schedule(first16):
    # Generic SHA-256 expansion independent of the four SIMD lane groups.
    words=list(first16)
    for t in range(16,20):
        x,y=words[t-15],words[t-2]
        s0=rotate(x,7)^rotate(x,18)^(x>>3)
        s1=rotate(y,17)^rotate(y,19)^(y>>10)
        words.append((words[t-16]+s0+words[t-7]+s1)&MASK)
    return words[16:]


def compress4(state,wk):
    for word in wk:
        a,b,c,d,e,f,g,h=state
        t1=h+(rotate(e,6)^rotate(e,11)^rotate(e,25))+((e&f)|(~e&g))+word
        t2=(rotate(a,2)^rotate(a,13)^rotate(a,22))+((a&b)|(a&c)|(b&c))
        state=[(t1+t2)&MASK,a,b,c,(d+t1)&MASK,e,f,g]
    return state


class Sha256NativeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_sha256_generated_lanes_and_digest(self):
        words=[]; offsets={}
        for op in range(4):
            for rd,rn,rm in product((0,1,31),repeat=3):
                if op==2 and rm:continue
                word=ENC[op]|rd|(rn<<5)|(rm<<16)
                ins=decode(word,0)
                self.assertEqual((ins.op,ins.operands,ins.flow),
                                 ('VSHA256',dict(rd=rd,rn=rn,rm=rm,kind=op),'next'))
                offsets[op,rd,rn,rm]=4*len(words)
                words.extend((word,0xd65f03c0))
        for word in (0x5e283800,0x5e007000,0x5e004400,0x5e005400,0x5e006400,
                     0x7e004000,0x5e682800,0x5e000000):
            self.assertNotEqual(decode(word,0).op,'VSHA256',hex(word))
        code,g=generate(image(words),roots=list(offsets.values()))
        self.assertEqual(g['unsupported'],0)

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                '-march=x86-64','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],
                               check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_set_base(0x10000)

                def run(op,rd,rn,rm,banks):
                    pc=0x10000+offsets[op,rd,rn,rm]
                    c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.z=0;c.c=1;c.v=0;c.fpcr=0x01800000;c.fpsr=0x08000010
                    for reg,lanes in banks.items():
                        c.vreg[reg][:]=struct.unpack('<2Q',struct.pack('<4I',*lanes))
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpcr,c.fpsr),
                                     (pc+4,0,0,1,0,1,0,0x01800000,0x08000010))
                    for reg,lanes in banks.items():
                        if reg!=rd:
                            self.assertEqual(struct.unpack('<4I',struct.pack('<2Q',*c.vreg[reg])),tuple(lanes))
                    return list(struct.unpack('<4I',struct.pack('<2Q',*c.vreg[rd])))

                rng=random.Random(0x53484132)
                for op,rd,rn,rm in offsets:
                    cases=[{j:[0,MASK,0x80000000,0x7fffffff] for j in (0,1,31)}]
                    cases.extend({j:[rng.getrandbits(32) for _ in range(4)] for j in (0,1,31)}
                                 for _ in range(12))
                    for banks in cases:
                        dst,src,third=(banks[x] for x in (rd,rn,rm))
                        if op==0:want=compress4(dst+src,third)[:4]
                        elif op==1:want=compress4(src+dst,third)[4:]
                        elif op==2:
                            nxt=dst[1:]+src[:1]
                            want=[(d+(rotate(x,7)^rotate(x,18)^(x>>3)))&MASK for d,x in zip(dst,nxt)]
                        else:
                            # Reconstruct a schedule window with no sigma0 term:
                            # W[1:5] are zero, so fold dst into the W[t-7]
                            # term W[9:13] for the four new words.
                            raw=[0]*16
                            raw[9:13]=[(a+b)&MASK for a,b in zip(dst,src[1:]+third[:1])]
                            raw[14:16]=third[2:]
                            want=schedule(raw)
                        self.assertEqual(run(op,rd,rn,rm,banks),want,(op,rd,rn,rm))

                for msg in (b'',b'abc',bytes(range(55))):
                    padded=msg+b'\x80'+bytes(55-len(msg))+struct.pack('>Q',8*len(msg))
                    ws=list(struct.unpack('>16I',padded))
                    a,b=list(INIT[:4]),list(INIT[4:])
                    for t in range(0,64,4):
                        if t>=16:
                            partial=run(2,0,1,0,{0:ws[t-16:t-12],1:ws[t-12:t-8]})
                            expanded=run(3,0,1,31,{0:partial,1:ws[t-8:t-4],31:ws[t-4:t]})
                            self.assertEqual(expanded,schedule(ws[t-16:t]))
                            ws+=expanded
                        wk=[(x+y)&MASK for x,y in zip(ws[t:t+4],K[t:t+4])]
                        a,b=(run(0,0,1,31,{0:a,1:b,31:wk}),
                             run(1,1,0,31,{0:a,1:b,31:wk}))
                    digest=struct.pack('>8I',*((x+y)&MASK for x,y in zip(a+b,INIT)))
                    self.assertEqual(digest,hashlib.sha256(msg).digest())
