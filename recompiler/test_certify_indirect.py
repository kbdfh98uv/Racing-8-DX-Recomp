# SPDX-License-Identifier: GPL-3.0-or-later
import copy
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest
from audit_exefs import audit
from build_bundle import build
from certify_indirect import verify_module,verify_registry,verify_cross_module
from inspect_image import ImageError,U64
from run_bundle import Bundle,compile_runner
from test_audit_exefs import nso_with_exception_landing_pad


class IndirectCertificationTests(unittest.TestCase):
    def test_actual_module_registry_and_computed_destinations(self):
        raw=nso_with_exception_landing_pad();header=bytearray(raw[:0x100])
        # Include BR X1, BLR X30 (target must be read before setting LR),
        # RET X30 and terminal exception entries outside the normal path.
        text=raw[0x100:0x118]+struct.pack('<4I',0xd61f0020,0xd63f03c0,0xd65f03c0,0)
        for off,val in ((0x18,len(text)),(0x60,len(text)),(0x20,0x100+len(text)),(0x30,0x200+len(text))):
            struct.pack_into('<I',header,off,val)
        header[0xa0:0xc0]=hashlib.sha256(text).digest();payload=header+text+raw[0x118:]
        options=dict(embedded_roots=True,full_text_candidates=True,guest_cpu='cortex-a57',hosted_system=True)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            for name in ('main','rtld'):(exefs/name).write_bytes(payload)
            report=audit(exefs,strict_cfg=True,check_relocations=True,**options)
            self.assertEqual(report['modules_error'],0)
            out=root/'bundle';build(exefs,out,unit_source_bytes=65536,relative_entries=True,certification_build=True,**options)
            runner=root/'runner.so';compile_runner(runner);bundle=Bundle(exefs,out,runner)
            self.assertEqual(verify_registry(bundle),86)
            self.assertEqual(verify_cross_module(bundle),dict(valid_transfers=8,invalid_transfers=12))
            for m,lib,evidence in zip(bundle.maps,bundle.libs,report['modules']):
                result=verify_module(m.image,lib,evidence,m.bias,[0,1,m.bias,U64])
                self.assertEqual(result['unresolved_sites_checked'],2)
                self.assertEqual(result['indirect_sites'],dict(BR=1,BLR=1,RET=3))
                self.assertEqual(result['single_step_cases'],20)
                self.assertEqual(result['direct_sites'],{'B':1})
                self.assertEqual(result['terminal_faults'],2)
                dropped=copy.deepcopy(evidence);dropped['indirect_sites'].pop()
                with self.assertRaisesRegex(ImageError,'static or unaccounted CFG edge'):
                    verify_module(m.image,lib,dropped,m.bias,[m.bias])
                bad=copy.deepcopy(evidence);bad['indirect_sites'][0]['register']=2
                with self.assertRaisesRegex(ImageError,'unresolved transfer audit mismatch'):
                    verify_module(m.image,lib,bad,m.bias,[m.bias])
            # Corrupt the registry module size: the verifier must not bless
            # a claimed extra entry beyond the generated lookup range.
            bundle.modules[0].size+=4
            with self.assertRaisesRegex(ImageError,'native registry verification failed'):
                verify_registry(bundle)

if __name__=='__main__':unittest.main()
