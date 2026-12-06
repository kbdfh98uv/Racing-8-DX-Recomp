# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import json
from pathlib import Path
import shutil
import tempfile
import unittest
from build_bundle import build,digest
from inspect_image import ImageError
from test_inspect_image import nso

class BundleTest(unittest.TestCase):
    def test_native_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso());(src/'rtld').write_bytes(nso(True))
            dest=root/'bundle'
            result=build(src,dest,'gcc' if shutil.which('gcc') else 'cc')
            self.assertEqual([m['name'] for m in result['modules']],['rtld','main'])
            self.assertFalse(result['engine_compatible'])
            self.assertFalse((dest/'module.json').exists())
            for m in result['modules']:
                path=dest/m['filename'];self.assertEqual(digest(path),m['native_sha256'])
                report=dest/m['name']/'image.json'
                self.assertEqual(digest(report),m['metadata_sha256'])
                coverage=json.loads(report.read_text())['coverage']
                self.assertEqual((coverage['executable_aligned_slots'],coverage['decoded_slots'],
                                  coverage['supported_decoded_slots'],coverage['unclassified_slots']), (4,3,3,1))
                self.assertFalse(coverage['coverage_complete'])
                lib=C.CDLL(str(path));self.assertEqual(lib.kart_aot_experimental_abi(),6)
                self.assertFalse(hasattr(lib,'recomp_image_abi'))
            with self.assertRaises(ImageError):build(src,dest)
            self.assertTrue((dest/'bundle.experimental.json').is_file())
    def test_bad_input_does_not_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(b'invalid')
            with self.assertRaises(ImageError):build(src,root/'bad')
            self.assertFalse((root/'bad').exists())

    def test_relocation_gate_precedes_compiler_and_publication(self):
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(fixture((0x14000002,0x1000,0xd2800540,0xd65f03c0),True))
            with self.assertRaisesRegex(ImageError,'unresolved strong'):
                build(src,root/'bad',cc='nonexistent-compiler',validate_relocations=True)
            self.assertFalse((root/'bad').exists())
            (src/'main').write_bytes(nso())
            report=build(src,root/'good',validate_relocations=True)
            self.assertEqual(report['relocation_preflight'],dict(mapped_bytes=0x3000,writes=1))
            self.assertFalse(report['engine_compatible'])

    def test_preflight_binds_compiled_input_identity(self):
        from unittest.mock import patch
        import build_bundle
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso())
            original=build_bundle.plan
            def change_after_plan(images):
                result=original(images)
                (src/'main').write_bytes(nso(True))
                return result
            with patch('build_bundle.plan',side_effect=change_after_plan):
                with self.assertRaisesRegex(ImageError,'input changed after relocation preflight'):
                    build(src,root/'bad',validate_relocations=True)
            self.assertFalse((root/'bad').exists())

    def test_output_cannot_escape_through_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso())
            (root/'alias').symlink_to(src,target_is_directory=True)
            with self.assertRaisesRegex(ImageError,'outside input'):
                build(src,root/'alias'/'bundle')
            self.assertFalse((src/'bundle').exists())

if __name__=='__main__':unittest.main()
