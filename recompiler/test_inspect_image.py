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

if __name__=='__main__':unittest.main()
