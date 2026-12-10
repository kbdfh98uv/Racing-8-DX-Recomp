// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/address_space.h: the kernel's rules for a process's memory as a game uses them, with a fake host
// mapping that keeps a page table over real bytes (so aliases are checked by reading the same data at two addresses).
#include "../address_space.h"

#include <cassert>
#include <cstdio>
#include <cstring>
#include <unordered_map>

using namespace KartRuntime;

namespace {

constexpr uint64_t Page = AddressSpace::PageSize;

class FakeBackend final : public AddressSpace::Backend {
public:
    explicit FakeBackend(size_t backing_size) : backing(backing_size) {}
    void Map(uint64_t va, uint64_t size, uint64_t phys, uint32_t perm) override {
        for (uint64_t o = 0; o < size; o += Page) pages[(va + o) / Page] = {phys + o, perm};
    }
    void Unmap(uint64_t va, uint64_t size) override {
        for (uint64_t o = 0; o < size; o += Page) pages.erase((va + o) / Page);
    }
    void Protect(uint64_t va, uint64_t size, uint32_t perm) override {
        for (uint64_t o = 0; o < size; o += Page) pages.at((va + o) / Page).perm = perm;
    }
    bool Write(uint64_t va, const void* data, size_t n) {
        const auto it = pages.find(va / Page);
        if (it == pages.end() || !(it->second.perm & MemPerm::Write)) return false;
        std::memcpy(backing.data() + it->second.phys + va % Page, data, n);
        return true;
    }
    bool Read(uint64_t va, void* data, size_t n) {
        const auto it = pages.find(va / Page);
        if (it == pages.end() || !(it->second.perm & MemPerm::Read)) return false;
        std::memcpy(data, backing.data() + it->second.phys + va % Page, n);
        return true;
    }
    struct P {
        uint64_t phys;
        uint32_t perm;
    };
    std::vector<uint8_t> backing;
    std::unordered_map<uint64_t, P> pages;
};

AddressSpace::Layout GameLayout() {
    AddressSpace::Layout l;
    l.space_start = 0;
    l.space_size = 0x80'0000'0000;
    l.code_start = 0x800'0000;
    l.code_size = 0x7f'f800'0000;
    l.heap_start = 0x21'0360'0000;
    l.heap_size = 0x2'0000'0000;
    l.alias_start = 0x11'0360'0000;
    l.alias_size = 0x10'0000'0000;
    l.stack_start = 0x10'8360'0000;
    l.stack_size = 0x8000'0000;
    l.kmap_start = 0x8360'0000;
    l.kmap_size = 0x10'0000'0000;
    return l;
}

} // namespace

int main() {
    FakeBackend host(64 << 20);
    PhysicalAllocator phys(0, 64 << 20);
    AddressSpace as(GameLayout(), host, phys);

    // Empty space: one free block, the rest inaccessible.
    auto info = as.Query(0x1234000);
    assert(info.state == MemState::Free && info.base_address == 0 && info.size == 0x80'0000'0000);
    info = as.Query(0x80'0000'0000);
    assert(info.state == MemState::Inaccessible && info.base_address == 0x80'0000'0000 && info.base_address + info.size == 0);

    // A64 maintenance uses the authoritative map and checks the original
    // address, permissions and exact aligned line before the host callback.
    using Cache=SystemEventHost::CacheResult;
    unsigned cache_calls=0;
    auto maintain=[&](uint64_t va,uint64_t,uint32_t,uint32_t){
        ++cache_calls;assert(va==0x8000'0040);return true;
    };
    assert(as.MaintainCacheLine(0x8000'0043,0x8000'0040,maintain)==Cache::TranslationFault);
    assert(as.MaintainCacheLine(UINT64_MAX,UINT64_MAX&~uint64_t{63},maintain)==Cache::TranslationFault);
    assert(as.MaintainCacheLine(0x8000'0043,0x8000'0000,maintain)==Cache::Rejected);
    assert(!cache_calls);

    // Code: text R-X, data RW (as the loader maps a module).
    assert(as.MapNew(0x8000'0000, 0x10000, MemState::Code, MemPerm::ReadExecute) == 0);
    assert(as.MapNew(0x8001'0000, 0x4000, MemState::CodeData, MemPerm::ReadWrite) == 0);
    info = as.Query(0x8000'8000);
    assert(info.base_address == 0x8000'0000 && info.size == 0x10000 && info.state == MemState::Code && info.permission == MemPerm::ReadExecute);
    assert(as.MapNew(0x8000'f000, 0x2000, MemState::Code, MemPerm::Read) == MemResult::InvalidCurrentMemory); // overlap
    assert(as.MaintainCacheLine(0x8000'0043,0x8000'0040,maintain)==Cache::Completed);
    assert(cache_calls==1);
    assert(as.MaintainCacheLine(0x8000'0043,0x8000'0040,[](auto...){return false;})==Cache::Rejected);
    using X=AddressSpace::ExclusiveAccessResult;
    const auto expected_physical=as.PhysicalOf(0x8000'0040);
    assert(expected_physical);
    unsigned exclusive_calls=0;
    uint64_t epoch=0;
    auto exclusive=[&](uint64_t va,uint64_t pa,uint64_t current_epoch){
        ++exclusive_calls;assert(va==0x8000'0040&&pa==*expected_physical);epoch=current_epoch;return true;
    };
    assert(as.WithExclusiveAccess(0x8000'0041,8,false,exclusive)==X::AlignmentFault);
    assert(as.WithExclusiveAccess(0x8000'0040,3,false,exclusive)==X::Rejected);
    assert(as.WithExclusiveAccess(UINT64_C(1)<<39,8,false,exclusive)==X::TranslationFault);
    assert(as.WithExclusiveAccess(0x9000'0000,8,false,exclusive)==X::TranslationFault);
    assert(as.WithExclusiveAccess(0x8000'0040,8,true,exclusive)==X::PermissionFault);
    assert(!exclusive_calls);
    assert(as.WithExclusiveAccess(0x8000'0040,8,false,exclusive)==X::Completed);
    assert(exclusive_calls==1&&epoch);
    const auto old_epoch=epoch;
    // Permission ABA must invalidate an outstanding reservation even if VA,
    // PA and permission have all returned to their original values.
    assert(as.SetProcessPermission(0x8000'0000,0x10000,MemPerm::Read)==0);
    assert(as.SetProcessPermission(0x8000'0000,0x10000,MemPerm::ReadExecute)==0);
    assert(as.WithExclusiveAccess(0x8000'0040,8,false,exclusive)==X::Completed);
    assert(epoch>old_epoch&&exclusive_calls==2);
    assert(as.WithExclusiveAccess(0x8001'0000,8,true,[](auto...){return true;})==X::Completed);
    assert(as.WithExclusiveAccess(0x8001'0000,8,true,[](auto...){return false;})==X::Rejected);
    unsigned scalar_calls=0;
    auto scalar=[&](uint64_t va){++scalar_calls;assert(va==0x8000'ffff);return true;};
    assert(as.WithScalarAccess(0x8000'ffff,2,false,scalar).result==X::Completed);
    assert(scalar_calls==1);
    auto rejected=as.WithScalarAccess(0x8000'ffff,2,true,scalar);
    assert(rejected.result==X::PermissionFault&&rejected.fault_address==0x8000'ffff);
    rejected=as.WithScalarAccess(0x8001'3fff,2,true,scalar);
    assert(rejected.result==X::TranslationFault&&rejected.fault_address==0x8001'4000);
    assert(as.WithScalarAccess(UINT64_MAX,8,false,scalar).result==X::TranslationFault);
    assert(as.WithScalarAccess(0x8001'0000,3,true,scalar).result==X::Rejected);
    assert(scalar_calls==1);
    assert(as.WithScalarAccess(0x8001'0001,8,true,[](uint64_t){return true;}).result==X::Completed);
    assert(as.WithScalarAccess(0x8001'0000,8,true,[](uint64_t){return false;}).result==X::Rejected);
    std::printf("code: mapped, queried, overlap refused\n");

    // Heap: grows and shrinks in 2 MiB steps.
    uint64_t heap = 0;
    assert(as.SetHeapSize(0x10'0000, &heap) == MemResult::InvalidSize);
    assert(as.SetHeapSize(0x40'0000, &heap) == 0 && heap == 0x21'0360'0000);
    assert(host.Write(heap + 0x123, "abc", 3));
    assert(as.SetHeapSize(0x80'0000, &heap) == 0);
    info = as.Query(heap + 0x50'0000);
    assert(info.state == MemState::Normal && info.base_address == heap && info.size == 0x80'0000); // the two steps look like one
    char got[4]{};
    assert(host.Read(heap + 0x123, got, 3) && std::memcmp(got, "abc", 3) == 0);
    assert(as.SetHeapSize(0x20'0000, &heap) == 0);
    assert(as.Query(heap + 0x20'0000).state == MemState::Free);
    assert(phys.Used() == 0x10000 + 0x4000 + 0x20'0000);
    std::printf("heap: grow, shrink, contents kept, pages freed\n");

    // Alias (thread stacks): the source is locked and hidden, the destination shows the same bytes.
    const uint64_t stack = 0x10'8360'0000;
    assert(as.MapAlias(0x9000'0000, heap, 0x4000) == MemResult::InvalidMemoryRegion); // destination outside the stack region
    assert(as.MapAlias(stack, heap, 0x4000) == 0);
    info = as.Query(heap);
    assert(info.attribute == MemAttr::Locked && info.permission == MemPerm::None && info.size == 0x4000);
    assert(!host.Read(heap + 0x123, got, 3));
    assert(host.Read(stack + 0x123, got, 3) && std::memcmp(got, "abc", 3) == 0);
    assert(as.Query(stack).state == MemState::Stack);
    const auto stack_physical=as.PhysicalOf(stack+0x100);
    assert(stack_physical&&stack_physical==as.PhysicalOf(heap+0x100));
    unsigned alias_calls=0;
    auto alias_maintenance=[&](uint64_t va,uint64_t pa,uint32_t,uint32_t){
        ++alias_calls;assert(va==stack+0x100&&pa==*stack_physical);return true;
    };
    assert(as.MaintainCacheLine(heap+0x123,heap+0x100,alias_maintenance)==Cache::PermissionFault);
    assert(as.MaintainCacheLine(stack+0x123,stack+0x100,alias_maintenance)==Cache::Completed);
    assert(alias_calls==1);

    assert(as.MapAlias(stack + 0x10000, heap, 0x4000) == MemResult::InvalidCurrentMemory); // already locked
    assert(as.Unmap(heap, 0x4000, MemState::Normal) == MemResult::InvalidCurrentMemory);     // locked memory stays
    assert(as.UnmapAlias(stack, heap, 0x4000) == 0);
    assert(as.Query(stack).state == MemState::Free && as.Query(heap).attribute == 0 && as.Query(heap).permission == MemPerm::ReadWrite);
    assert(host.Read(heap + 0x123, got, 3));
    info = as.Query(heap);
    assert(info.size == 0x20'0000); // whole again
    std::printf("alias: lock, hide, share, refuse, undo\n");

    // Attributes (the GPU driver marks memory uncached).
    assert(as.SetAttribute(heap, 0x10000, MemAttr::Uncached, MemAttr::Uncached) == 0);
    assert(as.Query(heap).attribute == MemAttr::Uncached && as.Query(heap).size == 0x10000);
    assert(as.SetAttribute(heap, 0x10000, MemAttr::Uncached, 0) == 0);
    assert(as.Query(heap).attribute == 0 && as.Query(heap).size == 0x20'0000);
    assert(as.SetAttribute(0x8000'0000, Page, MemAttr::Uncached, MemAttr::Uncached) == MemResult::InvalidCurrentMemory); // code
    assert(as.SetAttribute(heap, Page, MemAttr::Locked, MemAttr::Locked) == MemResult::InvalidCombination);
    assert(as.SetAttribute(0x8001'0000, Page, MemAttr::PermissionLocked, MemAttr::PermissionLocked) == 0);
    std::printf("attributes: uncached on data, refused on code, bad masks\n");

    // Transfer memory (audio work buffer) and device locks (GPU driver).
    assert(as.LockTransfer(heap + 0x10000, 0x10000, MemPerm::None) == 0);
    assert(as.Query(heap + 0x10000).attribute == MemAttr::Locked && !host.Write(heap + 0x10000, "x", 1));
    assert(as.UnlockTransfer(heap + 0x10000, 0x10000) == 0 && host.Write(heap + 0x10000, "x", 1));
    assert(as.LockDevice(heap, 0x8000) == 0 && as.LockDevice(heap, 0x4000) == 0);
    info = as.Query(heap);
    assert(info.device_count == 2 && info.size == 0x4000 && (info.attribute & MemAttr::DeviceShared));
    assert(as.UnlockDevice(heap, 0x4000) == 0 && as.UnlockDevice(heap, 0x8000) == 0);
    assert(as.Query(heap).device_count == 0 && as.Query(heap).size == 0x20'0000);
    std::printf("transfer and device locks\n");

    // Shared memory: pages owned elsewhere, mapped and unmapped without freeing them.
    const auto shared = *phys.Allocate(0x40000);
    const uint64_t used = phys.Used();
    const auto where = as.FindFree(GameLayout().alias_start, GameLayout().alias_size, 0x40000);
    assert(where && as.MapPhysical(*where, 0x40000, shared, MemState::Shared, MemPerm::Read) == 0);
    assert(as.Query(*where).state == MemState::Shared && as.PhysicalOf(*where + 0x1234) == shared + 0x1234);
    assert(as.Unmap(*where, 0x40000, MemState::Normal) == MemResult::InvalidCurrentMemory);
    assert(as.Unmap(*where, 0x40000, MemState::Shared) == 0 && phys.Used() == used);
    std::printf("shared memory\n");

    // Everything unmapped: back to one free block, no pages in use but the shared one.
    assert(as.SetHeapSize(0, &heap) == 0);
    assert(as.Unmap(0x8000'0000, 0x10000, MemState::Code) == 0);
    assert(as.Unmap(0x8001'0000, 0x4000, MemState::CodeData) == MemResult::InvalidCurrentMemory); // permission-locked
    assert(as.SetAttribute(0x8001'0000, Page, MemAttr::PermissionLocked, 0) == 0);
    assert(as.Unmap(0x8001'0000, 0x4000, MemState::CodeData) == 0);
    assert(as.BlockCount() == 1 && phys.Used() == 0x40000 && host.pages.empty());
    // A heap larger than any single free run: built from several runs, read back across the seam.
    {
        FakeBackend host2(16 << 20);
        PhysicalAllocator pool;
        pool.AddRange(0, 4 << 20);
        pool.AddRange(8 << 20, 4 << 20);
        AddressSpace as2(GameLayout(), host2, pool);
        uint64_t h = 0;
        assert(as2.SetHeapSize(6 << 20, &h) == 0 && pool.Used() == (6u << 20));
        assert(host2.Write(h + (4 << 20) - 2, "se", 2) && host2.Write(h + (4 << 20), "am", 2)); // the helper copies within one page
        char buf[5]{};
        assert(host2.Read(h + (4 << 20) - 2, buf, 2) && host2.Read(h + (4 << 20), buf + 2, 2) && std::memcmp(buf, "seam", 4) == 0);
        assert(as2.Query(h).size == (6u << 20)); // one heap to the game
        assert(as2.SetHeapSize(10 << 20, &h) == MemResult::OutOfMemory);
        assert(as2.SetHeapSize(0, &h) == 0 && pool.Used() == 0);
    }
    std::printf("heap from several physical runs\n");
    std::printf("address_space: all tests passed\n");
    return 0;
}
