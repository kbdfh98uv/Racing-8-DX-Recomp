# SPDX-License-Identifier: GPL-3.0-or-later
import importlib.util
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
spec=importlib.util.spec_from_file_location('bundle',Path(__file__).resolve().parents[1]/'tools/assemble-n100-bundle.py')
b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
class BundleTests(unittest.TestCase):
    def test_legacy_kit(self):
        self._assemble_and_reject(b.LEGACY_WRAPPER)

    def test_bridge_only_kit(self):
        self._assemble_and_reject(b.RELEASE_BRIDGE)

    def _assemble_and_reject(self,launch_script):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);c=root/'cli';e=root/'engine';out=root/'out'
            identity='a'*64;stamp='b'*10+'-abi6';commit='c'*40
            def write(r,n,v):
                p=r/n;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(v)
            def manifest(r):
                (r/'SHA256SUMS').write_text(''.join(f'{b.digest(p)}  {p.relative_to(r).as_posix()}\n' for p in sorted(r.rglob('*')) if p.is_file() and p.name!='SHA256SUMS'))
            for n in ('app/kartrecomp-setup','app/kartrecomp-build'):write(c,n,'mock')
            write(c,'docs/LOW_SPEC_CLI.md','mock')
            write(c,launch_script,"printf '%s\\n' \"$KARTRECOMP_VALIDATED_ENGINE_DIR\" \"$@\"\n")
            write(c,'ENGINE_PATCHSET.txt',f'candidate_source_sha256={identity}\ncandidate_patch_stamp={stamp}\n')
            write(c,'BUILD_INFO.txt',f'commit={commit}\n')
            for n,v in [('mk8d-engine','mock'),('kartrecomp-export','mock'),('ENGINE_VERSION',stamp),('ENGINE_SOURCE_SHA256',identity),('SOURCE_COMMIT',commit)]:write(e,n,v+'\n')
            manifest(c);manifest(e)
            with patch.object(b,'digest',wraps=b.digest) as hashed:
                b.assemble(c,e,out)
            hashed_paths=[call.args[0] for call in hashed.call_args_list]
            self.assertEqual(len(hashed_paths),len(set(hashed_paths)))
            self.assertFalse(any(c in p.parents or e in p.parents for p in hashed_paths))
            self.assertEqual(len(hashed_paths),len((out/'SHA256SUMS').read_text().splitlines()))
            self.assertIn('engine_stamp='+stamp,(out/'BUNDLE_INFO.txt').read_text())
            self.assertTrue((out/'run.sh').stat().st_mode&0o111)
            b.verified(out,{'engine/mk8d-engine','cli/app/kartrecomp-setup','run.sh'})
            cmd=[str(out/'run.sh'),'setup','/test/App Dir','/test/A profile','--base','/test/base file']
            routed=subprocess.run(cmd,check=True,capture_output=True,text=True).stdout.splitlines()
            args=['/test/App Dir',str(out/'cli'),'/test/A profile','setup','--base','/test/base file']
            self.assertEqual(routed,[str(out/'engine')]+(cmd[1:] if launch_script==b.LEGACY_WRAPPER else args))
            self.assertIn('cli/docs/LOW_SPEC_CLI.md',(out/'README.txt').read_text())
            if launch_script==b.RELEASE_BRIDGE:
                help_text=subprocess.run([str(out/'run.sh'),'--help'],check=True,capture_output=True,text=True).stdout
                self.assertIn('play-direct',help_text)
                bad=subprocess.run([str(out/'run.sh'),'play','/test/App Dir','/test/A profile'],capture_output=True)
                self.assertEqual(bad.returncode,2)
                self.assertEqual(bad.stdout,b'')
            (c/launch_script).unlink()
            manifest(c)
            for extra in (False,True):
                if extra:write(c,launch_script,'not checksummed')
                with self.assertRaisesRegex(ValueError,'missing checksummed CLI launch script'):
                    b.assemble(c,e,root/'bad')
                self.assertFalse((root/'bad').exists())
            write(c,launch_script,"printf '%s\\n' \"$KARTRECOMP_VALIDATED_ENGINE_DIR\" \"$@\"\n")
            manifest(c)
            with self.assertRaises(ValueError):b.assemble(c,e,out)
            write(e,'mk8d-engine','tampered')
            with self.assertRaisesRegex(ValueError,'checksum mismatch'):b.assemble(c,e,root/'bad')
            self.assertFalse((root/'bad').exists())
            write(e,'ENGINE_VERSION','d'*10+'-abi6');manifest(e)
            with self.assertRaises(ValueError):b.assemble(c,e,root/'bad')
            self.assertFalse((root/'bad').exists())
if __name__=='__main__':unittest.main()
