# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from inspect_image import Image, Segment, ImageError
from emit_c import generate
from native_entry_map import entry_map, validated_parts, verify_lookup, map_summary
from phase9_evidence import structural_text_evidence
from test_native_performance import compile_source


class NativeEntryMapTests(unittest.TestCase):
    def test_native_lookup_exact_membership_and_forged_equal_popcount(self):
        raw=struct.pack('<5I',0xd61f0000,0xd2800541,0xd65f03c0,0xffffffff,0)
        im=Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx')])
        code,g=generate(im,full_text_candidates=True)
        record=entry_map(im,g)
        self.assertEqual(record['spans'],[dict(start=0,slots=5,bits='07')])
        self.assertEqual(map_summary(record)['supported'],3)
        bad=copy.deepcopy(record);bad['spans'][0]['bits']='0b'
        validated_parts(im,bad,3)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'map.so')
                for bias in (0x10000,0x20000,0x100000000):
                    lib.recomp_image_set_base(bias)
                    result=verify_lookup(im,record,3,bias,lib.recomp_image_lookup)
                    self.assertEqual(result,dict(aligned_slots=5,supported=3,lookup_checks=9,rejected_checks=6))
                    with self.assertRaisesRegex(ImageError,'native entry map mismatch'):
                        verify_lookup(im,bad,3,bias,lib.recomp_image_lookup)
        bad['spans'][0]['bits']='87'
        with self.assertRaisesRegex(ImageError,'padding'):validated_parts(im,bad,3)
        with self.assertRaises(ImageError):entry_map(im,dict(instructions=[dict(pc=4,op='NOP'),dict(pc=4,op='NOP')]))
        with self.assertRaises(ImageError):entry_map(im,dict(instructions=[dict(pc=20,op='NOP')]))

    def test_chunked_bitmap_popcount_and_canonical_encoding(self):
        # More than one popcount chunk, followed by partially used last byte.
        data=bytes([0x81,0xff,0x00,0x55])*2050+bytes([0x01])
        slots=len(data)*8-7
        im=Image('ELF64',0,[Segment('text',0,bytes(slots*4),slots*4,'rx')])
        count=2050*(2+8+0+4)+1
        record=dict(format='kart-native-entry-map-1',supported=count,
                    spans=[dict(start=0,slots=slots,bits=data.hex())])
        self.assertEqual(validated_parts(im,record,count),[(0,slots,data)])
        for last in ('0A',' 1','-1','é1','0g'):
            with self.subTest(last=last):
                record['spans'][0]['bits']=data.hex()[:-2]+last
                with self.assertRaisesRegex(ImageError,'encoding'):
                    validated_parts(im,record,count)
        record['spans'][0]['bits']=data.hex()[:-2]+'03'
        with self.assertRaisesRegex(ImageError,'padding'):
            validated_parts(im,record,count)
        record['spans'][0]['bits']=data.hex()[:-2]+'00'
        with self.assertRaisesRegex(ImageError,'popcount'):
            validated_parts(im,record,count)

    def test_structural_conflicts_are_not_dropped(self):
        raw=struct.pack('<II4s6iII',0,8,b'MOD0',64,0,0,0,0,0,0xe7ffdefe,0)
        im=Image('NSO0',0,[Segment('text',0,raw,len(raw),'rx')]);im.nso_mod0_link=(8,72)
        graph=dict(instructions=[dict(pc=0,op='UNSUPPORTED',operands={}),
                    dict(pc=8,op='ADR',operands={}),dict(pc=12,op='UNSUPPORTED',operands={}),
                    dict(pc=36,op='UNSUPPORTED',operands={})])
        result=structural_text_evidence(im,graph,'cortex-a57')
        self.assertEqual((result['unsupported'],result['uncovered']),(3,7))
        entries={x['pc']:x for x in result['findings']}
        self.assertEqual(entries[4]['structural_role'],'MOD0-link')
        self.assertEqual(entries[8]['state'],'supported')
        self.assertEqual(entries[8]['structural_role'],'MOD0-magic')
        self.assertEqual(entries[12]['state'],'unknown')
        self.assertEqual(entries[36]['encoding'],'A64-unallocated-major-group')
        self.assertEqual(entries[40]['structural_role'],'zero-fill-candidate')

    def test_compiled_run_geometry_and_invalid_report(self):
        from audit_entry_geometry import check_module
        n=2048;absent={8,1024,4096,8188}
        im=Image('ELF64',0,[Segment('text',0,bytes(n*4),n*4,'rx')])
        g=dict(instructions=[dict(pc=i*4,op='RET',operands={})
                             for i in range(n) if i*4 not in absent])
        module=dict(native_entry_map=map_summary(entry_map(im,g)),
                    structural_text_evidence=structural_text_evidence(im,g))
        result=check_module(im,module)
        self.assertEqual(result['lookup_checks'],8*n+4)
        self.assertEqual(result['absent'],len(absent))
        bad=copy.deepcopy(module);bad['native_entry_map']['sha256']='0'*64
        with self.assertRaisesRegex(ImageError,'bitmap identity mismatch'):
            check_module(im,bad)

    def test_native_span_matches_scalar_checks_at_bounds(self):
        import ctypes as C
        from run_bundle import compile_runner, native_span_checker
        self.assertIsNone(native_span_checker(object()))
        # Two adjacent ranges at the top of the guest address space.
        # Absent entries, misalignment and the representable outside
        # boundary must be checked identically by the two paths.
        im=Image('ELF64',0,[Segment('text-a',0,bytes(16),16,'rx'),
                            Segment('text-b',16,bytes(16),16,'rx')])
        record=dict(format='kart-native-entry-map-1',supported=4,spans=[
            dict(start=0,slots=4,bits='05'),dict(start=16,slots=4,bits='0a')])
        base=(1<<64)-32
        inside={base,base+8,base+20,base+28}
        callback=C.CFUNCTYPE(C.c_void_p,C.c_uint64)
        lookup=callback(lambda pc: 1 if pc in inside else None)
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'runner.so'
            compile_runner(path)
            check=native_span_checker(C.CDLL(str(path)))
            scalar=verify_lookup(im,record,4,base,lookup)
            self.assertEqual(verify_lookup(im,record,4,base,lookup,check_span=check),scalar)
            inside.remove(base+8)
            with self.assertRaisesRegex(ImageError,f'mismatch at {base+8:#x}'):
                verify_lookup(im,record,4,base,lookup,check_span=check)
            inside.add(base+8);inside.add(base+1)
            with self.assertRaisesRegex(ImageError,f'mismatch at {base+1:#x}'):
                verify_lookup(im,record,4,base,lookup,check_span=check)
            with self.assertRaisesRegex(ImageError,'invalid native entry bitmap span'):
                check(lookup,base,4,bytes())

    def test_bundle_checks_real_native_membership_before_execution(self):
        import json
        from build_bundle import build, digest
        from run_bundle import Bundle, compile_runner
        from unittest.mock import Mock, patch
        from test_audit_exefs import nso_with_exception_landing_pad
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(nso_with_exception_landing_pad())
            output=root/'bundle';build(exefs,output,embedded_roots=True,full_text_candidates=True)
            runner=root/'runner.so';compile_runner(runner)
            validator=Mock(wraps=validated_parts)
            with patch('run_bundle.validated_parts',validator), patch('native_entry_map.validated_parts',validator):
                bundle=Bundle(exefs,output,runner)
            self.assertEqual(validator.call_count,1)
            self.assertEqual(bundle.entry_map_checks['main']['supported'],5)
            self.assertEqual(bundle.entry_map_checks['main']['aligned_slots'],6)
            # Simulate a build defect rather than a damaged artifact: preserve
            # all hashes and popcounts but swap the absent metadata entry.
            report=output/'main'/'image.json';meta=json.loads(report.read_text())
            meta['native_entry_map']['spans'][0]['bits']='3e'
            report.write_text(json.dumps(meta))
            manifest=output/'bundle.experimental.json';m=json.loads(manifest.read_text())
            m['modules'][0]['metadata_sha256']=digest(report)
            manifest.write_text(json.dumps(m))
            with self.assertRaisesRegex(ImageError,'native entry map mismatch'):
                Bundle(exefs,output,runner)

            meta['native_entry_map']['spans'][0]['bits']='3E'
            report.write_text(json.dumps(meta))
            m['modules'][0]['metadata_sha256']=digest(report)
            manifest.write_text(json.dumps(m))
            with patch('run_bundle.C.CDLL',side_effect=AssertionError('native library opened before preflight')):
                with self.assertRaisesRegex(ImageError,'invalid entry bitmap encoding'):
                    Bundle(exefs,output,runner)

if __name__=='__main__':unittest.main()
