# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from fractions import Fraction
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
from test_native_performance import compile_source

class FpNativeFastTests(unittest.TestCase):
    def test_packed_fp_equivalence(self):
        rng=random.Random(0x46505332)
        forms=[];words=[]
        for op,enc in enumerate((0x0e20d400,0x0ea0d400,0x2e20dc00,0x2e20fc00,0x2ea1f800)):
            for fw,total in ((32,8),(32,16),(64,16)):
                for rd in (0,1,2):
                    word=enc|((total==16)<<30)|((fw==64)<<22)|(1<<5)|rd
                    if op!=4:word|=2<<16
                    self.assertEqual(decode(word,0).op,'VFP_SQRT' if op==4 else 'VFP_BINARY')
                    forms.append((len(words)*4,fw,total,rd));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'scalar',cc,code,'scalar.so',('-DKART_AOT_SCALAR_FP',)),
                      compile_source(p/'packed',cc,code,'packed.so',('-DKART_AOT_PACKED_FP32',))]
                for lib in libs:lib.recomp_image_set_base(0x10000)
                for off,fw,total,rd in forms:
                    n=fw//8;frac=23 if fw==32 else 52
                    inf=((1<<(8 if fw==32 else 11))-1)<<frac;sign=1<<(fw-1)
                    pack=lambda x:int.from_bytes(struct.pack('<f' if fw==32 else '<d',x),'little')
                    edge=[0,sign,1,sign|1,inf,inf|sign,inf|1,inf|(1<<(frac-1))|42,
                          1<<frac,(1<<frac)-1,inf-1,pack(1),pack(-1),pack(4),pack(.5)]
                    for k in range(192):
                        c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
                        c.fpsr=0x08000002;c.n=1;c.c=1;c.fpcr=(k%4)<<22
                        if k%7==0:c.fpcr|=1<<24
                        if k%5==0:c.fpcr|=1<<25
                        for r in range(3):
                            lanes=[rng.choice(edge) if k<64 else
                                   rng.getrandbits(fw) if k<128 else pack(rng.uniform(-100,100))
                                   for _ in range(16//n)]
                            raw=b''.join(x.to_bytes(n,'little') for x in lanes)
                            c.vreg[r][:]=tuple(int.from_bytes(raw[i:i+8],'little') for i in (0,8))
                        if k==0:c.vreg[1][:]=(pack(4)|(pack(9)<<fw) if fw==32 else pack(4),0xffffffffffffffff)
                        a=Context.from_buffer_copy(bytes(c));b=Context.from_buffer_copy(bytes(c))
                        libs[0].recomp_image_run_slice(C.byref(a));libs[1].recomp_image_run_slice(C.byref(b))
                        self.assertEqual(bytes(a),bytes(b),(off,fw,total,rd,k))
    def test_fused_rounding(self):
        forms=[];words=[]
        for fw in (32,64):
            for kind in range(4):
                for rd in (0,1,2,3):
                    word=0x1f020c20|((fw==64)<<22)|((kind&2)<<20)|((kind&1)<<15)|rd
                    self.assertEqual(decode(word,0).operands,
                        dict(rd=rd,rn=1,rm=2,ra=3,width=fw,kind=kind))
                    forms.append((len(words)*4,fw,kind,rd));words.extend((word,0xd65f03c0))
        self.assertNotEqual(decode(0x1fc20c20,0).op,'FP_FUSED')
        code,_=generate(image(words),roots=[x[0] for x in forms])
        code+='\nAPI int test_has_fma(void){return aot_fma_available();}\n'
        rng=random.Random(0x464d4133)
        def fraction(raw,fw):
            frac,bias=(23,127) if fw==32 else (52,1023)
            m=raw&((1<<frac)-1);e=(raw&((1<<(fw-1))-1))>>frac
            v=Fraction((1<<frac)|m)*Fraction(2)**(e-bias-frac) if e else Fraction(0)
            return -v if raw>>(fw-1) else v
        def rounded(v,fw,rm):
            # Inputs chosen so nonzero results are normal and finite.
            frac,bias=(23,127) if fw==32 else (52,1023)
            neg=v<0
            if not v:return (1<<(fw-1) if rm==2 else 0),0
            m=abs(v);e=m.numerator.bit_length()-m.denominator.bit_length()
            if m<Fraction(2)**e:e-=1
            q=m/Fraction(2)**(e-frac)
            i=q.numerator//q.denominator
            rem=q-i
            up=(rem>Fraction(1,2) or rem==Fraction(1,2) and i&1) if rm==0 else bool(rem) and ((rm==1 and not neg) or (rm==2 and neg))
            i+=int(bool(up))
            if i==(1<<(frac+1)):i>>=1;e+=1
            return (int(neg)<<(fw-1))|((e+bias)<<frac)|(i&((1<<frac)-1)),16 if rem else 0
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp)/'fma',cc,code,'fma.so')
                lib.recomp_image_set_base(0x10000)
                available=bool(lib.test_has_fma())
                for off,fw,kind,rd in forms:
                    frac,bias=(23,127) if fw==32 else (52,1023)
                    sign=1<<(fw-1);one=bias<<frac
                    # (1+ulp)*(1-ulp)-1 must retain the nonzero fused residual.
                    cases=[(one+1,one-2,one|sign),(one,one,one),(one|sign,one,one)]
                    cases.extend(tuple((rng.getrandbits(1)*sign)|((bias+rng.randrange(-20,21))<<frac)|rng.getrandbits(frac)
                                       for _ in range(3)) for _ in range(64))
                    for rm in range(4):
                        for a,b,z in cases:
                            c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
                            c.fpcr=rm<<22;c.fpsr=2;c.n=1;c.c=1
                            for reg,val in ((0,0x1234),(1,a),(2,b),(3,z)):c.vreg[reg][:]=(val,0x5678)
                            old=tuple(c.vreg[rd]);lib.recomp_image_run_slice(C.byref(c))
                            if not available:
                                self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),(2,0x10000+off,old,2));continue
                            x,y,w=[fraction(t,fw) for t in (a,b,z)]
                            v=w+x*y if kind==0 else w-x*y if kind==1 else -w-x*y if kind==2 else -w+x*y
                            want,flags=rounded(v,fw,rm)
                            self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr,c.n,c.c),
                                (0,0x10004+off,(want,0),2|flags,1,1),(fw,kind,rm,a,b,z))
                    c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
                    c.vreg[1][0]=1;c.vreg[2][0]=one;c.vreg[3][0]=one
                    old=tuple(c.vreg[rd]);lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd])),(2,0x10000+off,old))
if __name__=='__main__':unittest.main()
