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

def integer_fp_reference(n,width,rm):
    """Use exact integer distances to neighboring host-rounded candidates."""
    fmt,ufmt=('f','I') if width==32 else ('d','Q')
    mag=abs(n)
    candidate=struct.unpack('<'+ufmt,struct.pack('<'+fmt,float(mag)))[0]
    choices=[i for i in (candidate-1,candidate,candidate+1) if i>=0]
    # Compare the actual floating-point value for zero and its subnormal neighbor.
    def exact(i):return Fraction(struct.unpack('<'+fmt,struct.pack('<'+ufmt,i))[0])
    if rm==0:
        chosen=min(choices,key=lambda i:(abs(exact(i)-mag),i&1))
    elif (rm==1 and n>=0) or (rm==2 and n<0):
        chosen=min(i for i in choices if exact(i)>=mag)
    else:
        chosen=max(i for i in choices if exact(i)<=mag)
    return chosen|((n<0)<<(width-1)),16 if exact(chosen)!=mag else 0

class FpConversionRoundingTests(unittest.TestCase):
    def test_all_scalar_rounding_modes(self):
        bases=(0x1e200000,0x1e240000,0x1e280000,0x1e300000,0x1e380000)
        words=[];forms=[]
        for mode,base in enumerate(bases):
            for iw in (32,64):
                for fw in (32,64):
                    for signed in (False,True):
                        for rd in (0,31):
                            word=base|((not signed)<<16)|((iw==64)<<31)|((fw==64)<<22)|(1<<5)|rd
                            d=decode(word,0)
                            expected=dict(rd=rd,rn=1,width=iw,fp_width=fw,signed=signed)
                            if mode!=4:expected['rounding']=mode
                            self.assertEqual((d.op,d.operands),('FP_TO_INT' if mode==4 else 'FP_TO_INT_ROUND',expected))
                            forms.append((len(words)*4,mode,iw,fw,signed,rd));words.extend((word,0xd65f03c0))
        for base in bases:
            self.assertEqual(decode(base|0xc00000|0x20,0).op,'UNSUPPORTED')
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x46505654)
        def ref(raw,iw,fw,signed,mode):
            frac,eb,bias=(23,8,127) if fw==32 else (52,11,1023)
            neg=bool(raw>>(fw-1));m=raw&((1<<frac)-1);e=(raw>>frac)&((1<<eb)-1)
            lo,hi=(-(1<<(iw-1)),(1<<(iw-1))-1) if signed else (0,(1<<iw)-1)
            mask=(1<<iw)-1
            if e==(1<<eb)-1:return (0 if m else (lo if neg else hi)&mask),1
            mag=Fraction((1<<frac)|m)*Fraction(2)**(e-bias-frac) if e else Fraction(m)*Fraction(2)**(1-bias-frac)
            v=-mag if neg else mag
            floor=v.numerator//v.denominator
            ceil=-((-v.numerator)//v.denominator)
            if mode==0:r=round(v)
            elif mode==1:r=int(mag+Fraction(1,2))*(-1 if neg else 1)
            elif mode==2:r=ceil
            elif mode==3:r=floor
            else:r=int(v)
            if not lo<=r<=hi:return min(hi,max(lo,r))&mask,1
            return r&mask,16 if v!=r else 0
        values={}
        for fw in (32,64):
            frac,eb,bias=(23,8,127) if fw==32 else (52,11,1023)
            mask=(1<<fw)-1;sign=1<<(fw-1);inf=((1<<eb)-1)<<frac
            fmt='<f' if fw==32 else '<d'
            raw=lambda v:int.from_bytes(struct.pack(fmt,v),'little')
            cases={0,sign,1,2,3,sign|1,sign|2,sign|3,(1<<frac)-1,sign|((1<<frac)-1),inf,inf|1,inf|(1<<(frac-1)),inf|sign}
            for v in (.125,.25,.5,.75,1.5,2.5,3.5,2**31,2**32,2**63,2**64):
                for n in (-1,0,1):
                    x=(raw(v)+n)&mask;cases.update((x,x|sign))
            cases.update(rng.getrandbits(fw) for _ in range(256))
            values[fw]=sorted(cases)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,mode,iw,fw,signed,rd in forms:
                    for raw in values[fw]:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.x[rd]=0x123456789abcdef0;c.vreg[1][:]=(raw,0xaabb)
                        c.n=1;c.c=1;c.fpsr=0x08000002
                        c.fpcr=(raw&3)<<22
                        value,flags=ref(raw,iw,fw,signed,mode)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr,c.fpcr),
                            (0,0x10004+off,0x123456789abcdef0 if rd==31 else value,0x08000002|flags,(raw&3)<<22))
                        self.assertEqual((c.n,c.z,c.c,c.v,tuple(c.vreg[1])),(1,0,1,0,(raw,0xaabb)))
                    c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.fpcr=1<<24;c.x[rd]=123;c.fpsr=2
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.halted,c.pc,c.x[rd],c.fpsr),(2,0x10000+off,123,2))

    def test_scalar_simd_integer_to_fp_native(self):
        forms=[];words=[]
        for width in (32,64):
            for signed in (False,True):
                for rn,rd in ((1,0),(31,31),(31,0)):
                    word=(0x5e21d800 if signed else 0x7e21d800)|((width==64)<<22)|(rn<<5)|rd
                    d=decode(word,0)
                    self.assertEqual((d.op,d.operands),
                                     ('SIMD_INT_TO_FP',dict(rd=rd,rn=rn,width=width,signed=signed)))
                    forms.append((4*len(words),width,signed,rn,rd))
                    words.extend((word,0xd65f03c0))
        for word in (0x5e79d820,0x7e79d820,0x4e21d820,0x6e61d820):
            self.assertNotEqual(decode(word,0).op,'SIMD_INT_TO_FP')
        code,g=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(g['unsupported'],0)
        rng=random.Random(0x53435654)
        samples={}
        for width in (32,64):
            mask=(1<<width)-1
            vals={0,1,mask}
            for exp in (23,24,25,31,32,52,53,54,63,64):
                for delta in (-2049,-1025,-3,-2,-1,0,1,2,3,1025,2049):
                    val=(1<<exp)+delta
                    vals.update((val&mask,(-val)&mask))
            vals.update(rng.getrandbits(width) for _ in range(384))
            samples[width]=sorted(vals)

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,width,signed,rn,rd in forms:
                    fmt='<f' if width==32 else '<d'
                    flags=0x08000002
                    for raw in samples[width]:
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.vreg[rn][:]=((0x8877aa55<<32)|raw if width==32 else raw,0xdeadcafe)
                        src=tuple(c.vreg[rn]);c.x[31]=0x11223344;c.n=1;c.c=1;c.fpsr=flags
                        num=raw-(1<<width) if signed and raw>>(width-1) else raw
                        rm=raw&3;c.fpcr=rm<<22
                        expected,inexact=integer_fp_reference(num,width,rm)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                         (0,0x10004+off,(expected,0),flags|inexact))
                        self.assertEqual((c.x[31],c.n,c.z,c.c,c.v),(0x11223344,1,0,1,0))
                        if rd!=rn:self.assertEqual(tuple(c.vreg[rn]),src)
                    for mode in (1<<24,1<<25,1<<12):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.fpcr=mode;c.fpsr=flags;c.vreg[rn][:]=(0xffff,0x1234)
                        if rd!=rn:c.vreg[rd][:]=(0xaabb,0x3344)
                        prior=tuple(c.vreg[rd])
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                         (2,0x10000+off,prior,flags))

    def test_scalar_precision_conversion_native(self):
        forms=[];words=[]
        for widen in (False,True):
            for rn,rd in ((1,0),(31,31)):
                word=(0x1e22c000 if widen else 0x1e624000)|(rn<<5)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.operands),('FP_CVT_SD',dict(rd=rd,rn=rn,widen=widen)))
                forms.append((4*len(words),widen,rn,rd))
                words.extend((word,0xd65f03c0))
        for word in (0x1e23c020,0x1ee24020,0x1e63c020,0x1ee2c020):
            self.assertNotEqual(decode(word,0).op,'FP_CVT_SD')
        code,g=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(g['unsupported'],0)
        rng=random.Random(0x46435654)
        cases32={0,1,0x7fffff,0x800000,0x800001,0x7f7fffff,0x7f800000,
                 0x7f800001,0x7fbfffff,0x7fc00000,0x7fffffff}
        cases64={0,1,0x000fffffffffffff,0x0010000000000000,0x7fefffffffffffff,
                 0x7ff0000000000000,0x7ff0000000000001,0x7ff4000000000001,
                 0x7ff8000000000000,0x7fffffffffffffff}
        for pivot in (2.0**-150,2.0**-149,3*2.0**-150,2.0**-126,
                      2.0**-126-2.0**-150,1+2.0**-24,1+3*2.0**-24,
                      2.0**128-2.0**104,2.0**128-2.0**103,2.0**128):
            raw=int.from_bytes(struct.pack('<d',pivot),'little')
            cases64.update(raw+delta for delta in (-2,-1,0,1,2))
        for exp in (0,1,871,872,873,896,897,898,1023,1149,1150,1151,2046,2047):
            cases64.update((exp<<52)|rng.getrandbits(52) for _ in range(64))
        cases32.update(rng.getrandbits(31) for _ in range(1024))
        cases64.update(rng.getrandbits(63) for _ in range(1024))
        def reference(raw,widen):
            src_width,src_frac,src_eb=(32,23,8) if widen else (64,52,11)
            dst_width,dst_frac,dst_eb=(64,52,11) if widen else (32,23,8)
            sign=raw>>(src_width-1)
            frac=raw&((1<<src_frac)-1);exp=(raw>>src_frac)&((1<<src_eb)-1)
            if exp==(1<<src_eb)-1:
                value=(sign<<(dst_width-1))|(((1<<dst_eb)-1)<<dst_frac)
                if not frac:return value,0
                payload=frac<<(dst_frac-src_frac) if widen else frac>>(src_frac-dst_frac)
                return value|payload|(1<<(dst_frac-1)),0 if frac&(1<<(src_frac-1)) else 1
            src_fmt,dst_fmt=('<f','<d') if widen else ('<d','<f')
            value=struct.unpack(src_fmt,raw.to_bytes(src_width//8,'little'))[0]
            try:encoded=struct.pack(dst_fmt,value)
            except OverflowError:return (sign<<31)|0x7f800000,20
            decoded=struct.unpack(dst_fmt,encoded)[0]
            if value!=decoded:
                flags=20 if abs(decoded)==float('inf') else 24 if abs(value)<2.0**-126 else 16
            else:flags=0
            return int.from_bytes(encoded,'little'),flags

        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for off,widen,rn,rd in forms:
                    flags=0x08000002
                    for low in sorted(cases32 if widen else cases64):
                        for neg in (False,True):
                            raw=low|(int(neg)<<(31 if widen else 63))
                            c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                            c.vreg[rn][:]=(raw|((0x8877aa55<<32) if widen else 0),0xdeadcafe)
                            src=tuple(c.vreg[rn]);c.n=1;c.c=1;c.fpsr=flags
                            expected,extra=reference(raw,widen)
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                             (0,0x10004+off,(expected,0),flags|extra),
                                             (widen,hex(raw)))
                            if rn!=rd:self.assertEqual(tuple(c.vreg[rn]),src)
                            self.assertEqual((c.n,c.z,c.c,c.v),(1,0,1,0))
                    for mode in (2,1<<12,1<<22,1<<24,1<<25):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.fpcr=mode;c.fpsr=flags;c.vreg[rn][:]=(1,0x1234)
                        if rd!=rn:c.vreg[rd][:]=(0xaabb,0x3344)
                        before=tuple(c.vreg[rd])
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),
                                         (2,0x10000+off,before,flags))
if __name__=='__main__':unittest.main()
