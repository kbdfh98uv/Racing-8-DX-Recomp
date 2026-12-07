// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: concrete Vulkan backend adapter using official <vulkan/vulkan.h> ABI + dynamic libvulkan.so.1 loading.
//
// Features:
// - Zero static link dependency on libvulkan; loads symbols via vkGetInstanceProcAddr / vkGetDeviceProcAddr.
// - Real VkDeviceMemory allocation, memory-type selection, binding, and shared N100 GpuMemoryBudget accounting.
// - Command pool/buffer submission with fence synchronization and deterministic rollback on any failure.
// - Injectable VulkanDispatchTable for mock-dispatch and failure-injection unit testing.
#pragma once

#ifndef VK_NO_PROTOTYPES
#define VK_NO_PROTOTYPES
#endif
#include <vulkan/vulkan.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <cstring>
#include <dlfcn.h>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <vector>

#include "gpu_resources.h"
#include "nvn_command_state.h"
#include "spirv_translator.h"
#include "vk_device_caps.h"

namespace KartRuntime::Nvn {

struct VulkanDispatchTable {
    PFN_vkGetInstanceProcAddr get_instance_proc_addr = nullptr;
    PFN_vkGetDeviceProcAddr get_device_proc_addr = nullptr;
    PFN_vkCreateInstance create_instance = nullptr;
    PFN_vkDestroyInstance destroy_instance = nullptr;
    PFN_vkEnumeratePhysicalDevices enumerate_physical_devices = nullptr;
    PFN_vkGetPhysicalDeviceProperties get_physical_device_properties = nullptr;
    PFN_vkGetPhysicalDeviceMemoryProperties get_physical_device_memory_properties = nullptr;
    PFN_vkCreateDevice create_device = nullptr;
    PFN_vkDestroyDevice destroy_device = nullptr;
    PFN_vkGetDeviceQueue get_device_queue = nullptr;
    PFN_vkDeviceWaitIdle device_wait_idle = nullptr;

    PFN_vkCreateBuffer create_buffer = nullptr;
    PFN_vkDestroyBuffer destroy_buffer = nullptr;
    PFN_vkGetBufferMemoryRequirements get_buffer_memory_requirements = nullptr;
    PFN_vkBindBufferMemory bind_buffer_memory = nullptr;

    PFN_vkCreateImage create_image = nullptr;
    PFN_vkDestroyImage destroy_image = nullptr;
    PFN_vkGetImageMemoryRequirements get_image_memory_requirements = nullptr;
    PFN_vkBindImageMemory bind_image_memory = nullptr;

    PFN_vkAllocateMemory allocate_memory = nullptr;
    PFN_vkFreeMemory free_memory = nullptr;

    PFN_vkCreateShaderModule create_shader_module = nullptr;
    PFN_vkDestroyShaderModule destroy_shader_module = nullptr;

    PFN_vkCreateCommandPool create_command_pool = nullptr;
    PFN_vkDestroyCommandPool destroy_command_pool = nullptr;
    PFN_vkAllocateCommandBuffers allocate_command_buffers = nullptr;
    PFN_vkFreeCommandBuffers free_command_buffers = nullptr;
    PFN_vkBeginCommandBuffer begin_command_buffer = nullptr;
    PFN_vkEndCommandBuffer end_command_buffer = nullptr;
    PFN_vkQueueSubmit queue_submit = nullptr;

    PFN_vkCreateFence create_fence = nullptr;
    PFN_vkDestroyFence destroy_fence = nullptr;
    PFN_vkWaitForFences wait_for_fences = nullptr;
    PFN_vkResetFences reset_fences = nullptr;

    PFN_vkCmdBeginRenderPass cmd_begin_render_pass = nullptr;
    PFN_vkCmdEndRenderPass cmd_end_render_pass = nullptr;
    PFN_vkCmdBindPipeline cmd_bind_pipeline = nullptr;
    PFN_vkCmdSetViewport cmd_set_viewport = nullptr;
    PFN_vkCmdSetScissor cmd_set_scissor = nullptr;
    PFN_vkCmdDraw cmd_draw = nullptr;
    PFN_vkCmdDrawIndexed cmd_draw_indexed = nullptr;
    PFN_vkCmdDispatch cmd_dispatch = nullptr;
    PFN_vkCmdBindVertexBuffers cmd_bind_vertex_buffers = nullptr;
    PFN_vkCmdBindIndexBuffer cmd_bind_index_buffer = nullptr;
    PFN_vkCmdPipelineBarrier cmd_pipeline_barrier = nullptr;

    // Optional WSI entrypoints (present when VK_KHR_swapchain is enabled)
    PFN_vkCreateSemaphore create_semaphore = nullptr;
    PFN_vkDestroySemaphore destroy_semaphore = nullptr;
    PFN_vkCreateSwapchainKHR create_swapchain_khr = nullptr;
    PFN_vkDestroySwapchainKHR destroy_swapchain_khr = nullptr;
    PFN_vkAcquireNextImageKHR acquire_next_image_khr = nullptr;
    PFN_vkQueuePresentKHR queue_present_khr = nullptr;

    bool HasInstanceEntrypoints() const {
        return create_instance && destroy_instance && enumerate_physical_devices &&
               get_physical_device_properties && get_physical_device_memory_properties && create_device;
    }

    bool HasDeviceEntrypoints() const {
        return destroy_device && get_device_queue && device_wait_idle &&
               create_buffer && destroy_buffer && get_buffer_memory_requirements && bind_buffer_memory &&
               create_image && destroy_image && get_image_memory_requirements && bind_image_memory &&
               allocate_memory && free_memory &&
               create_shader_module && destroy_shader_module &&
               create_command_pool && destroy_command_pool && allocate_command_buffers && free_command_buffers &&
               begin_command_buffer && end_command_buffer && queue_submit &&
               create_fence && destroy_fence && wait_for_fences && reset_fences;
    }
};

struct VkAllocatedBuffer {
    VkBuffer buffer = VK_NULL_HANDLE;
    VkDeviceMemory memory = VK_NULL_HANDLE;
    VkDeviceSize size = 0;
};

struct VkAllocatedImage {
    VkImage image = VK_NULL_HANDLE;
    VkDeviceMemory memory = VK_NULL_HANDLE;
    VkDeviceSize size = 0;
};

/// Concrete Vulkan backend adapter for Linux x86-64 / Mesa ANV.
class VkBackendDevice {
public:
    VkBackendDevice() = default;
    ~VkBackendDevice() { Shutdown(); }

    VkBackendDevice(const VkBackendDevice&) = delete;
    VkBackendDevice& operator=(const VkBackendDevice&) = delete;

    /// Initializes Vulkan via `injected_dispatch` (for unit/mock tests) or dynamic `libvulkan.so.1` loading.
    /// Fail-closed with full rollback on any initialization error.
    GpuResult Initialize(GpuMemoryBudget& budget, const VulkanDispatchTable* injected_dispatch = nullptr) {
        if (initialized) return GpuResult::InvalidArgument;
        budget_state = budget.SharedState();

        if (injected_dispatch) {
            vk = *injected_dispatch;
            if (!vk.HasInstanceEntrypoints()) {
                Shutdown();
                return GpuResult::BackendError;
            }
        } else {
            if (const GpuResult r = LoadSystemVulkan(); r != GpuResult::Success) {
                Shutdown();
                return r;
            }
        }

        VkApplicationInfo app_info{};
        app_info.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
        app_info.pApplicationName = "KartRecomp";
        app_info.applicationVersion = 1;
        app_info.pEngineName = "KartNvn";
        app_info.engineVersion = 1;
        app_info.apiVersion = VK_API_VERSION_1_1;

        VkInstanceCreateInfo inst_ci{};
        inst_ci.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
        inst_ci.pApplicationInfo = &app_info;

        if (vk.create_instance(&inst_ci, nullptr, &instance) != VK_SUCCESS || instance == VK_NULL_HANDLE) {
            instance = VK_NULL_HANDLE;
            Shutdown();
            return GpuResult::BackendError;
        }

        // Load instance-level functions AFTER vkCreateInstance succeeds.
        if (!injected_dispatch) {
            LoadInstanceFunctions();
            if (!vk.HasInstanceEntrypoints()) {
                Shutdown();
                return GpuResult::BackendError;
            }
        }

        uint32_t gpu_count = 0;
        if (vk.enumerate_physical_devices(instance, &gpu_count, nullptr) != VK_SUCCESS || gpu_count == 0) {
            Shutdown();
            return GpuResult::BackendError;
        }
        std::vector<VkPhysicalDevice> gpus(gpu_count);
        if (vk.enumerate_physical_devices(instance, &gpu_count, gpus.data()) != VK_SUCCESS || gpu_count == 0) {
            Shutdown();
            return GpuResult::BackendError;
        }

        physical_device = gpus[0];
        VkPhysicalDeviceProperties props{};
        vk.get_physical_device_properties(physical_device, &props);
        vk.get_physical_device_memory_properties(physical_device, &mem_props);

        caps = VulkanDeviceCaps::IntelN100Anv();
        caps.vendor_id = props.vendorID;
        caps.device_id = props.deviceID;
        caps.is_mesa_anv = (props.vendorID == 0x8086);
        if (props.limits.minUniformBufferOffsetAlignment > 0) {
            caps.min_uniform_buffer_offset_alignment = static_cast<uint32_t>(props.limits.minUniformBufferOffsetAlignment);
        }
        if (props.limits.minStorageBufferOffsetAlignment > 0) {
            caps.min_storage_buffer_offset_alignment = static_cast<uint32_t>(props.limits.minStorageBufferOffsetAlignment);
        }

        const float queue_prio = 1.0f;
        VkDeviceQueueCreateInfo qci{};
        qci.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
        qci.queueFamilyIndex = 0;
        qci.queueCount = 1;
        qci.pQueuePriorities = &queue_prio;

        VkDeviceCreateInfo dev_ci{};
        dev_ci.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
        dev_ci.queueCreateInfoCount = 1;
        dev_ci.pQueueCreateInfos = &qci;

        if (vk.create_device(physical_device, &dev_ci, nullptr, &device) != VK_SUCCESS || device == VK_NULL_HANDLE) {
            device = VK_NULL_HANDLE;
            Shutdown();
            return GpuResult::BackendError;
        }

        if (!injected_dispatch) {
            LoadDeviceFunctions();
        }
        if (!vk.HasDeviceEntrypoints()) {
            Shutdown();
            return GpuResult::BackendError;
        }

        vk.get_device_queue(device, 0, 0, &graphics_queue);
        if (graphics_queue == VK_NULL_HANDLE) {
            Shutdown();
            return GpuResult::BackendError;
        }

        VkCommandPoolCreateInfo pool_ci{};
        pool_ci.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO;
        pool_ci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        pool_ci.queueFamilyIndex = 0;
        if (vk.create_command_pool(device, &pool_ci, nullptr, &command_pool) != VK_SUCCESS || command_pool == VK_NULL_HANDLE) {
            command_pool = VK_NULL_HANDLE;
            Shutdown();
            return GpuResult::BackendError;
        }

        VkCommandBufferAllocateInfo cb_ai{};
        cb_ai.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
        cb_ai.commandPool = command_pool;
        cb_ai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        cb_ai.commandBufferCount = MaxFramesInFlight;
        if (vk.allocate_command_buffers(device, &cb_ai, frame_cmd_bufs.data()) != VK_SUCCESS) {
            Shutdown();
            return GpuResult::BackendError;
        }

        VkFenceCreateInfo f_ci{};
        f_ci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
        for (uint32_t i = 0; i < MaxFramesInFlight; ++i) {
            if (vk.create_fence(device, &f_ci, nullptr, &frame_fences[i]) != VK_SUCCESS ||
                frame_fences[i] == VK_NULL_HANDLE) {
                Shutdown();
                return GpuResult::BackendError;
            }
            frame_in_flight[i] = false;
        }

        initialized = true;
        return GpuResult::Success;
    }

    GpuResult CreateBuffer(uint64_t size, VkBufferUsageFlags usage, VkMemoryPropertyFlags mem_flags,
                           VkAllocatedBuffer* out_buf) {
        if (!initialized || !out_buf || size == 0 || usage == 0) return GpuResult::InvalidArgument;
        *out_buf = VkAllocatedBuffer{};

        VkBufferCreateInfo ci{};
        ci.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO;
        ci.size = size;
        ci.usage = usage;
        ci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;

        VkBuffer buf = VK_NULL_HANDLE;
        const VkResult cr = vk.create_buffer(device, &ci, nullptr, &buf);
        if (cr != VK_SUCCESS || buf == VK_NULL_HANDLE) {
            return MapVkError(cr);
        }

        VkMemoryRequirements reqs{};
        vk.get_buffer_memory_requirements(device, buf, &reqs);
        if (reqs.size == 0) {
            vk.destroy_buffer(device, buf, nullptr);
            return GpuResult::BackendError;
        }

        const auto mem_type = FindMemoryType(reqs.memoryTypeBits, mem_flags);
        if (!mem_type.has_value()) {
            vk.destroy_buffer(device, buf, nullptr);
            return GpuResult::UnsupportedOperation;
        }

        if (const GpuResult br = budget_state->TryAcquireGpu(reqs.size); br != GpuResult::Success) {
            vk.destroy_buffer(device, buf, nullptr);
            return br;
        }

        VkMemoryAllocateInfo alloc{};
        alloc.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
        alloc.allocationSize = reqs.size;
        alloc.memoryTypeIndex = *mem_type;

        VkDeviceMemory mem = VK_NULL_HANDLE;
        const VkResult ar = vk.allocate_memory(device, &alloc, nullptr, &mem);
        if (ar != VK_SUCCESS || mem == VK_NULL_HANDLE) {
            budget_state->ReleaseGpu(reqs.size);
            vk.destroy_buffer(device, buf, nullptr);
            return MapVkError(ar);
        }

        const VkResult bind_r = vk.bind_buffer_memory(device, buf, mem, 0);
        if (bind_r != VK_SUCCESS) {
            vk.free_memory(device, mem, nullptr);
            budget_state->ReleaseGpu(reqs.size);
            vk.destroy_buffer(device, buf, nullptr);
            return MapVkError(bind_r);
        }

        out_buf->buffer = buf;
        out_buf->memory = mem;
        out_buf->size = reqs.size;
        return GpuResult::Success;
    }

    void DestroyBuffer(VkAllocatedBuffer& buf) {
        if (!initialized) return;
        if (buf.buffer != VK_NULL_HANDLE) vk.destroy_buffer(device, buf.buffer, nullptr);
        if (buf.memory != VK_NULL_HANDLE) {
            vk.free_memory(device, buf.memory, nullptr);
            if (budget_state && buf.size > 0) budget_state->ReleaseGpu(buf.size);
        }
        buf = VkAllocatedBuffer{};
    }

    GpuResult CreateImage(const GpuTextureDesc& desc, VkImageUsageFlags usage, VkMemoryPropertyFlags mem_flags,
                          VkAllocatedImage* out_img) {
        if (!initialized || !out_img || usage == 0 || desc.width == 0 || desc.height == 0 || desc.depth == 0 ||
            desc.mip_levels == 0 || desc.layers == 0) {
            return GpuResult::InvalidArgument;
        }
        const uint32_t max_dim = std::max({desc.width, desc.height, desc.depth});
        if (desc.mip_levels > static_cast<uint32_t>(std::bit_width(max_dim))) return GpuResult::InvalidArgument;

        const auto fmt = MapNvnFormat(desc.format, caps);
        if (!fmt) return GpuResult::UnsupportedFormat;

        *out_img = VkAllocatedImage{};
        VkImageCreateInfo ci{};
        ci.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO;
        ci.imageType = desc.depth > 1 ? VK_IMAGE_TYPE_3D : VK_IMAGE_TYPE_2D;
        ci.format = static_cast<VkFormat>(fmt->vk_format);
        ci.extent = VkExtent3D{desc.width, desc.height, desc.depth};
        ci.mipLevels = desc.mip_levels;
        ci.arrayLayers = desc.layers;
        ci.samples = VK_SAMPLE_COUNT_1_BIT;
        ci.tiling = desc.linear ? VK_IMAGE_TILING_LINEAR : VK_IMAGE_TILING_OPTIMAL;
        ci.usage = usage;
        ci.sharingMode = VK_SHARING_MODE_EXCLUSIVE;
        ci.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;

        VkImage img = VK_NULL_HANDLE;
        const VkResult cr = vk.create_image(device, &ci, nullptr, &img);
        if (cr != VK_SUCCESS || img == VK_NULL_HANDLE) {
            return MapVkError(cr);
        }

        VkMemoryRequirements reqs{};
        vk.get_image_memory_requirements(device, img, &reqs);
        if (reqs.size == 0) {
            vk.destroy_image(device, img, nullptr);
            return GpuResult::BackendError;
        }

        const auto mem_type = FindMemoryType(reqs.memoryTypeBits, mem_flags);
        if (!mem_type.has_value()) {
            vk.destroy_image(device, img, nullptr);
            return GpuResult::UnsupportedOperation;
        }

        if (const GpuResult br = budget_state->TryAcquireGpu(reqs.size); br != GpuResult::Success) {
            vk.destroy_image(device, img, nullptr);
            return br;
        }

        VkMemoryAllocateInfo alloc{};
        alloc.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO;
        alloc.allocationSize = reqs.size;
        alloc.memoryTypeIndex = *mem_type;

        VkDeviceMemory mem = VK_NULL_HANDLE;
        const VkResult ar = vk.allocate_memory(device, &alloc, nullptr, &mem);
        if (ar != VK_SUCCESS || mem == VK_NULL_HANDLE) {
            budget_state->ReleaseGpu(reqs.size);
            vk.destroy_image(device, img, nullptr);
            return MapVkError(ar);
        }

        const VkResult bind_r = vk.bind_image_memory(device, img, mem, 0);
        if (bind_r != VK_SUCCESS) {
            vk.free_memory(device, mem, nullptr);
            budget_state->ReleaseGpu(reqs.size);
            vk.destroy_image(device, img, nullptr);
            return MapVkError(bind_r);
        }

        out_img->image = img;
        out_img->memory = mem;
        out_img->size = reqs.size;
        return GpuResult::Success;
    }

    void DestroyImage(VkAllocatedImage& img) {
        if (!initialized) return;
        if (img.image != VK_NULL_HANDLE) vk.destroy_image(device, img.image, nullptr);
        if (img.memory != VK_NULL_HANDLE) {
            vk.free_memory(device, img.memory, nullptr);
            if (budget_state && img.size > 0) budget_state->ReleaseGpu(img.size);
        }
        img = VkAllocatedImage{};
    }

    GpuResult CreateShaderModule(const std::vector<uint32_t>& spirv_words, VkShaderModule* out_module) const {
        if (!initialized || !out_module || !ValidateSpirvModule(spirv_words)) return GpuResult::InvalidArgument;
        VkShaderModuleCreateInfo ci{};
        ci.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO;
        ci.codeSize = spirv_words.size() * sizeof(uint32_t);
        ci.pCode = spirv_words.data();

        const VkResult r = vk.create_shader_module(device, &ci, nullptr, out_module);
        if (r != VK_SUCCESS || *out_module == VK_NULL_HANDLE) {
            *out_module = VK_NULL_HANDLE;
            return MapVkError(r);
        }
        return GpuResult::Success;
    }

    void DestroyShaderModule(VkShaderModule mod) const {
        if (initialized && mod != VK_NULL_HANDLE) vk.destroy_shader_module(device, mod, nullptr);
    }

    /// Allocates, records a command buffer (via begin/end), submits with a fence, waits, and frees resources cleanly.
    static constexpr uint32_t MaxFramesInFlight = 3;

    /// Waits for `frame_slot`'s previous GPU submission (if any) and resets its fence for asynchronous reuse.
    GpuResult BeginFrame(uint32_t frame_slot) {
        if (!initialized || frame_slot >= MaxFramesInFlight) return GpuResult::InvalidArgument;
        if (frame_in_flight[frame_slot]) {
            const VkResult wr = vk.wait_for_fences(device, 1, &frame_fences[frame_slot], VK_TRUE, UINT64_MAX);
            if (wr != VK_SUCCESS) return MapVkError(wr);
            const VkResult rr = vk.reset_fences(device, 1, &frame_fences[frame_slot]);
            if (rr != VK_SUCCESS) return MapVkError(rr);
            frame_in_flight[frame_slot] = false;
        }
        return GpuResult::Success;
    }

    /// Translates CommandRecorder commands using immutable DrawStateSnapshots (actual viewports, scissors,
    /// vertex/index buffer bindings, pipelines, barriers) and submits asynchronously on `frame_slot`.
    GpuResult ReplayAndSubmitFrameAsync(uint32_t frame_slot, const CommandRecorder& rec, VkRenderPass render_pass,
                                          VkFramebuffer framebuffer, uint32_t fb_width, uint32_t fb_height,
                                          const std::unordered_map<uint64_t, VkPipeline>& pipeline_map,
                                          const std::unordered_map<uint32_t, VkBuffer>& buffer_map) {
        if (!initialized || frame_slot >= MaxFramesInFlight || frame_in_flight[frame_slot]) {
            return GpuResult::InvalidArgument;
        }
        if (!vk.cmd_begin_render_pass || !vk.cmd_end_render_pass || !vk.cmd_bind_pipeline ||
            !vk.cmd_draw || !vk.cmd_draw_indexed || !vk.cmd_dispatch) {
            return GpuResult::UnsupportedOperation;
        }

        VkCommandBuffer cmd = frame_cmd_bufs[frame_slot];
        VkCommandBufferBeginInfo begin_ci{};
        begin_ci.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        begin_ci.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        VkResult r = vk.begin_command_buffer(cmd, &begin_ci);
        if (r != VK_SUCCESS) return MapVkError(r);

        uint64_t last_bound_desc_set = 0;
        for (const auto& c : rec.Commands()) {
            switch (c.kind) {
            case RenderCommandKind::BeginRenderPass: {
                VkRenderPassBeginInfo rpbi{};
                rpbi.sType = VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO;
                rpbi.renderPass = render_pass;
                rpbi.framebuffer = framebuffer;
                rpbi.renderArea.extent = VkExtent2D{fb_width, fb_height};
                vk.cmd_begin_render_pass(cmd, &rpbi, VK_SUBPASS_CONTENTS_INLINE);
                break;
            }
            case RenderCommandKind::EndRenderPass:
                vk.cmd_end_render_pass(cmd);
                break;
            case RenderCommandKind::BindGraphicsPipeline:
            case RenderCommandKind::BindComputePipeline: {
                const auto it = pipeline_map.find(c.pipeline_id);
                if (it == pipeline_map.end()) return GpuResult::NotFound;
                const VkPipelineBindPoint bp = (c.kind == RenderCommandKind::BindComputePipeline)
                                                   ? VK_PIPELINE_BIND_POINT_COMPUTE
                                                   : VK_PIPELINE_BIND_POINT_GRAPHICS;
                vk.cmd_bind_pipeline(cmd, bp, it->second);
                break;
            }
            case RenderCommandKind::SetViewport:
            case RenderCommandKind::SetScissor:
                break; // applied from immutable DrawStateSnapshot at draw time
            case RenderCommandKind::DrawArrays:
            case RenderCommandKind::DrawIndexed: {
                const DrawStateSnapshot* snap = rec.SnapshotOf(c);
                if (!snap) return GpuResult::InvalidArgument;

                if (vk.cmd_set_viewport && snap->viewports[0].width > 0.0f && snap->viewports[0].height > 0.0f) {
                    const Viewport& v = snap->viewports[0];
                    VkViewport vp{v.x, v.y, v.width, v.height, v.min_depth, v.max_depth};
                    vk.cmd_set_viewport(cmd, 0, 1, &vp);
                }
                if (vk.cmd_set_scissor && snap->scissors[0].width > 0 && snap->scissors[0].height > 0) {
                    const ScissorRect& s = snap->scissors[0];
                    VkRect2D sc{{s.x, s.y}, {s.width, s.height}};
                    vk.cmd_set_scissor(cmd, 0, 1, &sc);
                }

                if (vk.cmd_bind_vertex_buffers) {
                    for (uint32_t b = 0; b < 16; ++b) {
                        const auto& vb = snap->vertex_buffers[b];
                        if (vb.handle == 0) continue;
                        const auto bit = buffer_map.find(vb.handle);
                        if (bit == buffer_map.end()) return GpuResult::NotFound;
                        const VkDeviceSize off = vb.offset;
                        vk.cmd_bind_vertex_buffers(cmd, b, 1, &bit->second, &off);
                    }
                }

                if (c.kind == RenderCommandKind::DrawIndexed) {
                    if (!vk.cmd_bind_index_buffer) return GpuResult::UnsupportedOperation;
                    const auto iit = buffer_map.find(snap->index_buffer_handle);
                    if (iit == buffer_map.end()) return GpuResult::NotFound;
                    const VkIndexType idx_type = (snap->index_elem_size == 2) ? VK_INDEX_TYPE_UINT16 : VK_INDEX_TYPE_UINT32;
                    vk.cmd_bind_index_buffer(cmd, iit->second, snap->index_buffer_offset, idx_type);
                    vk.cmd_draw_indexed(cmd, c.arg0, c.arg2, c.arg1, c.iarg0, 0);
                } else {
                    vk.cmd_draw(cmd, c.arg1, c.arg2, c.arg0, 0);
                }
                last_bound_desc_set = snap->descriptor_set_id;
                (void)last_bound_desc_set;
                break;
            }
            case RenderCommandKind::DispatchCompute:
                vk.cmd_dispatch(cmd, c.arg0, c.arg1, c.arg2);
                break;
            case RenderCommandKind::PipelineBarrier:
                if (vk.cmd_pipeline_barrier) {
                    VkMemoryBarrier mb{};
                    mb.sType = VK_STRUCTURE_TYPE_MEMORY_BARRIER;
                    mb.srcAccessMask = VK_ACCESS_MEMORY_WRITE_BIT;
                    mb.dstAccessMask = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
                    vk.cmd_pipeline_barrier(cmd, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
                                            VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0, 1, &mb, 0, nullptr, 0, nullptr);
                }
                break;
            }
        }

        r = vk.end_command_buffer(cmd);
        if (r != VK_SUCCESS) return MapVkError(r);

        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        r = vk.queue_submit(graphics_queue, 1, &submit, frame_fences[frame_slot]);
        if (r != VK_SUCCESS) return MapVkError(r);

        frame_in_flight[frame_slot] = true;
        return GpuResult::Success;
    }

    GpuResult SubmitOneTimeAndWait() {
        if (!initialized) return GpuResult::InvalidArgument;

        VkCommandBufferAllocateInfo alloc_ci{};
        alloc_ci.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO;
        alloc_ci.commandPool = command_pool;
        alloc_ci.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        alloc_ci.commandBufferCount = 1;

        VkCommandBuffer cmd = VK_NULL_HANDLE;
        VkResult r = vk.allocate_command_buffers(device, &alloc_ci, &cmd);
        if (r != VK_SUCCESS || cmd == VK_NULL_HANDLE) return MapVkError(r);

        VkCommandBufferBeginInfo begin_ci{};
        begin_ci.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO;
        begin_ci.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        r = vk.begin_command_buffer(cmd, &begin_ci);
        if (r != VK_SUCCESS) {
            vk.free_command_buffers(device, command_pool, 1, &cmd);
            return MapVkError(r);
        }

        r = vk.end_command_buffer(cmd);
        if (r != VK_SUCCESS) {
            vk.free_command_buffers(device, command_pool, 1, &cmd);
            return MapVkError(r);
        }

        VkFenceCreateInfo fence_ci{};
        fence_ci.sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO;
        VkFence fence = VK_NULL_HANDLE;
        r = vk.create_fence(device, &fence_ci, nullptr, &fence);
        if (r != VK_SUCCESS || fence == VK_NULL_HANDLE) {
            vk.free_command_buffers(device, command_pool, 1, &cmd);
            return MapVkError(r);
        }

        VkSubmitInfo submit{};
        submit.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO;
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        r = vk.queue_submit(graphics_queue, 1, &submit, fence);
        if (r != VK_SUCCESS) {
            vk.destroy_fence(device, fence, nullptr);
            vk.free_command_buffers(device, command_pool, 1, &cmd);
            return MapVkError(r);
        }

        r = vk.wait_for_fences(device, 1, &fence, VK_TRUE, UINT64_MAX);
        vk.destroy_fence(device, fence, nullptr);
        vk.free_command_buffers(device, command_pool, 1, &cmd);
        return r == VK_SUCCESS ? GpuResult::Success : MapVkError(r);
    }

    GpuResult WaitIdle() const {
        if (!initialized) return GpuResult::InvalidArgument;
        return vk.device_wait_idle(device) == VK_SUCCESS ? GpuResult::Success : GpuResult::BackendError;
    }

    void Shutdown() {
        if (device != VK_NULL_HANDLE) {
            if (vk.device_wait_idle) (void)vk.device_wait_idle(device);
            for (uint32_t i = 0; i < MaxFramesInFlight; ++i) {
                if (frame_fences[i] != VK_NULL_HANDLE && vk.destroy_fence) {
                    vk.destroy_fence(device, frame_fences[i], nullptr);
                    frame_fences[i] = VK_NULL_HANDLE;
                }
                frame_in_flight[i] = false;
            }
            if (command_pool != VK_NULL_HANDLE && vk.free_command_buffers) {
                for (uint32_t i = 0; i < MaxFramesInFlight; ++i) {
                    if (frame_cmd_bufs[i] != VK_NULL_HANDLE) {
                        vk.free_command_buffers(device, command_pool, 1, &frame_cmd_bufs[i]);
                        frame_cmd_bufs[i] = VK_NULL_HANDLE;
                    }
                }
            }
        }
        if (command_pool != VK_NULL_HANDLE && device != VK_NULL_HANDLE && vk.destroy_command_pool) {
            vk.destroy_command_pool(device, command_pool, nullptr);
            command_pool = VK_NULL_HANDLE;
        }
        if (device != VK_NULL_HANDLE) {
            if (vk.device_wait_idle) (void)vk.device_wait_idle(device);
            if (vk.destroy_device) vk.destroy_device(device, nullptr);
            device = VK_NULL_HANDLE;
        }
        if (instance != VK_NULL_HANDLE && vk.destroy_instance) {
            vk.destroy_instance(instance, nullptr);
            instance = VK_NULL_HANDLE;
        }
        graphics_queue = VK_NULL_HANDLE;
        physical_device = VK_NULL_HANDLE;
        if (libvulkan) {
            dlclose(libvulkan);
            libvulkan = nullptr;
        }
        vk = VulkanDispatchTable{};
        initialized = false;
    }

    bool IsInitialized() const { return initialized; }
    const VulkanDeviceCaps& Caps() const { return caps; }

private:
    static GpuResult MapVkError(VkResult r) {
        if (r == VK_ERROR_OUT_OF_DEVICE_MEMORY || r == VK_ERROR_OUT_OF_HOST_MEMORY) return GpuResult::OutOfMemory;
        return GpuResult::BackendError;
    }

    std::optional<uint32_t> FindMemoryType(uint32_t type_filter, VkMemoryPropertyFlags props) const {
        for (uint32_t i = 0; i < mem_props.memoryTypeCount && i < VK_MAX_MEMORY_TYPES; ++i) {
            if ((type_filter & (1u << i)) && (mem_props.memoryTypes[i].propertyFlags & props) == props) {
                return i;
            }
        }
        return std::nullopt;
    }

    GpuResult LoadSystemVulkan() {
        libvulkan = dlopen("libvulkan.so.1", RTLD_NOW | RTLD_LOCAL);
        if (!libvulkan) return GpuResult::BackendError;
        vk.get_instance_proc_addr = reinterpret_cast<PFN_vkGetInstanceProcAddr>(dlsym(libvulkan, "vkGetInstanceProcAddr"));
        if (!vk.get_instance_proc_addr) return GpuResult::BackendError;
        vk.create_instance = reinterpret_cast<PFN_vkCreateInstance>(vk.get_instance_proc_addr(VK_NULL_HANDLE, "vkCreateInstance"));
        return vk.create_instance ? GpuResult::Success : GpuResult::BackendError;
    }

    void LoadInstanceFunctions() {
        auto load = [&](const char* name) { return vk.get_instance_proc_addr(instance, name); };
        vk.destroy_instance = reinterpret_cast<PFN_vkDestroyInstance>(load("vkDestroyInstance"));
        vk.enumerate_physical_devices = reinterpret_cast<PFN_vkEnumeratePhysicalDevices>(load("vkEnumeratePhysicalDevices"));
        vk.get_physical_device_properties = reinterpret_cast<PFN_vkGetPhysicalDeviceProperties>(load("vkGetPhysicalDeviceProperties"));
        vk.get_physical_device_memory_properties =
            reinterpret_cast<PFN_vkGetPhysicalDeviceMemoryProperties>(load("vkGetPhysicalDeviceMemoryProperties"));
        vk.create_device = reinterpret_cast<PFN_vkCreateDevice>(load("vkCreateDevice"));
        vk.get_device_proc_addr = reinterpret_cast<PFN_vkGetDeviceProcAddr>(load("vkGetDeviceProcAddr"));
    }

    void LoadDeviceFunctions() {
        if (!vk.get_device_proc_addr) return;
        auto load = [&](const char* name) { return vk.get_device_proc_addr(device, name); };
        vk.destroy_device = reinterpret_cast<PFN_vkDestroyDevice>(load("vkDestroyDevice"));
        vk.get_device_queue = reinterpret_cast<PFN_vkGetDeviceQueue>(load("vkGetDeviceQueue"));
        vk.device_wait_idle = reinterpret_cast<PFN_vkDeviceWaitIdle>(load("vkDeviceWaitIdle"));
        vk.create_buffer = reinterpret_cast<PFN_vkCreateBuffer>(load("vkCreateBuffer"));
        vk.destroy_buffer = reinterpret_cast<PFN_vkDestroyBuffer>(load("vkDestroyBuffer"));
        vk.get_buffer_memory_requirements =
            reinterpret_cast<PFN_vkGetBufferMemoryRequirements>(load("vkGetBufferMemoryRequirements"));
        vk.bind_buffer_memory = reinterpret_cast<PFN_vkBindBufferMemory>(load("vkBindBufferMemory"));
        vk.create_image = reinterpret_cast<PFN_vkCreateImage>(load("vkCreateImage"));
        vk.destroy_image = reinterpret_cast<PFN_vkDestroyImage>(load("vkDestroyImage"));
        vk.get_image_memory_requirements =
            reinterpret_cast<PFN_vkGetImageMemoryRequirements>(load("vkGetImageMemoryRequirements"));
        vk.bind_image_memory = reinterpret_cast<PFN_vkBindImageMemory>(load("vkBindImageMemory"));
        vk.allocate_memory = reinterpret_cast<PFN_vkAllocateMemory>(load("vkAllocateMemory"));
        vk.free_memory = reinterpret_cast<PFN_vkFreeMemory>(load("vkFreeMemory"));
        vk.create_shader_module = reinterpret_cast<PFN_vkCreateShaderModule>(load("vkCreateShaderModule"));
        vk.destroy_shader_module = reinterpret_cast<PFN_vkDestroyShaderModule>(load("vkDestroyShaderModule"));
        vk.create_command_pool = reinterpret_cast<PFN_vkCreateCommandPool>(load("vkCreateCommandPool"));
        vk.destroy_command_pool = reinterpret_cast<PFN_vkDestroyCommandPool>(load("vkDestroyCommandPool"));
        vk.allocate_command_buffers = reinterpret_cast<PFN_vkAllocateCommandBuffers>(load("vkAllocateCommandBuffers"));
        vk.free_command_buffers = reinterpret_cast<PFN_vkFreeCommandBuffers>(load("vkFreeCommandBuffers"));
        vk.begin_command_buffer = reinterpret_cast<PFN_vkBeginCommandBuffer>(load("vkBeginCommandBuffer"));
        vk.end_command_buffer = reinterpret_cast<PFN_vkEndCommandBuffer>(load("vkEndCommandBuffer"));
        vk.queue_submit = reinterpret_cast<PFN_vkQueueSubmit>(load("vkQueueSubmit"));
        vk.create_fence = reinterpret_cast<PFN_vkCreateFence>(load("vkCreateFence"));
        vk.destroy_fence = reinterpret_cast<PFN_vkDestroyFence>(load("vkDestroyFence"));
        vk.wait_for_fences = reinterpret_cast<PFN_vkWaitForFences>(load("vkWaitForFences"));
        vk.reset_fences = reinterpret_cast<PFN_vkResetFences>(load("vkResetFences"));
        vk.cmd_begin_render_pass = reinterpret_cast<PFN_vkCmdBeginRenderPass>(load("vkCmdBeginRenderPass"));
        vk.cmd_end_render_pass = reinterpret_cast<PFN_vkCmdEndRenderPass>(load("vkCmdEndRenderPass"));
        vk.cmd_bind_pipeline = reinterpret_cast<PFN_vkCmdBindPipeline>(load("vkCmdBindPipeline"));
        vk.cmd_set_viewport = reinterpret_cast<PFN_vkCmdSetViewport>(load("vkCmdSetViewport"));
        vk.cmd_set_scissor = reinterpret_cast<PFN_vkCmdSetScissor>(load("vkCmdSetScissor"));
        vk.cmd_draw = reinterpret_cast<PFN_vkCmdDraw>(load("vkCmdDraw"));
        vk.cmd_draw_indexed = reinterpret_cast<PFN_vkCmdDrawIndexed>(load("vkCmdDrawIndexed"));
        vk.cmd_dispatch = reinterpret_cast<PFN_vkCmdDispatch>(load("vkCmdDispatch"));
        vk.cmd_bind_vertex_buffers = reinterpret_cast<PFN_vkCmdBindVertexBuffers>(load("vkCmdBindVertexBuffers"));
        vk.cmd_bind_index_buffer = reinterpret_cast<PFN_vkCmdBindIndexBuffer>(load("vkCmdBindIndexBuffer"));
        vk.cmd_pipeline_barrier = reinterpret_cast<PFN_vkCmdPipelineBarrier>(load("vkCmdPipelineBarrier"));
        vk.create_semaphore = reinterpret_cast<PFN_vkCreateSemaphore>(load("vkCreateSemaphore"));
        vk.destroy_semaphore = reinterpret_cast<PFN_vkDestroySemaphore>(load("vkDestroySemaphore"));
        vk.create_swapchain_khr = reinterpret_cast<PFN_vkCreateSwapchainKHR>(load("vkCreateSwapchainKHR"));
        vk.destroy_swapchain_khr = reinterpret_cast<PFN_vkDestroySwapchainKHR>(load("vkDestroySwapchainKHR"));
        vk.acquire_next_image_khr = reinterpret_cast<PFN_vkAcquireNextImageKHR>(load("vkAcquireNextImageKHR"));
        vk.queue_present_khr = reinterpret_cast<PFN_vkQueuePresentKHR>(load("vkQueuePresentKHR"));
    }

    void* libvulkan = nullptr;
    VulkanDispatchTable vk{};
    VkInstance instance = VK_NULL_HANDLE;
    VkPhysicalDevice physical_device = VK_NULL_HANDLE;
    VkDevice device = VK_NULL_HANDLE;
    VkQueue graphics_queue = VK_NULL_HANDLE;
    VkCommandPool command_pool = VK_NULL_HANDLE;
    std::array<VkCommandBuffer, MaxFramesInFlight> frame_cmd_bufs{};
    std::array<VkFence, MaxFramesInFlight> frame_fences{};
    std::array<bool, MaxFramesInFlight> frame_in_flight{};
    VkPhysicalDeviceMemoryProperties mem_props{};
    VulkanDeviceCaps caps{};
    std::shared_ptr<GpuMemoryBudget::State> budget_state;
    bool initialized = false;
};

} // namespace KartRuntime::Nvn
