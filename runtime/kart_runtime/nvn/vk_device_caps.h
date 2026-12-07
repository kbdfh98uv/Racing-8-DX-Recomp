// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: Vulkan device capability abstraction and Intel N100 4 GB memory budget.
//
// Targets Linux x86-64 + Mesa ANV on Intel N100 (UHD Graphics, 24 EUs, 4 GB shared system memory).
// Standard library only (tests: tests/test_nvn_gpu_core.cpp).
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <mutex>
#include <string>

namespace KartRuntime::Nvn {

enum class GpuResult : uint32_t {
    Success = 0,
    InvalidArgument,
    InvalidAddress,
    Overlap,
    NotFound,
    OutOfMemory,
    ResourceLimitReached,
    UnsupportedFormat,
    UnsupportedOperation,
    BackendError,
};

struct VulkanDeviceCaps {
    uint32_t vendor_id = 0;
    uint32_t device_id = 0;
    bool is_mesa_anv = false;
    uint32_t min_uniform_buffer_offset_alignment = 256;
    uint32_t min_storage_buffer_offset_alignment = 16;
    uint32_t max_bound_descriptor_sets = 8;
    uint32_t max_push_constants_size = 128;
    bool supports_dynamic_rendering = true;
    bool supports_timeline_semaphores = true;
    bool supports_bc_compression = true;
    bool supports_astc_ldr = false; // Intel Gen12.1 (N100) has no hardware ASTC decode
    bool supports_shader_float16 = true;
    bool supports_int8 = true;

    /// Conservative Intel N100 / Mesa ANV capability profile.
    static constexpr VulkanDeviceCaps IntelN100Anv() {
        return VulkanDeviceCaps{
            .vendor_id = 0x8086,
            .device_id = 0x46D1, // Alder Lake-N UHD Graphics (24 EUs)
            .is_mesa_anv = true,
            .min_uniform_buffer_offset_alignment = 64,
            .min_storage_buffer_offset_alignment = 16,
            .max_bound_descriptor_sets = 8,
            .max_push_constants_size = 128,
            .supports_dynamic_rendering = true,
            .supports_timeline_semaphores = true,
            .supports_bc_compression = true,
            .supports_astc_ldr = false,
            .supports_shader_float16 = true,
            .supports_int8 = true,
        };
    }
};

struct MemoryBudgetConfig {
    uint64_t max_gpu_memory_bytes = 1536ull * 1024 * 1024;   // 1.5 GiB cap on 4 GiB shared-RAM N100
    uint64_t max_staging_bytes = 256ull * 1024 * 1024;       // 256 MiB staging/upload cap
    uint64_t max_shader_cache_bytes = 128ull * 1024 * 1024;  // 128 MiB shader/pipeline cache cap
    uint32_t max_buffers = 4096;
    uint32_t max_textures = 4096;
    uint32_t max_pipelines = 2048;
};

/// Thread-safe bounded GPU memory budget tracker with shared-ownership state so retained GPU resources
/// can safely outlive the GpuMemoryBudget wrapper without use-after-free.
class GpuMemoryBudget {
public:
    struct State {
        explicit State(MemoryBudgetConfig cfg) : config{cfg} {}
        const MemoryBudgetConfig config;
        mutable std::mutex mutex;
        uint64_t used_gpu_bytes = 0;
        uint64_t peak_gpu_bytes = 0;
        uint64_t used_staging_bytes = 0;

        GpuResult TryAcquireGpu(uint64_t bytes) {
            if (bytes == 0) return GpuResult::InvalidArgument;
            std::scoped_lock lk{mutex};
            if (bytes > config.max_gpu_memory_bytes - used_gpu_bytes) return GpuResult::OutOfMemory;
            used_gpu_bytes += bytes;
            if (used_gpu_bytes > peak_gpu_bytes) peak_gpu_bytes = used_gpu_bytes;
            return GpuResult::Success;
        }

        void ReleaseGpu(uint64_t bytes) {
            std::scoped_lock lk{mutex};
            used_gpu_bytes = bytes >= used_gpu_bytes ? 0 : used_gpu_bytes - bytes;
        }
    };

    explicit GpuMemoryBudget(MemoryBudgetConfig cfg = {})
        : state{std::make_shared<State>(cfg)} {}

    std::shared_ptr<State> SharedState() const { return state; }

    GpuResult TryAcquireGpu(uint64_t bytes) { return state->TryAcquireGpu(bytes); }
    void ReleaseGpu(uint64_t bytes) { state->ReleaseGpu(bytes); }

    GpuResult TryAcquireStaging(uint64_t bytes) {
        if (bytes == 0) return GpuResult::InvalidArgument;
        std::scoped_lock lk{state->mutex};
        if (bytes > state->config.max_staging_bytes - state->used_staging_bytes) return GpuResult::OutOfMemory;
        state->used_staging_bytes += bytes;
        return GpuResult::Success;
    }

    void ReleaseStaging(uint64_t bytes) {
        std::scoped_lock lk{state->mutex};
        state->used_staging_bytes = bytes >= state->used_staging_bytes ? 0 : state->used_staging_bytes - bytes;
    }

    uint64_t UsedGpuBytes() const {
        std::scoped_lock lk{state->mutex};
        return state->used_gpu_bytes;
    }

    uint64_t PeakGpuBytes() const {
        std::scoped_lock lk{state->mutex};
        return state->peak_gpu_bytes;
    }

    uint64_t UsedStagingBytes() const {
        std::scoped_lock lk{state->mutex};
        return state->used_staging_bytes;
    }

    const MemoryBudgetConfig& Config() const { return state->config; }

private:
    std::shared_ptr<State> state;
};

} // namespace KartRuntime::Nvn
