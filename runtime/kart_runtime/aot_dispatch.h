// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <array>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>
#include <string_view>

namespace KartRuntime {

// Host-neutral dispatch boundary for already loaded, ABI-validated AOT modules.
// A native-library owner must keep callbacks alive until all guest threads join.
// One startup writer, concurrent readers permitted: publish only after all
// entries are validated. Never configure with multiple writers or destroy in use.
// This is not a library loader, ABI negotiation, relocation or fault handler.
class AotDispatch final {
public:
    using Block = void (*)(void*);
    using Lookup = Block (*)(uint64_t);
    static constexpr unsigned MaxModules = 13; // rtld, main, subsdk0..9, sdk
    using ModuleMask = uint16_t;
    static constexpr ModuleMask AllModules = (1u << MaxModules) - 1u;

    static constexpr unsigned SlotForName(std::string_view name) noexcept {
        if (name == "rtld") return 0;
        if (name == "main") return 1;
        if (name == "sdk") return 12;
        if (name.size() == 7 && name.starts_with("subsdk") && name[6] >= '0' && name[6] <= '9')
            return 2 + static_cast<unsigned>(name[6] - '0');
        return MaxModules;
    }

    struct Module {
        unsigned slot; // NSO identity: rtld=0, main=1, subsdk0..9=2..11, sdk=12
        uint64_t code_begin;
        uint64_t code_size;
        Lookup lookup;
        Block slice;
        const Block* index = nullptr; // optional absolute-PC dense index; owner retains storage
        uint64_t index_lo = 0, index_hi = 0; // inclusive endpoints
        bool cross_module = false; // existing XM1 policy; only indexed blocks may enter directly
    };

    enum class Setup {
        Ready, AlreadyReady, BadExpectedSet, WrongModuleSet, InvalidSlot,
        DuplicateSlot, InvalidRange, Overlap, MissingCallback, InvalidIndex
    };
    enum class Status { Found, NotReady, NullTarget, Misaligned, OutsideCode, MissingBlock };

    struct Result {
        Status status;
        Block block;
        Block slice;
        bool cross_module = false;
    };

    AotDispatch() = default;
    AotDispatch(const AotDispatch&) = delete;
    AotDispatch& operator=(const AotDispatch&) = delete;

    // expected must come from trusted content metadata, never the discovered
    // module filenames. A rejected configuration changes no published state.
    [[nodiscard]] Setup Configure(ModuleMask expected, std::span<const Module> modules) noexcept {
        if (ready_.load(std::memory_order_acquire)) return Setup::AlreadyReady;
        if (expected == 0 || (expected & ~AllModules) != 0 ||
            (expected & (1u << 1)) == 0) return Setup::BadExpectedSet;
        if (modules.empty() || modules.size() > MaxModules) return Setup::WrongModuleSet;

        std::array<Entry, MaxModules> candidate{};
        ModuleMask seen = 0;
        size_t count = 0;
        for (const Module& m : modules) {
            if (m.slot >= MaxModules) return Setup::InvalidSlot;
            const auto bit = static_cast<ModuleMask>(1u << m.slot);
            if (seen & bit) return Setup::DuplicateSlot;
            if (!(expected & bit)) return Setup::WrongModuleSet;
            if (!m.lookup || !m.slice) return Setup::MissingCallback;
            if (m.code_begin == 0 || m.code_size == 0 ||
                (m.code_begin & 3u) || (m.code_size & 3u) ||
                m.code_size > std::numeric_limits<uint64_t>::max() - m.code_begin) {
                return Setup::InvalidRange;
            }
            const auto end = m.code_begin + m.code_size;
            if (m.index && (m.index_lo < m.code_begin || m.index_hi >= end ||
                           m.index_lo > m.index_hi || (m.index_lo & 3) || (m.index_hi & 3)))
                return Setup::InvalidIndex;
            if (!m.index && (m.index_lo || m.index_hi || m.cross_module))
                return Setup::InvalidIndex;
            const Entry entry{m.code_begin, m.code_size, m.lookup, m.slice,
                              m.index, m.index_lo, m.index_hi - m.index_lo, m.cross_module};
            // Startup only: insertion sort for a small fixed array; no heap.
            size_t i = count;
            while (i && candidate[i - 1].begin > entry.begin) {
                candidate[i] = candidate[i - 1];
                --i;
            }
            candidate[i] = entry;
            ++count;
            seen |= bit;
        }
        if (seen != expected) return Setup::WrongModuleSet;
        for (size_t i = 1; i < count; ++i) {
            if (candidate[i - 1].size > candidate[i].begin - candidate[i - 1].begin)
                return Setup::Overlap;
        }
        entries_ = candidate;
        count_ = count;
        ready_.store(true, std::memory_order_release);
        return Setup::Ready;
    }

    // At most one module callback for a valid range, no allocation, locks,
    // mutation, logging, guest decoding or fallback. Callbacks themselves must
    // be thread-safe. The adapter must turn any non-Found result into a fault
    // or stop; it must never silently skip an instruction or call a null block.
    [[nodiscard]] Result Resolve(uint64_t pc, bool use_index = true) const {
        if (!ready_.load(std::memory_order_acquire)) return {Status::NotReady, nullptr, nullptr};
        if (!pc) return {Status::NullTarget, nullptr, nullptr};
        if (pc & 3u) return {Status::Misaligned, nullptr, nullptr};
        const Entry* selected = nullptr;
        if (count_ == 4) {
            // Common four-module layout: count starts at or below the PC
            // without a search branch, then check the exact range for holes.
            const size_t i = static_cast<size_t>(pc >= entries_[1].begin)
                + static_cast<size_t>(pc >= entries_[2].begin)
                + static_cast<size_t>(pc >= entries_[3].begin);
            const Entry& e = entries_[i];
            // Start + size cannot overflow (Configure). A PC below begin
            // wraps to an offset outside that validated size.
            if (pc - e.begin < e.size) selected = &e;
        } else if (count_ == 1) {
            const Entry& e = entries_[0];
            if (pc - e.begin < e.size) selected = &e;
        } else {
            size_t lo = 0, hi = count_;
            while (lo < hi) {
                const size_t mid = lo + (hi - lo) / 2;
                const Entry& e = entries_[mid];
                if (pc < e.begin) hi = mid;
                else if (pc - e.begin >= e.size) lo = mid + 1;
                else { selected = &e; break; }
            }
        }
        if (!selected) return {Status::OutsideCode, nullptr, nullptr};
        const Entry& e = *selected;
        if (use_index && e.index) {
            const uint64_t offset = pc - e.index_lo;
            if (offset <= e.index_span) {
                if (const Block indexed = e.index[offset >> 2])
                    return {Status::Found, indexed, e.slice, e.cross_module};
            }
        }
        const Block block = e.lookup(pc);
        if (!block) return {Status::MissingBlock, nullptr, nullptr};
        return {Status::Found, block, e.slice};
    }

private:
    struct Entry {
        uint64_t begin, size; Lookup lookup; Block slice;
        const Block* index;
        uint64_t index_lo, index_span;
        bool cross_module;
    };
    std::array<Entry, MaxModules> entries_{};
    size_t count_ = 0;
    static_assert(std::atomic<bool>::is_always_lock_free);
    std::atomic<bool> ready_{false};
};
} // namespace KartRuntime
