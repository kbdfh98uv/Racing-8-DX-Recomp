# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import tempfile
import unittest
from pathlib import Path
from test_romfs import romfs

class DomainTest(unittest.TestCase):
    def test_domain_storage(self):
        source=r"""
#include "native_storage_ipc.h"
#include <cassert>
using I=KartRuntime::NativeStorageIpc;
using C=KartRuntime::GuestContextView;
int main(int argc,char** argv){
 assert(argc==2);
 KartRuntime::NativeRomFs rom(argv[1]); I ipc(rom);
 alignas(16) std::array<uint8_t,4096> mem{}; C ctx{};ctx.tpidrro_el0=0x100;
 auto access=[&](uint64_t a,uint64_t n,unsigned)->uint8_t*{
   return a<=mem.size()&&n<=mem.size()-a?mem.data()+a:nullptr;
 };
 using P=std::array<uint32_t,64>; P p{};
 auto call=[&](uint32_t h,I::Result result=I::Result::Resume){
   std::memcpy(mem.data()+0x100,p.data(),256);ctx.x[0]=h;
   assert(ipc.Send(ctx,access)==result);
   std::memcpy(p.data(),mem.data()+0x100,256);
 };
 auto normal=[&](uint32_t command,bool pid=false){
   p={};p[0]=4;p[1]=8+(pid?0x80000002u:0u);
   unsigned i=4;if(pid){p[2]=1;i=8;}
   p[i]=0x49434653;p[i+2]=command;
 };
 std::memcpy(mem.data()+0x20,"sm:",4);ctx.x[1]=0x20;
 assert(ipc.Connect(ctx,access)==I::Result::Resume);auto sm=uint32_t(ctx.x[1]);
 normal(0,true);call(sm);normal(1);p[1]=10;std::memcpy(p.data()+8,"fsp-srv",8);call(sm);
 auto fsp=p[3];assert(fsp!=0);
 normal(1,true);call(fsp);
 normal(0);p[0]=5;call(fsp);auto root=p[8];assert(root==1&&p[4]==0x4f434653);
 auto domain=[&](uint32_t object,uint32_t cmd,bool buffer=false){
   p={};p[0]=4|(buffer?0x1000000:0);p[1]=12+(buffer?4:0);
   unsigned i=4;
   if(buffer){p[2]=6;p[3]=0x500;p[4]=1;i=8;}
   p[i]=1|((buffer?32u:16u)<<16);p[i+1]=object;
   p[i+4]=0x49434653;p[i+6]=cmd;
   if(buffer){p[i+8]=0x200;p[i+10]=6;}
 };
 domain(root,200);call(fsp);assert(p[4]==1&&p[8]==0x4f434653);auto storage=p[12];assert(storage==2);
 domain(storage,4);call(fsp);assert(p[4]==0&&p[12]==rom.RawSize());
 domain(storage,0,true);call(fsp);assert(!std::memcmp(mem.data()+0x500,"abcdef",6));
 p={};p[0]=4;p[1]=8;p[4]=2;p[5]=storage;call(fsp);
 domain(storage,4);call(fsp,I::Result::Rejected);
 domain(root,200);call(fsp);assert(p[12]==3); // no stale ID reuse
 domain(3,4);p[4]|=1u<<8;call(fsp,I::Result::Unsupported);
 domain(3,4);p[4]=1|(0xffffu<<16);call(fsp,I::Result::Rejected);
 assert(ipc.Close(fsp));domain(root,200);call(fsp,I::Result::Rejected);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'romfs').write_bytes(romfs());(p/'test.cpp').write_text(source)
            inc=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
            subprocess.run(['c++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(inc),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
            subprocess.run([str(p/'test'),str(p/'romfs')],check=True)
if __name__=='__main__':unittest.main()
