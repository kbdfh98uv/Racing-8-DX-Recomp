# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import hashlib
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from inspect_image import ImageError
from test_emit_c import Context,U64,image
from test_run_bundle import fixture
from build_bundle import build
from run_bundle import Bundle,compile_runner

class LseTests(unittest.TestCase):
    def test_decode_and_callback(self):
        # Representative independently assembled words.
        self.assertEqual(decode(0xb8210062,0).operands,
                         dict(rt=2,rn=3,rs=1,bytes=4,kind=0,acquire=False,release=False))
        self.assertEqual(decode(0x88e1fc62,0).operands,
                         dict(rt=2,rn=3,rs=1,bytes=4,kind=9,acquire=True,release=True))
        forms=[];words=[]
        for size in range(4):
            for kind in range(10):
                for flags in range(4):
                    for rs,rt,rn in ((1,2,3),(31,2,31),(1,31,3),(3,3,3)):
                        base=0x08a07c00 if kind==9 else 0x38200000|(kind<<12)
                        word=base|(size<<30)|(rs<<16)|(rn<<5)|rt
                        if kind==9:word|=((flags&1)<<22)|((flags&2)<<14)
                        else:word|=((flags&1)<<23)|((flags&2)<<21)
                        d=decode(word,0)
                        af=flags&1 if kind==9 or rt!=31 else 0
                        self.assertEqual((d.op,d.operands),('LSE_CAS' if kind==9 else 'LSE_RMW',
                            dict(rt=rt,rn=rn,rs=rs,bytes=1<<size,kind=kind,acquire=bool(af),release=bool(flags&2))))
                        forms.append((len(words)*4,1<<size,kind,af|(flags&2),rs,rt,rn))
                        words.extend((word,0xd65f03c0))
        for kind in range(9,16):
            self.assertNotEqual(decode(0x38200000|(kind<<12),0).op,'LSE_RMW')
        with self.assertRaisesRegex(ImageError,'experimental atomic extension'):
            generate(image([0xb8210062,0xd65f03c0]),production_candidate=True)
        code,_=generate(image(words),roots=[x[0] for x in forms])
        rng=random.Random(0x4c5345)
        callback_type=C.CFUNCTYPE(C.c_uint,C.c_void_p,U64,C.c_uint32,C.c_uint32,C.c_uint32,U64,U64,C.POINTER(U64))
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                                str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_set_base(0x10000);lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                install=lib.kart_aot_experimental_lse_v1
                install.argtypes=[C.c_uint,C.c_void_p];install.restype=C.c_uint
                calls=[];state={'old':0,'ok':1}
                @callback_type
                def cb(user,addr,n,kind,flags,value,compare,out):
                    calls.append((user,addr,n,kind,flags,value,compare));out[0]=state['old']
                    return state['ok']
                prefix=(C.c_void_p*6)(0x1234,None,None,None,None,None)
                self.assertEqual(install(0,C.cast(cb,C.c_void_p)),0)
                c=Context();c.pc=0x10000;c.chain_budget=1;c.pending_svc=(1<<64)-1;c.host_mem=C.addressof(prefix);c.x[3]=0x2000
                lib.recomp_image_run_slice(C.byref(c));self.assertEqual((c.halted,c.pc,len(calls)),(2,0x10000,0))
                self.assertEqual(install(1,C.cast(cb,C.c_void_p)),1)
                for off,n,kind,flags,rs,rt,rn in forms:
                    for fault in (False,True):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.host_mem=C.addressof(prefix);c.n=1;c.c=1;c.fpsr=0x10
                        for i in range(32):c.x[i]=rng.getrandbits(64)
                        c.x[rn]=0x2000
                        before=list(c.x);mask=(1<<(n*8))-1
                        read=lambda r:0 if r==31 else before[r]&mask
                        state.update(old=rng.getrandbits(64),ok=0 if fault else 1)
                        calls.clear();lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual(calls,[(0x1234,0x2000,n,kind,flags,read(rt if kind==9 else rs),read(rs) if kind==9 else 0)])
                        dest=rs if kind==9 else rt
                        if not fault and dest!=31:before[dest]=state['old']&mask
                        self.assertEqual(list(c.x),before)
                        self.assertEqual((c.halted,c.pc,c.n,c.c,c.fpsr),(2 if fault else 0,0x10000+off+(0 if fault else 4),1,1,0x10))
                install(1,None);calls.clear();c.pc=0x10000;c.halted=0;c.chain_budget=1
                lib.recomp_image_run_slice(C.byref(c));self.assertEqual((c.halted,calls),(2,[]))

    def test_cooperative_runner_atomic_values(self):
        # Branch past MOD0, one LSE, RET. All operation classes get actual
        # memory effects checked against independent Python arithmetic.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            words=[0x14000002,0x1000,0xd65f03c0,0xd65f03c0]
            forms=[]
            for n in (1,2,4,8):
                for k in range(10):
                    size=n.bit_length()-1
                    word=(0x08a07c00 if k==9 else 0x38200000|(k<<12))|(size<<30)|(1<<16)|(3<<5)|2
                    forms.append((len(words)*4,n,k));words.extend((word,0xd65f03c0))
            raw=bytearray(fixture(tuple(words[:4])))
            text=struct.pack('<'+'I'*len(words),*words)
            raw[256:272]=text
            struct.pack_into('<I',raw,0x18,len(text));struct.pack_into('<I',raw,0x60,len(text))
            struct.pack_into('<I',raw,0x20,256+len(text));struct.pack_into('<I',raw,0x30,512+len(text))
            raw[0xa0:0xc0]=hashlib.sha256(text).digest()
            (src/'main').write_bytes(raw)
            build(src,root/'bundle',roots={'main':[x[0] for x in forms]})
            compile_runner(root/'runner.so');b=Bundle(src,root/'bundle',root/'runner.so')
            base=b.maps[0].bias;addr=base+0x2100;off=addr-b.base
            for pc,n,k in forms:
                bits=n*8;mask=(1<<bits)-1;sign=1<<(bits-1)
                for a,v in ((0,1),(mask,1),(sign,sign-1),(sign-1,sign),(mask,mask)):
                    b.memory[off:off+n]=a.to_bytes(n,'little')
                    for match in (False,True) if k==9 else (False,):
                        b.memory[off:off+n]=a.to_bytes(n,'little')
                        c=b.context(entry=base+pc,budget=2);c.x[3]=addr
                        c.x[1]=(a if match else a^1) if k==9 else v;c.x[2]=v
                        self.assertEqual(b.run(c),1)
                        s=lambda x:(x^sign)-sign
                        expected=[a+v,a&~v,a^v,a|v,max(a,v,key=s),min(a,v,key=s),
                                  max(a,v),min(a,v),v,v if match else a][k]&mask
                        self.assertEqual(int.from_bytes(b.memory[off:off+n],'little'),expected)
                        self.assertEqual(c.x[1 if k==9 else 2],a)
            pc,n,k=forms[-1]
            c=b.context(entry=base+pc,budget=2);c.x[3]=base+0x1080;c.x[1]=123
            self.assertEqual(b.run(c),3);self.assertEqual(c.x[1],123)

if __name__=='__main__':unittest.main()
