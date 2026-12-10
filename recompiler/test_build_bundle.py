# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from build_bundle import build,digest,write_report
from inspect_image import ImageError
from test_inspect_image import nso

class BundleTest(unittest.TestCase):
    def test_embedded_roots_compile_and_execute_synthetic_landing_entry(self):
        from run_bundle import Bundle, compile_runner
        from test_audit_exefs import nso_with_exception_landing_pad
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso_with_exception_landing_pad())
            baseline=root/'baseline';native=root/'embedded';candidate=root/'candidate'
            old=build(src,baseline,profile='n100')
            cmd=[sys.executable,str(Path(__file__).with_name('build_bundle.py')),
                 '--exefs',str(src),'--out',str(native),'--profile','n100','--embedded-roots']
            run=subprocess.run(cmd,check=True,capture_output=True,text=True,timeout=45)
            new=json.loads(run.stdout)
            self.assertNotIn('embedded_roots',old)
            self.assertTrue(new['embedded_roots'])
            self.assertFalse(new['coverage_complete'])
            self.assertFalse(new['engine_compatible'])
            self.assertEqual((old['modules'][0]['translated'],new['modules'][0]['translated']),(3,5))
            report=json.loads((native/'main'/'image.json').read_text())
            self.assertEqual(report['embedded_roots'],dict(fde=1,plt=0,landing_pads=1,unique_roots=2,
                provenance='embedded-entry-candidates-not-runtime-reachability'))
            self.assertNotIn('root_index',report)
            runner=root/'runner.so';compile_runner(runner)
            for path in (baseline,native):
                b=Bundle(src,path,runner)
                c=b.context(budget=8)
                self.assertEqual((b.run(c),c.x[0]),(1,42))
                c=b.context(entry=b.maps[0].bias+16,budget=8)
                # Invoke the candidate entry directly in the test harness:
                # this does not simulate exception dispatch or unwinding.
                self.assertEqual((b.run(c),c.x[0]),(1,44) if path==native else (4,0))
            preview=build(src,candidate,profile='n100',embedded_roots=True,
                          candidate=('dev-abi6','4.0.1',('main',)))
            self.assertTrue(preview['embedded_roots'])
            self.assertEqual(preview['modules'][0]['translated'],5)
            self.assertFalse(preview['engine_compatible'])
            self.assertTrue((candidate/'module.candidate.json').is_file())
            self.assertFalse((candidate/'module.json').exists())
            self.assertFalse((candidate/'module.pending.json').exists())

    def test_full_text_and_abi_candidate_options_preserve_manifest_guards(self):
        from audit_exefs import audit
        from test_audit_exefs import nso_with_exception_landing_pad
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();out=root/'native'
            (src/'main').write_bytes(nso_with_exception_landing_pad())
            with self.assertRaisesRegex(ImageError,'full text candidates require embedded roots'):
                build(src,out,full_text_candidates=True)
            with self.assertRaisesRegex(ImageError,'ABI switch candidates require embedded roots'):
                build(src,out,abi_switch_roots=True)
            manifest=build(src,out,embedded_roots=True,abi_switch_roots=True,full_text_candidates=True)
            self.assertTrue(manifest['abi_switch_roots'] and manifest['full_text_candidates'])
            self.assertFalse(manifest['engine_compatible'] or manifest['coverage_complete'])
            report=json.loads((out/'main'/'image.json').read_text())
            self.assertEqual(report['full_text_candidates']['missing_lowerable_slots'],0)
            self.assertEqual(report['full_text_candidates']['remaining_nonlowerable'],{'UDF':1})
            self.assertEqual(report['abi_switch_candidates']['sites'],[])
            checked=audit(src,embedded_roots=True,abi_switch_roots=True,full_text_candidates=True,strict_cfg=True)
            self.assertFalse(checked['production_ready'] or checked['coverage_complete'])
            self.assertEqual(checked['modules'][0]['full_text_candidates'],report['full_text_candidates'])

    def test_hosted_certification_build_keeps_experimental_manifest(self):
        from test_audit_exefs import nso_with_exception_landing_pad
        from run_bundle import Bundle,compile_runner
        raw=nso_with_exception_landing_pad()
        header=bytearray(raw[:0x100]);text=raw[0x100:0x118]+struct.pack('<4I',0xd65f03c0,0,0xd65f03c0,0)
        for off,val in ((0x18,len(text)),(0x60,len(text)),(0x20,0x100+len(text)),(0x30,0x200+len(text))):struct.pack_into('<I',header,off,val)
        header[0xa0:0xc0]=hashlib.sha256(text).digest()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();out=root/'bundle'
            (src/'main').write_bytes(header+text+raw[0x118:])
            with self.assertRaisesRegex(ImageError,'certification build requires'):
                build(src,out,certification_build=True)
            with self.assertRaisesRegex(ImageError,'relative entries require'):
                build(src,out,relative_entries=True)
            m=build(src,out,guest_cpu='cortex-a57',embedded_roots=True,full_text_candidates=True,
                    hosted_system=True,unit_source_bytes=65536,certification_build=True,relative_entries=True)
            self.assertIn('-O0',m['compiler_flags']);self.assertNotIn('-O2',m['compiler_flags'])
            self.assertTrue(m['certification_build'] and m['compile_units']['relative_entries'])
            self.assertFalse(m['coverage_complete'] or m['engine_compatible'])
            runner=root/'runner.so';compile_runner(runner);bundle=Bundle(src,out,runner)
            self.assertEqual(bundle.entry_map_checks['main']['supported'],10)
            c=bundle.context(budget=8);self.assertEqual((bundle.run(c),c.x[0]),(1,42))

    def test_stream_write_failure_removes_partial_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();out=root/'partial'
            (src/'main').write_bytes(nso())
            def interrupted(*_args, source_stream, **_kwargs):
                source_stream.write('partial generated source')
                raise OSError('synthetic stream failure')
            with patch('build_bundle.generate',side_effect=interrupted):
                with self.assertRaisesRegex(OSError,'synthetic stream failure'):
                    build(src,out)
            self.assertFalse(out.exists())
            self.assertTrue((src/'main').exists())

    def test_embedded_root_preflight_checks_all_modules_before_compiler(self):
        from test_audit_exefs import nso_with_exception_landing_pad
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();dest=root/'bad'
            (src/'rtld').write_bytes(nso_with_exception_landing_pad())
            (src/'main').write_bytes(nso_with_exception_landing_pad(16))
            with self.assertRaisesRegex(ImageError,'cannot be combined'):
                build(src,dest,root_index=root,embedded_roots=True)
            with patch('build_bundle.shutil.which',side_effect=AssertionError('compiler checked too early')):
                with self.assertRaisesRegex(ImageError,'invalid LSDA landing pad'):
                    build(src,dest,embedded_roots=True)
            self.assertFalse(dest.exists())

    def test_embedded_root_preflight_pins_original_module_bytes(self):
        import build_bundle
        from test_audit_exefs import nso_with_exception_landing_pad
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();dest=root/'bad'
            module=src/'main';raw=nso_with_exception_landing_pad();module.write_bytes(raw)
            original=build_bundle.embedded_root_inventory
            def swap_after_inventory(im):
                result=original(im)
                module.write_bytes(raw+b'X')
                return result
            with patch('build_bundle.embedded_root_inventory',side_effect=swap_after_inventory):
                with self.assertRaisesRegex(ImageError,'input changed after embedded roots preflight'):
                    build(src,dest,embedded_roots=True)
            self.assertFalse(dest.exists())

    def test_streamed_metadata_is_byte_identical(self):
        # Exercise nested values, escaped names, and multiple write batches.
        report=dict(symbols=[dict(name='naïve\udcff',value=i,defined=True)
                             for i in range(4096)],summary={'empty':[], 'state':None})
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=root/'old.json';new=root/'new.json'
            old.write_text(json.dumps(report,sort_keys=True,indent=2)+'\n',encoding='utf-8')
            write_report(new,report)
            self.assertEqual(new.read_bytes(),old.read_bytes())
            self.assertEqual(digest(new),digest(old))

    def test_digest_hashes_empty_and_partial_final_chunk(self):
        data=bytes(range(256))*1025+b'last'
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'image.bin'
            for payload in (b'',data):
                path.write_bytes(payload)
                # Independently require compatibility even on newer CI Python.
                with patch.object(hashlib,'file_digest',side_effect=AttributeError,create=True):
                    self.assertEqual(digest(path),hashlib.sha256(payload).hexdigest())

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
    @staticmethod
    def write_root_index(index,name,original,rows):
        module=index/name
        module.mkdir(parents=True,exist_ok=True)
        (module/'metadata.json').write_text(json.dumps(
            dict(module=name,sha256_original=hashlib.sha256(original).hexdigest())))
        (module/'functions.tsv').write_text('address\tend_inferred\tend_fde_verified\n'+rows)

    def test_indexed_root_runs_only_when_selected_by_native_branch(self):
        from run_bundle import Bundle,compile_runner
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();index=root/'index'
            # Branch past MOD0, dynamic BR X1, then three otherwise unreferenced RETs.
            raw=bytearray(fixture((0x14000002,0x1000,0xd61f0020,0xd65f03c0)))
            raw[272:272]=struct.pack('<2I',0xd65f03c0,0xd65f03c0)
            for off,value in ((0x18,24),(0x60,24),(0x20,280),(0x30,536)):
                struct.pack_into('<I',raw,off,value)
            raw[0xa0:0xc0]=hashlib.sha256(raw[256:280]).digest()
            (src/'main').write_bytes(raw)
            self.write_root_index(index,'main',raw,'c\t10\t10\n10\t14\t\n')
            baseline=root/'baseline';dest=root/'indexed'
            build(src,baseline)
            # Exercise the public CLI and manual root union as well.
            result=subprocess.run([sys.executable,str(Path(__file__).with_name('build_bundle.py')),
                                   '--exefs',str(src),'--out',str(dest),'--root-index',str(index),
                                   '--root','main=0x14'],check=True,capture_output=True,text=True)
            manifest=json.loads(result.stdout)
            self.assertFalse(manifest['coverage_complete'])
            self.assertFalse(manifest['engine_compatible'])
            report=json.loads((dest/'main'/'image.json').read_text())
            self.assertEqual(report['root_index']['selected_functions'],1)
            self.assertEqual(report['root_index']['provenance'],'external-hints-not-certified')
            self.assertNotIn(str(index),(dest/'main'/'image.json').read_text())
            self.assertTrue(any(x['pc']==8 and x['target'] is None for x in report['unresolved']))
            runner=root/'runner.so';compile_runner(runner)
            for directory,offset,status in ((baseline,12,4),(dest,12,1),
                                            (dest,16,4),(dest,20,1)):
                with self.subTest(directory=directory.name,offset=offset):
                    b=Bundle(src,directory,runner)
                    c=b.context(budget=8);c.x[1]=b.maps[0].bias+offset
                    self.assertEqual(b.run(c),status)
                    self.assertEqual(c.pc,c.x[30] if status==1 else c.x[1])

    def test_relocation_roots_compile_candidates_without_freezing_mutable_pointer(self):
        from run_bundle import Bundle,compile_runner
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();index=root/'index'
            # LDR X1,[X2]; BR X1. Three unreferenced RETs can be admitted
            # independently by the relocation, index and manual-root paths.
            raw=bytearray(fixture((0x14000002,0x1000,0xf9400041,0xd61f0020)))
            raw[272:272]=struct.pack('<3I',*(0xd65f03c0,)*3)
            for off,value in ((0x18,28),(0x60,28),(0x20,284),(0x30,540)):
                struct.pack_into('<I',raw,off,value)
            struct.pack_into('<QQq',raw,540+0x80,0x20c0,1027,16) # RELATIVE
            raw[0xa0:0xc0]=hashlib.sha256(raw[256:284]).digest()
            raw[0xe0:0x100]=hashlib.sha256(raw[540:]).digest()
            (src/'main').write_bytes(raw)
            self.write_root_index(index,'main',raw,'14\t18\t18\n')
            plt=root/'plt';merged=root/'all'
            first=build(src,plt,relocation_roots='plt')
            self.assertEqual(first['relocation_roots']['counts']['unique_roots'],0)
            cmd=[sys.executable,str(Path(__file__).with_name('build_bundle.py')),
                 '--exefs',str(src),'--out',str(merged),'--relocation-roots','all',
                 '--root-index',str(index),'--root','main=0x18']
            manifest=json.loads(subprocess.run(cmd,check=True,capture_output=True,text=True).stdout)
            self.assertEqual(manifest['relocation_roots'],dict(
                policy='all',counts=dict(examined=1,executable_pointers=1,unique_roots=1),
                provenance='initial-pointers-not-proven-dynamic-edges'))
            self.assertEqual(manifest['relocation_preflight']['writes'],1)
            self.assertFalse(manifest['coverage_complete'])
            self.assertFalse(manifest['engine_compatible'])
            report=json.loads((merged/'main'/'image.json').read_text())
            self.assertEqual(report['relocation_root_count'],1)
            self.assertEqual(report['root_index']['selected_functions'],1)
            self.assertIn(dict(pc=12,target=None,kind='indirect'),report['unresolved'])
            runner=root/'runner.so';compile_runner(runner)
            for folder,targets in ((plt,((16,4),)),(merged,((16,1),(20,1),(24,1),(4,4)))):
                b=Bundle(src,folder,runner);bias=b.maps[0].bias
                slot=bias+0x20c0;pos=slot-b.base
                self.assertEqual(struct.unpack_from('<Q',b.memory,pos)[0],bias+16)
                for target,status in targets:
                    with self.subTest(folder=folder.name,target=target):
                        if target!=16:struct.pack_into('<Q',b.memory,pos,bias+target)
                        c=b.context(budget=8);c.x[2]=slot
                        self.assertEqual(b.run(c),status)
                        self.assertEqual(c.x[1],bias+target)
                        self.assertEqual(c.pc,c.x[30] if status==1 else bias+target)

    def test_root_index_preflights_all_modules_before_compiler(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();index=root/'index';dest=root/'bad'
            (src/'rtld').write_bytes(nso(True));(src/'main').write_bytes(nso())
            self.write_root_index(index,'rtld',nso(True),'8\t10\t10\n')
            for original,rows,error in ((nso(True),'8\t10\t10\n','root index identity mismatch'),
                                        (nso(),'8\t10\t14\n','FDE hint outside executable range')):
                with self.subTest(error=error):
                    self.write_root_index(index,'main',original,rows)
                    with patch('build_bundle.shutil.which',side_effect=AssertionError('compiler checked too early')):
                        with self.assertRaisesRegex(ImageError,error):build(src,dest,root_index=index)
                    self.assertFalse(dest.exists())

    def test_root_index_pins_module_across_preflight_and_emission(self):
        import build_bundle
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir();index=root/'index';dest=root/'bad'
            module=src/'main';module.write_bytes(nso())
            self.write_root_index(index,'main',nso(),'8\t10\t10\n')
            original=build_bundle.read_root_index
            def swap_after_index(*args,**kwargs):
                result=original(*args,**kwargs)
                module.write_bytes(nso(True))
                return result
            with patch('build_bundle.read_root_index',side_effect=swap_after_index):
                with self.assertRaisesRegex(ImageError,'input changed after root index preflight'):
                    build(src,dest,root_index=index)
            self.assertFalse(dest.exists())

    def test_n100_profile_preserves_portable_isa(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso())
            result=build(src,root/'n100',profile='n100')
            self.assertEqual(result['compiler_profile'],'n100')
            self.assertIn('-march=x86-64',result['compiler_flags'])
            self.assertIn('-mtune=alderlake',result['compiler_flags'])
            self.assertIn('-DKART_AOT_PACKED_FP32',result['compiler_flags'])
            self.assertIn('-fno-fast-math',result['compiler_flags'])
            self.assertFalse(result['coverage_complete'])
            with self.assertRaisesRegex(ImageError,'unknown compilation profile'):
                build(src,root/'bad',profile='native')
            self.assertFalse((root/'bad').exists())
    def test_cli_instruction_budget_fails_closed_and_accepts_exact_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            image=src/'main';image.write_bytes(nso())
            for script,args in (('build_bundle.py',['--exefs',str(src)]),('emit_c.py',[str(image)])):
                with self.subTest(script=script):
                    out=root/script
                    command=[sys.executable,str(Path(__file__).with_name(script)),*args,'--out',str(out),
                             '--max-instructions']
                    for cap,error in (('0','invalid instruction budget'),('2','CFG instruction budget exhausted')):
                        failed=subprocess.run([*command,cap],capture_output=True,text=True)
                        self.assertEqual(failed.returncode,2)
                        self.assertIn(error,failed.stderr)
                        self.assertFalse(out.exists())
                    subprocess.run([*command,'3'],capture_output=True,text=True,check=True)
                    if script=='build_bundle.py':
                        manifest=json.loads((out/'bundle.experimental.json').read_text())
                        self.assertEqual(manifest['modules'][0]['translated'],3)
                        self.assertFalse(manifest['coverage_complete'])
                    else:
                        report=json.loads((out/'translation.json').read_text())
                        self.assertEqual(report['translated'],3)
                        self.assertFalse(report['complete'])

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
            with self.assertRaisesRegex(ImageError,'unresolved strong'):
                build(src,root/'bad',cc='nonexistent-compiler',relocation_roots='all')
            self.assertFalse((root/'bad').exists())
            (src/'main').write_bytes(nso())
            report=build(src,root/'good',validate_relocations=True)
            self.assertEqual(report['relocation_preflight'],dict(mapped_bytes=0x3000,writes=1))
            self.assertFalse(report['engine_compatible'])

    def test_preflight_binds_compiled_input_identity(self):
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

    def test_candidate_bundle_static_exports_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso())
            dest=root/'candidate'
            result=build(src,dest,candidate=('dev-abi6','4.0.1',('main',)))
            self.assertEqual(result['format'],'kart-production-candidate-aot-1')
            self.assertFalse(result['engine_compatible'])
            self.assertFalse(result['coverage_complete'])
            self.assertEqual(result['required_features'],3)
            self.assertEqual(result['relocation_preflight'],dict(mapped_bytes=0x3000,writes=1))
            candidate=dest/'module.candidate.json'
            self.assertEqual(json.loads(candidate.read_text()),dict(engineVersion='dev-abi6',update='4.0.1',modules=['image']))
            self.assertEqual(digest(candidate),result['candidate_manifest_sha256'])
            self.assertEqual(json.loads((dest/'bundle.candidate.json').read_text()),result)
            for forbidden in ('module.json','module.pending.json','bundle.experimental.json'):
                self.assertFalse((dest/forbidden).exists())
            record=result['modules'][0]
            self.assertEqual(digest(dest/record['filename']),record['native_sha256'])
            # Static symbol inspection; do not load or execute candidate libraries.
            symbols=subprocess.check_output(['nm','-D','--defined-only',str(dest/record['filename'])],text=True)
            exports={line.split()[-1] for line in symbols.splitlines() if line.split()}
            self.assertTrue({'recomp_image_abi','recomp_image_features','recomp_image_guard_gen_v1',
                             'recomp_image_fastmem_v1','recomp_image_guard_v2','recomp_image_lookup',
                             'recomp_image_run_slice','recomp_image_set_base','recomp_image_entry'}<=exports)
            # The CLI must enforce candidate-only options before compiling anything.
            cmd=[sys.executable,str(Path(__file__).with_name('build_bundle.py')),
                 '--exefs',str(src),'--out',str(root/'bad'),'--cc','no-such-compiler']
            for args in (['--candidate'],['--engine-version','dev']):
                p=subprocess.run(cmd+args,capture_output=True,text=True)
                self.assertNotEqual(p.returncode,0)
                self.assertIn('candidate',p.stderr)
                self.assertFalse((root/'bad').exists())

    def test_candidate_preflight_rejects_incomplete_inventory_and_imports(self):
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/'exefs';src.mkdir()
            (src/'main').write_bytes(nso())
            with self.assertRaisesRegex(ImageError,'inventory differs'):
                build(src,root/'bad',cc='nonexistent-compiler',candidate=('dev','4.0.1',('main','sdk')))
            self.assertFalse((root/'bad').exists())
            (src/'main').write_bytes(fixture((0x14000002,0x1000,0xd2800540,0xd65f03c0),True))
            with self.assertRaisesRegex(ImageError,'unresolved strong'):
                build(src,root/'bad',cc='nonexistent-compiler',candidate=('dev','4.0.1',('main',)))
            self.assertFalse((root/'bad').exists())

if __name__=='__main__':unittest.main()
