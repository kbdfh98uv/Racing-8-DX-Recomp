# SPDX-License-Identifier: GPL-3.0-or-later
import struct
import unittest
from unittest.mock import patch
import cfg
from audit_exefs import is_nso_metadata_entry
from cfg import discover,coverage_summary
from flow_decode import known_fallthrough,decode_for_cfg
from inspect_image import Image,Segment,ImageError
from emit_c import generate

def fixture(words, kind='ELF64'):
    code=struct.pack('<'+'I'*len(words),*words)
    return Image(kind,0,[Segment('text',0,code,len(code),'rx'),
                         Segment('data',0x100,bytes(16),16,'r')])

class Phase9TargetTests(unittest.TestCase):
    def test_masked_switch_and_unproven_abi_candidate_roots(self):
        # The table pointer lives in X19 across a call. AAPCS64 makes
        # the old base plausible but the actual callee may change it.
        words=[0x90000013,0x91040273,0x9400000e,0x7100081f,0x54000168,
               0x92407c04,0xb8a47a63,0x8b030263,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
               0xd2800060,0xd65f03c0,0xd65f03c0,0xd65f03c0]
        targets=[36,44,52]
        def make(ws=words,flags='r'):
            raw=struct.pack('<'+'I'*len(ws),*ws)
            table=struct.pack('<iii',*(pc-256 for pc in targets))
            return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                  Segment('table',256,table,len(table),flags)])
        for mask in (0x92407c04,0xd3407c04): # AND low 32, UXTW alias
            direct=words.copy();direct[2]=0xd503201f;direct[5]=mask
            self.assertEqual(discover(make(direct))['recovered_switches'],[dict(pc=32,targets=targets)])
        g=discover(make())
        self.assertFalse(g['recovered_switches'])
        self.assertFalse(any(i['pc'] in targets for i in g['instructions']))
        g=discover(make(),abi_switch_roots=True)
        self.assertEqual(g['abi_switch_candidates']['sites'],[dict(pc=32,targets=targets)])
        self.assertEqual(g['abi_switch_candidates']['added_roots'],targets)
        self.assertFalse(g['recovered_switches'])
        self.assertIn(dict(pc=32,target=None,kind='indirect'),g['unresolved'])
        self.assertTrue(all(pc in g['function_entries'] or pc in {i['pc'] for i in g['instructions']} for pc in targets))
        self.assertFalse(discover(make(flags='rw'),abi_switch_roots=True)['abi_switch_candidates']['sites'])
        self.assertFalse(discover(make(),extra_roots=(12,),abi_switch_roots=True)['abi_switch_candidates']['sites'])
        im=make();im.relocations=[dict(target=256,type=1027,symbol_index=0,addend=0)]
        self.assertFalse(discover(im,abi_switch_roots=True)['abi_switch_candidates']['sites'])
        # The actual native BR uses X3, not the candidate table values.
        # Feed it both a candidate and a different dynamic destination.
        import ctypes as C, tempfile, shutil
        from pathlib import Path
        from test_emit_c import Context
        from test_native_performance import compile_source
        code,_=generate(make(),abi_switch_roots=True,local_chains=True)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'switch.so')
                base=0x10000;lib.recomp_image_set_base(base)
                for target,offset,expected in ((44,256,True),(60,272,True),(80,272,False)):
                    mem=C.create_string_buffer(32)
                    struct.pack_into('<i',mem,offset-256+4,target-offset)
                    c=Context();c.pc=base+12;c.x[0]=0xffff00000001;c.x[19]=base+offset
                    c.mem=C.addressof(mem);c.mem_base_vaddr=base+256;c.mem_size=32
                    c.pending_svc=(1<<64)-1;c.chain_budget=6
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual(c.pc,base+target)
                    self.assertFalse(c.halted)
                    self.assertEqual(bool(lib.recomp_image_lookup(base+target)),expected)

    def test_switch_index_alias_before_compare_and_scheduled_guard_writes(self):
        # W4 is copied before CMP W0. Both incoming paths to the compare
        # preserve it, but an inserted independent write can invalidate it.
        words=[0x2a0003e4,0xb4000045,0xd503201f,0x90000001,0x91040021,
               0x7100081f,0xd503201f,0x54000168,0xb8a47823,0x8b010063,
               0xd61f0060,0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
               0xd2800060,0xd65f03c0,0xd503201f,0xd65f03c0]
        # B.HI from 28 to 72; table targets 44,52,60.
        targets=[44,52,60]
        def make(ws=words,flags='r'):
            raw=struct.pack('<'+'I'*len(ws),*ws)
            table=struct.pack('<iii',*(pc-256 for pc in targets))
            return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                  Segment('table',256,table,len(table),flags)])
        want=[dict(pc=40,targets=targets)]
        self.assertEqual(discover(make())['recovered_switches'],want)
        self.assertFalse(discover(make(),extra_roots=(8,))['recovered_switches'])
        self.assertFalse(discover(make(flags='rw'))['recovered_switches'])
        for pos,word in ((0,0xaa0003e4), # X copy does not prove zero-extension
                         (2,0xd2800024), # one incoming arm clobbers alias
                         (2,0xd2800020), # one arm changes compared value
                         (6,0xd2800024), # pre-guard alias clobber
                         (6,0xd2800021)): # pre-guard table base clobber
            bad=words.copy();bad[pos]=word
            with self.subTest(pos=pos,word=hex(word)):
                self.assertFalse(discover(make(bad))['recovered_switches'])

    def test_dense_block_marks_preserve_order_and_successors(self):
        nop,ret=0xd503201f,0xd65f03c0
        # Fallthrough to an explicit leader, conditional join, and backward
        # target already assigned when the later region is assembled.
        words=[nop,0x54000060,nop,0x14000002,nop,0x17fffffc,ret]
        for full in (False,True):
            im=fixture(words)
            expected=discover(im,extra_roots=[8,24],full_text_candidates=full)
            got=discover(im,extra_roots=[8,24],full_text_candidates=full,
                         compact_records=True)
            self.assertEqual(got['blocks'],expected['blocks'])
            self.assertEqual(got['unresolved'],expected['unresolved'])
            self.assertEqual([i['pc'] for i in got['instructions']],
                             [i['pc'] for i in expected['instructions']])

    def test_full_text_queue_keeps_order_and_excludes_already_scanned_roots(self):
        ret=0xd65f03c0
        low=struct.pack('<4I',ret,0x14000001,ret,0xffffffff)
        high=struct.pack('<3I',ret,0x14000001,ret)
        im=Image('ELF64',0,[Segment('upper',0x100000000,high,len(high),'rx'),
                           Segment('lower',0,low,len(low),'rx')])
        for compact in (False,True):
            g=discover(im,extra_roots=[0x100000000,8],max_instructions=7,
                       full_text_candidates=True,compact_records=compact)
            self.assertEqual(g['full_text_candidates']['added_roots'],
                             [4,0x100000004,0x100000008])
            self.assertEqual(g['full_text_candidates']['remaining_nonlowerable'],
                             {'unknown-or-data':1})
            self.assertEqual([i['pc'] for i in g['instructions']],
                             [0,4,8,0x100000000,0x100000004,0x100000008])

    def test_full_text_native_entry_envelope(self):
        # Indirect entry is not statically resolved. Both supported gap
        # words get exact native entries, but unknown words remain absent.
        im=fixture([0xd61f0000,0xd2800541,0xd65f03c0,0xffffffff,0])
        ordinary=discover(im)
        self.assertEqual(len(ordinary['instructions']),1)
        g=discover(im,full_text_candidates=True)
        self.assertFalse(g['complete'])
        self.assertEqual(g['full_text_candidates'],dict(aligned_slots=5,added_roots=[4,8],
            remaining_nonlowerable={'UDF':1,'unknown-or-data':1},missing_lowerable_slots=0,
            provenance='decoder-supported-address-envelope-not-runtime-reachability'))
        self.assertIn(dict(pc=0,kind='indirect',target=None),g['unresolved'])
        self.assertEqual(coverage_summary(im,g)['unclassified_slots'],2)
        with self.assertRaisesRegex(ImageError,'scan budget'):
            discover(im,max_instructions=3,full_text_candidates=True)
        # A candidate path that actually reaches unsupported bytes still
        # blocks generation. No stubs, fallback, or silent instruction skip.
        bad=fixture([0xd61f0000,0xd503201f,0xffffffff])
        with self.assertRaises(ImageError):generate(bad,full_text_candidates=True)
        import ctypes as C, tempfile, shutil
        from pathlib import Path
        from test_emit_c import Context
        from test_native_performance import compile_source
        code,_=generate(im,full_text_candidates=True,local_chains=True)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'envelope.so')
                base=0x10000;lib.recomp_image_set_base(base)
                for off,valid in ((0,True),(4,True),(8,True),(12,False),(16,False),(20,False),(5,False)):
                    self.assertEqual(bool(lib.recomp_image_lookup(base+off)),valid)
                c=Context();c.pc=base;c.x[0]=base+4;c.x[30]=base+20
                c.pending_svc=(1<<64)-1;c.chain_budget=3
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.x[1],c.pc,c.chain_budget,c.halted),(42,base+20,0,0))

    def test_new_fallthrough_classes_keep_lowering_blocked(self):
        for word,name in ((0x4c408fe0,'LD2_SP'),
                          (0x4c4083e0,'LD2_SP'),
                          (0xf98003e3,'PRFM_UNSIGNED'),(0xd50b7e20,'DC_CIVAC'),
                          (0xd50b7b29,'DC_CVAU'),(0xd5033b9f,'DSB_ISH'),
                          (0x0c000be0,'ST4_SP'),
                          (0xd50b7520,'IC_IVAU'),(0xd5033fdf,'ISB'),
                          (0x0c408be0,'LD2_SP')):
            with self.subTest(word=hex(word)):
                self.assertEqual(known_fallthrough(word),name)
                self.assertEqual(decode_for_cfg(word,0).flow,'next')
                im=fixture([word,0xd65f03c0]);g=discover(im)
                self.assertEqual(g['unsupported'],1)
                self.assertEqual(coverage_summary(im,g)['recognized_unlowered_slots'],1)
                with self.assertRaises(ImageError):generate(im)
        for word in (0x5e000400,0x5e100400,0x0f008400,0x0f408400,0x0f009c00,0x0f409c00,
                     0xffffffff,0x00000000):
            self.assertIsNone(known_fallthrough(word),hex(word))

    def test_coverage_summary_instruction_passes(self):
        class Counted(list):
            scans=0
            def __iter__(self):
                self.scans+=1
                return super().__iter__()
        for words,scans in (([0xd503201f,0xd65f03c0],1),
                            ([0xd5033f9f,0xffffffff,0xd65f03c0],2)):
            image=fixture(words)
            graph=discover(image,extra_roots=tuple(range(0,len(words)*4,4)))
            graph['instructions']=instructions=Counted(graph['instructions'])
            report=coverage_summary(image,graph)
            self.assertEqual(instructions.scans,scans)
            self.assertEqual(report['recognized_unlowered_slots'],scans-1)
            self.assertEqual(report['unknown_encoding_slots'],scans-1)
            self.assertEqual(report['decoded_slots'],len(words))
            if scans==2:
                self.assertEqual(report['unsupported_locations'],
                    [dict(pc=0,word=words[0]),dict(pc=4,word=words[1])])

    def test_joined_address_proof_and_revalidation(self):
        # CBZ W0,+12; ADR X3,target; B join; ADR X3,target;
        # BR X3; data; target RET; another RET.
        words=[0x34000060,0x100000a3,0x14000002,0x10000063,
               0xd61f0060,0xffffffff,0xd65f03c0,0xd65f03c0]
        im=fixture(words)
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=16,target=24)])
        self.assertEqual(discover(im,extra_roots=(16,))['recovered_indirect'],[])
        words[3]=0x10000083 # other arm targets 28
        g=discover(fixture(words))
        self.assertEqual(g['recovered_indirect'],[])
        self.assertEqual(g['recovered_target_sets'],[dict(pc=16,targets=[24,28])])
        words[3]=0xd2800003 # clobbered register
        self.assertEqual(discover(fixture(words))['recovered_indirect'],[])

    def test_vector_register_ops_preserve_indirect_addresses_at_join(self):
        # Both incoming paths set X3; the intervening instruction writes V3.
        from aarch64 import decode
        variants=((0x4f000423,'VMOV_IMM'),(0x0f208403,'VSHRN'),
                  (0x0f10a403,'VSHLL'),(0x5e010403,'VDUP_SCALAR'),
                  (0x6e010403,'VINS_LANE'),(0x4e209803,'VCMP_ZERO'))
        for word,op in variants:
            with self.subTest(op=op):
                self.assertEqual(decode(word,16).op,op)
                words=[0x34000060,0x100000a3,0x14000002,0x100000a3,word,
                       0xd61f0060,0xd65f03c0,0xd65f03c0,0xd65f03c0]
                im=fixture(words)
                self.assertEqual(discover(im)['recovered_target_sets'],[dict(pc=20,targets=[24,32])])
                self.assertFalse(discover(im,extra_roots=(16,))['recovered_target_sets'])
                im.relocations=[dict(target=16,type=1027,symbol_index=0,addend=0x100)]
                self.assertFalse(discover(im)['recovered_target_sets'])
                words[3]=0x10000063 # Both addresses now point to 24.
                g=discover(fixture(words))
                self.assertEqual(g['recovered_indirect'],[dict(pc=20,target=24)])
        for word,op in ((0x4e083c03,'VUMOV'),(0x4c9f7063,'VSTRUCT'),
                        (0x9e660003,'FMOV_BITS')):
            with self.subTest(op=op):
                self.assertEqual(decode(word,16).op,op)
                words=[0x34000060,0x100000a3,0x14000002,0x100000a3,word,
                       0xd61f0060,0xd65f03c0,0xd65f03c0,0xd65f03c0]
                g=discover(fixture(words))
                self.assertFalse(g['recovered_target_sets'])
                self.assertFalse(g['recovered_indirect'])
                self.assertIn(dict(pc=20,target=None,kind='indirect'),g['unresolved'])

    def test_constant_slot_proof_survives_local_vector_work(self):
        # ADR X1,table; MOVZ W2,#2; MOVI V2.4S,#1;
        # LDR X3,[X1,X2,LSL #3]; BR X3; unreachable; target.
        words=[0x10000801,0x52800042,0x4f000422,0xf8627823,
               0xd61f0060,0xffffffff,0xd65f03c0]
        rel=dict(target=0x110,type=1027,symbol_index=0,addend=24)
        def make(ws=words,flags='r',records=(rel,)):
            im=fixture(ws);im.segments[1]=Segment('pointer',0x100,bytes(24),24,flags)
            im.relocations=list(records)
            return im
        im=make()
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=16,target=24)])
        for pc in (4,8,12):
            self.assertFalse(discover(im,extra_roots=(pc,))['recovered_indirect'])
        for changed in (make(flags='rw'),make(records=()),make(records=(rel,rel)),
                        make(records=(rel,dict(rel,target=8))),
                        make(words[:2]+[0x4e083c02]+words[3:])): # UMOV X2,V0.D[0]
            self.assertFalse(discover(changed)['recovered_indirect'])

    def test_vector_scheduling_inside_switch_guard(self):
        # ADR X1,table; CMP W0,#2; MOVI V0.4S,#1; B.HI default;
        # SHRN V1; LDRSW X3,[X1,W0,UXTW #2]; ADD X3,X3,X1; BR X3.
        words=[0x10000801,0x7100081f,0x4f000420,0x54000128,0x0f208401,
               0xb8a05823,0x8b010063,0xd61f0060]+[0xd65f03c0]*5
        def make(ws=words,flags='r'):
            im=fixture(ws);im.segments[1]=Segment('offsets',0x100,
                struct.pack('<iii',32-256,40-256,48-256),12,flags)
            return im
        self.assertEqual(discover(make())['recovered_switches'],[dict(pc=28,targets=[32,40,48])])
        for pc in (8,12,16,20):
            self.assertFalse(discover(make(),extra_roots=(pc,))['recovered_switches'])
        self.assertFalse(discover(make(flags='rw'))['recovered_switches'])
        for idx,word in ((2,0x3100001f),(2,0x4e083c00),(4,0x4e083c00),(3,0x54000028)):
            modified=words.copy();modified[idx]=word
            self.assertFalse(discover(make(modified))['recovered_switches'])

    def test_vector_work_preserves_pre_guard_index_width(self):
        # MOV W0,W0; MOVI V0.4S,#1; CMP W0,#2; B.HI default;
        # ADRP/ADD X1,base; LDRSW X3,[X1,X0,LSL #2]; ADD X3,X3,X1; BR X3.
        words=[0x2a0003e0,0x4f000420,0x7100081f,0x54000108,0x90000001,
               0x91040021,0xb8a07823,0x8b010063,0xd61f0060]+[0xd65f03c0]*5
        def make(ws):
            im=fixture(ws);im.segments[1].data=struct.pack('<iii',36-256,44-256,52-256)
            return im
        self.assertEqual(discover(make(words))['recovered_switches'],
                         [dict(pc=32,targets=[36,44,52])])
        self.assertFalse(discover(make(words),extra_roots=(4,))['recovered_switches'])
        words[1]=0x4e083c00 # UMOV X0,V0.D[0] overwrites the high half.
        self.assertFalse(discover(make(words))['recovered_switches'])

    def test_joined_immutable_pointer_slots(self):
        # CBZ W0,12; ADR X1,0x100; B 16; ADR X1,0x108;
        # LDR X3,[X1]; BR X3; two RET targets.
        words=[0x34000060,0x100007e1,0x14000002,0x100007e1,
               0xf9400023,0xd61f0060,0xd65f03c0,0xd65f03c0]
        im=fixture(words)
        a=dict(target=0x100,type=1027,symbol_index=0,addend=24)
        b=dict(a,target=0x108,addend=28)
        im.relocations=[a,b]
        self.assertEqual(discover(im)['recovered_target_sets'],[dict(pc=20,targets=[24,28])])
        im.relocations=[a,dict(b,addend=24)]
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=20,target=24)])
        im.relocations=[a,b]
        self.assertFalse(discover(im,extra_roots=(16,))['recovered_target_sets'])
        im.segments[1].flags='rw'
        self.assertFalse(discover(im)['recovered_target_sets'])
        im.segments[1].flags='r'
        for rels in ([a], [a,b,dict(b)], [a,dict(b,target=0x104)], [a,dict(b,type=1026,symbol_index=0)]):
            im.relocations=rels
            g=discover(im)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])

    def test_masked_readonly_pointer_table(self):
        # ADR X1,0x100; AND W2,W0,#3; LDR X3,[X1,W2,UXTW #3]; BR X3.
        words=[0x10000801,0x12000402,0xf8625823,0xd61f0060]+[0xd65f03c0]*4
        rels=[dict(target=0x100+8*i,type=1027,symbol_index=0,addend=16+4*i) for i in range(4)]
        def make(ws=words,records=rels,flags='r',size=32):
            im=fixture(ws); im.segments[1]=Segment('targets',0x100,bytes(size),size,flags)
            im.relocations=records
            return im
        g=discover(make())
        self.assertEqual(g['recovered_target_sets'],[dict(pc=12,targets=[16,20,24,28])])
        self.assertNotIn(dict(pc=12,target=None,kind='indirect'),g['unresolved'])
        g=discover(make(records=[dict(r,addend=16) for r in rels]))
        self.assertEqual(g['recovered_indirect'],[dict(pc=12,target=16)])
        def unresolved(im, **kw):
            g=discover(im,**kw)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])
            self.assertIn(dict(pc=12,target=None,kind='indirect'),g['unresolved'])
        unresolved(make(),extra_roots=(8,))
        unresolved(make(flags='rw'))
        unresolved(make(size=24))
        unresolved(make(records=rels[:-1]))
        unresolved(make(records=rels+[dict(rels[-1])]))
        unresolved(make(records=rels[:-1]+[dict(rels[-1],addend=0x100)]))
        unresolved(make(records=rels+[dict(rels[-1],target=4)]))
        for new_and in (0xd503201f,0x12001002,0x12000401):
            unresolved(make(ws=words[:1]+[new_and]+words[2:]))
        unresolved(make(ws=words[:2]+[0xf8624823]+words[3:]))

    def test_guarded_readonly_pointer_table(self):
        # ADR X1,table; CMP W2,#3; B.HI default;
        # LDR X3,[X1,W2,UXTW #3]; BR X3; four targets plus default.
        words=[0x10000801,0x71000c5f,0x540000e8,0xf8625823,0xd61f0060]+[0xd65f03c0]*5
        rels=[dict(target=0x100+8*i,type=1027,symbol_index=0,addend=20+4*i) for i in range(4)]
        def make(ws=words, records=rels, flags='r'):
            im=fixture(ws);im.segments[1]=Segment('table',0x100,bytes(32),32,flags)
            im.relocations=records
            return im
        expected=[dict(pc=16,targets=[20,24,28,32])]
        self.assertEqual(discover(make())['recovered_target_sets'],expected)
        hs=words.copy();hs[1:3]=[0x7100105f,0x540000e2] # B.HS with exclusive end
        self.assertEqual(discover(make(hs))['recovered_target_sets'],expected)
        wide=words.copy();wide[1]=0xf1000c5f;wide[3]=0xf8627823 # CMP X2, X index
        self.assertEqual(discover(make(wide))['recovered_target_sets'],expected)
        def unresolved(img, **kw):
            g=discover(img,**kw)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])
            self.assertIn(dict(pc=16,target=None,kind='indirect'),g['unresolved'])
        unresolved(make(),extra_roots=(8,))
        unresolved(make(),extra_roots=(12,))
        unresolved(make(flags='rw'))
        unresolved(make(records=rels[:-1]))
        for at,w in ((1,0x71000c3f),(1,0x71000c40),(2,0x54000028),
                     (2,0x540000ec),(3,0xf8627823)):
            bad=words.copy();bad[at]=w
            unresolved(make(bad))

    def test_taken_guard_readonly_pointer_table(self):
        # ADR; CMP W2,#3; B.LS table; default RET; LDR; BR; four RETs.
        words=[0x10000801,0x71000c5f,0x54000049,0xd65f03c0,
               0xf8625823,0xd61f0060]+[0xd65f03c0]*4
        rels=[dict(target=0x100+8*i,type=1027,symbol_index=0,addend=24+4*i)
              for i in range(4)]
        def make(changes=(), flags='r', records=rels):
            ws=words.copy()
            for idx,word in changes:ws[idx]=word
            im=fixture(ws);im.segments[1]=Segment('table',0x100,bytes(32),32,flags)
            im.relocations=records
            return im
        expected=[dict(pc=20,targets=[24,28,32,36])]
        self.assertEqual(discover(make())['recovered_target_sets'],expected)
        lo=((1,0x7100105f),(2,0x54000043))
        self.assertEqual(discover(make(lo))['recovered_target_sets'],expected)
        wide=((1,0xf1000c5f),(4,0xf8627823))
        self.assertEqual(discover(make(wide))['recovered_target_sets'],expected)
        def unresolved(im, **kwargs):
            graph=discover(im,**kwargs)
            self.assertFalse(graph['recovered_target_sets'])
            self.assertFalse(graph['recovered_indirect'])
            self.assertIn(dict(pc=20,target=None,kind='indirect'),graph['unresolved'])
        unresolved(make(),extra_roots=(8,))
        unresolved(make(),extra_roots=(16,))
        unresolved(make(flags='rw'))
        unresolved(make(records=rels[:-1]))
        unresolved(make(records=rels+[dict(rels[-1],target=8)]))
        unresolved(make(((3,0x14000001),)))  # Both guard arms reach the load.
        unresolved(make(((4,0xf8627823),)))  # X2 high half unproven.
        for cond in (2,8,11,13):  # Inverted unsigned and signed conditions.
            unresolved(make(((2,0x54000040|cond),)))

    def test_joined_readonly_pair_load_targets(self):
        # CBZ W0,12; ADR X1,0x100; B 16; ADR X1,0x110;
        # LDP X3,X4,[X1]; BR X4; MOV X0,#1; RET; MOV X0,#2; RET.
        words=[0x34000060,0x100007e1,0x14000002,0x10000821,
               0xa9401023,0xd61f0080,0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0]
        def make(ws=words, flags='r', size=32):
            im=fixture(ws)
            im.segments[1]=Segment('pairs',0x100,bytes(size),size,flags)
            return im
        def rel(slot,target):
            return dict(target=slot,type=1027,symbol_index=0,addend=target)
        a,b=rel(0x108,24),rel(0x118,32)
        im=make();im.relocations=[a,b]
        g=discover(im)
        self.assertEqual(g['recovered_target_sets'],[dict(pc=20,targets=[24,32])])
        self.assertNotIn(dict(pc=20,target=None,kind='indirect'),g['unresolved'])
        # Either destination can be selected and the unselected half need not
        # hold a pointer.
        first=make(words[:5]+[0xd61f0060]+words[6:])
        first.relocations=[rel(0x100,24),rel(0x110,32)]
        self.assertEqual(discover(first)['recovered_target_sets'],[dict(pc=20,targets=[24,32])])
        im.relocations=[a,dict(b,addend=24)]
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=20,target=24)])
        def unresolved(img, **kw):
            g=discover(img,**kw)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])
            self.assertIn(dict(pc=20,target=None,kind='indirect'),g['unresolved'])
        for records in ([a],[a,b,dict(b)],[a,rel(0x118,0x100)],[a,b,rel(16,24)]):
            im.relocations=records
            unresolved(im)
        im.relocations=[a,b]
        unresolved(im,extra_roots=(16,))
        # A valid signed pair offset or a destination that also supplies the
        # base does not invalidate the proof when there is no writeback.
        offset=make(words[:4]+[0xa9411021]+words[5:],size=48)
        offset.relocations=[rel(0x118,24),rel(0x128,32)]
        self.assertEqual(discover(offset)['recovered_target_sets'],[dict(pc=20,targets=[24,32])])
        unaligned=make(words[:3]+[0x10000841]+words[4:],size=36)
        unaligned.relocations=[a,rel(0x11c,32)]
        unresolved(unaligned)
        im.segments[1].flags='rw'
        unresolved(im)
        for replacement in (0xa8c01023,0xa9c01023,0x29401023): # writeback or 32-bit pair
            im=make(words[:4]+[replacement]+words[5:]);im.relocations=[a,b]
            unresolved(im)
        # The selected first slot alone cannot justify a pair spanning two
        # backing segments; one immutable segment must contain the whole read.
        first.segments[1]=Segment('pairs',0x100,bytes(24),24,'r')
        first.segments.append(Segment('next',0x118,bytes(8),8,'r'))
        unresolved(first)

    def test_joined_two_level_immutable_pointer_slots(self):
        # Join two ADRs before LDR X3,[X1]; LDR X3,[X3,#8]; BR X3.
        # Every candidate table slot must independently prove its target.
        words=[0x34000060,0x100007e1,0x14000002,0x100007e1,
               0xf9400023,0xf9400463,0xd61f0060,0xd65f03c0,0xd65f03c0]
        im=fixture(words)
        im.segments.append(Segment('tables',0x110,bytes(32),32,'r'))
        def rel(slot,target):
            return dict(target=slot,type=1027,symbol_index=0,addend=target)
        full=[rel(0x100,0x110),rel(0x108,0x120),rel(0x118,28),rel(0x128,32)]
        im.relocations=full
        self.assertEqual(discover(im)['recovered_target_sets'],[dict(pc=24,targets=[28,32])])
        self.assertFalse(discover(im,extra_roots=(16,))['recovered_target_sets'])
        im.relocations=full[:-1]+[rel(0x128,28)]
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=24,target=28)])
        im.relocations=full
        for segment in im.segments[1:]:
            segment.flags='rw'
            g=discover(im)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])
            segment.flags='r'
        for candidate in (full[:-1],full+[full[-1]],full[:-1]+[rel(0x128,0x110)]):
            im.relocations=candidate
            g=discover(im)
            self.assertFalse(g['recovered_target_sets'])
            self.assertFalse(g['recovered_indirect'])

    def test_joined_three_level_pointer_exceeds_proof_depth(self):
        words=[0x34000060,0x100007e1,0x14000002,0x100007e1,
               0xf9400023,0xf9400463,0xf9400063,0xd61f0060,0xd65f03c0]
        im=fixture(words)
        im.segments.append(Segment('tables',0x110,bytes(48),48,'r'))
        im.relocations=[dict(target=slot,type=1027,symbol_index=0,addend=target)
                        for slot,target in ((0x100,0x110),(0x108,0x120),
                                            (0x118,0x130),(0x128,0x138),
                                            (0x130,32),(0x138,32))]
        g=discover(im)
        self.assertIn(dict(pc=28,target=None,kind='indirect'),g['unresolved'])
        self.assertFalse(g['recovered_target_sets'])
        self.assertFalse(g['recovered_indirect'])

    def test_relocated_instruction_is_not_static_proof(self):
        # A relocation footprint covering ADR or BR invalidates the
        # instruction-derived address even when original bytes decode.
        words=[0x10000043,0xd61f0060,0xd65f03c0]
        im=fixture(words)
        self.assertEqual(discover(im)['recovered_indirect'],[dict(pc=4,target=8)])
        for pc in (0,4):
            im.relocations=[dict(target=pc,type=1027,symbol_index=0,addend=8)]
            g=discover(im)
            self.assertFalse(g['recovered_indirect'])
            self.assertFalse(g['recovered_target_sets'])
            self.assertIn(dict(pc=4,target=None,kind='indirect'),g['unresolved'])

    def test_compact_predecessors_preserve_joins_and_address_zero(self):
        edges={0:[(4,'fallthrough'),(8,'branch'),(4,'branch'),(16,'branch')],
               12:[(4,'branch'),(4,'fallthrough')],
               20:[(4,'branch'),(8,'call')],24:None,28:(0,'branch')}
        index=cfg._predecessors(edges)
        self.assertEqual(index.get(4),[0,12,20])
        self.assertEqual(index.get(8),[0,20])
        self.assertEqual(index.get(16),(0,))
        self.assertEqual(index.only(16),0)
        self.assertEqual(index.get(0),(28,))
        self.assertIsNone(index.get(24))
        self.assertIsNone(index.only(4))
        self.assertIsNone(index.get(28))
        self.assertEqual(index.get(28,()),())

    def test_compact_edges_keep_public_successor_order_and_kind(self):
        # CBZ W0,+4 reaches the same address via two distinct edge kinds.
        # The successor list keeps both in discovery order; RET has none.
        im=fixture([0x34000020,0xd65f03c0])
        full=discover(im)
        self.assertEqual(full['blocks'],[
            dict(start=0,pcs=[0],successors=[
                dict(target=4,kind='branch'),dict(target=4,kind='fallthrough')]),
            dict(start=4,pcs=[4],successors=[]),
        ])
        self.assertEqual(discover(im,build_blocks=False)['blocks'],[])

    def test_single_exit_and_empty_terminal_export(self):
        im=fixture([0x14000002,0x00000000,0xd65f03c0])
        self.assertEqual(discover(im)['blocks'],[
            dict(start=0,pcs=[0],successors=[dict(target=8,kind='branch')]),
            dict(start=8,pcs=[8],successors=[]),
        ])

    def test_compact_fallthrough_preserves_edge_kind_and_join(self):
        # The lone fallthrough to address 0 is not an empty edge.
        self.assertEqual(cfg._outgoing(0),((0,'fallthrough'),))
        cases=(
            {0:(8,'branch'),4:8,8:[(12,'branch'),(12,'fallthrough')]},
            {4:8,0:(8,'branch'),8:[(12,'branch'),(12,'fallthrough')]},
        )
        for edges in cases:
            index=cfg._predecessors(edges)
            self.assertEqual(list(index[8]),list(edges)[:2])
            self.assertIsNone(index.only(8))
            self.assertEqual(index.only(12),8)
        # CBZ W0,+4 has a branch and a fallthrough to the same destination.
        # A normal NOP fallthrough reaches an independent root at +8.
        graph=discover(fixture([0x34000020,0xd503201f,0xd65f03c0]),
                       extra_roots=(8,))
        by_start={b['start']:b['successors'] for b in graph['blocks']}
        self.assertEqual(by_start[0],[dict(target=4,kind='branch'),
                                     dict(target=4,kind='fallthrough')])
        self.assertEqual(by_start[4],[dict(target=8,kind='fallthrough')])

    def test_predecessors_reused_when_edges_stable(self):
        # ADR X3,+8; BR X3; RET.
        im=fixture([0x10000043,0xd61f0060,0xd65f03c0])
        with patch.object(cfg,'_predecessors',wraps=cfg._predecessors) as index:
            result=discover(im,build_blocks=False)
        self.assertEqual(result['recovered_indirect'],[dict(pc=4,target=8)])
        self.assertEqual(index.call_count,2) # fixpoint required two rounds

    def test_predecessors_rebuilt_after_retraction(self):
        im=fixture([0x10000043,0xd61f0060,0xd65f03c0])
        indices=[]
        original=cfg._predecessors
        def record(edges):
            result=original(edges)
            indices.append(result)
            return result
        # Force an initially proven edge to lose its proof at final validation.
        with patch.object(cfg,'_predecessors',side_effect=record), \
             patch.object(cfg,'recover',side_effect=(8,None)), \
             patch.object(cfg,'prove_address_before',return_value=None):
            result=discover(im)
        self.assertEqual(len(indices),3)
        self.assertEqual(indices[-2].get(8),(4,))
        self.assertIsNone(indices[-1].get(8))
        self.assertEqual(result['recovered_indirect'],[])
        self.assertIn(dict(pc=4,target=None,kind='indirect'),result['unresolved'])

    def test_retracted_destinations_do_not_inherit_incoming_registers(self):
        def adr(pc, dest, reg):
            imm=(dest-pc)&((1<<21)-1)
            return 0x10000000|((imm&3)<<29)|((imm>>2)<<5)|reg
        def branch(pc, dest):
            return 0x14000000|(((dest-pc)//4)&((1<<26)-1))
        def br(reg):
            return 0xd61f0000|(reg<<5)
        words=[0xd65f03c0]*26
        for pc,word in {
            0:adr(0,32,3), 4:adr(4,40,4), 8:br(3), 32:br(4),
            64:adr(64,80,6), 68:br(6), 80:adr(80,96,7), 84:br(7),
            96:adr(96,40,4), 100:branch(100,8),
        }.items():
            words[pc//4]=word
        im=fixture(words)
        # Without the late path, PC 32 legitimately inherits X4 from PC 8.
        known=discover(im)
        self.assertEqual(known['recovered_indirect'],[dict(pc=8,target=32),dict(pc=32,target=40)])
        # The path via 64 -> 80 -> 96 joins PC 8 without defining X3. It
        # still defines the same X4, so a one-pass check against the old
        # predecessor map would incorrectly keep the edge from PC 32.
        g=discover(im,extra_roots=(64,),diagnostics=True)
        self.assertEqual(g['recovered_indirect'],[dict(pc=68,target=80),dict(pc=84,target=96)])
        self.assertIn(dict(pc=8,target=None,kind='indirect'),g['unresolved'])
        self.assertIn(dict(pc=32,target=None,kind='indirect'),g['unresolved'])
        self.assertIn(dict(pc=32,kind='indirect',origin='incoming-register',register=4),
                      g['indirect_sites'])
        self.assertTrue({32,40}.issubset(i['pc'] for i in g['instructions']))

        # Each chain node sets up the destination two jumps ahead; losing
        # its predecessor invalidates one more edge per round. Check that
        # the bounded fallback preserves decoded code but not stale facts.
        chain=[0xd65f03c0]*64
        layout={0:adr(0,32,3),4:adr(4,48,4),8:br(3),144:adr(144,160,16),
                148:br(16),160:adr(160,192,17),164:br(17),192:adr(192,48,4),196:branch(196,8)}
        for i in range(5):
            pc=32+16*i
            layout.update({pc:adr(pc,pc+32,5+i),pc+4:br(4+i)})
        for pc,word in layout.items():
            chain[pc//4]=word
        im=fixture(chain)
        self.assertEqual(len(discover(im)['recovered_indirect']),6)
        g=discover(im,extra_roots=(144,),diagnostics=True)
        self.assertFalse(g['recovered_indirect'])
        self.assertEqual(len(g['indirect_sites']),8)
        self.assertTrue({32,48,64,80,96,112,144,160,192}.issubset(i['pc'] for i in g['instructions']))

    def test_inline_literal_indirect_link_and_stack_store(self):
        # BL+8; literal; LDR W0,[LR]; SXTW; ADD; STP X0,X1,[SP,#-16]!;
        # BLR X3; RET. BLR stays unresolved.
        words=[0x94000002,0x100,0xb94003c0,0x93407c00,0x8b1e0000,
               0xa9bf07e0,0xd63f0060,0xd65f03c0]
        im=fixture(words);g=discover(im)
        self.assertEqual(g['inline_link_literals'],[dict(pc=0,literal=4,address=0x104,link_overwritten_at=24)])
        self.assertNotIn(4,[i['pc'] for i in g['instructions']])
        self.assertIn(dict(pc=24,target=None,kind='indirect_call'),g['unresolved'])
        words[6]=0xd63f03c0 # BLR LR reads the old link as target
        self.assertEqual(discover(fixture(words))['inline_link_literals'],[])
        words[6]=0xd63f0060;words[5]=0xa9bf7be0 # STP X0,LR,[SP,#-16]!
        self.assertEqual(discover(fixture(words))['inline_link_literals'],[])

    def test_inline_literal_conflict_is_not_suppressed(self):
        # Prefix consumes the inline word via LR; later BR may return to it.
        im=fixture([0x94000002,0x100,0xb94003c0,0x93407c00,0x8b1e0000,0xd61f0060])
        g=discover(im,diagnostics=True)
        self.assertEqual(g['inline_link_literals'],[])
        self.assertEqual(g['unknown_evidence'][0]['category'],'inline-literal-with-unproven-exclusion')
        self.assertEqual(g['unknown_evidence'][0]['incoming'],[dict(pc=0,kind='fallthrough')])
        self.assertEqual(g['unknown_evidence'][0]['pc'],4)
        self.assertEqual(g['indirect_sites'][0]['register'],3)
        self.assertIn(dict(pc=20,target=None,kind='indirect'),g['unresolved'])
        self.assertEqual(discover(im)['unsupported'],1)

    def test_unknown_root_and_inbound_evidence(self):
        im=fixture([0x14000001,0,0xd65f03c0])
        g=discover(im,extra_roots=(4,),diagnostics=True)
        self.assertEqual(g['unknown_evidence'],[dict(pc=4,word=0,category='udf-or-data',
            root=True,incoming=[dict(pc=0,kind='branch')],inline_literal=None)])
        self.assertEqual(g['unsupported'],1)

    def test_metadata_implicit_root_is_not_an_explicit_exclusion(self):
        im=fixture([0,8,0x30444f4d,0xd65f03c0],kind='NSO0')
        self.assertTrue(is_nso_metadata_entry(im,'main'))
        self.assertFalse(is_nso_metadata_entry(im,'rtld'))
        g=discover(im,extra_roots=(12,),seed_entry=False)
        self.assertEqual([i['pc'] for i in g['instructions']],[12])
        self.assertIn(0,[i['pc'] for i in discover(im,extra_roots=(0,12),seed_entry=False)['instructions']])
        im.symbols=[dict(defined=True,type=2,value=0)]
        self.assertIn(0,[i['pc'] for i in discover(im,extra_roots=(12,),seed_entry=False)['instructions']])
        im=fixture([0,8,0x30444f4e,0xd65f03c0],kind='NSO0')
        self.assertFalse(is_nso_metadata_entry(im,'main'))

    def test_closed_branch_region_and_candidate_tail(self):
        # BL to a closed conditional region with a self-loop at both exits.
        words=[0x94000002,0xffffffff,0x34000040,0x14000000,0x14000000]
        im=fixture(words);g=discover(im)
        self.assertEqual(g['proven_nonreturn_calls'],[dict(pc=0,target=8)])
        self.assertNotIn(4,[i['pc'] for i in g['instructions']])
        self.assertIn(4,[i['pc'] for i in discover(im,extra_roots=(4,))['instructions']])
        for replacement in (0xd65f03c0,0xd61f0060,0xd4000001,0x94000000,0x14000002):
            altered=words.copy();altered[-1]=replacement
            self.assertFalse(discover(fixture(altered))['proven_nonreturn_calls'])
        im.relocations=[dict(target=8,type=1027,symbol_index=0,addend=0)]
        self.assertFalse(discover(im)['proven_nonreturn_calls'])
        tail=discover(fixture([0x14000002,0xffffffff,0xd65f03c0]),extra_roots=(8,))
        self.assertEqual(tail['branch_to_entry_candidates'],1)

    def test_nonreturn_region_can_include_bounded_scalar_updates(self):
        # BL enters a counter loop. Both branch outcomes stay in the region.
        # SUBS W0,W0,#1; B.NE to SUBS; B to itself.
        words=[0x94000002,0xffffffff,0x71000400,0x54ffffe1,0x14000000]
        graph=discover(fixture(words))
        self.assertEqual(graph['proven_nonreturn_calls'],[dict(pc=0,target=8)])
        self.assertNotIn(4,[ins['pc'] for ins in graph['instructions']])
        self.assertIn(4,[ins['pc'] for ins in discover(fixture(words),extra_roots=(4,))['instructions']])
        for update in (0xd280001e,0x910043ff,0xf9400000,0xd4200000,0xffffffff):
            with self.subTest(update=hex(update)):
                graph=discover(fixture(words[:2]+[update]+words[3:]))
                self.assertFalse(graph['proven_nonreturn_calls'])
                self.assertIn(4,[ins['pc'] for ins in graph['instructions']])
        # A return on either path invalidates the proof, regardless of flags.
        self.assertFalse(discover(fixture(words[:-1]+[0xd65f03c0]))['proven_nonreturn_calls'])
        im=fixture(words)
        im.relocations=[dict(target=8,type=1027,symbol_index=0,addend=8)]
        self.assertFalse(discover(im)['proven_nonreturn_calls'])

    def test_nonreturn_wrapper_one_forward_call(self):
        # Outer BL calls a register-only wrapper ending in another BL.
        # Neither continuation is ordinary code unless seeded separately.
        # The nested target branches back to itself.
        words=[0x94000003,0xffffffff,0xd65f03c0,
               0xd2800020,0x94000003,0xffffffff,0xd65f03c0,
               0x14000000]
        g=discover(fixture(words))
        self.assertEqual(g['proven_nonreturn_calls'],[dict(pc=0,target=12),dict(pc=16,target=28)])
        self.assertEqual([i['pc'] for i in g['instructions']],[0,12,16,28])
        g=discover(fixture(words),extra_roots=(4,20))
        self.assertIn(4,[i['pc'] for i in g['instructions']])
        self.assertIn(20,[i['pc'] for i in g['instructions']])

        def retains_outer_continuation(ws, relocs=()):
            im=fixture(ws);im.relocations=list(relocs)
            g=discover(im)
            self.assertNotIn(dict(pc=0,target=12),g['proven_nonreturn_calls'])
            self.assertIn(4,[i['pc'] for i in g['instructions']])

        for replacement in (0xd65f03c0,0xd61f0060,0xd4200000):
            retains_outer_continuation(words[:-1]+[replacement])
        # The conditional wrapper can take an escaping return; knowing that
        # the other arm cannot return is not enough.
        retains_outer_continuation(words[:3]+[0x34000060]+words[4:])
        retains_outer_continuation(words[:4]+[0x97ffffff]+words[5:])
        retains_outer_continuation(words[:-1]+[0x94000001,0x14000000])
        retains_outer_continuation(words,[dict(target=16,type=1027,symbol_index=0,addend=28)])

    def test_nonreturn_wrapper_shares_instruction_budget(self):
        from recover_targets import closed_branch_region, RelocationIndex
        # Two wrapper instructions plus two callee instructions.
        im=fixture([0xd503201f,0x94000002,0xd65f03c0,0xd503201f,0x14000000])
        executable=lambda pc:pc%4==0 and 0<=pc<20
        self.assertTrue(closed_branch_region(im,0,executable,RelocationIndex([]),budget=4))
        self.assertFalse(closed_branch_region(im,0,executable,RelocationIndex([]),budget=3))

    def test_relocated_call_site_does_not_prove_nonreturn(self):
        im=fixture([0x94000002,0xd65f03c0,0x14000000])
        # Parsed bytes at the target still form a closed region, but a write
        # overlapping the BL means the decoded call cannot prove its target.
        im.relocations=[dict(target=0,type=1027,symbol_index=0,addend=8)]
        graph=discover(im)
        self.assertFalse(graph['proven_nonreturn_calls'])
        self.assertIn(4,[i['pc'] for i in graph['instructions']])

    def test_double_read_storage_is_diagnostic_only(self):
        # LDR X1,[X0/SP]; LDR X3,[X1,#16]; BR X3.
        last=[0xf9400823,0xd61f0060]
        cases=[(fixture([0xf9400001]+last),'unproven-base'),
               (fixture([0xf94003e1]+last),'stack-based'),
               (fixture([0xa94007e0]+last),'stack-based'), # LDP X0,X1,[SP]
               (fixture([0xb9400001]+last),'not-pointer-width')]
        for flags,expected in (('r','readonly-without-pointer-proof'),('rw','not-readonly-backed')):
            im=fixture([0x10000800,0xf9400001]+last)
            im.segments[1].flags=flags
            cases.append((im,expected))
        im=fixture([0x58000801]+last) # LDR X1, literal at 0x100.
        im.relocations=[dict(target=0x100,type=1027,symbol_index=0,addend=0x108)]
        cases.append((im,'readonly-initial-pointer'))
        for im,expected in cases:
            with self.subTest(expected=expected):
                checked=discover(im,diagnostics=True);plain=discover(im)
                self.assertEqual(checked['double_read_first_storage'],{expected:1})
                self.assertEqual(checked['indirect_origin_counts'],{'double-memory-loaded':1})
                self.assertFalse(checked['recovered_indirect'])
                self.assertFalse(checked['recovered_target_sets'])
                self.assertEqual(checked['unresolved'],plain['unresolved'])
                self.assertNotIn('double_read_first_storage',plain)

    def test_unproven_double_read_base_origin_is_not_resolution(self):
        # Central double read is always LDR X1,[X0]; LDR X3,[X1,#16]; BR X3.
        body=[0xf9400001,0xf9400823,0xd61f0060]
        for name,words,start,relocations in (
            ('incoming-register',body,0,()),
            ('stack-address',[0x910043e0]+body,4,()), # ADD X0,SP,#16
            ('memory-loaded',[0xf9400080]+body,4,()), # LDR X0,[X4]
            ('call-or-trap-boundary',[0x94000004]+body+[0xd65f03c0],4,()),
            ('register-definition',[0xd2800020]+body,4,()), # MOVZ X0,#1
            ('ambiguous-predecessors',[0x34000040,0xd503201f]+body,8,()),
            ('relocated-instruction',[0x910043e0,0xd503201f]+body,8,
             (dict(target=0,type=1027,symbol_index=0,addend=0x100),)),
        ):
            with self.subTest(name=name):
                image=fixture(words)
                image.relocations=list(relocations)
                checked=discover(image,diagnostics=True)
                plain=discover(image)
                self.assertEqual(checked['double_read_first_storage'],{'unproven-base':1})
                self.assertEqual(checked['double_read_unproven_base_origins'],{name:1})
                self.assertEqual(checked['unresolved'],plain['unresolved'])
                self.assertEqual(checked['recovered_indirect'],[])
                self.assertEqual(checked['recovered_target_sets'],[])
                self.assertNotIn('double_read_unproven_base_origins',plain)
                self.assertIn(dict(pc=start+8,target=None,kind='indirect'),plain['unresolved'])

    def test_relocated_base_probe_distinguishes_writable_and_immutable_slots(self):
        # ADR X4,0x100; LDR X0,[X4]; LDR X1,[X0]; LDR X3,[X1,#16]; BR X3.
        words=[0x10000804,0xf9400080,0xf9400001,0xf9400823,0xd61f0060]
        for flags,typ,index,expected in (
            ('rw',1027,0,'writable-mapped'),
            ('r',1027,0,'readonly-local-pointer'),
            ('r',1025,1,'readonly-without-local-proof'),
        ):
            with self.subTest(expected=expected):
                image=fixture(words);image.segments[1].flags=flags
                image.relocations=[dict(target=0x100,type=typ,symbol_index=index,addend=0x108)]
                graph=discover(image,diagnostics=True)
                self.assertEqual(graph['double_read_unproven_base_origins'],{'relocated-slot':1})
                self.assertEqual(graph['double_read_relocated_base_storage'],{expected:1})
                self.assertFalse(graph['recovered_indirect'])
                self.assertFalse(graph['recovered_target_sets'])
                self.assertIn(dict(pc=16,target=None,kind='indirect'),graph['unresolved'])

    def test_indirect_origin_diagnostics_are_not_resolution(self):
        # ADR X1,0x100; LDR X3,[X1]; MOV X5,X3; BR X5.
        code=struct.pack('<4I',0x10000801,0xf9400023,0xaa0303e5,0xd61f00a0)
        im=Image('ELF64',0,[Segment('text',0,code,16,'rx'),
                            Segment('slot',0x100,bytes(8),8,'rw')])
        rel=dict(target=0x100,type=1027,symbol_index=0,addend=0)
        im.relocations=[rel]
        g=discover(im)
        self.assertEqual(g['indirect_origin_counts'],{'relocated-slot':1})
        self.assertEqual(g['recovered_indirect'],[])
        self.assertIn(dict(pc=12,target=None,kind='indirect'),g['unresolved'])
        im.relocations=[]
        self.assertEqual(discover(im)['indirect_origin_counts'],{'memory-loaded':1})
        self.assertEqual(discover(fixture([0xd61f0060]))['indirect_origin_counts'],{'incoming-register':1})
        self.assertEqual(discover(im,extra_roots=(12,))['indirect_origin_counts'],{'incoming-register':1})
        # An unrelated write to V5 neither changes X5 nor makes a mutable
        # relocated pointer eligible for native proof.
        code=struct.pack('<5I',0x10000801,0xf9400023,0xaa0303e5,0x4f000425,0xd61f00a0)
        im.segments[0]=Segment('text',0,code,len(code),'rx')
        im.relocations=[rel]
        g=discover(im)
        self.assertEqual(g['indirect_origin_counts'],{'relocated-slot':1})
        self.assertIn(dict(pc=16,target=None,kind='indirect'),g['unresolved'])
        self.assertFalse(g['recovered_indirect'])

    def test_interleaved_guarded_switch(self):
        # CMP W0,#2; B.HI case1; ADRP X1,0; MOV W4,W0;
        # ADD X1,X1,#256; LDRSW X3,[X1,X4,LSL #2]; ADD X3,X3,X1; BR X3.
        words=[0x7100081f,0x54000128,0x90000001,0x2a0003e4,
               0x91040021,0xb8a47823,0x8b010063,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,0xd2800060,0xd65f03c0]
        def make(ws,flags='r'):
            code=struct.pack('<'+'I'*len(ws),*ws)
            data=struct.pack('<iii',32-256,40-256,48-256)
            return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                                   Segment('table',256,data,len(data),flags)])
        expected=[dict(pc=28,targets=[32,40,48])]
        self.assertEqual(discover(make(words))['recovered_switches'],expected)
        self.assertEqual(discover(make(words),extra_roots=(12,))['recovered_switches'],[])
        self.assertEqual(discover(make(words,'rw'))['recovered_switches'],[])
        bad=words.copy();bad[3]=0xaa0003e4 # MOV X4,X0 lacks upper-half proof
        self.assertEqual(discover(make(bad))['recovered_switches'],[])
        bad=words.copy();bad[3]=0x2a0203e4 # copy a different W register
        self.assertEqual(discover(make(bad))['recovered_switches'],[])
        bad=words.copy();bad[3]=0x2a0003e1 # overwrite base register
        self.assertEqual(discover(make(bad))['recovered_switches'],[])
        im=make(words);im.relocations=[dict(target=256,type=1027,symbol_index=0,addend=32)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        im=make(words);im.relocations=[dict(target=12,type=1027,symbol_index=0,addend=32)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        # Same base, separate known W index, unrelated MOVZ after ADD.
        changed=words.copy();changed[3]=0x91040021;changed[4]=0x52800002
        changed[5]=0xb8a05823 # UXTW using bounded W0
        self.assertEqual(discover(make(changed))['recovered_switches'],expected)

    def test_interleaved_guard_tracks_flags_and_exact_gpr_clobbers(self):
        # CMP W0,#2; FADD S0,S2,S3; B.HI default; ADRP X1,0;
        # MOV W4,W0; ADD X1,X1,#256; LDR X2,[X5]; LDRSW table dispatch.
        words=[0x7100081f,0x1e232840,0x540001c8,0x90000001,0x2a0003e4,
               0x91040021,0xf94000a2,0xb8a47823,0x8b010063,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,0xd2800060,0xd65f03c0,
               0xd65f03c0]
        def make(ws, flags='r'):
            raw=struct.pack('<'+'I'*len(ws),*ws); table=struct.pack('<iii',40-256,48-256,56-256)
            return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                   Segment('table',256,table,len(table),flags)])
        expected=[dict(pc=36,targets=[40,48,56])]
        self.assertEqual(discover(make(words))['recovered_switches'],expected)
        self.assertEqual(discover(make(words),extra_roots=(24,))['recovered_switches'],[])
        self.assertEqual(discover(make(words,'rw'))['recovered_switches'],[])
        # After B.HI, changing NZCV is harmless, but changing the table
        # address or the narrowed index must break recovery.
        allowed=words.copy(); allowed[6]=0x1e212020 # FCMP S1,S1
        self.assertEqual(discover(make(allowed))['recovered_switches'],expected)
        for pos,word in ((1,0x1e212020), # FCMP before B.HI clobbers flags
                         (1,0x3a400000), # CCMN before B.HI clobbers flags
                         (6,0xf94000a1), # LDR X1,[X5] clobbers base
                         (6,0xf94000a4), # LDR X4,[X5] clobbers index
                         (6,0xf8408422), # LDR X2,[X1],#8 can change base
                         (6,0x9e660044)): # FMOV X4,D2 clobbers index
            with self.subTest(pos=pos,word=hex(word)):
                bad=words.copy();bad[pos]=word
                self.assertEqual(discover(make(bad))['recovered_switches'],[])
        im=make(words);im.relocations=[dict(target=4,type=1027,symbol_index=0,addend=0)]
        self.assertEqual(discover(im)['recovered_switches'],[])

    def test_guarded_switch_tail_preserves_live_values(self):
        before_add=(0x1e212020,0x9ac20842) # FCMP S1,S1; UDIV X2,X2,X2
        before_branch=(0x1e232843,0xd2800022) # FADD S3,S2,S3; MOVZ X2,#1
        def make(first=before_add,second=before_branch,flags='r'):
            words=[0x7100081f,0x1e232840,0,0x90000001,0x2a0003e4,
                   0x91040021,0xb8a47823,*first,0x8b010063,*second,0xd61f0060]
            switch_pc=4*(len(words)-1)
            cases=[switch_pc+4,switch_pc+12,switch_pc+20]
            default_pc=switch_pc+28
            words[2]=0x54000008|(((default_pc-8)//4)<<5)
            words.extend((0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
                          0xd2800060,0xd65f03c0,0xd65f03c0))
            raw=struct.pack('<'+'I'*len(words),*words)
            table=struct.pack('<iii',*(pc-256 for pc in cases))
            return (Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                     Segment('table',256,table,len(table),flags)]),
                    [dict(pc=switch_pc,targets=cases)])
        im,expected=make()
        self.assertEqual(discover(im)['recovered_switches'],expected)
        self.assertEqual(discover(im,extra_roots=(28,))['recovered_switches'],[])
        im.relocations=[dict(target=40,type=1027,symbol_index=0,addend=0)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        for first,second,flags in (
                ((0x9ac20843,),before_branch,'r'), # UDIV changes loaded X3
                ((0x9ac20841,),before_branch,'r'), # UDIV changes base X1
                (before_add,(0x9e660043,),'r'), # FMOV X3,D2 replaces target
                (before_add,before_branch+(0xd503201f,)*25,'r'), # gap too long
                (before_add,before_branch,'rw')):
            with self.subTest(first=first,second=second,flags=flags):
                self.assertEqual(discover(make(first,second,flags)[0])['recovered_switches'],[])

    def test_long_scheduled_signed_switch_and_guard_writes(self):
        # W0 comes from a W load, CMP, unrelated scalar write, B.HI;
        # LDRSW followed by a long schedule of unrelated MOVKs/loads and ADD.
        words=[0xb94000a0,0x7100081f,0xaa0203e7,0,0x90000001,0x91040021,
               0xb8a07823]+[0xd2800022,0xf94000a4,0xf2a00022]*5+[0x8b010063,
               0xf94000a4,0xd2800022,0xd503201f,0xd61f0060]
        branch_pc=4*(len(words)-1)
        cases=[branch_pc+4,branch_pc+12,branch_pc+20]
        default_pc=branch_pc+28
        words[3]=0x54000008|(((default_pc-12)//4)<<5)
        words.extend((0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
                      0xd2800060,0xd65f03c0,0xd65f03c0))
        def make(ws=words,flags='r'):
            raw=struct.pack('<'+'I'*len(ws),*ws)
            table=struct.pack('<iii',*(pc-256 for pc in cases))
            return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                  Segment('table',256,table,len(table),flags)])
        expected=[dict(pc=branch_pc,targets=cases)]
        self.assertEqual(discover(make())['recovered_switches'],expected)
        self.assertEqual(discover(make(flags='rw'))['recovered_switches'],[])
        for pos,word in ((0,0xf94000a0), # X load does not prove zero extension
                         (2,0xaa0203e0), # clobbered compared register
                         (2,0xeb02005f), # changed flags
                         (8,0xf94000a3), # clobbered loaded offset
                         (8,0xf94000a1), # clobbered table base
                         (23,0xf94000a3)): # clobbered final target
            with self.subTest(pos=pos,word=hex(word)):
                bad=words.copy();bad[pos]=word
                self.assertEqual(discover(make(bad))['recovered_switches'],[])
        self.assertEqual(discover(make(),extra_roots=(32,))['recovered_switches'],[])
        im=make();im.relocations=[dict(target=256,type=1027,symbol_index=0,addend=0)]
        self.assertEqual(discover(im)['recovered_switches'],[])

    def test_scheduled_compact_switch_proves_late_code_base(self):
        for halfword in (False,True):
            far=0x438 if halfword else 56
            # CMP; FADD; B.HI default; ADR X1,table; LDRB/H W3,indexed;
            # ADR X4,first case; unrelated write; ADD X3,X4,W3,UXTW #2;
            # FADD S3,S2,S3; BR X3. The base appears after the table read.
            words=[0x7100081f,0x1e232840,0x540001c8,0x10003fa1,
                   0x78605823 if halfword else 0x38604823,0x100000a4,
                   0x9ac20842,0x8b234883,0x1e232843,0xd61f0060]
            words.extend([0xffffffff]*(max(64,far)//4+2-len(words)))
            for pc,value in ((40,1),(48,2),(far,3),(64,77)):
                words[pc//4:pc//4+2]=[0xd2800000|(value<<5),0xd65f03c0]
            offsets=(0,2,(far-40)//4)
            data=struct.pack('<HHH',*offsets) if halfword else bytes(offsets)
            def make(ws=words,table=data,flags='r'):
                raw=struct.pack('<'+'I'*len(ws),*ws)
                return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                         Segment('table',0x800,table,len(table),flags)])
            with self.subTest(halfword=halfword):
                expected=[dict(pc=36,targets=[40,48,far])]
                self.assertEqual(discover(make())['recovered_switches'],expected)
                self.assertFalse(discover(make(),extra_roots=(20,))['recovered_switches'])
                self.assertFalse(discover(make(table=data[:-1]))['recovered_switches'])
                self.assertFalse(discover(make(flags='rw'))['recovered_switches'])
                for pos,word in ((5,0x100000a3), # ADR clobbers loaded offset
                                 (6,0x9ac20844), # UDIV clobbers code base
                                 (7,0x8b234483)): # wrong offset scale
                    wrong=words.copy();wrong[pos]=word
                    self.assertFalse(discover(make(wrong))['recovered_switches'])
                updated=words.copy()
                updated[5]=0x10000084 # ADR X4,36
                updated[6]=0x91001084 # ADD X4,X4,#4
                self.assertEqual(discover(make(updated))['recovered_switches'],expected)
                im=make();im.relocations=[dict(target=0x800,type=1027,symbol_index=0,addend=0)]
                self.assertFalse(discover(im)['recovered_switches'])

    def test_noncontiguous_guarded_switch(self):
        # CMP W0,#2; B.HI case1; B table; two unrelated words;
        # ADRP X1,0; MOV W4,W0; ADD X1,X1,#256;
        # LDRSW X3,[X1,X4,LSL #2]; ADD X3,X3,X1; BR X3.
        words=[0x7100081f,0x54000168,0x14000003,0xffffffff,0xffffffff,
               0x90000001,0x2a0003e4,0x91040021,0xb8a47823,0x8b010063,
               0xd61f0060,0xd65f03c0,0xd65f03c0,0xd65f03c0]
        def make(ws):
            code=struct.pack('<'+'I'*len(ws),*ws)
            data=struct.pack('<iii',44-256,48-256,52-256)
            return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                                   Segment('table',256,data,len(data),'r')])
        expected=[dict(pc=40,targets=[44,48,52])]
        im=make(words)
        self.assertEqual(discover(im)['recovered_switches'],expected)
        self.assertEqual(discover(im,extra_roots=(20,))['recovered_switches'],[])
        bad=words.copy();bad[3]=0x14000002 # alternate independently seeded B to table
        self.assertEqual(discover(make(bad),extra_roots=(12,))['recovered_switches'],[])
        im.relocations=[dict(target=8,type=1027,symbol_index=0,addend=20)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        bad=words.copy();bad[2]=0x94000003 # BL is never proof of ordinary guard path
        self.assertEqual(discover(make(bad))['recovered_switches'],[])

    def test_taken_unsigned_guard_bounds_the_table_arm(self):
        # CMP W0,#2; B.LS dispatch; MOV X0,#77; RET;
        # ADR X1,table; LDRSW X3,[X1,W0,UXTW #2]; ADD; BR.
        words=[0x7100081f,0x54000069,0xd28009a0,0xd65f03c0,
               0x10000781,0xb8a05823,0x8b010063,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
               0xd2800060,0xd65f03c0]
        def make(ws,targets=(32,40,48),flags='r'):
            raw=struct.pack('<'+'I'*len(ws),*ws)
            data=struct.pack('<iii',*(p-256 for p in targets))
            return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                     Segment('table',256,data,len(data),flags)])
        expected=[dict(pc=28,targets=[32,40,48])]
        self.assertEqual(discover(make(words))['recovered_switches'],expected)
        lo=words.copy();lo[:2]=[0x71000c1f,0x54000063] # CMP W0,#3; B.LO
        self.assertEqual(discover(make(lo))['recovered_switches'],expected)
        self.assertFalse(discover(make(words),extra_roots=(16,))['recovered_switches'])
        self.assertFalse(discover(make(words,flags='rw'))['recovered_switches'])
        for slot,word in ((1,0x54000068), # Taken HI is the out-of-range path
                          (1,0x5400006d), # Signed LE is not an unsigned bound
                          (5,0xb8a07823)): # Unproved high half of full X0 index
            bad=words.copy();bad[slot]=word
            self.assertFalse(discover(make(bad))['recovered_switches'])
        merged=words[:2]+words[4:]
        merged[1]=0x54000029 # B.LS +4: both arms enter the table
        merged[2]=0x100007c1 # Rebased ADR at PC 8
        self.assertFalse(discover(make(merged,(24,32,40)))['recovered_switches'])
        relocated=make(words)
        relocated.relocations=[dict(target=4,type=1027,symbol_index=0,addend=0)]
        self.assertFalse(discover(relocated)['recovered_switches'])

    def test_noncontiguous_switch_with_scheduled_tail(self):
        for taken in (False,True):
            # CMP; taken LS skips default, or not-taken HI reaches a B;
            # ADR; LDRSW; FP write; UDIV; ADD; FP write; MOVZ; BR.
            words=[0x7100081f,0x54000069 if taken else 0x54000228,
                   0xd28009a0 if taken else 0x14000002,
                   0xd65f03c0 if taken else 0xffffffff,
                   0x10000781,0xb8a05823,0x1e232843,0x9ac20842,
                   0x8b010063,0x1e232843,0xd2800022,0xd61f0060,
                   0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,
                   0xd2800060,0xd65f03c0,0xd28009a0,0xd65f03c0]
            targets=[48,56,64]
            def make(ws=words, flags='r'):
                text=struct.pack('<'+'I'*len(ws),*ws)
                table=struct.pack('<iii',*(p-256 for p in targets))
                return Image('ELF64',0,[Segment('text',0,text,len(text),'rx'),
                                         Segment('table',256,table,len(table),flags)])
            with self.subTest(taken=taken):
                self.assertEqual(discover(make())['recovered_switches'],
                                 [dict(pc=44,targets=targets)])
                self.assertFalse(discover(make(),extra_roots=(24,))['recovered_switches'])
                self.assertFalse(discover(make(flags='rw'))['recovered_switches'])
                for slot,word in ((7,0x9ac20843),(7,0x9ac20841),(10,0x9e660043)):
                    bad=words.copy();bad[slot]=word
                    self.assertFalse(discover(make(bad))['recovered_switches'])
                relocated=make()
                relocated.relocations=[dict(target=36,type=1027,symbol_index=0,addend=0)]
                self.assertFalse(discover(relocated)['recovered_switches'])

    def test_shared_switch_requires_upper_half_proof(self):
        # MOV W0,W0; CMP W0,#2; B.HI case1; ADRP X1,0;
        # ADD X1,X1,#256; LDRSW X3,[X1,X0,LSL #2]; ADD X3,X3,X1; BR X3.
        words=[0x2a0003e0,0x7100081f,0x54000108,0x90000001,
               0x91040021,0xb8a07823,0x8b010063,0xd61f0060,
               0xd2800020,0xd65f03c0,0xd2800040,0xd65f03c0,0xd2800060,0xd65f03c0]
        def make(ws,flags='r'):
            code=struct.pack('<'+'I'*len(ws),*ws);data=struct.pack('<iii',32-256,40-256,48-256)
            return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                                   Segment('table',256,data,len(data),flags)])
        expected=[dict(pc=28,targets=[32,40,48])]
        im=make(words);self.assertEqual(discover(im)['recovered_switches'],expected)
        self.assertEqual(discover(im,extra_roots=(4,))['recovered_switches'],[])
        self.assertEqual(discover(im,extra_roots=(16,))['recovered_switches'],[])
        changed=words.copy();changed[0]=0xaa0003e0 # MOV X0,X0 cannot prove the upper half
        self.assertEqual(discover(make(changed))['recovered_switches'],[])
        changed[1]=0xf100081f # CMP X0,#2 proves full-width bound
        self.assertEqual(discover(make(changed))['recovered_switches'],expected)
        changed[1]=words[1];changed[5]=0xb8a05823 # UXTW index ignores the upper half
        self.assertEqual(discover(make(changed))['recovered_switches'],expected)
        self.assertEqual(discover(make(words,'rw'))['recovered_switches'],[])
        im.relocations=[dict(target=256,type=1027,symbol_index=0,addend=32)]
        self.assertEqual(discover(im)['recovered_switches'],[])
        im.relocations=[];im.segments[1].data=struct.pack('<iii',32-256,41-256,48-256)
        self.assertEqual(discover(im)['recovered_switches'],[])

    def test_conditional_select_target_set(self):
        # ADR X1,20; ADR X2,24; CSEL X3,X1,X2,EQ; BLR X3;
        # RET; RET; RET. Unknown flag selects either known native entry.
        words=[0x100000a1,0x100000a2,0x9a820023,0xd63f0060,
               0xd65f03c0,0xd65f03c0,0xd65f03c0]
        im=fixture(words);g=discover(im)
        self.assertEqual(g['recovered_target_sets'],[dict(pc=12,targets=[20,24])])
        self.assertNotIn(dict(pc=12,target=None,kind='indirect_call'),g['unresolved'])
        self.assertTrue({20,24}.issubset(g['function_entries']))
        self.assertEqual(discover(im,extra_roots=(8,))['recovered_target_sets'],[])
        im.relocations=[dict(target=8,type=1027,symbol_index=0,addend=0)]
        self.assertEqual(discover(im)['recovered_target_sets'],[])
        words[1]=0xd2800002
        self.assertEqual(discover(fixture(words))['recovered_target_sets'],[])

    def test_address_proof_distinguishes_fp_and_general_register_writes(self):
        # ADR X1,12; instruction under test; BR X1; RET. The middle
        # instruction can use the same encoded index in another bank.
        adr,br,ret=0x10000061,0xd61f0020,0xd65f03c0
        preserves=(
            0x1e232841, # FADD S1,S2,S3
            0x4e21d421, # FADD V1.4S,V1.4S,V1.4S
            0x1e212020, # FCMP S1,S1 (NZCV only)
            0x9e670021, # FMOV D1,X1
            0x1e604021, # FMOV D1,D1
            0x9e660042, # FMOV X2,D2
            0x9ac20842, # UDIV X2,X2,X2
        )
        for word in preserves:
            with self.subTest(word=hex(word)):
                im=fixture([adr,word,br,ret])
                expected=[dict(pc=8,target=12)]
                self.assertEqual(discover(im)['recovered_indirect'],expected)
                self.assertEqual(discover(im,extra_roots=(4,))['recovered_indirect'],[])
                im.relocations=[dict(target=4,type=1027,symbol_index=0,addend=0)]
                self.assertEqual(discover(im)['recovered_indirect'],[])
        for word in (0x9e660041, # FMOV X1,D2
                     0x1e380041, # FCVTZS W1,S2
                     0x4e083c41, # UMOV X1,V2.D[0]
                     0x9ac20841, # UDIV X1,X2,X2
                     0x9ac24c41): # CRC32X W1,W2,X2
            with self.subTest(word=hex(word)):
                g=discover(fixture([adr,word,br,ret]))
                self.assertEqual(g['recovered_indirect'],[])
                self.assertEqual(g['indirect_origin_counts'],{'register-definition':1})
        # A vector load with post-index must not preserve its GPR base.
        g=discover(fixture([adr,0x4cdf7021,br,ret]))
        self.assertEqual(g['recovered_indirect'],[])
        self.assertIn(dict(pc=8,target=None,kind='indirect'),g['unresolved'])

    def test_double_pointer_diagnostic_not_proof(self):
        # LDR X1,[X0]; LDR X3,[X1,#8]; BLR X3; RET.
        im=fixture([0xf9400001,0xf9400423,0xd63f0060,0xd65f03c0])
        g=discover(im)
        self.assertEqual(g['indirect_origin_counts'],{'double-memory-loaded':1})
        self.assertEqual(g['recovered_target_sets'],[])
        self.assertIn(dict(pc=8,target=None,kind='indirect_call'),g['unresolved'])
        self.assertEqual(discover(im,extra_roots=(4,))['indirect_origin_counts'],{'memory-loaded':1})

if __name__=='__main__':unittest.main()
