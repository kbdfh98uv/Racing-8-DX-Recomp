// SPDX-License-Identifier: GPL-3.0-or-later
#include "guest_context_abi.h"
#include <cassert>
#include <cstdio>
#include <iterator>
using KartRuntime::GuestContextView;
using KartRuntime::RecompHostMem;
extern "C" { extern const std::size_t fixture_offsets[]; void fixture_run(void*); }
#define O(type,field) offsetof(type,field)
int main(){
    const std::size_t expected[]={O(GuestContextView,x),O(GuestContextView,pc),O(GuestContextView,n),O(GuestContextView,z),O(GuestContextView,c),O(GuestContextView,v),O(GuestContextView,mem),O(GuestContextView,mem_size),O(GuestContextView,mem_base_vaddr),O(GuestContextView,halted),O(GuestContextView,pending_svc),O(GuestContextView,vreg),O(GuestContextView,tpidr_el0),O(GuestContextView,host_mem),O(GuestContextView,tpidrro_el0),O(GuestContextView,fpcr),O(GuestContextView,fpsr),O(GuestContextView,chain_budget),O(GuestContextView,fm_reserved),O(GuestContextView,fm_table),O(GuestContextView,fm_limit),sizeof(GuestContextView),O(RecompHostMem,user),O(RecompHostMem,load),O(RecompHostMem,store),O(RecompHostMem,excl_load),O(RecompHostMem,excl_store),O(RecompHostMem,clear_excl),O(RecompHostMem,read_cntpct),O(RecompHostMem,excl_load_pair),O(RecompHostMem,excl_store_pair),O(RecompHostMem,page_entries),O(RecompHostMem,page_entry_stride),O(RecompHostMem,page_bits),O(RecompHostMem,pointer_mask),O(RecompHostMem,address_space_max),O(RecompHostMem,guard_generation),sizeof(RecompHostMem)};
    for(std::size_t i=0;i<std::size(expected);++i) assert(expected[i]==fixture_offsets[i]);
    std::uint64_t words[]={0x1234,0};
    RecompHostMem bridge{}; bridge.user=words;
    bridge.load=[](void* p,std::uint64_t va,std::uint32_t size){assert(va==0x1000 && size==8);return static_cast<std::uint64_t*>(p)[0];};
    bridge.store=[](void* p,std::uint64_t va,std::uint32_t size,std::uint64_t val){assert(va==0x1008 && size==8);static_cast<std::uint64_t*>(p)[1]=val;};
    GuestContextView c{};c.host_mem=&bridge;c.x[1]=0x1000;c.pc=0x2000;c.chain_budget=16;c.tpidr_el0=0x7000;c.tpidrro_el0=0x8000;c.fm_limit=0x1000;
    fixture_run(&c);
    assert(c.x[0]==0x1234 && words[1]==0x1235 && c.pc==0x2004 && c.chain_budget==15);
    assert(c.n==1 && c.z==0 && c.c==1 && c.v==0 && c.vreg[31][1]==0x1122334455667788ULL);
    assert(c.fpcr==0x400000 && c.fpsr==0x10 && c.pending_svc==0x12);
    assert(c.tpidr_el0==0x7000 && c.tpidrro_el0==0x8000 && c.fm_limit==0x1000);
    std::printf("PASS %zu layout checks and C-to-C++ state/callback round trip\n",std::size(expected));
}
