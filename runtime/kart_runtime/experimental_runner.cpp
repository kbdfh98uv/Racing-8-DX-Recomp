// SPDX-License-Identifier: GPL-3.0-or-later
// Experimental native-only standalone runner. No Suyu, guest decoder or interpreter.
#include "aot_dispatch.h"
#include "guest_context_abi.h"
#include "experimental_scheduler.h"
#include "native_storage_ipc.h"
#include <memory>
#include <chrono>
#include <thread>
#include <algorithm>
#include <atomic>
#include <cstring>
#include <limits>
#include <span>
#include <vector>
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
    uint64_t reservation=0;
    uint32_t reservation_size=0;
    uint64_t heap_base=0,heap_size=0;
    static constexpr uint64_t Page=4096;
    std::vector<uint8_t> permissions;
    std::chrono::steady_clock::time_point started=std::chrono::steady_clock::now();
    uint64_t elapsed_ns() const {
        return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now()-started).count());
    }
    uint64_t guest_ticks() const {
        // 19.2 MHz = 12/625 ticks per ns. Divide first to avoid overflow.
        const uint64_t ns=elapsed_ns();
        return (ns/625)*12+((ns%625)*12)/625;
    }
    void InitPages(){
        // Index guest offsets, not host pointers; never grant a partially
        // mapped page. Keep the exact range fallback for boundary pages.
        if(base%Page||size/Page>262144)return;
        permissions.assign(static_cast<size_t>(size/Page),0);
        for(const auto& r:regions){
            const uint64_t offset=r.begin-base;
            const uint64_t first=offset/Page+(offset%Page!=0),end=(offset+r.size)/Page;
            for(uint64_t i=first;i<end;++i)permissions[i]=static_cast<uint8_t>(r.permissions);
        }
    }
    void SetHeap(uint64_t requested){
        if(!permissions.empty()){
            const uint64_t begin=(heap_base-base)/Page;
            const uint64_t old=heap_size/Page,next=requested/Page;
            for(uint64_t i=std::min(old,next);i<std::max(old,next);++i)
                permissions[begin+i]=i<next?3:0;
        }
        heap_size=requested;
    }
    bool contains(uint64_t addr,uint64_t len,unsigned permission) const {
        if(!len||addr<base||len>size||addr-base>size-len)return false;
        if(heap_size&&addr>=heap_base&&len<=heap_size&&addr-heap_base<=heap_size-len)return true;
        for(const auto& r:regions)
            if(addr>=r.begin&&len<=r.size&&addr-r.begin<=r.size-len&&(r.permissions&permission))return true;
        return false;
    }
    bool allowed(uint64_t addr,uint32_t len,unsigned permission) const {
        if(len!=1&&len!=2&&len!=4&&len!=8)return false;
        if(addr<base||len>size||addr-base>size-len)return false;
        const uint64_t offset=addr-base,index=offset/Page;
        if(index<permissions.size()&&(offset&(Page-1))<=Page-len&&
           (permissions[index]&permission)==permission)return true;
        return contains(addr,len,permission);
    }
};
API uint64_t kart_experimental_cntpct_v1(void* user){
    return static_cast<Memory*>(user)->guest_ticks();
}
// All guest memory operations complete synchronously in ordinary coherent
// host RAM, with immutable text and no asynchronous devices or guest JIT.
// Cache maintenance does not flush host code or invent an MMIO operation.
API unsigned kart_experimental_system_v1(void* user,unsigned op,uint64_t addr){
    if(!user||op<1||op>6)return 0;
    auto& m=*static_cast<Memory*>(user);
    if(op>=4&&!m.allowed(addr,1,1))return 0;
    if(op<4&&addr)return 0;
    std::atomic_thread_fence(std::memory_order_seq_cst);
    return 1;
}
static uint64_t Load(void* user,uint64_t addr,uint32_t len){
    auto& m=*static_cast<Memory*>(user);uint64_t value=0;
    if(!m.allowed(addr,len,1)){m.ctx->halted=2;return 0;}
    std::memcpy(&value,m.bytes+(addr-m.base),len);return value;
}
static void Store(void* user,uint64_t addr,uint32_t len,uint64_t value){
    auto& m=*static_cast<Memory*>(user);
    if(!m.allowed(addr,len,2)){m.ctx->halted=2;return;}
    m.reservation_size=0; // conservative local-monitor invalidation
    std::memcpy(m.bytes+(addr-m.base),&value,len);
}
static uint64_t ExclusiveLoad(void* user,uint64_t addr,uint32_t len){
    auto& m=*static_cast<Memory*>(user);
    m.reservation_size=0;
    if(!len||(addr&(len-1))){m.ctx->halted=2;return 0;}
    const uint64_t value=Load(user,addr,len);
    if(!m.ctx->halted){m.reservation=addr;m.reservation_size=len;}
    return value;
}
static uint32_t ExclusiveStore(void* user,uint64_t addr,uint32_t len,uint64_t value){
    auto& m=*static_cast<Memory*>(user);
    const bool matched=m.reservation_size==len&&m.reservation==addr;
    m.reservation_size=0;
    if(!len||(addr&(len-1))||!m.allowed(addr,len,2)){m.ctx->halted=2;return 1;}
    if(!matched)return 1;
    Store(user,addr,len,value);return m.ctx->halted?1:0;
}
// The cooperative runner executes exactly one guest thread at a time.
// Distinguish pair reservations from scalar reservations of equal byte size.
// Whole-pair bounds and permissions are validated before any memory change.
static constexpr uint32_t PairReservation=0x100;
static bool PairAllowed(const Memory& m,uint64_t addr,uint32_t len,unsigned permission){
    return (len==4||len==8)&&!(addr&(2*len-1))&&m.contains(addr,2*len,permission);
}
static void ExclusiveLoadPair(void* user,uint64_t addr,uint32_t len,uint64_t* lo,uint64_t* hi){
    auto& m=*static_cast<Memory*>(user);
    m.reservation_size=0;
    if(!PairAllowed(m,addr,len,1)){m.ctx->halted=2;return;}
    uint64_t a=0,b=0;
    const auto* p=m.bytes+(addr-m.base);
    std::memcpy(&a,p,len);std::memcpy(&b,p+len,len);
    *lo=a;*hi=b;
    m.reservation=addr;m.reservation_size=PairReservation|len;
}
static uint32_t ExclusiveStorePair(void* user,uint64_t addr,uint32_t len,uint64_t lo,uint64_t hi){
    auto& m=*static_cast<Memory*>(user);
    const bool matched=m.reservation_size==(PairReservation|len)&&m.reservation==addr;
    m.reservation_size=0;
    if(!PairAllowed(m,addr,len,2)){m.ctx->halted=2;return 1;}
    if(!matched)return 1;
    auto* p=m.bytes+(addr-m.base);
    std::memcpy(p,&lo,len);std::memcpy(p+len,&hi,len);
    return 0;
}
// Explicit extension capability: old runners cannot attest to pair callbacks.
API unsigned kart_experimental_pair_v1(uint32_t load,uint32_t store,uint32_t bytes){
    return load==offsetof(RecompHostMem,excl_load_pair)&&
           store==offsetof(RecompHostMem,excl_store_pair)&&bytes==offsetof(RecompHostMem,page_entries);
}
// Experimental LSE extension v1: this runner is cooperative and has only
// one executing guest thread. This is NOT a multi-threaded host atomic
// implementation; a concurrent runtime must supply an indivisible callback.
API unsigned kart_experimental_lse_v1(void* user,uint64_t addr,uint32_t len,
    uint32_t kind,uint32_t flags,uint64_t value,uint64_t compare,uint64_t* old){
    auto& m=*static_cast<Memory*>(user);
    if(!old||kind>9||flags>3||!m.allowed(addr,len,1)||!m.allowed(addr,len,2)||
       (addr&(len-1))){m.ctx->halted=2;return 0;}
    const uint64_t mask=UINT64_MAX>>(64-len*8),sign=uint64_t{1}<<(len*8-1);
    value&=mask;compare&=mask;
    uint64_t a=0;auto* p=m.bytes+(addr-m.base);
    std::memcpy(&a,p,len);
    if(flags&2)std::atomic_thread_fence(std::memory_order_release);
    uint64_t next=0;
    switch(kind){
    case 0:next=a+value;break;
    case 1:next=a&~value;break;
    case 2:next=a^value;break;
    case 3:next=a|value;break;
    case 4:next=(a^sign)>(value^sign)?a:value;break;
    case 5:next=(a^sign)<(value^sign)?a:value;break;
    case 6:next=a>value?a:value;break;
    case 7:next=a<value?a:value;break;
    case 8:case 9:next=value;break;
    }
    if(kind!=9||a==compare){
        m.reservation_size=0;
        std::memcpy(p,&next,len);
    }
    if(flags&1)std::atomic_thread_fence(std::memory_order_acquire);
    *old=a;return 1;
}
static void ClearExclusive(void* user){static_cast<Memory*>(user)->reservation_size=0;}
// 0 budget consumed, 1 explicit return, 2 SVC, 3 guest fault,
// 4 missing native target, 5 invalid setup, 6 no progress, 10 undefined instruction.
static bool Setup(AotDispatch& dispatch,const NativeModule* modules,size_t count,
    unsigned expected,const Region* regions,size_t region_count,
    uint8_t* bytes,uint64_t base,uint64_t size,uint64_t return_pc) {
    if(!modules||!regions||!bytes||!count||count>AotDispatch::MaxModules||
       !region_count||!size||size>UINT64_MAX-base||expected>AotDispatch::AllModules||
       !return_pc||(return_pc&3))return false;
    uint64_t previous=base;
    for(size_t i=0;i<region_count;++i){
        const auto& r=regions[i];
        if(!r.size||r.begin<previous||r.begin<base||r.size>size||
           r.begin-base>size-r.size||r.permissions>3)return false;
        previous=r.begin+r.size;
    }
    std::array<AotDispatch::Module,AotDispatch::MaxModules> entries{};
    for(size_t i=0;i<count;++i){
        const auto& m=modules[i];
        if(m.begin<base||m.size>size||m.begin-base>size-m.size||
           (return_pc>=m.begin&&return_pc-m.begin<m.size))return false;
        // A compiled entry must never be backed by guest-writable memory.
        for(size_t j=0;j<region_count;++j){
            const auto& r=regions[j];
            if((r.permissions&2)&&m.begin<r.begin+r.size&&r.begin<m.begin+m.size)return false;
        }
        entries[i]={m.slot,m.begin,m.size,m.lookup,m.slice};
    }
    return dispatch.Configure(static_cast<AotDispatch::ModuleMask>(expected),
                          std::span(entries.data(),count))==AotDispatch::Setup::Ready;
}
// Compare aligned entries to a previously validated independent bitmap.
// Only call the module lookup, never the returned guest block.
API int kart_experimental_verify_entry_span_v1(AotDispatch::Lookup lookup, uint64_t start,
    uint64_t slots, const uint8_t* bits, size_t bytes, uint64_t* mismatch) {
    constexpr uint64_t max_slots=16'000'000;
    if(!lookup||!bits||!mismatch||!slots||slots>max_slots||start%4||
       bytes!=(slots+7)/8||
       start>std::numeric_limits<uint64_t>::max()-4*(slots-1))return 0;
    for(uint64_t i=0;i<slots;++i){
        const auto pc=start+4*i;
        const bool expected=(bits[i/8]&(1u<<(i%8)))!=0;
        if((lookup(pc)!=nullptr)!=expected){*mismatch=pc;return -1;}
    }
    return 1;
}
// Offline acceptance for a full-text bundle: prove registry membership and
// callback identity for every aligned address, and reject every byte offset.
// Do not run a guest instruction or report semantic equivalence here.
API unsigned kart_experimental_verify_dispatch_v1(const NativeModule* modules,size_t count,
    unsigned expected,const Region* regions,size_t region_count,
    uint8_t* bytes,uint64_t base,uint64_t size,uint64_t return_pc,uint64_t* checked) {
    AotDispatch dispatch;
    if(!checked||!Setup(dispatch,modules,count,expected,regions,region_count,bytes,base,size,return_pc))return 0;
    constexpr uint64_t max_slots=16'000'000;
    uint64_t slots=0;
    for(size_t i=0;i<count;++i){
        if(modules[i].size/4>max_slots-slots)return 0;
        slots+=modules[i].size/4;
    }
    uint64_t total=0;
    for(size_t i=0;i<count;++i){
        const auto& m=modules[i];
        const auto end=m.begin+m.size;
        for(uint64_t pc=m.begin;pc<end;pc+=4){
            const auto direct=m.lookup(pc);
            const auto found=dispatch.Resolve(pc);
            if(!direct||found.status!=AotDispatch::Status::Found||found.block!=direct||found.slice!=m.slice)return 0;
            ++total;
            for(unsigned offset=1;offset<4;++offset){
                const auto invalid=dispatch.Resolve(pc+offset);
                if(invalid.status!=AotDispatch::Status::Misaligned||invalid.block||invalid.slice)return 0;
                ++total;
            }
        }
        for(const uint64_t pc:{m.begin-4,end}){
            bool inside=false;
            for(size_t j=0;j<count;++j){
                const auto& other=modules[j];
                if(pc>=other.begin&&pc-other.begin<other.size){inside=true;break;}
            }
            if(inside)continue;
            const auto miss=dispatch.Resolve(pc);
            const auto wanted=pc?AotDispatch::Status::OutsideCode:AotDispatch::Status::NullTarget;
            if(miss.status!=wanted||miss.block||miss.slice)return 0;
            ++total;
        }
    }
    if(dispatch.Resolve(0).status!=AotDispatch::Status::NullTarget||
       dispatch.Resolve(return_pc).status!=AotDispatch::Status::OutsideCode)return 0;
    *checked=total+2;
    return 1;
}
API int kart_experimental_run(const NativeModule* modules,size_t count,
    unsigned expected,const Region* regions,size_t region_count,
    GuestContextView* ctx,uint8_t* bytes,uint64_t base,uint64_t size,
    uint64_t return_pc) {
    AotDispatch dispatch;
    if(!ctx||ctx->host_mem||ctx->chain_budget<0||
       !Setup(dispatch,modules,count,expected,regions,region_count,bytes,base,size,return_pc))return 5;
    Memory memory{ctx,bytes,base,size,std::span(regions,region_count),0,0,0,0,{}};
    try{memory.InitPages();}catch(const std::bad_alloc&){return 5;}
    RecompHostMem host{};host.user=&memory;host.load=Load;host.store=Store;
    host.excl_load=ExclusiveLoad;host.excl_store=ExclusiveStore;host.clear_excl=ClearExclusive;
    host.excl_load_pair=ExclusiveLoadPair;host.excl_store_pair=ExclusiveStorePair;
    host.read_cntpct=kart_experimental_cntpct_v1;
    ctx->host_mem=&host;
    int result=0;
    for(;;){
        if(ctx->halted){result=ctx->halted==3?10:3;break;}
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

// Bounded process execution. Budget is global across threads, not reset on SVC.
// Returns 0 exhausted budget, 1 process exited, 2 unsupported SVC, 3 memory
// fault, 4 missing native entry, 5 invalid setup, 6 no progress, 7 rejected
// service, 8 all threads finished, 9 host wall-clock deadline.
API int kart_experimental_process(const NativeModule* modules,size_t count,
    unsigned expected,const Region* regions,size_t region_count,
    GuestContextView* initial,uint8_t* bytes,uint64_t base,uint64_t size,
    uint64_t return_pc,int quantum,uint64_t timeout_ms,uint64_t tls_base,uint64_t heap_base,uint64_t heap_capacity,const char* romfs_path) {
    using S=KartRuntime::ExperimentalScheduler;
    using Clock=std::chrono::steady_clock;
    AotDispatch dispatch;
    if(!initial||initial->host_mem||initial->chain_budget<0||quantum<=0||
       !timeout_ms||timeout_ms>600000||
       !Setup(dispatch,modules,count,expected,regions,region_count,bytes,base,size,return_pc))return 5;
    Memory memory{nullptr,bytes,base,size,std::span(regions,region_count),0,0,0,0,{}};
    try{memory.InitPages();}catch(const std::bad_alloc&){return 5;}
    constexpr uint64_t tls_size=S::MaxThreads*S::TlsSize,heap_granule=0x200000;
    if((tls_base&0x1ff)||!memory.contains(tls_base,tls_size,1)||!memory.contains(tls_base,tls_size,2))return 5;
    if(heap_capacity){
        if(heap_base<base||(heap_base&(heap_granule-1))||(heap_capacity&(heap_granule-1))||
           heap_capacity>size||heap_base-base>size-heap_capacity)return 5;
        for(const auto& r:memory.regions)
            if(heap_base<r.begin+r.size&&r.begin<heap_base+heap_capacity)return 5;
    }else if(heap_base)return 5;
    memory.heap_base=heap_base;
    const auto init_tls=[&](unsigned i){
        const uint64_t address=tls_base+i*S::TlsSize;
        std::memset(bytes+(address-base),0,S::TlsSize);
        return address;
    };
    std::unique_ptr<KartRuntime::NativeRomFs> romfs;
    std::unique_ptr<KartRuntime::NativeStorageIpc> ipc;
    if(romfs_path){
        try{
            romfs=std::make_unique<KartRuntime::NativeRomFs>(romfs_path);
            ipc=std::make_unique<KartRuntime::NativeStorageIpc>(*romfs);
        }catch(const std::exception&){return 5;}
    }
    S scheduler;
    if(!scheduler.Initialize(*initial,init_tls(0)))return 5;
    int remaining=initial->chain_budget;
    memory.started=Clock::now();
    auto now=[&](){return memory.elapsed_ns();};
    RecompHostMem host{};host.user=&memory;host.load=Load;host.store=Store;
    host.excl_load=ExclusiveLoad;host.excl_store=ExclusiveStore;host.clear_excl=ClearExclusive;
    host.excl_load_pair=ExclusiveLoadPair;host.excl_store_pair=ExclusiveStorePair;
    host.read_cntpct=kart_experimental_cntpct_v1;
    const auto valid_entry=[&](uint64_t pc){return dispatch.Resolve(pc).status==AotDispatch::Status::Found;};
    const auto valid_stack=[&](uint64_t sp){return sp>=16&&!(sp&15)&&memory.allowed(sp-8,8,2);};
    const auto handle_service=[&](unsigned i){
        auto& state=scheduler.threads[i].context;
        if(state.pending_svc==0x1e){ // GetSystemTick shares the CNTPCT source.
            state.x[0]=kart_experimental_cntpct_v1(&memory);
            state.pending_svc=UINT64_MAX;return S::Service::Resume;
        }
        if(ipc){
            using I=KartRuntime::NativeStorageIpc;
            const auto access=[&](uint64_t address,uint64_t length,unsigned perm)->uint8_t*{
                return memory.contains(address,length,perm)?bytes+(address-base):nullptr;
            };
            if(state.pending_svc==0x1f||state.pending_svc==0x21){
                const auto result=state.pending_svc==0x1f?ipc->Connect(state,access):ipc->Send(state,access);
                if(result==I::Result::Unsupported)return S::Service::Unsupported;
                if(result==I::Result::Rejected)return S::Service::Rejected;
                state.pending_svc=UINT64_MAX;return S::Service::Resume;
            }
            if(state.pending_svc==0x16&&ipc->Owns(state.x[0])){
                ipc->Close(state.x[0]);state.x[0]=0;state.pending_svc=UINT64_MAX;return S::Service::Resume;
            }
        }
        if(state.pending_svc==1){ // SetHeapSize: X1 size; X0 result, X1 address.
            const uint64_t requested=state.x[1];
            if(!heap_capacity||requested>heap_capacity||(requested&(heap_granule-1)))return S::Service::Rejected;
            const uint64_t lo=std::min(requested,memory.heap_size),hi=std::max(requested,memory.heap_size);
            if(hi>lo)std::memset(bytes+(heap_base-base)+lo,0,hi-lo);
            memory.SetHeap(requested);state.x[0]=0;state.x[1]=heap_base;
            state.pending_svc=UINT64_MAX;return S::Service::Resume;
        }
        const auto read_handles=[&](uint64_t address,uint32_t* out,unsigned n){
            const uint64_t length=uint64_t(n)*sizeof(uint32_t);
            if(!memory.contains(address,length,1))return false;
            std::memcpy(out,bytes+(address-base),length);return true;
        };
        return scheduler.Dispatch(i,now(),valid_entry,valid_stack,init_tls,read_handles);
    };
    unsigned cursor=0,last=0;
    auto finish=[&](int code){
        *initial=scheduler.threads[last].context;initial->host_mem=nullptr;initial->chain_budget=remaining;return code;
    };
    while(remaining>0){
        const uint64_t elapsed=now();
        if(elapsed/1000000>=timeout_ms)return finish(9);
        scheduler.Wake(elapsed);
        bool found=false;unsigned i=0;
        for(unsigned n=0;n<S::MaxThreads;++n){
            i=(cursor+n)%S::MaxThreads;
            if(scheduler.threads[i].state==S::State::Runnable){found=true;break;}
        }
        if(!found){
            uint64_t wake=UINT64_MAX;bool sleeping=false;
            for(const auto& t:scheduler.threads)if(t.state==S::State::Sleeping||t.state==S::State::Waiting){sleeping=true;wake=std::min(wake,t.wake);}
            if(!sleeping)return finish(8);
            // Cap idle wait by the real wall deadline. No busy spinning.
            const uint64_t deadline=timeout_ms*1000000;
            const uint64_t until=std::min(wake,deadline);
            if(until>elapsed)std::this_thread::sleep_for(std::chrono::nanoseconds(until-elapsed));
            continue;
        }
        last=i;cursor=(i+1)%S::MaxThreads;
        memory.reservation_size=0; // context switch clears local monitor
        auto& t=scheduler.threads[i];auto& c=t.context;
        c.chain_budget=std::min(remaining,quantum);
        while(c.chain_budget>0&&t.state==S::State::Runnable){
            if(c.halted)return finish(c.halted==3?10:3);
            if(c.pending_svc!=UINT64_MAX){
                memory.reservation_size=0;
                const auto service=handle_service(i);
                if(service==S::Service::ExitProcess)return finish(1);
                if(service==S::Service::Unsupported)return finish(2);
                if(service==S::Service::Rejected)return finish(7);
                if(service==S::Service::Reschedule)break;
            }
            if(c.pc==return_pc&&i==0){t.state=S::State::Exited;scheduler.Wake(now());break;}
            const auto target=dispatch.Resolve(c.pc);
            if(target.status!=AotDispatch::Status::Found)return finish(4);
            memory.ctx=&c;c.host_mem=&host;
            const int old=c.chain_budget;
            target.slice(&c);c.host_mem=nullptr;
            if(c.chain_budget>=old||c.chain_budget<0)return finish(6);
            remaining-=old-c.chain_budget;
            if(c.halted)return finish(c.halted==3?10:3);
            // Handle a trap even when it used the last instruction of a slice.
            if(c.pending_svc!=UINT64_MAX){
                memory.reservation_size=0;
                const auto service=handle_service(i);
                if(service==S::Service::ExitProcess)return finish(1);
                if(service==S::Service::Unsupported)return finish(2);
                if(service==S::Service::Rejected)return finish(7);
                if(service==S::Service::Reschedule)break;
            }
        }
    }
    return finish(0);
}
