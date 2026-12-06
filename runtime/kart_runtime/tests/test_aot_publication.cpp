// SPDX-License-Identifier: GPL-3.0-or-later
#include "../aot_dispatch.h"
#include <array>
#include <cassert>
#include <thread>
#include <atomic>
#include <cstdio>
using D=KartRuntime::AotDispatch;
namespace {
std::atomic<unsigned> calls{0};
void Block(void* p){++*static_cast<unsigned*>(p);}
void Slice(void* p){*static_cast<unsigned*>(p)+=10;}
D::Block Lookup(uint64_t pc){++calls;return pc==0x1004?Block:nullptr;}
}
int main(){
    unsigned checks=0;
    const auto check=[&](bool v){assert(v);++checks;};
    check(D::SlotForName("rtld")==0);
    check(D::SlotForName("main")==1);
    check(D::SlotForName("subsdk0")==2);
    check(D::SlotForName("subsdk9")==11);
    check(D::SlotForName("sdk")==12);
    check(D::SlotForName("image")==D::MaxModules);
    check(D::SlotForName("subsdk10")==D::MaxModules);
    const D::Block index[]={Block,nullptr};
    D::Module module{1,0x1000,0x100,Lookup,Slice,index,0x1000,0x1004,true};
    D d;
    auto bad=module;bad.index_hi=0x1100;
    check(d.Configure(2,std::array{bad})==D::Setup::InvalidIndex);
    bad=module;bad.index_lo=0xffc;
    check(d.Configure(2,std::array{bad})==D::Setup::InvalidIndex);
    bad=module;bad.index_lo=0x1001;
    check(d.Configure(2,std::array{bad})==D::Setup::InvalidIndex);
    bad=module;bad.index=nullptr;
    check(d.Configure(2,std::array{bad})==D::Setup::InvalidIndex);
    check(d.Resolve(0x1000).status==D::Status::NotReady);
    std::atomic<bool> begun{false};
    std::atomic<unsigned> bad_reads{0};
    std::thread reader([&]{
        begun.store(true,std::memory_order_release);
        for(;;){
            const auto found=d.Resolve(0x1000);
            if(found.status==D::Status::NotReady)continue;
            if(found.status!=D::Status::Found||found.block!=Block||found.slice!=Slice||!found.cross_module)++bad_reads;
            break;
        }
    });
    while(!begun.load(std::memory_order_acquire))std::this_thread::yield();
    check(d.Configure(2,std::array{module})==D::Setup::Ready);
    reader.join();check(bad_reads==0);
    unsigned state=0;
    const auto found=d.Resolve(0x1000);
    check(found.cross_module&&found.block==Block&&found.slice==Slice);
    found.block(&state);found.slice(&state);check(state==11);
    check(calls==0);
    const auto gap=d.Resolve(0x1004);
    check(gap.block==Block&&!gap.cross_module);
    check(calls==1);
    check(d.Resolve(0x1000,false).status==D::Status::MissingBlock);
    check(calls==2);
    check(d.Resolve(0x1100).status==D::Status::OutsideCode);
    check(d.Resolve(0x1001).status==D::Status::Misaligned);
    check(d.Resolve(0).status==D::Status::NullTarget);
    check(calls==2);
    check(d.Configure(2,std::array{module})==D::Setup::AlreadyReady);
    std::printf("PASS %u AOT publication, index and identity cases\n",checks);
}
