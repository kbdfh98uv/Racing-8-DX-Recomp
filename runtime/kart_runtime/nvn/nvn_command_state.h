// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: NVN command/state translation, bounded pipeline/descriptor cache,
// render targets & depth/stencil, transactional draw/dispatch submission, and GPU resource barriers (Phase 14 components 8-12).
//
// Standard library only (tests: tests/test_nvn_command_state.cpp).
#pragma once

#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <memory>
#include <mutex>
#include <optional>
#include <algorithm>
#include <unordered_map>
#include <vector>

#include "gpu_resources.h"

namespace KartRuntime::Nvn {

enum class PrimitiveTopology : uint8_t {
    PointList = 0,
    LineList = 1,
    LineStrip = 2,
    TriangleList = 3,
    TriangleStrip = 4,
};

enum class CompareFunc : uint8_t {
    Never = 0,
    Less = 1,
    Equal = 2,
    LessOrEqual = 3,
    Greater = 4,
    NotEqual = 5,
    GreaterOrEqual = 6,
    Always = 7,
};

enum class CullMode : uint8_t { None = 0, Front = 1, Back = 2 };
enum class FrontFace : uint8_t { CounterClockwise = 0, Clockwise = 1 };

enum class ResourceLayout : uint8_t {
    Undefined = 0,
    General,
    ColorAttachment,
    DepthStencilAttachment,
    ShaderReadOnly,
    TransferSrc,
    TransferDst,
    Present,
};

enum class LoadOp : uint8_t { Load = 0, Clear = 1, DontCare = 2 };
enum class StoreOp : uint8_t { Store = 0, DontCare = 1 };

struct Viewport {
    float x = 0.0f;
    float y = 0.0f;
    float width = 0.0f;
    float height = 0.0f;
    float min_depth = 0.0f;
    float max_depth = 1.0f;
};

struct ScissorRect {
    int32_t x = 0;
    int32_t y = 0;
    uint32_t width = 0;
    uint32_t height = 0;
};

struct VertexAttrib {
    uint32_t location = 0;
    uint32_t binding = 0;
    uint32_t offset = 0;
    NvnFormat format = NvnFormat::RGBA8_UNORM;
    bool enabled = false;

    bool operator==(const VertexAttrib&) const = default;
};

struct VertexBinding {
    uint32_t stride = 0;
    bool instanced = false;

    bool operator==(const VertexBinding&) const = default;
};

struct RasterizerState {
    CullMode cull_mode = CullMode::Back;
    FrontFace front_face = FrontFace::CounterClockwise;
    bool depth_clamp = false;
    bool rasterizer_discard = false;

    bool operator==(const RasterizerState&) const = default;
};

struct DepthStencilState {
    bool depth_test = true;
    bool depth_write = true;
    CompareFunc depth_compare = CompareFunc::Less;
    bool stencil_test = false;

    bool operator==(const DepthStencilState&) const = default;
};

struct ColorBlendAttachment {
    bool blend_enable = false;
    uint8_t color_write_mask = 0xF;

    bool operator==(const ColorBlendAttachment&) const = default;
};

struct ColorAttachmentDesc {
    uint32_t texture_handle = 0;
    LoadOp load_op = LoadOp::Clear;
    StoreOp store_op = StoreOp::Store;
    std::array<float, 4> clear_color{0.0f, 0.0f, 0.0f, 1.0f};
};

struct DepthAttachmentDesc {
    uint32_t texture_handle = 0;
    LoadOp depth_load_op = LoadOp::Clear;
    StoreOp depth_store_op = StoreOp::Store;
    LoadOp stencil_load_op = LoadOp::DontCare;
    StoreOp stencil_store_op = StoreOp::DontCare;
    float clear_depth = 1.0f;
    uint32_t clear_stencil = 0;
};

struct RenderPassDesc {
    static constexpr size_t MaxColorAttachments = 8;
    std::vector<ColorAttachmentDesc> color_attachments;
    std::optional<DepthAttachmentDesc> depth_attachment{};
};

struct GraphicsPipelineKey {
    static constexpr size_t MaxAttribs = 16;
    static constexpr size_t MaxBindings = 16;

    uint64_t vertex_shader_id = 0;
    uint64_t fragment_shader_id = 0;
    PrimitiveTopology topology = PrimitiveTopology::TriangleList;
    RasterizerState raster{};
    DepthStencilState depth_stencil{};
    std::array<ColorBlendAttachment, 8> blend_attachments{};
    std::array<VertexAttrib, MaxAttribs> vertex_attribs{};
    std::array<VertexBinding, MaxBindings> vertex_bindings{};
    std::array<NvnFormat, 8> color_formats{};
    uint8_t color_count = 0;
    NvnFormat depth_format = NvnFormat::None;

    bool operator==(const GraphicsPipelineKey&) const = default;
};

struct GraphicsPipelineKeyHash {
    size_t operator()(const GraphicsPipelineKey& k) const noexcept {
        uint64_t h = 14695981039346656037ull;
        auto mix = [&](uint64_t v) {
            h ^= v;
            h *= 1099511628211ull;
        };
        mix(k.vertex_shader_id);
        mix(k.fragment_shader_id);
        mix(static_cast<uint64_t>(k.topology));
        mix(static_cast<uint64_t>(k.raster.cull_mode) | (uint64_t(k.raster.front_face) << 8) |
            (uint64_t(k.raster.depth_clamp) << 16) | (uint64_t(k.raster.rasterizer_discard) << 17));
        mix(static_cast<uint64_t>(k.depth_stencil.depth_test) | (uint64_t(k.depth_stencil.depth_write) << 1) |
            (uint64_t(k.depth_stencil.depth_compare) << 2) | (uint64_t(k.depth_stencil.stencil_test) << 10));
        mix(k.color_count);
        for (uint8_t i = 0; i < k.color_count && i < 8; ++i) {
            mix(static_cast<uint64_t>(k.color_formats[i]));
            mix(static_cast<uint64_t>(k.blend_attachments[i].blend_enable) |
                (uint64_t(k.blend_attachments[i].color_write_mask) << 1));
        }
        mix(static_cast<uint64_t>(k.depth_format));
        for (const auto& a : k.vertex_attribs) {
            if (!a.enabled) continue;
            mix((uint64_t(a.location) << 32) | (uint64_t(a.binding) << 16) | uint64_t(a.format));
            mix(a.offset);
        }
        for (size_t i = 0; i < k.vertex_bindings.size(); ++i) {
            if (k.vertex_bindings[i].stride == 0) continue;
            mix((uint64_t(i) << 32) | k.vertex_bindings[i].stride | (uint64_t(k.vertex_bindings[i].instanced) << 31));
        }
        return static_cast<size_t>(h);
    }
};

/// Bounded graphics & compute pipeline cache (Component 9).
class PipelineCache {
public:
    explicit PipelineCache(size_t max_pipelines_ = 2048) : max_pipelines{max_pipelines_} {}

    GpuResult GetOrCreateGraphics(const GraphicsPipelineKey& key, uint64_t* out_pipeline_id) {
        if (!out_pipeline_id || key.vertex_shader_id == 0 || key.fragment_shader_id == 0) {
            return GpuResult::InvalidArgument;
        }
        std::scoped_lock lk{mutex};
        if (const auto it = graphics.find(key); it != graphics.end()) {
            *out_pipeline_id = it->second;
            return GpuResult::Success;
        }
        if (graphics.size() + compute.size() >= max_pipelines) return GpuResult::ResourceLimitReached;
        const uint64_t id = next_id++;
        graphics.emplace(key, id);
        *out_pipeline_id = id;
        return GpuResult::Success;
    }

    GpuResult GetOrCreateCompute(uint64_t compute_shader_id, uint64_t* out_pipeline_id) {
        if (!out_pipeline_id || compute_shader_id == 0) return GpuResult::InvalidArgument;
        std::scoped_lock lk{mutex};
        if (const auto it = compute.find(compute_shader_id); it != compute.end()) {
            *out_pipeline_id = it->second;
            return GpuResult::Success;
        }
        if (graphics.size() + compute.size() >= max_pipelines) return GpuResult::ResourceLimitReached;
        const uint64_t id = next_id++;
        compute.emplace(compute_shader_id, id);
        *out_pipeline_id = id;
        return GpuResult::Success;
    }

    size_t Count() const {
        std::scoped_lock lk{mutex};
        return graphics.size() + compute.size();
    }

    void Clear() {
        std::scoped_lock lk{mutex};
        graphics.clear();
        compute.clear();
    }

private:
    const size_t max_pipelines;
    mutable std::mutex mutex;
    std::unordered_map<GraphicsPipelineKey, uint64_t, GraphicsPipelineKeyHash> graphics;
    std::unordered_map<uint64_t, uint64_t> compute;
    uint64_t next_id = 1;
};

/// Bounded per-frame descriptor allocator (Component 9).
class DescriptorAllocator {
public:
    explicit DescriptorAllocator(size_t max_sets_ = 4096) : max_sets{max_sets_} {}

    GpuResult AllocateSet(uint64_t* out_set_id) {
        if (!out_set_id) return GpuResult::InvalidArgument;
        std::scoped_lock lk{mutex};
        if (allocated >= max_sets) return GpuResult::ResourceLimitReached;
        *out_set_id = ++allocated;
        return GpuResult::Success;
    }

    void ResetFrame() {
        std::scoped_lock lk{mutex};
        allocated = 0;
    }

    size_t Allocated() const {
        std::scoped_lock lk{mutex};
        return allocated;
    }

private:
    const size_t max_sets;
    mutable std::mutex mutex;
    size_t allocated = 0;
};

enum class RenderCommandKind : uint8_t {
    BeginRenderPass = 0,
    EndRenderPass,
    BindGraphicsPipeline,
    BindComputePipeline,
    SetViewport,
    SetScissor,
    DrawArrays,
    DrawIndexed,
    DispatchCompute,
    PipelineBarrier,
};

struct BoundBufferSnapshot {
    uint32_t handle = 0;
    uint64_t offset = 0;
    uint64_t size_or_stride = 0;
};

struct DrawStateSnapshot {
    uint64_t descriptor_set_id = 0;
    std::array<Viewport, 16> viewports{};
    std::array<ScissorRect, 16> scissors{};
    RasterizerState raster{};
    DepthStencilState depth_stencil{};
    std::array<ColorBlendAttachment, 8> blend_attachments{};
    std::array<VertexAttrib, 16> vertex_attribs{};
    std::array<VertexBinding, 16> vertex_bindings{};
    std::array<BoundBufferSnapshot, 16> vertex_buffers{};
    std::array<BoundBufferSnapshot, 16> uniform_buffers{};
    std::array<uint32_t, 32> bound_textures{};
    uint32_t index_buffer_handle = 0;
    uint64_t index_buffer_offset = 0;
    uint32_t index_elem_size = 0;
    std::array<uint32_t, 8> color_targets{};
    uint8_t color_target_count = 0;
    uint32_t depth_target = 0;
};

struct RenderCommand {
    static constexpr uint32_t InvalidSnapshot = 0xFFFFFFFFu;
    RenderCommandKind kind = RenderCommandKind::BeginRenderPass;
    uint64_t pipeline_id = 0;
    uint32_t arg0 = 0;
    uint32_t arg1 = 0;
    uint32_t arg2 = 0;
    uint32_t arg3 = 0;
    int32_t iarg0 = 0;
    ResourceLayout old_layout = ResourceLayout::Undefined;
    ResourceLayout new_layout = ResourceLayout::Undefined;
    uint32_t snapshot_index = InvalidSnapshot;
};

/// Translates NVN graphics/compute state, render passes, draws, and barriers into bounded, transactional Vulkan
/// command records (Components 8, 10, 11, 12).
class CommandRecorder {
public:
    static constexpr size_t MaxViewports = 16;
    static constexpr size_t MaxVertexAttribs = 16;
    static constexpr size_t MaxVertexBindings = 16;
    static constexpr size_t MaxUniformBindings = 16;
    static constexpr size_t MaxTextureBindings = 32;
    static constexpr size_t MaxCommandsPerList = 65536;
    static constexpr size_t MaxTrackedLayouts = 8192;

    CommandRecorder(GpuResourceManager& resources_, PipelineCache& pipelines_, DescriptorAllocator& descriptors_,
                    size_t max_commands_ = MaxCommandsPerList)
        : resources{resources_}, pipelines{pipelines_}, descriptors{descriptors_}, max_commands{max_commands_} {
        commands.reserve(std::min<size_t>(max_commands, 4096));
        snapshots.reserve(2048);
        scratch_bufs.reserve(64);
        scratch_texs.reserve(64);
        retained_buffers.reserve(256);
        retained_textures.reserve(256);
        retained_ptrs.reserve(512);
    }

    void BindShaders(uint64_t vs_id, uint64_t fs_id, uint64_t cs_id = 0) {
        vertex_shader_id = vs_id;
        fragment_shader_id = fs_id;
        compute_shader_id = cs_id;
    }

    void SetRasterizerState(const RasterizerState& r) { raster = r; }
    void SetDepthStencilState(const DepthStencilState& ds) { depth_stencil = ds; }

    GpuResult SetBlendAttachment(uint32_t index, const ColorBlendAttachment& blend) {
        if (index >= 8) return GpuResult::InvalidArgument;
        blend_attachments[index] = blend;
        return GpuResult::Success;
    }

    GpuResult SetVertexAttrib(uint32_t index, const VertexAttrib& attrib) {
        if (index >= MaxVertexAttribs || attrib.binding >= MaxVertexBindings) return GpuResult::InvalidArgument;
        if (attrib.enabled && !MapNvnFormat(attrib.format, resources.Caps()).has_value()) {
            return GpuResult::UnsupportedFormat;
        }
        vertex_attribs[index] = attrib;
        return GpuResult::Success;
    }

    GpuResult SetVertexBinding(uint32_t binding, const VertexBinding& vb) {
        if (binding >= MaxVertexBindings) return GpuResult::InvalidArgument;
        vertex_bindings[binding] = vb;
        return GpuResult::Success;
    }

    GpuResult SetViewport(uint32_t index, const Viewport& vp) {
        if (index >= MaxViewports) return GpuResult::InvalidArgument;
        if (!std::isfinite(vp.x) || !std::isfinite(vp.y) || !std::isfinite(vp.width) || !std::isfinite(vp.height) ||
            !std::isfinite(vp.min_depth) || !std::isfinite(vp.max_depth)) {
            return GpuResult::InvalidArgument;
        }
        if (!(vp.width > 0.0f) || !(vp.height > 0.0f)) return GpuResult::InvalidArgument;
        if (vp.min_depth < 0.0f || vp.min_depth > 1.0f || vp.max_depth < 0.0f || vp.max_depth > 1.0f) {
            return GpuResult::InvalidArgument;
        }
        if (commands.size() + 1 > max_commands) return GpuResult::ResourceLimitReached;
        viewports[index] = vp;
        commands.push_back(RenderCommand{.kind = RenderCommandKind::SetViewport, .arg0 = index});
        return GpuResult::Success;
    }

    GpuResult SetScissor(uint32_t index, const ScissorRect& sc) {
        if (index >= MaxViewports || sc.x < 0 || sc.y < 0) return GpuResult::InvalidArgument;
        if (commands.size() + 1 > max_commands) return GpuResult::ResourceLimitReached;
        scissors[index] = sc;
        commands.push_back(RenderCommand{.kind = RenderCommandKind::SetScissor, .arg0 = index});
        return GpuResult::Success;
    }

    GpuResult BindVertexBuffer(uint32_t binding, uint32_t buffer_handle, uint64_t offset, uint32_t stride) {
        if (binding >= MaxVertexBindings || stride == 0) return GpuResult::InvalidArgument;
        auto buf = resources.GetBuffer(buffer_handle);
        if (!buf || offset >= buf->desc.size) return GpuResult::InvalidArgument;
        vertex_buffers[binding] = {buffer_handle, offset, stride};
        vertex_bindings[binding].stride = stride;
        return GpuResult::Success;
    }

    GpuResult BindIndexBuffer(uint32_t buffer_handle, uint64_t offset, uint32_t index_size) {
        if (index_size != 2 && index_size != 4) return GpuResult::InvalidArgument;
        auto buf = resources.GetBuffer(buffer_handle);
        if (!buf || offset >= buf->desc.size || (offset % index_size) != 0) return GpuResult::InvalidArgument;
        index_buffer_handle = buffer_handle;
        index_buffer_offset = offset;
        index_elem_size = index_size;
        return GpuResult::Success;
    }

    GpuResult BindUniformBuffer(uint32_t slot, uint32_t buffer_handle, uint64_t offset, uint64_t size) {
        if (slot >= MaxUniformBindings || size == 0) return GpuResult::InvalidArgument;
        auto buf = resources.GetBuffer(buffer_handle);
        if (!buf || offset > buf->desc.size || size > buf->desc.size - offset) return GpuResult::InvalidArgument;
        uniform_buffers[slot] = {buffer_handle, offset, size};
        return GpuResult::Success;
    }

    GpuResult BindTexture(uint32_t slot, uint32_t texture_handle) {
        if (slot >= MaxTextureBindings) return GpuResult::InvalidArgument;
        if (!resources.GetTexture(texture_handle)) return GpuResult::NotFound;
        bound_textures[slot] = texture_handle;
        return GpuResult::Success;
    }

    GpuResult TransitionTexture(uint32_t texture_handle, ResourceLayout new_layout) {
        auto tex = resources.GetTexture(texture_handle);
        if (!tex) return GpuResult::NotFound;
        if (new_layout == ResourceLayout::Undefined) return GpuResult::InvalidArgument;
        if (commands.size() + 1 > max_commands) return GpuResult::ResourceLimitReached;

        const auto it = texture_layouts.find(texture_handle);
        const ResourceLayout old_layout = (it != texture_layouts.end()) ? it->second : ResourceLayout::Undefined;
        if (old_layout == new_layout) return GpuResult::Success;

        if (it == texture_layouts.end() && texture_layouts.size() >= MaxTrackedLayouts) {
            PruneStaleLayouts();
            if (texture_layouts.size() >= MaxTrackedLayouts) return GpuResult::ResourceLimitReached;
        }

        texture_layouts[texture_handle] = new_layout;
        retained_textures.push_back(std::move(tex));
        commands.push_back(RenderCommand{
            .kind = RenderCommandKind::PipelineBarrier,
            .arg0 = texture_handle,
            .old_layout = old_layout,
            .new_layout = new_layout,
        });
        return GpuResult::Success;
    }

    GpuResult BeginRenderPass(const RenderPassDesc& desc) {
        if (in_render_pass) return GpuResult::InvalidArgument;
        if (desc.color_attachments.size() > RenderPassDesc::MaxColorAttachments) return GpuResult::InvalidArgument;
        if (desc.color_attachments.empty() && !desc.depth_attachment.has_value()) return GpuResult::InvalidArgument;
        if (commands.size() + 1 > max_commands) return GpuResult::ResourceLimitReached;

        uint32_t ref_w = 0, ref_h = 0;
        std::array<NvnFormat, 8> c_fmts{};
        std::array<uint32_t, 8> c_handles{};
        scratch_texs.clear();

        for (size_t i = 0; i < desc.color_attachments.size(); ++i) {
            auto tex = resources.GetTexture(desc.color_attachments[i].texture_handle);
            if (!tex) return GpuResult::NotFound;
            if (tex->format_info.is_depth || tex->format_info.is_stencil) return GpuResult::UnsupportedFormat;
            if (ref_w == 0) {
                ref_w = tex->desc.width;
                ref_h = tex->desc.height;
            } else if (tex->desc.width != ref_w || tex->desc.height != ref_h) {
                return GpuResult::InvalidArgument;
            }
            c_fmts[i] = tex->desc.format;
            c_handles[i] = desc.color_attachments[i].texture_handle;
            scratch_texs.push_back(std::move(tex));
        }

        NvnFormat d_fmt = NvnFormat::None;
        uint32_t d_handle = 0;
        if (desc.depth_attachment.has_value()) {
            auto dtex = resources.GetTexture(desc.depth_attachment->texture_handle);
            if (!dtex) return GpuResult::NotFound;
            if (!dtex->format_info.is_depth) return GpuResult::UnsupportedFormat;
            if (ref_w != 0 && (dtex->desc.width != ref_w || dtex->desc.height != ref_h)) return GpuResult::InvalidArgument;
            d_fmt = dtex->desc.format;
            d_handle = desc.depth_attachment->texture_handle;
            scratch_texs.push_back(std::move(dtex));
        }

        in_render_pass = true;
        active_color_formats = c_fmts;
        active_color_handles = c_handles;
        active_color_count = static_cast<uint8_t>(desc.color_attachments.size());
        active_depth_format = d_fmt;
        active_depth_handle = d_handle;
        for (auto& pt : scratch_texs) { if (TrackRetainedPtr(pt.get())) retained_textures.push_back(std::move(pt)); }
        scratch_texs.clear();

        commands.push_back(RenderCommand{
            .kind = RenderCommandKind::BeginRenderPass,
            .arg0 = static_cast<uint32_t>(desc.color_attachments.size()),
            .arg1 = desc.depth_attachment.has_value() ? 1u : 0u,
        });
        return GpuResult::Success;
    }

    GpuResult EndRenderPass() {
        if (!in_render_pass) return GpuResult::InvalidArgument;
        if (commands.size() + 1 > max_commands) return GpuResult::ResourceLimitReached;
        commands.push_back(RenderCommand{.kind = RenderCommandKind::EndRenderPass});
        in_render_pass = false;
        active_color_count = 0;
        active_color_handles.fill(0);
        active_depth_format = NvnFormat::None;
        active_depth_handle = 0;
        return GpuResult::Success;
    }

    GpuResult DrawArrays(PrimitiveTopology topology, uint32_t first_vertex, uint32_t vertex_count, uint32_t instance_count = 1) {
        if (!in_render_pass || vertex_count == 0 || instance_count == 0) return GpuResult::InvalidArgument;
        if (commands.size() + 2 > max_commands) return GpuResult::ResourceLimitReached;

        scratch_bufs.clear();
        scratch_texs.clear();
        if (const GpuResult r = ValidateActiveRenderTargets(scratch_texs); r != GpuResult::Success) return r;
        if (const GpuResult r = ValidateBoundDrawResources(scratch_bufs, scratch_texs); r != GpuResult::Success) return r;
        if (const GpuResult r = ValidateVertexBufferAccess(first_vertex, vertex_count, instance_count); r != GpuResult::Success) {
            return r;
        }

        uint64_t pipe_id = 0;
        if (const GpuResult r = PrepareGraphicsPipeline(topology, &pipe_id); r != GpuResult::Success) return r;
        uint64_t desc_set = 0;
        if (const GpuResult r = descriptors.AllocateSet(&desc_set); r != GpuResult::Success) return r;

        const uint32_t snap_idx = CaptureSnapshotIndex(desc_set);
        RetainResources(scratch_bufs, scratch_texs);
        commands.push_back(RenderCommand{.kind = RenderCommandKind::BindGraphicsPipeline, .pipeline_id = pipe_id});
        commands.push_back(RenderCommand{
            .kind = RenderCommandKind::DrawArrays,
            .pipeline_id = pipe_id,
            .arg0 = first_vertex,
            .arg1 = vertex_count,
            .arg2 = instance_count,
            .snapshot_index = snap_idx,
        });
        return GpuResult::Success;
    }

    GpuResult DrawIndexed(PrimitiveTopology topology, uint32_t index_count, uint32_t first_index, int32_t vertex_offset,
                          uint32_t instance_count = 1) {
        if (!in_render_pass || index_count == 0 || instance_count == 0 || index_buffer_handle == 0) {
            return GpuResult::InvalidArgument;
        }
        if (commands.size() + 2 > max_commands) return GpuResult::ResourceLimitReached;

        auto ibuf = resources.GetBuffer(index_buffer_handle);
        if (!ibuf) return GpuResult::NotFound;

        const auto total_indices = detail::CheckedAdd<uint64_t>(first_index, index_count);
        if (!total_indices) return GpuResult::InvalidArgument;
        const auto byte_span = detail::CheckedMul<uint64_t>(*total_indices, index_elem_size);
        if (!byte_span) return GpuResult::InvalidArgument;
        const auto end_off = detail::CheckedAdd<uint64_t>(index_buffer_offset, *byte_span);
        if (!end_off || *end_off > ibuf->desc.size) return GpuResult::InvalidArgument;

        scratch_bufs.clear();
        scratch_texs.clear();
        scratch_bufs.push_back(std::move(ibuf));
        if (const GpuResult r = ValidateActiveRenderTargets(scratch_texs); r != GpuResult::Success) return r;
        if (const GpuResult r = ValidateBoundDrawResources(scratch_bufs, scratch_texs); r != GpuResult::Success) return r;

        uint64_t pipe_id = 0;
        if (const GpuResult r = PrepareGraphicsPipeline(topology, &pipe_id); r != GpuResult::Success) return r;
        uint64_t desc_set = 0;
        if (const GpuResult r = descriptors.AllocateSet(&desc_set); r != GpuResult::Success) return r;

        const uint32_t snap_idx = CaptureSnapshotIndex(desc_set);
        RetainResources(scratch_bufs, scratch_texs);
        commands.push_back(RenderCommand{.kind = RenderCommandKind::BindGraphicsPipeline, .pipeline_id = pipe_id});
        commands.push_back(RenderCommand{
            .kind = RenderCommandKind::DrawIndexed,
            .pipeline_id = pipe_id,
            .arg0 = index_count,
            .arg1 = first_index,
            .arg2 = instance_count,
            .iarg0 = vertex_offset,
            .snapshot_index = snap_idx,
        });
        return GpuResult::Success;
    }

    GpuResult DispatchCompute(uint32_t group_x, uint32_t group_y, uint32_t group_z) {
        if (in_render_pass || group_x == 0 || group_y == 0 || group_z == 0) return GpuResult::InvalidArgument;
        if (commands.size() + 2 > max_commands) return GpuResult::ResourceLimitReached;

        scratch_bufs.clear();
        scratch_texs.clear();
        if (const GpuResult r = ValidateBoundComputeResources(scratch_bufs, scratch_texs); r != GpuResult::Success) return r;

        uint64_t pipe_id = 0;
        if (const GpuResult r = pipelines.GetOrCreateCompute(compute_shader_id, &pipe_id); r != GpuResult::Success) return r;
        uint64_t desc_set = 0;
        if (const GpuResult r = descriptors.AllocateSet(&desc_set); r != GpuResult::Success) return r;

        const uint32_t snap_idx = CaptureSnapshotIndex(desc_set);
        RetainResources(scratch_bufs, scratch_texs);
        commands.push_back(RenderCommand{.kind = RenderCommandKind::BindComputePipeline, .pipeline_id = pipe_id});
        commands.push_back(RenderCommand{
            .kind = RenderCommandKind::DispatchCompute,
            .pipeline_id = pipe_id,
            .arg0 = group_x,
            .arg1 = group_y,
            .arg2 = group_z,
            .snapshot_index = snap_idx,
        });
        return GpuResult::Success;
    }

    const std::vector<RenderCommand>& Commands() const { return commands; }
    const DrawStateSnapshot* SnapshotOf(const RenderCommand& cmd) const {
        if (cmd.snapshot_index == RenderCommand::InvalidSnapshot || cmd.snapshot_index >= snapshots.size()) {
            return nullptr;
        }
        return &snapshots[cmd.snapshot_index];
    }
    void ClearCommands() {
        commands.clear();
        snapshots.clear();
        retained_buffers.clear();
        retained_textures.clear();
        retained_ptrs.clear();
    }
    bool InRenderPass() const { return in_render_pass; }
    size_t TrackedLayoutCount() const { return texture_layouts.size(); }

private:
    GpuResult ValidateActiveRenderTargets(std::vector<std::shared_ptr<GpuTexture>>& live_texs) const {
        for (uint8_t i = 0; i < active_color_count; ++i) {
            auto t = resources.GetTexture(active_color_handles[i]);
            if (!t) return GpuResult::NotFound;
            live_texs.push_back(std::move(t));
        }
        if (active_depth_handle != 0) {
            auto d = resources.GetTexture(active_depth_handle);
            if (!d) return GpuResult::NotFound;
            live_texs.push_back(std::move(d));
        }
        return GpuResult::Success;
    }

    GpuResult ValidateBoundDrawResources(std::vector<std::shared_ptr<GpuBuffer>>& live_bufs,
                                         std::vector<std::shared_ptr<GpuTexture>>& live_texs) const {
        for (const auto& vb : vertex_buffers) {
            if (vb.handle == 0) continue;
            auto b = resources.GetBuffer(vb.handle);
            if (!b) return GpuResult::NotFound;
            live_bufs.push_back(std::move(b));
        }
        return ValidateBoundComputeResources(live_bufs, live_texs);
    }

    GpuResult ValidateBoundComputeResources(std::vector<std::shared_ptr<GpuBuffer>>& live_bufs,
                                            std::vector<std::shared_ptr<GpuTexture>>& live_texs) const {
        for (const auto& ub : uniform_buffers) {
            if (ub.handle == 0) continue;
            auto b = resources.GetBuffer(ub.handle);
            if (!b) return GpuResult::NotFound;
            live_bufs.push_back(std::move(b));
        }
        for (const uint32_t th : bound_textures) {
            if (th == 0) continue;
            auto t = resources.GetTexture(th);
            if (!t) return GpuResult::NotFound;
            live_texs.push_back(std::move(t));
        }
        return GpuResult::Success;
    }

    GpuResult ValidateVertexBufferAccess(uint32_t first_vertex, uint32_t vertex_count, uint32_t instance_count) const {
        // Check every enabled vertex attribute against its bound vertex buffer.
        for (const auto& attr : vertex_attribs) {
            if (!attr.enabled) continue;
            const auto& vb = vertex_buffers[attr.binding];
            if (vb.handle == 0) return GpuResult::InvalidArgument;
            auto buf = resources.GetBuffer(vb.handle);
            if (!buf) return GpuResult::NotFound;
            const auto fmt = MapNvnFormat(attr.format, resources.Caps());
            if (!fmt) return GpuResult::UnsupportedFormat;

            const uint64_t count = vertex_bindings[attr.binding].instanced ? instance_count
                                 : (static_cast<uint64_t>(first_vertex) + vertex_count);
            if (count == 0) continue;
            const auto last_idx = count - 1;
            const auto elem_off = detail::CheckedMul<uint64_t>(last_idx, vb.size_or_stride);
            if (!elem_off) return GpuResult::InvalidArgument;
            const auto attr_end = detail::CheckedAdd<uint64_t>(attr.offset, fmt->bytes_per_block);
            if (!attr_end) return GpuResult::InvalidArgument;
            const auto span = detail::CheckedAdd<uint64_t>(*elem_off, *attr_end);
            if (!span) return GpuResult::InvalidArgument;
            const auto total = detail::CheckedAdd<uint64_t>(vb.offset, *span);
            if (!total || *total > buf->desc.size) return GpuResult::InvalidArgument;
        }

        // Also validate any bound vertex buffer directly by stride * vertex_count even when attribs are implicit.
        for (size_t i = 0; i < MaxVertexBindings; ++i) {
            const auto& vb = vertex_buffers[i];
            if (vb.handle == 0) continue;
            auto buf = resources.GetBuffer(vb.handle);
            if (!buf) return GpuResult::NotFound;
            const uint64_t count = vertex_bindings[i].instanced ? instance_count
                                 : (static_cast<uint64_t>(first_vertex) + vertex_count);
            const auto byte_span = detail::CheckedMul<uint64_t>(count, vb.size_or_stride);
            if (!byte_span) return GpuResult::InvalidArgument;
            const auto total = detail::CheckedAdd<uint64_t>(vb.offset, *byte_span);
            if (!total || *total > buf->desc.size) return GpuResult::InvalidArgument;
        }
        return GpuResult::Success;
    }

    uint32_t CaptureSnapshotIndex(uint64_t desc_set) {
        const uint32_t idx = static_cast<uint32_t>(snapshots.size());
        snapshots.emplace_back();
        DrawStateSnapshot& snap = snapshots.back();
        snap.descriptor_set_id = desc_set;
        snap.viewports = viewports;
        snap.scissors = scissors;
        snap.raster = raster;
        snap.depth_stencil = depth_stencil;
        snap.blend_attachments = blend_attachments;
        snap.vertex_attribs = vertex_attribs;
        snap.vertex_bindings = vertex_bindings;
        snap.vertex_buffers = vertex_buffers;
        snap.uniform_buffers = uniform_buffers;
        snap.bound_textures = bound_textures;
        snap.index_buffer_handle = index_buffer_handle;
        snap.index_buffer_offset = index_buffer_offset;
        snap.index_elem_size = index_elem_size;
        snap.color_targets = active_color_handles;
        snap.color_target_count = active_color_count;
        snap.depth_target = active_depth_handle;
        return idx;
    }

    bool TrackRetainedPtr(const void* ptr) {
        if (std::find(retained_ptrs.begin(), retained_ptrs.end(), ptr) != retained_ptrs.end()) return false;
        retained_ptrs.push_back(ptr);
        return true;
    }

    void RetainResources(std::vector<std::shared_ptr<GpuBuffer>>& live_bufs,
                         std::vector<std::shared_ptr<GpuTexture>>& live_texs) {
        for (auto& b : live_bufs) {
            if (TrackRetainedPtr(b.get())) retained_buffers.push_back(std::move(b));
        }
        for (auto& t : live_texs) {
            if (TrackRetainedPtr(t.get())) retained_textures.push_back(std::move(t));
        }
        live_bufs.clear();
        live_texs.clear();
    }

    void PruneStaleLayouts() {
        for (auto it = texture_layouts.begin(); it != texture_layouts.end();) {
            if (!resources.GetTexture(it->first)) {
                it = texture_layouts.erase(it);
            } else {
                ++it;
            }
        }
    }

    GpuResult PrepareGraphicsPipeline(PrimitiveTopology topology, uint64_t* out_pipe) {
        GraphicsPipelineKey key;
        key.vertex_shader_id = vertex_shader_id;
        key.fragment_shader_id = fragment_shader_id;
        key.topology = topology;
        key.raster = raster;
        key.depth_stencil = depth_stencil;
        key.blend_attachments = blend_attachments;
        key.vertex_attribs = vertex_attribs;
        key.vertex_bindings = vertex_bindings;
        key.color_formats = active_color_formats;
        key.color_count = active_color_count;
        key.depth_format = active_depth_format;
        return pipelines.GetOrCreateGraphics(key, out_pipe);
    }

    GpuResourceManager& resources;
    PipelineCache& pipelines;
    DescriptorAllocator& descriptors;
    const size_t max_commands;

    uint64_t vertex_shader_id = 0;
    uint64_t fragment_shader_id = 0;
    uint64_t compute_shader_id = 0;
    RasterizerState raster{};
    DepthStencilState depth_stencil{};
    std::array<ColorBlendAttachment, 8> blend_attachments{};
    std::array<VertexAttrib, MaxVertexAttribs> vertex_attribs{};
    std::array<VertexBinding, MaxVertexBindings> vertex_bindings{};
    std::array<Viewport, MaxViewports> viewports{};
    std::array<ScissorRect, MaxViewports> scissors{};
    std::array<BoundBufferSnapshot, MaxVertexBindings> vertex_buffers{};
    std::array<BoundBufferSnapshot, MaxUniformBindings> uniform_buffers{};
    std::array<uint32_t, MaxTextureBindings> bound_textures{};

    uint32_t index_buffer_handle = 0;
    uint64_t index_buffer_offset = 0;
    uint32_t index_elem_size = 0;

    bool in_render_pass = false;
    std::array<NvnFormat, 8> active_color_formats{};
    std::array<uint32_t, 8> active_color_handles{};
    uint8_t active_color_count = 0;
    NvnFormat active_depth_format = NvnFormat::None;
    uint32_t active_depth_handle = 0;

    std::unordered_map<uint32_t, ResourceLayout> texture_layouts;
    std::vector<RenderCommand> commands;
    std::vector<DrawStateSnapshot> snapshots;
    std::vector<std::shared_ptr<GpuBuffer>> scratch_bufs;
    std::vector<std::shared_ptr<GpuTexture>> scratch_texs;
    std::vector<std::shared_ptr<GpuBuffer>> retained_buffers;
    std::vector<std::shared_ptr<GpuTexture>> retained_textures;
    std::vector<const void*> retained_ptrs;
};

} // namespace KartRuntime::Nvn
