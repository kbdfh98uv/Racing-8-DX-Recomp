// SPDX-License-Identifier: GPL-3.0-or-later
#include "guard_mapping_proof.h"
#include <array>
#include <cassert>
#include <vector>
using namespace KartRecompiler;
using S=GuardMappingProof::Status;
int main(){
    constexpr uint64_t table=1,base=0x10000;
    std::array<GuardMapping,3> maps{{
        {table,base,0x50000,0x1000,false,false,false},
        {table,base+0x1000,0x70000,0x1000,false,false,false},
        {2,0x8000,0x90000,0x1000,true,false,false}
    }};
    auto check=[&](uint64_t start=0x10000,uint64_t size=0x2000){
        return GuardMappingProof(maps,true).Check(table,start,size);
    };
    assert(check()==S::Stable);
    assert(check(base,0x3000)==S::Hole);
    assert(check(base+1,0x1000)==S::InvalidRange);
    assert(GuardMappingProof(maps,false).Check(table,base,0x2000)==S::Untracked);
    assert(GuardMappingProof(maps,true).Check(9,base,0x2000)==S::Hole);
    maps[1].writable=true;assert(check()==S::UnsafeMapping);maps[1].writable=false;
    maps[1].exposed=true;assert(check()==S::UnsafeMapping);maps[1].exposed=false;
    maps[1].device=true;assert(check()==S::UnsafeMapping);maps[1].device=false;
    maps[2].pa=0x70000;assert(check()==S::Alias);
    assert(check(base,0x1000)==S::Stable);
    maps[2].pa=0x90000;
    maps[1].va+=0x1000;assert(check()==S::Hole);maps[1].va-=0x1000;
    maps[1].va=base;assert(check()==S::InvalidSnapshot);maps[1].va=base+0x1000;
    maps[2].pa=UINT64_MAX-0xfff;assert(check()==S::InvalidSnapshot);maps[2].pa=0x90000;
    // Integration with the controller: the proof is necessary but the host
    // must separately install watches before returning true from activation.
    uint64_t module_base=base;uint32_t generation=0;
    HostGeneration g;
    HostGeneration::Module m{{"main",base,0x2000,0,0x2000,0},0,0x2000,&generation,&module_base};
    assert(g.Register(std::span(&m,1),1u<<1));
    GuardMappingProof proof(maps,true);
    bool watched=false;
    assert(g.Activate([&](uint64_t a,uint64_t n){
        if(proof.Check(table,a,n)!=S::Stable)return false;
        watched=true;return true; // synthetic watch fixture, not real hook wiring
    }));
    assert(watched&&generation==1);g.Retire();
    // Bound quadratic alias work on heavily fragmented mappings.
    std::vector<GuardMapping> fragmented;
    for(uint64_t i=0;i<1100;++i)fragmented.push_back({1,0x1000+i*0x1000,0x1000000+i*0x1000,0x1000,false,false,false});
    assert(GuardMappingProof(fragmented,true).Check(1,0x1000,1100*0x1000)==S::WorkLimit);
}
