// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime: bounded, generation-checked handle table.
//
// Handle layout (bit 29 and bit 31 reserved, bit 30 is HandleBit in native mode or 0 in plain-handle mode):
//
//   bit 30       handle_bit (HandleBit = 1<<30 in native mode, 0 in plain-handle mode for SDK lock words)
//   bits 15..28  generation (1..GenMax, never 0)
//   bits 0..14   index + 1 (0 = invalid)
//
// Capacity is fixed at construction: slots are preallocated, the table never grows, and exhaustion is reported as an
// explicit failure (no allocation on the Add path beyond the object itself). A slot's generation advances on every Close, so
// a recently closed handle no longer matches a reused slot. After a full generation cycle,
// a very old handle can alias again; this is not an unlimited stale-handle guarantee.
//
// Standard library only (tests: tests/test_handle_table.cpp).
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <vector>

namespace KartRuntime {

template <typename T>
class HandleTable {
public:
    static constexpr uint32_t HandleBit = 1u << 30;
    static constexpr uint32_t ReservedMask = 0xE0000000u; // bits 29, 30, 31
    static constexpr uint32_t IndexBits = 15;
    static constexpr uint32_t IndexMask = (1u << IndexBits) - 1;
    static constexpr uint32_t GenMask = (1u << 14) - 1;
    static constexpr uint32_t MaxCapacity = IndexMask - 1; // index + 1 must fit in IndexBits

    explicit HandleTable(uint32_t capacity, uint32_t initial_handle_bit = HandleBit)
        : slots(capacity > MaxCapacity ? MaxCapacity : capacity),
          handle_bit(initial_handle_bit == HandleBit ? HandleBit : 0u) {
        free_list.reserve(slots.size());
        ResetFreeList();
    }

    HandleTable(const HandleTable&) = delete;
    HandleTable& operator=(const HandleTable&) = delete;

    /// Switches to plain-handle mode (bit 30 clear) for standalone GameKernel where SDK lock words use bit 30 as waiters flag.
    /// Fails (returns false) if any handle is currently live, preventing silent handle invalidation.
    bool SetPlainHandles() {
        std::scoped_lock lk{mutex};
        if (free_list.size() != slots.size()) return false;
        handle_bit = 0;
        return true;
    }

    uint32_t HandleBitValue() const {
        std::scoped_lock lk{mutex};
        return handle_bit;
    }

    bool OwnsFormat(uint32_t handle) const {
        if (handle == 0) return false;
        std::scoped_lock lk{mutex};
        return (handle & ReservedMask) == handle_bit;
    }

    /// A handle for `obj`, or nullopt when `obj` is null or every slot is in use.
    std::optional<uint32_t> Add(std::shared_ptr<T> obj) {
        if (!obj) return std::nullopt;
        std::scoped_lock lk{mutex};
        if (free_list.empty()) return std::nullopt;
        const uint32_t index = free_list.back();
        free_list.pop_back();
        slots[index].obj = std::move(obj);
        return Encode(index, slots[index].generation);
    }

    /// The object behind `handle`, or nullptr when the handle is malformed, closed, or from an earlier generation of its slot.
    std::shared_ptr<T> Get(uint32_t handle) const {
        std::scoped_lock lk{mutex};
        const Slot* s = Find(handle);
        return s ? s->obj : nullptr;
    }

    /// Closes `handle`. The object is released after the lock is dropped. False when the handle does not refer to a live object.
    bool Close(uint32_t handle) {
        std::shared_ptr<T> dropped;
        {
            std::scoped_lock lk{mutex};
            if (!Find(handle)) return false;
            const uint32_t index = IndexOf(handle) - 1;
            dropped = std::move(slots[index].obj);
            slots[index].generation = NextGeneration(slots[index].generation);
            free_list.push_back(index);
        }
        return true;
    }

    /// Closes every live handle (the process is gone). All currently live handles become invalid (subject to eventual generation wrap).
    void CloseAll() {
        std::vector<std::shared_ptr<T>> dropped;
        {
            std::scoped_lock lk{mutex};
            dropped.reserve(slots.size());
            for (Slot& s : slots) {
                if (s.obj) dropped.push_back(std::move(s.obj));
                s.generation = NextGeneration(s.generation);
            }
            ResetFreeList();
        }
    }

    size_t Size() const {
        std::scoped_lock lk{mutex};
        return slots.size() - free_list.size();
    }

    size_t Capacity() const { return slots.size(); }

private:
    struct Slot {
        std::shared_ptr<T> obj;
        uint32_t generation = 1;
    };

    uint32_t Encode(uint32_t index, uint32_t generation) const {
        return handle_bit | (generation << IndexBits) | (index + 1);
    }

    static uint32_t NextGeneration(uint32_t g) {
        g = (g + 1) & GenMask;
        return g == 0 ? 1 : g;
    }

    /// The index field of a handle: index + 1 (0 = none). Callers subtract one for a slot.
    uint32_t IndexOf(uint32_t handle) const { return handle & IndexMask; }

    /// Slot for a live, current-generation handle; nullptr otherwise. Caller holds `mutex`.
    const Slot* Find(uint32_t handle) const {
        if ((handle & ReservedMask) != handle_bit) return nullptr;
        const uint32_t index_plus_one = IndexOf(handle);
        if (index_plus_one == 0 || index_plus_one > slots.size()) return nullptr;
        const Slot& s = slots[index_plus_one - 1];
        if (!s.obj) return nullptr;
        if (((handle >> IndexBits) & GenMask) != s.generation) return nullptr;
        return &s;
    }

    Slot* Find(uint32_t handle) {
        return const_cast<Slot*>(static_cast<const HandleTable*>(this)->Find(handle));
    }

    void ResetFreeList() {
        free_list.clear();
        for (uint32_t i = static_cast<uint32_t>(slots.size()); i-- > 0;) free_list.push_back(i);
    }

    mutable std::mutex mutex;
    std::vector<Slot> slots;
    std::vector<uint32_t> free_list;
    uint32_t handle_bit = HandleBit;
};

} // namespace KartRuntime
