// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn (Phase 14 foundation): device caps, N100 4 GB memory budget,
// 40-bit GPU address space, NVN->Vulkan format mapping, Tegra block-linear deswizzle,
// and bounded GPU resource management with budget rollback.
#include "../nvn/gpu_address_space.h"
#include "../nvn/gpu_resources.h"
#include "../nvn/vk_device_caps.h"

#include <cassert>
#include <cstdio>
#include <cstring>
#include <thread>
#include <vector>

using namespace KartRuntime::Nvn;

namespace {

void TestCapsAndBudget() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    assert(caps.vendor_id == 0x8086 && caps.is_mesa_anv);
    assert(caps.supports_bc_compression);
    assert(!caps.supports_astc_ldr); // Intel N100 has no hardware ASTC

    MemoryBudgetConfig cfg;
    cfg.max_gpu_memory_bytes = 4096;
    cfg.max_staging_bytes = 1024;
    GpuMemoryBudget budget{cfg};

    assert(budget.TryAcquireGpu(0) == GpuResult::InvalidArgument);
    assert(budget.TryAcquireGpu(3072) == GpuResult::Success);
    assert(budget.UsedGpuBytes() == 3072 && budget.PeakGpuBytes() == 3072);
    assert(budget.TryAcquireGpu(2048) == GpuResult::OutOfMemory);
    assert(budget.UsedGpuBytes() == 3072);
    budget.ReleaseGpu(1024);
    assert(budget.UsedGpuBytes() == 2048 && budget.PeakGpuBytes() == 3072);
    assert(budget.TryAcquireGpu(2048) == GpuResult::Success);
    assert(budget.UsedGpuBytes() == 4096 && budget.PeakGpuBytes() == 4096);

    assert(budget.TryAcquireStaging(1024) == GpuResult::Success);
    assert(budget.TryAcquireStaging(1) == GpuResult::OutOfMemory);
    budget.ReleaseStaging(1024);
    assert(budget.UsedStagingBytes() == 0);
    std::printf("nvn caps & budget: passed\n");
}

void TestGpuAddressSpace() {
    GpuAddressSpace as{3}; // bounded to 3 regions
    assert(as.Map(0x1001, 0x2000, 0x1000) == GpuResult::InvalidAddress); // unaligned gpu_va
    assert(as.Map(0x1000, 0x2001, 0x1000) == GpuResult::InvalidAddress); // unaligned cpu_va
    assert(as.Map(0x1000, 0x2000, 0) == GpuResult::InvalidAddress);      // zero size
    assert(as.Map(GpuAddressSpace::MaxGpuAddress, 0x2000, 0x1000) == GpuResult::InvalidAddress); // >40-bit

    assert(as.Map(0x10000, 0x80000000, 0x4000, GpuMappingKind::Texture) == GpuResult::Success);
    assert(as.Map(0x12000, 0x90000000, 0x2000) == GpuResult::Overlap);
    assert(as.Map(0x20000, 0x81000000, 0x2000, GpuMappingKind::ShaderCode) == GpuResult::Success);
    assert(as.Map(0x30000, 0x82000000, 0x2000, GpuMappingKind::VertexOrIndex) == GpuResult::Success);
    assert(as.Map(0x40000, 0x83000000, 0x1000) == GpuResult::ResourceLimitReached);

    auto s1 = as.Translate(0x11000, 0x3000);
    assert(s1.has_value() && s1->cpu_va == 0x80001000 && s1->available_size == 0x3000 && s1->kind == GpuMappingKind::Texture);
    assert(!as.Translate(0x11000, 0x3001).has_value()); // exceeds mapping end
    assert(!as.Translate(0x15000, 1).has_value());      // gap

    assert(as.Unmap(0x20000, 0x1000) == GpuResult::NotFound); // size mismatch
    assert(as.Unmap(0x20000, 0x2000) == GpuResult::Success);
    assert(!as.Translate(0x20000, 1).has_value());
    assert(as.MappingCount() == 2);
    std::printf("nvn gpu address space: passed\n");
}

void TestFormatMapping() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    auto rgba8 = MapNvnFormat(NvnFormat::RGBA8_UNORM, caps);
    assert(rgba8 && rgba8->vk_format == VkFormatId::R8G8B8A8_UNORM && rgba8->bytes_per_block == 4);

    auto bc7 = MapNvnFormat(NvnFormat::BC7_SRGB, caps);
    assert(bc7 && bc7->vk_format == VkFormatId::BC7_SRGB_BLOCK && bc7->is_compressed && bc7->bytes_per_block == 16);

    auto d32fs8 = MapNvnFormat(NvnFormat::D32FS8, caps);
    assert(d32fs8 && d32fs8->is_depth && d32fs8->is_stencil);

    assert(!MapNvnFormat(NvnFormat::ASTC_4x4_UNORM, caps).has_value());
    assert(!MapNvnFormat(NvnFormat::None, caps).has_value());
    std::printf("nvn format mapping: passed\n");
}

void TestBlockLinearDeswizzle() {
    // Verify IntraGobOffset is a bijection on [0..63] x [0..7] -> [0..511].
    bool seen[512]{};
    for (uint32_t y = 0; y < 8; ++y) {
        for (uint32_t x = 0; x < 64; ++x) {
            const uint32_t off = BlockLinear::IntraGobOffset(x, y);
            assert(off < 512 && !seen[off]);
            seen[off] = true;
        }
    }

    // Reference swizzle + deswizzle round-trip for 96x24 RGBA8 (non-multiple of GOB width/block height).
    const uint32_t w = 96, h = 24, bpb = 4, bh_log2 = 2;
    const auto swizzled_size = BlockLinear::CalculateBlockLinearSize(w, h, bpb, bh_log2);
    assert(swizzled_size.has_value());

    std::vector<uint8_t> linear_ref(w * h * bpb);
    for (size_t i = 0; i < linear_ref.size(); ++i) linear_ref[i] = static_cast<uint8_t>((i * 131 + 17) & 0xFF);

    std::vector<uint8_t> swizzled(*swizzled_size, 0);
    const size_t pitch = w * bpb;
    const size_t gobs_x = (pitch + 63) / 64;
    const size_t gobs_per_block_y = size_t{1} << bh_log2;
    const size_t block_size = 512 * gobs_per_block_y;
    for (uint32_t y = 0; y < h; ++y) {
        const size_t gob_y = y >> 3;
        const size_t block_y = gob_y >> bh_log2;
        const size_t in_block_gob_y = gob_y & (gobs_per_block_y - 1);
        for (uint32_t x = 0; x < w; ++x) {
            for (uint32_t b = 0; b < bpb; ++b) {
                const size_t bx = static_cast<size_t>(x) * bpb + b;
                const size_t gx = bx >> 6;
                const size_t off = block_y * gobs_x * block_size + in_block_gob_y * 512 + gx * block_size +
                                   BlockLinear::IntraGobOffset(static_cast<uint32_t>(bx & 63u), y & 7u);
                swizzled[off] = linear_ref[y * pitch + bx];
            }
        }
    }

    std::vector<uint8_t> out(linear_ref.size(), 0);
    assert(BlockLinear::DeswizzleToLinear(swizzled.data(), swizzled.size(), out.data(), out.size(), w, h, bpb, bh_log2) ==
           GpuResult::Success);
    assert(std::memcmp(out.data(), linear_ref.data(), linear_ref.size()) == 0);

    // Negative boundary checks.
    assert(BlockLinear::DeswizzleToLinear(nullptr, swizzled.size(), out.data(), out.size(), w, h, bpb, bh_log2) ==
           GpuResult::InvalidArgument);
    assert(BlockLinear::DeswizzleToLinear(swizzled.data(), swizzled.size() - 1, out.data(), out.size(), w, h, bpb, bh_log2) ==
           GpuResult::InvalidArgument);
    assert(BlockLinear::DeswizzleToLinear(swizzled.data(), swizzled.size(), out.data(), out.size(), w, h, bpb, 6) ==
           GpuResult::InvalidArgument);
    std::printf("nvn block-linear deswizzle: passed\n");
}

void TestBlockLinearGobAndSectorBoundaries() {
    // Cover every GOB tail size, all block heights, and crossing both row
    // tiles and blocks. Use the scalar layout formula as the byte oracle.
    for (uint32_t bh = 0; bh <= BlockLinear::MaxBlockHeightLog2; ++bh) {
        const uint32_t block_rows = 8u << bh;
        for (uint32_t bytes = 1; bytes <= 129; ++bytes) {
            for (uint32_t h : {1u, 7u, 8u, block_rows + 3}) {
                for (uint32_t bpb : {1u, 4u, 8u, 16u}) {
                    if (bytes % bpb != 0) continue;
                    const uint32_t w = bytes / bpb;
                    const auto size = BlockLinear::CalculateBlockLinearSize(w, h, bpb, bh);
                    assert(size.has_value());
                    std::vector<uint8_t> src(*size + 1);
                    for (size_t i = 0; i < src.size(); ++i) {
                        src[i] = static_cast<uint8_t>((i * 131 + (i >> 3)) ^ (i >> 9));
                    }
                    const size_t out_size = size_t{bytes} * h;
                    std::vector<uint8_t> out(out_size + 2, 0xa5);
                    assert(BlockLinear::DeswizzleToLinear(src.data() + 1, *size, out.data() + 1, out_size,
                                                         w, h, bpb, bh) == GpuResult::Success);
                    const size_t x_tiles = (bytes + 63u) / 64u;
                    const size_t block_bytes = size_t{block_rows} * 64u;
                    for (uint32_t y = 0; y < h; ++y) {
                        const size_t base = (y / block_rows) * x_tiles * block_bytes + ((y % block_rows) / 8u) * 512u;
                        for (uint32_t x = 0; x < bytes; ++x) {
                            const size_t off = base + (x / 64u) * block_bytes +
                                               BlockLinear::IntraGobOffset(x % 64u, y % 8u);
                            assert(out[1 + size_t{y} * bytes + x] == src[1 + off]);
                        }
                    }
                    assert(out.front() == 0xa5 && out.back() == 0xa5);
                    assert(BlockLinear::DeswizzleToLinear(src.data() + 1, *size, out.data() + 1, out_size - 1,
                                                         w, h, bpb, bh) == GpuResult::InvalidArgument);
                }
            }
        }
    }
}

void TestBoundedResourceManager() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    MemoryBudgetConfig cfg;
    cfg.max_gpu_memory_bytes = 64 * 1024; // 64 KiB tight budget
    cfg.max_buffers = 2;
    cfg.max_textures = 2;
    GpuMemoryBudget budget{cfg};
    GpuResourceManager mgr{caps, budget};

    uint32_t b1 = 0, b2 = 0, b3 = 0;
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &b1) == GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &b2) == GpuResult::Success);
    // 3rd buffer hits max_buffers = 2 -> must NOT leak budget!
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &b3) == GpuResult::ResourceLimitReached);
    assert(budget.UsedGpuBytes() == 2048 && mgr.BufferCount() == 2);

    assert(mgr.DestroyBuffer(b1) == GpuResult::Success);
    assert(mgr.DestroyBuffer(b1) == GpuResult::NotFound); // stale handle rejected
    assert(budget.UsedGpuBytes() == 1024 && mgr.BufferCount() == 1);

    uint32_t t1 = 0, t2 = 0;
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .format = NvnFormat::RGBA8_UNORM}, &t1) ==
           GpuResult::Success); // 16 KiB
    // ASTC is unsupported on N100
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .format = NvnFormat::ASTC_4x4_UNORM}, &t2) ==
           GpuResult::UnsupportedFormat);
    // 256x256 RGBA8 = 256 KiB > remaining budget -> must fail with OutOfMemory and NOT consume texture handle slot
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 256, .height = 256, .format = NvnFormat::RGBA8_UNORM}, &t2) ==
           GpuResult::OutOfMemory);
    assert(mgr.TextureCount() == 1);

    assert(mgr.DestroyTexture(t1) == GpuResult::Success);
    assert(mgr.DestroyBuffer(b2) == GpuResult::Success);
    assert(budget.UsedGpuBytes() == 0);
    std::printf("nvn bounded resource manager: passed\n");
}


void TestDefectRegressions() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();

    // Regression 1: GpuResourceManager::DestroyAll() must release tracked GPU memory budget.
    {
        MemoryBudgetConfig cfg;
        cfg.max_gpu_memory_bytes = 64 * 1024;
        GpuMemoryBudget budget{cfg};
        {
            GpuResourceManager mgr{caps, budget};
            uint32_t b1 = 0, t1 = 0;
            assert(mgr.CreateBuffer(GpuBufferDesc{.size = 4096}, &b1) == GpuResult::Success);
            assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .format = NvnFormat::RGBA8_UNORM}, &t1) ==
                   GpuResult::Success);
            assert(budget.UsedGpuBytes() == 4096 + 16384);
            mgr.DestroyAll();
            assert(mgr.BufferCount() == 0 && mgr.TextureCount() == 0);
            assert(mgr.TrackedGpuBytes() == 0);
            assert(budget.UsedGpuBytes() == 0);
        }
        assert(budget.UsedGpuBytes() == 0);
    }

    // Regression 2: CreateTexture with mip_levels == 33 (or > bit_width(max_dim)) must fail without shift UB.
    {
        GpuMemoryBudget budget{};
        GpuResourceManager mgr{caps, budget};
        uint32_t t = 0;
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .mip_levels = 33, .format = NvnFormat::RGBA8_UNORM}, &t) ==
               GpuResult::InvalidArgument);
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .mip_levels = 8, .format = NvnFormat::RGBA8_UNORM}, &t) ==
               GpuResult::InvalidArgument); // 64x64 has max 7 mips
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .mip_levels = 7, .format = NvnFormat::RGBA8_UNORM}, &t) ==
               GpuResult::Success);
        assert(budget.UsedGpuBytes() > 0);
        assert(mgr.DestroyTexture(t) == GpuResult::Success);
        assert(budget.UsedGpuBytes() == 0);
    }

    // Regression 3: CalculateBlockLinearSize must reject integer overflow (2^31 x 2^31 x 4) instead of returning 0.
    {
        const uint32_t huge = 1u << 31;
        assert(!BlockLinear::CalculateBlockLinearSize(huge, huge, 4, 0).has_value());
        assert(!BlockLinear::CalculateBlockLinearSize(huge, huge, 4, 4).has_value());
        uint8_t dummy[16]{};
        assert(BlockLinear::DeswizzleToLinear(dummy, sizeof(dummy), dummy, sizeof(dummy), huge, huge, 4, 0) ==
               GpuResult::InvalidArgument);
    }

    // Regression 4: CreateBuffer / CreateTexture integer overflow checks.
    {
        GpuMemoryBudget budget{};
        GpuResourceManager mgr{caps, budget};
        uint32_t h = 0;
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = UINT64_MAX - 10}, &h) == GpuResult::OutOfMemory);
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 1u << 30, .height = 1u << 30, .layers = 16, .format = NvnFormat::RGBA16F}, &h) ==
               GpuResult::OutOfMemory);
        assert(budget.UsedGpuBytes() == 0);
    }

    std::printf("nvn defect regressions: passed\n");
}


void TestConcurrentDestroyAndDestroyAll() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    GpuMemoryBudget budget{};
    GpuResourceManager mgr{caps, budget};

    for (int round = 0; round < 200; ++round) {
        std::vector<uint32_t> handles;
        for (int i = 0; i < 16; ++i) {
            uint32_t h = 0;
            assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &h) == GpuResult::Success);
            handles.push_back(h);
        }
        std::thread t1([&] {
            for (uint32_t h : handles) (void)mgr.DestroyBuffer(h);
        });
        std::thread t2([&] {
            mgr.DestroyAll();
        });
        t1.join();
        t2.join();
        assert(mgr.BufferCount() == 0);
        assert(mgr.TrackedGpuBytes() == 0);
        assert(budget.UsedGpuBytes() == 0);
    }
    std::printf("nvn concurrent destroy & DestroyAll: passed\n");
}


void TestLifetimeTiedBudgetAccounting() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    GpuMemoryBudget budget{};
    GpuResourceManager mgr{caps, budget};

    uint32_t b = 0, t = 0;
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &b) == GpuResult::Success);
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .format = NvnFormat::RGBA8_UNORM}, &t) ==
           GpuResult::Success);

    auto retained_buf = mgr.GetBuffer(b);
    auto retained_tex = mgr.GetTexture(t);
    assert(retained_buf && retained_tex);
    const uint64_t expected_bytes = 1024 + 16384;
    assert(budget.UsedGpuBytes() == expected_bytes);

    // Destroying handles removes them from HandleTable, but budget stays held while shared_ptr references remain alive!
    assert(mgr.DestroyBuffer(b) == GpuResult::Success);
    assert(mgr.DestroyTexture(t) == GpuResult::Success);
    assert(mgr.BufferCount() == 0 && mgr.TextureCount() == 0);
    assert(budget.UsedGpuBytes() == expected_bytes);

    retained_buf.reset();
    assert(budget.UsedGpuBytes() == 16384);
    retained_tex.reset();
    assert(budget.UsedGpuBytes() == 0);
    assert(mgr.TrackedGpuBytes() == 0);

    // Retained GpuBuffer outlives BOTH GpuResourceManager and GpuMemoryBudget (must NOT trigger ASan UAF).
    {
        std::shared_ptr<GpuBuffer> survivor;
        {
            GpuMemoryBudget ephemeral_budget{};
            GpuResourceManager ephemeral_mgr{caps, ephemeral_budget};
            uint32_t bh = 0;
            assert(ephemeral_mgr.CreateBuffer(GpuBufferDesc{.size = 2048}, &bh) == GpuResult::Success);
            survivor = ephemeral_mgr.GetBuffer(bh);
        }
        assert(survivor && survivor->allocated_bytes == 2048);
        survivor.reset(); // Releases after budget & mgr are already destroyed
    }
    std::printf("nvn lifetime-tied budget accounting: passed\n");
}


void TestStagingRing() {
    MemoryBudgetConfig cfg;
    cfg.max_staging_bytes = 4096;
    GpuMemoryBudget budget{cfg};

    StagingRing ring{budget, 2048};
    assert(ring.Initialize() == GpuResult::Success);
    assert(budget.UsedStagingBytes() == 2048);

    StagingRing::Allocation a1, a2, a3;
    assert(ring.Allocate(1024, 256, &a1) == GpuResult::Success && a1.offset == 0);
    ring.MarkFrameEnd(1);
    assert(ring.Allocate(1024, 256, &a2) == GpuResult::Success && a2.offset == 1024);
    ring.MarkFrameEnd(2);

    // Ring is full -> Allocate must fail with OutOfMemory
    assert(ring.Allocate(256, 256, &a3) == GpuResult::OutOfMemory);

    // Reclaim frame 1 -> 1024 bytes at offset 0 freed, wrap-around succeeds!
    ring.ReclaimCompletedFrame(1);
    assert(ring.Allocate(512, 256, &a3) == GpuResult::Success && a3.offset == 0);


    // Regression: UINT64_MAX overflow rejected
    assert(ring.Allocate(UINT64_MAX, 256, &a3) == GpuResult::OutOfMemory);
    assert(ring.Allocate(UINT64_MAX - 10, 256, &a3) == GpuResult::OutOfMemory);

    // Regression: Full ring where head == 0 == tail must report UsedBytes() == Capacity(), NOT 0!
    assert(ring.MarkFrameEnd(3) == GpuResult::Success);
    ring.ReclaimCompletedFrame(3);
    assert(ring.UsedBytes() == 0);
    StagingRing::Allocation full_a;
    assert(ring.Allocate(2048, 256, &full_a) == GpuResult::Success);
    assert(ring.MarkFrameEnd(4) == GpuResult::Success);
    assert(ring.UsedBytes() == 2048);
    assert(ring.Allocate(256, 256, &a3) == GpuResult::OutOfMemory);
    ring.ReclaimCompletedFrame(4);
    assert(ring.UsedBytes() == 0);

    ring.Shutdown();
    assert(budget.UsedStagingBytes() == 0);
    std::printf("nvn staging ring: passed\n");
}

void TestStagingFrameQueue() {
    MemoryBudgetConfig cfg;
    cfg.max_staging_bytes = 4096;
    GpuMemoryBudget budget{cfg};
    StagingRing ring{budget, 4096};
    StagingRing::Allocation a;
    constexpr uint64_t pending = StagingRing::MaxPendingFrames;
    for (unsigned restart = 0; restart < 2; ++restart) {
        assert(ring.Initialize() == GpuResult::Success);
        assert(ring.MarkFrameEnd(0) == GpuResult::InvalidArgument);
        for (uint64_t i = 1; i <= pending; ++i) {
            assert(ring.Allocate(256, 256, &a) == GpuResult::Success);
            assert(ring.MarkFrameEnd(2 * i) == GpuResult::Success);
        }
        assert(ring.MarkFrameEnd(2 * (pending + 1)) == GpuResult::ResourceLimitReached);
        assert(ring.MarkFrameEnd(2 * pending) == GpuResult::InvalidArgument);
        ring.ReclaimCompletedFrame(1);
        assert(ring.UsedBytes() == 4096);
        // Reclaim one and append one while the queue remains full. This exercises
        // repeated wraparound and retries the ID rejected while full.
        for (uint64_t i = 1; i <= 3 * pending; ++i) {
            ring.ReclaimCompletedFrame(2 * i + 1);
            assert(ring.UsedBytes() == 4096 - 256);
            ring.ReclaimCompletedFrame(2 * i);
            assert(ring.UsedBytes() == 4096 - 256);
            assert(ring.Allocate(256, 256, &a) == GpuResult::Success);
            assert(a.offset == ((i - 1) % pending) * 256);
            assert(ring.MarkFrameEnd(2 * (i + pending)) == GpuResult::Success);
        }
        ring.ReclaimCompletedFrame(7 * pending + 1);
        assert(ring.UsedBytes() == (pending / 2) * 256);
        ring.ReclaimCompletedFrame(8 * pending);
        assert(ring.UsedBytes() == 0);
        assert(ring.MarkFrameEnd(8 * pending) == GpuResult::InvalidArgument);

        // Reset with a marker still pending, then reuse frame IDs after init.
        assert(ring.Allocate(256, 256, &a) == GpuResult::Success && a.offset == 0);
        assert(ring.MarkFrameEnd(8 * pending + 2) == GpuResult::Success);
        ring.Shutdown();
        assert(budget.UsedStagingBytes() == 0);
        assert(ring.MarkFrameEnd(8 * pending + 4) == GpuResult::InvalidArgument);
    }
}

} // namespace

int main() {
    TestCapsAndBudget();
    TestGpuAddressSpace();
    TestFormatMapping();
    TestBlockLinearDeswizzle();
    TestBlockLinearGobAndSectorBoundaries();
    TestBoundedResourceManager();
    TestDefectRegressions();
    TestConcurrentDestroyAndDestroyAll();
    TestLifetimeTiedBudgetAccounting();
    TestStagingRing();
    TestStagingFrameQueue();
    std::printf("nvn_gpu_core: all tests passed\n");
    return 0;
}
