// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <cstddef>
#include <cstdint>
#include <type_traits>

namespace KartRuntime {
// ABI 6 hosted prefix. The emitted C context also has a standalone-only tail;
// hosted generated code must not access that tail. Never insert fields here.
struct GuestContextView {
    std::uint64_t x[32], pc;
    std::uint8_t n, z, c, v;
    std::uint8_t* mem;
    std::uint64_t mem_size, mem_base_vaddr;
    int halted;
    std::uint64_t pending_svc, vreg[32][2], tpidr_el0;
    const void* host_mem;
    std::uint64_t tpidrro_el0, fpcr, fpsr;
    int chain_budget;
    std::uint32_t fm_reserved;
    const std::uint8_t* fm_table;
    std::uint64_t fm_limit;
};
struct RecompHostMem {
    void* user;
    std::uint64_t (*load)(void*, std::uint64_t, std::uint32_t);
    void (*store)(void*, std::uint64_t, std::uint32_t, std::uint64_t);
    std::uint64_t (*excl_load)(void*, std::uint64_t, std::uint32_t);
    std::uint32_t (*excl_store)(void*, std::uint64_t, std::uint32_t, std::uint64_t);
    void (*clear_excl)(void*);
    std::uint64_t (*read_cntpct)(void*);
    void (*excl_load_pair)(void*, std::uint64_t, std::uint32_t, std::uint64_t*, std::uint64_t*);
    std::uint32_t (*excl_store_pair)(void*, std::uint64_t, std::uint32_t, std::uint64_t, std::uint64_t);
    const void* page_entries;
    std::uint64_t page_entry_stride, page_bits, pointer_mask, address_space_max;
    const std::uint64_t* guard_generation;
};
static_assert(std::is_standard_layout_v<GuestContextView> && std::is_trivially_copyable_v<GuestContextView>);
static_assert(std::is_standard_layout_v<RecompHostMem> && std::is_trivially_copyable_v<RecompHostMem>);
static_assert(sizeof(void*) == 8 && sizeof(int) == 4);
#define KART_ABI6_PIN(type, field, offset) static_assert(offsetof(type, field) == offset)
KART_ABI6_PIN(GuestContextView,x,0);
KART_ABI6_PIN(GuestContextView,pc,256);
KART_ABI6_PIN(GuestContextView,n,264);
KART_ABI6_PIN(GuestContextView,z,265);
KART_ABI6_PIN(GuestContextView,c,266);
KART_ABI6_PIN(GuestContextView,v,267);
KART_ABI6_PIN(GuestContextView,mem,272);
KART_ABI6_PIN(GuestContextView,mem_size,280);
KART_ABI6_PIN(GuestContextView,mem_base_vaddr,288);
KART_ABI6_PIN(GuestContextView,halted,296);
KART_ABI6_PIN(GuestContextView,pending_svc,304);
KART_ABI6_PIN(GuestContextView,vreg,312);
KART_ABI6_PIN(GuestContextView,tpidr_el0,824);
KART_ABI6_PIN(GuestContextView,host_mem,832);
KART_ABI6_PIN(GuestContextView,tpidrro_el0,840);
KART_ABI6_PIN(GuestContextView,fpcr,848);
KART_ABI6_PIN(GuestContextView,fpsr,856);
KART_ABI6_PIN(GuestContextView,chain_budget,864);
KART_ABI6_PIN(GuestContextView,fm_reserved,868);
KART_ABI6_PIN(GuestContextView,fm_table,872);
KART_ABI6_PIN(GuestContextView,fm_limit,880);
static_assert(sizeof(GuestContextView) == 888);
KART_ABI6_PIN(RecompHostMem,user,0);
KART_ABI6_PIN(RecompHostMem,load,8);
KART_ABI6_PIN(RecompHostMem,store,16);
KART_ABI6_PIN(RecompHostMem,excl_load,24);
KART_ABI6_PIN(RecompHostMem,excl_store,32);
KART_ABI6_PIN(RecompHostMem,clear_excl,40);
KART_ABI6_PIN(RecompHostMem,read_cntpct,48);
KART_ABI6_PIN(RecompHostMem,excl_load_pair,56);
KART_ABI6_PIN(RecompHostMem,excl_store_pair,64);
KART_ABI6_PIN(RecompHostMem,page_entries,72);
KART_ABI6_PIN(RecompHostMem,page_entry_stride,80);
KART_ABI6_PIN(RecompHostMem,page_bits,88);
KART_ABI6_PIN(RecompHostMem,pointer_mask,96);
KART_ABI6_PIN(RecompHostMem,address_space_max,104);
KART_ABI6_PIN(RecompHostMem,guard_generation,112);
static_assert(sizeof(RecompHostMem) == 120);
#undef KART_ABI6_PIN
} // namespace KartRuntime
