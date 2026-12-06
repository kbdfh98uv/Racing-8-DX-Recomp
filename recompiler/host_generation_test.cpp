// SPDX-License-Identifier: GPL-3.0-or-later
#include "host_generation.h"
#include <cassert>
#include <stdexcept>
using KartRecompiler::HostGeneration;
using M=HostGeneration::Module;
using C=HostGeneration::Change;
constexpr auto Always=HostGeneration::VerifyAlways;
int main(){
    uint32_t a=9,b=10;
    uint64_t main_base=0x10000,sdk_base=0x20000;
    const M main{{"main",main_base,0x4000,0,0x2000,4},4,0x1004,&a,&main_base};
    const M sdk{{"sdk",sdk_base,0x4000,0,0x2000,0},0,0x1000,&b,&sdk_base};
    constexpr unsigned mask=(1u<<1)|(1u<<12);
    HostGeneration g;
    auto bad=sdk;bad.word=&a;
    assert(!g.Register(std::array{main,bad},mask)&&a==9&&b==10);
    bad=sdk;bad.end=0x2004;
    assert(!g.Register(std::array{main,bad},mask)&&a==9&&b==10);
    assert(!g.Register(std::array{main},mask)&&a==9);
    bad=sdk;bad.layout.base=main_base;bad.base=&main_base;
    assert(!g.Register(std::array{main,bad},mask)&&a==9&&b==10);
    assert(g.Register(std::array{main,sdk},mask)&&a==Always&&b==Always);
    assert(!g.Register(std::array{main,sdk},mask));
    unsigned proofs=0;
    assert(g.Activate([&](uint64_t begin,uint64_t size){
        ++proofs;
        assert((begin==main_base&&size==0x2000)||(begin==sdk_base&&size==0x1000));
        return true;
    }));
    assert(proofs==2&&a==1&&b==1);
    assert(!g.Activate([](auto,auto){return true;}));
    // Half-open page-rounded ranges, even when translated words occupy a subset.
    g.Notify(C::CodeWrite,main_base+0x1fff,1);assert(a==2&&b==1);
    g.Notify(C::CodeWrite,main_base+0x2000,1);assert(a==2&&b==1);
    g.Notify(C::Invalidate,sdk_base,4);assert(a==2&&b==2);
    g.Notify(C::CodeWrite,sdk_base,0);assert(b==2);
    g.InvalidateAll();assert(a==3&&b==3);
    g.Notify(C::Protection,main_base+2,1);assert(a==Always&&b==3);
    g.Notify(C::CodeWrite,main_base,4);assert(a==Always);
    sdk_base+=0x4000;g.InvalidateAll();assert(b==Always);
    g.Retire();assert(g.Count()==0&&g.GetState()==HostGeneration::State::Retired);
    assert(!g.Register(std::array{main},1u<<1));
    sdk_base=0x20000;

    HostGeneration pre;
    assert(pre.Register(std::array{main,sdk},mask));
    pre.Notify(C::Exposure,main_base,1);
    assert(pre.Activate([](auto,auto){return true;}));
    assert(a==Always&&b==1);
    pre.Notify(C::Unknown,0,0);assert(a==Always&&b==Always);
    pre.Retire();
    HostGeneration denied;
    assert(denied.Register(std::array{main,sdk},mask));
    assert(denied.Activate([](auto,auto){return false;}));
    assert(a==Always&&b==Always);
    denied.Retire();
    HostGeneration overflow;
    assert(overflow.Register(std::array{main,sdk},mask));
    assert(overflow.Activate([](auto,auto){return true;}));
    overflow.Notify(C::CodeWrite,HostGeneration::Limit-1,2);
    assert(a==Always&&b==Always);
    overflow.Retire();
    HostGeneration failed;
    assert(failed.Register(std::array{main,sdk},mask));
    try{
        (void)failed.Activate([&](uint64_t begin,uint64_t){
            if(begin==sdk_base)throw std::runtime_error("proof failed");
            return true;
        });
        assert(false);
    }catch(const std::runtime_error&){}
    assert(a==Always&&b==Always);
    failed.Retire();
}
