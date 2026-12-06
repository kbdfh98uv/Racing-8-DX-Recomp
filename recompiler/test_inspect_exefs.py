# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from inspect_image import Image, Segment, ImageError
from inspect_exefs import inventory
from test_inspect_image import nso

class InventoryTests(unittest.TestCase):
    def test_private_inventory_does_not_require_decoder(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/'rtld').write_bytes(nso(True))
            (p/'main').write_bytes(nso())
            result=inventory(p)
            self.assertTrue(result['metadata_supported'])
            self.assertFalse(result['production_ready'])
            self.assertEqual(result['modules_parsed'],2)
            self.assertEqual(result['totals']['relocations'],2)
            self.assertEqual(result['relocation_types'],{1025:2})
            self.assertNotIn(tmp,json.dumps(result))

    def test_unknown_relocation_and_parse_error_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            raw=bytearray(nso());off,=struct.unpack_from('<I',raw,0x30)
            struct.pack_into('<Q',raw,off+0x88,(1<<32)|999)
            raw[0xe0:0x100]=hashlib.sha256(raw[off:off+256]).digest()
            (p/'main').write_bytes(raw)
            (p/'sdk').write_bytes(b'invalid')
            report=inventory(p)
            self.assertEqual((report['modules_parsed'],report['modules_error'],report['modules_unsupported']),(1,1,1))
            self.assertEqual(report['modules'][0]['unsupported_types'],[999])
            self.assertFalse(report['metadata_supported'])
            cmd=[sys.executable,str(Path(__file__).with_name('inspect_exefs.py')),'--exefs',tmp]
            run=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(run.returncode,2)
            (p/'sdk').unlink()
            run=subprocess.run(cmd,capture_output=True,text=True)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout)['modules_unsupported'],1)

    def test_dynamic_terminator_not_enclosing_segment_size(self):
        im=Image('ELF64',0,[Segment('text',0,bytes(4),4,'rx'),
                           Segment('data',0x1000,struct.pack('<qQqQ',5,0x2000,0,0)+bytes(32),64,'rw')])
        with patch('inspect_image.MAX_RECORDS',2):
            self.assertEqual(im.dynamic_table(0x1000,64),{5:0x2000})
        im.segments[1].data=struct.pack('<qQqQ',5,0x2000,6,0x3000)+bytes(32)
        with patch('inspect_image.MAX_RECORDS',2):
            with self.assertRaisesRegex(ImageError,'unterminated'):im.dynamic_table(0x1000,64)

if __name__=='__main__':unittest.main()
