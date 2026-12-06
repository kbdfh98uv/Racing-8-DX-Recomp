# SPDX-License-Identifier: GPL-3.0-or-later
import struct
import unittest
from unittest.mock import patch
from inspect_image import Image, Segment, ImageError, parse
from test_inspect_image import dynamic_elf
from test_relocation_formats import elf_with_tags

class Phase8AcceptanceTests(unittest.TestCase):
    def test_extended_header_counts(self):
        raw=dynamic_elf()
        # Use section zero to carry extended section count, string table and program count.
        struct.pack_into('<H',raw,56,0xffff)
        struct.pack_into('<Q',raw,40,0x400)
        struct.pack_into('<HHH',raw,58,64,0,0xffff)
        raw.extend(bytes(128))
        struct.pack_into('<IIQQQQIIQQ',raw,0x400,0,0,0,0,0,2,0,3,0,0)
        struct.pack_into('<IIQQQQIIQQ',raw,0x440,0,19,2,0x5120,0x320,8,0,0,8,8)
        # Use a RELR-only fixture; original dynamic RELA would require a linked symtab.
        raw[0x200:0x290]=bytes(0x90)
        for i,tag in enumerate(((36,0x5120),(35,8),(37,8),(0,0))):
            struct.pack_into('<qQ',raw,0x200+16*i,*tag)
        struct.pack_into('<Q',raw,0x320,0x5180)
        struct.pack_into('<Q',raw,0x380,0x4000)
        im=parse(raw)
        self.assertEqual(im.relocations[0]['addend'],0x4000)
        for off,value in ((0x404,1),(0x420,0),(0x424,1),(0x428,2),(0x42c,0xffffffff)):
            bad=bytearray(raw);struct.pack_into('<I',bad,off,value)
            with self.subTest(off=off),self.assertRaises(ImageError):parse(bad)

    def test_extended_symbol_index_and_name_identity(self):
        im=Image('ELF64',0,[Segment('text',0,bytes(4),4,'rx')])
        data=struct.pack('<IBBHQQ',1,0x12,0,0xffff,0,4)
        with self.assertRaisesRegex(ImageError,'missing extended'):im.symbol_table(data,b'\0foo\0')
        self.assertEqual(im.symbol_table(data,b'\0foo\0',struct.pack('<I',65521))[0]['extended_section_index'],65521)
        data=struct.pack('<IBBHQQ',1,0x12,0,1,0,4)+struct.pack('<IBBHQQ',3,0x12,0,1,0,4)
        labels=im.symbol_table(data,b'\0\xff\0\\xff\0')
        self.assertNotEqual(labels[0]['name'],labels[1]['name'])
        self.assertEqual(labels[0]['name'].encode('utf-8','surrogateescape'),b'\xff')
        with self.assertRaisesRegex(ImageError,'unexpected extended'):
            im.symbol_table(data,b'\0\xff\0\\xff\0',struct.pack('<II',1,0))

    def test_symbol_name_budget_and_virtual_bounds(self):
        im=Image('ELF64',0,[Segment('text',0,bytes(4),4,'rx')])
        data=struct.pack('<IBBHQQ',1,0x12,0,1,0,4)*3
        with patch('inspect_image.MAX_NAME_BYTES',8):
            with self.assertRaisesRegex(ImageError,'budget'):im.symbol_table(data,b'\0foo\0')
        for va,n in ((0,-1),(-1,1),(2**64-1,2)):
            with self.assertRaises(ImageError):im.read(va,n)

    def test_dynamic_file_bytes_and_unsupported_platform_tables(self):
        raw=dynamic_elf()
        struct.pack_into('<Q',raw,64+2*56+8,0x210)
        with self.assertRaisesRegex(ImageError,'PT_DYNAMIC file bytes disagree'):parse(raw)
        for tag in (0x6000000f,0x60000011,0x70000012):
            with self.subTest(tag=tag),self.assertRaisesRegex(ImageError,'unsupported packed'):
                parse(elf_with_tags([(tag,0x5120)]))

    def test_dynamic_symbol_section_identity(self):
        raw=dynamic_elf()
        struct.pack_into('<Q',raw,40,0x400)
        struct.pack_into('<HHH',raw,58,64,5,0)
        raw.extend(bytes(5*64))
        sections=((0,3,2,0x5100,0x300,5,0,0,1,0),
                  (0,11,2,0x50c0,0x2c0,48,1,1,8,24),
                  (0,2,0,0,0x340,48,1,1,8,24),
                  (0,4,2,0x5120,0x320,24,2,0,8,24))
        raw[0x340:0x370]=raw[0x2c0:0x2f0]
        for i,section in enumerate(sections,1):
            struct.pack_into('<IIQQQQIIQQ',raw,0x400+64*i,*section)
        self.assertEqual(parse(raw).relocations[0]['symbol'],'foo')
        for off,fmt,value,diagnostic in (
            (0x500+40,'I',3,'wrong symbol table'),
            (0x480+16,'Q',0x50d0,'lacks matching section'),
            (0x440+16,'Q',0x5110,'string table disagrees'),
            (0x480+24,'Q',0x340,'symbol/string bytes disagree')):
            bad=bytearray(raw);struct.pack_into('<'+fmt,bad,off,value)
            if off==0x480+24:bad[0x358]=0
            with self.subTest(off=off),self.assertRaisesRegex(ImageError,diagnostic):parse(bad)

if __name__=='__main__':unittest.main()
