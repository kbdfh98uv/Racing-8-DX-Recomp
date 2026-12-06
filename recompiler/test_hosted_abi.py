# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image

class HostedAbiTests(unittest.TestCase):
    def test_generated_module_with_real_cpp_host_layout(self):
        # ldr x0,[x1]; add x0,x0,#1; str x0,[x1,#8]; ret.
        words=[0xf9400020,0x91000400,0xf9000420,0xd65f03c0]
        code,_=generate(image(words))
        host=r'''
#include "guest_context_abi.h"
#include <cassert>
#include <iterator>
using KartRuntime::GuestContextView;
using KartRuntime::RecompHostMem;
extern "C" {
    size_t kart_aot_experimental_layout_v1(const size_t**);
    unsigned kart_aot_experimental_verify_v1(const uint8_t*,uint64_t,uint64_t);
    unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
    void recomp_image_set_base(uint64_t);
    void recomp_image_run_slice(void*);
}
#define O(t,f) offsetof(t,f)
int main(){
    const size_t expected[]={
        O(GuestContextView,x),O(GuestContextView,pc),O(GuestContextView,n),
        O(GuestContextView,z),O(GuestContextView,c),O(GuestContextView,v),
        O(GuestContextView,mem),O(GuestContextView,mem_size),O(GuestContextView,mem_base_vaddr),
        O(GuestContextView,halted),O(GuestContextView,pending_svc),O(GuestContextView,vreg),
        O(GuestContextView,tpidr_el0),O(GuestContextView,host_mem),O(GuestContextView,tpidrro_el0),
        O(GuestContextView,fpcr),O(GuestContextView,fpsr),O(GuestContextView,chain_budget),
        O(GuestContextView,fm_reserved),O(GuestContextView,fm_table),O(GuestContextView,fm_limit),
        sizeof(GuestContextView),O(RecompHostMem,user),O(RecompHostMem,load),
        O(RecompHostMem,store),O(RecompHostMem,excl_load),O(RecompHostMem,excl_store),
        O(RecompHostMem,clear_excl),O(RecompHostMem,read_cntpct)};
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880)==1);
    assert(!recomp_image_fastmem_v1(13,5,UINT64_MAX-3,872,880));
    const size_t* actual=nullptr;
    assert(kart_aot_experimental_layout_v1(&actual)==std::size(expected));
    for(size_t i=0;i<std::size(expected);++i)assert(actual[i]==expected[i]);
    uint32_t text[]={0xf9400020,0x91000400,0xf9000420,0xd65f03c0};
    const auto* bytes=reinterpret_cast<const uint8_t*>(text);
    assert(kart_aot_experimental_verify_v1(bytes,0,sizeof(text)));
    assert(!kart_aot_experimental_verify_v1(bytes,0,sizeof(text)-1));
    assert(!kart_aot_experimental_verify_v1(bytes,4,sizeof(text)));
    text[1]^=1;assert(!kart_aot_experimental_verify_v1(bytes,0,sizeof(text)));text[1]^=1;
    uint64_t memory[]={41,0};
    RecompHostMem bridge{};bridge.user=memory;
    bridge.load=[](void* p,uint64_t va,uint32_t n){assert(va==0x1000&&n==8);return static_cast<uint64_t*>(p)[0];};
    bridge.store=[](void* p,uint64_t va,uint32_t n,uint64_t v){assert(va==0x1008&&n==8);static_cast<uint64_t*>(p)[1]=v;};
    GuestContextView c{};c.pc=0x10000;c.x[1]=0x1000;c.x[30]=0x20000;
    c.pending_svc=UINT64_MAX;c.chain_budget=4;c.host_mem=&bridge;c.n=1;c.v=1;
    recomp_image_set_base(0x10000);recomp_image_run_slice(&c);
    assert(c.x[0]==42&&memory[1]==42&&c.pc==0x20000&&c.chain_budget==0);
    assert(c.n==1&&c.v==1&&!c.halted);
}
'''
        runtime=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
        for cc,cxx in (('gcc','g++'),('clang','clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.cpp').write_text(host)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-c',str(p/'image.c'),'-o',str(p/'image.o')],check=True)
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(runtime),
                                str(p/'host.cpp'),str(p/'image.o'),'-o',str(p/'host')],check=True)
                subprocess.run([str(p/'host')],check=True)

if __name__=='__main__':unittest.main()
