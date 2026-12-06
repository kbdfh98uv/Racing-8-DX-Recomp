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
        self.assertEqual(decode(0xf9400040,0).operands,dict(rt=0,rn=2,bytes=8,offset=0,signed=False,width=64))
    def test_register_families(self):
        for word,op in ((0x8b020c20,'ADD_REG'),(0xcb020c20,'SUB_REG'),(0xab020020,'ADDS_REG'),
                        (0x8a020020,'AND_REG'),(0xaa020020,'ORR_REG'),(0xca020020,'EOR_REG'),
                        (0xea020020,'ANDS_REG'),(0x9b027c20,'MADD'),(0x9b02fc20,'MSUB')):
            self.assertEqual(decode(word,0).op,op)
        self.assertEqual(decode(0x0b028020,0).op,'UNSUPPORTED') # 32-bit shift >=32
        self.assertEqual(decode(0x8bc20020,0).op,'UNSUPPORTED') # reserved ADD shift
    def test_system_and_addressing(self):
        cases={0xd53bd040:'MRS',0xd51bd041:'MSR',0xd53bd062:'MRS',0xd53b4403:'MRS',
               0xd51b4404:'MSR',0xd53b4425:'MRS',0xd51b4426:'MSR',0xd53b4207:'MRS',
               0xd51b4208:'MSR',0xb9800820:'LDR',0x39800420:'LDR',0x39c00420:'LDR',
               0x79800420:'LDR',0xf8627820:'LDR',0xb862d820:'LDR',0xb8a25820:'LDR',
               0x58fffe03:'LDR_LITERAL',0x98fffde3:'LDR_LITERAL',0x8b22cfe0:'ADD_EXT',
               0x9a020020:'ADC',0x7a020020:'SBC',0xdac01020:'CLZ',0xdac00020:'RBIT',
               0xdac00c20:'REV64',0x5ac00420:'REV16',0xdac00820:'REV32',0x93c24420:'EXTR'}
        for word,op in cases.items():
            with self.subTest(word=hex(word)):self.assertEqual(decode(word,0x1000).op,op)
        self.assertEqual(decode(0xd51bd060,0).op,'UNSUPPORTED')
    def test_simd_encodings(self):
        cases={0x9e660020:'FMOV_BITS',0x9e670020:'FMOV_BITS',0x1e260020:'FMOV_BITS',
               0x1e270020:'FMOV_BITS',0x1e604020:'FMOV_BITS',0x1e204020:'FMOV_BITS',
               0x3dc00420:'VLDR',0x3d800420:'VSTR',0xfd400420:'VLDR',0xbd000420:'VSTR',
               0x4e221c20:'VLOGIC',0x0ea21c20:'VLOGIC',0x6e221c20:'VLOGIC',0x4e621c20:'VLOGIC',
               0x4ea28420:'VINT',0x6e628420:'VINT',0x4ea29c20:'VINT',0x4e040c20:'VDUP',
               0x4e080c20:'VDUP',0x0e143c20:'VUMOV',0x4e183c20:'VUMOV',0x4e141c20:'VINS'}
        for word,op in cases.items():
            with self.subTest(word=hex(word)):self.assertEqual(decode(word,0).op,op)
    def test_conditional_compare_encodings(self):
        self.assertEqual(decode(0xfa420025,0).operands,
                         dict(rn=1,width=64,cond=0,nzcv=5,rm=2))
        self.assertEqual(decode(0x3a44106a,0).op,'CCMN')
        self.assertEqual(decode(0x7a5f28a0,0).operands,
                         dict(rn=5,width=32,cond=2,nzcv=0,imm=31))
        self.assertEqual(decode(0xba41ebef,0).op,'CCMN')
        for bit in (4,10,29):
            self.assertEqual(decode(0xfa420025^(1<<bit),0).op,'UNSUPPORTED')

    def test_extended_multiply_encodings(self):
        # Encodings assembled independently with clang --target=aarch64-linux-gnu.
        for word,op in ((0x9b220c20,'SMADDL'),(0x9b228c20,'SMSUBL'),
                        (0x9ba20c20,'UMADDL'),(0x9ba28c20,'UMSUBL'),
                        (0x9b427c20,'SMULH'),(0x9bc27c20,'UMULH')):
            d=decode(word,0)
            self.assertEqual(d.op,op)
            self.assertEqual((d.operands['rd'],d.operands['rn'],d.operands['rm']),(0,1,2))
            if op.endswith('L'):self.assertEqual(d.operands['ra'],3)
            self.assertEqual(decode(word^0x80000000,0).op,'UNSUPPORTED')
        for word in (0x9b427820,0x9b42fc20,0x9bc27820):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')

    def test_vector_compare_encodings(self):
        # Assembled independently with clang --target=aarch64-linux-gnu.
        for word,kind,total,lane in ((0x6e228c20,'CMEQ',16,1),
            (0x4e623420,'CMGT',16,2),(0x4ea23c20,'CMGE',16,4),
            (0x6ee23420,'CMHI',16,8),(0x2e223c20,'CMHS',8,1),
            (0x0e628c20,'CMTST',8,2)):
            d=decode(word,0)
            self.assertEqual(d.op,'VCMP')
            self.assertEqual(d.operands,dict(rd=0,rn=1,rm=2,bytes=total,lane=lane,kind=kind))
        for key in (0x2e208c00,0x0e203400,0x0e203c00,0x2e203400,0x2e203c00,0x0e208c00):
            self.assertEqual(decode(key|0x00c20020,0).op,'UNSUPPORTED') # reserved 1D

    def test_vector_permute_encodings(self):
        for word,kind,total,lane in ((0x4e023820,'ZIP1',16,1),
            (0x4e427820,'ZIP2',16,2),(0x4e821820,'UZP1',16,4),
            (0x4ec25820,'UZP2',16,8),(0x0e022820,'TRN1',8,1),
            (0x0e426820,'TRN2',8,2)):
            d=decode(word,0)
            self.assertEqual(d.op,'VPERM')
            self.assertEqual(d.operands,dict(rd=0,rn=1,rm=2,bytes=total,lane=lane,kind=kind))
        for key in (0x0e003800,0x0e007800,0x0e001800,0x0e005800,0x0e002800,0x0e006800):
            self.assertEqual(decode(key|0x00c20020,0).op,'UNSUPPORTED')
        self.assertEqual(decode(0x6e027820,0).operands,
                         dict(rd=0,rn=1,rm=2,bytes=16,offset=15))
        self.assertEqual(decode(0x2e023820,0).operands,
                         dict(rd=0,rn=1,rm=2,bytes=8,offset=7))
        self.assertEqual(decode(0x2e024020,0).op,'UNSUPPORTED')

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
