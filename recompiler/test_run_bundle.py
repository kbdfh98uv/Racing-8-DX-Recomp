# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from build_bundle import build
from run_bundle import Bundle,compile_runner
from relocate import prepare
from inspect_image import parse,ImageError
from test_inspect_image import nso

def fixture(words,undefined=False):
    raw=bytearray(nso())
    assert len(words)==4
    struct.pack_into('<4I',raw,256,*words)
    raw[0xa0:0xc0]=hashlib.sha256(raw[256:272]).digest()
    if undefined:
        # rodata's second ELF64 symbol is foo: mark it undefined.
        struct.pack_into('<HQQ',raw,272+0x38+6,0,0,0)
        raw[0xc0:0xe0]=hashlib.sha256(raw[272:528]).digest()
    return bytes(raw)

class RunnerTests(unittest.TestCase):
    def test_native_cross_module(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            # rtld: branch past MOD0, load relocated foo pointer, BR X1.
            (exefs/'rtld').write_bytes(fixture((0x14000002,0x1000,0xf9400041,0xd61f0020),True))
            (exefs/'main').write_bytes(nso())
            build(exefs,root/'bundle')
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            rtld,main=b.maps
            self.assertEqual(b.relocations,2)
            self.assertEqual(struct.unpack_from('<Q',b.memory,0x20c0)[0],main.bias+8)
            c=b.context(budget=10);c.x[2]=rtld.bias+0x20c0
            self.assertEqual(b.run(c),1)
            self.assertEqual((c.x[0],c.pc,c.chain_budget),(42,0x7ffffffffc,5))
            self.assertFalse(c.host_mem)
            c=b.context(entry=rtld.bias+4,budget=10)
            self.assertEqual(b.run(c),4) # no native block for metadata
            c=b.context(budget=1);c.x[2]=rtld.bias+0x20c0
            self.assertEqual(b.run(c),0)
            self.assertEqual((c.pc,c.chain_budget),(rtld.bias+8,0))
            c.chain_budget=4;self.assertEqual(b.run(c),1)
            c=b.context(budget=5);c.x[2]=rtld.bias+0x1800
            self.assertEqual(b.run(c),3) # unmapped gap must fault
            self.assertEqual(c.pc,rtld.bias+8)
    def test_mutable_three_load_call_rechecks_native_destination(self):
        # MOV X19,LR; LDR X1,[X2]; LDR X1,[X1]; LDR X1,[X1];
        # BLR X1; RET X19. The last guest slot is relocated to the other
        # module at startup, but no pointer in the chain is a static proof.
        words=(0x14000002,0x1000,0xaa1e03f3,0xf9400041,
               0xf9400021,0xf9400021,0xd63f0020,0xd65f0260)
        text=struct.pack('<8I',*words)
        raw=bytearray(fixture(words[:4],undefined=True))
        raw[256:272]=text
        for offset in (0x18,0x60):struct.pack_into('<I',raw,offset,len(text))
        for offset in (0x20,0x30):
            original,=struct.unpack_from('<I',raw,offset)
            struct.pack_into('<I',raw,offset,original+len(text)-16)
        raw[0xa0:0xc0]=hashlib.sha256(text).digest()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'rtld').write_bytes(raw)
            (exefs/'main').write_bytes(nso())
            build(exefs,root/'bundle');compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            source,dest=b.maps
            first=source.bias+0x2080
            second=source.bias+0x2088
            last=source.bias+0x20c0
            struct.pack_into('<QQ',b.memory,first-b.base,second,last)
            self.assertEqual(struct.unpack_from('<Q',b.memory,last-b.base)[0],dest.bias+8)

            def run():
                c=b.context(budget=16);c.x[2]=first;c.x[0]=99
                return b.run(c),c

            result,c=run()
            self.assertEqual((result,c.x[0]),(1,42))
            self.assertEqual(c.x[30],source.bias+28)
            # Retarget the same slot to the destination's native RET.
            # MOVZ at +8 must not run again via a cached initial pointer.
            struct.pack_into('<Q',b.memory,last-b.base,dest.bias+12)
            result,c=run()
            self.assertEqual((result,c.x[0]),(1,99))
            self.assertEqual(c.x[30],source.bias+28)

            # Immutable-looking metadata inside text, an unaligned native
            # address and a readable data word are all non-native entries.
            for invalid in (dest.bias+4,dest.bias+9,last):
                with self.subTest(target=invalid-dest.bias):
                    struct.pack_into('<Q',b.memory,last-b.base,invalid)
                    result,c=run()
                    self.assertEqual((result,c.pc,c.x[0],c.chain_budget),(4,invalid,99,10))
                    self.assertEqual(c.x[30],source.bias+28)

    def test_unresolved_import(self):
        with self.assertRaises(ImageError):
            prepare([('main',parse(fixture((0x14000002,0x1000,0xd2800540,0xd65f03c0),True)))])
    def test_code_relocation_rejected(self):
        im=parse(nso());im.relocations[0]['target']=8
        with self.assertRaises(ImageError):prepare([('main',im)])

    def test_bundle_integrity_checked_before_loading_native_code(self):
        import json
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(nso())
            dest=root/'bundle';build(exefs,dest)
            for name in ('image.c','aot_context.h','image.json'):
                artifact=dest/'main'/name
                original=artifact.read_bytes()
                artifact.write_bytes(original+b' ')
                with patch('run_bundle.C.CDLL',side_effect=AssertionError('loaded too early')):
                    with self.assertRaisesRegex(ImageError,'artifact mismatch'):
                        Bundle(exefs,dest,root/'runner.so')
                artifact.write_bytes(original)
            manifest=dest/'bundle.experimental.json'
            data=json.loads(manifest.read_text());data['coverage_complete']=True
            manifest.write_text(json.dumps(data))
            with self.assertRaisesRegex(ImageError,'wrong experimental manifest'):
                Bundle(exefs,dest,root/'runner.so')

    def test_native_exclusive_pair_runner(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            # Branch past MOD0, LDXP X0,X1,[X2], STXP W3,X0,X1,[X2].
            raw=bytearray(fixture((0x14000002,0x1000,0xc87f0440,0xc8230440)))
            # Append RET, expanding the text and shifting the file offsets
            # of rodata/data while preserving all guest virtual addresses.
            raw[272:272]=struct.pack('<I',0xd65f03c0)
            struct.pack_into('<I',raw,0x18,20)
            struct.pack_into('<I',raw,0x60,20)
            struct.pack_into('<I',raw,0x20,276)
            struct.pack_into('<I',raw,0x30,532)
            raw[0xa0:0xc0]=hashlib.sha256(raw[256:276]).digest()
            (exefs/'main').write_bytes(raw)
            build(exefs,root/'bundle');compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            base=b.maps[0].bias;addr=base+0x2080;off=addr-b.base
            values=(0xfedcba9876543210,0x123456789abcdef0)
            struct.pack_into('<QQ',b.memory,off,*values)
            c=b.context(budget=3);c.x[2]=addr
            self.assertEqual(b.run(c),0)
            self.assertEqual((c.x[0],c.x[1],c.x[3],c.chain_budget),(*values,0,0))
            self.assertEqual(struct.unpack_from('<QQ',b.memory,off),values)
            c=b.context(entry=base+12,budget=1);c.x[2]=addr;c.x[0]=1;c.x[1]=2
            self.assertEqual(b.run(c),0);self.assertEqual(c.x[3],1)
            self.assertEqual(struct.unpack_from('<QQ',b.memory,off),values)
            c=b.context(entry=base+8,budget=2);c.x[2]=addr+8
            self.assertEqual(b.run(c),3);self.assertEqual(c.pc,base+8)
            # Read-only rodata: valid reservation, but failed store changes no bytes.
            ro=base+0x1080;before=bytes(b.memory[ro-b.base:ro-b.base+16])
            c=b.context(entry=base+8,budget=2);c.x[2]=ro;c.x[3]=99
            self.assertEqual(b.run(c),3);self.assertEqual((c.pc,c.x[3]),(base+12,99))
            self.assertEqual(bytes(b.memory[ro-b.base:ro-b.base+16]),before)

if __name__=='__main__':unittest.main()
