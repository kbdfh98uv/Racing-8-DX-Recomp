# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import hashlib
import json
from io import StringIO
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from inspect_image import Image, Segment, ImageError, parse
from emit_c import generate, _guard_index, emit_directory

U64=C.c_uint64
class Context(C.Structure):
    _fields_=[('x',U64*32),('pc',U64),('n',C.c_uint8),('z',C.c_uint8),('c',C.c_uint8),('v',C.c_uint8),('mem',C.c_void_p),('mem_size',U64),('mem_base_vaddr',U64),('halted',C.c_int),('pending_svc',U64),('vreg',(U64*2)*32),('tpidr_el0',U64),('host_mem',C.c_void_p),('tpidrro_el0',U64),('fpcr',U64),('fpsr',U64),('chain_budget',C.c_int),('fm_reserved',C.c_uint32),('fm_table',C.c_void_p),('fm_limit',U64)]

def image(words):
    data=struct.pack('<'+'I'*len(words),*words)
    return Image('ELF64',0,[Segment('text',0,data,len(data),'rx')])

class NativeTests(unittest.TestCase):
    def test_guard_index_preserves_ordinals_for_dense_holes_and_far_ranges(self):
        for base in (0,0x100000004,0xffffffffffffffe0):
            for offsets in ((),(0,),(0,4,8),(0,8,20),(0,4,28),(0,4,0x40000000)):
                with self.subTest(base=base,offsets=offsets):
                    if offsets and base+offsets[-1]>=1<<64:continue
                    pcs=[base+offset for offset in offsets]
                    index=_guard_index([dict(pc=pc) for pc in pcs])
                    self.assertEqual([index(pc) for pc in pcs],list(range(len(pcs))))
                    for pc in (base-4,base+1,base+16,base+32):
                        with self.assertRaises(KeyError):index(pc)

    def test_standalone_directory_streams_exact_bytes_and_cleans_failed_output(self):
        from test_inspect_image import nso
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            raw=nso()
            source=root/'original.nso';source.write_bytes(raw)
            out=root/'translated'
            expected,graph=generate(parse(raw),compact_graph=True,guest_cpu='cortex-a57')
            emit_directory(source,out,guest_cpu='cortex-a57')
            self.assertEqual((out/'image.c').read_bytes(),expected.encode())
            self.assertEqual(json.loads((out/'translation.json').read_text()),dict(
                input_sha256=hashlib.sha256(raw).hexdigest(),
                source_sha256=hashlib.sha256(expected.encode()).hexdigest(),
                translated=len(graph['instructions']),unresolved=graph['unresolved'],
                complete=False,engine_compatible=False,guest_cpu='cortex-a57'))
            with self.assertRaisesRegex(ImageError,'output already exists'):
                emit_directory(source,out)
            self.assertEqual((out/'image.c').read_bytes(),expected.encode())
            fail=root/'interrupted'
            def partial(*_args,source_stream,**_kw):
                source_stream.write('partial C')
                raise OSError('synthetic failure')
            with patch('emit_c.generate',side_effect=partial):
                with self.assertRaisesRegex(OSError,'synthetic failure'):
                    emit_directory(source,fail)
            self.assertFalse(fail.exists())
            self.assertEqual(source.read_bytes(),raw)

    def test_unsupported(self):
        with self.assertRaises(ImageError):generate(image([0xffffffff]))
    def test_streamed_source_matches_memory_with_candidate_gates(self):
        # Both optional guest CPU gates, dense instructions, and an
        # experimental/noncompact fallback all use the same source bytes.
        im=image([0xd53be020,0xd53b0021]+[0xd503201f]*10+[0xd65f03c0])
        for candidate in (False,True):
            for compact in (False,True):
                with self.subTest(candidate=candidate,compact=compact):
                    kwargs=dict(production_candidate=candidate,compact_dispatch=compact,
                                guest_cpu='cortex-a57',local_chains=True)
                    source,expected=generate(im,**kwargs)
                    sink=StringIO()
                    retained,graph=generate(im,source_stream=sink,**kwargs)
                    self.assertIsNone(retained)
                    self.assertEqual(sink.getvalue(),source)
                    self.assertEqual(graph,expected)
                    if candidate:
                        self.assertIn('!candidate_cntpct||!candidate_ctr||!candidate_gg',source)

    def test_streamed_source_batches_writes_without_changing_bytes(self):
        class CountedSink(StringIO):
            writes = 0
            def write(self, text):
                self.writes += 1
                return super().write(text)

        words=[0x91000421,0x14000001]*160
        words[-1]=0xd65f03c0
        im=image(words)
        kwargs=dict(full_text_candidates=True,local_chains=True)
        source,expected=generate(im,**kwargs)
        with CountedSink() as sink:
            retained,graph=generate(im,source_stream=sink,**kwargs)
            self.assertIsNone(retained)
            self.assertEqual(graph,expected)
            self.assertEqual(sink.getvalue(),source)
            self.assertGreater(sink.writes,2)
            self.assertLess(sink.writes*100,source.count('\n'))

    def test_static_register_lowering_preserves_width_sp_zero_and_flags(self):
        from emit_c import reg,wr
        self.assertEqual(reg(31),'UINT64_C(0)')
        self.assertEqual(reg(31,32,True),'((uint64_t)(uint32_t)c->x[31])')
        self.assertEqual(wr(31,'side_effect()',32),'(void)(side_effect());')
        # ADD SP,SP,#16; SUB WSP,WSP,#1; ORR X0,XZR,XZR;
        # ADDS XZR,X1,#1; MOVZ W2,#42; RET.
        im=image([0x910043ff,0x510007ff,0xaa1f03e0,0xb100043f,
                  0x52800542,0xd65f03c0])
        code,_=generate(im)
        self.assertNotIn('aot_read(c,',code)
        self.assertNotIn('aot_write(c,',code)
        self.assertEqual(code,generate(im)[0])
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            for opt in ('-O0','-O2'):
                with self.subTest(cc=cc,opt=opt),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp);(p/'image.c').write_text(code)
                    shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                    subprocess.run([cc,'-std=c11',opt,'-Wall','-Wextra','-Werror','-shared','-fPIC',
                                    str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                    lib=C.CDLL(str(p/'image.so'))
                    lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                    for value,flags in ((0xffffffffffffffff,(0,1,1,0)),
                                        (0x7fffffffffffffff,(1,0,0,1))):
                        c=Context();c.pc=0x10000;c.x[0]=123;c.x[1]=value
                        c.x[2]=0xffffffffffffffff;c.x[31]=0xffffffff00000000;c.x[30]=0x20000
                        c.pending_svc=(1<<64)-1;c.chain_budget=6
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual((c.x[0],c.x[2],c.x[31],c.pc,c.halted,c.chain_budget),
                                         (0,42,15,0x20000,0,0))
                        self.assertEqual((c.n,c.z,c.c,c.v),flags)

    def test_native_execution(self):
        # movz x0,42; adds x0,x0,1; str x0,[x2]; ldr x3,[x2]; ret
        im=image([0xd2800540,0xb1000400,0xf9000040,0xf9400043,0xd65f03c0])
        code,g=generate(im);self.assertEqual(code,generate(im)[0])
        self.assertEqual(C.sizeof(Context),888)
        compilers=[cc for cc in ('gcc','clang') if shutil.which(cc)]
        self.assertTrue(compilers)
        for cc in compilers:
            with self.subTest(compiler=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                lib.recomp_image_lookup.argtypes=[U64];lib.recomp_image_lookup.restype=C.c_void_p
                cell=U64();c=Context();c.pc=0x10000;c.x[2]=0x20000;c.x[30]=0x30000;c.mem=C.addressof(cell);c.mem_size=8;c.mem_base_vaddr=0x20000;c.pending_svc=2**64-1;c.chain_budget=8
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[0],c.x[3],cell.value,c.pc,c.chain_budget,c.halted),(43,43,43,0x30000,3,0))
                self.assertFalse(lib.recomp_image_lookup(0x10001));self.assertFalse(lib.recomp_image_lookup(0x30000))
                c.pc=0x10008;c.x[2]=0x20001;c.chain_budget=1
                lib.recomp_image_run_slice(C.byref(c));self.assertEqual((c.halted,c.pc,cell.value),(2,0x10008,43))
    def test_register_execution(self):
        # add x0,x1,x2,lsl #3; eor x3,x0,x2; mul x4,x3,x2; ret
        im=image([0x8b020c20,0xca020003,0x9b027c64,0xd65f03c0])
        code,_=generate(im)
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                c=Context();c.pc=0x10000;c.x[1]=7;c.x[2]=3;c.x[30]=0x30000;c.pending_svc=2**64-1;c.chain_budget=4
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[0],c.x[3],c.x[4],c.pc),(31,28,84,0x30000))
    def test_stack_and_fused_block(self):
        # stp x29,x30,[sp,#-16]!; mov x29,sp; mov x0,#42;
        # ldp x29,x30,[sp],#16; ret
        im=image([0xa9bf7bfd,0x910003fd,0xd2800540,0xa8c17bfd,0xd65f03c0])
        code,g=generate(im)
        self.assertEqual(len(g['blocks']),1)
        self.assertEqual(code.count('static void body_'),1)
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                mem=(U64*4)();c=Context();c.pc=0x10000;c.x[31]=0x20020;c.x[29]=17;c.x[30]=0x30000;c.pending_svc=2**64-1
                c.mem=C.addressof(mem);c.mem_size=32;c.mem_base_vaddr=0x20000
                c.chain_budget=2;lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.pc,c.x[31],c.x[29],mem[2],mem[3]),(0x10008,0x20010,0x20010,17,0x30000))
                c.chain_budget=3;lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[0],c.pc,c.x[31],c.x[29],c.chain_budget),(42,0x30000,0x20020,17,0))
    def test_simd_native_lanes(self):
        # dup v0.4s,w1; add v0.4s,v0.4s,v0.4s;
        # mov w0,v0.s[2]; ret
        im=image([0x4e040c20,0x4ea08400,0x0e143c00,0xd65f03c0])
        code,_=generate(im)
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                c=Context();c.pc=0x10000;c.x[1]=0x80000001;c.x[30]=0x30000;c.pending_svc=2**64-1;c.chain_budget=4
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[0],c.vreg[0][0],c.vreg[0][1],c.pc),(2,0x200000002,0x200000002,0x30000))
    def test_conditional_compare_native_flags(self):
        # Register/immediate, both widths and both arithmetic operations.
        forms=[];words=[]
        for width in (32,64):
            for sub in (False,True):
                for immediate in (False,True):
                    for cond in range(16):
                        fallback=cond^5
                        word=(0x3a400020 | ((width==64)<<31) | (sub<<30) |
                              ((31 if immediate else 2)<<16) |
                              (cond<<12) | (immediate<<11) | fallback)
                        forms.append((len(words)*4,width,sub,immediate,cond,fallback))
                        words.extend((word,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,width,sub,immediate,cond,fallback in forms:
                    mask=(1<<width)-1;sign=1<<(width-1)
                    for initial in range(16):
                        n,z,carry,v=[bool(initial&bit) for bit in (8,4,2,1)]
                        condition=(z,not z,carry,not carry,n,not n,v,not v,
                                   carry and not z,not carry or z,n==v,n!=v,
                                   not z and n==v,z or n!=v,True,True)[cond]
                        for a,b in ((0,0),(mask,1),(sign-1,1),(sign,1),(1,mask)):
                            rhs=31 if immediate else b
                            lhs_signed=a-(1<<width) if a&sign else a
                            rhs_signed=rhs-(1<<width) if rhs&sign else rhs
                            exact=a-rhs if sub else a+rhs
                            signed_exact=lhs_signed-rhs_signed if sub else lhs_signed+rhs_signed
                            result=exact&mask
                            expected=((8 if result&sign else 0)|(4 if result==0 else 0)|
                                      (2 if (a>=rhs if sub else exact>mask) else 0)|
                                      (1 if not -sign<=signed_exact<sign else 0)) if condition else fallback
                            c=Context();c.pc=0x10000+pc;c.x[1]=a;c.x[2]=b;c.x[30]=0x30000
                            c.n=n;c.z=z;c.c=carry;c.v=v;c.chain_budget=2;c.pending_svc=2**64-1
                            lib.recomp_image_run_slice(C.byref(c))
                            actual=(c.n<<3)|(c.z<<2)|(c.c<<1)|c.v
                            self.assertEqual((actual,c.x[1],c.x[2],c.pc,c.chain_budget,c.halted),
                                             (expected,a,b,0x30000,0,0),
                                             (width,sub,immediate,cond,initial,a,b))

    def test_extended_multiply_native(self):
        import random
        forms=[];words=[]
        for op,word in (('SMADDL',0x9b220c20),('SMSUBL',0x9b228c20),
                        ('UMADDL',0x9ba20c20),('UMSUBL',0x9ba28c20),
                        ('SMULH',0x9b427c20),('UMULH',0x9bc27c20)):
            for rd in (0,1,2,3,31):
                forms.append((len(words)*4,op,rd,False))
                words.extend(((word&~31)|rd,0xd65f03c0))
            # Zero register inputs and zero accumulator aliases.
            forms.append((len(words)*4,op,0,True))
            words.extend((word|0x1f03e0|(0x7c00 if op.endswith('L') else 0),0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x4e313030)
        mask=(1<<64)-1
        values=(0,1,0x7fffffff,0x80000000,0xffffffff,0x100000000,
                (1<<63)-1,1<<63,mask)
        cases=[(a,b,mask) for a in values for b in values]
        cases.extend(tuple(rng.getrandbits(64) for _ in range(3)) for _ in range(128))
        def signed(x,bits):
            x&=(1<<bits)-1
            return x-(1<<bits) if x>>(bits-1) else x
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            for fallback in (False,True):
                with self.subTest(cc=cc,fallback=fallback),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                    flags=['-U__SIZEOF_INT128__'] if fallback else []
                    subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',*flags,'-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                    lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                    for pc,op,rd,zero in forms:
                        for a,b,acc in cases:
                            c=Context();c.pc=0x10000+pc;c.x[1]=a;c.x[2]=b;c.x[3]=acc;c.x[31]=0xabcdef
                            c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=mask;c.n=1;c.z=0;c.c=1;c.v=1
                            aa,bb,ccv=(0,0,0) if zero else (a,b,acc)
                            if op.endswith('L'):
                                aa=signed(aa,32) if op.startswith('S') else aa&0xffffffff
                                bb=signed(bb,32) if op.startswith('S') else bb&0xffffffff
                                expected=ccv-aa*bb if 'SUB' in op else ccv+aa*bb
                            else:
                                if op.startswith('S'):aa,bb=signed(aa,64),signed(bb,64)
                                expected=(aa*bb)>>64
                            before=list(c.x)
                            if rd!=31:before[rd]=expected&mask
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual(list(c.x),before,(op,rd,zero,a,b,acc))
                            self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v),(0x30000,0,0,1,0,1,1))

    def test_vector_bit_select_native(self):
        import random
        from aarch64 import decode
        from cfg import coverage_summary,discover
        forms=[];words=[]
        for kind,base in (('BSL',0x2e601c00),('BIT',0x2ea01c00),('BIF',0x2ee01c00)):
            for q in (0,1):
                for rd,rn,rm in ((0,1,2),(1,1,2),(2,1,2),(1,1,1),(31,0,31)):
                    word=base|(q<<30)|(rm<<16)|(rn<<5)|rd
                    self.assertEqual(decode(word,0).operands,
                        dict(rd=rd,rn=rn,rm=rm,bytes=8<<q,kind=kind))
                    forms.append((len(words)*4,kind,64<<q,rd,rn,rm))
                    words.extend((word,0xd65f03c0))
        im=image(words);roots=[f[0] for f in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x42534c)
        allbits=(1<<128)-1
        vectors=[(a,b,m) for a in (0,allbits) for b in (0,allbits) for m in (0,allbits)]
        vectors += [tuple(rng.getrandbits(128) for _ in range(3)) for _ in range(64)]
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,kind,bits,rd,rn,rm in forms:
                    for values in vectors:
                        c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                        c.n=1;c.z=1;c.c=0;c.v=1;c.fpsr=0x08000010
                        for reg,value in zip((rd,rn,rm),values):
                            c.vreg[reg][0]=value&((1<<64)-1);c.vreg[reg][1]=value>>64
                        before=[tuple(v) for v in c.vreg]
                        d,a,b=(before[reg][0]|(before[reg][1]<<64) for reg in (rd,rn,rm))
                        mask,x,y={'BSL':(d,a,b),'BIT':(b,a,d),'BIF':(b,d,a)}[kind]
                        expected=((mask&x)|(~mask&y))&((1<<bits)-1)
                        before[rd]=(expected&((1<<64)-1),expected>>64)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(kind,bits,rd,rn,rm,values))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                         (0x30000,0,0,1,1,0,1,0x08000010))

    def test_vector_reverse_native(self):
        import random
        from aarch64 import decode
        from cfg import coverage_summary,discover
        forms=[];words=[]
        for base,group in ((0x0e201800,2),(0x2e200800,4),(0x0e200800,8)):
            for q in (0,1):
                for size in range(4):
                    lane=1<<size
                    for rd,rn in ((0,1),(1,1),(31,31)):
                        word=base|(q<<30)|(size<<22)|(rn<<5)|rd
                        decoded=decode(word,0)
                        if lane>=group:
                            self.assertEqual(decoded.op,'UNSUPPORTED')
                            continue
                        self.assertEqual(decoded.op,'VREV')
                        self.assertEqual(decoded.operands,dict(rd=rd,rn=rn,bytes=8<<q,group=group,lane=lane))
                        forms.append((len(words)*4,8<<q,group,lane,rd,rn))
                        words.extend((word,0xd65f03c0))
        im=image(words);roots=[f[0] for f in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x524556)
        samples=[bytes(range(16)),bytes(16),bytes([255])*16]
        samples += [rng.getrandbits(128).to_bytes(16,'little') for _ in range(32)]
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,total,group,lane,rd,rn in forms:
                    for sample in samples:
                        c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                        c.n=1;c.z=1;c.c=0;c.v=1;c.fpsr=0x08000010
                        c.vreg[rd][0]=c.vreg[rd][1]=(1<<64)-1
                        c.vreg[rn][0],c.vreg[rn][1]=struct.unpack('<QQ',sample)
                        output=bytearray()
                        for start in range(0,total,group):
                            lanes=[sample[i:i+lane] for i in range(start,start+group,lane)]
                            output.extend(b''.join(reversed(lanes)))
                        before=[tuple(v) for v in c.vreg]
                        before[rd]=struct.unpack('<QQ',bytes(output).ljust(16,b'\0'))
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(total,group,lane,rd,rn,sample))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                         (0x30000,0,0,1,1,0,1,0x08000010))

    def test_native_constant_slot_after_local_vector_work(self):
        im=image([0x10000801,0x52800042,0x4f000422,0xf8627823,
                  0xd61f0060,0xffffffff,0xd2800120,0xd65f03c0])
        im.segments.append(Segment('pointer',0x100,bytes(24),24,'r'))
        im.relocations=[dict(target=0x110,type=1027,symbol_index=0,addend=24)]
        code,graph=generate(im)
        self.assertEqual(graph['recovered_indirect'],[dict(pc=16,target=24)])
        for cc in (cc for cc in ('gcc','clang') if shutil.which(cc)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64]
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for base in (0x10000,0x20000):
                    lib.recomp_image_set_base(base)
                    c=Context();c.pc=base;c.x[30]=0x30000;c.chain_budget=12
                    slot=U64(base+24)
                    c.mem=C.addressof(slot);c.mem_base_vaddr=base+0x110;c.mem_size=8
                    c.pending_svc=(1<<64)-1
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.x[0],c.x[2],c.x[3],c.pc,c.halted),(9,2,base+24,0x30000,0))
                    self.assertEqual(tuple(c.vreg[2]),(0x100000001,0x100000001))

    def test_native_indirect_join_after_vector_work(self):
        # X3 points at a different return block on either path. SHRN writes
        # V3, not X3, so both entries can be recovered and emitted.
        im=image([0x34000060,0x100000a3,0x14000002,0x100000a3,0x0f208403,0xd61f0060,
                  0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0])
        code,graph=generate(im)
        self.assertEqual(graph['recovered_target_sets'],[dict(pc=20,targets=[24,32])])
        self.assertFalse(any(edge['kind']=='indirect' for edge in graph['unresolved']))
        for cc in (cc for cc in ('gcc','clang') if shutil.which(cc)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for selector,value,target in ((0,2,32),(1,1,24),(1<<32,2,32)):
                    c=Context();c.pc=0x10000;c.x[0]=selector;c.x[30]=0x30000;c.chain_budget=12
                    c.pending_svc=(1<<64)-1
                    c.vreg[0][0],c.vreg[0][1]=0x12345678abcdef01,0x78912345abcdef01
                    c.vreg[3][0]=c.vreg[3][1]=(1<<64)-1
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.x[0],c.x[3],c.pc,c.halted),(value,0x10000+target,0x30000,0))
                    self.assertEqual(tuple(c.vreg[3]),(0x7891234512345678,0))

    def test_vector_narrow_shift_immediate_native(self):
        import random
        from aarch64 import decode
        from cfg import coverage_summary,discover

        forms=[];words=[]
        for upper in (False,True):
            base=0x0f008400|(int(upper)<<30)
            for imm in range(8):
                self.assertEqual(decode(base|(imm<<16),0).op,'VMOV_IMM')
            for imm in range(64,128):
                self.assertEqual(decode(base|(imm<<16),0).op,'UNSUPPORTED')
            for lane in (1,2,4):
                for shift in range(1,8*lane+1):
                    for rd,rn in ((0,1),(1,1),(31,31)):
                        word=base|((16*lane-shift)<<16)|(rn<<5)|rd
                        ins=decode(word,0)
                        self.assertEqual(ins.op,'VSHRN',hex(word))
                        self.assertEqual(ins.operands,dict(rd=rd,rn=rn,lane=lane,shift=shift,upper=upper))
                        forms.append((len(words)*4,rd,rn,lane,shift,upper))
                        words.extend((word,0xd65f03c0))
        for word in (0x0f288c00,0x0f209c00,0x2f208400):
            self.assertNotEqual(decode(word,0).op,'VSHRN',hex(word))
        im=image(words);roots=[entry[0] for entry in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x5348524e)
        samples=[bytes(16),bytes([255])*16, bytes(range(120,136)),
                 bytes.fromhex('feff0001 feff0000 0000ff7f feff0080')]
        samples += [rng.getrandbits(128).to_bytes(16,'little') for _ in range(12)]
        for cc in (cc for cc in ('gcc','clang') if shutil.which(cc)):
            for scalar in (False,True):
                with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp);(p/'image.c').write_text(code)
                    shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                    flags=['-DKART_AOT_SCALAR_VECTOR'] if scalar else []
                    subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                        *flags,'-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                    lib=C.CDLL(str(p/'image.so'))
                    lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                    for pc,rd,rn,lane,shift,upper in forms:
                        mask=(1<<(lane*8))-1
                        for si,sample in enumerate(samples):
                            c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2
                            c.pending_svc=(1<<64)-1;c.n=1;c.z=0;c.c=1;c.v=0;c.fpsr=0x08000010 if si%2 else 0
                            c.fpcr=0x00800000
                            c.vreg[rd][0],c.vreg[rd][1]=0xfedcba9876543210,0x1234567890abcdef
                            c.vreg[rn][0],c.vreg[rn][1]=struct.unpack('<QQ',sample)
                            low,hi=0,0
                            packed=b''.join(((int.from_bytes(sample[i:i+2*lane],'little')>>shift)&mask)
                                .to_bytes(lane,'little') for i in range(0,16,2*lane))
                            narrow=int.from_bytes(packed,'little')
                            if upper:low,hi=c.vreg[rd][0],narrow
                            else:low=narrow
                            before=[tuple(v) for v in c.vreg];before[rd]=(low,hi)
                            fpsr=c.fpsr
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual([tuple(v) for v in c.vreg],before,(pc,sample))
                            self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                             (0x30000,0,0,1,0,1,0,fpsr,0x00800000))

    def test_vector_widen_shift_immediate_native(self):
        import random
        from aarch64 import decode
        from cfg import coverage_summary,discover

        forms=[];words=[]
        for signed in (False,True):
            for upper in (False,True):
                base=0x0f00a400|(int(upper)<<30)|(int(not signed)<<29)
                # immh=0 is MOVI/MVNI, while immh[3] is reserved for SHLL.
                for immb in range(8):
                    self.assertEqual(decode(base|(immb<<16),0).op,'VMOV_IMM')
                for reserved in range(64,128):
                    self.assertEqual(decode(base|(reserved<<16),0).op,'UNSUPPORTED')
                for lane in (1,2,4):
                    for shift in range(8*lane):
                        for rd,rn in ((0,1),(1,1),(31,31)):
                            word=base|((8*lane+shift)<<16)|(rn<<5)|rd
                            ins=decode(word,0)
                            self.assertEqual(ins.op,'VSHLL',hex(word))
                            self.assertEqual(ins.operands,dict(rd=rd,rn=rn,lane=lane,shift=shift,
                                upper=upper,signed=signed),hex(word))
                            forms.append((len(words)*4,rd,rn,lane,shift,upper,signed))
                            words.extend((word,0xd65f03c0))
        im=image(words);roots=[entry[0] for entry in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x53484c4c)
        samples=[bytes(8)+bytes([255])*8, bytes([255])*8+bytes(8),bytes(range(120,136)),
                 bytes.fromhex('000000807fffffff ffffff7f80000000')]
        samples += [rng.getrandbits(128).to_bytes(16,'little') for _ in range(12)]
        for cc in (cc for cc in ('gcc','clang') if shutil.which(cc)):
            for scalar in (False,True):
                with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                    p=Path(tmp);(p/'image.c').write_text(code)
                    shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                    flags=['-DKART_AOT_SCALAR_VECTOR'] if scalar else []
                    subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                        *flags,'-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                    lib=C.CDLL(str(p/'image.so'))
                    lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                    lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                    for pc,rd,rn,lane,shift,upper,signed in forms:
                        for sample in samples:
                            c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2
                            c.pending_svc=(1<<64)-1;c.n=0;c.z=1;c.c=1;c.v=1;c.fpsr=0x08000010
                            c.fpcr=0x00800000
                            c.vreg[rd][0]=c.vreg[rd][1]=0x3a803a803a803a80
                            c.vreg[rn][0],c.vreg[rn][1]=struct.unpack('<QQ',sample)
                            half=sample[8:] if upper else sample[:8]
                            output=b''.join((int.from_bytes(half[i:i+lane],'little',signed=signed)<<shift)
                                .to_bytes(2*lane,'little',signed=signed) for i in range(0,8,lane))
                            before=[tuple(v) for v in c.vreg];before[rd]=struct.unpack('<QQ',output)
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual([tuple(v) for v in c.vreg],before,(pc,sample))
                            self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr,c.fpcr),
                                             (0x30000,0,0,0,1,1,1,0x08000010,0x00800000))

    def test_vector_integer_modified_immediates_native(self):
        from aarch64 import decode
        from cfg import coverage_summary,discover

        # Byte templates independent of the decoder's integer expansion.
        variants={
            0:b'X000',2:b'0X00',4:b'00X0',6:b'000X',
            8:b'X0',10:b'0X',12:b'FX00',13:b'FFX0',14:b'X',
        }
        forms=[];words=[]
        for q in (0,1):
            for op in (0,1):
                for cmode in range(16):
                    for imm8 in range(256):
                        rd=(imm8+cmode+q+op)%32
                        word=0x0f000400|(q<<30)|(op<<29)|(cmode<<12)
                        word|=((imm8>>5)<<16)|((imm8&31)<<5)|rd
                        if cmode==15 and not op:
                            # FP32 FMOV is covered exhaustively by SimdConversionTests.
                            continue
                        ins=decode(word,0)
                        if cmode not in variants:
                            self.assertEqual(ins.op,'UNSUPPORTED',hex(word))
                            continue
                        if cmode==14 and op:
                            chunk=bytes(255 if imm8&(1<<i) else 0 for i in range(8))
                        else:
                            chunk=bytes({88:imm8,48:0,70:255}[b] for b in variants[cmode])
                            if op:chunk=bytes(255-b for b in chunk)
                        low=int.from_bytes(chunk*(8//len(chunk)),'little')
                        self.assertEqual(ins.op,'VMOV_IMM',hex(word))
                        self.assertEqual(ins.operands,dict(rd=rd,low=low,high=low if q else 0),hex(word))
                        if imm8 in (0,1,2,4,8,16,32,64,128,129,165,254,255):
                            forms.append((len(words)*4,rd,low,low if q else 0))
                            words.extend((word,0xd65f03c0))
        # The FP16 override and the bit-10=0 neighbor cannot use integer MOVI.
        for word in (0x0f000000,0x2f008c00,0x4f00fc00,0x6f00fc00):
            self.assertNotEqual(decode(word,0).op,'VMOV_IMM',hex(word))

        im=image(words);roots=[entry[0] for entry in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        for cc in (cc for cc in ('gcc','clang') if shutil.which(cc)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,rd,low,high in forms:
                    c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                    c.n=1;c.z=0;c.c=1;c.v=1;c.fpsr=0x08000010
                    for i in range(32):
                        c.vreg[i][0]=0x5030100101010101+i;c.vreg[i][1]=0xffeccf39011101ff-i
                    before=[tuple(v) for v in c.vreg]
                    before[rd]=(low,high)
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual([tuple(v) for v in c.vreg],before,(pc,rd,low,high))
                    self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                     (0x30000,0,0,1,0,1,1,0x08000010))

    def test_scalar_dup_and_vector_insert_element_native(self):
        import random
        from aarch64 import decode
        from cfg import coverage_summary,discover
        forms=[];words=[]
        for shift in range(4):
            lane=1<<shift;count=16//lane
            for rd,rn in ((0,1),(1,1),(31,31)):
                for j in range(count):
                    imm5=(j<<(shift+1))|lane
                    word=0x5e000400|(imm5<<16)|(rn<<5)|rd
                    self.assertEqual(decode(word,0).op,'VDUP_SCALAR')
                    forms.append((len(words)*4,lane,rd,rn,j,None))
                    words.extend((word,0xd65f03c0))
                    for k in sorted({0,count-1,j}):
                        # The low source-index bits are architecturally ignored.
                        imm4=(k<<shift)|(lane-1)
                        word=0x6e000400|(imm5<<16)|(imm4<<11)|(rn<<5)|rd
                        op=decode(word,0)
                        self.assertEqual(op.op,'VINS_LANE')
                        self.assertEqual((op.operands['index'],op.operands['source_index']),(j,k))
                        forms.append((len(words)*4,lane,rd,rn,k,j))
                        words.extend((word,0xd65f03c0))
        for word in (0x5e000400,0x5e100400,0x6e000400,0x6e100400):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
        im=image(words);roots=[entry[0] for entry in forms]
        self.assertEqual(coverage_summary(im,discover(im,extra_roots=roots))['unsupported_decoded_slots'],0)
        code,_=generate(im,roots=roots)
        rng=random.Random(0x445550)
        allbytes=bytes([255])*16; ascending=bytes(range(16))
        samples=[(allbytes,bytes(16)),(ascending,ascending[::-1])]
        samples += [(rng.getrandbits(128).to_bytes(16,'little'),
                     rng.getrandbits(128).to_bytes(16,'little')) for _ in range(20)]
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                    '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'))
                lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,lane,rd,rn,src,dst in forms:
                    for prior,sample in samples:
                        c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                        c.n=1;c.z=1;c.c=0;c.v=1;c.fpsr=0x08000010
                        c.vreg[rd][0],c.vreg[rd][1]=struct.unpack('<QQ',prior)
                        c.vreg[rn][0],c.vreg[rn][1]=struct.unpack('<QQ',sample)
                        element=sample[src*lane:(src+1)*lane]
                        if dst is None:output=element.ljust(16,b'\0')
                        else:
                            previous=sample if rd==rn else prior
                            output=previous[:dst*lane]+element+previous[(dst+1)*lane:]
                        before=[tuple(v) for v in c.vreg]
                        before[rd]=struct.unpack('<QQ',output)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(lane,rd,rn,src,dst))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                         (0x30000,0,0,1,1,0,1,0x08000010))

    def test_vector_compare_native(self):
        import random
        forms=[];words=[]
        for kind,key in (('CMEQ',0x2e208c00),('CMGT',0x0e203400),
                         ('CMGE',0x0e203c00),('CMHI',0x2e203400),
                         ('CMHS',0x2e203c00),('CMTST',0x0e208c00)):
            for q in (0,1):
                for s in range(4):
                    if not q and s==3:continue
                    for rd in (0,1,2):
                        forms.append((len(words)*4,kind,8<<q,1<<s,rd))
                        words.extend((key|(q<<30)|(s<<22)|0x20020|rd,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x4e454f4e)
        cases=[(rng.getrandbits(128),rng.getrandbits(128)) for _ in range(32)]
        for cc in (c for c in ('gcc','clang') if shutil.which(c)):
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,kind,total,lane,rd in forms:
                    bits=lane*8;mask=(1<<bits)-1;sign=1<<(bits-1)
                    def splat(x):return sum(x<<(i*bits) for i in range(16//lane))
                    boundary=(0,1,sign-1,sign,mask)
                    inputs=cases+[(splat(a),splat(b)) for a in boundary for b in boundary]
                    for a,b in inputs:
                        c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                        c.n=1;c.z=1;c.c=0;c.v=1;c.fpsr=0x08000010
                        for reg,value in ((0,(1<<128)-1),(1,a),(2,b)):
                            c.vreg[reg][0]=value&((1<<64)-1);c.vreg[reg][1]=value>>64
                        expected=0
                        for i in range(total//lane):
                            x=(a>>(i*bits))&mask;y=(b>>(i*bits))&mask
                            sx=x-(1<<bits) if x&sign else x
                            sy=y-(1<<bits) if y&sign else y
                            yes={'CMEQ':x==y,'CMGT':sx>sy,'CMGE':sx>=sy,
                                 'CMHI':x>y,'CMHS':x>=y,'CMTST':bool(x&y)}[kind]
                            if yes:expected|=mask<<(i*bits)
                        before=[tuple(v) for v in c.vreg]
                        before[rd]=(expected&((1<<64)-1),expected>>64)
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(kind,total,lane,rd,a,b))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                         (0x30000,0,0,1,1,0,1,0x08000010))

    def test_vector_permute_native(self):
        import random
        forms=[];words=[]
        for kind,key in (('ZIP1',0x0e003800),('ZIP2',0x0e007800),
                         ('UZP1',0x0e001800),('UZP2',0x0e005800),
                         ('TRN1',0x0e002800),('TRN2',0x0e006800)):
            for q in (0,1):
                for s in range(4):
                    if not q and s==3:continue
                    for rd in (0,1,2):
                        forms.append((len(words)*4,kind,8<<q,1<<s,0,rd))
                        words.extend((key|(q<<30)|(s<<22)|0x20020|rd,0xd65f03c0))
        for q in (0,1):
            for offset in range(8<<q):
                for rd in (0,1,2):
                    forms.append((len(words)*4,'EXT',8<<q,1,offset,rd))
                    words.extend((0x2e020020|(q<<30)|(offset<<11)|rd,0xd65f03c0))
        code,_=generate(image(words),roots=[f[0] for f in forms])
        rng=random.Random(0x5045524d)
        cases=[(bytes(range(16)),bytes(range(16,32)))]
        cases.extend((rng.randbytes(16),rng.randbytes(16)) for _ in range(24))
        for cc,scalar in ((c,s) for c in ('gcc','clang') if shutil.which(c) for s in (False,True)):
            with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',*(['-DKART_AOT_SCALAR_PERMUTE'] if scalar else []),str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                for pc,kind,total,lane,offset,rd in forms:
                    for a,b in cases:
                        c=Context();c.pc=0x10000+pc;c.x[30]=0x30000;c.chain_budget=2;c.pending_svc=(1<<64)-1
                        c.n=1;c.z=0;c.c=1;c.v=1;c.fpsr=0x08000010
                        for r,data in ((0,bytes([255])*16),(1,a),(2,b)):
                            c.vreg[r][0]=int.from_bytes(data[:8],'little');c.vreg[r][1]=int.from_bytes(data[8:],'little')
                        if kind=='EXT':expected=(a[:total]+b[:total])[offset:offset+total]
                        else:
                            aa=[a[i:i+lane] for i in range(0,total,lane)]
                            bb=[b[i:i+lane] for i in range(0,total,lane)]
                            part=int(kind[-1])-1
                            half=len(aa)//2
                            if kind.startswith('ZIP'):
                                out=[x for pair in zip(aa[part*half:(part+1)*half],bb[part*half:(part+1)*half]) for x in pair]
                            elif kind.startswith('UZP'):out=aa[part::2]+bb[part::2]
                            else:out=[x for pair in zip(aa[part::2],bb[part::2]) for x in pair]
                            expected=b''.join(out)
                        expected=expected.ljust(16,b'\0')
                        before=[tuple(v) for v in c.vreg]
                        before[rd]=(int.from_bytes(expected[:8],'little'),int.from_bytes(expected[8:],'little'))
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual([tuple(v) for v in c.vreg],before,(kind,total,lane,offset,rd,a,b))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.n,c.z,c.c,c.v,c.fpsr),
                                         (0x30000,0,0,1,0,1,1,0x08000010))

if __name__=='__main__':unittest.main()
