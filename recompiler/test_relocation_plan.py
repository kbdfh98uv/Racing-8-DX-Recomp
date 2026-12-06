# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from unittest.mock import patch
from inspect_image import parse, ImageError
from test_inspect_image import nso
from relocate import plan, prepare, layout, resolve, export_index

class RelocationPlanTests(unittest.TestCase):
    def test_plan_matches_committed_memory(self):
        images=[('main',parse(nso())),('sdk',parse(nso()))]
        mappings,size,regions,writes=plan(images)
        actual,memory,actual_regions,count=prepare(images)
        self.assertEqual((actual,actual_regions,count),(mappings,regions,len(writes)))
        self.assertEqual(len(memory),size)
        for pos,value in writes.items():
            self.assertEqual(int.from_bytes(memory[pos:pos+8],'little'),value)
        self.assertEqual(len(writes),2)

    def test_invalid_plan_never_allocates_guest_memory(self):
        im=parse(nso());im.relocations.append(dict(im.relocations[0]))
        with patch('relocate.bytearray',create=True,side_effect=AssertionError('allocated too soon')):
            with self.assertRaisesRegex(ImageError,'duplicate relocation'):
                prepare([('main',im)])
        im.relocations.pop();im.relocations[0]['type']=999
        with self.assertRaisesRegex(ImageError,'unsupported relocation'):
            plan([('main',im)])

    def test_index_preserves_existing_scope_order_and_visibility(self):
        a,b,c=[parse(nso()) for _ in range(3)]
        a.symbols[1].update(defined=False,section=0,value=0,size=0)
        b.symbols[1]['visibility']=2
        mappings,_=layout([('rtld',a),('main',b),('sdk',c)])
        exports=export_index(mappings)
        self.assertEqual(resolve(mappings[0],1,mappings,exports),mappings[2].bias+8)
        b.symbols[1]['visibility']=0
        b.symbols[1]['binding']=2
        exports=export_index(mappings)
        self.assertEqual(resolve(mappings[0],1,mappings,exports),mappings[1].bias+8)
        self.assertEqual(resolve(mappings[0],1,mappings),mappings[1].bias+8)

if __name__=='__main__':unittest.main()
