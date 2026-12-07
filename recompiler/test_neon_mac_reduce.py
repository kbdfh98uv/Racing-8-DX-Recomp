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

class NeonMacReduceTests(unittest.TestCase):
    def test_native_mac_pairwise_and_across(self):
        mac={'MLA':0x0e209400,'MLS':0x2e209400,'SMLAL':0x0e208000,
             'UMLAL':0x2e208000,'SMLSL':0x0e20a000,'UMLSL':0x2e20a000}
        pair={'ADDP':0x0e20bc00,'SMAXP':0x0e20a400,'SMINP':0x0e20ac00,
              'UMAXP':0x2e20a400,'UMINP':0x2e20ac00}
        across={'ADDV':0x0e31b800,'SMAXV':0x0e30a800,'SMINV':0x0e31a800,
                'UMAXV':0x2e30a800,'UMINV':0x2e31a800,
                'SADDLV':0x0e303800,'UADDLV':0x2e303800}
        forms=[];words=[]
        for kind,base in (mac|pair|across).items():
            for q in (0,1):
                for sz in range(4):
                    for rd in (0,1,2):
                        word=base|(q<<30)|(sz<<22)|(1<<5)|rd
                        if kind not in across:word|=2<<16
                        d=decode(word,0)
                        valid=(sz<3 if kind in mac else
                               sz<3 or (kind=='ADDP' and q) if kind in pair else
                               sz<2 or (sz==2 and q))
                        if not valid:
                            self.assertNotIn(d.op,('VMAC','VPAIR','VACROSS'));continue
                        expected=dict(rd=rd,rn=1,lane=1<<sz,kind=kind)
                        if kind not in across:expected['rm']=2
                        if kind in mac:expected['upper']=bool(q)
                        else:expected['bytes']=8<<q
                        self.assertEqual((d.op,d.operands),
                            ('VMAC' if kind in mac else 'VPAIR' if kind in pair else 'VACROSS',expected))
                        forms.append((len(words)*4,kind,1<<sz,q,rd))
                        words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x4d414352)
        def pack(x,n):return (x&((1<<(8*n))-1)).to_bytes(n,'little')
        def lanes(raw,n):return [int.from_bytes(raw[i:i+n],'little') for i in range(0,len(raw),n)]
        def sgn(v,n):return v-(1<<(8*n)) if v&(1<<(8*n-1)) else v
        def reduce(kind,values,n):
            if kind.startswith('S'):values=[sgn(v,n) for v in values]
            if 'MAX' in kind:return max(values)
            if 'MIN' in kind:return min(values)
            return sum(values)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,kind,n,q,rd in forms:
                    total=8<<q;sign=1<<(8*n-1);mask=(1<<(8*n))-1
                    edge=(0,1,sign-1,sign,sign+1,mask)
                    cases=[(bytes(range(16)),pack(a,n)*(16//n),pack(b,n)*(16//n))
                           for a in edge for b in (0,1,sign,mask)]
                    cases.extend(tuple(rng.getrandbits(128).to_bytes(16,'little') for _ in range(3))
                                 for _ in range(16))
                    for regs in cases:
                        d,a,b=regs[rd],regs[1],regs[2]
                        if kind in mac:
                            wide=kind not in ('MLA','MLS');dst=2*n if wide else n
                            x=lanes(a[8*q:8*q+8] if wide else a[:total],n)
                            y=lanes(b[8*q:8*q+8] if wide else b[:total],n)
                            if kind.startswith('S'):x,y=[sgn(v,n) for v in x],[sgn(v,n) for v in y]
                            acc=lanes(d,dst)
                            expected=b''.join(pack(z+(-1 if kind in ('MLS','SMLSL','UMLSL') else 1)*u*v,dst)
                                              for z,u,v in zip(acc,x,y)).ljust(16,b'\0')
                        elif kind in pair:
                            x=lanes(a[:total],n)+lanes(b[:total],n)
                            expected=b''.join(pack(reduce(kind,x[i:i+2],n),n)
                                              for i in range(0,len(x),2)).ljust(16,b'\0')
                        else:
                            expected=pack(reduce(kind,lanes(a[:total],n),n),
                                          2*n if kind.endswith('DLV') else n).ljust(16,b'\0')
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.n=1;c.c=1;c.fpcr=1<<22;c.fpsr=0x08000012
                        for reg,raw in enumerate(regs):
                            c.vreg[reg][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        lib.recomp_image_run_slice(C.byref(c))
                        actual=b''.join(int(x).to_bytes(8,'little') for x in c.vreg[rd])
                        self.assertEqual((actual,c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                            (expected,0x10000+off+4,0,0,1,0,1,0,0x08000012,1<<22))
                        for reg in range(3):
                            if reg!=rd:self.assertEqual(b''.join(int(x).to_bytes(8,'little') for x in c.vreg[reg]),regs[reg])

if __name__=='__main__':unittest.main()
