// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn/swapchain_present.h and shader_pipeline_cache.h (Phase 14 components 13 & 14).
#include "../nvn/shader_pipeline_cache.h"
#include "../nvn/swapchain_present.h"

#include <cassert>
#include <cstdio>
#include <vector>

using namespace KartRuntime::Nvn;

namespace {

std::vector<uint32_t> MakeValidSpirv(uint32_t imm_val) {
    ShaderProgramIr ir;
    ir.stage = ShaderStage::Vertex;
    IrOp mv;
    mv.opcode = IrOpcode::Mov;
    mv.dst_reg = 0;
    mv.src0 = IrOperand::Imm(imm_val);
    IrOp ex;
    ex.opcode = IrOpcode::Exit;
    ir.ops = {mv, ex};
    SpirvTranslator t;
    auto r = t.Translate(ir);
    assert(r.status == GpuResult::Success);
    return r.words;
}

void TestSwapchainLifecycleAndAcquirePresent() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    GpuMemoryBudget budget{};
    GpuResourceManager mgr{caps, budget};
    SwapchainManager sc{mgr};

    // Invalid configs rejected
    assert(sc.Create(SwapchainConfig{.width = 0, .height = 720, .image_count = 3}) == GpuResult::InvalidArgument);
    assert(sc.Create(SwapchainConfig{.width = 1280, .height = 720, .image_count = 1}) == GpuResult::InvalidArgument);
    assert(sc.Create(SwapchainConfig{.width = 1280, .height = 720, .image_count = 5}) == GpuResult::InvalidArgument);
    assert(sc.Create(SwapchainConfig{.width = 1280, .height = 720, .image_count = 3, .format = NvnFormat::D24S8}) ==
           GpuResult::UnsupportedFormat);

    // Valid 1280x720 triple-buffered swapchain
    assert(sc.Create(SwapchainConfig{.width = 1280, .height = 720, .image_count = 3, .format = NvnFormat::BGRA8_UNORM}) ==
           GpuResult::Success);
    assert(sc.IsCreated() && sc.ImageCount() == 3);
    assert(mgr.TextureCount() == 3);
    const uint64_t bytes_720p = budget.UsedGpuBytes();
    assert(bytes_720p == 3ull * 1280 * 720 * 4);

    // Double create rejected
    assert(sc.Create(SwapchainConfig{}) == GpuResult::InvalidArgument);

    // Acquire & present across 3 frames-in-flight
    uint32_t img0 = 0, tex0 = 0, img1 = 0, tex1 = 0;
    assert(sc.AcquireNextImage(0, &img0, &tex0) == GpuResult::Success);
    assert(sc.AcquireNextImage(0, &img1, &tex1) == GpuResult::InvalidArgument); // slot 0 already acquired
    assert(sc.AcquireNextImage(1, &img1, &tex1) == GpuResult::Success && img0 != img1 && tex0 != tex1);
    assert(sc.Present(0, img1) == GpuResult::InvalidArgument); // wrong image index for slot 0
    assert(sc.Present(0, img0) == GpuResult::Success);
    assert(sc.Present(1, img1) == GpuResult::Success);
    assert(sc.TotalPresents() == 2);

    // Resize frees old 720p images and allocates 1080p images cleanly
    assert(sc.Resize(1920, 1080) == GpuResult::Success);
    assert(mgr.TextureCount() == 3);
    const uint64_t expected_1080p = 3ull * ((1920ull * 1080 * 4 + 4095ull) & ~4095ull);
    assert(budget.UsedGpuBytes() == expected_1080p);

    sc.Destroy();
    assert(!sc.IsCreated() && mgr.TextureCount() == 0 && budget.UsedGpuBytes() == 0);
    std::printf("nvn swapchain & present: passed\n");
}

void TestPersistentShaderCacheBudgetAndSerialization() {
    auto spv1 = MakeValidSpirv(1);
    auto spv2 = MakeValidSpirv(2);
    auto spv3 = MakeValidSpirv(3);
    const uint64_t one_entry_bytes = PersistentShaderCache::EntryFootprint(spv1.size());

    // Budget fits at most 2 entries -> 3rd Put must evict LRU entry (k1) without exceeding max_bytes.
    PersistentShaderCache cache{one_entry_bytes * 2};
    const ShaderCacheKey k1{0x1111, ShaderStage::Vertex};
    const ShaderCacheKey k2{0x2222, ShaderStage::Vertex};
    const ShaderCacheKey k3{0x3333, ShaderStage::Vertex};

    assert(cache.Put(k1, spv1) == GpuResult::Success);
    assert(cache.Put(k2, spv2) == GpuResult::Success);
    assert(cache.EntryCount() == 2 && cache.UsedBytes() <= one_entry_bytes * 2);

    // Touch k1 so k2 becomes LRU, then insert k3 -> k2 evicted, k1 and k3 retained!
    assert(cache.Get(k1).has_value());
    assert(cache.Put(k3, spv3) == GpuResult::Success);
    assert(cache.EntryCount() == 2);
    assert(cache.Get(k1).has_value());
    assert(!cache.Get(k2).has_value());
    assert(cache.Get(k3).has_value());

    // Invalid SPIR-V rejected
    assert(cache.Put(ShaderCacheKey{0x4444, ShaderStage::Vertex}, {0x1234u}) == GpuResult::InvalidArgument);

    // Serialize -> Deserialize round-trip
    auto blob = cache.Serialize();
    PersistentShaderCache restored{one_entry_bytes * 2};
    assert(restored.Deserialize(blob.data(), blob.size()) == GpuResult::Success);
    assert(restored.EntryCount() == 2);
    assert(restored.Get(k1) == spv1);
    assert(restored.Get(k3) == spv3);

    // Corrupted checksum -> fail-closed
    auto bad_blob = blob;
    bad_blob[bad_blob.size() / 2] ^= 0xFFu;
    assert(restored.Deserialize(bad_blob.data(), bad_blob.size()) == GpuResult::InvalidArgument);

    // Tighter budget on load -> OutOfMemory
    PersistentShaderCache too_small{one_entry_bytes};
    assert(too_small.Deserialize(blob.data(), blob.size()) == GpuResult::OutOfMemory);
    std::printf("nvn persistent shader cache: passed\n");
}


void TestSwapchainAndCacheDefectRegressions() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();

    // Regression 1: AcquireNextImage must search bounded image inventory when cursor image is occupied.
    {
        GpuMemoryBudget budget{};
        GpuResourceManager mgr{caps, budget};
        SwapchainManager sc{mgr};
        assert(sc.Create(SwapchainConfig{.width = 640, .height = 480, .image_count = 3}) == GpuResult::Success);

        uint32_t i0 = 0, t0 = 0, i1 = 0, t1 = 0, i2 = 0, t2 = 0;
        assert(sc.AcquireNextImage(0, &i0, &t0) == GpuResult::Success); // acquires 0, cursor=1
        assert(sc.AcquireNextImage(1, &i1, &t1) == GpuResult::Success); // acquires 1, cursor=2
        assert(sc.Present(1, i1) == GpuResult::Success);                // frees 1 while 0 is STILL occupied!
        // Acquire on slot 2 -> acquires 2, cursor=0. Now 0 and 2 are occupied, 1 is free, cursor points to 0 (occupied)!
        assert(sc.AcquireNextImage(2, &i2, &t2) == GpuResult::Success);
        assert(sc.Present(2, i2) == GpuResult::Success);
        // Re-acquire slot 2 while cursor=0 (occupied by slot 0) -> must skip 0 and pick 1!
        assert(sc.AcquireNextImage(2, &i2, &t2) == GpuResult::Success);
        assert(i2 == 1);
        assert(sc.Present(0, i0) == GpuResult::Success);
        assert(sc.Present(2, i2) == GpuResult::Success);
        sc.Destroy();
    }

    // Regression 2: Resize must be failure-safe (preserve previous swapchain if new allocation fails).
    {
        MemoryBudgetConfig cfg;
        // 64x64 RGBA8 = 16 KiB/img -> 3 images = 48 KiB. Budget = 64 KiB -> Resize to 128x128 (64 KiB * 3 = 192 KiB) fails!
        cfg.max_gpu_memory_bytes = 64 * 1024;
        GpuMemoryBudget budget{cfg};
        GpuResourceManager mgr{caps, budget};
        SwapchainManager sc{mgr};
        assert(sc.Create(SwapchainConfig{.width = 64, .height = 64, .image_count = 3}) == GpuResult::Success);
        const uint64_t prev_used = budget.UsedGpuBytes();
        assert(sc.Resize(128, 128) == GpuResult::OutOfMemory);
        // Previous 64x64 swapchain must remain completely intact!
        assert(sc.IsCreated() && sc.Config().width == 64 && sc.Config().height == 64);
        assert(mgr.TextureCount() == 3 && budget.UsedGpuBytes() == prev_used);
        uint32_t img = 0, tex = 0;
        assert(sc.AcquireNextImage(0, &img, &tex) == GpuResult::Success);
        assert(sc.Present(0, img) == GpuResult::Success);
        sc.Destroy();
    }

    // Regression 4: PersistentShaderCache::Deserialize rejects duplicate keys and preserves previous cache on failure.
    {
        auto spv1 = MakeValidSpirv(1);
        const uint64_t fp = PersistentShaderCache::EntryFootprint(spv1.size());
        PersistentShaderCache cache{fp * 4};
        const ShaderCacheKey k_existing{0x9999, ShaderStage::Vertex};
        assert(cache.Put(k_existing, spv1) == GpuResult::Success);

        // Craft a valid-checksum stream with 2 entries sharing the exact same ShaderCacheKey.
        PersistentShaderCache tmp{fp * 4};
        assert(tmp.Put(ShaderCacheKey{0x1111, ShaderStage::Vertex}, spv1) == GpuResult::Success);
        assert(tmp.Put(ShaderCacheKey{0x2222, ShaderStage::Vertex}, spv1) == GpuResult::Success);
        auto blob = tmp.Serialize();
        // Overwrite the second entry's code_hash (offset: 12 + (16 + spv1.size()*4) ) to equal 0x1111, then recompute checksum.
        const size_t second_entry_off = 12 + 16 + spv1.size() * 4;
        const uint64_t dup_hash = 0x2222;
        std::memcpy(blob.data() + second_entry_off, &dup_hash, 8);
        // Recompute FNV-1a checksum
        uint64_t h = 14695981039346656037ull;
        for (size_t i = 0; i < blob.size() - 8; ++i) {
            h ^= blob[i];
            h *= 1099511628211ull;
        }
        std::memcpy(blob.data() + blob.size() - 8, &h, 8);

        assert(cache.Deserialize(blob.data(), blob.size()) == GpuResult::InvalidArgument);
        // Previous cache state must be preserved!
        assert(cache.EntryCount() == 1 && cache.Get(k_existing).has_value());
    }

    std::printf("nvn swapchain & cache regressions: passed\n");
}

} // namespace

int main() {
    TestSwapchainLifecycleAndAcquirePresent();
    TestPersistentShaderCacheBudgetAndSerialization();
    TestSwapchainAndCacheDefectRegressions();
    std::printf("nvn_swapchain_cache: all tests passed\n");
    return 0;
}
