// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn/nvn_command_state.h (Phase 14 components 8-12).
#include "../nvn/nvn_command_state.h"

#include <cassert>
#include <cstdio>
#include <limits>

using namespace KartRuntime::Nvn;

namespace {

void TestPipelineAndDescriptorBounds() {
    PipelineCache cache{2};
    uint64_t p1 = 0, p2 = 0, p3 = 0;

    GraphicsPipelineKey k1{.vertex_shader_id = 1, .fragment_shader_id = 2};
    GraphicsPipelineKey k2{.vertex_shader_id = 1, .fragment_shader_id = 3};
    assert(cache.GetOrCreateGraphics(k1, &p1) == GpuResult::Success);
    assert(cache.GetOrCreateGraphics(k1, &p2) == GpuResult::Success && p1 == p2); // cache hit
    assert(cache.GetOrCreateGraphics(k2, &p2) == GpuResult::Success && p2 != p1);
    assert(cache.GetOrCreateCompute(10, &p3) == GpuResult::ResourceLimitReached); // bounded at 2
    assert(cache.Count() == 2);

    DescriptorAllocator desc{2};
    uint64_t s1 = 0, s2 = 0, s3 = 0;
    assert(desc.AllocateSet(&s1) == GpuResult::Success);
    assert(desc.AllocateSet(&s2) == GpuResult::Success);
    assert(desc.AllocateSet(&s3) == GpuResult::ResourceLimitReached);
    desc.ResetFrame();
    assert(desc.Allocated() == 0);
    assert(desc.AllocateSet(&s3) == GpuResult::Success);
    std::printf("nvn pipeline & descriptor bounds: passed\n");
}

void TestRenderPassDrawsAndBarriers() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    GpuMemoryBudget budget{};
    GpuResourceManager mgr{caps, budget};
    PipelineCache cache{16};
    DescriptorAllocator desc{32};
    CommandRecorder cmd{mgr, cache, desc};

    uint32_t color_tex = 0, depth_tex = 0, wrong_size_tex = 0, ibuf = 0, vbuf = 0, ubo = 0;
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 1280, .height = 720, .format = NvnFormat::RGBA8_UNORM}, &color_tex) ==
           GpuResult::Success);
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 1280, .height = 720, .format = NvnFormat::D24S8}, &depth_tex) ==
           GpuResult::Success);
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 640, .height = 360, .format = NvnFormat::RGBA8_UNORM}, &wrong_size_tex) ==
           GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &ibuf) == GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 4096}, &vbuf) == GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 256}, &ubo) == GpuResult::Success);

    // Negative render pass checks
    assert(cmd.EndRenderPass() == GpuResult::InvalidArgument);
    assert(cmd.BeginRenderPass(RenderPassDesc{}) == GpuResult::InvalidArgument);
    RenderPassDesc rp_bad_fmt; rp_bad_fmt.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = depth_tex});
    assert(cmd.BeginRenderPass(rp_bad_fmt) == GpuResult::UnsupportedFormat); // depth format in color slot
    RenderPassDesc rp_bad_sz; rp_bad_sz.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = color_tex});
    rp_bad_sz.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = wrong_size_tex});
    assert(cmd.BeginRenderPass(rp_bad_sz) == GpuResult::InvalidArgument); // mismatched dimensions

    // Barriers
    assert(cmd.TransitionTexture(999999u, ResourceLayout::ColorAttachment) == GpuResult::NotFound);
    assert(cmd.TransitionTexture(color_tex, ResourceLayout::ColorAttachment) == GpuResult::Success);
    assert(cmd.TransitionTexture(depth_tex, ResourceLayout::DepthStencilAttachment) == GpuResult::Success);

    // Valid render pass + state + DrawArrays + DrawIndexed
    RenderPassDesc rp;
    rp.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = color_tex});
    rp.depth_attachment = DepthAttachmentDesc{.texture_handle = depth_tex};
    assert(cmd.BeginRenderPass(rp) == GpuResult::Success);
    assert(cmd.BeginRenderPass(rp) == GpuResult::InvalidArgument); // no nested render pass

    cmd.BindShaders(101, 202, 303);
    assert(cmd.SetViewport(0, Viewport{.width = 1280.0f, .height = 720.0f}) == GpuResult::Success);
    assert(cmd.SetScissor(0, ScissorRect{.x = 0, .y = 0, .width = 1280, .height = 720}) == GpuResult::Success);
    assert(cmd.BindVertexBuffer(0, vbuf, 0, 32) == GpuResult::Success);
    assert(cmd.BindUniformBuffer(0, ubo, 0, 256) == GpuResult::Success);
    assert(cmd.BindTexture(0, color_tex) == GpuResult::Success);
    assert(cmd.BindIndexBuffer(ibuf, 0, 4) == GpuResult::Success);

    assert(cmd.DrawArrays(PrimitiveTopology::TriangleList, 0, 36, 1) == GpuResult::Success);
    assert(cmd.DrawIndexed(PrimitiveTopology::TriangleList, 256, 0, 0, 1) == GpuResult::Success);
    // Out-of-bounds index draw: 257 * 4 = 1028 > 1024
    assert(cmd.DrawIndexed(PrimitiveTopology::TriangleList, 257, 0, 0, 1) == GpuResult::InvalidArgument);
    // Compute dispatch disallowed inside render pass
    assert(cmd.DispatchCompute(1, 1, 1) == GpuResult::InvalidArgument);

    assert(cmd.EndRenderPass() == GpuResult::Success);
    assert(cmd.TransitionTexture(color_tex, ResourceLayout::Present) == GpuResult::Success);
    assert(cmd.DispatchCompute(8, 8, 1) == GpuResult::Success);
    assert(!cmd.Commands().empty());
    // Verify immutable DrawStateSnapshot captured all viewports, scissors, index binding, and render targets.
    bool saw_indexed = false;
    for (const auto& c : cmd.Commands()) {
        if (c.kind == RenderCommandKind::DrawIndexed) {
            saw_indexed = true;
            const auto* snap = cmd.SnapshotOf(c); assert(snap != nullptr);
            assert(snap->viewports[0].width == 1280.0f);
            assert(snap->scissors[0].width == 1280);
            assert(snap->index_buffer_handle == ibuf && snap->index_elem_size == 4);
            assert(snap->color_target_count == 1 && snap->color_targets[0] == color_tex);
            assert(snap->depth_target == depth_tex);
        }
    }
    assert(saw_indexed);

    std::printf("nvn render pass, draws, dispatch & barriers: passed (%zu commands)\n", cmd.Commands().size());
}


void TestAdversarialCommandStateRegressions() {
    const auto caps = VulkanDeviceCaps::IntelN100Anv();
    GpuMemoryBudget budget{};
    GpuResourceManager mgr{caps, budget};
    PipelineCache cache{16};
    DescriptorAllocator desc{32};
    CommandRecorder cmd{mgr, cache, desc, 6}; // tight max_commands = 6

    uint32_t color_tex = 0, vbuf = 0, ubo = 0;
    assert(mgr.CreateTexture(GpuTextureDesc{.width = 64, .height = 64, .format = NvnFormat::RGBA8_UNORM}, &color_tex) ==
           GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 128}, &vbuf) == GpuResult::Success);
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 64}, &ubo) == GpuResult::Success);

    // Regression 1: SetViewport rejects NaN/Inf dimensions and non-finite coords.
    const float qnan = std::numeric_limits<float>::quiet_NaN();
    const float inf = std::numeric_limits<float>::infinity();
    assert(cmd.SetViewport(0, Viewport{.width = qnan, .height = 100.0f}) == GpuResult::InvalidArgument);
    assert(cmd.SetViewport(0, Viewport{.width = 100.0f, .height = qnan}) == GpuResult::InvalidArgument);
    assert(cmd.SetViewport(0, Viewport{.x = inf, .width = 100.0f, .height = 100.0f}) == GpuResult::InvalidArgument);

    // Regression 2: SetViewport validates depth range [0.0, 1.0] and finiteness.
    assert(cmd.SetViewport(0, Viewport{.width = 100.0f, .height = 100.0f, .min_depth = -0.1f, .max_depth = 1.0f}) ==
           GpuResult::InvalidArgument);
    assert(cmd.SetViewport(0, Viewport{.width = 100.0f, .height = 100.0f, .min_depth = 0.0f, .max_depth = 1.5f}) ==
           GpuResult::InvalidArgument);
    assert(cmd.SetViewport(0, Viewport{.width = 100.0f, .height = 100.0f, .min_depth = qnan, .max_depth = 1.0f}) ==
           GpuResult::InvalidArgument);

    // Regression 3: DrawArrays rejects vertex accesses beyond bound vertex buffer.
    RenderPassDesc rp;
    rp.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = color_tex});
    assert(cmd.BeginRenderPass(rp) == GpuResult::Success); // cmd count = 1
    cmd.BindShaders(1, 2);
    assert(cmd.BindVertexBuffer(0, vbuf, 0, 32) == GpuResult::Success); // 128 bytes = max 4 vertices of stride 32
    assert(cmd.SetVertexAttrib(0, VertexAttrib{.location = 0, .binding = 0, .offset = 0, .format = NvnFormat::RGBA8_UNORM, .enabled = true}) ==
           GpuResult::Success);
    assert(cmd.DrawArrays(PrimitiveTopology::TriangleList, 0, 5, 1) == GpuResult::InvalidArgument); // 5 * 32 = 160 > 128
    assert(cmd.DrawArrays(PrimitiveTopology::TriangleList, 0, 4, 1) == GpuResult::Success);         // cmd count = 3 (1 + 2)

    // Regression 4: Draw commands fail if bound buffer or render target was destroyed.
    assert(mgr.DestroyBuffer(vbuf) == GpuResult::Success);
    assert(cmd.DrawArrays(PrimitiveTopology::TriangleList, 0, 4, 1) == GpuResult::NotFound);

    // Rebind live vbuf, destroy render target -> DrawArrays must fail with NotFound.
    uint32_t vbuf2 = 0;
    assert(mgr.CreateBuffer(GpuBufferDesc{.size = 128}, &vbuf2) == GpuResult::Success);
    assert(cmd.BindVertexBuffer(0, vbuf2, 0, 32) == GpuResult::Success);
    assert(mgr.DestroyTexture(color_tex) == GpuResult::Success);
    assert(cmd.DrawArrays(PrimitiveTopology::TriangleList, 0, 4, 1) == GpuResult::NotFound);
    assert(cmd.EndRenderPass() == GpuResult::Success); // cmd count = 4

    // Regression 5: Transactional command-list exhaustion (max_commands = 6, currently 4 used; DrawArrays needs 2, Dispatch needs 2).
    // Fill 1 slot with SetViewport -> 5 used, 1 remaining.
    assert(cmd.SetViewport(0, Viewport{.width = 64.0f, .height = 64.0f}) == GpuResult::Success); // cmd count = 5
    const size_t desc_before = desc.Allocated();
    // DispatchCompute needs 2 slots (BindComputePipeline + DispatchCompute) -> must fail atomically!
    assert(cmd.DispatchCompute(1, 1, 1) == GpuResult::ResourceLimitReached);
    assert(cmd.Commands().size() == 5);        // NO partial BindComputePipeline left behind
    assert(desc.Allocated() == desc_before);   // NO descriptor set leaked

    std::printf("nvn adversarial command/state regressions: passed\n");
}

} // namespace

int main() {
    TestPipelineAndDescriptorBounds();
    TestRenderPassDrawsAndBarriers();
    TestAdversarialCommandStateRegressions();
    std::printf("nvn_command_state: all tests passed\n");
    return 0;
}
