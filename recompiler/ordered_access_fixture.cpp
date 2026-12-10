// SPDX-License-Identifier: GPL-3.0-or-later
#include "guest_context_abi.h"
#include <atomic>
#include <cassert>
#include <array>
#include <cstdint>
#include <thread>
#include <iostream>
using namespace KartRuntime;
extern "C" {
uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
unsigned recomp_image_guard_v2(unsigned);
void recomp_image_set_base(uint64_t);
void recomp_image_run_slice(void*);
}
constexpr uint64_t base=0x10000, data=0x2000;
#ifdef KART_TEST_ORDINARY
constexpr bool ordered=false;
constexpr uint32_t load_word=0x39400020,store_word=0x39000020;
#else
constexpr bool ordered=true;
constexpr uint32_t load_word=0x08dffc20,store_word=0x089ffc20;
#endif
std::array<uint32_t,16> words{};
struct PageEntry{uint64_t raw,block,addr,watch;};
template<class T> struct alignas(4096) Shared {T flag{};T payload{};};
template<class T> void run(unsigned k,bool direct){
    Shared<T> mem;PageEntry pages[4]{};
    if(direct)pages[2].raw=(reinterpret_cast<uintptr_t>(&mem)-data)|1;
    RecompHostMem bridge{};bridge.user=&mem;
    bridge.load=[](void* raw,uint64_t addr,uint32_t n)->uint64_t{
        if(n){assert(addr==data&&n==sizeof(T));return std::atomic_ref<T>(static_cast<Shared<T>*>(raw)->flag).load(std::memory_order_relaxed);}
        assert(addr>=base&&addr<base+64);return (UINT64_C(1)<<32)|words[(addr-base)/4];
    };
    bridge.store=[](void* raw,uint64_t addr,uint32_t n,uint64_t value){assert(addr==data&&n==sizeof(T));std::atomic_ref<T>(static_cast<Shared<T>*>(raw)->flag).store(static_cast<T>(value),std::memory_order_relaxed);};
    auto execute=[&](GuestContextView& c,bool write,uint64_t value=0){c.pc=base+k*16+(write?8:0);c.chain_budget=1;c.pending_svc=UINT64_MAX;c.x[0]=value;c.x[1]=data;c.host_mem=&bridge;c.fm_table=reinterpret_cast<uint8_t*>(pages);c.fm_limit=0x4000;recomp_image_run_slice(&c);assert(!c.halted&&c.chain_budget==0&&c.pc==base+k*16+(write?12:4));return static_cast<T>(c.x[0]);};
    constexpr unsigned count=25000;
    GuestContextView c{};
    if constexpr(ordered){
        std::thread producer([&]{GuestContextView c{};for(unsigned i=1;i<=count;++i){while(execute(c,false)!=0){}std::atomic_ref<T>(mem.payload).store(static_cast<T>(i),std::memory_order_relaxed);execute(c,true,1);}});
        for(unsigned i=1;i<=count;++i){while(execute(c,false)!=1){}assert(std::atomic_ref<T>(mem.payload).load(std::memory_order_relaxed)==static_cast<T>(i));execute(c,true,0);}producer.join();
    }
    std::atomic<bool> stop{false};T p=static_cast<T>(UINT64_C(0x55aa55aa55aa55aa)),q=static_cast<T>(~p);execute(c,true,p);
    std::thread writer([&]{GuestContextView w{};for(unsigned i=0;i<count*4;++i)execute(w,true,i&1?p:q);stop.store(true,std::memory_order_release);});
    unsigned reads=0;do{T v=execute(c,false);if(v!=p&&v!=q){std::cerr<<"TORN width "<<sizeof(T)*8<<" direct "<<direct<<" value "<<std::hex<<+v<<"\n";std::abort();}++reads;}while(!stop.load(std::memory_order_acquire));writer.join();assert(reads);
    std::cout<<"PASS "<<(ordered?"ordered":"ordinary")<<" width "<<sizeof(T)*8<<" direct "<<direct<<": "<<(ordered?count:0)<<" publication handshakes and "<<reads<<" untorn reads\n";
}
int main(){for(unsigned k=0;k<4;++k){words[k*4]=load_word|(k<<30);words[k*4+1]=0xd65f03c0;words[k*4+2]=store_word|(k<<30);words[k*4+3]=0xd65f03c0;}
uint64_t lo=0,hi=0;const uint64_t* ptr=nullptr;auto* gen=recomp_image_guard_gen_v1(2,&lo,&hi,&ptr);assert(gen);assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));assert(recomp_image_guard_v2(2)==2);recomp_image_set_base(base);std::atomic_ref<uint32_t>(*gen).store(1);for(bool direct:{false,true}){run<uint8_t>(0,direct);run<uint16_t>(1,direct);run<uint32_t>(2,direct);run<uint64_t>(3,direct);}}
