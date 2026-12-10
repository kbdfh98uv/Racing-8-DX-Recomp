// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "host_generation.h"
#include "../runtime/kart_runtime/guest_context_abi.h"
#include <array>
#include <span>
#include <atomic>

namespace KartRecompiler {
// All exports come from an owned, trusted local native library. The owner
// must keep every library and mapped text span alive until Retire(), and
// quiesce execution before configuration, mapping changes or retirement.
struct CandidateExports {
    unsigned (*abi)();
    unsigned (*features)();
    uint64_t (*entry)();
    unsigned (*verify)(const uint8_t*,uint64_t,uint64_t);
    uint32_t* (*generation)(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
    unsigned (*fastmem)(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
    unsigned (*guard)(unsigned);
    void (*base)(uint64_t);
    KartRuntime::AotDispatch::Lookup lookup;
    KartRuntime::AotDispatch::Block slice;
    unsigned (*counter)(uint32_t,uint32_t,uint32_t);
    unsigned (*ctr)(uint32_t,uint64_t);
    using Event=unsigned (*)(void*,unsigned,uint64_t,uint32_t,uint64_t);
    unsigned (*events)(unsigned,Event);
};
struct CandidateModule {
    KartRuntime::GuestModuleLayout layout;
    std::span<const uint8_t> text;
    CandidateExports exports;
};
// A single-use, all-or-nothing ABI6 session. It is not a filesystem loader,
// a Horizon kernel, or a grant of trust to arbitrary native code. No legacy
// fallback; GG1 remains verify-always unless an owner separately proves and
// watches the mapped text. Optional features must have a real host owner.
class CandidateAbi final {
public:
    using D=KartRuntime::AotDispatch;
    static constexpr unsigned Base=3,Counter=1u<<5,Ctr=1u<<6,Events=1u<<7;
    static constexpr unsigned Known=Base|Counter|Ctr|Events;
    struct Capabilities {
        unsigned features;
        uint64_t guest_ctr;
        CandidateExports::Event events;
    };
    enum class Setup { Ready, InvalidState, Inventory, Layout, Export, Feature,
                       Code, Handshake, Coverage, Guard, Dispatch };
    CandidateAbi()=default;
    CandidateAbi(const CandidateAbi&)=delete;
    CandidateAbi& operator=(const CandidateAbi&)=delete;
    [[nodiscard]] Setup Prepare(std::span<const CandidateModule> modules,
                                D::ModuleMask expected,Capabilities host,
                                unsigned expected_features) noexcept {
        if(used_)return Setup::InvalidState;
        used_=true;
        if(modules.empty()||modules.size()>D::MaxModules||!(expected&(1u<<1))||
           (expected&~D::AllModules))return Setup::Inventory;
        if((host.features&Base)!=Base||(host.features&~Known)||
           (expected_features&Base)!=Base||(expected_features&~host.features))return Setup::Feature;
        std::array<KartRuntime::GuestModuleLayout,D::MaxModules> layouts{};
        std::array<std::string_view,D::MaxModules> names{};
        D::ModuleMask seen=0;
        unsigned features=0;
        for(size_t i=0;i<modules.size();++i){
            const auto& m=modules[i];const auto& e=m.exports;
            const auto slot=D::SlotForName(m.layout.name);
            if(slot>=D::MaxModules||!(expected&(1u<<slot))||(seen&(1u<<slot)))return Setup::Inventory;
            seen|=static_cast<D::ModuleMask>(1u<<slot);
            layouts[i]=m.layout;names[i]=m.layout.name;
            if(!e.abi||!e.features||!e.entry||!e.verify||!e.generation||!e.fastmem||
               !e.guard||!e.base||!e.lookup||!e.slice||e.abi()!=6)return Setup::Export;
            for(size_t j=0;j<i;++j)if(e.lookup==modules[j].exports.lookup||e.base==modules[j].exports.base)return Setup::Export;
            const unsigned f=e.features();
            if((f&Base)!=Base||(f&~host.features)||
               ((f&Counter)&&!e.counter)||((f&Ctr)&&(!e.ctr||!host.guest_ctr))||
               ((f&Events)&&(!e.events||!host.events)))return Setup::Feature;
            features|=f;
        }
        if(seen!=expected)return Setup::Inventory;
        if(features!=expected_features)return Setup::Feature;
        if(!KartRuntime::ValidateGuestModuleLayouts(std::span(names.data(),modules.size()),
                std::span(layouts.data(),modules.size()),0x1000,HostGeneration::Limit,HostGeneration::Page))return Setup::Layout;
        // Read-only preflight for every module before mutating any handshake.
        for(const auto& m:modules){
            if(m.text.size()!=m.layout.text_size||m.exports.entry()!=m.layout.entry_offset||
               m.exports.verify(m.text.data(),m.layout.text_offset,m.text.size())!=1)return Setup::Code;
        }
        std::array<HostGeneration::Module,D::MaxModules> guards{};
        std::array<D::Module,D::MaxModules> dispatch{};
        auto fail=[&](Setup result){Retire();return result;};
        for(size_t i=0;i<modules.size();++i){
            const auto& m=modules[i];const auto& e=m.exports;
            exports_[count_++]=e;
            e.base(0);e.guard(0);
            uint64_t lo=0,end=0;const uint64_t* base=nullptr;
            auto* word=e.generation(2,&lo,&end,&base);
            if(!word||!base||reinterpret_cast<uintptr_t>(word)%std::atomic_ref<uint32_t>::required_alignment||
               reinterpret_cast<uintptr_t>(base)%alignof(uint64_t)||
               lo!=m.layout.text_offset||end!=lo+m.layout.text_size)return fail(Setup::Handshake);
            // Never enable a native fast path on an assumed layout.
            if(e.fastmem(12,5,UINT64_MAX-3,offsetof(KartRuntime::GuestContextView,fm_table),
                offsetof(KartRuntime::GuestContextView,fm_limit))!=1||e.guard(2)!=2)return fail(Setup::Handshake);
            const auto f=e.features();
            if(((f&Counter)&&e.counter(1,offsetof(KartRuntime::RecompHostMem,read_cntpct),
                offsetof(KartRuntime::RecompHostMem,excl_load_pair))!=1)||
               ((f&Ctr)&&e.ctr(1,host.guest_ctr)!=1)||
               ((f&Events)&&e.events(1,host.events)!=1))return fail(Setup::Handshake);
            e.base(m.layout.base);
            if(*base!=m.layout.base||std::atomic_ref<uint32_t>(*word).load(std::memory_order_acquire)!=HostGeneration::VerifyAlways)
                return fail(Setup::Guard);
            const auto begin=m.layout.base+lo,limit=m.layout.base+end;
            // This session is for full-text candidates only: no table holes,
            // no dispatch outside the original executable byte range.
            for(uint64_t pc=begin;pc<limit;pc+=4)if(!e.lookup(pc))return fail(Setup::Coverage);
            if(e.lookup(begin-4)||e.lookup(begin+1)||e.lookup(limit-1)||e.lookup(limit))return fail(Setup::Coverage);
            guards[i]={m.layout,lo,end,word,base};
            dispatch[i]={D::SlotForName(m.layout.name),begin,end-lo,e.lookup,e.slice};
            // code_size is a byte count, not the absolute end.
        }
        if(!guards_.Register(std::span(guards.data(),modules.size()),expected))return fail(Setup::Guard);
        if(dispatch_.Configure(expected,std::span(dispatch.data(),modules.size()))!=D::Setup::Ready)
            return fail(Setup::Dispatch);
        ready_.store(true,std::memory_order_release);return Setup::Ready;
    }
    [[nodiscard]] D::Result Resolve(uint64_t pc) const noexcept {
        if(!ready_.load(std::memory_order_acquire))return {D::Status::NotReady,nullptr,nullptr};
        return dispatch_.Resolve(pc);
    }
    // Called by the owner after all guest execution has quiesced. Retained
    // native entries also fail their ABI readiness gate after revocation.
    void Retire() noexcept {
        ready_.store(false,std::memory_order_release);
        if(guards_.GetState()==HostGeneration::State::Registered||guards_.GetState()==HostGeneration::State::Active)guards_.Retire();
        for(size_t i=0;i<count_;++i){const auto& e=exports_[i];e.base(0);e.guard(0);if(e.events)e.events(0,nullptr);}
        count_=0;
    }
private:
    bool used_=false;
    std::atomic<bool> ready_{false};
    size_t count_=0;
    std::array<CandidateExports,D::MaxModules> exports_{};
    HostGeneration guards_;
    D dispatch_;
};
} // namespace KartRecompiler
