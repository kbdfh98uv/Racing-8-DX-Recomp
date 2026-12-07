// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: bounded swapchain and presentation state machine (Phase 14 component 13).
//
// Targets 2..4 swapchain images (triple buffering default) and <= 3 frames-in-flight for Intel N100 / Mesa ANV.
// Standard library only (tests: tests/test_nvn_swapchain_cache.cpp).
#pragma once

#include <array>
#include <cstdint>
#include <vector>

#include "gpu_resources.h"
#include "nvn_command_state.h"

namespace KartRuntime::Nvn {

enum class PresentMode : uint8_t {
    Fifo = 0,     // VSync (default for stable pacing on N100)
    Mailbox = 1,  // Low-latency triple buffering
    Immediate = 2,
};

struct SwapchainConfig {
    uint32_t width = 1280;
    uint32_t height = 720;
    uint32_t image_count = 3; // bounded [2..4]
    NvnFormat format = NvnFormat::BGRA8_UNORM;
    PresentMode present_mode = PresentMode::Fifo;
};

struct FrameSlotState {
    bool in_flight = false;
    bool image_acquired = false;
    uint32_t acquired_image_index = 0;
    uint64_t frame_number = 0;
};

/// Manages swapchain image handles in GpuResourceManager and deterministic frame-in-flight pacing.
class SwapchainManager {
public:
    static constexpr uint32_t MinImages = 2;
    static constexpr uint32_t MaxImages = 4;
    static constexpr uint32_t MaxFramesInFlight = 3;

    explicit SwapchainManager(GpuResourceManager& resources_) : resources{resources_} {}
    ~SwapchainManager() { Destroy(); }

    GpuResult Create(const SwapchainConfig& cfg) {
        if (created) return GpuResult::InvalidArgument;
        if (cfg.width == 0 || cfg.height == 0 || cfg.image_count < MinImages || cfg.image_count > MaxImages) {
            return GpuResult::InvalidArgument;
        }
        const auto fmt = MapNvnFormat(cfg.format, resources.Caps());
        if (!fmt || fmt->is_depth || fmt->is_stencil || fmt->is_compressed) {
            return GpuResult::UnsupportedFormat;
        }

        std::vector<uint32_t> created_handles;
        created_handles.reserve(cfg.image_count);
        for (uint32_t i = 0; i < cfg.image_count; ++i) {
            uint32_t h = 0;
            const GpuResult r = resources.CreateTexture(
                GpuTextureDesc{
                    .width = cfg.width,
                    .height = cfg.height,
                    .depth = 1,
                    .mip_levels = 1,
                    .layers = 1,
                    .format = cfg.format,
                    .linear = true,
                },
                &h);
            if (r != GpuResult::Success) {
                for (const uint32_t prev : created_handles) (void)resources.DestroyTexture(prev);
                return r;
            }
            created_handles.push_back(h);
        }

        config = cfg;
        image_handles = std::move(created_handles);
        next_image_cursor = 0;
        total_presents = 0;
        frame_slots.fill(FrameSlotState{});
        created = true;
        return GpuResult::Success;
    }

    void Destroy() {
        if (!created) return;
        for (const uint32_t h : image_handles) (void)resources.DestroyTexture(h);
        image_handles.clear();
        frame_slots.fill(FrameSlotState{});
        created = false;
    }

    GpuResult Resize(uint32_t new_width, uint32_t new_height) {
        if (!created || new_width == 0 || new_height == 0) return GpuResult::InvalidArgument;
        SwapchainConfig next = config;
        next.width = new_width;
        next.height = new_height;

        std::vector<uint32_t> new_handles;
        new_handles.reserve(next.image_count);
        for (uint32_t i = 0; i < next.image_count; ++i) {
            uint32_t h = 0;
            const GpuResult r = resources.CreateTexture(
                GpuTextureDesc{
                    .width = next.width,
                    .height = next.height,
                    .depth = 1,
                    .mip_levels = 1,
                    .layers = 1,
                    .format = next.format,
                    .linear = true,
                },
                &h);
            if (r != GpuResult::Success) {
                for (const uint32_t nh : new_handles) (void)resources.DestroyTexture(nh);
                return r; // failure-safe: previous swapchain remains intact
            }
            new_handles.push_back(h);
        }

        for (const uint32_t old_h : image_handles) (void)resources.DestroyTexture(old_h);
        image_handles = std::move(new_handles);
        config = next;
        next_image_cursor = 0;
        frame_slots.fill(FrameSlotState{});
        return GpuResult::Success;
    }

    GpuResult AcquireNextImage(uint32_t frame_slot, uint32_t* out_image_index, uint32_t* out_texture_handle) {
        if (!created || !out_image_index || !out_texture_handle || frame_slot >= MaxFramesInFlight) {
            return GpuResult::InvalidArgument;
        }
        FrameSlotState& slot = frame_slots[frame_slot];
        if (slot.image_acquired) return GpuResult::InvalidArgument; // must Present or WaitIdle first

        // Search the bounded image inventory starting from next_image_cursor.
        const uint32_t n_imgs = static_cast<uint32_t>(image_handles.size());
        uint32_t chosen = n_imgs;
        for (uint32_t off = 0; off < n_imgs; ++off) {
            const uint32_t candidate = (next_image_cursor + off) % n_imgs;
            bool in_use = false;
            for (uint32_t s = 0; s < MaxFramesInFlight; ++s) {
                if (frame_slots[s].image_acquired && frame_slots[s].acquired_image_index == candidate) {
                    in_use = true;
                    break;
                }
            }
            if (!in_use) {
                chosen = candidate;
                break;
            }
        }
        if (chosen == n_imgs) return GpuResult::ResourceLimitReached;

        const uint32_t idx = chosen;
        const uint32_t tex_h = image_handles[idx];
        if (!resources.GetTexture(tex_h)) return GpuResult::NotFound;

        next_image_cursor = (idx + 1) % static_cast<uint32_t>(image_handles.size());
        slot.in_flight = true;
        slot.image_acquired = true;
        slot.acquired_image_index = idx;
        slot.frame_number = ++frame_counter;
        *out_image_index = idx;
        *out_texture_handle = tex_h;
        return GpuResult::Success;
    }

    GpuResult Present(uint32_t frame_slot, uint32_t image_index) {
        if (!created || frame_slot >= MaxFramesInFlight || image_index >= image_handles.size()) {
            return GpuResult::InvalidArgument;
        }
        FrameSlotState& slot = frame_slots[frame_slot];
        if (!slot.image_acquired || slot.acquired_image_index != image_index) {
            return GpuResult::InvalidArgument;
        }
        if (!resources.GetTexture(image_handles[image_index])) return GpuResult::NotFound;

        slot.image_acquired = false;
        slot.in_flight = false;
        ++total_presents;
        return GpuResult::Success;
    }

    bool IsCreated() const { return created; }
    uint32_t ImageCount() const { return static_cast<uint32_t>(image_handles.size()); }
    uint64_t TotalPresents() const { return total_presents; }
    const SwapchainConfig& Config() const { return config; }

private:
    GpuResourceManager& resources;
    bool created = false;
    SwapchainConfig config{};
    std::vector<uint32_t> image_handles;
    std::array<FrameSlotState, MaxFramesInFlight> frame_slots{};
    uint32_t next_image_cursor = 0;
    uint64_t frame_counter = 0;
    uint64_t total_presents = 0;
};

} // namespace KartRuntime::Nvn
