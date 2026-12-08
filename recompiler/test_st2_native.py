# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image


class StoreInterleavedTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('gcc') or shutil.which('clang'),'requires a C compiler')
    def test_st2_memory_order_wraparound_and_writeback(self):
        cases=[]; words=[]
        for q in (0,1):
            for sz in range(4):
                for rt,rn,post,rm in ((0,1,False,0),(31,31,True,31),(31,1,True,1),(1,1,True,2)):
                    w=0x0c008000|(q<<30)|(int(post)<<23)|(rm<<16)|(sz<<10)|(rn<<5)|rt
                    d=decode(w,0)
                    if not q and sz==3:
                        self.assertEqual(d.op,'UNSUPPORTED',hex(w))
                        continue
                    self.assertEqual((d.op,d.flow,d.operands),('VSTRUCT','next',
                        dict(rt=rt,rn=rn,post=post,rm=rm,load=False,kind='st2',
                             bytes=8<<q,count=2,lane=1<<sz)))
                    cases.append((len(words)*4,rt,rn,post,rm,8<<q,1<<sz))
                    words.extend((w,0xd65f03c0))
        for w in (0x0c018800,0x0c408800,0x0c208800,0x0c008c00,0x0c000800):
            self.assertNotEqual(decode(w,0).operands.get('kind'),'st2',hex(w))
        code,g=generate(image(words),roots=[x[0] for x in cases])
        self.assertEqual(g['unsupported'],0)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-march=x86-64',
                                '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_guard_v2.argtypes=[C.c_uint]
                lib.recomp_image_set_base(0x10000)

                for off,rt,rn,post,rm,total,lane in cases:
                    pc=0x10000+off
                    raw=b'\xa5'*64;address=0x20010
                    s0=bytes(range(16));s1=bytes(range(0x70,0x80))
                    interleaved=b''.join(s0[i:i+lane]+s1[i:i+lane] for i in range(0,total,lane))

                    def context():
                        c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.x[rn]=address;c.x[2]=(1<<64)-7
                        c.vreg[rt][:]=struct.unpack('<2Q',s0)
                        c.vreg[(rt+1)&31][:]=struct.unpack('<2Q',s1)
                        c.n=1;c.c=1;c.fpsr=0x08000000
                        return c

                    def verify(c,fault):
                        delta=(2*total if rm==31 else address if rn==rm else -7) if post and not fault else 0
                        self.assertEqual((c.pc,c.halted,c.x[rn],c.n,c.z,c.c,c.v,c.fpsr),
                                         (pc if fault else pc+4,2 if fault else 0,address+delta,1,0,1,0,0x08000000))
                        self.assertEqual(struct.pack('<2Q',*c.vreg[rt]),s0)
                        self.assertEqual(struct.pack('<2Q',*c.vreg[(rt+1)&31]),s1)

                    for available in (0,lane,max(0,lane*3-1),2*total-1,2*total):
                        c=context();mem=(C.c_uint8*64).from_buffer_copy(raw)
                        c.mem=C.addressof(mem);c.mem_size=16+available;c.mem_base_vaddr=0x20000
                        lib.recomp_image_run_slice(C.byref(c))
                        completed=available//lane*lane
                        self.assertEqual(bytes(mem),raw[:16]+interleaved[:completed]+raw[16+completed:])
                        verify(c,available<2*total)

                    # The hosted path must preserve per-element accesses, including a fault
                    # reported by a callback, and may not write back or issue later stores.
                    lib.recomp_image_guard_v2(2)
                    load_type=C.CFUNCTYPE(U64,C.c_void_p,U64,C.c_uint32)
                    store_type=C.CFUNCTYPE(None,C.c_void_p,U64,C.c_uint32,U64)
                    class Host(C.Structure):
                        _fields_=[('user',C.c_void_p),('load',load_type),('store',store_type),
                                  ('excl_load',C.c_void_p),('excl_store',C.c_void_p),('clear_excl',C.c_void_p)]
                    for fail_at in (None,1):
                        c=context();events=[]
                        @load_type
                        def guard(user,where,size):
                            return ((1<<32)|words[off//4]) if where==pc and size==0 else 0
                        @store_type
                        def store(user,where,size,value):
                            events.append((where,size,(value&((1<<(8*size))-1)).to_bytes(size,'little')))
                            if len(events)-1==fail_at:c.halted=2
                        host=Host(None,guard,store,None,None,None);c.host_mem=C.addressof(host)
                        lib.recomp_image_run_slice(C.byref(c))
                        count=2*total//lane if fail_at is None else fail_at+1
                        self.assertEqual(events,[(address+i*lane,lane,interleaved[i*lane:(i+1)*lane])
                                                 for i in range(count)])
                        verify(c,fail_at is not None)
