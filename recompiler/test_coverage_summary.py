# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from cfg import discover, coverage_summary
from inspect_image import Image, Segment
from test_emit_c import image
from test_inspect_image import nso
from inspect_image import parse

class CoverageTests(unittest.TestCase):
    def test_data_not_classified_as_code(self):
        im=parse(nso())
        result=coverage_summary(im,discover(im))
        self.assertEqual(result,dict(executable_aligned_slots=4,decoded_slots=3,
            supported_decoded_slots=3,unsupported_decoded_slots=0,unclassified_slots=1,
            recognized_unlowered_slots=0,unknown_encoding_slots=0,unlowered_encoding_counts={},
            opcode_counts={'B':1,'MOVZ':1,'RET':1},unresolved_counts={'return':1},
            unsupported_locations=[],coverage_complete=False))

    def test_unsupported_and_unknown_branch_reported(self):
        im=image([0xffffffff,0xd61f0020,0xffffffff])
        result=coverage_summary(im,discover(im,extra_roots=(4,)))
        self.assertEqual(result['unsupported_locations'],[dict(pc=0,word=0xffffffff)])
        self.assertEqual(result['unresolved_counts'],{'indirect':1,'unsupported':1})
        self.assertEqual((result['decoded_slots'],result['supported_decoded_slots'],
                          result['unclassified_slots']),(2,1,1))
        self.assertFalse(result['coverage_complete'])

    def test_partial_unaligned_executable_segment(self):
        im=Image('ELF64',4,[Segment('rx',1,bytes(10),10,'rx')])
        result=coverage_summary(im,discover(im))
        self.assertEqual(result['executable_aligned_slots'],1)
        self.assertEqual(result['unsupported_decoded_slots'],1)
        self.assertEqual(result['unclassified_slots'],0)
        self.assertFalse(result['coverage_complete'])

if __name__=='__main__':unittest.main()
