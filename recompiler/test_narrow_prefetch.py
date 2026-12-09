# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from itertools import product
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from flow_decode import decode_for_cfg
from inspect_image import ImageError
from test_emit_c import Context,U64,image

BASE=0x10000
MASK=(1<<64)-1
CCS=[cc for cc in ('gcc','clang') if shutil.which(cc)]


def compiled(tmp,cc,code,scalar=False):
    p=Path(tmp)
    (p/'image.c').write_text(code)
    shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
    flags=['-DKART_AOT_SCALAR_VECTOR'] if scalar else []
    subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64',
                    '-shared','-fPIC',*flags,str(p/'image.c'),'-o',str(p/'image.so')],check=True)
    lib=C.CDLL(str(p/'image.so'))
    lib.recomp_image_set_base.argtypes=[U64]
    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
    lib.recomp_image_set_base(BASE)
    return lib


@unittest.skipUnless(CCS,'requires C compiler')
class NarrowPrefetchTests(unittest.TestCase):
    def test_saturating_round_narrow_native(self):
        words=[]; forms=[]
        for lane,upper,(rd,rn) in product((1,2,4),(False,True),((0,1),(1,1),(31,31))):
            for shift in range(1,8*lane+1):
                word=0x0f009c00|(upper<<30)|((16*lane-shift)<<16)|(rn<<5)|rd
                ins=decode(word,0)
                self.assertEqual((ins.op,ins.operands),
                                 ('VSQRSHRN',dict(rd=rd,rn=rn,lane=lane,shift=shift,upper=upper)))
                forms.append((len(words)*4,lane,upper,rd,rn,shift))
                words.extend((word,0xd65f03c0))
        for imm in (*range(8),*range(64,128)):
            self.assertNotEqual(decode(0x0f009c00|(imm<<16),0).op,'VSQRSHRN')
        self.assertNotEqual(decode(0x5f209c00,0).op,'VSQRSHRN')  # scalar, separate semantics
        code,g=generate(image(words),roots=[f[0] for f in forms])
        self.assertEqual(g['unsupported'],0)
        for cc,scalar in product(CCS,(False,True)):
            with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code,scalar)
                rng=random.Random(0x535152)
                for off,lane,upper,rd,rn,shift in forms:
                    bits=8*lane; count=8//lane
                    lo,hi=-(1<<(bits-1)),(1<<(bits-1))-1
                    wide_lo,wide_hi=-(1<<(2*bits-1)),(1<<(2*bits-1))-1
                    half=1<<(shift-1)
                    cases=[tuple([x]*count) for x in (wide_lo,wide_lo+1,wide_hi,wide_hi-1,0)]
                    around=[v*(1<<shift)-half+delta for v in (lo-1,lo,lo+1,-1,0,1,hi,hi+1)
                            for delta in (-1,0,1)]
                    around=[x for x in around if wide_lo<=x<=wide_hi]
                    cases += [tuple(around[(j+i)%len(around)] for i in range(count)) for j in range(len(around))]
                    cases += [tuple(rng.randint(wide_lo,wide_hi) for _ in range(count)) for _ in range(5)]
                    for i,items in enumerate(cases):
                        source=b''.join(x.to_bytes(2*lane,'little',signed=True) for x in items)
                        v=lambda a: tuple(int.from_bytes(a[j:j+8],'little') for j in (0,8))
                        dest=source if rd==rn else bytes(range(0x80,0x90))
                        c=Context();c.pc=BASE+off;c.chain_budget=1;c.pending_svc=MASK
                        c.vreg[rd][:]=v(dest);c.vreg[rn][:]=v(source)
                        c.fpsr=0x11|((i&1)<<27); c.fpcr=0x1800000; c.n=1;c.v=1;c.x[rd]=MASK
                        rounded=[(x+half)//(1<<shift) for x in items]
                        flags=c.fpsr|((1<<27) if any(not lo<=x<=hi for x in rounded) else 0)
                        packed=b''.join(min(hi,max(lo,x)).to_bytes(lane,'little',signed=True)
                                        for x in rounded)
                        expected=dest[:8]+packed if upper else packed+bytes(8)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual(tuple(c.vreg[rd]),v(expected),(lane,upper,shift,items))
                        if rd!=rn:self.assertEqual(tuple(c.vreg[rn]),v(source))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.fpsr,c.fpcr,c.n,c.z,c.c,c.v,c.x[rd]),
                                         (BASE+off+4,0,0,flags,0x1800000,1,0,0,1,MASK))

    def test_non_sp_prefetch_has_no_guest_data_access(self):
        words=[]
        for hint,rn,imm in product((0,3,16,19),(0,17,30),(0,4095)):
            word=0xf9800000|(imm<<10)|(rn<<5)|hint
            ins=decode(word,0)
            self.assertEqual((ins.op,ins.operands),('PRFM',dict(rn=rn,offset=8*imm,hint=hint)))
            words.extend((word,0xd65f03c0))
        for hint in range(32):
            for rn in (0,31):
                if hint in (0,3,16,19) and rn!=31:continue
                word=0xf9800000|(rn<<5)|hint
                self.assertEqual(decode(word,0).op,'UNSUPPORTED')
                if rn==31 and hint in (0,3,16,19):
                    self.assertEqual(decode_for_cfg(word,0).flow,'next')
                with self.assertRaises(ImageError):generate(image([word,0xd65f03c0]))
        code,g=generate(image(words),roots=list(range(0,len(words)*4,8)))
        self.assertEqual(g['unsupported'],0)
        load_t=C.CFUNCTYPE(U64,C.c_void_p,U64,C.c_uint32)
        store_t=C.CFUNCTYPE(None,C.c_void_p,U64,C.c_uint32,U64)
        class Host(C.Structure):
            _fields_=[('user',C.c_void_p),('load',load_t),('store',store_t),
                      ('excl_load',C.c_void_p),('excl_store',C.c_void_p),('clear_excl',C.c_void_p)]
        for cc in CCS:
            with tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                events=[]
                @load_t
                def load(user,addr,size):
                    if size==0 and BASE<=addr<BASE+len(words)*4:
                        return (1<<32)|words[(addr-BASE)//4]
                    events.append(('r',addr,size))
                    return 0
                @store_t
                def store(user,addr,size,value):
                    events.append(('w',addr,size))
                host=Host(None,load,store,None,None,None)
                for off,addr,hosted in product(range(0,len(words)*4,8),(0,MASK,0x123456789abcdef),(False,True)):
                    c=Context();c.pc=BASE+off;c.chain_budget=1;c.pending_svc=MASK
                    c.x[:]=[addr]*32
                    c.host_mem=C.addressof(host) if hosted else None
                    c.n=1;c.z=1;c.v=1;c.fpsr=0x8000010
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((list(c.x),c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                     ([addr]*32,BASE+off+4,0,0,1,1,0,1,0x8000010))
                self.assertEqual(events,[])
