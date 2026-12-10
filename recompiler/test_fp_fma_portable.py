# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import random
import shutil
import tempfile
import unittest
from test_fp_arith_modes import layout, rational, round_value
from test_native_performance import compile_source
from test_emit_c import Context, image, U64
from emit_c import generate


def fused_reference(a,b,z,width,fpcr):
    f,bias,sign,inf=layout(width);q=1<<(f-1);rm=(fpcr>>22)&3;fz=bool(fpcr&(1<<24));dn=bool(fpcr&(1<<25));flags=0
    inputs=[z,a,b]
    if fz:
        for i,x in enumerate(inputs):
            if 0<(x&~sign)<1<<f:inputs[i]=x&sign;flags|=128
    z,a,b=inputs;am,bm,zm=a&~sign,b&~sign,z&~sign
    invalid_product=(am==inf and not bm) or (bm==inf and not am)
    for x in inputs:
        if (x&~sign)>inf and not x&q:return (inf|q if dn else x|q),flags|1
    if zm>inf and invalid_product:return inf|q,flags|1
    for x in inputs:
        if (x&~sign)>inf:return (inf|q if dn else x),flags
    ps=(a^b)&sign;zs=z&sign
    pi=am==inf or bm==inf
    if invalid_product or (pi and zm==inf and ps!=zs):return inf|q,flags|1
    if pi:return ps|inf,flags
    if zm==inf:return z,flags
    v=rational(a,width)*rational(b,width)+rational(z,width)
    zero_sign=ps if not zm and (not am or not bm) and ps==zs else sign if rm==2 else 0
    raw,extra=round_value(v,width,rm,fz,zero_sign)
    return raw,flags|extra


class PortableFmaTests(unittest.TestCase):
    def test_full_fused_semantics_hardware_and_portable(self):
        words=[];forms=[]
        for width in (32,64):
            for kind in range(4):
                word=0x1f020c20|((width==64)<<22)|((kind&2)<<20)|((kind&1)<<15)
                forms.append((len(words)*4,width,kind));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms]);rng=random.Random(0x464d4134)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);libs=[compile_source(p/'normal',cc,code,'normal.so'),compile_source(p/'portable',cc,code,'portable.so',('-DKART_AOT_PORTABLE_FMA',))]
                for lib in libs:lib.recomp_image_set_base(0x10000)
                for off,width,kind in forms:
                    f,bias,sign,inf=layout(width);one=bias<<f;tiny=1<<f
                    edge=[0,1,tiny-1,tiny,tiny+1,one-1,one,one+1,inf-1,inf,inf+1,inf+(1<<(f-1))+9]
                    edge=[x|s for x in edge for s in (0,sign)]
                    cases=[(a,b,z) for a in edge for b in edge for z in (0,one,one|sign,inf,inf+(1<<(f-1))+9)]
                    cases.extend((rng.getrandbits(width),rng.getrandbits(width),rng.getrandbits(width)) for _ in range(300))
                    cases.extend([(one+1,one-2,one|sign),(tiny,tiny,0),(tiny,one-1,tiny|sign),(inf-1,one+1,inf-1|sign)])
                    for index,(a,b,z) in enumerate(cases):
                        # Cycle modes for the large edge matrix; test every mode on cancellation cases.
                        modes=range(16) if index>=len(cases)-4 else (index%16,)
                        for mode in modes:
                            fpcr=mode<<22;c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1;c.fpcr=fpcr;c.fpsr=0x08000002;c.n=1;c.c=1
                            for r,v in ((1,a),(2,b),(3,z)):c.vreg[r][:]=(v,0xdead)
                            if bool(kind&1)!=bool(kind&2):a2=a^sign
                            else:a2=a
                            z2=z^sign if kind&2 else z
                            expected,flags=fused_reference(a2,b,z2,width,fpcr)
                            for lib in libs:
                                x=Context.from_buffer_copy(bytes(c));lib.recomp_image_run_slice(C.byref(x))
                                self.assertEqual((x.halted,x.pc,tuple(x.vreg[0]),x.fpsr,x.n,x.c,x.fpcr),(0,0x10004+off,(expected,0),0x08000002|flags,1,1,fpcr),(width,kind,fpcr,hex(a),hex(b),hex(z)))
