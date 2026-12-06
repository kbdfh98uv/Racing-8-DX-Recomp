# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from cfg import discover
from inspect_image import Image,Segment
from test_emit_c import image

class RecoverTests(unittest.TestCase):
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
if __name__=='__main__':unittest.main()
