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
ENC=(0x5e000000,0x5e001000,0x5e002000,0x5e003000,0x5e280800,0x5e281800)
INIT=(0x67452301,0xefcdab89,0x98badcfe,0x10325476,0xc3d2e1f0)


def rol(x,n):
    return ((x<<32)|x)>>(32-n)&MASK


def reference(op,d,n,m):
    if op<3:
        state=[*d,n[0]]
        for word in m:
            a,b,c,dd,e=state
            fn=(c if b&(1<<i) else dd for i in range(32))
            choose=sum(x&(1<<i) for i,x in enumerate(fn))
            majority=(b&c)^(b&dd)^(c&dd)
            t=(rol(a,5)+e+word+(choose,b^c^dd,majority)[op])&MASK
            state=[t,a,rol(b,30),c,dd]
        return state[:4]
    if op==3:
        combined=d+n
        return [d[i]^combined[i+2]^m[i] for i in range(4)]
    if op==4:
        return [rol(n[0],30),0,0,0]
    start=[rol(a^b,1) for a,b in zip(d[:3],n[1:])]
    return start+[rol(d[3]^start[0],1)]


class Sha1NativeTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_sha1_generated_rounds_and_digest(self):
        offsets={}; words=[]
        for op in range(6):
            for rd,rn,rm in product((0,1,31),repeat=3):
                if op>=4 and rm:continue
                ins=ENC[op]|rd|(rn<<5)|(rm<<16)
                decoded=decode(ins,0)
                self.assertEqual((decoded.op,decoded.operands,decoded.flow),
                                 ('VSHA1',dict(rd=rd,rn=rn,rm=rm,kind=op),'next'))
                offsets[op,rd,rn,rm]=4*len(words)
                words.extend((ins,0xd65f03c0))
        for ins in (0x5e000400,0x5e001400,0x5e002400,0x5e003400,0x5e380800,
                    0x5e381800,0x7e000000,0x5e004000,0x5e282800):
            self.assertNotEqual(decode(ins,0).op,'VSHA1',hex(ins))
        code,g=generate(image(words),roots=list(offsets.values()))
        self.assertEqual(g['unsupported'],0)

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                '-march=x86-64','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_set_base(0x10000)

                def run(op,rd,rn,rm,banks):
                    pc=0x10000+offsets[op,rd,rn,rm]
                    c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.n=1;c.c=1;c.fpcr=0x01800000;c.fpsr=0x08000010
                    for r,lanes in banks.items():
                        c.vreg[r][:]=struct.unpack('<2Q',struct.pack('<4I',*lanes))
                    lib.recomp_image_run_slice(C.byref(c))
                    actual=(c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpcr,c.fpsr)
                    self.assertEqual(actual,(pc+4,0,0,1,0,1,0,0x01800000,0x08000010))
                    for r,lanes in banks.items():
                        if r!=rd:
                            self.assertEqual(struct.unpack('<4I',struct.pack('<2Q',*c.vreg[r])),tuple(lanes))
                    return list(struct.unpack('<4I',struct.pack('<2Q',*c.vreg[rd])))

                rng=random.Random(0x53484131)
                for op,rd,rn,rm in offsets:
                    fixtures=[{j:[MASK,0x80000000,0,0x7fffffff] for j in (0,1,31)}]
                    fixtures.extend({j:[rng.getrandbits(32) for _ in range(4)] for j in (0,1,31)}
                                    for _ in range(8))
                    for banks in fixtures:
                        self.assertEqual(run(op,rd,rn,rm,banks),
                                         reference(op,banks[rd],banks[rn],banks[rm]),(op,rd,rn,rm))

                for msg in (b'',b'abc',bytes(range(55))):
                    padded=msg+b'\x80'+bytes(55-len(msg))+struct.pack('>Q',8*len(msg))
                    ws=list(struct.unpack('>16I',padded))
                    state=list(INIT[:4]); e=[INIT[4],0,0,0]
                    for t in range(0,80,4):
                        if t>=16:
                            partial=run(3,0,1,31,{0:ws[t-16:t-12],1:ws[t-12:t-8],31:ws[t-8:t-4]})
                            expanded=run(5,0,1,0,{0:partial,1:ws[t-4:t]})
                            for i,x in enumerate(expanded,t):
                                self.assertEqual(x,rol(ws[i-3]^ws[i-8]^ws[i-14]^ws[i-16],1))
                                ws.append(x)
                        phase=t//20
                        k=(0x5a827999,0x6ed9eba1,0x8f1bbcdc,0xca62c1d6)[phase]
                        wk=[(x+k)&MASK for x in ws[t:t+4]]
                        state,e=(run((0,1,2,1)[phase],0,1,31,{0:state,1:e,31:wk}),
                                 run(4,0,1,0,{0:e,1:state}))
                    digest=struct.pack('>5I',*((x+y)&MASK for x,y in zip(state+e[:1],INIT)))
                    self.assertEqual(digest,hashlib.sha1(msg).digest())
