// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "guest_module_layout.h"

namespace KartRuntime {
// GG1/GW1 declare module-relative, half-open spans of instruction words.
// They may cover a subset of text, but may never reach data or another NSO.
inline bool ValidGuardSpan(const GuestModuleLayout& m, std::uint64_t lo,
                           std::uint64_t end) noexcept {
    return m.text_offset < m.size && m.text_size != 0 &&
           m.text_size <= m.size - m.text_offset &&
           lo >= m.text_offset && end > lo && (lo & 3) == 0 && (end & 3) == 0 &&
           end - m.text_offset <= m.text_size;
}
// Called only after base setters. Refuse stale bases, overflow, and unavailable
// mappings before handing a raw arena pointer to a native GW1 verifier.
template<class IsMapped>
inline bool ValidGuardMapping(const GuestModuleLayout& m, std::uint64_t base,
                              std::uint64_t lo, std::uint64_t end,
                              std::uint64_t limit, IsMapped&& mapped) {
    return base != 0 && base == m.base && base < limit &&
           ValidGuardSpan(m, lo, end) && end <= limit - base &&
           mapped(base + lo, end - lo);
}
} // namespace KartRuntime
