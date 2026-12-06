# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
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

if __name__=='__main__':unittest.main()
