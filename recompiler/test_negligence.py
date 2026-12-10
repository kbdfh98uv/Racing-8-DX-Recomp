# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile
from audit_exefs import audit
from build_bundle import build
from inspect_image import ImageError, parse
from negligence import Plan, read_catalog, selected_plan, sha, text_segment
from run_bundle import Bundle, compile_runner
from test_audit_exefs import nso_with_exception_landing_pad


class NegligenceTests(unittest.TestCase):
    def fixture(self, root):
        exefs=root/'exefs';exefs.mkdir()
        raw=nso_with_exception_landing_pad();text=text_segment(parse(raw)).data
        doc=dict(schema=1,address_convention='RVA from decompressed .text base; Atmosphere IPS offset = RVA + 0x100; little-endian 32-bit words',modules={},profiles=[])
        for name in ('main','sdk'):
            (exefs/name).write_bytes(raw)
            doc['modules'][name]=dict(build_id=raw[0x40:0x60].hex(),sha256_nso=sha(raw),sha256_text=sha(text),text_size=len(text),text_rva=0)
        for name,value in (('profile-a',7),('profile-b',9),('30FPS-test',2)):
            doc['profiles'].append(dict(name=name,modules={m:[dict(rva=8,expected=0xd2800540,replacement=0xd2800000|(v<<5))] for m,v in (('main',value),('sdk',value+1))}))
        catalog=root/'catalog.json';catalog.write_text(json.dumps(doc))
        return exefs,catalog,doc,raw

    def test_two_module_preflight_and_catalog_failures(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs,catalog,doc,raw=self.fixture(root)
            original=sha(raw);plan=Plan(catalog,'profile-a',exefs)
            for name in ('main','sdk'):
                im=plan.apply(name,raw,parse(raw));self.assertNotEqual(text_segment(im).data,text_segment(parse(raw)).data)
                self.assertEqual(sha((exefs/name).read_bytes()),original)
            with self.assertRaisesRegex(ImageError,'together'):selected_plan(catalog,None,exefs)
            for badname in ('missing','30FPS-test'):
                with self.assertRaises(ImageError):Plan(catalog,badname,exefs)
            for change in ('word','overlap','size','identity','metadata'):
                bad=copy.deepcopy(doc);r=bad['profiles'][0]['modules']['sdk'][0]
                if change=='word':r['expected']^=1
                if change=='overlap':bad['profiles'][0]['modules']['sdk'].append(r.copy())
                if change=='size':bad['modules']['sdk']['text_size']+=4
                if change=='identity':bad['modules']['sdk']['build_id']='f'*64
                if change=='metadata':r['rva']=4
                catalog.write_text(json.dumps(bad))
                with self.subTest(change=change),self.assertRaises(ImageError):Plan(catalog,'profile-a',exefs)
                self.assertEqual(sha((exefs/'main').read_bytes()),original)
                self.assertEqual(sha((exefs/'sdk').read_bytes()),original)
            catalog.write_text(json.dumps(doc));(exefs/'sdk').unlink()
            with self.assertRaises(ImageError):Plan(catalog,'profile-a',exefs)
            (exefs/'sdk').write_bytes(raw)
            z=root/'input.zip'
            with ZipFile(z,'w') as f:f.writestr('integration/catalog.json',catalog.read_bytes())
            self.assertEqual(Plan(z,'profile-a',exefs).manifest,plan.manifest)
            with ZipFile(z,'w') as f:f.writestr('other.json',catalog.read_bytes())
            with self.assertRaises(ImageError):read_catalog(z)

    def test_native_bundle_profile_identity_and_original_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs,catalog,doc,raw=self.fixture(root)
            opts=dict(embedded_roots=True,negligence_catalog=catalog,negligence_profile='profile-a')
            with self.assertRaisesRegex(ImageError,'experimental'):build(exefs,root/'candidate',candidate=('dev','4.0.1',('main','sdk')),**opts)
            with self.assertRaisesRegex(ImageError,'fresh analysis'):audit(exefs,dossier=root/'fake.zip',**opts)
            report=audit(exefs,**opts)
            self.assertEqual(report['relocation_preflight']['status'],'validated')
            out=root/'mod';m=build(exefs,out,**opts)
            self.assertEqual(m['negligence'],report['negligence']);self.assertFalse(m['engine_compatible'])
            baseline=root/'original';build(exefs,baseline,embedded_roots=True)
            runner=root/'runner.so';compile_runner(runner)
            with self.assertRaisesRegex(ImageError,'matching private catalog'):Bundle(exefs,out,runner)
            with self.assertRaisesRegex(ImageError,'matching private catalog'):Bundle(exefs,baseline,runner,negligence_catalog=catalog)
            for path,cat,values in ((baseline,None,(42,42)),(out,catalog,(7,8))):
                b=Bundle(exefs,path,runner,negligence_catalog=cat)
                for mapping,value in zip(b.maps,values):
                    c=b.context(entry=mapping.bias,budget=8);self.assertEqual((b.run(c),c.x[0]),(1,value))
            doc['profiles'][0]['modules']['sdk'][0]['replacement']^=32
            catalog.write_text(json.dumps(doc))
            with self.assertRaisesRegex(ImageError,'profile/catalog mismatch'):Bundle(exefs,out,runner,negligence_catalog=catalog)
            self.assertEqual((exefs/'main').read_bytes(),raw);self.assertEqual((exefs/'sdk').read_bytes(),raw)

    def test_ips_reference_reader_rejects_out_of_bounds_and_truncation(self):
        from verify_negligence import ips_text
        text=bytes(8)
        # IPS offsets include the 0x100-byte header; the catalog does not.
        self.assertEqual(ips_text(text,b'PATCH'+bytes.fromhex('0001040002aabb')+b'EOF'),bytes(4)+b'\xaa\xbb'+bytes(2))
        self.assertEqual(ips_text(text,b'PATCH'+bytes.fromhex('00010000000003cc')+b'EOF'),b'\xcc'*3+bytes(5))
        for bad in (b'',b'PATCH',b'PATCH'+bytes.fromhex('0000ff0001aa')+b'EOF',
                    b'PATCH'+bytes.fromhex('0001070002aabb')+b'EOF',b'PATCHEOFx',
                    b'PATCH'+bytes.fromhex('00010000000000cc')+b'EOF'):
            with self.assertRaises(ImageError):ips_text(text,bad)

    def test_certifier_binds_variant_to_its_own_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs,catalog,doc,_=self.fixture(root)
            opts=dict(embedded_roots=True,full_text_candidates=True,hosted_system=True,
                      guest_cpu='cortex-a57',negligence_catalog=catalog,negligence_profile='profile-a')
            report=audit(exefs,strict_cfg=True,check_relocations=True,**opts)
            audit_file=root/'audit.json';audit_file.write_text(json.dumps(report))
            out=root/'mod';build(exefs,out,**opts)
            runner=root/'runner.so';compile_runner(runner)
            cmd=[sys.executable,str(Path(__file__).with_name('certify_indirect.py')),
                 '--exefs',str(exefs),'--audit',str(audit_file),'--bundle',str(out),'--runner',str(runner)]
            missing=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
            self.assertEqual(missing.returncode,2);self.assertIn('explicit private catalog',missing.stderr)
            cmd+=['--negligence-catalog',str(catalog)]
            checked=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
            self.assertEqual(checked.returncode,0,checked.stderr)
            result=json.loads(checked.stdout)
            self.assertTrue(result['cfg_native_coverage_certified']);self.assertFalse(result['production_ready'])
            self.assertEqual(result['certificate_scope'],'negligence-variant')
            self.assertEqual(result['negligence'],report['negligence'])
            report['negligence']['profile']='profile-b';audit_file.write_text(json.dumps(report))
            rejected=subprocess.run(cmd,capture_output=True,text=True,timeout=30)
            self.assertEqual(rejected.returncode,2);self.assertIn('audit/bundle identity mismatch',rejected.stderr)

if __name__=='__main__':unittest.main()
