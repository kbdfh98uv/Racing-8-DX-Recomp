# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import tempfile
import unittest

from aarch64 import decode
from emit_c import generate
from flow_decode import known_fallthrough
from test_emit_c import Context,image
from test_narrow_prefetch import BASE,CCS,MASK,compiled


class YieldNativeTests(unittest.TestCase):
    def test_only_yield_is_lowered(self):
        self.assertEqual(decode(0xd503203f,0).op,'YIELD')
        self.assertIsNone(known_fallthrough(0xd503203f))
        for word in (0xd503205f,0xd503207f,0xd503209f,0xd50320bf):
            # Neither wait nor event instructions inherit the YIELD policy.
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
            self.assertIsNone(known_fallthrough(word))

    def test_system_register_and_cache_classes_do_not_enable_lowering(self):
        for enc,name in ((0xd53be020,'MRS_CNTPCT_EL0'),(0xd53b0020,'MRS_CTR_EL0'),
                         (0xd50b7e20,'DC_CIVAC'),(0xd50b7b20,'DC_CVAU')):
            for reg in range(32):
                self.assertEqual(known_fallthrough(enc|reg),name)
                self.assertEqual(decode(enc|reg,0).op,'UNSUPPORTED')
        for word in (0xd53be000,0xd53be040,0xd50b7a20):
            self.assertIsNone(known_fallthrough(word))

    @unittest.skipUnless(CCS,'requires C compiler')
    def test_yield_preserves_state_and_normal_slice_budget(self):
        end=0x20000
        step=lambda h:(h,0x91000421,h,0xd65f03c0)
        words=step(0xd503203f)+step(0xd503201f)
        code,graph=generate(image(words),roots=[0,16])
        self.assertEqual(graph['unsupported'],0)
        for cc in CCS:
            with self.subTest(compiler=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                for budget in range(1,5):
                    rows=[]
                    for start in (BASE,BASE+16):
                        c=Context();c.pc=start;c.chain_budget=budget;c.pending_svc=MASK
                        c.x[:]=range(32);c.x[30]=end
                        c.n=1;c.c=1;c.fpcr=0x1000000;c.fpsr=0x8000001
                        c.vreg[31][:]=(MASK,12)
                        lib.recomp_image_run_slice(C.byref(c))
                        rows.append((c.pc-start if c.pc!=end else -1,c.chain_budget,c.halted,
                                     c.pending_svc,tuple(c.x),tuple(c.vreg[31]),
                                     c.n,c.z,c.c,c.v,c.fpcr,c.fpsr))
                        self.assertEqual((c.pc,c.chain_budget,c.halted,c.x[1]),
                                         (end if budget==4 else start+4*budget,0,0,
                                          1+(budget>1)))
                    self.assertEqual(rows[0],rows[1])
