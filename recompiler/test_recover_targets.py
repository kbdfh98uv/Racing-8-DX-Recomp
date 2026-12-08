# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from cfg import discover
from inspect_image import Image,Segment
from test_emit_c import image

class RecoverTests(unittest.TestCase):
    def test_compact_predecessors_and_audit_equivalence(self):
        from cfg import _predecessors, coverage_summary
        # A source may have two edges to the same destination; this must
        # not manufacture a second predecessor at a join.
        edges={0:[(4,'branch'),(4,'fallthrough')],
               8:(4,'branch'),12:(16,'fallthrough')}
        result=_predecessors(edges)
        self.assertEqual(set(result[4]),{0,8})
        self.assertEqual(result[16],(12,))
        for im in (self.switch_image(),self.compact_switch_image(),
                   image([0x10000081,0xd61f0020,0xffffffff,0xffffffff,0xd2800540,0xd65f03c0])):
            full=discover(im)
            audit=discover(im,build_blocks=False)
            self.assertTrue(audit['blocks_omitted'])
            self.assertEqual(audit['blocks'],[])
            self.assertFalse(full['blocks_omitted'])
            self.assertEqual(coverage_summary(im,full),coverage_summary(im,audit))
            for key in full:
                if key not in ('blocks','blocks_omitted'):
                    self.assertEqual(full[key],audit[key],key)

    def test_adr_branch(self):
        # ADR X1,+16; BR X1; unreachable data; MOV X0,42; RET
        im=image([0x10000081,0xd61f0020,0xffffffff,0xffffffff,0xd2800540,0xd65f03c0])
        g=discover(im)
        self.assertEqual(g['recovered_indirect'],[dict(pc=4,target=16)])
        self.assertEqual([i['pc'] for i in g['instructions']],[0,4,16,20])
        self.assertEqual(g['unsupported'],0)
        self.assertFalse(g['complete'])
    def test_clobber(self):
        im=image([0x10000081,0xd2800001,0xd61f0020,0xffffffff,0xd65f03c0])
        g=discover(im);self.assertEqual(g['recovered_indirect'],[])
    def test_bias_is_required(self):
        im=image([0xd2800201,0xd61f0020,0xffffffff,0xffffffff,0xd65f03c0])
        self.assertEqual(discover(im)['recovered_indirect'],[])
    def test_indexed_readonly_target(self):
        # ADR X1, table (0x100); MOV W2,#1; LDRSW X3,[X1,W2,UXTW #2];
        # ADR X4,base (0); ADD X3,X4,X3; BR X3; unreachable data; MOV X0,42; RET.
        import struct
        words=(0x10000801,0x52800022,0xb8a25823,0x10ffffa4,0x8b030083,0xd61f0060,
               0xffffffff,0xffffffff,0xd2800540,0xd65f03c0)
        code=struct.pack('<10I',*words)
        im=Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                           Segment('ro',0x100,struct.pack('<ii',0,32),8,'r')])
        g=discover(im)
        self.assertEqual(g['recovered_indirect'],[dict(pc=20,target=32)])
        self.assertEqual(g['unsupported'],0)
        # Mutable table values must never become authoritative targets.
        im.segments[1].flags='rw'
        self.assertEqual(discover(im)['recovered_indirect'],[])
    def test_native_recovered_branch(self):
        import ctypes as C
        from pathlib import Path
        import shutil,subprocess,tempfile
        from emit_c import generate
        from test_emit_c import Context,U64
        im=image([0x10000081,0xd61f0020,0xffffffff,0xffffffff,0xd2800540,0xd65f03c0])
        source,g=generate(im)
        self.assertEqual(g['recovered_indirect'],[dict(pc=4,target=16)])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'image.c').write_text(source)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
            subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
            lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
            lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
            c=Context();c.pc=0x10000;c.x[30]=0x30000;c.pending_svc=2**64-1;c.chain_budget=4
            lib.recomp_image_run_slice(C.byref(c))
            self.assertEqual((c.x[0],c.pc,c.chain_budget,c.halted),(42,0x30000,0,0))
    def test_relocated_readonly_pointer_must_be_unambiguous(self):
        import struct
        # ADR X1,0x100; LDR X3,[X1]; BR X3; data; MOV X0,42; RET.
        code=struct.pack('<6I',0x10000801,0xf9400023,0xd61f0060,
                         0xffffffff,0xd2800540,0xd65f03c0)
        im=Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                           Segment('ro',0x100,bytes(16),16,'r')])
        rel=dict(target=0x100,type=1027,symbol_index=0,addend=16)
        im.relocations=[rel]
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=8,target=16)])
        for extra in (dict(rel),dict(rel,target=0x104)):
            im.relocations=[rel,extra]
            with self.subTest(extra=extra):
                self.assertEqual(discover(im)['recovered_indirect'],[])
        im.relocations=[dict(rel,target=0xfc)]
        self.assertEqual(discover(im)['recovered_indirect'],[])

    def test_relocation_backed_plt_is_not_a_proven_branch(self):
        import struct
        from recover_targets import recognize_plt
        code=struct.pack('<4I',0x90000010,0xf9408211,0x91040210,0xd61f0220)
        im=Image('ELF64',0,[Segment('text',0,code,16,'rx'),
                            Segment('got',0x100,bytes(8),8,'rw')])
        im.symbols=[dict(defined=False,name=''),dict(defined=False,name='imported')]
        rel=dict(target=0x100,type=1026,symbol_index=1,addend=0)
        im.relocations=[rel]
        expected=dict(start=0,pc=12,got=0x100,symbol_index=1)
        self.assertEqual(recognize_plt(im,0),expected)
        g=discover(im)
        self.assertEqual(g['relocation_backed_plt'],[expected])
        self.assertEqual(g['recovered_indirect'],[])
        self.assertIn(dict(pc=12,target=None,kind='indirect'),g['unresolved'])
        self.assertEqual(discover(im,extra_roots=(4,))['relocation_backed_plt'],[])
        for bad in ([dict(rel,type=1025)],[rel,dict(rel)],
                    [dict(rel,target=0x104)],[dict(rel,symbol_index=0)]):
            im.relocations=bad
            self.assertIsNone(recognize_plt(im,0))
        im.relocations=[rel]
        im.segments[1].flags='r'
        self.assertIsNone(recognize_plt(im,0))
        im.segments[1].flags='rw'
        im.segments[0].data=code[:8]+struct.pack('<I',0x91040610)+code[12:]
        self.assertIsNone(recognize_plt(im,0))

    def test_relocation_index_equivalence(self):
        import random
        from recover_targets import RelocationIndex
        rng=random.Random(0x4e313030)
        records=[dict(target=rng.randrange(0,8192),serial=i) for i in range(2048)]
        records.extend((dict(target=0,serial=2048),dict(target=(1<<64)-1,serial=2049)))
        idx=RelocationIndex(records)
        addresses=[0,1,7,8,8191,8192,(1<<64)-1]
        addresses.extend(rng.randrange(0,8200) for _ in range(300))
        for va in addresses:
            for n in (1,2,4,8):
                expected=sorted((r for r in records if va<r['target']+8 and r['target']<va+n),
                                key=lambda r:r['target'])
                self.assertEqual(idx.overlap(va,n),expected,(va,n))

    def switch_image(self, offsets=(32,40,48), flags='r', guard=0x54000128):
        import struct
        # cmp w0,#2; b.hi default(40); adr x1,0x100;
        # ldrsw x3,[x1,w0,uxtw #2]; adr x4,0;
        # add x3,x4,x3; br x3; data; three return blocks.
        words=(0x7100081f,guard,0x100007c1,0xb8a05823,0x10ffff84,
               0x8b030083,0xd61f0060,0xffffffff,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
               0xd2800060,0xd65f03c0)
        code=struct.pack('<14I',*words)
        data=struct.pack('<'+'i'*len(offsets),*offsets)
        return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                               Segment('table',0x100,data,len(data),flags)])

    def test_bounded_switch_recovery(self):
        im=self.switch_image()
        g=discover(im)
        self.assertEqual(g['recovered_switches'],[dict(pc=24,targets=[32,40,48])])
        self.assertEqual(g['unsupported'],0)
        self.assertEqual(len(g['instructions']),13)
        self.assertFalse(any(e['pc']==24 for e in g['unresolved']))
        self.assertFalse(g['complete'])
        self.assertEqual(g,discover(im))

    def test_bounded_switch_rejects_unsafe_proofs(self):
        for im in (self.switch_image(flags='rw'),self.switch_image(offsets=(32,40)),
                   self.switch_image(offsets=(32,40,50)),self.switch_image(guard=0x54000123)):
            self.assertEqual(discover(im)['recovered_switches'],[])
        im=self.switch_image()
        self.assertEqual(discover(im,extra_roots=(12,))['recovered_switches'],[])
        im.relocations=[dict(target=0x104,type=1027,symbol_index=0,addend=40)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        # Recovered table points into its own trace: revalidation must retract.
        im=self.switch_image(offsets=(12,40,48))
        self.assertEqual(discover(im)['recovered_switches'],[])

    def test_guard_width_and_bound_variants(self):
        import struct
        # CMP X0,#3; B.HS default; LDRSW [X1,X0,LSL #2].
        # Register offset and extended ADD encodings independently assembled.
        for cmp,guard,load,add,expected in (
            (0xf1000c1f,0x54000122,0xb8a07823,0x8b23e083,True),
            (0xf100081f,0x54000128,0xb8a0f823,0x8b030083,True),
            (0x71000c1f,0x54000122,0xb8a0d823,0x8b030083,True),
            (0x71000c1f,0x54000122,0xb8a07823,0x8b030083,False),
            (0xf100001f,0x54000122,0xb8a07823,0x8b030083,False),
            (0xf104041f,0x54000122,0xb8a07823,0x8b030083,False),
        ):
            with self.subTest(cmp=hex(cmp),load=hex(load)):
                im=self.switch_image()
                code=bytearray(im.segments[0].data)
                struct.pack_into('<II',code,0,cmp,guard)
                struct.pack_into('<I',code,12,load)
                struct.pack_into('<I',code,20,add)
                im.segments[0].data=bytes(code)
                self.assertEqual(discover(im)['recovered_switches'],
                                 [dict(pc=24,targets=[32,40,48])] if expected else [])

    def test_hoisted_table_base_and_index_copy(self):
        import struct
        # Independently assembled fixture: nonadjacent ADRP/ADD, guarded W
        # index copied to W8, 64-bit LSL index and signed table offsets.
        code=struct.pack('<15I',0x9000001c,0xd2800009,0x9104039c,
                         0x7100081f,0x540000e8,0x2a0003e8,0xb8a87b88,
                         0x8b1c0108,0xd61f0100,0xd2800020,0xd65f03c0,
                         0xd2800040,0xd65f03c0,0xd2800060,0xd65f03c0)
        data=struct.pack('<iii',36-256,44-256,52-256)
        im=Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                           Segment('table',256,data,len(data),'r')])
        g=discover(im)
        self.assertEqual(g['recovered_switches'],[dict(pc=32,targets=[36,44,52])])
        self.assertEqual(g['unsupported'],0)
        for root in (4,8,12,20,24):
            self.assertEqual(discover(im,extra_roots=(root,))['recovered_switches'],[])
        for word in (0xd280001c,0x94000001): # clobbered base / unknown call
            im.segments[0].data=code[:4]+struct.pack('<I',word)+code[8:]
            self.assertEqual(discover(im)['recovered_switches'],[])
        im.segments[0].data=code
        im.segments[1].flags='rw'
        self.assertEqual(discover(im)['recovered_switches'],[])

    def test_address_must_proof_diamond_and_cycle(self):
        from dataclasses import asdict
        from aarch64 import decode
        from recover_targets import prove_address_before
        # Two different paths to the same ADD, including a loop. Both
        # ADRP definitions must agree; a new entry invalidates the proof.
        seen={0:asdict(decode(0x9000001c,0)),
              4:asdict(decode(0x9000001c,4)),
              8:asdict(decode(0xd503201f,8)),
              12:asdict(decode(0x9104039c,12)),
              16:asdict(decode(0xd503201f,16))}
        parents={8:{0,4},12:{8,16},16:{8},20:{12}}
        self.assertEqual(prove_address_before(20,28,seen,parents,{0,4}),256)
        # Roots themselves are allowed to define the value, but entry
        # before that definition may not be used as proof.
        self.assertIsNone(prove_address_before(20,28,seen,parents,{0,4,8}))
        seen[4]=asdict(decode(0xb000001c,4))
        self.assertIsNone(prove_address_before(20,28,seen,parents,{0,4}))
        seen[4]=asdict(decode(0x9000001c,4))
        parents[8].add(16) # invariant loop
        self.assertEqual(prove_address_before(20,28,seen,parents,{0,4}),256)
        self.assertIsNone(prove_address_before(20,28,seen,parents,{0,4},budget=1))

    def test_bounded_switch_native_execution(self):
        import ctypes as C
        from pathlib import Path
        import shutil,subprocess,tempfile
        from emit_c import generate
        from test_emit_c import Context,U64
        im=self.switch_image();source,g=generate(im)
        self.assertEqual(g['recovered_switches'],[dict(pc=24,targets=[32,40,48])])
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'image.c').write_text(source)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
            subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
            lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
            lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
            data=C.create_string_buffer(im.segments[1].data)
            for index,expected in ((0,1),(1,2),(2,3),(3,2),(0xffffffff,2),(1<<32,1)):
                c=Context();c.pc=0x10000;c.x[0]=index;c.x[30]=0x30000
                c.mem=C.addressof(data);c.mem_size=12;c.mem_base_vaddr=0x10100
                c.pending_svc=2**64-1;c.chain_budget=16
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[0],c.pc,c.halted),(expected,0x30000,0))

    def compact_switch_image(self,halfword=False):
        import struct
        # Independently assembled with Clang AArch64:
        # cmp w0,#2; b.hi case1; adrp x1,0; add x1,x1,#0x100;
        # ldrb/ldrh w3,[x1,w0,uxtw #0/#1]; adr x4,case0;
        # add x3,x4,w3,uxtw #2; br x3.
        words=(0x7100081f,0x54000128,0x90000001,0x91040021,
               0x78605823 if halfword else 0x38604823,0x10000064,
               0x8b234883,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
               0xd2800060,0xd65f03c0)
        code=struct.pack('<14I',*words)
        data=struct.pack('<HHH',0,2,4) if halfword else bytes((0,2,4))
        return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                               Segment('table',0x100,data,len(data),'r')])

    def test_hoisted_compact_switch_and_native_execution(self):
        import struct
        import ctypes as C
        from pathlib import Path
        import shutil,subprocess,tempfile
        from emit_c import generate
        from test_emit_c import Context,U64

        for halfword in (False,True):
            for copy in (False,True):
                # ADR X1,table; ADR X2,case0; CMP W0,#2; B.HI case1;
                # optional MOV W4,W0, indexed load, ADD X3,X2,W3,UXTW #2; BR X3.
                load=0x78605823 if halfword else 0x38604823
                tail=([0x2a0003e4,load|0x43000] if copy else [load])
                words=[0x10004001,0x100000e2,0x7100081f,0x540000e8]+tail+[0x8b234843,0xd61f0060]
                br=4*(len(words)-1)
                far=0x438 if halfword else 48
                words.extend([0xffffffff]*(far//4+2-len(words)))
                for pc,value in ((32,1),(40,2),(far,3)):
                    words[pc//4:pc//4+2]=[0xd2800000|(value<<5),0xd65f03c0]
                data=struct.pack('<HHH',0,2,(far-32)//4) if halfword else bytes((0,2,4))
                def make(ws=words,table=data,flags='r'):
                    code=struct.pack('<'+'I'*len(ws),*ws)
                    return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                        Segment('table',0x800,table,len(table),flags)])
                with self.subTest(halfword=halfword,copy=copy):
                    im=make();source,g=generate(im)
                    self.assertEqual(g['recovered_switches'],[dict(pc=br,targets=[32,40,far])])
                    self.assertEqual(g['unsupported'],0)
                    for root in (4,8,12,16,br):
                        self.assertFalse(discover(im,extra_roots=(root,))['recovered_switches'])
                    for field,value in ((1,0xd2800002),(3,0x54000028), # unknown code base / alternate edge
                                        (br//4-1,0x8b234443)): # wrong ADD scale
                        changed=words.copy();changed[field]=value
                        self.assertFalse(discover(make(changed))['recovered_switches'])
                    if copy:
                        changed=words.copy() # Copy into the code base itself.
                        changed[4]=0x2a0003e2;changed[5]=load|0x23000
                        self.assertFalse(discover(make(changed))['recovered_switches'])
                    else:
                        changed=words.copy();changed[4]=load|0x3000 # X0 high bits unproven.
                        self.assertFalse(discover(make(changed))['recovered_switches'])
                    self.assertFalse(discover(make(flags='rw'))['recovered_switches'])
                    self.assertFalse(discover(make(table=data[:-1]))['recovered_switches'])
                    relocated=make()
                    relocated.relocations=[dict(target=0x800,type=1027,symbol_index=0,addend=32)]
                    self.assertFalse(discover(relocated)['recovered_switches'])
                    with tempfile.TemporaryDirectory() as tmp:
                        p=Path(tmp);(p/'image.c').write_text(source)
                        shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                        subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror',
                            '-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                        lib=C.CDLL(str(p/'image.so'))
                        lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                        lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                        memory=C.create_string_buffer(data)
                        for index,expected in ((0,1),(1,2),(2,3),(3,2),(0xffffffff,2),(1<<32,1)):
                            c=Context();c.pc=0x10000;c.x[0]=index;c.x[30]=0x30000;c.chain_budget=16
                            c.mem=C.addressof(memory);c.mem_size=len(data);c.mem_base_vaddr=0x10800
                            c.pending_svc=(1<<64)-1
                            lib.recomp_image_run_slice(C.byref(c))
                            self.assertEqual((c.x[0],c.pc,c.halted),(expected,0x30000,0))

    def test_compact_switch_recovery_and_native_execution(self):
        import ctypes as C
        from pathlib import Path
        import shutil,subprocess,tempfile
        from emit_c import generate
        from test_emit_c import Context,U64
        for halfword in (False,True):
            im=self.compact_switch_image(halfword);source,g=generate(im)
            self.assertEqual(g['recovered_switches'],[dict(pc=28,targets=[32,40,48])])
            self.assertEqual(g['unsupported'],0)
            self.assertEqual(discover(im,extra_roots=(16,))['recovered_switches'],[])
            with tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(source)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',str(p/'image.c'),'-o',str(p/'image.so')],check=True)
                lib=C.CDLL(str(p/'image.so'));lib.recomp_image_set_base.argtypes=[U64];lib.recomp_image_set_base(0x10000)
                lib.recomp_image_run_slice.argtypes=[C.POINTER(Context)]
                data=C.create_string_buffer(im.segments[1].data)
                for index,expected in ((0,1),(1,2),(2,3),(3,2),(0xffffffff,2),(1<<32,1)):
                    c=Context();c.pc=0x10000;c.x[0]=index;c.x[30]=0x30000
                    c.mem=C.addressof(data);c.mem_size=len(im.segments[1].data);c.mem_base_vaddr=0x10100
                    c.pending_svc=2**64-1;c.chain_budget=16
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.x[0],c.pc,c.halted),(expected,0x30000,0))
            # ADRP temporary register must not overwrite the guarded W index.
            import struct
            changed=bytearray(im.segments[0].data)
            struct.pack_into('<II',changed,8,0x90000000,0x91040001)
            original=im.segments[0].data;im.segments[0].data=bytes(changed)
            self.assertEqual(discover(im)['recovered_switches'],[])
            im.segments[0].data=original
            im.segments[1].flags='rw'
            self.assertEqual(discover(im)['recovered_switches'],[])

if __name__=='__main__':unittest.main()
