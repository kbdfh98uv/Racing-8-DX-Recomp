# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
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

if __name__=='__main__':unittest.main()
