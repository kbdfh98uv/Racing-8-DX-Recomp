# SPDX-License-Identifier: GPL-3.0-or-later
import io
import json
import struct
import unittest
from zipfile import ZipFile
from inspect_image import Image, Segment, ImageError
from dossier_cfg import inventory, compare_graph


class DossierTests(unittest.TestCase):
    def fixture(self, *, target='0x8', reg='x8', owner='0x0', omit=False):
        raw=struct.pack('<4I',0x94000002,0xd63f0100,0xd65f03c0,0x17ffffff)
        im=Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx')])
        data=io.BytesIO()
        with ZipFile(data,'w') as z:
            z.writestr('original_validation.json',json.dumps({'main':{'sha256':'test','fde':2}}))
            z.writestr('main/input/text.bin',raw)
            z.writestr('main/input/plt.tsv','address\tsymbol\n')
            z.writestr('main/input/functions.tsv','start\tend_exclusive\tsize\tfde\tsymbol\n0x0\t0x8\t8\t0x10\t\n0xc\t0x10\t4\t0x20\t\n')
            z.writestr('main/input/calls.tsv','function\tinstruction\ttarget\tsymbol_or_register\tkind\n'
                       f'{owner}\t0x0\t{target}\t\tother\n'+('' if omit else f'0x0\t0x4\tindirect\t{reg}\tindirect\n'))
            z.writestr('main/input/external_branches.tsv','function\tinstruction\ttarget\tsymbol\n0xc\t0xc\t0x8\t\n')
        data.seek(0)
        return data,im

    def test_verify_and_compare(self):
        data,im=self.fixture()
        with ZipFile(data) as z:
            sites,info=inventory(z,'main','test',im,[(0,8),(12,16)],set())
        self.assertEqual(info['records'],3)
        self.assertTrue(info['raw_edge_inventory_complete'])
        self.assertEqual(info['other_call_targets'],1)
        graph=dict(instructions=[dict(pc=0,op='BL'),dict(pc=4,op='BLR'),dict(pc=8,op='RET')],
                   unresolved=[dict(pc=4,kind='indirect_call')])
        counts=compare_graph(sites,graph)['counts']
        self.assertEqual(counts,dict(site_decoded=2,site_not_decoded=1,
                                    direct_target_decoded=1,indirect_unresolved=1))
        graph['unresolved']=[]
        graph['recovered_indirect']=[dict(pc=4,target=8)]
        self.assertEqual(compare_graph(sites,graph)['counts']['indirect_recovered'],1)

    def test_reject_forged_edges_identity_and_ranges(self):
        for kwargs in (dict(target='0xc'),dict(reg='x9'),dict(owner='0xc'),dict(omit=True)):
            data,im=self.fixture(**kwargs)
            with ZipFile(data) as z,self.assertRaises(ImageError):
                inventory(z,'main','test',im,[(0,8),(12,16)],set())
        data,im=self.fixture()
        with ZipFile(data) as z:
            for digest,ranges in [('wrong',[(0,8),(12,16)]),('test',[(0,12),(12,16)])]:
                with self.assertRaises(ImageError):inventory(z,'main',digest,im,ranges,set())

if __name__=='__main__':unittest.main()
