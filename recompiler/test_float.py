# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import struct
import tempfile
from pathlib import Path
import shutil
import subprocess
import unittest
from test_emit_c import Context,image,U64
from emit_c import generate
from aarch64 import decode

def bits(f):return struct.unpack('<Q',struct.pack('<d',f))[0]

class FloatingTests(unittest.TestCase):
    def test_scalar_decode(self):
        for word,op in [(0x1e222820,'FP_BINARY'),(0x1e622820,'FP_BINARY'),(0x1e223820,'FP_BINARY'),
                        (0x1e620820,'FP_BINARY'),(0x1e621820,'FP_BINARY'),(0x1e61c020,'FP_UNARY'),
                        (0x1e20c020,'FP_UNARY'),(0x1e614020,'FP_UNARY'),(0x1e622020,'FP_COMPARE'),
                        (0x1e222030,'FP_COMPARE'),(0x1e602028,'FP_COMPARE'),(0x1e620c20,'FP_SELECT')]:
            with self.subTest(word=hex(word)):self.assertEqual(decode(word,0).op,op)
    def test_native_scalar(self):
        # FADD, FDIV, FCMP as separately addressable compiled entries.
        code,_=generate(image([0x1e622820,0x1e621820,0x1e622020,0xd65f03c0]))
        for cc in (x for x in ('gcc','clang') if shutil.which(x)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                def step(off,a,b,fpcr=0):
                    c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                    c.vreg[1][0]=a;c.vreg[2][0]=b;c.vreg[0][1]=123;c.fpcr=fpcr
                    lib.recomp_image_run_slice(C.byref(c));return c
                c=step(0,bits(1.5),bits(2.25))
                self.assertEqual((c.vreg[0][0],c.vreg[0][1],c.fpsr,c.halted),(bits(3.75),0,0,0))
                c=step(4,bits(1.0),bits(0.0))
                self.assertEqual((c.vreg[0][0],c.fpsr,c.halted),(bits(float('inf')),2,0))
                c=step(4,bits(0.0),bits(0.0))
                self.assertEqual((c.vreg[0][0],c.fpsr),(0x7ff8000000000000,1))
                c=step(0,0x7ff0000000000042,bits(1.0))
                self.assertEqual((c.vreg[0][0],c.fpsr),(0x7ff8000000000042,1))
                c=step(8,bits(-1.0),bits(0.0))
                self.assertEqual((c.n,c.z,c.c,c.v),(1,0,0,0))
                c=step(8,bits(-0.0),bits(0.0))
                self.assertEqual((c.n,c.z,c.c,c.v),(0,1,1,0))
                for a,b,fpcr in [(1,bits(1.0),0),(bits(1.0),bits(1.0),1<<22)]:
                    c=step(0,a,b,fpcr)
                    self.assertEqual((c.pc,c.halted,c.vreg[0][1]),(0x10000,2,123))
    def test_vector_fp(self):
        words=(0x4e22d420,0x4ee2d420,0x2e22dc20,0x6e62fc20,0x6ea1f820)
        for word in words:self.assertIn(decode(word,0).op,('VFP_BINARY','VFP_SQRT'))
        code,_=generate(image([*words,0xd65f03c0]))
        def packed(a,b):
            return struct.unpack('<Q',struct.pack('<ff',a,b))[0]
        for cc in (x for x in ('gcc','clang') if shutil.which(x)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                def step(off,a,b):
                    c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                    c.vreg[0][:]=(123,456);c.vreg[1][:]=a;c.vreg[2][:]=b
                    lib.recomp_image_run_slice(C.byref(c));return c
                c=step(0,(packed(1,2),packed(3,4)),(packed(5,6),packed(7,8)))
                self.assertEqual(tuple(c.vreg[0]),(packed(6,8),packed(10,12)))
                c=step(4,(bits(6),bits(8)),(bits(2),bits(3)))
                self.assertEqual(tuple(c.vreg[0]),(bits(4),bits(5)))
                c=step(8,(packed(3,4),0),(packed(5,6),0))
                self.assertEqual(tuple(c.vreg[0]),(packed(15,24),0))
                c=step(12,(bits(1),bits(3)),(bits(0),bits(2)))
                self.assertEqual((tuple(c.vreg[0]),c.fpsr),((bits(float('inf')),bits(1.5)),2))
                c=step(16,(packed(4,9),packed(16,25)),(0,0))
                self.assertEqual(tuple(c.vreg[0]),(packed(2,3),packed(4,5)))
                c=step(0,(packed(1,2),1),(packed(3,4),packed(5,6)))
                self.assertEqual((tuple(c.vreg[0]),c.pc,c.halted,c.fpsr),((123,456),0x10000,2,0))
    def test_integer_to_float_native(self):
        import random
        from fractions import Fraction
        words=[];forms=[]
        for iw in (32,64):
            for fw in (32,64):
                for signed in (True,False):
                    for rn in (1,31):
                        word=0x1e220000|((iw==64)<<31)|((fw==64)<<22)|((not signed)<<16)|(rn<<5)
                        d=decode(word,0)
                        self.assertEqual(d.op,'INT_TO_FP')
                        self.assertEqual(d.operands,dict(rd=0,rn=rn,width=iw,fp_width=fw,signed=signed))
                        forms.append((len(words)*4,iw,fw,signed,rn))
                        words.extend((word,0xd65f03c0))
        self.assertEqual(decode(0x1ee20020,0).op,'UNSUPPORTED') # FP16
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x4e313030)
        values={0,1,(1<<64)-1}
        for i in range(1,64):
            values.update((1<<i)+delta for delta in (-2,-1,0,1,2))
        # Halfway and near-halfway values expose accidental double rounding.
        for frac in (23,52):
            for exp in range(frac+1,64):
                half=1<<(exp-frac-1)
                values.update((1<<exp)+half+d for d in (-1,0,1))
        values.update(rng.getrandbits(64) for _ in range(128))
        def reference(n,width):
            # Host double provides a nearby candidate only. Compare its
            # neighbors against the exact integer using rational distances.
            fmt='f' if width==32 else 'd';ufmt='I' if width==32 else 'Q'
            mag=abs(n)
            candidate=struct.unpack('<'+ufmt,struct.pack('<'+fmt,float(mag)))[0]
            choices=[i for i in (candidate-1,candidate,candidate+1) if i>=0]
            def val(i):return Fraction(struct.unpack('<'+fmt,struct.pack('<'+ufmt,i))[0])
            chosen=min(choices,key=lambda i:(abs(val(i)-mag),i&1))
            return chosen|((n<0)<<(width-1)),int(val(chosen)!=mag)<<4
        for cc in (x for x in ('gcc','clang') if shutil.which(x)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,iw,fw,signed,rn in forms:
                    for x in values:
                        c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                        c.x[1]=x;c.x[31]=x;c.vreg[0][:]=(123,456);c.fpsr=0x08000002
                        c.n=1;c.z=0;c.c=1;c.v=1
                        n=x&((1<<iw)-1) if rn==1 else 0
                        if signed and n>>(iw-1):n-=1<<iw
                        expected,flags=reference(n,fw)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((tuple(c.vreg[0]),c.fpsr,c.halted,c.pc,c.n,c.z,c.c,c.v),
                                         ((expected,0),0x08000002|flags,0,0x10000+off+4,1,0,1,1))
                    c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                    c.fpcr=1<<22;c.vreg[0][:]=(123,456);c.fpsr=2
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((tuple(c.vreg[0]),c.fpsr,c.halted,c.pc),((123,456),2,2,0x10000+off))

    def test_float_to_integer_native(self):
        import math,random
        words=[];forms=[]
        for iw in (32,64):
            for fw in (32,64):
                for signed in (True,False):
                    for rd in (0,31):
                        word=0x1e380020|((iw==64)<<31)|((fw==64)<<22)|((not signed)<<16)|rd
                        d=decode(word,0)
                        self.assertEqual(d.op,'FP_TO_INT')
                        self.assertEqual(d.operands,dict(rd=rd,rn=1,width=iw,fp_width=fw,signed=signed))
                        forms.append((len(words)*4,iw,fw,signed,rd))
                        words.extend((word,0xd65f03c0))
        self.assertEqual(decode(0x1ef80020,0).op,'UNSUPPORTED')
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x46435654)
        cases={}
        for fw in (32,64):
            fmt='f' if fw==32 else 'd';ufmt='I' if fw==32 else 'Q'
            frac=23 if fw==32 else 52;ebits=8 if fw==32 else 11
            vals={0,1<< (fw-1)}
            for v in (0.25,0.5,0.999,1,1.5,2.75,2**31,2**32,2**63,2**64):
                raw=struct.unpack('<'+ufmt,struct.pack('<'+fmt,v))[0]
                for x in (raw-1,raw,raw+1):vals.update((x,x|(1<<(fw-1))))
            exp=((1<<ebits)-1)<<frac
            vals.update((1,1<<(fw-1)|1,exp,exp|1,exp|(1<<(frac-1)),exp|(1<<(fw-1))))
            vals.update(rng.getrandbits(fw) for _ in range(400))
            cases[fw]=vals
        for cc in (x for x in ('gcc','clang') if shutil.which(x)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,iw,fw,signed,rd in forms:
                    fmt='f' if fw==32 else 'd';ufmt='I' if fw==32 else 'Q'
                    frac=23 if fw==32 else 52;ebits=8 if fw==32 else 11
                    lo=-(1<<(iw-1)) if signed else 0
                    hi=(1<<(iw-1))-1 if signed else (1<<iw)-1
                    for raw in cases[fw]:
                        c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                        c.x[0]=0x123456789abcdef0;c.x[31]=0x1111;c.fpsr=0x08000002
                        c.vreg[1][:]=(raw,0xdeadbeef);c.n=1;c.z=0;c.c=1;c.v=1
                        v=struct.unpack('<'+fmt,struct.pack('<'+ufmt,raw))[0]
                        denorm=(raw>>frac)&((1<<ebits)-1)==0 and raw&((1<<frac)-1)!=0
                        flag=0
                        if math.isnan(v):n=0;flag=1
                        elif math.isinf(v):n=lo if v<0 else hi;flag=1
                        else:
                            n=math.trunc(v)
                            if n<lo or n>hi:n=max(lo,min(hi,n));flag=1
                            elif n!=v:flag=16
                        expected=n&((1<<iw)-1) if rd==0 and not denorm else c.x[0]
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.x[0],c.x[31],tuple(c.vreg[1]),c.fpsr,c.halted,c.pc,c.n,c.z,c.c,c.v),
                                         (expected,0x1111,(raw,0xdeadbeef),0x08000002|(0 if denorm else flag),
                                          2 if denorm else 0,0x10000+off+(0 if denorm else 4),1,0,1,1))
                    c=Context();c.pc=0x10000+off;c.pending_svc=2**64-1;c.chain_budget=1
                    c.fpcr=1<<22;c.x[0]=123;c.fpsr=2
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.x[0],c.fpsr,c.halted,c.pc),(123,2,2,0x10000+off))

if __name__=='__main__':unittest.main()
