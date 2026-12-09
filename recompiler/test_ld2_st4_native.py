# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from itertools import product
import shutil
import struct
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from flow_decode import decode_for_cfg
from test_emit_c import Context,U64,image
from test_narrow_prefetch import compiled

CCS=[cc for cc in ('gcc','clang') if shutil.which(cc)]
MASK=(1<<64)-1
LOAD=C.CFUNCTYPE(U64,C.c_void_p,U64,C.c_uint32)
STORE=C.CFUNCTYPE(None,C.c_void_p,U64,C.c_uint32,U64)


class Host(C.Structure):
    _fields_=[('user',C.c_void_p),('load',LOAD),('store',STORE),
              ('excl_load',C.c_void_p),('excl_store',C.c_void_p),('clear_excl',C.c_void_p)]


@unittest.skipUnless(CCS,'requires C compiler')
class InterleavedLoadStoreTests(unittest.TestCase):
    def test_generated_shapes_lane_order_and_fault_prefixes(self):
        words=[]; forms=[]
        for kind,q,sz,mode,rt in product(('ld2','st4'),(0,1),range(4),range(4),(0,31)):
            load=kind=='ld2'
            post=mode!=0
            rm=(0,31,2,1)[mode]
            total=8<<q; lane=1<<sz
            count=2 if load else 4
            word=(0x0c408000 if load else 0x0c000000)|(q<<30)|(post<<23)|(rm<<16)|(sz<<10)|(1<<5)|rt
            d=decode(word,0)
            if total<lane*2 and q==0:
                self.assertEqual(d.op,'UNSUPPORTED');continue
            self.assertEqual((d.op,d.operands),('VSTRUCT',dict(rt=rt,rn=1,post=post,rm=rm,
                             load=load,kind=kind,bytes=total,count=count,lane=lane)))
            forms.append((len(words)*4,kind,total,lane,count,mode,rt))
            words.extend((word,0xd65f03c0))
        for word in (0x0c418800,0x0c010800,0x0c408c00,0x0c000c00,0x0c400800):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
            self.assertEqual(decode_for_cfg(word,0).flow,'unsupported')
        for word in (0x4c408fe0,0x4cdf8fe0,0x0c000be0,0x0c820be0):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
            self.assertEqual(decode_for_cfg(word,0).flow,'next')
        code,g=generate(image(words),roots=[form[0] for form in forms])
        self.assertEqual(g['unsupported'],0)
        for cc in CCS:
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                for off,kind,total,lane,count,mode,rt in forms:
                    regs=[(rt+j)&31 for j in range(count)]
                    pc=0x10000+off; addr=0x20103
                    raw=bytes((i*17+9)&255 for i in range(total*count+32))
                    fresh={r:bytearray((i+41*j+72)&255 for i in range(16)) for j,r in enumerate(regs)}
                    order=[(r,i) for i in range(0,total,lane) for r in regs]
                    interleaved=b''.join(fresh[r][i:i+lane] for r,i in order)
                    is_load=kind=='ld2'
                    inc=(0,total*count,0x73,addr)[mode]

                    def context():
                        c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=MASK
                        c.x[1]=addr;c.x[2]=0x73;c.x[31]=0x8880;c.n=1;c.fpsr=0x8000010
                        for r in regs:c.vreg[r][:]=struct.unpack('<2Q',fresh[r])
                        return c

                    def verify(c,completed):
                        fault=completed<len(order)
                        expected={r:bytearray(v) for r,v in fresh.items()}
                        if is_load:
                            for j,(r,i) in enumerate(order[:completed]):
                                expected[r][i:i+lane]=raw[j*lane:(j+1)*lane]
                                if total==8:expected[r][8:]=bytes(8)
                        self.assertEqual((c.pc,c.halted,c.x[1],c.x[2],c.x[31],c.n,c.fpsr),
                                         (pc if fault else pc+4,2 if fault else 0,
                                          addr if fault else addr+inc,0x73,0x8880,1,0x8000010))
                        for r in regs:self.assertEqual(struct.pack('<2Q',*c.vreg[r]),expected[r])

                    lib.recomp_image_guard_v2(0)
                    for n in range(len(order)+1):
                        c=context();mem=(C.c_uint8*len(raw)).from_buffer_copy(raw)
                        c.mem=C.addressof(mem);c.mem_base_vaddr=addr;c.mem_size=n*lane
                        lib.recomp_image_run_slice(C.byref(c))
                        verify(c,n)
                        self.assertEqual(bytes(mem),raw if is_load else interleaved[:n*lane]+raw[n*lane:])

                    for fail in (0,1,len(order)-1,None):
                        lib.recomp_image_guard_v2(2)
                        c=context();seen=[]
                        @LOAD
                        def load_cb(user,where,size):
                            if size==0:
                                return ((1<<32)|words[off//4]) if where==pc else 0
                            seen.append(('r',where,size))
                            if len(seen)-1==fail:c.halted=2
                            return int.from_bytes(raw[where-addr:where-addr+size],'little')
                        @STORE
                        def store_cb(user,where,size,value):
                            seen.append(('w',where,size,(value&((1<<(size*8))-1)).to_bytes(size,'little')))
                            if len(seen)-1==fail:c.halted=2
                        h=Host(None,load_cb,store_cb,None,None,None);c.host_mem=C.addressof(h)
                        lib.recomp_image_run_slice(C.byref(c))
                        verify(c,len(order) if fail is None else fail)
                        n=len(order) if fail is None else fail+1
                        if is_load:self.assertEqual(seen,[('r',addr+j*lane,lane) for j in range(n)])
                        else:self.assertEqual(seen,[('w',addr+j*lane,lane,interleaved[j*lane:(j+1)*lane])
                                                    for j in range(n)])

    def test_fast_read_uses_one_ordinary_page_and_preserves_boundary_callback(self):
        words=[0x4c408c21,0xd65f03c0,0x0c408821,0xd65f03c0]
        code,_=generate(image(words),roots=[0,8])
        for cc in CCS:
            with tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code);lib.recomp_image_guard_v2(2)
                start=0x1000
                page=(C.c_uint8*4096)(*(i%251 for i in range(4096)))
                table=(U64*12)();table[4]=(C.addressof(page)-start)|1
                for pc,total,lane,addr,flags in ((0x10000,16,8,start+7,1),(0x10008,8,4,start+5,1),
                                                 (0x10000,16,8,0x1ff0,1),(0x10000,16,8,start+7,3)):
                    events=[]; table[4]=(C.addressof(page)-start)|flags
                    @LOAD
                    def load(user,where,size):
                        if size==0:return (1<<32)|words[(pc-0x10000)//4]
                        events.append((where,size))
                        return int.from_bytes(bytes((i%251 for i in range(where-start,where-start+size))),'little')
                    @STORE
                    def store(user,where,size,value):
                        self.fail('LD2 issued a store')
                    h=Host(None,load,store,None,None,None)
                    c=Context();c.pc=pc;c.chain_budget=1;c.pending_svc=MASK;c.x[1]=addr
                    c.host_mem=C.addressof(h);c.fm_table=C.addressof(table);c.fm_limit=0x3000
                    c.vreg[1][:]=(MASK,MASK);c.vreg[2][:]=(MASK,MASK)
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.pc,c.halted),(pc+4,0))
                    self.assertEqual(events,[(a,lane) for a in range(addr,addr+2*total,lane)
                                             if a+lane>0x2000 or flags!=1])
                    sequence=bytes((i%251 for i in range(addr-start,addr-start+2*total)))
                    for j in range(2):
                        data=b''.join(sequence[i:i+lane] for i in range(j*lane,2*total,2*lane))
                        self.assertEqual(struct.pack('<2Q',*c.vreg[1+j]),data.ljust(16,b'\0'))
