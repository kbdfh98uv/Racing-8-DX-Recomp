// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>
#include <vector>
namespace KartRuntime {
struct RelocationWrite { std::uint64_t address, value, original{}; };
enum class RelocationCommit { Rejected, Committed, RolledBack, RollbackFailed };
// AArch64 ELF64 RELA arithmetic is modulo 2^64. Destination arithmetic is not.
constexpr bool RangeContains(std::uint64_t base, std::uint64_t size,
                             std::uint64_t address, std::uint64_t length) noexcept {
    return size <= std::numeric_limits<std::uint64_t>::max() - base &&
           address >= base && address - base <= size && length <= size - (address - base);
}
class RelocationTransaction {
public:
    bool Stage(std::uint64_t base, std::uint64_t size, std::uint64_t address, std::uint64_t value) {
        if ((address & 7) || !RangeContains(base, size, address, 8)) return false;
        writes_.push_back({address, value});
        return true;
    }
    // The caller must hold the process initialization lock. Read and write callbacks
    // return success only when the entire 64-bit access succeeds.
    template<class Read, class Write>
    RelocationCommit Commit(Read read, Write write) {
        auto ordered = writes_;
        std::sort(ordered.begin(), ordered.end(), [](auto a, auto b){ return a.address < b.address; });
        for (std::size_t i = 1; i < ordered.size(); ++i)
            if (ordered[i-1].address == ordered[i].address) return RelocationCommit::Rejected;
        for (auto& w : writes_) if (!read(w.address, w.original)) return RelocationCommit::Rejected;
        for (std::size_t i = 0; i < writes_.size(); ++i) {
            const auto& w = writes_[i];
            if (write(w.address, w.value)) continue;
            bool restored = true;
            for (std::size_t j = i + 1; j > 0; --j) {
                const auto& old = writes_[j-1];
                if (!write(old.address, old.original)) restored = false;
            }
            return restored ? RelocationCommit::RolledBack : RelocationCommit::RollbackFailed;
        }
        return RelocationCommit::Committed;
    }
private:
    std::vector<RelocationWrite> writes_;
};
} // namespace KartRuntime
