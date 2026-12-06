# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import struct
import unittest
from inspect_image import parse, Image, Segment, ImageError
from test_inspect_image import nso, dynamic_elf
from relocate import prepare

def elf_with_tags(tags):
    raw=dynamic_elf()
    raw[0x200:0x290]=bytes(0x90)
    for i,tag in enumerate([*tags,(0,0)]):
        struct.pack_into('<qQ',raw,0x200+16*i,*tag)
    return raw

class RelocationFormatTests(unittest.TestCase):
    def test_sectionless_relr_address_and_bitmap(self):
        raw=elf_with_tags([(36,0x5120),(35,16),(37,8)])
        struct.pack_into('<QQ',raw,0x320,0x5180,1|(1<<1)|(1<<3))
        struct.pack_into('<qqqq',raw,0x380,0x4000,-8,0,0x4004)
        im=parse(raw)
        self.assertEqual([(r['target'],r['type'],r['addend'],r['source']) for r in im.relocations],
                         [(0x5180,1027,0x4000,'relr'),(0x5188,1027,-8,'relr'),
                          (0x5198,1027,0x4004,'relr')])
        self.assertEqual(im.symbols,[])

    def test_relr_bss_and_consecutive_bitmaps(self):
        im=Image('ELF64',0,[Segment('text',0,b'\x00'*4,4,'rx'),
                            Segment('data',0x1000,b'\x12',0x1000,'rw')])
        im.relr_table(struct.pack('<QQQ',0x1000,3,3),'relr')
        self.assertEqual([(r['target'],r['addend']) for r in im.relocations],
                         [(0x1000,0x12),(0x1008,0),(0x1200,0)])

    def test_malformed_relr(self):
        for entries in ((3,), (0x5182,), (0x6000,), (0x5180,0x5180),
                        (0x5180,3,0x5188), (0x5180,1<<63|1)):
            raw=elf_with_tags([(36,0x5120),(35,8*len(entries)),(37,8)])
            struct.pack_into('<'+'Q'*len(entries),raw,0x320,*entries)
            with self.subTest(entries=entries),self.assertRaises(ImageError):parse(raw)
        for tags in ([(36,0x5120)],[(35,8)],[(36,0x5120),(35,7)],
                     [(36,0x5120),(35,8),(37,16)]):
            with self.subTest(tags=tags),self.assertRaises(ImageError):parse(elf_with_tags(tags))

    def test_rel_implicit_addend_and_plt(self):
        raw=elf_with_tags([(17,0x5120),(18,16),(19,16)])
        struct.pack_into('<QQ',raw,0x320,0x5180,1027)
        struct.pack_into('<q',raw,0x380,-16)
        im=parse(raw)
        self.assertEqual(im.relocations,[dict(target=0x5180,type=1027,symbol_index=0,
                                             symbol='',addend=-16,source='rel')])
        for typ in (283,1028):
            struct.pack_into('<Q',raw,0x328,typ)
            with self.assertRaisesRegex(ImageError,'unsupported implicit REL'):parse(raw)
        raw=elf_with_tags([(4,0x50a0),(5,0x5100),(6,0x50c0),(10,5),(11,24),
                           (23,0x5120),(2,16),(20,17)])
        struct.pack_into('<QQ',raw,0x320,0x5180,(1<<32)|1026)
        struct.pack_into('<q',raw,0x380,8)
        self.assertEqual(parse(raw).relocations,[dict(target=0x5180,type=1026,symbol_index=1,
                                                      symbol='foo',addend=0,source='jmprel')])

    def test_nso_relr_applied_by_existing_relocator(self):
        raw=bytearray(nso())
        data_off,=struct.unpack_from('<I',raw,0x30)
        # Preserve header symbol table; replace RELA dynamic tags.
        for i,tag in enumerate(((36,0x2080),(35,16),(37,8),(0,0))):
            struct.pack_into('<qQ',raw,data_off+16*i,*tag)
        struct.pack_into('<QQ',raw,data_off+0x80,0x20c0,3)
        struct.pack_into('<qq',raw,data_off+0xc0,8,-8)
        raw[0xe0:0x100]=hashlib.sha256(raw[data_off:data_off+256]).digest()
        im=parse(raw)
        mappings,memory,regions,count=prepare([('main',im)])
        self.assertEqual(count,2)
        self.assertEqual(struct.unpack_from('<QQ',memory,0x20c0),(0x10008,0xfff8))

    def test_sectioned_relr(self):
        raw=elf_with_tags([(36,0x5120),(35,8),(37,8)])
        struct.pack_into('<Q',raw,0x320,0x5180)
        struct.pack_into('<Q',raw,0x380,0x4000)
        struct.pack_into('<Q',raw,40,0x400)
        struct.pack_into('<HHH',raw,58,64,2,0)
        raw.extend(bytes(128))
        struct.pack_into('<IIQQQQIIQQ',raw,0x440,0,19,2,0x5120,0x320,8,0,0,8,8)
        self.assertEqual(parse(raw).relocations[0]['addend'],0x4000)
        struct.pack_into('<Q',raw,0x440+16,0x5130)
        with self.assertRaisesRegex(ImageError,'lacks matching section'):parse(raw)

    def test_nso_header_symbols_without_mod0(self):
        raw=bytearray(nso())
        struct.pack_into('<I',raw,0x104,0)
        raw[0xa0:0xc0]=hashlib.sha256(raw[0x100:0x110]).digest()
        im=parse(raw)
        self.assertEqual(im.symbols[1]['name'],'foo')
        self.assertEqual(im.report()['function_entries'],[0,8])
        self.assertEqual(im.relocations,[])
        self.assertEqual(im.dynamic,[])

    def test_nso_header_and_hash_count_must_agree(self):
        raw=bytearray(nso())
        ro_off,=struct.unpack_from('<I',raw,0x20)
        data_off,=struct.unpack_from('<I',raw,0x30)
        struct.pack_into('<IIIII',raw,ro_off+0xa0,1,2,1,0,0)
        struct.pack_into('<qQ',raw,data_off+6*16,4,0x10a0)
        def hashes():
            for i,off in ((1,ro_off),(2,data_off)):
                raw[0xa0+i*32:0xc0+i*32]=hashlib.sha256(raw[off:off+256]).digest()
        hashes()
        self.assertEqual(len(parse(raw).symbols),2)
        struct.pack_into('<IIIII',raw,ro_off+0xa0,1,1,0,0,0)
        hashes()
        with self.assertRaisesRegex(ImageError,'hash symbol count disagrees'):parse(raw)

    def test_dynamic_section_must_match_mapped_bytes(self):
        raw=elf_with_tags([(36,0x5120),(35,8),(37,8)])
        struct.pack_into('<Q',raw,0x320,0x5180)
        struct.pack_into('<Q',raw,0x330,0x5188)
        struct.pack_into('<Q',raw,40,0x400)
        struct.pack_into('<HHH',raw,58,64,2,0)
        raw.extend(bytes(128))
        struct.pack_into('<IIQQQQIIQQ',raw,0x440,0,19,2,0x5120,0x330,8,0,0,8,8)
        with self.assertRaisesRegex(ImageError,'bytes disagree'):parse(raw)

    def test_real_linker_elf_rela_relr_and_stripped_metadata(self):
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path
        clang=shutil.which('clang');lld=shutil.which('ld.lld')
        if not clang or not lld:self.skipTest('requires clang and ld.lld')
        assembly=(
            '.text\n.global start\n.type start,%function\n'
            'start: mov x0,#42\nret\n.size start,.-start\n'
            '.data\n.p2align 3\n.local local_data\n'
            'local_data: .quad 7\n.quad local_data\n.quad local_data+8\n'
            '.quad local_data\n.quad start\n')
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'a.s').write_text(assembly)
            subprocess.run([clang,'--target=aarch64-linux-gnu','-c',str(p/'a.s'),'-o',str(p/'a.o')],check=True)
            for style in ('sysv','gnu','both'):
                subprocess.run([lld,'-shared','-e','start','--hash-style='+style,
                                '--pack-dyn-relocs=relr','-o',str(p/'a.so'),str(p/'a.o')],check=True)
                raw=bytearray((p/'a.so').read_bytes())
                sectioned=parse(raw)
                struct.pack_into('<Q',raw,40,0)
                struct.pack_into('<HHH',raw,58,0,0,0)
                stripped=parse(raw)
                def canonical(im):
                    return sorted((r['target'],r['type'],r['symbol'],r['addend']) for r in im.relocations)
                self.assertEqual(canonical(sectioned),canonical(stripped))
                self.assertEqual(len(stripped.relocations),4)
                self.assertEqual(sum(r['type']==1027 for r in stripped.relocations),3)
                self.assertEqual(sum(r['type']==257 and r['symbol']=='start' for r in stripped.relocations),1)
                self.assertEqual(stripped.report()['function_entries'],[stripped.entry])

if __name__=='__main__':unittest.main()
