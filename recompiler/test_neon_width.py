# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image

class NeonWidthTests(unittest.TestCase):
    def test_native_widen_narrow(self):
        wide={'SADDL':0x0e200000,'UADDL':0x2e200000,'SSUBL':0x0e202000,
              'USUBL':0x2e202000,'SMULL':0x0e20c000,'UMULL':0x2e20c000}
        narrow={'XTN':0x0e212800,'SQXTN':0x0e214800,'UQXTN':0x2e214800,'SQXTUN':0x2e212800}
        forms=[];words=[]
        for kind,base in (wide|narrow).items():
            for q in (0,1):
                for sz in range(4):
                    for rd in (0,1,2):
                        word=base|(q<<30)|(sz<<22)|(1<<5)|rd
                        if kind in wide:word|=2<<16
                        d=decode(word,0)
                        if sz==3:
                            self.assertEqual(d.op,'UNSUPPORTED',hex(word));continue
                        expected=dict(rd=rd,rn=1,lane=1<<sz,upper=bool(q),kind=kind)
                        if kind in wide:expected['rm']=2
                        self.assertEqual((d.op,d.operands),('VWIDEN' if kind in wide else 'VNARROW',expected))
                        forms.append((len(words)*4,kind,1<<sz,q,rd));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x57494445)
        def pack(x,n):return (x&((1<<(8*n))-1)).to_bytes(n,'little')
        def signed(x,bits):return (x^(1<<(bits-1)))-(1<<(bits-1))
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,kind,n,q,rd in forms:
                    bits=8*n;sign=1<<(bits-1);mask=(1<<bits)-1
                    src=n if kind in wide else n*2
                    sb=src*8;ss=1<<(sb-1);sm=(1<<sb)-1
                    edge=(0,1,sign-1,sign,sign+1,mask,mask+1,ss-1,ss,ss+1,sm,sm-sign,sm-sign+1)
                    cases=[(pack(a,src)*(16//src),pack(b,src)*(16//src)) for a in edge for b in (0,1,ss,sm)]
                    cases.extend((rng.getrandbits(128).to_bytes(16,'little'),
                                  rng.getrandbits(128).to_bytes(16,'little')) for _ in range(24))
                    for k,(a,b) in enumerate(cases):
                        d=bytes(range(16));registers=(d,a,b)
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        for reg,raw in enumerate(registers):
                            c.vreg[reg][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        c.n=1;c.c=1;c.fpsr=0x12|((k&1)<<27);c.fpcr=1<<22
                        flags=c.fpsr;out=[]
                        if kind in wide:
                            for i in range(8*q,8*q+8,n):
                                x=int.from_bytes(a[i:i+n],'little');y=int.from_bytes(b[i:i+n],'little')
                                if kind.startswith('S'):x,y=signed(x,bits),signed(y,bits)
                                v=x+y if 'ADD' in kind else x-y if 'SUB' in kind else x*y
                                out.append(pack(v,n*2))
                            expected=b''.join(out)
                        else:
                            for i in range(0,16,2*n):
                                v=int.from_bytes(a[i:i+2*n],'little')
                                if kind!='XTN':
                                    if kind!='UQXTN':v=signed(v,2*bits)
                                    lo,hi=(-sign,sign-1) if kind=='SQXTN' else (0,mask)
                                    if not lo<=v<=hi:flags|=1<<27
                                    v=min(hi,max(lo,v))
                                out.append(pack(v,n))
                            result=b''.join(out)
                            expected=registers[rd][:8]+result if q else result+b'\0'*8
                        lib.recomp_image_run_slice(C.byref(c))
                        actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                        self.assertEqual((actual,c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                         (expected,0x10000+off+4,0,0,1,0,1,0,flags,1<<22))
                        for reg in range(3):
                            if reg!=rd:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[reg]),registers[reg])

if __name__=='__main__':unittest.main()
