// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: bounded GPU resources, NVN-to-Vulkan format mapping, and Tegra X1 block-linear layout conversion.
//
// Standard library only (tests: tests/test_nvn_gpu_core.cpp).
#pragma once

#include <algorithm>
#include <array>
#include <atomic>
#include <mutex>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <memory>
#include <optional>
#include <vector>

#include "../handle_table.h"
#include "vk_device_caps.h"

namespace KartRuntime::Nvn {

namespace detail {

template <typename T>
constexpr std::optional<T> CheckedAdd(T a, T b) {
    if (a > std::numeric_limits<T>::max() - b) return std::nullopt;
    return static_cast<T>(a + b);
}

template <typename T>
constexpr std::optional<T> CheckedMul(T a, T b) {
    if (a != 0 && b > std::numeric_limits<T>::max() / a) return std::nullopt;
    return static_cast<T>(a * b);
}

template <typename T>
constexpr std::optional<T> CheckedAlignUp(T value, T alignment) {
    if (alignment == 0 || (alignment & (alignment - 1)) != 0) return std::nullopt;
    const T mask = alignment - 1;
    if (value > std::numeric_limits<T>::max() - mask) return std::nullopt;
    return static_cast<T>((value + mask) & ~mask);
}

} // namespace detail

enum class NvnFormat : uint32_t {
    None = 0,
    R8_UNORM = 1,
    RG8_UNORM = 2,
    RGBA8_UNORM = 3,
    RGBA8_SRGB = 4,
    BGRA8_UNORM = 5,
    BGRA8_SRGB = 6,
    RGB10A2_UNORM = 7,
    R11G11B10F = 8,
    R16F = 9,
    RG16F = 10,
    RGBA16F = 11,
    R32F = 12,
    D24S8 = 13,
    D32F = 14,
    D32FS8 = 15,
    BC1_RGBA = 16,
    BC1_SRGB = 17,
    BC2_RGBA = 18,
    BC3_RGBA = 19,
    BC4_UNORM = 20,
    BC5_UNORM = 21,
    BC6H_UF16 = 22,
    BC7_RGBA = 23,
    BC7_SRGB = 24,
    ASTC_4x4_UNORM = 25, // Unsupported on Intel N100 hardware; rejected unless transcoded
};

/// Numeric VkFormat values (matches Vulkan specification without requiring <vulkan/vulkan.h>).
enum class VkFormatId : uint32_t {
    Undefined = 0,
    R8_UNORM = 9,
    R8G8_UNORM = 16,
    R8G8B8A8_UNORM = 37,
    R8G8B8A8_SRGB = 43,
    B8G8R8A8_UNORM = 44,
    B8G8R8A8_SRGB = 50,
    A2B10G10R10_UNORM_PACK32 = 64,
    R16_SFLOAT = 76,
    R16G16_SFLOAT = 83,
    R16G16B16A16_SFLOAT = 97,
    R32_SFLOAT = 100,
    B10G11R11_UFLOAT_PACK32 = 122,
    D32_SFLOAT = 126,
    D24_UNORM_S8_UINT = 129,
    D32_SFLOAT_S8_UINT = 130,
    BC1_RGBA_UNORM_BLOCK = 133,
    BC1_RGBA_SRGB_BLOCK = 134,
    BC2_UNORM_BLOCK = 135,
    BC3_UNORM_BLOCK = 137,
    BC4_UNORM_BLOCK = 139,
    BC5_UNORM_BLOCK = 141,
    BC6H_UFLOAT_BLOCK = 143,
    BC7_UNORM_BLOCK = 145,
    BC7_SRGB_BLOCK = 146,
};

struct FormatInfo {
    VkFormatId vk_format = VkFormatId::Undefined;
    uint32_t bytes_per_block = 0;
    uint32_t block_width = 1;
    uint32_t block_height = 1;
    bool is_compressed = false;
    bool is_depth = false;
    bool is_stencil = false;
};

/// Maps NVN texture format to Vulkan format & block geometry, respecting device capabilities.
/// Returns std::nullopt for unknown or unsupported formats (never silently falls back).
inline std::optional<FormatInfo> MapNvnFormat(NvnFormat fmt, const VulkanDeviceCaps& caps) {
    switch (fmt) {
    case NvnFormat::R8_UNORM:       return FormatInfo{VkFormatId::R8_UNORM, 1, 1, 1, false, false, false};
    case NvnFormat::RG8_UNORM:      return FormatInfo{VkFormatId::R8G8_UNORM, 2, 1, 1, false, false, false};
    case NvnFormat::RGBA8_UNORM:    return FormatInfo{VkFormatId::R8G8B8A8_UNORM, 4, 1, 1, false, false, false};
    case NvnFormat::RGBA8_SRGB:     return FormatInfo{VkFormatId::R8G8B8A8_SRGB, 4, 1, 1, false, false, false};
    case NvnFormat::BGRA8_UNORM:    return FormatInfo{VkFormatId::B8G8R8A8_UNORM, 4, 1, 1, false, false, false};
    case NvnFormat::BGRA8_SRGB:     return FormatInfo{VkFormatId::B8G8R8A8_SRGB, 4, 1, 1, false, false, false};
    case NvnFormat::RGB10A2_UNORM:  return FormatInfo{VkFormatId::A2B10G10R10_UNORM_PACK32, 4, 1, 1, false, false, false};
    case NvnFormat::R11G11B10F:     return FormatInfo{VkFormatId::B10G11R11_UFLOAT_PACK32, 4, 1, 1, false, false, false};
    case NvnFormat::R16F:           return FormatInfo{VkFormatId::R16_SFLOAT, 2, 1, 1, false, false, false};
    case NvnFormat::RG16F:          return FormatInfo{VkFormatId::R16G16_SFLOAT, 4, 1, 1, false, false, false};
    case NvnFormat::RGBA16F:        return FormatInfo{VkFormatId::R16G16B16A16_SFLOAT, 8, 1, 1, false, false, false};
    case NvnFormat::R32F:           return FormatInfo{VkFormatId::R32_SFLOAT, 4, 1, 1, false, false, false};
    case NvnFormat::D24S8:          return FormatInfo{VkFormatId::D24_UNORM_S8_UINT, 4, 1, 1, false, true, true};
    case NvnFormat::D32F:           return FormatInfo{VkFormatId::D32_SFLOAT, 4, 1, 1, false, true, false};
    case NvnFormat::D32FS8:         return FormatInfo{VkFormatId::D32_SFLOAT_S8_UINT, 8, 1, 1, false, true, true};
    case NvnFormat::BC1_RGBA:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC1_RGBA_UNORM_BLOCK, 8, 4, 4, true, false, false};
    case NvnFormat::BC1_SRGB:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC1_RGBA_SRGB_BLOCK, 8, 4, 4, true, false, false};
    case NvnFormat::BC2_RGBA:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC2_UNORM_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::BC3_RGBA:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC3_UNORM_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::BC4_UNORM:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC4_UNORM_BLOCK, 8, 4, 4, true, false, false};
    case NvnFormat::BC5_UNORM:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC5_UNORM_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::BC6H_UF16:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC6H_UFLOAT_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::BC7_RGBA:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC7_UNORM_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::BC7_SRGB:
        if (!caps.supports_bc_compression) return std::nullopt;
        return FormatInfo{VkFormatId::BC7_SRGB_BLOCK, 16, 4, 4, true, false, false};
    case NvnFormat::ASTC_4x4_UNORM:
        // Hardware ASTC is absent on Intel N100; explicit rejection until software transcoder is invoked.
        return std::nullopt;
    default:
        return std::nullopt;
    }
}

/// Tegra X1 / Maxwell Block-Linear (16Bx2 GOB) layout utilities.
namespace BlockLinear {

constexpr uint32_t GobWidthBytes = 64;
constexpr uint32_t GobHeightRows = 8;
constexpr uint32_t GobSizeBytes = GobWidthBytes * GobHeightRows; // 512 bytes
constexpr uint32_t MaxBlockHeightLog2 = 5;                       // 1..32 GOBs high

inline uint32_t IntraGobOffset(uint32_t x_byte, uint32_t y_row) {
    return ((x_byte & 0x20u) << 3) | ((y_row & 0x06u) << 5) | ((x_byte & 0x10u) << 1) |
           ((y_row & 0x01u) << 4) | (x_byte & 0x0Fu);
}

inline std::optional<size_t> CalculateBlockLinearSize(uint32_t width_blocks, uint32_t height_blocks,
                                                      uint32_t bytes_per_block, uint32_t block_height_log2) {
    if (width_blocks == 0 || height_blocks == 0 || bytes_per_block == 0 || block_height_log2 > MaxBlockHeightLog2) {
        return std::nullopt;
    }
    const auto pitch_bytes = detail::CheckedMul<size_t>(width_blocks, bytes_per_block);
    if (!pitch_bytes) return std::nullopt;
    const auto aligned_pitch = detail::CheckedAlignUp<size_t>(*pitch_bytes, GobWidthBytes);
    if (!aligned_pitch) return std::nullopt;
    const size_t gobs_x = *aligned_pitch / GobWidthBytes;

    const size_t gobs_per_block_y = size_t{1} << block_height_log2;
    const size_t rows_per_block = GobHeightRows * gobs_per_block_y;
    const auto aligned_rows = detail::CheckedAlignUp<size_t>(height_blocks, rows_per_block);
    if (!aligned_rows) return std::nullopt;
    const size_t blocks_y = *aligned_rows / rows_per_block;

    const auto total_gobs_xy = detail::CheckedMul<size_t>(gobs_x, blocks_y);
    if (!total_gobs_xy) return std::nullopt;
    const auto block_bytes = detail::CheckedMul<size_t>(gobs_per_block_y, GobSizeBytes);
    if (!block_bytes) return std::nullopt;
    return detail::CheckedMul<size_t>(*total_gobs_xy, *block_bytes);
}

/// Converts a 2D Tegra block-linear surface into tightly packed pitch-linear memory.
inline GpuResult DeswizzleToLinear(const uint8_t* src, size_t src_size, uint8_t* dst, size_t dst_size,
                                     uint32_t width_blocks, uint32_t height_blocks, uint32_t bytes_per_block,
                                     uint32_t block_height_log2) {
    if (!src || !dst) return GpuResult::InvalidArgument;
    const auto required_src = CalculateBlockLinearSize(width_blocks, height_blocks, bytes_per_block, block_height_log2);
    if (!required_src) return GpuResult::InvalidArgument;
    const auto linear_pitch = detail::CheckedMul<size_t>(width_blocks, bytes_per_block);
    if (!linear_pitch) return GpuResult::InvalidArgument;
    const auto required_dst = detail::CheckedMul<size_t>(*linear_pitch, height_blocks);
    if (!required_dst) return GpuResult::InvalidArgument;
    if (!required_dst || src_size < *required_src || dst_size < *required_dst) return GpuResult::InvalidArgument;

    const size_t full_gobs = *linear_pitch / GobWidthBytes;
    const size_t tail_bytes = *linear_pitch % GobWidthBytes;
    const size_t gobs_x = full_gobs + (tail_bytes != 0);
    const size_t gobs_per_block_y = size_t{1} << block_height_log2;
    const size_t block_size_bytes = GobSizeBytes * gobs_per_block_y;

    for (uint32_t y = 0; y < height_blocks; ++y) {
        const size_t gob_y = y >> 3;
        const size_t block_y = gob_y >> block_height_log2;
        const size_t in_block_gob_y = gob_y & (gobs_per_block_y - 1);
        const size_t row_base = block_y * gobs_x * block_size_bytes + in_block_gob_y * GobSizeBytes;
        const uint32_t y_in_gob = y & 7u;

        uint8_t* dst_row = dst + static_cast<size_t>(y) * (*linear_pitch);
        // For a given row, each 64-byte GOB contributes four contiguous
        // sectors. Their horizontal offsets are independent of the row bits.
        const uint8_t* src_row = src + row_base + IntraGobOffset(0, y_in_gob);
        constexpr size_t sector_offsets[] = {0, 32, 256, 288};
        for (size_t x = 0; x < full_gobs; ++x) {
            const uint8_t* gob = src_row + x * block_size_bytes;
            uint8_t* out = dst_row + x * GobWidthBytes;
            for (size_t sector = 0; sector < 4; ++sector) {
                std::memcpy(out + sector * 16, gob + sector_offsets[sector], 16);
            }
        }
        if (tail_bytes != 0) {
            const uint8_t* gob = src_row + full_gobs * block_size_bytes;
            uint8_t* out = dst_row + full_gobs * GobWidthBytes;
            for (size_t x = 0; x < tail_bytes; x += 16) {
                std::memcpy(out + x, gob + sector_offsets[x / 16], std::min<size_t>(16, tail_bytes - x));
            }
        }
    }
    return GpuResult::Success;
}

} // namespace BlockLinear

struct GpuBufferDesc {
    uint64_t size = 0;
    uint64_t gpu_va = 0;
    uint32_t usage_flags = 0;
    bool host_visible = false;
};

struct GpuAllocationAccount {
    explicit GpuAllocationAccount(std::shared_ptr<GpuMemoryBudget::State> b) : budget_state{std::move(b)} {}
    std::shared_ptr<GpuMemoryBudget::State> budget_state;
    std::atomic<uint64_t> live_bytes{0};

    void Release(uint64_t bytes) {
        if (bytes == 0) return;
        live_bytes.fetch_sub(bytes, std::memory_order_relaxed);
        if (budget_state) budget_state->ReleaseGpu(bytes);
    }
};

struct GpuBuffer {
    GpuBuffer(GpuBufferDesc d, uint64_t bytes, std::shared_ptr<GpuAllocationAccount> acc)
        : desc{d}, allocated_bytes{bytes}, account{std::move(acc)} {}
    GpuBuffer(const GpuBuffer&) = delete;
    GpuBuffer& operator=(const GpuBuffer&) = delete;
    ~GpuBuffer() {
        if (account) account->Release(allocated_bytes);
    }

    GpuBufferDesc desc;
    uint64_t allocated_bytes = 0;
    std::shared_ptr<GpuAllocationAccount> account;
};

struct GpuTextureDesc {
    uint32_t width = 0;
    uint32_t height = 0;
    uint32_t depth = 1;
    uint32_t mip_levels = 1;
    uint32_t layers = 1;
    NvnFormat format = NvnFormat::None;
    uint32_t block_height_log2 = 4;
    bool linear = false;
    uint64_t gpu_va = 0;
};

struct GpuTexture {
    GpuTexture(GpuTextureDesc d, FormatInfo fi, uint64_t bytes, std::shared_ptr<GpuAllocationAccount> acc)
        : desc{d}, format_info{fi}, allocated_bytes{bytes}, account{std::move(acc)} {}
    GpuTexture(const GpuTexture&) = delete;
    GpuTexture& operator=(const GpuTexture&) = delete;
    ~GpuTexture() {
        if (account) account->Release(allocated_bytes);
    }

    GpuTextureDesc desc;
    FormatInfo format_info;
    uint64_t allocated_bytes = 0;
    std::shared_ptr<GpuAllocationAccount> account;
};

/// Manages bounded GPU buffers and textures under the Intel N100 4 GB memory budget.
/// Budget is tied to actual GpuBuffer/GpuTexture object lifetime (including retained shared_ptr references).
class GpuResourceManager {
public:
    GpuResourceManager(const VulkanDeviceCaps& caps_, GpuMemoryBudget& budget_)
        : caps{caps_},
          account{std::make_shared<GpuAllocationAccount>(budget_.SharedState())},
          buffers{budget_.Config().max_buffers},
          textures{budget_.Config().max_textures} {}

    ~GpuResourceManager() { DestroyAll(); }

    GpuResult CreateBuffer(const GpuBufferDesc& desc, uint32_t* out_handle) {
        if (!out_handle || desc.size == 0) return GpuResult::InvalidArgument;
        const auto aligned_size = detail::CheckedAlignUp<uint64_t>(desc.size, 256ull);
        if (!aligned_size) return GpuResult::OutOfMemory;

        std::scoped_lock lk{resource_mutex};
        if (const GpuResult r = account->budget_state->TryAcquireGpu(*aligned_size); r != GpuResult::Success) return r;

        auto buf = std::make_shared<GpuBuffer>(desc, *aligned_size, account);
        account->live_bytes.fetch_add(*aligned_size, std::memory_order_relaxed);
        const auto h = buffers.Add(std::move(buf));
        if (!h) {
            return GpuResult::ResourceLimitReached; // ~GpuBuffer releases budget & live_bytes
        }
        *out_handle = *h;
        return GpuResult::Success;
    }

    std::shared_ptr<GpuBuffer> GetBuffer(uint32_t handle) const { return buffers.Get(handle); }

    GpuResult DestroyBuffer(uint32_t handle) {
        std::scoped_lock lk{resource_mutex};
        return buffers.Close(handle) ? GpuResult::Success : GpuResult::NotFound;
    }

    GpuResult CreateTexture(const GpuTextureDesc& desc, uint32_t* out_handle) {
        if (!out_handle || desc.width == 0 || desc.height == 0 || desc.depth == 0 || desc.mip_levels == 0 || desc.layers == 0) {
            return GpuResult::InvalidArgument;
        }
        const uint32_t max_dim = std::max({desc.width, desc.height, desc.depth});
        const uint32_t max_mips = static_cast<uint32_t>(std::bit_width(max_dim));
        if (desc.mip_levels > max_mips) {
            return GpuResult::InvalidArgument;
        }
        if (!desc.linear && desc.block_height_log2 > BlockLinear::MaxBlockHeightLog2) {
            return GpuResult::InvalidArgument;
        }
        const auto fmt = MapNvnFormat(desc.format, caps);
        if (!fmt) return GpuResult::UnsupportedFormat;

        uint64_t total_bytes = 0;
        for (uint32_t mip = 0; mip < desc.mip_levels; ++mip) {
            const uint32_t mw = std::max(1u, desc.width >> mip);
            const uint32_t mh = std::max(1u, desc.height >> mip);
            const uint32_t md = std::max(1u, desc.depth >> mip);
            const uint64_t bw = (static_cast<uint64_t>(mw) + fmt->block_width - 1) / fmt->block_width;
            const uint64_t bh = (static_cast<uint64_t>(mh) + fmt->block_height - 1) / fmt->block_height;
            const auto slice = detail::CheckedMul<uint64_t>(bw, bh);
            if (!slice) return GpuResult::OutOfMemory;
            const auto vol = detail::CheckedMul<uint64_t>(*slice, md);
            if (!vol) return GpuResult::OutOfMemory;
            const auto mip_bytes = detail::CheckedMul<uint64_t>(*vol, fmt->bytes_per_block);
            if (!mip_bytes) return GpuResult::OutOfMemory;
            const auto next_total = detail::CheckedAdd<uint64_t>(total_bytes, *mip_bytes);
            if (!next_total) return GpuResult::OutOfMemory;
            total_bytes = *next_total;
        }
        const auto layered_bytes = detail::CheckedMul<uint64_t>(total_bytes, desc.layers);
        if (!layered_bytes) return GpuResult::OutOfMemory;
        const auto aligned_bytes = detail::CheckedAlignUp<uint64_t>(*layered_bytes, 4096ull);
        if (!aligned_bytes) return GpuResult::OutOfMemory;

        std::scoped_lock lk{resource_mutex};
        if (const GpuResult r = account->budget_state->TryAcquireGpu(*aligned_bytes); r != GpuResult::Success) return r;

        auto tex = std::make_shared<GpuTexture>(desc, *fmt, *aligned_bytes, account);
        account->live_bytes.fetch_add(*aligned_bytes, std::memory_order_relaxed);
        const auto h = textures.Add(std::move(tex));
        if (!h) {
            return GpuResult::ResourceLimitReached; // ~GpuTexture releases budget & live_bytes
        }
        *out_handle = *h;
        return GpuResult::Success;
    }

    std::shared_ptr<GpuTexture> GetTexture(uint32_t handle) const { return textures.Get(handle); }

    GpuResult DestroyTexture(uint32_t handle) {
        std::scoped_lock lk{resource_mutex};
        return textures.Close(handle) ? GpuResult::Success : GpuResult::NotFound;
    }

    void DestroyAll() {
        std::scoped_lock lk{resource_mutex};
        buffers.CloseAll();
        textures.CloseAll();
    }

    const VulkanDeviceCaps& Caps() const { return caps; }
    size_t BufferCount() const { return buffers.Size(); }
    size_t TextureCount() const { return textures.Size(); }
    uint64_t TrackedGpuBytes() const { return account->live_bytes.load(std::memory_order_relaxed); }

private:
    const VulkanDeviceCaps caps;
    std::shared_ptr<GpuAllocationAccount> account;
    mutable std::mutex resource_mutex;
    HandleTable<GpuBuffer> buffers;
    HandleTable<GpuTexture> textures;
};


/// Pre-allocated ring buffer for per-frame UBO and texture staging uploads on Intel N100 (UMA).
/// Uses monotonic byte counters (eliminating full/empty ambiguity), checked arithmetic, and bounded frame marks.
class StagingRing {
public:
    static constexpr size_t MaxPendingFrames = 16;

    struct Allocation {
        uint64_t offset = 0;
        uint64_t size = 0;
    };

    StagingRing(GpuMemoryBudget& budget_, uint64_t capacity_bytes = 16ull * 1024 * 1024)
        : budget_state{budget_.SharedState()}, capacity{capacity_bytes} {}

    ~StagingRing() { Shutdown(); }

    GpuResult Initialize() {
        std::scoped_lock lk{mutex};
        if (initialized) return GpuResult::InvalidArgument;
        if (capacity == 0 || (capacity & 255ull) != 0) return GpuResult::InvalidArgument;
        if (const GpuResult r = TryAcquireStagingLocked(capacity); r != GpuResult::Success) return r;
        head = 0;
        total_allocated = 0;
        total_reclaimed = 0;
        last_marked_frame = 0;
        mark_head = mark_count = 0;
        initialized = true;
        return GpuResult::Success;
    }

    void Shutdown() {
        std::scoped_lock lk{mutex};
        if (!initialized) return;
        ReleaseStagingLocked(capacity);
        head = 0;
        total_allocated = 0;
        total_reclaimed = 0;
        last_marked_frame = 0;
        mark_head = mark_count = 0;
        initialized = false;
    }

    GpuResult Allocate(uint64_t size, uint64_t alignment, Allocation* out) {
        if (!out || size == 0 || alignment == 0 || (alignment & (alignment - 1)) != 0) {
            return GpuResult::InvalidArgument;
        }
        std::scoped_lock lk{mutex};
        if (!initialized) return GpuResult::InvalidArgument;
        if (size > capacity) return GpuResult::OutOfMemory;

        const uint64_t used = total_allocated - total_reclaimed;
        const uint64_t free_bytes = capacity - used;

        const auto aligned_head = detail::CheckedAlignUp<uint64_t>(head, alignment);
        if (!aligned_head) return GpuResult::OutOfMemory;
        const uint64_t pad = *aligned_head - head;
        const auto end_in_ring = detail::CheckedAdd<uint64_t>(*aligned_head, size);

        if (end_in_ring && *end_in_ring <= capacity) {
            const auto consume = detail::CheckedAdd<uint64_t>(pad, size);
            if (!consume || *consume > free_bytes) return GpuResult::OutOfMemory;
            head = *end_in_ring;
            total_allocated += *consume;
            *out = Allocation{*aligned_head, size};
            return GpuResult::Success;
        }

        // Wrap around to offset 0; alignment at 0 is always satisfied.
        const uint64_t wrap_waste = capacity - head;
        const auto consume = detail::CheckedAdd<uint64_t>(wrap_waste, size);
        if (!consume || *consume > free_bytes) return GpuResult::OutOfMemory;
        head = size;
        total_allocated += *consume;
        *out = Allocation{0, size};
        return GpuResult::Success;
    }

    GpuResult MarkFrameEnd(uint64_t frame_id) {
        std::scoped_lock lk{mutex};
        if (!initialized) return GpuResult::InvalidArgument;
        if (frame_id == 0 || frame_id <= last_marked_frame) return GpuResult::InvalidArgument;
        if (mark_count == MaxPendingFrames) return GpuResult::ResourceLimitReached;
        frame_marks[(mark_head + mark_count) % MaxPendingFrames] = {frame_id, total_allocated};
        ++mark_count;
        last_marked_frame = frame_id;
        return GpuResult::Success;
    }

    void ReclaimCompletedFrame(uint64_t completed_frame_id) {
        std::scoped_lock lk{mutex};
        if (!initialized) return;
        while (mark_count != 0 && frame_marks[mark_head].frame_id <= completed_frame_id) {
            total_reclaimed = frame_marks[mark_head].total_allocated_at_end;
            mark_head = (mark_head + 1) % MaxPendingFrames;
            --mark_count;
        }
        if (total_allocated == total_reclaimed) head = 0;
    }

    uint64_t Capacity() const { return capacity; }
    uint64_t UsedBytes() const {
        std::scoped_lock lk{mutex};
        return total_allocated - total_reclaimed;
    }

private:
    struct FrameMark {
        uint64_t frame_id = 0;
        uint64_t total_allocated_at_end = 0;
    };

    GpuResult TryAcquireStagingLocked(uint64_t bytes) {
        std::scoped_lock lk{budget_state->mutex};
        if (bytes > budget_state->config.max_staging_bytes - budget_state->used_staging_bytes) {
            return GpuResult::OutOfMemory;
        }
        budget_state->used_staging_bytes += bytes;
        return GpuResult::Success;
    }

    void ReleaseStagingLocked(uint64_t bytes) {
        std::scoped_lock lk{budget_state->mutex};
        budget_state->used_staging_bytes =
            bytes >= budget_state->used_staging_bytes ? 0 : budget_state->used_staging_bytes - bytes;
    }

    std::shared_ptr<GpuMemoryBudget::State> budget_state;
    const uint64_t capacity;
    mutable std::mutex mutex;
    bool initialized = false;
    uint64_t head = 0;
    uint64_t total_allocated = 0;
    uint64_t total_reclaimed = 0;
    uint64_t last_marked_frame = 0;
    // Fixed-capacity FIFO: no heap allocation at initialization and no
    // shifting of remaining frame markers while the ring mutex is held.
    std::array<FrameMark, MaxPendingFrames> frame_marks{};
    size_t mark_head = 0;
    size_t mark_count = 0;
};

} // namespace KartRuntime::Nvn
