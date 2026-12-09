# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import random
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from inspect_image import Image,Segment
from test_emit_c import Context,U64,image

def compile_source(p,cc,code,name,flags=()):
    p.mkdir(exist_ok=True)
    (p/'image.c').write_text(code)
    shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
    libpath=p/name
    subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',*flags,str(p/'image.c'),'-o',str(libpath)],check=True)
    lib=C.CDLL(str(libpath))
    lib.recomp_image_set_base.argtypes=[U64]
    lib.recomp_image_lookup.argtypes=[U64];lib.recomp_image_lookup.restype=C.c_void_p
    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
    return lib

class NativePerformanceTests(unittest.TestCase):
    def test_compact_dispatch_and_abi(self):
        # Two runs with a large unmapped gap; third entirely fragmented case
        # must keep the sparse table rather than allocating across holes.
        first=[0x91000400]*15+[0xd65f03c0]
        second=[0x91000800]*15+[0xd65f03c0]
        raw1=struct.pack('<16I',*first);raw2=struct.pack('<16I',*second)
        far=0x100000020
        im=Image('ELF64',0,[Segment('text',0,raw1,len(raw1),'rx'),
                            Segment('other',far,raw2,len(raw2),'rx')])
        roots=[far]
        old,_=generate(im,roots=roots,compact_dispatch=False)
        new,_=generate(im,roots=roots)
        self.assertIn('static const PcRun pc_runs[]',new)
        self.assertNotIn('static const Entry entries[]',new)
        self.assertEqual(new,generate(im,roots=roots)[0])
        sparse=Image('ELF64',0,[Segment('text',0,b''.join(struct.pack('<II',0xd65f03c0,0xffffffff) for _ in range(16)),128,'rx')])
        self.assertIn('static const Entry entries[]',generate(sparse,roots=list(range(0,128,8)))[0])
        # Bounded verifier needs a contiguous byte buffer; separate dense case.
        dense=image(first+second);dense_code,_=generate(dense,roots=[64],production_candidate=True)
        self.assertIn('static const PcRun pc_runs[]',dense_code)
        # Candidate build is compiled as well, and its negotiation is exercised.
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'old',cc,old,'old.so'),compile_source(p/'new',cc,new,'new.so')]
                for lib in libs:
                    for base in (0x10000,0x20003,0x30000):
                        lib.recomp_image_set_base(base)
                        for off in (-4,0,1,4,60,64,0x100000000,far-4,far,far+4,far+60,far+64):
                            valid=(base+off)%4==0 and off%4==0 and (0<=off<64 or far<=off<far+64)
                            self.assertEqual(bool(lib.recomp_image_lookup(base+off)),valid,(base,off))
                    for off in (0,4,60,far,far+4,far+60):
                        for budget in (1,2,8,32):
                            c=Context();c.pc=0x30000+off;c.x[0]=11;c.x[30]=0x70000
                            c.pending_svc=(1<<64)-1;c.chain_budget=budget
                            lib.recomp_image_run_slice(C.byref(c))
                            count=min(budget,(64-(off if off<far else off-far))//4-1)
                            self.assertEqual(c.x[0],11+count*(1 if off<far else 2))
                            self.assertFalse(c.halted)
                lib=compile_source(p/'candidate',cc,dense_code,'candidate.so')
                lib.recomp_image_set_base(0x10000)
                self.assertFalse(lib.recomp_image_lookup(0x10000))
                lib.recomp_image_guard_gen_v1.argtypes=[C.c_uint,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.c_void_p)]
                lib.recomp_image_guard_gen_v1.restype=C.c_void_p
                lo=U64();end=U64();base_ptr=C.c_void_p()
                self.assertTrue(lib.recomp_image_guard_gen_v1(2,C.byref(lo),C.byref(end),C.byref(base_ptr)))
                self.assertEqual((lo.value,end.value),(0,128))
                lib.recomp_image_fastmem_v1.argtypes=[C.c_uint,C.c_uint,U64,C.c_uint,C.c_uint]
                self.assertEqual(lib.recomp_image_fastmem_v1(12,5,(1<<64)-4,872,880),1)
                lib.recomp_image_guard_v2(2)
                self.assertTrue(lib.recomp_image_lookup(0x1007c))
                self.assertFalse(lib.recomp_image_lookup(0x10080))
                verify=lib.kart_aot_experimental_verify_v1
                verify.argtypes=[C.c_void_p,U64,U64]
                buf=C.create_string_buffer(raw1+raw2)
                self.assertTrue(verify(buf,0,128));self.assertFalse(verify(buf,0,127))
                buf[64]=bytes([buf[64][0]^1]);self.assertFalse(verify(buf,0,128))

    def test_dispatch_table_width_and_address_boundary(self):
        # Build genuine native libraries around the last aligned u32 offset.
        # Two-instruction runs favor sparse storage, while a single dense run
        # favors split storage. Also cover the address that cannot be narrowed.
        nop,ret,unused=0xd503201f,0xd65f03c0,0xffffffff
        layouts=((0xffffffbc,[nop,ret,unused]*5+[nop,ret],
                  [0,12,24,36,48,60],16,16*12,False),
                 (0xffffffc0,[nop]*15+[ret],[0],12,12*16+12,True),
                 (0x100000000,[ret,unused]*7+[ret],list(range(0,64,8)),24,24*8,False))
        for start,words,offsets,row_bytes,table_bytes,split in layouts:
            raw=struct.pack('<'+'I'*len(words),*words)
            im=Image('ELF64',start,[Segment('text',start,raw,len(raw),'rx')])
            code,graph=generate(im,roots=[start+off for off in offsets])
            legacy,_=generate(im,roots=[start+off for off in offsets],compact_dispatch=False)
            known={i['pc']-start for i in graph['instructions']}
            end=start+max(known)+4
            self.assertEqual('static const PcRun pc_runs[]' in code,split)
            expr='sizeof(pc_runs)+sizeof(entry_functions)+sizeof(entry_words)' if split else 'sizeof(entries)'
            kind='PcRun' if split else 'Entry'
            code+=f'API size_t test_metadata_bytes(void){{return {expr};}}\n'
            code+=f'API size_t test_row_bytes(void){{return sizeof({kind});}}\n'
            for cc in ('gcc','clang'):
                if not shutil.which(cc):continue
                with self.subTest(cc=cc,start=start),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp)
                    libs=[compile_source(p/'new',cc,code,'new.so'),
                          compile_source(p/'old',cc,legacy,'old.so')]
                    for function,expected in ((libs[0].test_row_bytes,row_bytes),
                                              (libs[0].test_metadata_bytes,table_bytes)):
                        function.restype=C.c_size_t
                        self.assertEqual(function(),expected)
                    for lib in libs:
                        buf=C.create_string_buffer(raw)
                        verify=lib.kart_aot_experimental_verify_v1
                        verify.argtypes=[C.c_void_p,U64,U64]
                        self.assertTrue(verify(buf,start,len(raw)))
                        self.assertFalse(verify(buf,start,len(raw)-1))
                        buf[max(known)+3]=b'\x00'
                        self.assertFalse(verify(buf,start,len(raw)))
                        guard=lib.recomp_image_guard_gen_v1
                        guard.argtypes=[C.c_uint,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.c_void_p)]
                        guard.restype=C.c_void_p
                        for base in (0x7000,0x200000000):
                            lib.recomp_image_set_base(base)
                            for off in range(-4,len(raw)+5):
                                self.assertEqual(bool(lib.recomp_image_lookup(base+start+off)),off in known,(base,off))
                            for pc in (base-4,base+start+(1<<32),base+start-(1<<32)):
                                if pc>=0:self.assertFalse(lib.recomp_image_lookup(pc))
                            c=Context();c.pc=base+end-4;c.x[30]=0x4000
                            c.chain_budget=1;c.pending_svc=(1<<64)-1
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual((c.pc,c.chain_budget,c.halted),(0x4000,0,0))
                        lo=U64();hi=U64();ptr=C.c_void_p()
                        self.assertTrue(guard(2,C.byref(lo),C.byref(hi),C.byref(ptr)))
                        self.assertEqual((lo.value,hi.value),(start,end))

    def test_vector_compare_zero_native(self):
        from cfg import coverage_summary,discover
        forms=[];words=[]
        for key,kind in ((0x0e209800,'CMEQ'),(0x0e208800,'CMGT'),(0x2e208800,'CMGE'),
                         (0x0e20a800,'CMLT'),(0x2e209800,'CMLE')):
            for q in (0,1):
                for s in range(4):
                    for rd,rn in ((0,1),(1,1),(31,31)):
                        word=key|(q<<30)|(s<<22)|(rn<<5)|rd
                        decoded=decode(word,0)
                        if s==3 and not q:
                            self.assertEqual(decoded.op,'UNSUPPORTED')
                            continue
                        self.assertEqual(decoded.op,'VCMP_ZERO')
                        self.assertEqual(decoded.operands,dict(rd=rd,rn=rn,bytes=8<<q,lane=1<<s,kind=kind))
                        forms.append((len(words)*4,kind,8<<q,1<<s,rd,rn))
                        words.extend((word,0xd65f03c0))
        im=image(words);roots=[f[0] for f in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x434d5030)
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'default',cc,code,'default.so'),
                      compile_source(p/'scalar',cc,code,'scalar.so',('-DKART_AOT_SCALAR_VECTOR',))]
                for lib in libs:lib.recomp_image_set_base(0x10000)
                for off,kind,total,lane,rd,rn in forms:
                    bits=8*lane;mask=(1<<bits)-1;sign=1<<(bits-1);size=16//lane
                    fixed=(0,1,sign-1,sign,mask)
                    cases=[[fixed[(i+k)%len(fixed)] for i in range(size)] for k in range(5)]
                    cases += [[rng.getrandbits(bits) for _ in range(size)] for _ in range(24)]
                    for values in cases:
                        payload=sum(x<<(bits*i) for i,x in enumerate(values))
                        expected=0
                        for i,x in enumerate(values[:total//lane]):
                            v=x-(1<<bits) if x&sign else x
                            yes={'CMEQ':v==0,'CMGT':v>0,'CMGE':v>=0,'CMLT':v<0,'CMLE':v<=0}[kind]
                            if yes:expected|=mask<<(i*bits)
                        for lib in libs:
                            c=Context();c.pc=0x10000+off;c.x[30]=0x30000
                            c.chain_budget=2;c.pending_svc=(1<<64)-1
                            c.n=1;c.z=1;c.c=0;c.v=1;c.fpsr=0x08000010
                            c.vreg[rd][0]=c.vreg[rd][1]=(1<<64)-1
                            c.vreg[rn][0]=payload&((1<<64)-1);c.vreg[rn][1]=payload>>64
                            before=[tuple(v) for v in c.vreg]
                            before[rd]=(expected&((1<<64)-1),expected>>64)
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual([tuple(v) for v in c.vreg],before,(kind,total,lane,rd,rn))
                            self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                             (0x30000,0,0,1,1,0,1,0x08000010))

    def test_sse2_and_scalar_equivalence(self):
        # All relevant legal forms with destination/source aliasing. Compare
        # every register, PC, budget, NZCV and sticky FPSR, not just lane zero.
        enc=[0x0e208400,0x2e208400,0x0e209c00,0x0e209400,0x2e209400,
             0x0e200c00,0x2e200c00,0x0e202c00,0x2e202c00,
             0x0e206400,0x0e206c00,0x2e206400,0x2e206c00,
             0x2e208c00,0x0e203400,0x0e203c00,0x2e203400,0x2e203c00,0x0e208c00]
        words=[];offsets=[]
        for base in enc:
            for q in (0,1):
                for sz in range(4):
                    for rd in (0,1,2):
                        word=base|(q<<30)|(sz<<22)|(1<<5)|(2<<16)|rd
                        d=decode(word,0)
                        if d.op not in ('VINT','VMAC','VSAT','VMINMAX','VCMP'):continue
                        offsets.append(len(words)*4);words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=offsets)
        rng=random.Random(0x4e313030)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'scalar',cc,code,'scalar.so',('-DKART_AOT_SCALAR_VECTOR',)),
                      compile_source(p/'sse2',cc,code,'sse2.so')]
                for lib in libs:lib.recomp_image_set_base(0x10000)
                for off in offsets:
                    for k in range(24):
                        c=Context();c.pc=0x10000+off;c.pending_svc=(1<<64)-1;c.chain_budget=1
                        c.n=1;c.v=1;c.fpsr=0x10|(1<<27 if k&1 else 0)
                        for r in range(3):
                            c.vreg[r][:]=tuple(rng.getrandbits(64) for _ in range(2))
                        # Explicitly stress saturated high half of Q=0 and active lows.
                        if k==0:c.vreg[1][:]=(0,0xffffffffffffffff);c.vreg[2][:]=(0,1)
                        a=Context.from_buffer_copy(bytes(c));b=Context.from_buffer_copy(bytes(c))
                        libs[0].recomp_image_run_slice(C.byref(a));libs[1].recomp_image_run_slice(C.byref(b))
                        self.assertEqual(bytes(a),bytes(b),(off,k))

if __name__=='__main__':unittest.main()
