# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from unittest.mock import patch
import struct
from aarch64 import decode
from cfg import discover,coverage_summary
from emit_c import generate
from flow_decode import decode_for_cfg,known_fallthrough
from inspect_image import Image,Segment,ImageError

class FlowTests(unittest.TestCase):
    def test_known_flow_keeps_emitter_blocked(self):
        for word,name in ((0xd53b0028,'MRS_CTR_EL0'),
                          (0xd5033f9f,'DSB_SY'),
                          (0xf98023f0,'PRFM_UNSIGNED')):
            with self.subTest(word=hex(word)):
                self.assertEqual(known_fallthrough(word),name)
                self.assertEqual(decode(word,0).op,'UNSUPPORTED')
                self.assertEqual(decode_for_cfg(word,0).flow,'next')
                code=struct.pack('<III',word,0xd2800540,0xd65f03c0)
                image=Image('ELF64',0,[Segment('text',0,code,len(code),'rx')])
                graph=discover(image)
                self.assertEqual(len(graph['instructions']),3)
                self.assertEqual(graph['unsupported'],1)
                coverage=coverage_summary(image,graph)
                self.assertEqual(coverage['recognized_unlowered_slots'],1)
                self.assertEqual(coverage['unknown_encoding_slots'],0)
                self.assertEqual(coverage['supported_decoded_slots'],2)
                with self.assertRaisesRegex(ImageError,'unsupported reachable'):
                    generate(image)

    def test_unsupported_error_is_bounded_but_reports_all_failures(self):
        code=struct.pack('<13I',*(0xd53b0020,)*12,0xd65f03c0)
        image=Image('ELF64',0,[Segment('text',0,code,len(code),'rx')])
        with self.assertRaisesRegex(ImageError,r'unsupported reachable instructions \(12\)') as err:
            generate(image,max_instructions=13)
        message=str(err.exception)
        self.assertEqual(message.count(':0x'),8)
        self.assertIn('0x1c:0xd53b0020',message)
        self.assertNotIn('0x20:0xd53b0020',message)

    def test_unknown_and_reserved_encodings_still_stop(self):
        for word in (0xffffffff,0x00000000,0x6e000400,0x6e100400,
                     0x0f40a400,0x1e180000,0x1ee2c000):
            with self.subTest(word=hex(word)):
                self.assertIsNone(known_fallthrough(word))
                self.assertEqual(decode_for_cfg(word,0).flow,'unsupported')
        # A zero immh selects the modified-immediate class, not SSHLL.
        self.assertEqual(decode_for_cfg(0x0f00a400,0).op,'VMOV_IMM')
        self.assertEqual(decode_for_cfg(0x14000001,0).flow,'branch')
        self.assertEqual(decode_for_cfg(0xd65f03c0,0).flow,'return')

    def test_cfg_fetch_is_limited_to_aligned_file_backed_text(self):
        # B from the first text segment to the second, then NOP followed
        # by only two backed bytes. Both segments include non-executable
        # file gaps or zero-filled tails, which are not instruction words.
        code=struct.pack('<I',0x14000008)
        other=struct.pack('<I',0xd503201f)+b'\x00\x00'
        image=Image('ELF64',0x100,[
            Segment('first',0x100,code,0x10,'rx'),
            Segment('data',0x110,bytes(16),16,'r'),
            Segment('second',0x120,other,0x10,'rx'),
        ])
        graph=discover(image,diagnostics=True)
        self.assertEqual([i['pc'] for i in graph['instructions']],[0x100,0x120])
        self.assertEqual(graph['unresolved'],[dict(pc=0x120,target=0x124,kind='fallthrough')])
        for pc in (0x101,0x104,0x110,0x124):
            with self.subTest(pc=pc), self.assertRaisesRegex(ImageError,'invalid executable root'):
                discover(image,extra_roots=(pc,))
        # The same backed-byte cutoff holds on the single-segment path.
        single=Image('ELF64',0x120,[Segment('second',0x120,other,0x10,'rx')])
        self.assertEqual(discover(single)['unresolved'],graph['unresolved'])

    def test_diagnostics_preserve_unknown_and_unlowered_distinction(self):
        code=struct.pack('<III',0xd5033f9f,0xffffffff,0)
        image=Image('ELF64',0,[Segment('text',0,code,len(code),'rx')])
        graph=discover(image,extra_roots=(8,),diagnostics=True)
        self.assertEqual(graph['unsupported'],3)
        self.assertEqual([(u['pc'],u['category']) for u in graph['unknown_evidence']],
                         [(4,'unknown-or-data'),(8,'udf-or-data')])
        self.assertEqual(graph['unknown_evidence'][0]['incoming'],[dict(pc=0,kind='fallthrough')])
        summary=coverage_summary(image,graph)
        self.assertEqual(summary['recognized_unlowered_slots'],1)
        self.assertEqual(summary['unknown_encoding_slots'],2)

    def test_inline_literal_without_losing_real_entry(self):
        # Synthetic BL+8 PC acquisition: LDR W0,[LR]; SXTW X0,W0;
        # ADD X0,X0,LR; BL a separate leaf (overwrites LR).
        words=[0x94000002,0x100,0xb94003c0,0x93407c00,0x8b1e0000,
               0x94000003,0xd65f03c0,0xffffffff,0xd65f03c0]
        def fixture(words):
            code=struct.pack('<'+'I'*len(words),*words)
            return Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                                   Segment('data',0x100,bytes(16),16,'r')])
        image=fixture(words)
        g=discover(image)
        self.assertEqual(g['inline_link_literals'],[dict(pc=0,literal=4,address=0x104,link_overwritten_at=20)])
        self.assertNotIn(4,[i['pc'] for i in g['instructions']])
        self.assertEqual(g['unsupported'],0)
        self.assertEqual(g['instructions'][0]['op'],'BL')
        self.assertIn(4,[i['pc'] for i in discover(image,extra_roots=(4,))['instructions']])
        # Do not suppress a possible normal return, LR spill, unknown
        # branch, or code relocation. Explicit branch entry still wins.
        for replacement in (0xd65f03c0,0xf81f0ffe,0xd61f0020,0x97fffffc):
            changed=words.copy();changed[5]=replacement
            bad=discover(fixture(changed))
            self.assertFalse(bad['inline_link_literals'])
            self.assertIn(4,[i['pc'] for i in bad['instructions']])
        image.relocations=[dict(target=8,type=1027,symbol_index=0,addend=0)]
        self.assertFalse(discover(image)['inline_link_literals'])

    def test_inline_literal_reports_old_link_escape_without_changing_cfg(self):
        # Fallthrough BR does not overwrite the old link, even though the
        # other arm reaches a BL. The candidate literal remains unsupported.
        words=[0x94000002,0x100,0xb94003c0,0x93407c00,0x8b1e0000,
               0xb4000041,0xd61f0020,0x94000002,0xd65f03c0,0xd65f03c0]
        for replacement,why,op in ((0xd61f0020,'indirect-tail-with-old-link','BR'),
                                   (0xd65f03c0,'return-before-link-overwrite','RET'),
                                   (0xf81f0ffe,'link-used-before-overwrite','STR')):
            with self.subTest(why=why):
                ws=words.copy();ws[6]=replacement
                raw=struct.pack('<10I',*ws)
                im=Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx'),
                                     Segment('data',0x100,bytes(16),16,'r')])
                graph=discover(im,diagnostics=True,compact_records=True)
                u,=graph['unknown_evidence']
                self.assertEqual(u['pc'],4)
                self.assertEqual(u['inline_link_obstruction'],dict(pc=24,reason=why,opcode=op))
                self.assertEqual(u['incoming'],[dict(pc=0,kind='fallthrough')])
                self.assertFalse(graph['inline_link_literals'])
                self.assertEqual(graph['unsupported'],1)
                with self.assertRaises(ImageError):generate(im,production_candidate=True)

    @staticmethod
    def branched_inline_fixture(branch=0xb4000061,second_link=0xd63f0060,relocate=False):
        # Prefix consumes LR, then CBZ X1 selects one of two link writers.
        # One arm uses a direct BL to a leaf and the other an indirect BLR.
        words=[0x94000002,0x100,0xb94003c0,0x93407c00,0x8b1e0000,
               branch,0x94000005,0xd4000021,second_link,0xd4000041,
               0x14000000,0xd65f03c0]
        code=struct.pack('<'+'I'*len(words),*words)
        im=Image('ELF64',0,[Segment('text',0,code,len(code),'rx'),
                            Segment('data',0x100,bytes(16),16,'r')])
        if relocate:im.relocations=[dict(target=20,type=1027,symbol_index=0,addend=0)]
        return im

    def test_inline_literal_all_forward_arms_overwrite_link(self):
        for branch in (0xb4000061,0x54000060,0x36000061):
            with self.subTest(branch=branch):
                im=self.branched_inline_fixture(branch)
                _,g=generate(im)
                self.assertEqual(g['inline_link_literals'],
                    [dict(pc=0,literal=4,address=0x104,link_overwrite_sites=[24,32])])
                self.assertNotIn(4,[i['pc'] for i in g['instructions']])
                self.assertIn(dict(pc=32,target=None,kind='indirect_call'),g['unresolved'])
                self.assertIn(4,[i['pc'] for i in discover(im,extra_roots=(4,))['instructions']])

    def test_inline_literal_forward_arms_may_converge(self):
        im=self.branched_inline_fixture()
        data=bytearray(im.segments[0].data)
        struct.pack_into('<I',data,24,0x14000002) # B to the other arm's BLR
        shared=Image('ELF64',0,[Segment('text',0,bytes(data),len(data),'rx'),im.segments[1]])
        g=discover(shared)
        self.assertEqual(g['inline_link_literals'],
                         [dict(pc=0,literal=4,address=0x104,link_overwritten_at=32)])
        self.assertIn(32,[i['pc'] for i in g['instructions']])
        self.assertNotIn(4,[i['pc'] for i in g['instructions']])

    def test_audit_decoder_reuses_immutable_operands_and_caps_entries(self):
        from cfg import _AuditDecoder
        cache=_AuditDecoder(decode_for_cfg,limit=1)
        ldr=0xf9400020
        first=cache(ldr,0x1000)
        self.assertEqual(first,decode_for_cfg(ldr,0x4000))
        self.assertIs(first,cache(ldr,0x4000))
        with self.assertRaises(TypeError):first.operands['rn']=9
        str_word=0xf9000020
        self.assertEqual(cache(str_word,0x1000),cache(str_word,0x4000))
        self.assertIsNot(cache(str_word,0x1000),cache(str_word,0x4000))

    def test_audit_decoder_never_reuses_pc_relative_or_guest_model_data(self):
        from cfg import _AuditDecoder
        cache=_AuditDecoder(decode_for_cfg)
        for word in (0x14000002,0x94000002,0x54000040,0xb4000041,0x36000041,
                     0x10000001,0x90000001,0x58000041):
            with self.subTest(word=word):
                old,new=cache(word,0x1000),cache(word,0x4000)
                self.assertEqual(old,decode_for_cfg(word,0x1000))
                self.assertEqual(new,decode_for_cfg(word,0x4000))
                self.assertNotEqual(old,new)
        self.assertEqual(cache(0xd53b0020,0x1000).op,'UNSUPPORTED')
        a57=_AuditDecoder(lambda w,p:decode_for_cfg(w,p,guest_cpu='cortex-a57'))
        self.assertEqual(a57(0xd53b0020,0x1000).op,'MRS_CTR_EL0')

    def test_dense_predecessors_match_sparse_order_and_edge_cases(self):
        from cfg import _dense_predecessors,_predecessors
        for base in (0,0x100004000,0xffffffffffffffe0):
            with self.subTest(base=base):
                def at(slot):return base+4*slot
                edges={at(0):at(1),
                       at(1):[(at(2),'branch'),(at(2),'fallthrough'),(at(4),'branch')],
                       at(2):(at(4),'branch'),at(3):at(4),at(4):None,
                       at(5):(at(0),'branch'),at(6):(at(5),'call')}
                sparse=_predecessors(edges)
                dense=_dense_predecessors(edges,base,7)
                for pc in (*range(base,base+28),base-4,base+28):
                    self.assertEqual(dense.only(pc),sparse.only(pc))
                    self.assertEqual(dense.get(pc,()),sparse.get(pc,()))
                self.assertEqual(dense[at(2)],(at(1),))
                self.assertEqual(dense[at(4)],[at(1),at(2),at(3)])
                with self.assertRaises(KeyError):dense[at(6)]

    def test_dense_predecessors_fall_back_when_span_is_sparse_or_split(self):
        from cfg import _DenseEdges,_DenseInstructions,_DensePredecessorIndex
        ret=struct.pack('<I',0xd65f03c0)
        wide=Image('ELF64',0,[Segment('text',0,ret*16,len(ret)*16,'rx')])
        split=Image('ELF64',0,[Segment('first',0,ret,len(ret),'rx'),
                                Segment('second',0x100,ret,len(ret),'rx')])
        with (patch.object(_DensePredecessorIndex,'__init__',
                           side_effect=AssertionError('allocated dense predecessor table')),
              patch.object(_DenseInstructions,'__init__',
                           side_effect=AssertionError('allocated dense instruction table')),
              patch.object(_DenseEdges,'__init__',
                           side_effect=AssertionError('allocated dense edge table'))):
            for im in (wide,split):
                self.assertEqual(coverage_summary(im,discover(im,compact_records=True)),
                                 coverage_summary(im,discover(im)))

    def test_dense_edges_keep_branch_order_and_pop_semantics(self):
        from cfg import _DenseEdges,_dense_predecessors,_predecessors
        base=0x100000004
        a,b,c,d,e,f=(base+i*4 for i in range(6))
        sparse={e:f,b:[(a,'branch'),(c,'fallthrough')],d:(a,'call'),a:None,c:d}
        dense=_DenseEdges(base,6,sparse)
        self.assertEqual(list(dense.items()),list(sparse.items()))
        self.assertEqual(dense[b],sparse[b])
        dense[f]=sparse[f]=(a,'branch')
        dense[b]=sparse[b]=[(a,'branch'),(c,'fallthrough'),(c,'branch')]
        self.assertEqual(list(dense.items()),list(sparse.items()))
        self.assertEqual(len(dense),len(sparse))
        original=_predecessors(sparse)
        packed=_dense_predecessors(dense,base,6)
        for pc in (a,b,c,d,e,f):
            self.assertEqual(original.get(pc),packed.get(pc))
        self.assertEqual(packed[a],[b,d,f])
        for pc in (b,a,e):
            self.assertEqual(dense.pop(pc),sparse.pop(pc))
        self.assertEqual(list(dense.items()),list(sparse.items()))
        self.assertEqual(len(dense),len(sparse))
        for pc in (a,b,e,base-4,base+1,base+24):
            with self.assertRaises(KeyError):dense[pc]

    def test_dense_instruction_index_rebases_and_keeps_pc_order(self):
        from cfg import _DenseInstructions
        base=0x100000004
        nop,ret=0xd503201f,0xd65f03c0
        words=[0x14000003,0xffffffff,0xffffffff,nop,nop,ret]
        raw=struct.pack('<6I',*words)
        im=Image('ELF64',base,[Segment('text',base,raw,len(raw),'rx')])
        constructed=[]
        class Traced(_DenseInstructions):
            def __init__(self,*args):
                super().__init__(*args);constructed.append(self)
        with patch('cfg._DenseInstructions',Traced):
            compact=discover(im,compact_records=True,diagnostics=True)
        self.assertEqual(len(constructed),1)
        idx=constructed[0]
        self.assertEqual(list(idx),[base,base+12,base+16,base+20])
        self.assertIsNone(idx.get(base+1))
        self.assertIsNone(idx.get(base+4))
        self.assertIsNone(idx.get(base-4))
        self.assertIsNone(idx.get(base+24))
        public=discover(im,diagnostics=True)
        fields=('pc','word','op','operands','flow','target')
        row_pcs={row['pc']:row['pc'] for row in compact['instructions']}
        for block in compact['blocks']:
            for pc in block['pcs']:self.assertIs(pc,row_pcs[pc])
        compact['instructions']=[{k:row[k] for k in fields} for row in compact['instructions']]
        self.assertEqual(compact,public)

    def test_audit_records_match_public_graph_and_unsupported_evidence(self):
        im=self.branched_inline_fixture()
        for roots in ((),(4,)):
            with self.subTest(roots=roots):
                options=dict(build_blocks=False,diagnostics=True,extra_roots=roots)
                original=discover(im,**options)
                compact=discover(im,compact_records=True,**options)
                self.assertEqual(coverage_summary(im,compact),coverage_summary(im,original))
                self.assertTrue(all(isinstance(row,dict) for row in original['instructions']))
                self.assertTrue(all(not isinstance(row,dict) for row in compact['instructions']))
                fields=('pc','word','op','operands','flow','target')
                compact['instructions']=[{k:row[k] for k in fields} for row in compact['instructions']]
                self.assertEqual(compact,original)
        code,graph=generate(im)
        self.assertTrue(code)
        self.assertGreater(len(graph['blocks']),0)
        self.assertTrue(all(isinstance(row,dict) for row in graph['instructions']))
        for candidate in (False,True):
            for chains in (False,True):
                with self.subTest(candidate=candidate,chains=chains):
                    params=dict(production_candidate=candidate,local_chains=chains)
                    public_code,public=generate(im,**params)
                    compact_code,compact=generate(im,compact_graph=True,**params)
                    self.assertEqual(compact_code,public_code)
                    self.assertEqual(coverage_summary(im,compact),coverage_summary(im,public))
                    self.assertTrue(all(not isinstance(row,dict) for row in compact['instructions']))
                    fields=('pc','word','op','operands','flow','target')
                    compact['instructions']=[{k:row[k] for k in fields} for row in compact['instructions']]
                    self.assertEqual(compact,public)

    def test_inline_literal_both_arms_execute_as_native_code(self):
        import ctypes as C
        import tempfile
        from test_narrow_prefetch import BASE, CCS, MASK, compiled
        from test_emit_c import Context
        im=self.branched_inline_fixture()
        code,_=generate(im)
        mem=C.create_string_buffer(im.segments[0].data)
        for cc in CCS:
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                native=compiled(tmp,cc,code)
                for selector,svc,link in ((1,1,28),(0,2,36)):
                    c=Context();c.pc=BASE;c.x[1]=selector;c.x[3]=BASE+44
                    c.mem=C.addressof(mem);c.mem_size=C.sizeof(mem);c.mem_base_vaddr=BASE
                    c.pending_svc=MASK;c.chain_budget=16
                    for _ in range(8):
                        native.recomp_image_run_slice(C.byref(c))
                        if c.pending_svc!=MASK or c.halted:break
                    self.assertEqual((c.pending_svc,c.x[30],c.x[0],c.pc,c.halted),
                                     (svc,BASE+link,BASE+0x104,BASE+link+4,0))

    def test_inline_literal_fails_closed_if_one_arm_can_escape_or_loop(self):
        # Preserve the old return edge if just one arm can escape with LR,
        # targets it, cycles, has unstable code, or branches beyond the window.
        variants=(self.branched_inline_fixture(second_link=0xd61f0060), # BR X3
                  self.branched_inline_fixture(second_link=0xd63f03c0), # BLR LR
                  self.branched_inline_fixture(second_link=0xd65f03c0), # RET
                  self.branched_inline_fixture(second_link=0x17fffffd), # B back to CBZ
                  self.branched_inline_fixture(second_link=0x17fffff9), # B to literal
                  self.branched_inline_fixture(branch=0xb400007e), # CBZ LR
                  self.branched_inline_fixture(branch=0xb4000201), # outside region
                  self.branched_inline_fixture(relocate=True))
        for i,im in enumerate(variants):
            with self.subTest(variant=i):
                g=discover(im)
                self.assertFalse(g['inline_link_literals'])
                self.assertIn(4,[i['pc'] for i in g['instructions']])
                self.assertEqual(g['unsupported'],1)

if __name__=='__main__':unittest.main()
