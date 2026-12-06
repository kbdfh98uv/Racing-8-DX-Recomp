# SPDX-License-Identifier: GPL-3.0-or-later
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from inspect_image import ImageError
from production_manifest import render_manifest,preview

class ProductionManifestTests(unittest.TestCase):
    def test_roundtrip_actual_loader_parser(self):
        # Extract the exact added header from the current strict inventory patch,
        # rather than maintaining a second, possibly divergent C++ parser.
        repo=Path(__file__).resolve().parents[1]
        patch=(repo/'patches/suyu/0024-strict-module-inventory.patch').read_text()
        hunk=patch.split('diff --git a/src/frontend_common/kart_module_manifest.h',1)[1].split('\ndiff --git ',1)[0]
        header='\n'.join(line[1:] for line in hunk.splitlines()
                         if line.startswith('+') and not line.startswith('+++'))+'\n'
        self.assertIn('ValidateModuleFiles',header)
        host=r'''
#include "kart_module_manifest.h"
#include <cassert>
int main(int argc,char** argv){
    assert(argc==3);
    using namespace KartStaticRecomp;
    auto root=std::filesystem::path(argv[1]);
    ModuleManifest m;
    assert(ReadModuleManifest(root/"module.candidate.json",m));
    assert(m.engine_version=="dev-abi6"&&m.update=="4.0.1");
    assert((m.modules==std::vector<std::string>{"rtld","image","subsdk2","sdk"}));
    assert(ValidateModuleFiles(root,m,argv[2]));
    assert(!std::filesystem::exists(root/"module.json"));
    assert(!std::filesystem::exists(root/"module.pending.json"));
}
'''
        for cxx in ('g++','clang++'):
            if not shutil.which(cxx):continue
            with self.subTest(cxx=cxx),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'kart_module_manifest.h').write_text(header);(p/'host.cpp').write_text(host)
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror',
                                str(p/'host.cpp'),'-o',str(p/'fixture')],check=True)
                for ext in ('.so','.dll'):
                    root=p/ext[1:];root.mkdir()
                    for n in ('rtld','image','subsdk2','sdk'):(root/('recompiled_'+n+ext)).write_bytes(b'fixture')
                    preview(root,'dev-abi6','4.0.1',('rtld','main','subsdk2','sdk'),ext)
                    subprocess.run([str(p/'fixture'),str(root),ext],check=True)

    def test_reject_invalid_identity_and_inventory(self):
        good=('rtld','main','sdk')
        for ver in ('','../dev','x'*129,'a\nb','é'):
            with self.subTest(ver=ver),self.assertRaises(ImageError):render_manifest(ver,'4.0.1',good,good)
        for bad in ((),('image',),('sdk','main'),('main','main'),('main','other'),('main','../sdk')):
            with self.subTest(bad=bad),self.assertRaises(ImageError):render_manifest('dev','4.0.1',bad,bad)
        with self.assertRaises(ImageError):render_manifest('dev','4.0.0',good,good)
        with self.assertRaises(ImageError):render_manifest('dev','4.0.1',good,('main','sdk'))
        self.assertEqual(json.loads(render_manifest('dev','3.0.4',good,good))['modules'],['rtld','image','sdk'])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);main=root/'recompiled_image.so'
            with self.assertRaises(ImageError):preview(root,'dev','4.0.1',('main',),'.so')
            main.write_bytes(b'fixture')
            for name in ('recompiled_sdk.so','RECOMPILED_IMAGE.SO','recompiled_image.dll'):
                extra=root/name;extra.write_bytes(b'fixture')
                with self.assertRaises(ImageError):preview(root,'dev','4.0.1',('main',),'.so')
                extra.unlink()
            main.unlink();(root/'other').write_bytes(b'fixture');main.symlink_to('other')
            with self.assertRaises(ImageError):preview(root,'dev','4.0.1',('main',),'.so')
            main.unlink();main.write_bytes(b'fixture')
            path=preview(root,'dev','4.0.1',('main',),'.so')
            before=path.read_bytes()
            with self.assertRaises(FileExistsError):preview(root,'new','4.0.1',('main',),'.so')
            self.assertEqual(path.read_bytes(),before)
            self.assertFalse((root/'module.json').exists())
            self.assertFalse((root/'module.pending.json').exists())

if __name__=='__main__':unittest.main()
