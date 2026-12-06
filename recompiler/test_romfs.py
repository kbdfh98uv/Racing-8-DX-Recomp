# SPDX-License-Identifier: GPL-3.0-or-later
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

NIL=0xffffffff
def romfs():
    # Root -> child directory "assets" -> file "race.bin".
    d=struct.pack('<6I',0,NIL,24,NIL,NIL,0)
    d+=struct.pack('<6I',0,NIL,NIL,0,NIL,6)+b'assets\0\0'
    f=struct.pack('<IIQQII',24,NIL,0,6,NIL,8)+b'race.bin'
    data_offset=0x200
    directory_hash=struct.pack('<I',0);file_hash=struct.pack('<I',0)
    off=80;parts=[directory_hash,d,file_hash,f];header=[80]
    for part in parts:header.extend([off,len(part)]);off+=len(part)
    header.append(data_offset)
    return struct.pack('<10Q',*header)+b''.join(parts)+bytes(data_offset-off)+b'abcdef'

class RomFsTests(unittest.TestCase):
    def test_streaming_and_malformed(self):
        source=r"""
#include "native_romfs.h"
#include <cassert>
int main(int argc,char**argv){
 assert(argc>2);
 try{
   KartRuntime::NativeRomFs fs(argv[1]);
   assert(std::string(argv[2])=="good");
   assert(fs.FileCount()==1&&fs.Exists("/assets/race.bin")&&!fs.Exists("/../race.bin"));
   assert(fs.FileSize("/assets/race.bin")==6);
   std::array<uint8_t,8> out{};
   assert(fs.Read("/assets/race.bin",2,out)==4);
   assert(out[0]=='c'&&out[3]=='f'&&out[4]==0);
   assert(fs.Read("/assets/race.bin",6,out)==0);
 }catch(const std::runtime_error&){return std::string(argv[2])=="bad"?0:2;}
 return 0;
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'test.cpp').write_text(source)
            inc=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
            subprocess.run(['c++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(inc),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
            raw=romfs();(p/'good').write_bytes(raw)
            subprocess.run([str(p/'test'),str(p/'good'),'good'],check=True)
            # Invalid header, cyclic dir, invalid parent, malformed name,
            # out-of-file extent, metadata overlap, truncation.
            variants=[]
            for offset,fmt,value in [(0,'Q',0),(84+8,'I',0),(84+24,'I',123),
                (84+24+20,'I',0xffffffff),(144+8,'Q',0xffffffffffffffff),
                (72,'Q',80),(40,'Q',84)]:
                bad=bytearray(raw);struct.pack_into('<'+fmt,bad,offset,value);variants.append(bytes(bad))
            variants.append(raw[:-1])
            for i,bad in enumerate(variants):
                with self.subTest(case=i):
                    (p/'bad').write_bytes(bad)
                    subprocess.run([str(p/'test'),str(p/'bad'),'bad'],check=True)
if __name__=='__main__':unittest.main()
