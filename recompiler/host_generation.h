// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "../runtime/kart_runtime/guest_code_guard.h"
#include "../runtime/kart_runtime/aot_dispatch.h"
#include <array>
#include <atomic>
#include <cstdint>
#include <span>

namespace KartRecompiler {
// Single process, one registration per module lifetime. All lifecycle and
// mapping events require a quiescent guest (or equivalent host synchronization).
// Only the generation words are accessed concurrently by generated code.
// The host must prove mapping stability, absence of writable aliases and raw
// exposures, and install watches before granting cached verification. This
// class does not attempt to infer those properties from virtual addresses.
class HostGeneration final {
public:
    static constexpr uint32_t VerifyAlways=UINT32_MAX;
    static constexpr uint64_t Limit=uint64_t{1}<<39;
    static constexpr uint64_t Page=4096;
    static constexpr unsigned MaxModules=KartRuntime::AotDispatch::MaxModules;
    struct Module {
        KartRuntime::GuestModuleLayout layout;
        uint64_t lo,end; // module-relative translated span
        uint32_t* word;
        const uint64_t* base;
    };
    enum class State { Empty, Registered, Active, Retired };
    enum class Change { CodeWrite, Invalidate, Mapping, Protection, Exposure, Unknown };
    HostGeneration()=default;
    HostGeneration(const HostGeneration&)=delete;
    HostGeneration& operator=(const HostGeneration&)=delete;

    // All validation precedes publication; words and bases belong to loaded
    // native modules and must outlive Retire(). Never reuse this registration.
    [[nodiscard]] bool Register(std::span<const Module> modules,
                                KartRuntime::AotDispatch::ModuleMask expected) noexcept {
        using D=KartRuntime::AotDispatch;
        if(state_!=State::Empty||modules.empty()||modules.size()>MaxModules||
           !(expected&(1u<<1))||(expected&~D::AllModules))return false;
        std::array<Entry,MaxModules> candidate{};
        D::ModuleMask seen=0;
        size_t count=0;
        for(const auto& m:modules){
            const auto slot=D::SlotForName(m.layout.name);
            if(slot>=MaxModules||!(expected&(1u<<slot))||(seen&(1u<<slot))||
               !m.word||!m.base||
               reinterpret_cast<uintptr_t>(m.word)%std::atomic_ref<uint32_t>::required_alignment||
               reinterpret_cast<uintptr_t>(m.base)%alignof(uint64_t)||
               *m.base!=m.layout.base||!m.layout.base||m.layout.base%Page||
               !m.layout.size||m.layout.size%Page||m.layout.base>=Limit||
               m.layout.size>Limit-m.layout.base||
               !KartRuntime::ValidGuardSpan(m.layout,m.lo,m.end))return false;
            const auto begin=m.layout.base+m.lo,end=m.layout.base+m.end;
            const auto page_begin=begin&~(Page-1),page_end=(end+Page-1)&~(Page-1);
            for(size_t i=0;i<count;++i){
                const auto& e=candidate[i];
                if(m.word==e.word||m.base==e.base||
                   (m.layout.base<e.module_end&&e.module_base<m.layout.base+m.layout.size))
                    return false;
            }
            candidate[count++]={m.word,m.base,m.layout.base,m.layout.base+m.layout.size,
                                page_begin,page_end,VerifyAlways,true};
            seen|=static_cast<D::ModuleMask>(1u<<slot);
        }
        if(seen!=expected)return false;
        entries_=candidate;count_=count;
        for(size_t i=0;i<count_;++i)Publish(entries_[i],VerifyAlways);
        state_=State::Registered;
        return true;
    }

    // Exactly once, after complete mapping provenance is known. The callback
    // must return true only if the entire page-rounded range is immutable,
    // unaliased, unexposed, watched, and all future mutations are tracked.
    // An absent/failed proof is never permission to cache.
    template<class ProveAndWatch>
    [[nodiscard]] bool Activate(ProveAndWatch&& prove) {
        if(state_!=State::Registered)return false;
        // Set state before calling out: if a proof throws, fail permanently
        // closed for the whole registration, including prior successes.
        state_=State::Active;
        try{
            for(size_t i=0;i<count_;++i){
                auto& e=entries_[i];
                if(!e.disqualified&&*e.base==e.module_base&&prove(e.page_begin,e.page_end-e.page_begin)){
                    e.pinned=false;Publish(e,1);
                }
            }
        }catch(...){PinAll();throw;}
        return true;
    }
    // Notify AFTER a known write/invalidation, before guest execution resumes.
    // Mapping/protection/exposure changes destroy proof and are sticky.
    // Unknown provenance, aliases, a different process/table, or bad ranges
    // must pin all rather than rely on a possibly unrelated virtual address.
    void Notify(Change change,uint64_t address,uint64_t size) noexcept {
        if(state_!=State::Active&&state_!=State::Registered)return;
        if(change==Change::Unknown||address>=Limit||size>Limit-address){
            PinAll();return;
        }
        if(!size)return;
        const auto end=address+size;
        for(size_t i=0;i<count_;++i){
            auto& e=entries_[i];
            if(*e.base!=e.module_base){Pin(e);continue;}
            if(address>=e.page_end||end<=e.page_begin)continue;
            if(state_==State::Registered||change==Change::Mapping||
               change==Change::Protection||change==Change::Exposure)Pin(e);
            else Bump(e);
        }
    }
    void InvalidateAll() noexcept {
        if(state_!=State::Active)return;
        for(size_t i=0;i<count_;++i){
            auto& e=entries_[i];
            if(*e.base!=e.module_base)Pin(e);else Bump(e);
        }
    }
    void PinAll() noexcept {
        for(size_t i=0;i<count_;++i){Pin(entries_[i]);entries_[i].disqualified=true;}
    }
    // Pin before releasing pointers; caller guarantees quiescence and retains
    // libraries until this returns. No destructor touches external storage.
    void Retire() noexcept {
        PinAll();entries_={};count_=0;state_=State::Retired;
    }
    State GetState() const noexcept{return state_;}
    size_t Count() const noexcept{return count_;}
private:
    struct Entry {
        uint32_t* word{};
        const uint64_t* base{};
        uint64_t module_base{},module_end{},page_begin{},page_end{};
        uint32_t generation=VerifyAlways;
        bool pinned=true;
        bool disqualified=false;
    };
    static_assert(std::atomic_ref<uint32_t>::is_always_lock_free);
    static void Publish(Entry& e,uint32_t value) noexcept {
        e.generation=value;
        std::atomic_ref<uint32_t>(*e.word).store(value,std::memory_order_release);
    }
    static void Pin(Entry& e) noexcept {
        e.pinned=true;e.disqualified=true;Publish(e,VerifyAlways);
    }
    static void Bump(Entry& e) noexcept {
        if(e.pinned)return;
        // Never wrap/reuse a cache key. An exhausted generation stays sticky.
        if(e.generation>=VerifyAlways-1)Pin(e);
        else Publish(e,e.generation+1);
    }
    std::array<Entry,MaxModules> entries_{};
    size_t count_=0;
    State state_=State::Empty;
};
} // namespace KartRecompiler
