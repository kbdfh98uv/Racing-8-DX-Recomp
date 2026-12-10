# SPDX-License-Identifier: GPL-3.0-or-later
"""Exact rational oracle for FP32/64 arithmetic and Cortex-A57 FPCR modes."""
import ctypes as C
from fractions import Fraction
import math
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
from test_emit_c import Context, U64, image
from emit_c import generate


def layout(width):
    frac,bias=(23,127) if width==32 else (52,1023)
    return frac,bias,1<<(width-1),((bias*2+1)<<frac)


def rational(raw,width):
    f,b,s,_=layout(width)
    exp=(raw&~s)>>f; mant=raw&((1<<f)-1)
    v=Fraction(mant|((1<<f) if exp else 0))*Fraction(2)**((exp or 1)-b-f)
    return -v if raw&s else v


def round_value(value,width,rm,fz,zero_sign=0):
    f,b,s,inf=layout(width)
    if not value:return zero_sign,0
    sign=s if value<0 else 0; m=abs(value)
    e=m.numerator.bit_length()-m.denominator.bit_length()
    if m<Fraction(2)**e:e-=1
    tiny=e<1-b
    if tiny and fz:return sign,8
    q=m/Fraction(2)**(max(e,1-b)-f)
    n=q.numerator//q.denominator; rem=q-n
    up=(rem>Fraction(1,2) or rem==Fraction(1,2) and n&1) if rm==0 else bool(rem) and ((rm==1 and not sign) or (rm==2 and sign))
    n+=int(bool(up))
    if n==1<<(f+1):n>>=1;e+=1
    if e>b:
        to_inf=rm==0 or (rm==1 and not sign) or (rm==2 and sign)
        return sign|(inf if to_inf else inf-1),20
    encoded=n if tiny else ((e+b)<<f)|(n&((1<<f)-1))
    return sign|encoded,(16|(8 if tiny else 0)) if rem else 0


def reference(a,b,width,op,fpcr):
    f,bias,sign,inf=layout(width);q=1<<(f-1);rm=(fpcr>>22)&3;fz=bool(fpcr&(1<<24));dn=bool(fpcr&(1<<25));flags=0
    if op==4:b=0
    if fz:
        if 0<(a&~sign)<1<<f:a&=sign;flags|=128
        if 0<(b&~sign)<1<<f:b&=sign;flags|=128
    na,nb=(a&~sign)>inf,(b&~sign)>inf
    if na or nb:
        sn1,sn2=na and not a&q,nb and not b&q
        raw=a if sn1 or (not sn2 and na) else b
        return (inf|q if dn else raw|q),flags|int(sn1 or sn2)
    ax,bx=a&~sign,b&~sign;sa,sb=a&sign,b&sign
    if op==1:sb^=sign
    if op in (0,1):
        if ax==inf and bx==inf and sa!=sb:return inf|q,flags|1
        if ax==inf:return sa|inf,flags
        if bx==inf:return sb|inf,flags
        v=rational(a,width)+rational(b^(sign if op==1 else 0),width)
        zs=sa if not ax and not bx and sa==sb else sign if rm==2 else 0
    elif op==2:
        if (ax==inf and not bx) or (bx==inf and not ax):return inf|q,flags|1
        if ax==inf or bx==inf:return sa^sb|inf,flags
        v=rational(a,width)*rational(b,width);zs=sa^sb
    elif op==3:
        if (not ax and not bx) or (ax==inf and bx==inf):return inf|q,flags|1
        if ax==inf:return sa^sb|inf,flags
        if bx==inf:return sa^sb,flags
        if not bx:return sa^sb|inf,flags|2
        v=rational(a,width)/rational(b,width);zs=sa^sb
    else:
        if not ax:return a,flags
        if sa:return inf|q,flags|1
        if ax==inf:return inf,flags
        # IEEE sqrt is normal for every positive nonzero FP32/64 input.
        x=rational(a,width);fmt='f' if width==32 else 'd'
        center=int.from_bytes(struct.pack('<'+fmt,math.sqrt(float(x))),'little')
        vals=[(i,rational(i,width)) for i in (center-1,center,center+1)]
        lo,lv=max((i,v) for i,v in vals if v*v<=x)
        if lv*lv==x:return lo,flags
        hi,hv=min((i,v) for i,v in vals if v*v>x)
        midpoint=(lv+hv)/2
        up=rm==1 or rm==0 and (x>midpoint*midpoint or x==midpoint*midpoint and lo&1)
        return hi if up else lo,flags|16
    raw,extra=round_value(v,width,rm,fz,zs)
    return raw,flags|extra


class FpArithmeticModesTests(unittest.TestCase):
    def test_exact_rational_native_arithmetic(self):
        words=[];forms=[]
        for width in (32,64):
            for op,base in enumerate((0x1e222820,0x1e223820,0x1e220820,0x1e221820,0x1e21c020)):
                word=base|((width==64)<<22)
                forms.append((len(words)*4,width,op));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        code+='''\nAPI unsigned test_host_mode(GuestContext*c,unsigned mode){unsigned old=_mm_getcsr();_mm_setcsr(mode);recomp_image_run_slice(c);unsigned out=_mm_getcsr();_mm_setcsr(old);return out;}\n'''
        rng=random.Random(0x41524d46)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.test_host_mode.argtypes=[C.POINTER(Context),C.c_uint];lib.test_host_mode.restype=C.c_uint
                for off,width,op in forms:
                    frac,bias,sign,inf=layout(width);one=bias<<frac;normal=1<<frac
                    edges=[0,1,2,normal-1,normal,normal+1,one-1,one,one+1,one-(1<<frac),inf-1,inf,inf+1,inf+(1<<(frac-1))+42]
                    vals=[v|s for v in edges for s in (0,sign)]
                    pairs=[(a,b) for a in vals for b in vals] if op!=4 else [(a,0) for a in vals]
                    pairs.extend((rng.getrandbits(width),rng.getrandbits(width)) for _ in range(100))
                    for mode in range(16):
                        fpcr=mode<<22
                        for a,b in pairs:
                            c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                            c.fpcr=fpcr;c.fpsr=0x08000000;c.n=1;c.c=1
                            c.vreg[0][:]=(0x1234,0x5678);c.vreg[1][:]=(a,0xdead);c.vreg[2][:]=(b,0xbeef)
                            expected,flags=reference(a,b,width,op,fpcr)
                            self.assertEqual(lib.test_host_mode(C.byref(c),0x9fc4),0x9fc4)
                            self.assertEqual((c.halted,c.pc,tuple(c.vreg[0]),c.fpsr,c.n,c.c,c.fpcr),(0,0x10004+off,(expected,0),0x08000000|flags,1,1,fpcr),(width,op,fpcr,hex(a),hex(b)))
                            self.assertEqual((tuple(c.vreg[1]),tuple(c.vreg[2])),((a,0xdead),(b,0xbeef)))
                    c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1;c.fpcr=1<<8;c.vreg[0][:]=(1,2)
                    self.assertEqual(lib.test_host_mode(C.byref(c),0x9fc4),0x9fc4)
                    self.assertEqual((c.halted,c.pc,tuple(c.vreg[0]),c.fpsr),(2,0x10000+off,(1,2),0))
