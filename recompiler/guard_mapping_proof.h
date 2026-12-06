// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "host_generation.h"
#include <span>

namespace KartRecompiler {
// Borrowed, immutable mapping snapshot; the host supplies complete tracking
// across all tables and keeps it unchanged until activation finishes.
// No allocation, no probing raw guest memory, no reliance on virtual identity
// as a substitute for physical alias analysis.
struct GuardMapping {
    uint64_t table,va,pa,size;
    bool writable,exposed,device;
};
class GuardMappingProof final {
public:
    enum class Status { Stable, Untracked, InvalidSnapshot, InvalidRange, Hole,
                        UnsafeMapping, Alias, WorkLimit };
    static constexpr size_t MaxMappings=16384;
    static constexpr size_t MaxComparisons=1024*1024;
    static constexpr uint64_t Page=HostGeneration::Page,Limit=HostGeneration::Limit;

    // Snapshot sorted lexicographically by (table,va), without overlaps in a
    // table. Physical addresses are byte addresses in a common backing space.
    GuardMappingProof(std::span<const GuardMapping> maps,bool complete) noexcept:maps_(maps){
        if(!complete){status_=Status::Untracked;return;}
        if(maps.empty()||maps.size()>MaxMappings){status_=Status::InvalidSnapshot;return;}
        const GuardMapping* prev=nullptr;
        for(const auto& m:maps){
            if(!m.table||!m.size||((m.va|m.pa|m.size)&(Page-1))||m.va>=Limit||
               m.size>Limit-m.va||m.size>UINT64_MAX-m.pa||
               (prev&&(m.table<prev->table||
                       (m.table==prev->table&&m.va<prev->va+prev->size)))){
                status_=Status::InvalidSnapshot;return;
            }
            prev=&m;
        }
        status_=Status::Stable;
    }
    [[nodiscard]] Status Check(uint64_t table,uint64_t begin,uint64_t size) const noexcept {
        if(status_!=Status::Stable)return status_;
        if(!table||!size||((begin|size)&(Page-1))||begin>=Limit||size>Limit-begin)
            return Status::InvalidRange;
        uint64_t cursor=begin,end=begin+size;
        size_t comparisons=0;
        for(size_t i=0;i<maps_.size()&&cursor<end;++i){
            const auto& m=maps_[i];
            if(m.table!=table||m.va+m.size<=cursor)continue;
            if(m.va>cursor)return Status::Hole;
            if(m.writable||m.exposed||m.device)return Status::UnsafeMapping;
            const uint64_t stop=m.va+m.size<end?m.va+m.size:end;
            const uint64_t phys=m.pa+(cursor-m.va),phys_end=phys+(stop-cursor);
            for(size_t j=0;j<maps_.size();++j){
                if(i==j)continue;
                if(++comparisons>MaxComparisons)return Status::WorkLimit;
                const auto& other=maps_[j];
                if(phys<other.pa+other.size&&other.pa<phys_end)return Status::Alias;
            }
            cursor=stop;
        }
        return cursor==end?Status::Stable:Status::Hole;
    }
private:
    std::span<const GuardMapping> maps_;
    Status status_=Status::Untracked;
};
} // namespace KartRecompiler
