// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <mutex>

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
    static size_t Bucket(uintptr_t granule) noexcept {
        return (granule^(granule>>13))&(Buckets-1);
    }
    static void Bump(uint64_t& value) noexcept { if(value!=Saturated)++value; }
public:
    struct Stamp { uint64_t global=0, version=0; uintptr_t key=0; };
    class Guard final {
        ReservationJournal& journal_;
        std::unique_lock<std::recursive_mutex> lock_;
    public:
        explicit Guard(ReservationJournal& journal):journal_(journal),lock_(journal.mutex_){}
        Stamp Capture(uintptr_t key) const noexcept {
            return {journal_.global_,journal_.versions_[Bucket(key/Granule)],key};
        }
        bool Matches(Stamp stamp,uintptr_t key) const noexcept {
            const auto now=Capture(key);
            return key&&stamp.key==key&&now.global!=Saturated&&now.version!=Saturated&&
                   stamp.global==now.global&&stamp.version==now.version;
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
    Guard Acquire(){return Guard(*this);}
    static ReservationJournal& Process(){static ReservationJournal journal;return journal;}
};
} // namespace KartRuntime
