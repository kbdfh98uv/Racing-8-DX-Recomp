// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <array>
#include <atomic>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <mutex>
#include <utility>
#include <type_traits>

namespace KartRuntime {
// Host backing-address journal shared by the native monitor and participating
// CPU memory writers. All mutations and reservation checks hold the same lock.
// Hash collisions can cause a permitted spurious failure, never false success.
// Raw/device writers must separately participate; this is not a DMA contract.
class ReservationJournal final {
    static constexpr size_t Buckets=4096;
    static constexpr uintptr_t Granule=64;
    static constexpr uint64_t Saturated=std::numeric_limits<uint64_t>::max();
    std::recursive_mutex mutex_;
    uint64_t global_=1;
    std::array<uint64_t,Buckets> versions_{};
    static constexpr size_t LeaseSlots=64;
    struct Range { uintptr_t first=0,last=0;bool active=false; };
    std::array<Range,LeaseSlots> leases_{};
    size_t overflow_leases_=0;
    size_t active_leases_=0;
    bool Leased(uintptr_t key) const noexcept {
        if(overflow_leases_)return true;
        if(!active_leases_)return false;
        const auto g=key/Granule;
        for(const auto& r:leases_)if(r.active&&g>=r.first&&g<=r.last)return true;
        return false;
    }
    static size_t Bucket(uintptr_t granule) noexcept {
        return (granule^(granule>>13))&(Buckets-1);
    }
    static void Bump(uint64_t& value) noexcept { if(value!=Saturated)++value; }
public:
    // Device and CPU scalar observers share the same single-copy atomic
    // representation for naturally aligned unsigned machine words. Unaligned
    // normal-memory accesses have only byte granularity; mapping and range
    // validation are the caller's responsibility.
    template<class T> static constexpr bool AtomicScalar =
        std::is_integral_v<T> && std::is_unsigned_v<T> && !std::is_same_v<T,bool> &&
        (sizeof(T)==1 || sizeof(T)==2 || sizeof(T)==4 || sizeof(T)==8);
    template<class T> [[nodiscard]] static T LoadScalar(const void* pointer) noexcept {
        static_assert(AtomicScalar<T>);
        static_assert(std::atomic_ref<T>::is_always_lock_free);
        if(reinterpret_cast<uintptr_t>(pointer)%std::atomic_ref<T>::required_alignment==0){
            return std::atomic_ref<T>(*const_cast<T*>(static_cast<const T*>(pointer))).load(std::memory_order_relaxed);
        }
        std::array<unsigned char,sizeof(T)> bytes{};
        auto* src=const_cast<unsigned char*>(static_cast<const unsigned char*>(pointer));
        for(size_t i=0;i<sizeof(T);++i)
            bytes[i]=std::atomic_ref<unsigned char>(src[i]).load(std::memory_order_relaxed);
        return std::bit_cast<T>(bytes);
    }
    struct Stamp { uint64_t global=0, version=0; uintptr_t key=0; };
    class Guard final {
        ReservationJournal& journal_;
        std::unique_lock<std::recursive_mutex> lock_;
    public:
        explicit Guard(ReservationJournal& journal):journal_(journal),lock_(journal.mutex_){}
        Stamp Capture(uintptr_t key) const noexcept {
            if(!key||journal_.Leased(key))return {};
            return {journal_.global_,journal_.versions_[Bucket(key/Granule)],key};
        }
        bool Matches(Stamp stamp,uintptr_t key) const noexcept {
            const auto now=Capture(key);
            return key&&stamp.key==key&&now.global!=Saturated&&now.version!=Saturated&&
                   stamp.global==now.global&&stamp.version==now.version;
        }
        // Known live backing pointer, e.g. a GPU query report. Keep the
        // actual store and its invalidation in the same transaction. The
        // caller owns pointer lifetime; no rasterizer callbacks under lock.
        template<class T> void StoreScalar(void* pointer,T value) noexcept {
            static_assert(AtomicScalar<T>);
            static_assert(std::atomic_ref<T>::is_always_lock_free);
            if(reinterpret_cast<uintptr_t>(pointer)%std::atomic_ref<T>::required_alignment==0){
                std::atomic_ref<T>(*static_cast<T*>(pointer)).store(value,std::memory_order_relaxed);
            }else{
                const auto bytes=std::bit_cast<std::array<unsigned char,sizeof(T)>>(value);
                auto* dst=static_cast<unsigned char*>(pointer);
                for(size_t i=0;i<sizeof(T);++i)
                    std::atomic_ref<unsigned char>(dst[i]).store(bytes[i],std::memory_order_relaxed);
            }
            RecordWrite(pointer,sizeof(T));
        }
        // Call after the actual write, before releasing the guard. A large
        // span uses a conservative global invalidation; wrap never reuses a stamp.
        void RecordWrite(const void* pointer,size_t size) noexcept {
            if(!size)return;
            const auto key=reinterpret_cast<uintptr_t>(pointer);
            if(!key||size-1>std::numeric_limits<uintptr_t>::max()-key){Bump(journal_.global_);return;}
            const auto first=key/Granule,last=(key+size-1)/Granule;
            if(last-first>=64){Bump(journal_.global_);return;}
            for(auto g=first;;++g){Bump(journal_.versions_[Bucket(g)]);if(g==last)break;}
        }
    };
    // A direct writable host span may be modified without a callback. Its
    // lifetime prevents successful overlapping reservations; entry and exit
    // invalidate old stamps. No lock is held across the span user's work.
    class Lease final {
        ReservationJournal* journal_=nullptr;
        const void* pointer_=nullptr;
        size_t size_=0, slot_=LeaseSlots;
        void Release() noexcept {
            if(!journal_)return;
            Guard guard(*journal_);
            guard.RecordWrite(pointer_,size_);
            if(slot_==LeaseSlots)--journal_->overflow_leases_;
            else journal_->leases_[slot_].active=false;
            --journal_->active_leases_;
            journal_=nullptr;
        }
    public:
        Lease(ReservationJournal& journal,const void* pointer,size_t size)
            :pointer_(pointer),size_(size) {
            if(!size)return;
            Guard guard(journal);
            journal_=&journal;
            guard.RecordWrite(pointer,size);
            const auto key=reinterpret_cast<uintptr_t>(pointer);
            if(key&&size-1<=std::numeric_limits<uintptr_t>::max()-key){
                for(size_t i=0;i<LeaseSlots;++i)if(!journal.leases_[i].active){
                    journal.leases_[i]={key/Granule,(key+size-1)/Granule,true};slot_=i;break;
                }
            }
            if(slot_==LeaseSlots)++journal.overflow_leases_;
            ++journal.active_leases_;
        }
        Lease(const Lease&)=delete;
        Lease& operator=(const Lease&)=delete;
        Lease(Lease&& other) noexcept
            :journal_(std::exchange(other.journal_,nullptr)),pointer_(other.pointer_),size_(other.size_),slot_(other.slot_){}
        Lease& operator=(Lease&& other) noexcept {
            if(this!=&other){Release();journal_=std::exchange(other.journal_,nullptr);pointer_=other.pointer_;size_=other.size_;slot_=other.slot_;}
            return *this;
        }
        ~Lease(){Release();}
    };
    Guard Acquire(){return Guard(*this);}
    Lease BeginWrite(const void* pointer,size_t size){return Lease(*this,pointer,size);}
    static ReservationJournal& Process(){static ReservationJournal journal;return journal;}
};
} // namespace KartRuntime
