#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
from pathlib import Path
import tempfile
import unittest
spec=importlib.util.spec_from_file_location('engine_source_id',Path(__file__).resolve().parents[1]/'packaging/engine_source_id.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
class EngineSourceIdTests(unittest.TestCase):
    def test_runtime_and_patch_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            files=['patches/suyu/0001.patch','runtime/kart_runtime/core.h','packaging/windows/fetch-fork.sh',
                   'packaging/build-engine.sh','packaging/engine_source_id.py','.github/workflows/linux-low-spec-engine.yml']
            for name in files:
                p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b'original\n')
            initial=mod.fingerprint(root)
            self.assertEqual(len(initial),64)
            self.assertEqual(initial,mod.fingerprint(root))
            p=root/files[1];p.write_bytes(b'changed!\n');self.assertNotEqual(initial,mod.fingerprint(root))
            p.write_bytes(b'original\n');self.assertEqual(initial,mod.fingerprint(root))
            (root/'README.md').write_text('unrelated');self.assertEqual(initial,mod.fingerprint(root))
            (root/'patches/suyu/0002.patch').write_bytes(b'new patch');self.assertNotEqual(initial,mod.fingerprint(root))
if __name__=='__main__':unittest.main()
