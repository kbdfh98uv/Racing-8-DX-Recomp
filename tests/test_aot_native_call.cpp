// SPDX-License-Identifier: GPL-3.0-or-later
#include "kart_native_library.h"
#include "aot_dispatch.h"
#include "guest_context_abi.h"
#include <array>
#include <cassert>
#include <cstdio>
#include <thread>
#include <atomic>
using D=KartRuntime::AotDispatch;
using C=KartRuntime::GuestContextView;
using KartStaticRecomp::NativeLibrary;
namespace {
D dispatch;
D::Block Cross(uint64_t pc) {
    const auto found=dispatch.Resolve(pc);
    return found.cross_module ? found.block : nullptr;
}
struct Image {
    NativeLibrary owner;
    D::Module module{};
    void (*set_cross)(D::Lookup,uint64_t,uint64_t){};
    Image(const char* path,unsigned slot,uint64_t base):owner(path) {
        assert(owner);
        auto abi=owner.Symbol<unsigned(*)()>("recomp_image_abi");
        auto entry=owner.Symbol<uint64_t(*)()>("recomp_image_entry");
        auto set=owner.Symbol<void(*)(uint64_t)>("recomp_image_set_base");
        auto index=owner.Symbol<unsigned(*)(uint64_t*,uint64_t*,const D::Block**)>("recomp_image_index");
        module={slot,base,0x100,owner.Symbol<D::Lookup>("recomp_image_lookup"),
                owner.Symbol<D::Block>("recomp_image_run_slice")};
        set_cross=owner.Symbol<decltype(set_cross)>("recomp_image_extern_v1");
        assert(abi && abi()==6 && entry && entry()==0 && set && index && module.lookup && module.slice && set_cross);
        set(base);
        assert(index(&module.index_lo,&module.index_hi,&module.index)==1);
        module.cross_module=slot==12;
    }
};
}
int main(int argc,char** argv) {
    assert(argc==3);
    Image main(argv[1],1,0x1000),sdk(argv[2],12,0x3000);
    assert(dispatch.Resolve(0x1000).status==D::Status::NotReady);
    assert(dispatch.Configure((1u<<1)|(1u<<12),std::array{main.module,sdk.module})==D::Setup::Ready);
    main.set_cross(Cross,main.module.index_lo,main.module.index_hi);
    const auto a=dispatch.Resolve(0x1000),b=dispatch.Resolve(0x3000);
    assert(a.block && a.slice && !a.cross_module && b.block && b.cross_module);
    assert(Cross(0)==nullptr && Cross(0x3001)==nullptr && Cross(0x3004)==nullptr && Cross(0x4000)==nullptr);
    assert(Cross(0x1000)==nullptr);
    C ctx{};ctx.x[1]=0x3000;ctx.x[30]=0x5000;
    a.slice(&ctx);
    assert(ctx.x[0]==11 && ctx.pc==0x5000);
    std::array<std::thread,4> workers;
    std::atomic<unsigned> failures{0};
    for(auto& t:workers)t=std::thread([&]{
        C local{};local.x[1]=0x3000;local.x[30]=0x5000;
        for(unsigned i=0;i<10000;++i) {
            dispatch.Resolve(0x1000).slice(&local);
            if(local.pc!=0x5000)++failures;
        }
        if(local.x[0]!=110000)++failures;
    });
    for(auto& t:workers)t.join();
    assert(failures==0);
    std::puts("PASS two native shared libraries, ABI6 base/index setup, cross-module call, rejected targets, 40000 concurrent slices");
    // The owners stay alive until all guest threads join. Do not resolve after destruction.
}
