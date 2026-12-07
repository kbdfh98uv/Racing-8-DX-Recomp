# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,U64,image
from test_native_performance import compile_source

class PairMemoryTests(unittest.TestCase):
    def test_native_pair_forms_and_faults(self):
        # Independent clang AArch64 assembler fixtures.
        for word,op,size,mode in ((0x69410440,'LDP',4,2),(0x69c10440,'LDP',4,3),
              (0x68c10440,'LDP',4,1),(0xa8410440,'LDP',8,0),(0x28010440,'STP',4,0),
              (0x2d410440,'VLDP',4,2),(0x6dc10440,'VLDP',8,3),(0xacc10440,'VLDP',16,1),
              (0xadbf07e0,'VSTP',16,3),(0xac410440,'VLDP',16,0),(0x6c010440,'VSTP',8,0)):
            d=decode(word,0)
            self.assertEqual((d.op,d.operands['bytes'],d.operands['mode']),(op,size,mode))
        for word in (0x68010440,0x2d410040,0xed410440):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
        words=[];forms=[]
        for vec in (False,True):
            for opc in range(3):
                for load in (False,True):
                    for mode in range(4):
                        if not vec and opc==1 and (not load or mode==0):continue
                        size=4<<opc if vec else 8 if opc==2 else 4
                        for rn in (2,31):
                            for imm in (-2,0,2):
                                word=(0x2c000000 if vec else 0x28000000)|(opc<<30)|(mode<<23)|(int(load)<<22)|((imm&127)<<15)|(1<<10)|(rn<<5)
                                d=decode(word,0)
                                self.assertEqual(d.op,('VLDP' if load else 'VSTP') if vec else ('LDP' if load else 'STP'))
                                forms.append((len(words)*4,vec,load,size,mode,rn,imm,not vec and opc==1))
                                words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        rng=random.Random(0x50414952)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'pairs.so')
                lib.recomp_image_set_base(0x10000)
                for off,vec,load,size,mode,rn,imm,sign in forms:
                    for fault in (False,True) if load else (False,):
                        raw=bytearray(rng.getrandbits(8) for _ in range(128))
                        if sign:raw[32:96]=b'\xff'*64
                        mem=(C.c_uint8*128).from_buffer_copy(raw)
                        c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
                        c.mem=C.addressof(mem);c.mem_base_vaddr=0x20000;c.mem_size=128
                        c.n=1;c.fpsr=0x10
                        addr=64+(0 if mode==1 else imm*size)
                        c.x[rn]=0x20040
                        c.x[0]=0x123456789abcdef0;c.x[1]=0xfedcba9876543210
                        c.vreg[0][:]=(0x123456789abcdef0,0xdeadbeefcafebabe)
                        c.vreg[1][:]=(0xfedcba9876543210,0x1122334455667788)
                        before=bytes(c)
                        if fault:c.mem_size=addr+2*size-1
                        lib.recomp_image_run_slice(C.byref(c))
                        if fault:
                            old=Context.from_buffer_copy(before)
                            self.assertEqual((c.halted,c.pc,c.x[rn],tuple(c.x[:2]),tuple(c.vreg[0]),tuple(c.vreg[1])),
                                (2,0x10000+off,old.x[rn],tuple(old.x[:2]),tuple(old.vreg[0]),tuple(old.vreg[1])))
                            self.assertEqual(bytes(mem),raw);continue
                        self.assertEqual((c.halted,c.pc,c.x[rn],c.n,c.fpsr),
                            (0,0x10004+off,0x20040+(imm*size if mode in (1,3) else 0),1,0x10))
                        if load:
                            for r in (0,1):
                                data=raw[addr+r*size:addr+(r+1)*size]
                                if vec:
                                    val=data.ljust(16,b'\0')
                                    self.assertEqual(tuple(c.vreg[r]),tuple(int.from_bytes(val[i:i+8],'little') for i in (0,8)))
                                else:self.assertEqual(c.x[r],int.from_bytes(data,'little',signed=sign)&((1<<64)-1))
                            self.assertEqual(bytes(mem),raw)
                        else:
                            old=Context.from_buffer_copy(before)
                            for r in (0,1):
                                val=(b''.join(int(x).to_bytes(8,'little') for x in old.vreg[r]) if vec
                                     else int(old.x[r]).to_bytes(8,'little'))
                                raw[addr+r*size:addr+(r+1)*size]=val[:size]
                            self.assertEqual(bytes(mem),raw)
if __name__=='__main__':unittest.main()
