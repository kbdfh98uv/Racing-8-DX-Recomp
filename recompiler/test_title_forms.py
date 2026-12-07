# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import Context,image
from test_native_performance import compile_source

class TitleFormsTests(unittest.TestCase):
    def test_fmov_immediate(self):
        # Independently assembled Clang AArch64 fixtures.
        self.assertEqual(decode(0x1e2e1000,0).operands,dict(rd=0,width=32,bits=0x3f800000))
        self.assertEqual(decode(0x1e701001,0).operands,dict(rd=1,width=64,bits=0xc000000000000000))
        self.assertEqual(decode(0x1eee1000,0).op,'UNSUPPORTED')
        words=[];forms=[]
        for width in (32,64):
            for imm in range(256):
                rd=imm%32
                word=0x1e201000|((width==64)<<22)|(imm<<13)|rd
                d=decode(word,0)
                # Independent numerical formula for all exactly representable constants.
                exponent=((imm>>4)&3)+(-3 if imm&64 else 1)
                val=(-1 if imm&128 else 1)*(1+(imm&15)/16)*2.0**exponent
                bits=int.from_bytes(struct.pack('<f' if width==32 else '<d',val),'little')
                self.assertEqual((d.op,d.operands),('FMOV_IMM',dict(rd=rd,width=width,bits=bits)))
                forms.append((len(words)*4,rd,bits))
                words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'fmov.so')
                lib.recomp_image_set_base(0x10000)
                for off,rd,bits in forms:
                    c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                    c.vreg[rd][:]=(0xffffffffffffffff,0xffffffffffffffff)
                    c.n=1;c.c=1;c.fpcr=1<<22;c.fpsr=0x08000012
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((tuple(c.vreg[rd]),c.pc,c.halted,c.chain_budget,c.n,c.c,c.fpcr,c.fpsr),
                        ((bits,0),0x10004+off,0,0,1,1,1<<22,0x08000012))

    def test_vector_address_forms(self):
        fixtures=((0x3cdf0020,'VLDR',16,0),(0xfc1f8062,'VSTR',8,0),
                  (0x3cc104a4,'VLDR',16,1),(0xbc1fcfe6,'VSTR',4,3),
                  (0x3ce97907,'VLDR',16,2),(0xfc2cd96a,'VSTR',8,2),
                  (0x3c6f49cd,'VLDR',1,2),(0x7c72fa30,'VLDR',2,2))
        for word,op,size,mode in fixtures:
            d=decode(word,0)
            self.assertEqual((d.op,d.operands['bytes'],d.operands['mode']),(op,size,mode))
        for word in (0x7c800000,0x3c000800,0x3c200800):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
        words=[];forms=[]
        for size in (1,2,4,8,16):
            sz=0 if size==16 else size.bit_length()-1
            for load in (0,1):
                opc=load+2*(size==16)
                for rn in (0,31):
                    for mode in (0,1,3):
                        for offset in (-16,0,16):
                            word=0x3c000000|(sz<<30)|(opc<<22)|((offset&511)<<12)|(mode<<10)|(rn<<5)
                            forms.append((len(words)*4,word,size,load,rn,mode,offset,0))
                            words.extend((word,0xd65f03c0))
                    for option in (2,3,6,7):
                        for shift in (0,1):
                            word=0x3c200800|(sz<<30)|(opc<<22)|(2<<16)|(option<<13)|(shift<<12)|(rn<<5)
                            raw_index=2 if option in (2,3) else 0xfffffffffffffffe
                            offset=(2 if option in (2,3) else -2)*(size if shift else 1)
                            forms.append((len(words)*4,word,size,load,rn,2,offset,raw_index))
                            words.extend((word,0xd65f03c0))
        for _,word,size,load,rn,mode,_,_ in forms:
            d=decode(word,0)
            self.assertEqual((d.op,d.operands['bytes'],d.operands['rn'],d.operands['mode']),
                             ('VLDR' if load else 'VSTR',size,rn,mode))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'vecmem.so')
                lib.recomp_image_set_base(0x10000)
                for off,word,size,load,rn,mode,delta,index in forms:
                    for fault in (False,True) if load else (False,):
                        raw=bytes(range(128));mem=(C.c_uint8*128).from_buffer_copy(raw)
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.mem=C.addressof(mem);c.mem_base_vaddr=0x20000;c.mem_size=128
                        c.x[rn]=0x20040;c.x[2]=index
                        initial=(0x1122334455667788,0x99aabbccddeeff00)
                        c.vreg[0][:]=initial;c.n=1;c.fpsr=0x10
                        addr=64+(0 if mode==1 else delta)
                        if fault:c.mem_size=addr+size-1
                        lib.recomp_image_run_slice(C.byref(c))
                        if fault:
                            self.assertEqual((c.halted,c.pc,c.x[rn],tuple(c.vreg[0]),bytes(mem)),
                                (2,0x10000+off,0x20040,initial,raw));continue
                        self.assertEqual((c.halted,c.pc,c.x[rn],c.n,c.fpsr),
                            (0,0x10004+off,0x20040+(delta if mode in (1,3) else 0),1,0x10))
                        if load:
                            expected=raw[addr:addr+size].ljust(16,b'\0')
                            self.assertEqual(tuple(c.vreg[0]),struct.unpack('<QQ',expected))
                            self.assertEqual(bytes(mem),raw)
                        else:
                            expected=raw[:addr]+struct.pack('<QQ',*initial)[:size]+raw[addr+size:]
                            self.assertEqual(bytes(mem),expected)
                            self.assertEqual(tuple(c.vreg[0]),initial)

if __name__=='__main__':unittest.main()
