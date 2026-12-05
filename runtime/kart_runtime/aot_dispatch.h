// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>

namespace KartRuntime {

// Host-neutral dispatch boundary for already loaded, ABI-validated AOT modules.
// A native-library owner must keep callbacks alive until all guest threads join.
// Configure once on the startup thread, then publish via normal thread
// synchronization. Never configure concurrently with Resolve or destroy in use.
// This is not a library loader, ABI negotiation, relocation or fault handler.
class AotDispatch final {
public:
    using Block = void (*)(void*);
    using Lookup = Block (*)(uint64_t);
    static constexpr unsigned MaxModules = 13; // rtld, main, subsdk0..9, sdk
    using ModuleMask = uint16_t;
    static constexpr ModuleMask AllModules = (1u << MaxModules) - 1u;

    struct Module {
        unsigned slot; // NSO identity: rtld=0, main=1, subsdk0..9=2..11, sdk=12
        uint64_t code_begin;
        uint64_t code_size;
        Lookup lookup;
        Block slice;
    };

    enum class Setup {
        Ready, AlreadyReady, BadExpectedSet, WrongModuleSet, InvalidSlot,
        DuplicateSlot, InvalidRange, Overlap, MissingCallback
    };
    enum class Status { Found, NotReady, NullTarget, Misaligned, OutsideCode, MissingBlock };

    struct Result {
        Status status;
        Block block;
        Block slice;
    };

    AotDispatch() = default;
    AotDispatch(const AotDispatch&) = delete;
    AotDispatch& operator=(const AotDispatch&) = delete;

    // expected must come from trusted content metadata, never the discovered
    // module filenames. A rejected configuration changes no published state.
    [[nodiscard]] Setup Configure(ModuleMask expected, std::span<const Module> modules) noexcept {
        if (ready_) return Setup::AlreadyReady;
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
            const Entry entry{m.code_begin, m.code_begin + m.code_size, m.lookup, m.slice};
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
            if (candidate[i - 1].end > candidate[i].begin) return Setup::Overlap;
        }
        entries_ = candidate;
        count_ = count;
        ready_ = true;
        return Setup::Ready;
    }

    // At most one module callback for a valid range, no allocation, locks,
    // mutation, logging, guest decoding or fallback. Callbacks themselves must
    // be thread-safe. The adapter must turn any non-Found result into a fault
    // or stop; it must never silently skip an instruction or call a null block.
    [[nodiscard]] Result Resolve(uint64_t pc) const {
        if (!ready_) return {Status::NotReady, nullptr, nullptr};
        if (!pc) return {Status::NullTarget, nullptr, nullptr};
        if (pc & 3u) return {Status::Misaligned, nullptr, nullptr};
        size_t lo = 0, hi = count_;
        while (lo < hi) {
            const size_t mid = lo + (hi - lo) / 2;
            const Entry& e = entries_[mid];
            if (pc < e.begin) hi = mid;
            else if (pc >= e.end) lo = mid + 1;
            else {
                const Block block = e.lookup(pc);
                if (!block) return {Status::MissingBlock, nullptr, nullptr};
                return {Status::Found, block, e.slice};
            }
        }
        return {Status::OutsideCode, nullptr, nullptr};
    }

private:
    struct Entry { uint64_t begin, end; Lookup lookup; Block slice; };
    std::array<Entry, MaxModules> entries_{};
    size_t count_ = 0;
    bool ready_ = false;
};
} // namespace KartRuntime
