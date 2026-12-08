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

class TitleVectorTests(unittest.TestCase):
    def test_multiply_by_element(self):
        from cfg import coverage_summary,discover

        forms=[];words=[]
        for fw,total in ((32,4),(32,8),(32,16),(64,8),(64,16)):
            scalar=total==fw//8
            base=(0x5f809000 if scalar else 0x0f809000)|(int(total==16)<<30)|(int(fw==64)<<22)
            for index in range(128//fw):
                h,l=divmod(index,2) if fw==32 else (index,0)
                for rd,rn,rm in ((0,1,2),(1,1,2),(2,1,2),(31,31,31),(0,1,31)):
                    word=base|(h<<11)|(l<<21)|(rm<<16)|(rn<<5)|rd
                    ins=decode(word,0)
                    self.assertEqual(ins.op,'VFMUL_ELEMENT',hex(word))
                    self.assertEqual(ins.operands,dict(rd=rd,rn=rn,rm=rm,width=fw,bytes=total,index=index))
                    forms.append((len(words)*4,fw,total,index,rd,rn,rm))
                    words.extend((word,0xd65f03c0))
        for word in (0x0fc09000,0x4fe09000,0x5fe09000,0x4f009000,
                     0x5f009000,0x6f809000,0x7f809000):
            self.assertNotEqual(decode(word,0).op,'VFMUL_ELEMENT',hex(word))
        im=image(words);roots=[x[0] for x in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        code+='\nAPI int ref_mul(GuestContext*c,unsigned width){return aot_fp_binary(c,0,1,2,width,2);}\n'
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'fmul_element.so')
                lib.recomp_image_set_base(0x10000)
                lib.ref_mul.argtypes=[C.POINTER(Context),C.c_uint];lib.ref_mul.restype=C.c_int
                for off,fw,total,index,rd,rn,rm in forms:
                    lanes=128//fw;sz=fw//8;fraction=23 if fw==32 else 52
                    pack=lambda x:int.from_bytes(struct.pack('<f' if fw==32 else '<d',x),'little')
                    inf=pack(float('inf'));qnan=inf|(1<<(fraction-1))|7;snan=inf|9
                    cases=(
                        ([pack(i+2) for i in range(lanes)],[pack(-i-1) for i in range(lanes)],0),
                        ([pack(i+2) for i in range(lanes)],[1]*index+[pack(-2)]+[1]*(lanes-index-1),0),
                        ([qnan]*lanes,[snan]*lanes,0),
                        ([0]*lanes,[inf]*lanes,0),
                        ([pack(2)]*(lanes-1)+[1],[pack(3)]*lanes,0),
                        ([pack(2)]*lanes,[pack(3)]*index+[1]+[pack(3)]*(lanes-index-1),0),
                        ([inf-1]*lanes,[pack(2)]*lanes,0),
                        ([pack(1.5)]*lanes,[pack(2)]*lanes,1<<22),
                    )
                    def words_for(values):
                        raw=b''.join(v.to_bytes(sz,'little') for v in values).ljust(16,b'\0')
                        return struct.unpack('<QQ',raw)
                    for step,(lhs,rhs,fpcr) in enumerate(cases):
                        c=Context();c.pc=0x10000+off;c.x[30]=0x30000;c.chain_budget=2
                        c.pending_svc=(1<<64)-1;c.fpcr=fpcr;c.fpsr=0x08000002
                        c.n=1;c.z=0;c.c=1;c.v=1
                        c.vreg[rd][:]=(0x1020304050607080,0x8877665544332211)
                        c.vreg[rn][:]=words_for(lhs);c.vreg[rm][:]=words_for(rhs)
                        lhs=rhs if rn==rm else lhs
                        before=[tuple(v) for v in c.vreg]
                        ref=Context();ref.fpcr=fpcr;ref.fpsr=c.fpsr
                        values=[];ok=True
                        for lane in range(total//sz):
                            ref.vreg[1][0],ref.vreg[2][0]=lhs[lane],rhs[index]
                            ok=bool(lib.ref_mul(C.byref(ref),fw))
                            if not ok:break
                            values.append(ref.vreg[0][0])
                        orig_fpsr=c.fpsr
                        if ok:before[rd]=words_for(values)
                        if step==0:
                            expected=[pack((-lane-1 if rn==rm else lane+2)*(-index-1))
                                      for lane in range(total//sz)]
                            self.assertEqual(values,expected)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(off,step))
                        self.assertEqual((c.halted,c.pc,c.fpsr,c.fpcr,c.n,c.z,c.c,c.v),
                            (0 if ok else 2,0x30000 if ok else 0x10000+off,
                             ref.fpsr if ok else orig_fpsr,fpcr,1,0,1,1),(off,step))

    def test_fused_vector(self):
        fixtures=((0x0e22cc20,32,8,-1,False),(0x4ea2cc20,32,16,-1,True),
            (0x4e62cc20,64,16,-1,False),(0x4fb21820,32,16,3,False),
            (0x0f925820,32,8,2,True),(0x4fd21820,64,16,1,False),
            (0x5fb21820,32,4,3,False),(0x5fd25820,64,8,1,True))
        words=[];forms=[]
        for word,fw,total,index,sub in fixtures:
            for rd in (0,1,(word>>16)&31):
                word=(word&~31)|rd
                d=decode(word,0)
                self.assertEqual((d.op,d.operands['width'],d.operands['bytes'],
                    d.operands['index'],d.operands['subtract']),('VFP_FUSED',fw,total,index,sub))
                forms.append((len(words)*4,fw,total,index,sub,rd,d.operands['rm']))
                words.extend((word,0xd65f03c0))
        for word in (0x0e62cc20,0x4ff21820):
            self.assertNotEqual(decode(word,0).op,'VFP_FUSED')
        code,_=generate(image(words),roots=[x[0] for x in forms])
        code+='\nAPI int test_has_fma(void){return aot_fma_available();}\n'
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'fused.so')
                lib.recomp_image_set_base(0x10000)
                for off,fw,total,index,sub,rd,rm in forms:
                    lane=fw//8;fmt='<f' if fw==32 else '<d'
                    def pack(xs):return b''.join(struct.pack(fmt,x) for x in xs).ljust(16,b'\0')
                    for bad in (False,True):
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.n=1;c.fpsr=2
                        for r,vs in ((0,[10,20,30,40]),(1,[2,3,4,5]),(rm,[5,7,9,11])):
                            raw=pack(vs[:16//lane]);c.vreg[r][:]=struct.unpack('<QQ',raw)
                        if bad:c.vreg[1][0]=1
                        original=tuple(c.vreg[rd])
                        def lanes(r):
                            raw=struct.pack('<QQ',*c.vreg[r])
                            return [struct.unpack(fmt,raw[i:i+lane])[0] for i in range(0,16,lane)]
                        a,b,z=lanes(1),lanes(rm),lanes(rd)
                        lib.recomp_image_run_slice(C.byref(c))
                        if bad or not lib.test_has_fma():
                            self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.fpsr),(2,0x10000+off,original,2))
                        else:
                            want=pack([z[i]+(-1 if sub else 1)*a[i]*b[i if index<0 else index] for i in range(total//lane)])
                            self.assertEqual((c.halted,c.pc,tuple(c.vreg[rd]),c.n,c.fpsr),
                                (0,0x10004+off,struct.unpack('<QQ',want),1,2))

    def test_structure_memory(self):
        # Independently assembled Clang fixtures; include register wrapping.
        fixtures=((0x4d401c20,'lane',1,15,False,0),(0x4ddf5820,'lane',2,7,True,2),
            (0x4dc29020,'lane',4,3,True,4),(0x4d9f87e0,'lane',8,1,True,8),
            (0x4c407020,'list',16,1,False,0),(0x4cdfa420,'list',16,2,True,32),
            (0x4cc2683f,'list',16,3,True,4),(0x4c002c3f,'list',16,4,False,0),
            (0x0c407c20,'list',8,1,False,0),(0x4ddfc820,'replicate',4,16,True,4),
            (0x4dc2cc20,'replicate',8,16,True,4))
        words=[];forms=[]
        for word,kind,size,aux,post,delta in fixtures:
            for load in (False,True) if kind!='replicate' else (True,):
                word=(word&~(1<<22))|(load<<22)
                d=decode(word,0);o=d.operands
                self.assertEqual((d.op,o['kind'],o['bytes'],o['post'],o['load']),('VSTRUCT',kind,size,post,load))
                self.assertEqual(o[{'lane':'index','list':'count','replicate':'total'}[kind]],aux)
                forms.append((len(words)*4,o,delta));words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[x[0] for x in forms])
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'struct.so');lib.recomp_image_set_base(0x10000)
                for off,o,delta in forms:
                    size=o['bytes'];kind=o['kind'];count=o.get('count',1);rn=o['rn'];rt=o['rt']
                    delta=4 if o['post'] and o['rm']==2 else delta
                    for fault in (False,True) if o['load'] else (False,):
                        raw=bytes(range(128));mem=(C.c_uint8*128).from_buffer_copy(raw)
                        c=Context();c.pc=0x10000+off;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.mem=C.addressof(mem);c.mem_size=128;c.mem_base_vaddr=0x20000
                        c.x[rn]=0x20010;c.x[2]=4;c.n=1;c.fpsr=2
                        for r in range(32):c.vreg[r][:]=(r+0x1234567890,r+0xfedcba9876)
                        old=[struct.pack('<QQ',*v) for v in c.vreg]
                        want=old[:];expected=bytearray(raw)
                        if fault:c.mem_size=16+size*count-1
                        elif kind=='list':
                            for i in range(count):
                                r=(rt+i)&31;addr=16+i*size
                                if o['load']:want[r]=raw[addr:addr+size].ljust(16,b'\0')
                                else:expected[addr:addr+size]=old[r][:size]
                        elif kind=='lane':
                            idx=o['index']*size
                            if o['load']:want[rt]=old[rt][:idx]+raw[16:16+size]+old[rt][idx+size:]
                            else:expected[16:16+size]=old[rt][idx:idx+size]
                        else:want[rt]=(raw[16:16+size]*(o['total']//size)).ljust(16,b'\0')
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.halted,c.pc,c.x[rn],c.n,c.fpsr),
                            (2 if fault else 0,0x10000+off+(0 if fault else 4),0x20010+(0 if fault else delta),1,2))
                        self.assertEqual([struct.pack('<QQ',*v) for v in c.vreg],want)
                        self.assertEqual(bytes(mem),expected)

if __name__=='__main__':unittest.main()
