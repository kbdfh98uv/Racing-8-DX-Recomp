# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import struct
import tempfile
import unittest
from test_process import fixture
from build_bundle import build
from run_bundle import Bundle,compile_runner

class HeapTlsTest(unittest.TestCase):
    def test_tls_heap_and_unmap(self):
        # Read TPIDRRO, write 42 to TLS; commit 2 MiB heap, store/load
        # 42; shrink to zero; then a heap access must fault.
        words=(0x14000002,0x1000,0xd53bd063,0xd2800544,0xf9000064,0xd2a00401,
               0xd4000021,0xaa0103e5,0xf90000a4,0xf94000a0,0xd2800001,0xd4000021,
               0xf94000a0,0xd65f03c0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture(words))
            build(exefs,root/'bundle');compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so',heap_capacity=0x200000)
            c=b.context(budget=50)
            self.assertEqual(b.process(c,quantum=4),3)
            self.assertEqual((c.pc,c.x[3],c.x[5],c.x[31]),(b.base+0x30,b.tls_base,b.heap_base,b.stack_top))
            self.assertEqual(struct.unpack_from('<Q',b.memory,b.tls_base-b.base)[0],42)
            self.assertEqual(struct.unpack_from('<Q',b.memory,b.heap_base-b.base)[0],0)
            self.assertEqual(c.halted,2)
            # A process with no reserved heap must reject rather than invent a mapping.
            c=b.context(entry=b.base+0x18,budget=10);c.x[1]=0x400000
            self.assertEqual(b.process(c),7)
            self.assertEqual(c.pending_svc,1)
if __name__=='__main__':unittest.main()
