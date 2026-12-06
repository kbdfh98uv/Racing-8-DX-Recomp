# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from audit_exefs import audit
from test_inspect_image import nso

class AuditTests(unittest.TestCase):
    def test_complete_inventory_even_when_one_module_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'rtld').write_bytes(nso(True))
            (root/'main').write_bytes(nso())
            (root/'subsdk0').write_bytes(b'bad')
            (root/'sdk').write_bytes(nso())
            report=audit(root)
            self.assertEqual([m['name'] for m in report['modules']],['rtld','main','subsdk0','sdk'])
            self.assertEqual((report['modules_analyzed'],report['modules_blocked'],report['modules_error']),(3,0,1))
            self.assertEqual(report['totals']['decoded_slots'],9)
            self.assertEqual(report['totals']['unclassified_slots'],3)
            self.assertEqual(report['opcode_counts'],{'B':3,'MOVZ':3,'RET':3})
            self.assertFalse(report['production_ready'])
            self.assertFalse(report['coverage_complete'])

    def test_unsupported_words_are_ranked_without_emitting_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            raw=bytearray(nso())
            struct.pack_into('<I',raw,0x108,0xffffffff)
            raw[0xa0:0xc0]=hashlib.sha256(raw[0x100:0x110]).digest()
            (root/'main').write_bytes(raw)
            (root/'sdk').write_bytes(raw)
            result=audit(root)
            self.assertEqual(result['modules_blocked'],2)
            self.assertEqual(result['unsupported_word_counts'],{'0xffffffff':2})
            self.assertEqual(result['totals']['unsupported_decoded_slots'],2)
            self.assertEqual(list(sorted(p.name for p in root.iterdir())),['main','sdk'])
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),'--exefs',tmp]
            run=subprocess.run(cmd,capture_output=True,text=True,check=False)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout),result)

    def test_budget_and_symlink_are_explicit_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'main').write_bytes(nso())
            (root/'sdk').symlink_to(root/'main')
            result=audit(root,max_instructions=1)
            self.assertEqual(result['modules_error'],2)
            self.assertEqual(result['modules_analyzed'],0)
            self.assertTrue(all(m['status']=='error' for m in result['modules']))

    def test_relocation_preflight_across_modules(self):
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'rtld').write_bytes(fixture((0x14000002,0x1000,0xf9400041,0xd61f0020),True))
            (root/'main').write_bytes(nso())
            report=audit(root,check_relocations=True)
            self.assertEqual(report['relocation_preflight'],
                             dict(status='validated',mapped_bytes=0x6000,writes=2))
            self.assertFalse(report['production_ready'])
            (root/'main').unlink()
            (root/'main').write_bytes(fixture((0x14000002,0x1000,0xd2800540,0xd65f03c0),True))
            report=audit(root,check_relocations=True)
            self.assertEqual(report['relocation_preflight']['status'],'blocked')
            self.assertIn('unresolved strong',report['relocation_preflight']['error'])
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),'--exefs',tmp,'--relocations']
            run=subprocess.run(cmd,capture_output=True,text=True,check=False)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout),report)

if __name__=='__main__':unittest.main()
