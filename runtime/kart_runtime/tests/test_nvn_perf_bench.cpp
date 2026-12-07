// SPDX-License-Identifier: GPL-3.0-or-later
// Performance micro-benchmark & zero-steady-state-allocation verification for kart_runtime/nvn (Intel N100 target).
#include "../nvn/gpu_resources.h"
#include "../nvn/nvn_command_state.h"

#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <vector>

namespace {
std::atomic<bool> g_count_allocs{false};
std::atomic<uint64_t> g_alloc_count{0};
} // namespace

[[gnu::noinline]] void* operator new(std::size_t sz) {
    if (g_count_allocs.load(std::memory_order_relaxed)) {
        g_alloc_count.fetch_add(1, std::memory_order_relaxed);
    }
    void* p = std::malloc(sz == 0 ? 1 : sz);
    if (!p) throw std::bad_alloc();
    return p;
}

[[gnu::noinline]] void operator delete(void* p) noexcept { std::free(p); }
[[gnu::noinline]] void operator delete(void* p, std::size_t) noexcept { std::free(p); }

using namespace KartRuntime::Nvn;

int main() {
    using Clock = std::chrono::steady_clock;

    // 1. CommandRecorder steady-state draw throughput & ZERO heap allocations after warmup
    {
        const auto caps = VulkanDeviceCaps::IntelN100Anv();
        GpuMemoryBudget budget{};
        GpuResourceManager mgr{caps, budget};
        PipelineCache cache{2048};
        DescriptorAllocator desc{4096};
        CommandRecorder cmd{mgr, cache, desc};

        uint32_t color = 0, ibuf = 0, vbuf = 0, ubo = 0;
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 1280, .height = 720, .format = NvnFormat::RGBA8_UNORM}, &color) ==
               GpuResult::Success);
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = 65536}, &ibuf) == GpuResult::Success);
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = 65536}, &vbuf) == GpuResult::Success);
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = 4096}, &ubo) == GpuResult::Success);

        cmd.BindShaders(1, 2);
        assert(cmd.BindVertexBuffer(0, vbuf, 0, 32) == GpuResult::Success);
        assert(cmd.BindIndexBuffer(ibuf, 0, 4) == GpuResult::Success);
        assert(cmd.BindUniformBuffer(0, ubo, 0, 256) == GpuResult::Success);

        RenderPassDesc rp;
        rp.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = color});

        // Warmup frame (populates PipelineCache + pre-warmed CommandRecorder buffers)
        desc.ResetFrame();
        cmd.ClearCommands();
        assert(cmd.BeginRenderPass(rp) == GpuResult::Success);
        for (int d = 0; d < 1000; ++d) {
            assert(cmd.DrawIndexed(PrimitiveTopology::TriangleList, 36, 0, 0, 1) == GpuResult::Success);
        }
        assert(cmd.EndRenderPass() == GpuResult::Success);

        // Steady-state frame with instrumented operator new: MUST perform 0 heap allocations!
        g_alloc_count.store(0, std::memory_order_relaxed);
        g_count_allocs.store(true, std::memory_order_release);
        const auto t0 = Clock::now();
        for (int frame = 0; frame < 10; ++frame) {
            desc.ResetFrame();
            cmd.ClearCommands();
            assert(cmd.BeginRenderPass(rp) == GpuResult::Success);
            for (int d = 0; d < 1000; ++d) {
                assert(cmd.DrawIndexed(PrimitiveTopology::TriangleList, 36, 0, 0, 1) == GpuResult::Success);
            }
            assert(cmd.EndRenderPass() == GpuResult::Success);
        }
        const auto us = std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - t0).count();
        g_count_allocs.store(false, std::memory_order_release);

        const uint64_t steady_allocs = g_alloc_count.load(std::memory_order_relaxed);
        assert(steady_allocs == 0);
        std::printf("perf CommandRecorder (10,000 DrawIndexed): %lld us (%.2f us/draw), steady-state allocs=%llu\n",
                    static_cast<long long>(us), static_cast<double>(us) / 10000.0,
                    static_cast<unsigned long long>(steady_allocs));
    }

    // 2. StagingRing suballocation throughput (allocation-free initialization and 100,000 uploads)
    {
        GpuMemoryBudget budget{};
        StagingRing ring{budget, 16ull * 1024 * 1024};
        g_alloc_count.store(0, std::memory_order_relaxed);
        g_count_allocs.store(true, std::memory_order_release);
        assert(ring.Initialize() == GpuResult::Success);
        assert(g_alloc_count.load(std::memory_order_relaxed) == 0);

        const auto t0 = Clock::now();
        for (uint64_t frame = 1; frame <= 100; ++frame) {
            for (int i = 0; i < 1000; ++i) {
                StagingRing::Allocation a;
                assert(ring.Allocate(256, 256, &a) == GpuResult::Success);
            }
            assert(ring.MarkFrameEnd(frame) == GpuResult::Success);
            if (frame >= 3) ring.ReclaimCompletedFrame(frame - 2);
        }
        const auto us = std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - t0).count();
        g_count_allocs.store(false, std::memory_order_release);
        assert(g_alloc_count.load(std::memory_order_relaxed) == 0);
        std::printf("perf StagingRing (100,000 suballocs): %lld us, allocs=0\n", static_cast<long long>(us));
        ring.Shutdown();
    }

    // 3. BlockLinear::DeswizzleToLinear throughput on 1024x1024 RGBA8 (4 MiB)
    {
        const uint32_t w = 1024, h = 1024, bpb = 4, bh = 4;
        const auto src_sz = BlockLinear::CalculateBlockLinearSize(w, h, bpb, bh);
        assert(src_sz.has_value());
        std::vector<uint8_t> src(*src_sz, 0xA5u);
        std::vector<uint8_t> dst(size_t{w} * h * bpb, 0);

        const auto t0 = Clock::now();
        assert(BlockLinear::DeswizzleToLinear(src.data(), src.size(), dst.data(), dst.size(), w, h, bpb, bh) ==
               GpuResult::Success);
        const auto us = std::chrono::duration_cast<std::chrono::microseconds>(Clock::now() - t0).count();
        const double mib_s = us > 0 ? (4.0 * 1e6 / static_cast<double>(us)) : 0.0;
        std::printf("perf BlockLinear deswizzle (4 MiB 1024x1024 RGBA8): %lld us (%.1f MiB/s)\n",
                    static_cast<long long>(us), mib_s);
    }

    std::printf("nvn_perf_bench: passed\n");
    return 0;
}
