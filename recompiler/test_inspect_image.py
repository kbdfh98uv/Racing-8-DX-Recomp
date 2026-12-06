# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import struct
import unittest
from inspect_image import parse, lz4, ImageError


def nso(compressed=False):
    text=struct.pack('<IIII',0x14000002,0x1000,0xd2800540,0xd65f03c0)
    ro=bytearray(256); data=bytearray(256)
    struct.pack_into('<4si',ro,0,b'MOD0',0x1000)
    strings=b'\0foo\0'; ro[0x80:0x85]=strings
    struct.pack_into('<IBBHQQ',ro,0x38,1,0x12,0,1,8,8)
    tags=[(5,0x1080),(6,0x1020),(10,5),(11,24),(7,0x2080),(8,24),(9,24),(0,0)]
    for i,t in enumerate(tags):struct.pack_into('<qQ',data,i*16,*t)
    struct.pack_into('<QQq',data,0x80,0x20c0,(1<<32)|1025,0)
    h=bytearray(256); h[:4]=b'NSO0';struct.pack_into('<I',h,12,56|int(compressed))
    struct.pack_into('<IIII',h,0x90,0x80,5,0x20,48)
    out=bytearray()
    for i,raw in enumerate((text,ro,data)):
        wire=b'\xf0\x01'+raw if compressed and i==0 else raw
        struct.pack_into('<IIII',h,0x10+i*16,256+len(out),0x1000*i,len(raw),0x100 if i==2 else 0)
        struct.pack_into('<I',h,0x60+i*4,len(wire));h[0xa0+i*32:0xc0+i*32]=hashlib.sha256(raw).digest();out+=wire
    return bytes(h+out)

def dynamic_elf():
    # ELF64 ET_DYN, two PT_LOADs and PT_DYNAMIC, no section headers.
    raw=bytearray(0x400);raw[:16]=b'\x7fELF\x02\x01\x01'+bytes(9)
    struct.pack_into('<HHIQQQIHHHHHH',raw,16,3,183,1,0x4000,64,0,0,64,56,3,0,0,0)
    for i,ph in enumerate(((1,5,0x100,0x4000,0,8,8,1),
                           (1,6,0x200,0x5000,0,0x200,0x200,1),
                           (2,6,0x200,0x5000,0,0x90,0x90,8))):
        struct.pack_into('<IIQQQQQQ',raw,64+i*56,*ph)
    struct.pack_into('<II',raw,0x100,0xd2800540,0xd65f03c0)
    tags=((4,0x50a0),(5,0x5100),(6,0x50c0),(10,5),(11,24),
          (7,0x5120),(8,24),(9,24),(0,0))
    for i,tag in enumerate(tags):struct.pack_into('<qQ',raw,0x200+16*i,*tag)
    struct.pack_into('<IIIII',raw,0x2a0,1,2,1,0,0)
    struct.pack_into('<IBBHQQ',raw,0x2d8,1,0x12,0,1,0x4000,8)
    raw[0x300:0x305]=b'\0foo\0'
    struct.pack_into('<QQq',raw,0x320,0x5180,(1<<32)|1025,0)
    return raw

class Tests(unittest.TestCase):
    def test_nso(self):
        a,b=parse(nso()),parse(nso(True));self.assertEqual(a.report(),b.report())
        self.assertEqual(a.symbols[1]['name'],'foo');self.assertEqual(a.relocations[0]['symbol'],'foo');self.assertEqual(a.relocations[0]['type'],1025);self.assertEqual(a.segments[2].memsz,512)
    def test_lz4(self):
        self.assertEqual(lz4(b'\x10a\x01\x00\x10z',6),b'aaaaaz')
        for raw,n in [(b'\xf0',1),(b'\x10a\x00\x00',5),(b'\x10a\x02\x00',5),(b'\x10',1),(b'\x10a',2)]:
            with self.subTest(raw=raw),self.assertRaises(ImageError):lz4(raw,n)
    def test_invalid_nso(self):
        raw=nso()
        for off,value in [(4,1),(12,128),(0x10,0),(0x14,1),(0x18,0xffffffff),(0x20,0x100),(0x24,0),(0x90,0xffff),(0x9c,25),(0xa0,0)]:
            bad=bytearray(raw);struct.pack_into('<I',bad,off,value)
            with self.subTest(offset=off),self.assertRaises(ImageError):parse(bad)
        for bad in (raw[:255],raw[:-1],b'unknown'):
            with self.assertRaises(ImageError):parse(bad)
    def test_elf(self):
        # ELF64 executable with one PT_LOAD and 2 instructions, no sections.
        h=bytearray(0x100);h[:16]=b'\x7fELF\x02\x01\x01'+bytes(9)
        struct.pack_into('<HHIQQQIHHHHHH',h,16,2,183,1,0x4000,64,0,0,64,56,1,0,0,0)
        struct.pack_into('<IIQQQQQQ',h,64,1,5,0x100,0x4000,0,8,8,1)
        raw=bytes(h)+struct.pack('<II',0xd2800540,0xd65f03c0)
        im=parse(raw);self.assertEqual(im.entry,0x4000);self.assertEqual(im.read(0x4000,8),raw[-8:])
        for off,fmt,n in [(18,'H',62),(24,'Q',0x5000),(32,'Q',0xffff),(54,'H',55),(96,'Q',99),(104,'Q',1)]:
            bad=bytearray(raw);struct.pack_into('<'+fmt,bad,off,n)
            with self.subTest(offset=off),self.assertRaises(ImageError):parse(bad)

    def test_sectionless_dynamic_elf(self):
        im=parse(dynamic_elf())
        self.assertEqual(im.symbols[1]['name'],'foo')
        self.assertEqual(im.report()['function_entries'],[0x4000])
        self.assertEqual(im.relocations,[dict(target=0x5180,type=1025,
            symbol_index=1,symbol='foo',addend=0,source='rela')])

    def test_sectionless_dynamic_elf_rejects_invalid_metadata(self):
        for off,fmt,value in ((0x200,'q',0x1234), # missing supported symbol hash
                              (0x208,'Q',0x5fff), # unmapped hash
                              (0x2a0,'I',0), (0x2a4,'I',1000001),
                              (0x2a8,'I',2), # out-of-range bucket
                              (0x248,'Q',0), # empty string table
                              (0x258,'Q',16), # wrong symbol entry size
                              (0x2d8,'I',5), # invalid name offset
                              (0x328,'Q',(2<<32)|1025), # invalid symbol index
                              (0x270,'q',4)): # duplicate hash tag
            raw=dynamic_elf();struct.pack_into('<'+fmt,raw,off,value)
            with self.subTest(offset=off),self.assertRaises(ImageError):parse(raw)

    def test_sectionless_dynamic_elf_relative_only(self):
        raw=dynamic_elf()
        tags=((7,0x5120),(8,24),(9,24),(0,0))
        for i,tag in enumerate(tags):struct.pack_into('<qQ',raw,0x200+16*i,*tag)
        struct.pack_into('<QQq',raw,0x320,0x5180,1027,0x4000)
        im=parse(raw)
        self.assertEqual(im.symbols,[])
        self.assertEqual(im.relocations[0]['addend'],0x4000)

    def test_elf_relocation_uses_linked_symbol_table(self):
        raw=dynamic_elf()
        # Disable PT_DYNAMIC and append five section headers.
        struct.pack_into('<H',raw,56,2)
        struct.pack_into('<Q',raw,40,0x400)
        struct.pack_into('<HHH',raw,58,64,5,0)
        raw.extend(bytes(5*64))
        raw[0x300:0x309]=b'\0foo\0bar\0'
        struct.pack_into('<IBBHQQ',raw,0x358,5,0x12,2,1,0x4004,4)
        # SHT_STRTAB, two SHT_SYMTABs, SHT_RELA linked to the second.
        sections=((0,3,0,0,0x300,9,0,0,1,0),
                  (0,2,0,0,0x2c0,48,1,1,8,24),
                  (0,2,0,0,0x340,48,1,1,8,24),
                  (0,4,0,0,0x320,24,3,0,8,24))
        for i,section in enumerate(sections,1):
            struct.pack_into('<IIQQQQIIQQ',raw,0x400+64*i,*section)
        im=parse(raw)
        rel=im.relocations[0]
        self.assertEqual(rel['symbol_index'],3)
        self.assertEqual(im.symbols[rel['symbol_index']]['name'],'bar')
        self.assertEqual(im.symbols[rel['symbol_index']]['value'],0x4004)

    def test_nso_dynamic_hash_without_header_symbols(self):
        raw=bytearray(nso())
        # Clear optional NSO dynstr/dynsym ranges and use a dynamic SysV hash.
        struct.pack_into('<IIII',raw,0x90,0,0,0,0)
        ro_off,=struct.unpack_from('<I',raw,0x20)
        data_off,=struct.unpack_from('<I',raw,0x30)
        struct.pack_into('<IIIII',raw,ro_off+0xa0,1,2,1,0,0)
        # Replace DT_RELAENT (default 24) with DT_HASH.
        struct.pack_into('<qQ',raw,data_off+6*16,4,0x10a0)
        for i,off in ((1,ro_off),(2,data_off)):
            raw[0xa0+i*32:0xc0+i*32]=hashlib.sha256(raw[off:off+256]).digest()
        im=parse(raw)
        self.assertEqual(im.symbols[1]['name'],'foo')
        self.assertEqual(im.relocations[0]['symbol'],'foo')
        self.assertEqual(im.report()['function_entries'],[0,8])

    def test_gnu_hash_sectionless_elf(self):
        raw=dynamic_elf()
        struct.pack_into('<qQ',raw,0x200,0x6ffffef5,0x50a0)
        struct.pack_into('<IIIIQII',raw,0x2a0,1,1,1,5,0xffffffffffffffff,1,193491849)
        im=parse(raw)
        self.assertEqual(len(im.symbols),2)
        self.assertEqual(im.relocations[0]['symbol'],'foo')
        self.assertEqual(im.report()['function_entries'],[0x4000])

    def test_gnu_hash_multiple_buckets_and_dual_hash(self):
        raw=dynamic_elf()
        # The original SysV table has three symbols, now stored at 0x380.
        struct.pack_into('<IIIII',raw,0x2a0,1,3,1,0,2)
        struct.pack_into('<I',raw,0x2b4,0)
        struct.pack_into('<qQ',raw,0x220,6,0x5180)
        struct.pack_into('<qQ',raw,0x230,10,9)
        struct.pack_into('<qQ',raw,0x270,0x6ffffef5,0x5140)
        raw[0x300:0x309]=b'\0foo\0bar\0'
        struct.pack_into('<IBBHQQ',raw,0x398,1,0x12,0,1,0x4000,4)
        struct.pack_into('<IBBHQQ',raw,0x3b0,5,0x12,0,1,0x4004,4)
        struct.pack_into('<IIIIQIIII',raw,0x340,2,1,1,5,0xffffffffffffffff,
                         2,1,193491849,193487035)
        im=parse(raw)
        self.assertEqual([s['name'] for s in im.symbols],['','foo','bar'])
        self.assertEqual(im.report()['function_entries'],[0x4000,0x4004])
        for off,value in ((0x344,2),(0x358,1),(0x360,193491848),(0x364,193487034),(0x2a4,2)):
            bad=bytearray(raw);struct.pack_into('<I',bad,off,value)
            with self.subTest(offset=off),self.assertRaises(ImageError):parse(bad)

    def test_gnu_hash_invalid_metadata(self):
        raw=dynamic_elf()
        struct.pack_into('<qQ',raw,0x200,0x6ffffef5,0x50a0)
        struct.pack_into('<IIIIQII',raw,0x2a0,1,1,1,5,0xffffffffffffffff,1,193491849)
        for off,value in ((0x2a0,0),(0x2a4,0),(0x2a8,3),(0x2ac,32),
                          (0x2b8,2),(0x2bc,193491848)):
            bad=bytearray(raw);struct.pack_into('<I',bad,off,value)
            with self.subTest(offset=off),self.assertRaises(ImageError):parse(bad)

    def test_gnu_hash_empty_buckets(self):
        raw=dynamic_elf()
        struct.pack_into('<qQ',raw,0x200,0x6ffffef5,0x50a0)
        struct.pack_into('<IIIIQII',raw,0x2a0,1,2,1,5,0,0,0)
        im=parse(raw)
        self.assertEqual(len(im.symbols),2)
        self.assertEqual(im.relocations[0]['symbol'],'foo')

if __name__=='__main__':unittest.main()
