// SPDX-License-Identifier: GPL-3.0-or-later
// Experimental native-only standalone runner. No Suyu, guest decoder or interpreter.
#include "aot_dispatch.h"
#include "guest_context_abi.h"
#include <algorithm>
#include <cstring>
#include <limits>
#include <span>
using KartRuntime::AotDispatch;
using KartRuntime::GuestContextView;
using KartRuntime::RecompHostMem;
#if defined(_WIN32)
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif
struct NativeModule {
    unsigned slot;
    uint64_t begin,size;
    AotDispatch::Lookup lookup;
    AotDispatch::Block slice;
};
struct Region {uint64_t begin,size;unsigned permissions;};
struct Memory {
    GuestContextView* ctx;
    uint8_t* bytes;
    uint64_t base,size;
    std::span<const Region> regions;
    bool allowed(uint64_t addr,uint32_t len,unsigned permission) {
        if((len!=1&&len!=2&&len!=4&&len!=8)||addr<base||len>size||addr-base>size-len)return false;
        for(const auto& r:regions)
            if(addr>=r.begin&&len<=r.size&&addr-r.begin<=r.size-len&&(r.permissions&permission))return true;
        return false;
    }
};
static uint64_t Load(void* user,uint64_t addr,uint32_t len){
    auto& m=*static_cast<Memory*>(user);uint64_t value=0;
    if(!m.allowed(addr,len,1)){m.ctx->halted=2;return 0;}
    std::memcpy(&value,m.bytes+(addr-m.base),len);return value;
}
static void Store(void* user,uint64_t addr,uint32_t len,uint64_t value){
    auto& m=*static_cast<Memory*>(user);
    if(!m.allowed(addr,len,2)){m.ctx->halted=2;return;}
    std::memcpy(m.bytes+(addr-m.base),&value,len);
}
// 0 budget consumed, 1 explicit return, 2 SVC, 3 guest fault,
// 4 missing native target, 5 invalid setup, 6 no progress.
API int kart_experimental_run(const NativeModule* modules,size_t count,
    unsigned expected,const Region* regions,size_t region_count,
    GuestContextView* ctx,uint8_t* bytes,uint64_t base,uint64_t size,
    uint64_t return_pc) {
    if(!modules||!regions||!ctx||!bytes||!count||count>AotDispatch::MaxModules||
       !region_count||!size||size>UINT64_MAX-base||expected>AotDispatch::AllModules||
       ctx->host_mem||ctx->chain_budget<0||!return_pc||(return_pc&3))return 5;
    uint64_t previous=base;
    for(size_t i=0;i<region_count;++i){
        const auto& r=regions[i];
        if(!r.size||r.begin<previous||r.begin<base||r.size>size||
           r.begin-base>size-r.size||r.permissions>3)return 5;
        previous=r.begin+r.size;
    }
    std::array<AotDispatch::Module,AotDispatch::MaxModules> entries{};
    for(size_t i=0;i<count;++i){
        const auto& m=modules[i];
        if(m.begin<base||m.size>size||m.begin-base>size-m.size||
           (return_pc>=m.begin&&return_pc-m.begin<m.size))return 5;
        entries[i]={m.slot,m.begin,m.size,m.lookup,m.slice};
    }
    AotDispatch dispatch;
    if(dispatch.Configure(static_cast<AotDispatch::ModuleMask>(expected),
                          std::span(entries.data(),count))!=AotDispatch::Setup::Ready)return 5;
    Memory memory{ctx,bytes,base,size,std::span(regions,region_count)};
    RecompHostMem host{};host.user=&memory;host.load=Load;host.store=Store;
    ctx->host_mem=&host;
    int result=0;
    for(;;){
        if(ctx->halted){result=3;break;}
        if(ctx->pending_svc!=UINT64_MAX){result=2;break;}
        if(ctx->pc==return_pc){result=1;break;}
        if(!ctx->chain_budget)break;
        const auto target=dispatch.Resolve(ctx->pc);
        if(target.status!=AotDispatch::Status::Found){result=4;break;}
        const int old=ctx->chain_budget;
        target.slice(ctx);
        if(ctx->chain_budget>=old||ctx->chain_budget<0){result=6;break;}
    }
    ctx->host_mem=nullptr;
    return result;
}
