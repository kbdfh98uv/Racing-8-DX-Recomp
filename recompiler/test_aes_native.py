# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from functools import lru_cache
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


@lru_cache(maxsize=None)
def multiply(a,b):
    # Reference polynomial long multiplication and reduction, independent
    # of the native xtime/addition chain.
    product=0
    for i in range(8):
        if a&(1<<i):product^=b<<i
    for i in range(14,7,-1):
        if product&(1<<i):product^=0x11b<<(i-8)
    return product


def substitution_tables():
    forward=[]
    for x in range(256):
        inv=next(y for y in range(1,256) if multiply(x,y)==1) if x else 0
        y=0x63
        for i in range(8):
            parity=sum((inv>>((i+j)%8))&1 for j in (0,4,5,6,7))%2
            y^=parity<<i
        forward.append(y)
    inverse=[0]*256
    for i,v in enumerate(forward):inverse[v]=i
    return forward,inverse


class AesNativeTests(unittest.TestCase):
    def test_aesni_and_baseline_match_architectural_rounds(self):
        words=[];forms=[]
        for op in range(4):
            for rn,rd in ((1,0),(31,31),(1,31)):
                word=(0x4e284800+(op<<12))|(rn<<5)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.operands),('VAES',dict(rd=rd,rn=rn,kind=op)))
                forms.append((4*len(words),op,rn,rd));words.extend((word,0xd65f03c0))
        for word in (0x0e284820,0x6e284820,0x4e283820,0x4e288820):
            self.assertNotEqual(decode(word,0).op,'VAES')
        code,g=generate(image(words),roots=[x[0] for x in forms])
        self.assertEqual(g['unsupported'],0)
        sbox,invbox=substitution_tables()
        mix=((2,3,1,1),(1,2,3,1),(1,1,2,3),(3,1,1,2))
        invmix=((14,11,13,9),(9,14,11,13),(13,9,14,11),(11,13,9,14))

        def ref(op,state,src):
            if op<2:
                box=(sbox,invbox)[op]
                # Build the substituted state first, then rotate each row.
                rows=[[box[state[c*4+r]^src[c*4+r]] for c in range(4)] for r in range(4)]
                for r in range(4):
                    n=r if op==0 else (-r)%4
                    rows[r]=rows[r][n:]+rows[r][:n]
                return bytes(rows[r][c] for c in range(4) for r in range(4))
            matrix=mix if op==2 else invmix
            out=[]
            for i in range(0,16,4):
                for row in matrix:
                    x=0
                    for a,b in zip(row,src[i:i+4]):x^=multiply(a,b)
                    out.append(x)
            return bytes(out)

        block=bytes.fromhex('00112233445566778899aabbccddeeff')
        key=bytes(range(16))
        round1=bytes.fromhex('6353e08c0960e104cd70b751bacad0e7')
        mixed=bytes.fromhex('5f72641557f5bc92f7be3b291db9f91a')
        self.assertEqual(ref(0,block,key),round1)
        self.assertEqual(ref(2,bytes(16),round1),mixed)
        self.assertEqual(ref(3,bytes(16),mixed),round1)
        rng=random.Random(0x4145534e)
        pairs=[(block,key),(bytes(16),round1),(bytes(16),mixed),
               (bytes(16),bytes(16)),(bytes([255])*16,bytes(range(16)))]
        pairs.extend((rng.randbytes(16),rng.randbytes(16)) for _ in range(128))
        # Exercise every S-box input without depending on random sampling.
        pairs.extend((bytes(16),bytes(range(start,start+16))) for start in range(0,256,16))
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                for portable in (False,True):
                    so=p/('portable.so' if portable else 'default.so')
                    flags=['-DKART_AOT_DISABLE_AESNI'] if portable else []
                    subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64',
                                    *flags,'-shared','-fPIC',str(p/'image.c'),'-o',str(so)],check=True)
                    if shutil.which('objdump'):
                        asm=subprocess.check_output(['objdump','-d',str(so)],text=True)
                        for mnemonic in ('aesenclast','aesdeclast','aesenc','aesimc'):
                            self.assertEqual(('\t'+mnemonic+' ') in asm,not portable,mnemonic)
                    lib=C.CDLL(str(so));lib.recomp_image_set_base.argtypes=[U64]
                    lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                    for off,op,rn,rd in forms:
                        for state,src in pairs:
                            c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                            c.vreg[rd][:]=struct.unpack('<2Q',state)
                            c.vreg[rn][:]=struct.unpack('<2Q',src)
                            want=ref(op,src if rn==rd else state,src)
                            c.n=1;c.c=1;c.fpcr=1<<25;c.fpsr=0x08000012
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual(struct.pack('<2Q',*c.vreg[rd]),want,(portable,op,rn,rd))
                            self.assertEqual((c.halted,c.pc,c.n,c.z,c.c,c.v,c.fpcr,c.fpsr),
                                (0,0x10004+off,1,0,1,0,1<<25,0x08000012))
                            if rn!=rd:self.assertEqual(struct.pack('<2Q',*c.vreg[rn]),src)


if __name__=='__main__':unittest.main()
