// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the game process's address space (docs/NATIVE_KERNEL.md, stage 1).
//
// What the console kernel keeps for a process's memory, for the calls a game makes: a map of blocks (memory state, permission,
// attribute, ipc / device reference counts), the region layout (code, heap, alias, stack, kernel map), the heap that
// SetHeapSize grows and shrinks, aliases (MapMemory: the source is locked and hidden, the destination maps the same pages as
// Stack), attribute changes (Uncached), transfer-memory locks, device locks, shared memory mapped from given pages, code and
// TLS pages. Physical pages come from a simple allocator over a backing range; the host mapping (what the recompiled code
// reads) is done by a `Backend`. QueryMemory answers with merged blocks, as the kernel's block manager does.
//
// Standard library only (tests: tests/test_address_space.cpp).
#pragma once

#include <algorithm>
#include <cstdint>
#include <functional>
#include <iterator>
#include <map>
#include <mutex>
#include <optional>
#include <vector>
#include "system_event_host.h"

namespace KartRuntime {

namespace MemState {
// Svc::MemoryState values.
constexpr uint32_t Free = 0x00, Io = 0x01, Static = 0x02, Code = 0x03, CodeData = 0x04, Normal = 0x05, Shared = 0x06,
                   AliasCode = 0x08, AliasCodeData = 0x09, Ipc = 0x0A, Stack = 0x0B, ThreadLocal = 0x0C, Transferred = 0x0D,
                   SharedTransferred = 0x0E, SharedCode = 0x0F, Inaccessible = 0x10, Kernel = 0x13, Insecure = 0x17;
/// The data states: alias, transfer, attribute change, reprotect, device map.
constexpr bool IsData(uint32_t s) { return s == CodeData || s == Normal || s == AliasCodeData; }
constexpr bool CanAlias(uint32_t s) { return IsData(s); }
constexpr bool CanTransfer(uint32_t s) { return IsData(s); }
constexpr bool CanChangeAttribute(uint32_t s) { return IsData(s) || s == Transferred || s == Insecure; }
constexpr bool CanDeviceMap(uint32_t s) {
    return IsData(s) || s == Code || s == AliasCode || s == Io || s == Ipc || s == Stack || s == Transferred ||
           s == SharedTransferred || s == Insecure;
}
} // namespace MemState

namespace MemAttr {
constexpr uint32_t Locked = 1, IpcLocked = 2, DeviceShared = 4, Uncached = 8, PermissionLocked = 16;
constexpr uint32_t SetMask = Uncached | PermissionLocked;
} // namespace MemAttr

namespace MemPerm {
constexpr uint32_t None = 0, Read = 1, Write = 2, Execute = 4, ReadWrite = 3, ReadExecute = 5;
}

/// Kernel result codes (module 1).
namespace MemResult {
constexpr uint32_t Success = 0;
constexpr uint32_t InvalidSize = 0xCA01;          // 101
constexpr uint32_t InvalidAddress = 0xCC01;       // 102
constexpr uint32_t OutOfResource = 0xCE01;        // 103
constexpr uint32_t OutOfMemory = 0xD001;          // 104
constexpr uint32_t InvalidCurrentMemory = 0xD401; // 106
constexpr uint32_t InvalidNewMemoryPermission = 0xD801; // 108
constexpr uint32_t InvalidMemoryRegion = 0xDC01;  // 110
constexpr uint32_t InvalidCombination = 0xE801;   // 116
constexpr uint32_t InvalidState = 0xFA01;         // 125
constexpr uint32_t OutOfAddressSpace = 0x10601;   // 259
} // namespace MemResult

/// MemoryInfo, as QueryMemory writes it.
struct MemoryInfo {
    uint64_t base_address;
    uint64_t size;
    uint32_t state;
    uint32_t attribute;
    uint32_t permission;
    uint32_t ipc_count;
    uint32_t device_count;
    uint32_t padding;
};
static_assert(sizeof(MemoryInfo) == 0x28);

/// A range of physical memory (offsets in the backing).
class PhysicalAllocator {
public:
    PhysicalAllocator() = default;
    PhysicalAllocator(uint64_t base, uint64_t size) { free[base] = size; }
    /// Adds a run of physical memory (the pool can come in several pieces).
    void AddRange(uint64_t base, uint64_t size) {
        std::scoped_lock lk{mutex};
        free[base] = size;
        total += size;
    }
    uint64_t Total() const { return total; }
    /// A contiguous run, page aligned; nullopt when no run is large enough.
    std::optional<uint64_t> Allocate(uint64_t size) {
        std::scoped_lock lk{mutex};
        for (auto it = free.begin(); it != free.end(); ++it) {
            if (it->second < size) continue;
            const uint64_t at = it->first, left = it->second - size;
            free.erase(it);
            if (left) free[at + size] = left;
            used += size;
            return at;
        }
        return std::nullopt;
    }
    /// `size` bytes in as few runs as possible (largest first); empty when the pool has less.
    std::vector<std::pair<uint64_t, uint64_t>> AllocateRuns(uint64_t size) {
        std::scoped_lock lk{mutex};
        uint64_t avail = 0;
        for (const auto& [at, sz] : free) avail += sz;
        if (avail < size) return {};
        std::vector<std::pair<uint64_t, uint64_t>> out;
        while (size) {
            auto best = free.begin();
            for (auto it = free.begin(); it != free.end(); ++it)
                if (it->second >= size ? (best->second < size || it->second < best->second) : (best->second < size && it->second > best->second))
                    best = it;
            const uint64_t take = std::min(size, best->second), at = best->first, left = best->second - take;
            free.erase(best);
            if (left) free[at + take] = left;
            out.emplace_back(at, take);
            used += take;
            size -= take;
        }
        return out;
    }
    void Free(uint64_t at, uint64_t size) {
        std::scoped_lock lk{mutex};
        used -= size;
        auto it = free.emplace(at, size).first;
        if (auto next = std::next(it); next != free.end() && at + size == next->first) {
            it->second += next->second;
            free.erase(next);
        }
        if (it != free.begin()) {
            auto prev = std::prev(it);
            if (prev->first + prev->second == it->first) {
                prev->second += it->second;
                free.erase(it);
            }
        }
    }
    uint64_t Used() const { return used; }

private:
    std::mutex mutex;
    std::map<uint64_t, uint64_t> free; ///< offset -> size
    uint64_t used = 0, total = 0;
};

class AddressSpace {
public:
    static constexpr uint64_t PageSize = 0x1000;

    struct Layout {
        uint64_t space_start = 0, space_size = 0;
        uint64_t code_start = 0, code_size = 0;
        uint64_t heap_start = 0, heap_size = 0;
        uint64_t alias_start = 0, alias_size = 0;
        uint64_t stack_start = 0, stack_size = 0;
        uint64_t kmap_start = 0, kmap_size = 0;
    };

    /// The host side: makes guest pages [va, va+size) show physical memory at `phys` (backing offset) with `perm`.
    class Backend {
    public:
        virtual ~Backend() = default;
        virtual void Map(uint64_t va, uint64_t size, uint64_t phys, uint32_t perm) = 0;
        virtual void Unmap(uint64_t va, uint64_t size) = 0;
        virtual void Protect(uint64_t va, uint64_t size, uint32_t perm) = 0;
        /// Physical pages handed out fresh (heap, stacks, TLS): their contents become zeros, as the console's kernel clears memory
        /// it gives a process (the pool's pages may hold anything: they were used before, by the loader or by the game).
        virtual void Clear(uint64_t phys, uint64_t size) { (void)phys, (void)size; }
    };

    AddressSpace(Layout l, Backend& b, PhysicalAllocator& p) : layout{l}, backend{b}, physical{p} {
        blocks[layout.space_start] = Block{layout.space_size, MemState::Free, MemPerm::None, 0, 0, 0, 0, false};
    }

    const Layout& GetLayout() const { return layout; }

    // ---- queries
    MemoryInfo Query(uint64_t addr) {
        std::scoped_lock lk{mutex};
        if (addr < layout.space_start || addr >= layout.space_start + layout.space_size) {
            const uint64_t end = layout.space_start + layout.space_size;
            if (addr >= end) return {end, ~end + 1, MemState::Inaccessible, 0, 0, 0, 0, 0};
            return {0, layout.space_start, MemState::Inaccessible, 0, 0, 0, 0, 0};
        }
        auto it = Find(addr);
        uint64_t base = it->first, end = it->first + it->second.size;
        // Merge neighbours that look the same to the game.
        for (auto prev = it; prev != blocks.begin();) {
            --prev;
            if (!SameView(prev->second, it->second)) break;
            base = prev->first;
        }
        for (auto next = std::next(it); next != blocks.end() && SameView(next->second, it->second); ++next)
            end = next->first + next->second.size;
        const Block& b = it->second;
        return {base, end - base, b.state, b.attr, b.perm, b.ipc_count, b.device_count, 0};
    }
    /// The state of every page in [addr, addr+size) when it is one state, else nullopt.
    std::optional<uint32_t> StateOf(uint64_t addr, uint64_t size) {
        std::scoped_lock lk{mutex};
        uint32_t state = 0;
        if (!AllMatch(addr, size, [&](const Block& b) { state = b.state; return true; }, true)) return std::nullopt;
        return state;
    }

    // ---- mapping new memory
    /// Fresh zeroed pages at a chosen address (code, data, TLS pages, stacks).
    uint32_t MapNew(uint64_t addr, uint64_t size, uint32_t state, uint32_t perm) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllFree(addr, size)) return MemResult::InvalidCurrentMemory;
        return MapRunsLocked(addr, size, state, perm);
    }
    /// Pages owned by someone else (shared memory), at `phys`.
    uint32_t MapPhysical(uint64_t addr, uint64_t size, uint64_t phys, uint32_t state, uint32_t perm) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllFree(addr, size)) return MemResult::InvalidCurrentMemory;
        backend.Map(addr, size, phys, perm);
        Set(addr, size, Block{size, state, perm, 0, 0, 0, phys, false});
        return MemResult::Success;
    }
    /// Pages the process already had before the runtime took over (its loaded code): recorded and mapped with `perm`.
    uint32_t Import(uint64_t addr, uint64_t size, uint64_t phys, uint32_t state, uint32_t perm, uint32_t attr) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllFree(addr, size)) return MemResult::InvalidCurrentMemory;
        backend.Map(addr, size, phys, perm); // the host view the runtime owns gets them too
        Set(addr, size, Block{size, state, perm, attr, 0, 0, phys, false});
        return MemResult::Success;
    }
    /// Unmaps [addr, addr+size) when every page is in `state` and has no attribute; owned pages are freed.
    uint32_t Unmap(uint64_t addr, uint64_t size, uint32_t state) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllMatch(addr, size, [&](const Block& b) { return b.state == state && b.attr == 0; })) return MemResult::InvalidCurrentMemory;
        ReleaseLocked(addr, size);
        return MemResult::Success;
    }
    /// A free range of `size` in [start, start+region_size), aligned to `align` (TLS pages, mapping addresses).
    std::optional<uint64_t> FindFree(uint64_t start, uint64_t region_size, uint64_t size, uint64_t align = PageSize) {
        std::scoped_lock lk{mutex};
        for (auto it = Find(start); it != blocks.end() && it->first < start + region_size; ++it) {
            if (it->second.state != MemState::Free) continue;
            uint64_t a = std::max(it->first, start);
            a = (a + align - 1) / align * align;
            const uint64_t end = std::min(it->first + it->second.size, start + region_size);
            if (a + size <= end) return a;
        }
        return std::nullopt;
    }

    // ---- heap
    /// SetHeapSize: the heap is [heap_start, heap_start + size), Normal / read-write. Returns the heap's address.
    uint32_t SetHeapSize(uint64_t size, uint64_t* out_addr) {
        std::scoped_lock lk{mutex};
        if (size % 0x200000 || size > layout.heap_size) return MemResult::InvalidSize;
        if (size > heap_size) {
            const uint64_t add = size - heap_size, at = layout.heap_start + heap_size;
            if (!AllFree(at, add)) return MemResult::OutOfMemory;
            if (const uint32_t r = MapRunsLocked(at, add, MemState::Normal, MemPerm::ReadWrite); r) return r;
        } else if (size < heap_size) {
            const uint64_t at = layout.heap_start + size, cut = heap_size - size;
            if (!AllMatch(at, cut, [](const Block& b) { return b.state == MemState::Normal && b.attr == 0; })) return MemResult::InvalidCurrentMemory;
            ReleaseLocked(at, cut);
        }
        heap_size = size;
        *out_addr = layout.heap_start;
        return MemResult::Success;
    }
    uint64_t HeapSize() const { return heap_size; }

    // ---- alias (MapMemory / UnmapMemory)
    uint32_t MapAlias(uint64_t dst, uint64_t src, uint64_t size) {
        std::scoped_lock lk{mutex};
        if (!Aligned(dst, size) || !Aligned(src, size) || !InSpace(dst, size) || !InSpace(src, size)) return MemResult::InvalidAddress;
        if (!InRegion(dst, size, layout.stack_start, layout.stack_size)) return MemResult::InvalidMemoryRegion;
        if (!AllMatch(src, size, [](const Block& b) { return MemState::CanAlias(b.state) && b.perm == MemPerm::ReadWrite && b.attr == 0; }))
            return MemResult::InvalidCurrentMemory;
        if (!AllFree(dst, size)) return MemResult::InvalidCurrentMemory;
        // The destination shows the source's pages, run by run.
        for (auto& [va, b] : Pieces(src, size)) {
            const uint64_t d = dst + (va - src);
            backend.Map(d, b.size, b.phys, MemPerm::ReadWrite);
            Set(d, b.size, Block{b.size, MemState::Stack, MemPerm::ReadWrite, 0, 0, 0, b.phys, false});
        }
        // The source is locked and not accessible.
        backend.Protect(src, size, MemPerm::None);
        Modify(src, size, [](Block& b) {
            b.attr |= MemAttr::Locked;
            b.hidden_perm = b.perm;
            b.perm = MemPerm::None;
        });
        return MemResult::Success;
    }
    uint32_t UnmapAlias(uint64_t dst, uint64_t src, uint64_t size) {
        std::scoped_lock lk{mutex};
        if (!Aligned(dst, size) || !Aligned(src, size) || !InSpace(dst, size) || !InSpace(src, size)) return MemResult::InvalidAddress;
        if (!AllMatch(src, size, [](const Block& b) { return MemState::CanAlias(b.state) && b.attr == MemAttr::Locked; }))
            return MemResult::InvalidCurrentMemory;
        if (!AllMatch(dst, size, [](const Block& b) { return b.state == MemState::Stack && b.attr == 0; })) return MemResult::InvalidCurrentMemory;
        backend.Unmap(dst, size);
        Set(dst, size, Block{size, MemState::Free, MemPerm::None, 0, 0, 0, 0, false});
        backend.Protect(src, size, MemPerm::ReadWrite);
        Modify(src, size, [](Block& b) {
            b.attr &= ~MemAttr::Locked;
            b.perm = b.hidden_perm;
        });
        return MemResult::Success;
    }

    // ---- attributes, permissions, locks
    /// SetMemoryAttribute: mask / value among Uncached and PermissionLocked.
    uint32_t SetAttribute(uint64_t addr, uint64_t size, uint32_t mask, uint32_t value) {
        std::scoped_lock lk{mutex};
        if ((mask | MemAttr::SetMask) != MemAttr::SetMask || (value | mask) != mask) return MemResult::InvalidCombination;
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        const uint32_t ignore = MemAttr::SetMask | MemAttr::DeviceShared;
        if (!AllMatch(addr, size, [&](const Block& b) {
                return (b.attr & ~ignore) == 0 && ((mask & MemAttr::Uncached) == 0 || MemState::CanChangeAttribute(b.state)) &&
                       ((mask & MemAttr::PermissionLocked) == 0 || b.state == MemState::CodeData || b.state == MemState::AliasCodeData);
            }))
            return MemResult::InvalidCurrentMemory;
        Modify(addr, size, [&](Block& b) { b.attr = (b.attr & ~mask) | (value & mask); });
        return MemResult::Success;
    }
    /// SetMemoryPermission on heap memory (read / read-write / none).
    uint32_t SetPermission(uint64_t addr, uint64_t size, uint32_t perm) {
        std::scoped_lock lk{mutex};
        if (perm != MemPerm::None && perm != MemPerm::Read && perm != MemPerm::ReadWrite) return MemResult::InvalidNewMemoryPermission;
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllMatch(addr, size, [](const Block& b) { return MemState::IsData(b.state) && b.attr == 0; })) return MemResult::InvalidCurrentMemory;
        backend.Protect(addr, size, perm);
        Modify(addr, size, [&](Block& b) { b.perm = perm; });
        return MemResult::Success;
    }
    /// The loader's segment protection (the kernel's SetProcessMemoryPermission): code pages become CodeData when made writable.
    uint32_t SetProcessPermission(uint64_t addr, uint64_t size, uint32_t perm) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllMatch(addr, size, [](const Block& b) { return b.state == MemState::Code || b.state == MemState::CodeData; }))
            return MemResult::InvalidCurrentMemory;
        const uint32_t state = (perm & MemPerm::Write) ? MemState::CodeData : MemState::Code;
        backend.Protect(addr, size, perm);
        Modify(addr, size, [&](Block& b) {
            b.perm = perm;
            b.state = state;
        });
        return MemResult::Success;
    }
    /// CreateTransferMemory: the owner's pages are locked and shown with `perm` until UnlockTransfer.
    uint32_t LockTransfer(uint64_t addr, uint64_t size, uint32_t perm) {
        std::scoped_lock lk{mutex};
        if (!Aligned(addr, size) || !InSpace(addr, size)) return MemResult::InvalidAddress;
        if (!AllMatch(addr, size, [](const Block& b) { return MemState::CanTransfer(b.state) && b.perm == MemPerm::ReadWrite && b.attr == 0; }))
            return MemResult::InvalidCurrentMemory;
        backend.Protect(addr, size, perm);
        Modify(addr, size, [&](Block& b) {
            b.attr |= MemAttr::Locked;
            b.hidden_perm = b.perm;
            b.perm = perm;
        });
        return MemResult::Success;
    }
    uint32_t UnlockTransfer(uint64_t addr, uint64_t size) {
        std::scoped_lock lk{mutex};
        if (!AllMatch(addr, size, [](const Block& b) { return (b.attr & MemAttr::Locked) != 0; })) return MemResult::InvalidCurrentMemory;
        backend.Protect(addr, size, MemPerm::ReadWrite);
        Modify(addr, size, [](Block& b) {
            b.attr &= ~MemAttr::Locked;
            b.perm = b.hidden_perm;
        });
        return MemResult::Success;
    }
    /// A device (the GPU driver) maps or unmaps these pages.
    uint32_t LockDevice(uint64_t addr, uint64_t size) {
        std::scoped_lock lk{mutex};
        if (!AllMatch(addr, size, [](const Block& b) { return MemState::CanDeviceMap(b.state); })) return MemResult::InvalidCurrentMemory;
        Modify(addr, size, [](Block& b) {
            ++b.device_count;
            b.attr |= MemAttr::DeviceShared;
        });
        return MemResult::Success;
    }
    uint32_t UnlockDevice(uint64_t addr, uint64_t size) {
        std::scoped_lock lk{mutex};
        if (!AllMatch(addr, size, [](const Block& b) { return b.device_count > 0; })) return MemResult::InvalidCurrentMemory;
        Modify(addr, size, [](Block& b) {
            if (--b.device_count == 0) b.attr &= ~MemAttr::DeviceShared;
        });
        return MemResult::Success;
    }

    // Cortex-A57 EL0 cache operations require a translated, readable line.
    // Hold the authoritative mapping lock through maintenance: a concurrent
    // remap/protection change cannot replace the validated VA. The callback
    // must not re-enter AddressSpace or wait on another guest thread.
    template<class Maintain>
    [[nodiscard]] SystemEventHost::CacheResult MaintainCacheLine(uint64_t address,
                                                                 uint64_t line, Maintain&& maintain) {
        using R=SystemEventHost::CacheResult;
        constexpr auto size=SystemEventHost::CacheLine;
        std::scoped_lock lk{mutex};
        if(line!=(address&~(size-1)))return R::Rejected;
        if(address>=SystemEventHost::Limit||line<layout.space_start||
           size>layout.space_size||line-layout.space_start>layout.space_size-size)
            return R::TranslationFault;
        auto it=Find(line);
        const auto& b=it->second;
        if(b.state==MemState::Free||b.state==MemState::Inaccessible)return R::TranslationFault;
        if(b.state==MemState::Io||b.state==MemState::Kernel)return R::Rejected;
        if(!(b.perm&MemPerm::Read))return R::PermissionFault;
        const auto offset=line-it->first;
        if(size>b.size||offset>b.size-size||b.phys>UINT64_MAX-offset)
            return R::Rejected;
        return maintain(line,b.phys+offset,b.attr,b.device_count)?R::Completed:R::Rejected;
    }
    enum class ExclusiveAccessResult { Completed, TranslationFault, PermissionFault, AlignmentFault, Rejected };
    // Keep the authoritative mapping alive through the complete monitor
    // operation. The callback must not re-enter this address space.
    template<class Access>
    [[nodiscard]] ExclusiveAccessResult WithExclusiveAccess(uint64_t addr, uint32_t size,
                                                             bool write, Access&& access) {
        using R=ExclusiveAccessResult;
        if(size!=1&&size!=2&&size!=4&&size!=8&&size!=16)return R::Rejected;
        if(addr&(size-1))return R::AlignmentFault;
        std::scoped_lock lk{mutex};
        if(addr>=SystemEventHost::Limit||addr<layout.space_start||
           size>layout.space_size||addr-layout.space_start>layout.space_size-size)
            return R::TranslationFault;
        auto it=Find(addr);
        const auto& b=it->second;
        if(b.state==MemState::Free||b.state==MemState::Inaccessible)return R::TranslationFault;
        if(b.state==MemState::Io||b.state==MemState::Kernel)return R::Rejected;
        const auto perm=write?MemPerm::Write:MemPerm::Read;
        if(!(b.perm&perm))return R::PermissionFault;
        const auto offset=addr-it->first;
        if(size>b.size||offset>b.size-size||b.phys>UINT64_MAX-offset)return R::Rejected;
        return access(addr,b.phys+offset,mapping_epoch)?R::Completed:R::Rejected;
    }
    struct ScalarAccess {
        ExclusiveAccessResult result;
        uint64_t fault_address;
    };
    // Slow scalar data callbacks: validate the complete span before any
    // access, including an unaligned span across two differently mapped pages.
    // Keep mapping ownership until the callback completes.
    template<class Access>
    [[nodiscard]] ScalarAccess WithScalarAccess(uint64_t addr, uint32_t size,
                                                bool write, Access&& access) {
        using R=ExclusiveAccessResult;
        if(size!=1&&size!=2&&size!=4&&size!=8)return {R::Rejected,addr};
        std::scoped_lock lk{mutex};
        if(addr>=SystemEventHost::Limit||addr<layout.space_start||
           addr-layout.space_start>=layout.space_size)
            return {R::TranslationFault,addr};
        if(size>SystemEventHost::Limit-addr)
            return {R::TranslationFault,SystemEventHost::Limit};
        if(size>layout.space_size-(addr-layout.space_start))
            return {R::TranslationFault,layout.space_start+layout.space_size};
        const uint64_t end=addr+size;
        const auto perm=write?MemPerm::Write:MemPerm::Read;
        for(uint64_t at=addr;at<end;){
            auto it=Find(at);
            const auto& b=it->second;
            if(b.state==MemState::Free||b.state==MemState::Inaccessible)
                return {R::TranslationFault,at};
            if(b.state==MemState::Io||b.state==MemState::Kernel)
                return {R::Rejected,at};
            if(!(b.perm&perm))return {R::PermissionFault,at};
            at=it->first+b.size;
        }
        return {access(addr)?R::Completed:R::Rejected,addr};
    }
    /// The physical offset behind a guest address (nullopt when not mapped).
    std::optional<uint64_t> PhysicalOf(uint64_t addr) {
        std::scoped_lock lk{mutex};
        if (!InSpace(addr, 1)) return std::nullopt;
        auto it = Find(addr);
        if (it->second.state == MemState::Free || it->second.state == MemState::Inaccessible) return std::nullopt;
        return it->second.phys + (addr - it->first);
    }
    size_t BlockCount() {
        std::scoped_lock lk{mutex};
        return blocks.size();
    }

private:
    struct Block {
        uint64_t size;
        uint32_t state, perm, attr;
        uint32_t ipc_count, device_count;
        uint64_t phys;
        bool owned;              ///< physical pages belong to this mapping (freed on unmap)
        uint32_t hidden_perm = 0; ///< the permission under a lock
    };

    static bool SameView(const Block& a, const Block& b) {
        return a.state == b.state && a.perm == b.perm && a.attr == b.attr && a.ipc_count == b.ipc_count && a.device_count == b.device_count;
    }
    static bool Aligned(uint64_t a, uint64_t s) { return s && a % PageSize == 0 && s % PageSize == 0 && a + s > a; }
    bool InSpace(uint64_t a, uint64_t s) const { return a >= layout.space_start && a + s <= layout.space_start + layout.space_size; }
    static bool InRegion(uint64_t a, uint64_t s, uint64_t start, uint64_t size) { return a >= start && a + s <= start + size; }

    std::map<uint64_t, Block>::iterator Find(uint64_t addr) {
        auto it = blocks.upper_bound(addr);
        return std::prev(it);
    }
    /// Splits so that a block starts at `addr`.
    void SplitAt(uint64_t addr) {
        if (addr >= layout.space_start + layout.space_size) return;
        auto it = Find(addr);
        if (it->first == addr) return;
        Block tail = it->second;
        const uint64_t head = addr - it->first;
        tail.size -= head;
        if (tail.state != MemState::Free) tail.phys += head;
        it->second.size = head;
        blocks.emplace(addr, tail);
    }
    template <typename F>
    bool AllMatch(uint64_t addr, uint64_t size, F&& f, bool same = false) {
        if (!InSpace(addr, size)) return false;
        std::optional<uint32_t> first;
        for (uint64_t at = addr; at < addr + size;) {
            auto it = Find(at);
            if (!f(it->second)) return false;
            if (same) {
                if (first && *first != it->second.state) return false;
                first = it->second.state;
            }
            at = it->first + it->second.size;
        }
        return true;
    }
    bool AllFree(uint64_t addr, uint64_t size) {
        return AllMatch(addr, size, [](const Block& b) { return b.state == MemState::Free; });
    }
    /// The blocks covering [addr, addr+size), cut to the range (after splitting).
    std::vector<std::pair<uint64_t, Block>> Pieces(uint64_t addr, uint64_t size) {
        SplitAt(addr);
        SplitAt(addr + size);
        std::vector<std::pair<uint64_t, Block>> out;
        for (auto it = blocks.find(addr); it != blocks.end() && it->first < addr + size; ++it) out.emplace_back(it->first, it->second);
        return out;
    }
    template <typename F>
    void Modify(uint64_t addr, uint64_t size, F&& f) {
        AdvanceMappingEpoch();
        SplitAt(addr);
        SplitAt(addr + size);
        for (auto it = blocks.find(addr); it != blocks.end() && it->first < addr + size; ++it) f(it->second);
        Coalesce(addr, size);
    }
    /// Replaces [addr, addr+size) with one block (no phys meaning for Free).
    void Set(uint64_t addr, uint64_t size, Block b) {
        AdvanceMappingEpoch();
        SplitAt(addr);
        SplitAt(addr + size);
        for (auto it = blocks.find(addr); it != blocks.end() && it->first < addr + size;) it = blocks.erase(it);
        b.size = size;
        blocks.emplace(addr, b);
        Coalesce(addr, size);
    }
    /// Fresh pages for [addr, addr+size), in as many physical runs as the pool needs.
    uint32_t MapRunsLocked(uint64_t addr, uint64_t size, uint32_t state, uint32_t perm) {
        const auto runs = physical.AllocateRuns(size);
        if (runs.empty()) return MemResult::OutOfMemory;
        uint64_t va = addr;
        for (const auto& [phys, len] : runs) {
            backend.Clear(phys, len);
            backend.Map(va, len, phys, perm);
            Set(va, len, Block{len, state, perm, 0, 0, 0, phys, true});
            va += len;
        }
        return MemResult::Success;
    }
    void ReleaseLocked(uint64_t addr, uint64_t size) {
        for (auto& [va, b] : Pieces(addr, size))
            if (b.owned) physical.Free(b.phys, b.size);
        backend.Unmap(addr, size);
        Set(addr, size, Block{size, MemState::Free, MemPerm::None, 0, 0, 0, 0, false});
    }
    /// Joins neighbouring blocks with the same properties and contiguous pages (free blocks always join).
    void Coalesce(uint64_t addr, uint64_t size) {
        auto it = Find(addr);
        if (it != blocks.begin()) --it;
        while (it != blocks.end()) {
            auto next = std::next(it);
            if (next == blocks.end()) break;
            Block& a = it->second;
            const Block& b = next->second;
            const bool join = SameView(a, b) && a.owned == b.owned && a.hidden_perm == b.hidden_perm &&
                              (a.state == MemState::Free || a.phys + a.size == b.phys);
            if (join) {
                a.size += b.size;
                blocks.erase(next);
                continue;
            }
            if (next->first > addr + size) break;
            it = next;
        }
    }

    // Conservative process-wide mapping epoch; changes are rare relative to
    // ordinary loads/stores. Saturation permanently invalidates reservations.
    void AdvanceMappingEpoch() { if(mapping_epoch!=UINT64_MAX)++mapping_epoch; }
    uint64_t mapping_epoch=1;
    Layout layout;
    Backend& backend;
    PhysicalAllocator& physical;
    std::mutex mutex;
    std::map<uint64_t, Block> blocks;
    uint64_t heap_size = 0;
};

} // namespace KartRuntime
