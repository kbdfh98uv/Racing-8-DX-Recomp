// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <cstdint>
#include <limits>
#include <span>
#include <string_view>

namespace KartRuntime {
// Guest addresses only. The caller supplies the authoritative loader's mapped
// ranges, never addresses derived from the host native library's load address.
struct GuestModuleLayout {
    std::string_view name;
    std::uint64_t base;
    std::uint64_t size;
    std::uint64_t text_offset;
    std::uint64_t text_size;
    std::uint64_t entry_offset;
    std::uint64_t data_offset{}, data_size{};
    std::uint64_t dynsym_offset{}, dynsym_size{}, dynstr_offset{}, dynstr_size{};
};
enum class GuestLayoutError {
    None, InvalidAddressSpace, ModuleCount, Identity, DuplicateIdentity,
    InvalidRange, OverlapOrOrder, InvalidText, InvalidEntry,
};
struct GuestLayoutResult {
    GuestLayoutError error{};
    std::size_t module{};
    explicit operator bool() const noexcept { return error == GuestLayoutError::None; }
};
// All validation is read-only; callers must publish bases only after success.
// End is exclusive; address-space limits and page size come from the loader.
inline GuestLayoutResult ValidateGuestModuleLayouts(
    std::span<const std::string_view> expected,
    std::span<const GuestModuleLayout> mapped, std::uint64_t address_begin,
    std::uint64_t address_end, std::uint64_t page_size) noexcept {
    if (!page_size || (page_size & (page_size - 1)) || address_begin >= address_end)
        return {GuestLayoutError::InvalidAddressSpace, 0};
    if (expected.empty() || expected.size() != mapped.size())
        return {GuestLayoutError::ModuleCount, 0};
    std::uint64_t previous_end = address_begin;
    for (std::size_t i = 0; i < mapped.size(); ++i) {
        const auto& m = mapped[i];
        if (m.name.empty() || m.name != expected[i]) return {GuestLayoutError::Identity, i};
        for (std::size_t j = 0; j < i; ++j)
            if (mapped[j].name == m.name) return {GuestLayoutError::DuplicateIdentity, i};
        if (m.base < address_begin || m.base >= address_end || m.base % page_size ||
            !m.size || m.size % page_size || m.size > address_end - m.base)
            return {GuestLayoutError::InvalidRange, i};
        if (m.base < previous_end) return {GuestLayoutError::OverlapOrOrder, i};
        if (m.text_offset % 4 || !m.text_size || m.text_size % 4 ||
            m.text_offset >= m.size || m.text_size > m.size - m.text_offset)
            return {GuestLayoutError::InvalidText, i};
        if (m.entry_offset % 4 || m.entry_offset < m.text_offset ||
            m.entry_offset - m.text_offset >= m.text_size)
            return {GuestLayoutError::InvalidEntry, i};
        previous_end = m.base + m.size;
    }
    return {};
}
} // namespace KartRuntime
