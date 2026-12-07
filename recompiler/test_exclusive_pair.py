# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from aarch64 import decode
from emit_c import generate
from test_emit_c import image

class ExclusivePairTests(unittest.TestCase):
    def test_pair_encoding_and_callback_contract(self):
        words=[0x887f0440,0xc87f8440,0x88230440,0xc82387e0,0xd65f03c0]
        expected=['LDXP','LDAXP','STXP','STLXP','RET']
        self.assertEqual([decode(w,i*4).op for i,w in enumerate(words)],expected)
        self.assertEqual(decode(words[0],0).operands,dict(rt=0,rt2=1,rn=2,bytes=4))
        self.assertEqual(decode(words[3],0).operands,dict(rt=0,rt2=1,rn=31,rs=3,bytes=8))
        for w in (0x887f0040,0x88200440,0x88210440,0x88220440):
            self.assertEqual(decode(w,0).op,'UNSUPPORTED',hex(w))
        code,_=generate(image(words))
        host=r'''
#include "guest_context_abi.h"
#include <cassert>
#include <cstdint>
using KartRuntime::GuestContextView;
using KartRuntime::RecompHostMem;
extern "C" {
unsigned kart_aot_experimental_pair_v1(uint32_t,uint32_t,uint32_t);
void recomp_image_set_base(uint64_t);
void recomp_image_run_slice(void*);
}
struct Monitor {
    GuestContextView* c;
    uint64_t a=0xfedcba9876543210,b=0x123456789abcdef0;
    uint64_t address=0;
    unsigned size=0,loads=0,stores=0;
    bool valid=false,fault=false;
    unsigned bad_status=0;
};
static void load(void* u,uint64_t va,uint32_t size,uint64_t* lo,uint64_t* hi){
    auto& m=*static_cast<Monitor*>(u);++m.loads;
    if(m.fault){m.c->halted=2;return;}
    m.address=va;m.size=size;m.valid=true;*lo=m.a;*hi=m.b;
}
static uint32_t store(void* u,uint64_t va,uint32_t size,uint64_t lo,uint64_t hi){
    auto& m=*static_cast<Monitor*>(u);++m.stores;
    if(m.fault){m.c->halted=2;return 1;}
    if(m.bad_status)return m.bad_status;
    bool ok=m.valid&&m.address==va&&m.size==size;
    m.valid=false;
    if(!ok)return 1;
    m.a=lo;m.b=hi;return 0;
}
int main(){
    GuestContextView c{};c.pending_svc=UINT64_MAX;c.x[2]=0x2000;c.x[31]=0x2000;
    c.x[0]=11;c.x[1]=22;c.x[3]=33;c.n=1;c.v=1;
    Monitor m{&c};RecompHostMem host{};host.user=&m;host.excl_load_pair=load;host.excl_store_pair=store;
    c.host_mem=&host;recomp_image_set_base(0x10000);
    auto step=[&](unsigned off){c.halted=0;c.pc=0x10000+off;c.chain_budget=1;recomp_image_run_slice(&c);};
    assert(!kart_aot_experimental_pair_v1(48,64,72));
    step(0);assert(c.halted==2&&c.x[0]==11&&c.x[1]==22&&m.loads==0);
    assert(kart_aot_experimental_pair_v1(offsetof(RecompHostMem,excl_load_pair),
        offsetof(RecompHostMem,excl_store_pair),offsetof(RecompHostMem,page_entries)));
    step(0);assert(!c.halted&&c.x[0]==0x76543210&&c.x[1]==0x9abcdef0&&m.loads==1&&m.size==4);
    c.x[0]=UINT64_C(0xaaaaaaaa00000001);c.x[1]=UINT64_C(0xbbbbbbbb00000002);
    step(8);assert(!c.halted&&c.x[3]==0&&m.a==1&&m.b==2&&m.stores==1);
    step(8);assert(!c.halted&&c.x[3]==1&&m.stores==2);
    m.a=0xfedcba9876543210;m.b=0x123456789abcdef0;
    step(4);assert(!c.halted&&c.x[0]==m.a&&c.x[1]==m.b&&m.size==8);
    c.x[0]=7;c.x[1]=8;step(12);assert(!c.halted&&c.x[3]==0&&m.a==7&&m.b==8);
    c.x[2]=0x2008;step(4);assert(c.halted==2&&m.loads==2);
    c.x[2]=0x2000;m.fault=true;step(4);assert(c.halted==2&&c.x[0]==7&&c.x[1]==8);
    c.x[3]=99;step(12);assert(c.halted==2&&c.x[3]==99);
    m.fault=false;m.bad_status=2;step(12);assert(c.halted==2&&c.x[3]==99);
    host.excl_load_pair=nullptr;step(4);assert(c.halted==2&&m.loads==3);
    c.host_mem=nullptr;step(4);assert(c.halted==2);
    assert(c.n==1&&c.v==1);
}
'''
        root=Path(__file__).resolve().parents[1]
        for cc,cxx in (('gcc','g++'),('clang','clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.cpp').write_text(host)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-c',
                    str(p/'image.c'),'-o',str(p/'image.o')],check=True)
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror',
                    '-I'+str(root/'runtime/kart_runtime'),str(p/'host.cpp'),str(p/'image.o'),
                    '-o',str(p/'fixture')],check=True)
                subprocess.run([str(p/'fixture')],check=True)
if __name__=='__main__':unittest.main()
