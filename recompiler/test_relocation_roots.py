# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from audit_exefs import audit
from inspect_image import Image,Segment,ImageError
from relocate import Mapping
from relocation_roots import roots_from_plan
from test_inspect_image import nso

class RelocationRootTests(unittest.TestCase):
    def test_candidate_pointers_and_policy(self):
        src=Image('NSO0',0,[Segment('text',0,bytes(16),16,'rx')])
        dst=Image('NSO0',0,[Segment('text',0,bytes(16),16,'rx'),
                            Segment('data',0x100,bytes(16),16,'rw')])
        src.relocations=[dict(type=t,target=0x100+i*8) for i,t in
                         enumerate((1026,1026,1026,1026,1026,1026,1027))]
        mappings=[Mapping('main',src,0x10000),Mapping('sdk',dst,0x20000)]
        writes={0x100:0x20004,0x108:0x20004,0x110:0,0x118:0x20100,
                0x120:0x20003,0x128:0x20010,0x130:0x10008}
        roots,counts=roots_from_plan(mappings,writes,'plt')
        self.assertEqual(roots,{'main':set(),'sdk':{4}})
        self.assertEqual(counts,dict(examined=6,executable_pointers=2,null=1,
                                     not_executable=3,unique_roots=1))
        roots,counts=roots_from_plan(mappings,writes,'all')
        self.assertEqual(roots,{'main':{8},'sdk':{4}})
        self.assertEqual(counts['unique_roots'],2)
        del writes[0x100]
        with self.assertRaises(ImageError):roots_from_plan(mappings,writes,'plt')

    def test_audit_seeds_only_from_validated_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/'main').write_bytes(nso())
            with self.assertRaises(ImageError):audit(root,relocation_roots='all')
            report=audit(root,check_relocations=True,relocation_roots='all')
            self.assertEqual(report['relocation_roots']['counts']['unique_roots'],1)
            self.assertEqual(report['modules'][0]['relocation_root_count'],1)
            self.assertEqual(report['relocation_preflight']['status'],'validated')
            self.assertFalse(report['coverage_complete'])

if __name__=='__main__':unittest.main()
