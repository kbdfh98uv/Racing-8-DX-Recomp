# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from build_bundle import build
from run_bundle import Bundle,compile_runner
from test_inspect_image import nso

def fixture(words):
    raw=nso()
    header=bytearray(raw[:256])
    code=struct.pack('<'+'I'*len(words),*words)
    ro=raw[272:528];data=raw[528:]
    result=bytearray()
    for i,seg in enumerate((code,ro,data)):
        struct.pack_into('<I',header,0x10+i*16,256+len(result))
        struct.pack_into('<I',header,0x18+i*16,len(seg))
        struct.pack_into('<I',header,0x60+i*4,len(seg))
        header[0xa0+i*32:0xc0+i*32]=hashlib.sha256(seg).digest()
        result+=seg
    return bytes(header+result)

class ProcessTest(unittest.TestCase):
    def test_guest_threads(self):
        # Actual AArch64 encodings assembled with clang --target=aarch64-linux-gnu.
        # Parent: CreateThread; StartThread; yield; ExitThread.
        # Child: mov x1,#42; str x1,[x0]; ExitThread.
        words=(0x14000002,0x1000,0xd4000101,0xaa0103e0,0xd4000121,
               0xd2800000,0xd4000161,0xd4000141,0xd65f03c0,
               0xd2800541,0xf9000001,0xd4000141,0xd65f03c0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture(words))
            build(exefs,root/'bundle',roots={'main':[0x24]})
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            c=b.context(budget=100)
            c.x[1]=b.base+0x24;c.x[2]=b.base+0x2100;c.x[3]=b.base+0x2200
            c.x[4]=32;c.x[5]=0
            self.assertEqual(b.process(c,quantum=2),8)
            self.assertEqual(struct.unpack_from('<Q',b.memory,0x2100)[0],42)
            # Seven executed parent instructions and three child instructions;
            # neither unreachable RET after ExitThread consumes budget.
            self.assertEqual(c.chain_budget,90)
            self.assertFalse(c.host_mem)
            c=b.context(budget=20);c.x[1]=b.base+4 # metadata is not executable native code
            c.x[3]=b.base+0x2200
            self.assertEqual(b.process(c),7)
            self.assertEqual(c.pending_svc,8)
    def test_unimplemented_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture((0x14000002,0x1000,0xd4000fe1,0xd65f03c0)))
            build(exefs,root/'bundle')
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so');c=b.context(budget=10)
            self.assertEqual(b.process(c),2)
            self.assertEqual(c.pending_svc,127)
            self.assertEqual(c.chain_budget,8)

if __name__=='__main__':unittest.main()
