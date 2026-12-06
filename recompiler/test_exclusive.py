# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import struct
import tempfile
import unittest
from test_process import fixture
from build_bundle import build
from run_bundle import Bundle,compile_runner

class ExclusiveTests(unittest.TestCase):
    def test_atomic_native(self):
        # LDXR x0,[x1]; ADD x0,x0,#1; STLXR w2,x0,[x1]; RET.
        # Second entry clears its monitor before STXR.
        words=(0x14000002,0x1000,0xc85f7c20,0x91000400,0xc802fc20,0xd65f03c0,
               0xc85f7c20,0xd5033f5f,0x91000400,0xc8027c20,0xd65f03c0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture(words))
            build(exefs,root/'bundle',roots={'main':[24]})
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            struct.pack_into('<Q',b.memory,0x2100,9)
            c=b.context(budget=20);c.x[1]=b.base+0x2100
            self.assertEqual(b.run(c),1)
            self.assertEqual((c.x[0],c.x[2],struct.unpack_from('<Q',b.memory,0x2100)[0]),(10,0,10))
            c=b.context(entry=b.base+24,budget=20);c.x[1]=b.base+0x2100
            self.assertEqual(b.run(c),1)
            self.assertEqual((c.x[0],c.x[2],struct.unpack_from('<Q',b.memory,0x2100)[0]),(11,1,10))
            c=b.context(budget=20);c.x[1]=b.base+0x2101
            self.assertEqual(b.run(c),3)
            self.assertEqual(c.pc,b.base+8)
if __name__=='__main__':unittest.main()
