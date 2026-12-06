# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import struct
import tempfile
import unittest
from build_bundle import build
from run_bundle import Bundle,compile_runner
from test_process import fixture
from test_romfs import romfs

# Assembled with clang --target=aarch64-none-elf.
# ConnectToNamedPort; six CMIF requests via TLS (copied from guest stack);
# consume the moved session handles, save IStorage size, read payload, ExitProcess.
WORDS=(0x14000002,0x1000,0xd40003e1,0xaa0103f5,0xd53bd074,0x94000018,
       0xaa1503e0,0xd4000421,0x94000015,0xaa1503e0,0xd4000421,0xb9400e96,
       0x94000011,0xaa1603e0,0xd4000421,0x9400000e,0xaa1603e0,0xd4000421,
       0xb9400e97,0x9400000a,0xaa1703e0,0xd4000421,0xf9401284,0xf9000324,
       0x94000005,0xaa1703e0,0xd4000421,0xd40000e1,0xd65f03c0,0xaa1403e4,
       0xd2800405,0xf8408666,0xf8008486,0xf10004a5,0x54ffffa1,0xd65f03c0)

def packet(cmd,args=b'',pid=False,output=None):
    assert len(args)%4==0
    p=[0]*64;p[0]=4|(0x01000000 if output else 0)
    p[1]=(8+len(args)//4)|(0x80000000 if pid else 0)
    cursor=2
    if pid:p[cursor]=1;cursor+=3
    if output:
        addr,n=output
        p[cursor:cursor+3]=[n&0xffffffff,addr&0xffffffff,1|((n>>32)&15)<<24|((addr>>32)&15)<<28|((addr>>36)&7)<<2]
        cursor+=3
    cursor=(cursor+3)&~3
    p[cursor:cursor+4]=[0x49434653,0,cmd,0]
    raw=bytearray(struct.pack('<64I',*p));raw[(cursor+4)*4:(cursor+4)*4+len(args)]=args
    return bytes(raw)

class StorageIpcTests(unittest.TestCase):
    def test_guest_romfs_storage(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture(WORDS))
            image=romfs();(root/'romfs.bin').write_bytes(image)
            build(exefs,root/'bundle');compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so',romfs=root/'romfs.bin')
            start=b.stack_top-4096
            name=start+0x700;size_out=start+0x710;data_out=start+0x720
            def execute(offset,length,cmd=0,capacity=6):
                def write(addr,data):b.memory[addr-b.base:addr-b.base+len(data)]=data
                write(name,b'sm:\0')
                write(size_out,bytes(8));write(data_out,b'????????')
                packets=[packet(0,bytes(8),True),packet(1,b'fsp-srv\0'),
                         packet(1,bytes(8),True),packet(200),packet(4),
                         packet(cmd,struct.pack('<QQ',offset,length),output=(data_out,capacity))]
                write(start,b''.join(packets))
                c=b.context(budget=2000);c.x[1]=name;c.x[19]=start;c.x[25]=size_out
                result=b.process(c,quantum=64)
                return result,c,struct.unpack_from('<Q',b.memory,size_out-b.base)[0],bytes(b.memory[data_out-b.base:data_out-b.base+8])
            status,c,size,data=execute(0x200,6)
            self.assertEqual((status,size,data),(1,len(image),b'abcdef??'))
            self.assertEqual(c.halted,0);self.assertGreater(c.chain_budget,0)
            for offset,length,cmd,capacity,status in [(0x204,6,0,6,7),(0x200,6,0,5,7),(0x200,6,1,6,2)]:
                with self.subTest(cmd=cmd,offset=offset,capacity=capacity):
                    result,c,size,data=execute(offset,length,cmd,capacity)
                    self.assertEqual((result,c.pending_svc,data),(status,0x21,b'????????'))
if __name__=='__main__':unittest.main()
