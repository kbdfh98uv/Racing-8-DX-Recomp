// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: bounded 40-bit Maxwell GPU virtual address space mapping to guest CPU addresses.
//
// Standard library only (tests: tests/test_nvn_gpu_core.cpp).
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <vector>

#include "vk_device_caps.h"

namespace KartRuntime::Nvn {

enum class GpuMappingKind : uint8_t {
    Generic = 0,
    VertexOrIndex,
    UniformOrStorage,
    Texture,
    RenderTarget,
    ShaderCode,
};

struct GpuMapping {
    uint64_t gpu_va = 0;
    uint64_t cpu_va = 0;
    uint64_t size = 0;
    GpuMappingKind kind = GpuMappingKind::Generic;
};

struct CpuSpan {
    uint64_t cpu_va = 0;
    uint64_t available_size = 0;
    GpuMappingKind kind = GpuMappingKind::Generic;
};

/// Maps 40-bit guest GPU virtual addresses to guest CPU virtual addresses.
/// Bounded capacity (default 8192 regions) to prevent unbounded table growth on 4 GB N100 systems.
class GpuAddressSpace {
public:
    static constexpr uint64_t PageSize = 4096;
    static constexpr uint64_t MaxGpuAddress = 1ull << 40; // Maxwell 40-bit VA
    static constexpr size_t DefaultMaxMappings = 8192;

    explicit GpuAddressSpace(size_t max_mappings_ = DefaultMaxMappings)
        : max_mappings{max_mappings_} {
        mappings.reserve(std::min<size_t>(max_mappings, 256));
    }

    GpuResult Map(uint64_t gpu_va, uint64_t cpu_va, uint64_t size, GpuMappingKind kind = GpuMappingKind::Generic) {
        if (size == 0 || (gpu_va & (PageSize - 1)) != 0 || (cpu_va & (PageSize - 1)) != 0 || (size & (PageSize - 1)) != 0) {
            return GpuResult::InvalidAddress;
        }
        if (gpu_va >= MaxGpuAddress || size > MaxGpuAddress - gpu_va) {
            return GpuResult::InvalidAddress;
        }
        if (cpu_va > UINT64_MAX - size) {
            return GpuResult::InvalidAddress;
        }

        std::scoped_lock lk{mutex};
        if (mappings.size() >= max_mappings) {
            return GpuResult::ResourceLimitReached;
        }

        const uint64_t end = gpu_va + size;
        auto it = std::lower_bound(mappings.begin(), mappings.end(), gpu_va,
                                   [](const GpuMapping& m, uint64_t addr) { return m.gpu_va + m.size <= addr; });
        if (it != mappings.end() && it->gpu_va < end) {
            return GpuResult::Overlap;
        }

        mappings.insert(it, GpuMapping{gpu_va, cpu_va, size, kind});
        return GpuResult::Success;
    }

    GpuResult Unmap(uint64_t gpu_va, uint64_t size) {
        if (size == 0 || (gpu_va & (PageSize - 1)) != 0 || (size & (PageSize - 1)) != 0) {
            return GpuResult::InvalidAddress;
        }
        std::scoped_lock lk{mutex};
        auto it = std::lower_bound(mappings.begin(), mappings.end(), gpu_va,
                                   [](const GpuMapping& m, uint64_t addr) { return m.gpu_va < addr; });
        if (it == mappings.end() || it->gpu_va != gpu_va || it->size != size) {
            return GpuResult::NotFound;
        }
        mappings.erase(it);
        return GpuResult::Success;
    }

    std::optional<CpuSpan> Translate(uint64_t gpu_va, uint64_t required_size = 1) const {
        if (required_size == 0 || gpu_va >= MaxGpuAddress || required_size > MaxGpuAddress - gpu_va) {
            return std::nullopt;
        }
        std::scoped_lock lk{mutex};
        auto it = std::upper_bound(mappings.begin(), mappings.end(), gpu_va,
                                   [](uint64_t addr, const GpuMapping& m) { return addr < m.gpu_va; });
        if (it == mappings.begin()) return std::nullopt;
        --it;
        const uint64_t offset = gpu_va - it->gpu_va;
        if (offset >= it->size) return std::nullopt;
        const uint64_t avail = it->size - offset;
        if (avail < required_size) return std::nullopt;
        return CpuSpan{it->cpu_va + offset, avail, it->kind};
    }

    size_t MappingCount() const {
        std::scoped_lock lk{mutex};
        return mappings.size();
    }

    size_t MaxMappings() const { return max_mappings; }

private:
    const size_t max_mappings;
    mutable std::mutex mutex;
    std::vector<GpuMapping> mappings; // sorted by gpu_va, non-overlapping
};

} // namespace KartRuntime::Nvn
