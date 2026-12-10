# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image
from test_candidate_system_events import WORDS, PROFILE

class SystemEventHostTests(unittest.TestCase):
    def test_native_candidate_with_host_event_mailbox_and_invalidation(self):
        code,_=generate(image(WORDS),**PROFILE,local_chains=True)
        host=r'''
#include "guest_context_abi.h"
#include "system_event_host.h"
#include <array>
#include <cassert>
#include <atomic>
using namespace KartRuntime;
using E=SystemEventHost;
extern "C" {
    unsigned recomp_image_abi();
    unsigned recomp_image_features();
    unsigned recomp_image_system_events_v1(unsigned,unsigned(*)(void*,unsigned,uint64_t,uint32_t,uint64_t));
    uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
    unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
    unsigned recomp_image_guard_v2(unsigned);
    void recomp_image_set_base(uint64_t);
    void recomp_image_run_slice(void*);
}
struct Host {
    std::array<uint32_t,8> words{0xd5033f9f,0xd5033b9f,0xd5033fdf,0xd50b7e21,0xd50b7b21,0xd50b7521,0,0xd65f03c0};
    unsigned barriers=0,caches=0,invalidations=0,reads=0;
    uint32_t* generation=nullptr;
    E events{E::Backend{this,
        [](void* raw,E::Operation op) noexcept {
            auto& h=*static_cast<Host*>(raw);assert(static_cast<unsigned>(op)<=3);++h.barriers;
            // Fixture memory is synchronous ordinary RAM; no device work.
            return true;
        },
        [](void* raw,E::Operation op,uint64_t addr,uint64_t line) noexcept {
            auto& h=*static_cast<Host*>(raw);++h.caches;
            if(addr==0x20000)return E::CacheResult::PermissionFault;
            if(addr<0x10000||addr>=0x11000)return E::CacheResult::TranslationFault;
            assert(line==(addr&~UINT64_C(63)));
            if(op==E::Operation::IcIvau){
                ++h.invalidations;
                // One module, one mapping, no aliases in this fixture.
                std::atomic_ref<uint32_t>(*h.generation).fetch_add(1,std::memory_order_release);
            }
            return E::CacheResult::Completed;
        }}};
    static unsigned Callback(void* raw,unsigned op,uint64_t pc,uint32_t word,uint64_t addr) {
        return static_cast<unsigned>(static_cast<Host*>(raw)->events.Dispatch(op,pc,word,addr));
    }
    static uint64_t Read(void* raw,uint64_t pc,uint32_t size){
        auto& h=*static_cast<Host*>(raw);assert(!size&&pc>=0x10000&&pc<0x10020&&!(pc&3));
        ++h.reads;return (UINT64_C(1)<<32)|h.words[(pc-0x10000)/4];
    }
};
int main(){
    assert(recomp_image_abi()==6&&recomp_image_features()==(3|E::Feature));
    Host host;uint64_t lo,end;const uint64_t* base;
    host.generation=recomp_image_guard_gen_v1(2,&lo,&end,&base);
    assert(host.generation&&lo==0&&end==32);
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_guard_v2(2)==2);
    recomp_image_set_base(0x10000);
    assert(recomp_image_system_events_v1(1,Host::Callback));
    std::atomic_ref<uint32_t>(*host.generation).store(1,std::memory_order_release);
    RecompHostMem memory{};memory.user=&host;memory.load=Host::Read;
    auto state=[&](uint64_t pc,uint64_t address,int budget){
        GuestContextView c{};c.pc=pc;c.x[1]=address;c.pending_svc=UINT64_MAX;
        c.chain_budget=budget;c.host_mem=&memory;return c;
    };
    auto c=state(0x10000,0x10014,7);recomp_image_run_slice(&c);
    assert(c.halted==E::FaultHalt&&c.pc==0x10018&&!c.chain_budget);
    assert(host.barriers==3&&host.caches==3&&host.invalidations==1&&host.reads==7);
    auto event=host.events.Pending();assert(event&&event->kind==E::FaultKind::UndefinedInstruction);
    assert(event->pc==c.pc&&event->word==0&&event->address==0);
    // Pending mailbox is fail closed, not silently overwritten.
    assert(host.events.Dispatch(4,0x1000c,host.words[3],0)==E::Status::Rejected);
    assert(host.events.Take()->pc==0x10018&&!host.events.Pending());
    for(uint64_t address:{UINT64_C(0),UINT64_C(0x20000)}){
        c=state(0x1000c,address,1);recomp_image_run_slice(&c);
        assert(c.pc==0x1000c&&c.halted==E::FaultHalt&&!c.chain_budget);
        event=host.events.Take();assert(event&&event->address==address&&event->word==host.words[3]);
        assert(event->kind==(address?E::FaultKind::Permission:E::FaultKind::Translation));
    }
    // IC IVAU changed the generation, so a subsequent stale native entry
    // must be checked again before it can report a system operation.
    host.words[0]^=1;const auto barriers=host.barriers;
    c=state(0x10000,0,1);recomp_image_run_slice(&c);
    assert(c.halted==2&&c.pc==0x10000&&c.chain_budget==1&&host.barriers==barriers);
    E empty({nullptr,nullptr,nullptr});
    assert(empty.RecordExclusiveFault(E::FaultKind::UndefinedInstruction,E::Operation::ExclusiveLoad,0x10000,0,0)==E::Status::Rejected);
    assert(empty.RecordExclusiveFault(E::FaultKind::Alignment,E::Operation::DsbSy,0x10000,0,3)==E::Status::Rejected);
    assert(empty.RecordExclusiveFault(E::FaultKind::Translation,E::Operation::ExclusiveLoad,0x10000,0xc85f7c23,0)==E::Status::FaultQueued);
    assert(empty.RecordExclusiveFault(E::FaultKind::Permission,E::Operation::ExclusiveStore,0x10004,0xc8047c22,0x20000)==E::Status::Rejected);
    auto data=empty.Take();
    assert(data&&data->kind==E::FaultKind::Translation&&data->operation==E::Operation::ExclusiveLoad&&data->pc==0x10000&&data->word==0xc85f7c23&&data->address==0);
    assert(empty.RecordDataFault(E::FaultKind::Alignment,E::Operation::DataLoad,0x10000,0,1)==E::Status::Rejected);
    assert(empty.RecordDataFault(E::FaultKind::Permission,E::Operation::DataStore,0x10004,0xc89ffc22,0x20000)==E::Status::FaultQueued);
    assert(empty.RecordDataFault(E::FaultKind::Translation,E::Operation::DataLoad,0x10008,0xc8dffc23,0)==E::Status::Rejected);
    data=empty.Take();
    assert(data&&data->kind==E::FaultKind::Permission&&data->operation==E::Operation::DataStore&&data->pc==0x10004&&data->word==0xc89ffc22&&data->address==0x20000);
    assert(empty.Dispatch(10,0x10000,0,0)==E::Status::Rejected);
    assert(empty.Dispatch(8,0x10000,0,0)==E::Status::Rejected);
    assert(empty.Dispatch(1,0x10000,0,0)==E::Status::Rejected);
    assert(empty.Dispatch(6,0x10000,0,0)==E::Status::Rejected);
    assert(empty.Dispatch(7,0x10001,0,0)==E::Status::Rejected);
}
'''
        runtime=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
        for cc,cxx in (('gcc','g++'),('clang','clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.cpp').write_text(host)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-c',
                                str(p/'image.c'),'-o',str(p/'image.o')],check=True)
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(runtime),
                                str(p/'host.cpp'),str(p/'image.o'),'-o',str(p/'host')],check=True)
                subprocess.run([str(p/'host')],check=True)

if __name__=='__main__':unittest.main()
