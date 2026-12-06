# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from aarch64 import decode
from cfg import discover
from inspect_image import parse
from test_inspect_image import nso

class DecoderTests(unittest.TestCase):
    def test_fields(self):
        for word,op in ((0x14000002,'B'),(0x94000002,'BL'),(0x54000040,'B.cond'),
                        (0xb4000040,'CBZ'),(0x37000040,'TBNZ'),(0xd61f0020,'BR'),
                        (0xd63f0020,'BLR'),(0xd65f03c0,'RET'),(0xd2800540,'MOVZ'),
                        (0x91000400,'ADD'),(0xf9400040,'LDR'),(0xf9000040,'STR'),
                        (0xd503201f,'NOP'),(0xd4000001,'SVC'),(0xffffffff,'UNSUPPORTED')):
            with self.subTest(word=hex(word)):self.assertEqual(decode(word,0x1000).op,op)
        self.assertEqual(decode(0x17ffffff,0x1000).target,0xffc)
        self.assertEqual(decode(0xd2800540,0).operands['imm'],42)
        self.assertEqual(decode(0xf9400040,0).operands,dict(rt=0,rn=2,bytes=8,offset=0))
    def test_register_families(self):
        for word,op in ((0x8b020c20,'ADD_REG'),(0xcb020c20,'SUB_REG'),(0xab020020,'ADDS_REG'),
                        (0x8a020020,'AND_REG'),(0xaa020020,'ORR_REG'),(0xca020020,'EOR_REG'),
                        (0xea020020,'ANDS_REG'),(0x9b027c20,'MADD'),(0x9b02fc20,'MSUB')):
            self.assertEqual(decode(word,0).op,op)
        self.assertEqual(decode(0x0b028020,0).op,'UNSUPPORTED') # 32-bit shift >=32
        self.assertEqual(decode(0x8bc20020,0).op,'UNSUPPORTED') # reserved ADD shift
    def test_cfg_skips_metadata(self):
        image=parse(nso())
        graph=discover(image)
        self.assertEqual([i['pc'] for i in graph['instructions']],[0,8,12])
        self.assertEqual(graph['unsupported'],0)
        self.assertEqual(graph['function_entries'],[0,8])
        self.assertEqual(graph['blocks'][0]['successors'],[dict(target=8,kind='branch')])
        self.assertFalse(graph['complete'])
        self.assertEqual(graph,discover(image))

if __name__=='__main__':unittest.main()
