// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn/vk_backend.h: official-header mock dispatch, VkDeviceMemory allocation/binding,
// command submission, failure-injection rollback, and optional real libvulkan.so.1 smoke test.
#include <cstdio>

#if !__has_include(<vulkan/vulkan.h>)
int main() {
    std::printf("SKIP: <vulkan/vulkan.h> not installed on build host; official-header compilation required in CI\n");
    return 0;
}
#else
#include "../nvn/vk_backend.h"

#include <cassert>
#include <cstring>
#include <vector>

using namespace KartRuntime::Nvn;

namespace {

struct MockVkState {
    int live_instances = 0;
    int live_devices = 0;
    int live_buffers = 0;
    int live_images = 0;
    int live_memories = 0;
    int live_shaders = 0;
    int live_pools = 0;
    int live_cmdbufs = 0;
    int live_fences = 0;
    int bound_buffers = 0;
    int bound_images = 0;
    int cmd_vb_binds = 0;
    int cmd_ib_binds = 0;
    int cmd_draws_indexed = 0;
    float last_vp_w = 0.0f;

    VkResult fail_create_instance = VK_SUCCESS;
    uint32_t gpu_count = 1;
    VkResult fail_create_device = VK_SUCCESS;
    VkResult fail_create_buffer = VK_SUCCESS;
    VkResult fail_create_image = VK_SUCCESS;
    VkResult fail_allocate_memory = VK_SUCCESS;
    VkResult fail_bind_memory = VK_SUCCESS;
    VkResult fail_create_shader = VK_SUCCESS;
    VkResult fail_queue_submit = VK_SUCCESS;
    VkResult fail_wait_idle = VK_SUCCESS;
} g_mock;

void ResetMock() { g_mock = MockVkState{}; }

VkResult VKAPI_CALL MockCreateInstance(const VkInstanceCreateInfo*, const VkAllocationCallbacks*, VkInstance* out) {
    if (g_mock.fail_create_instance != VK_SUCCESS) return g_mock.fail_create_instance;
    ++g_mock.live_instances;
    *out = reinterpret_cast<VkInstance>(uintptr_t{0x1000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyInstance(VkInstance inst, const VkAllocationCallbacks*) {
    if (inst != VK_NULL_HANDLE) --g_mock.live_instances;
}
VkResult VKAPI_CALL MockEnumeratePhysicalDevices(VkInstance, uint32_t* count, VkPhysicalDevice* devs) {
    if (!devs) {
        *count = g_mock.gpu_count;
        return VK_SUCCESS;
    }
    if (*count > 0 && g_mock.gpu_count > 0) {
        devs[0] = reinterpret_cast<VkPhysicalDevice>(uintptr_t{0x2000});
        *count = 1;
    } else {
        *count = 0;
    }
    return VK_SUCCESS;
}
void VKAPI_CALL MockGetPhysicalDeviceProperties(VkPhysicalDevice, VkPhysicalDeviceProperties* props) {
    std::memset(props, 0, sizeof(*props));
    props->vendorID = 0x8086;
    props->deviceID = 0x46D1;
    props->limits.minUniformBufferOffsetAlignment = 64;
    props->limits.minStorageBufferOffsetAlignment = 16;
}
void VKAPI_CALL MockGetPhysicalDeviceMemoryProperties(VkPhysicalDevice, VkPhysicalDeviceMemoryProperties* mem) {
    std::memset(mem, 0, sizeof(*mem));
    mem->memoryTypeCount = 2;
    mem->memoryTypes[0].propertyFlags = VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT;
    mem->memoryTypes[1].propertyFlags = VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT;
}
VkResult VKAPI_CALL MockCreateDevice(VkPhysicalDevice, const VkDeviceCreateInfo*, const VkAllocationCallbacks*, VkDevice* out) {
    if (g_mock.fail_create_device != VK_SUCCESS) return g_mock.fail_create_device;
    ++g_mock.live_devices;
    *out = reinterpret_cast<VkDevice>(uintptr_t{0x3000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyDevice(VkDevice dev, const VkAllocationCallbacks*) {
    if (dev != VK_NULL_HANDLE) --g_mock.live_devices;
}
void VKAPI_CALL MockGetDeviceQueue(VkDevice, uint32_t, uint32_t, VkQueue* out) {
    *out = reinterpret_cast<VkQueue>(uintptr_t{0x4000});
}
VkResult VKAPI_CALL MockDeviceWaitIdle(VkDevice) { return g_mock.fail_wait_idle; }
VkResult VKAPI_CALL MockCreateBuffer(VkDevice, const VkBufferCreateInfo*, const VkAllocationCallbacks*, VkBuffer* out) {
    if (g_mock.fail_create_buffer != VK_SUCCESS) return g_mock.fail_create_buffer;
    ++g_mock.live_buffers;
    *out = reinterpret_cast<VkBuffer>(uintptr_t{0x5000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyBuffer(VkDevice, VkBuffer buf, const VkAllocationCallbacks*) {
    if (buf != VK_NULL_HANDLE) --g_mock.live_buffers;
}
void VKAPI_CALL MockGetBufferMemoryRequirements(VkDevice, VkBuffer, VkMemoryRequirements* reqs) {
    reqs->size = 4096;
    reqs->alignment = 256;
    reqs->memoryTypeBits = 0x3u;
}
VkResult VKAPI_CALL MockBindBufferMemory(VkDevice, VkBuffer, VkDeviceMemory, VkDeviceSize) {
    if (g_mock.fail_bind_memory != VK_SUCCESS) return g_mock.fail_bind_memory;
    ++g_mock.bound_buffers;
    return VK_SUCCESS;
}
VkResult VKAPI_CALL MockCreateImage(VkDevice, const VkImageCreateInfo*, const VkAllocationCallbacks*, VkImage* out) {
    if (g_mock.fail_create_image != VK_SUCCESS) return g_mock.fail_create_image;
    ++g_mock.live_images;
    *out = reinterpret_cast<VkImage>(uintptr_t{0x6000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyImage(VkDevice, VkImage img, const VkAllocationCallbacks*) {
    if (img != VK_NULL_HANDLE) --g_mock.live_images;
}
void VKAPI_CALL MockGetImageMemoryRequirements(VkDevice, VkImage, VkMemoryRequirements* reqs) {
    reqs->size = 16384;
    reqs->alignment = 4096;
    reqs->memoryTypeBits = 0x1u;
}
VkResult VKAPI_CALL MockBindImageMemory(VkDevice, VkImage, VkDeviceMemory, VkDeviceSize) {
    if (g_mock.fail_bind_memory != VK_SUCCESS) return g_mock.fail_bind_memory;
    ++g_mock.bound_images;
    return VK_SUCCESS;
}
VkResult VKAPI_CALL MockAllocateMemory(VkDevice, const VkMemoryAllocateInfo*, const VkAllocationCallbacks*, VkDeviceMemory* out) {
    if (g_mock.fail_allocate_memory != VK_SUCCESS) return g_mock.fail_allocate_memory;
    ++g_mock.live_memories;
    *out = reinterpret_cast<VkDeviceMemory>(uintptr_t{0x7000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockFreeMemory(VkDevice, VkDeviceMemory mem, const VkAllocationCallbacks*) {
    if (mem != VK_NULL_HANDLE) --g_mock.live_memories;
}
VkResult VKAPI_CALL MockCreateShaderModule(VkDevice, const VkShaderModuleCreateInfo*, const VkAllocationCallbacks*, VkShaderModule* out) {
    if (g_mock.fail_create_shader != VK_SUCCESS) return g_mock.fail_create_shader;
    ++g_mock.live_shaders;
    *out = reinterpret_cast<VkShaderModule>(uintptr_t{0x8000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyShaderModule(VkDevice, VkShaderModule mod, const VkAllocationCallbacks*) {
    if (mod != VK_NULL_HANDLE) --g_mock.live_shaders;
}
VkResult VKAPI_CALL MockCreateCommandPool(VkDevice, const VkCommandPoolCreateInfo*, const VkAllocationCallbacks*, VkCommandPool* out) {
    ++g_mock.live_pools;
    *out = reinterpret_cast<VkCommandPool>(uintptr_t{0x9000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyCommandPool(VkDevice, VkCommandPool pool, const VkAllocationCallbacks*) {
    if (pool != VK_NULL_HANDLE) --g_mock.live_pools;
}
VkResult VKAPI_CALL MockAllocateCommandBuffers(VkDevice, const VkCommandBufferAllocateInfo* info, VkCommandBuffer* out) {
    for (uint32_t i = 0; i < info->commandBufferCount; ++i) {
        ++g_mock.live_cmdbufs;
        out[i] = reinterpret_cast<VkCommandBuffer>(uintptr_t{0xA000 + i});
    }
    return VK_SUCCESS;
}
void VKAPI_CALL MockFreeCommandBuffers(VkDevice, VkCommandPool, uint32_t count, const VkCommandBuffer*) {
    g_mock.live_cmdbufs -= static_cast<int>(count);
}
VkResult VKAPI_CALL MockBeginCommandBuffer(VkCommandBuffer, const VkCommandBufferBeginInfo*) { return VK_SUCCESS; }
VkResult VKAPI_CALL MockEndCommandBuffer(VkCommandBuffer) { return VK_SUCCESS; }
VkResult VKAPI_CALL MockQueueSubmit(VkQueue, uint32_t, const VkSubmitInfo*, VkFence) { return g_mock.fail_queue_submit; }
VkResult VKAPI_CALL MockCreateFence(VkDevice, const VkFenceCreateInfo*, const VkAllocationCallbacks*, VkFence* out) {
    ++g_mock.live_fences;
    *out = reinterpret_cast<VkFence>(uintptr_t{0xB000});
    return VK_SUCCESS;
}
void VKAPI_CALL MockDestroyFence(VkDevice, VkFence f, const VkAllocationCallbacks*) {
    if (f != VK_NULL_HANDLE) --g_mock.live_fences;
}
VkResult VKAPI_CALL MockWaitForFences(VkDevice, uint32_t, const VkFence*, VkBool32, uint64_t) { return VK_SUCCESS; }
VkResult VKAPI_CALL MockResetFences(VkDevice, uint32_t, const VkFence*) { return VK_SUCCESS; }
void VKAPI_CALL MockCmdBeginRenderPass(VkCommandBuffer, const VkRenderPassBeginInfo*, VkSubpassContents) {}
void VKAPI_CALL MockCmdEndRenderPass(VkCommandBuffer) {}
void VKAPI_CALL MockCmdBindPipeline(VkCommandBuffer, VkPipelineBindPoint, VkPipeline) {}
void VKAPI_CALL MockCmdSetViewport(VkCommandBuffer, uint32_t, uint32_t, const VkViewport* vp) {
    if (vp) g_mock.last_vp_w = vp[0].width;
}
void VKAPI_CALL MockCmdSetScissor(VkCommandBuffer, uint32_t, uint32_t, const VkRect2D*) {}
void VKAPI_CALL MockCmdBindVertexBuffers(VkCommandBuffer, uint32_t, uint32_t count, const VkBuffer*, const VkDeviceSize*) {
    g_mock.cmd_vb_binds += static_cast<int>(count);
}
void VKAPI_CALL MockCmdBindIndexBuffer(VkCommandBuffer, VkBuffer, VkDeviceSize, VkIndexType) {
    ++g_mock.cmd_ib_binds;
}
void VKAPI_CALL MockCmdDraw(VkCommandBuffer, uint32_t, uint32_t, uint32_t, uint32_t) {}
void VKAPI_CALL MockCmdDrawIndexed(VkCommandBuffer, uint32_t, uint32_t, uint32_t, int32_t, uint32_t) {
    ++g_mock.cmd_draws_indexed;
}
void VKAPI_CALL MockCmdDispatch(VkCommandBuffer, uint32_t, uint32_t, uint32_t) {}
void VKAPI_CALL MockCmdPipelineBarrier(VkCommandBuffer, VkPipelineStageFlags, VkPipelineStageFlags, VkDependencyFlags,
                                       uint32_t, const VkMemoryBarrier*, uint32_t, const VkBufferMemoryBarrier*,
                                       uint32_t, const VkImageMemoryBarrier*) {}

VulkanDispatchTable MakeMockDispatch() {
    VulkanDispatchTable t;
    t.create_instance = MockCreateInstance;
    t.destroy_instance = MockDestroyInstance;
    t.enumerate_physical_devices = MockEnumeratePhysicalDevices;
    t.get_physical_device_properties = MockGetPhysicalDeviceProperties;
    t.get_physical_device_memory_properties = MockGetPhysicalDeviceMemoryProperties;
    t.create_device = MockCreateDevice;
    t.destroy_device = MockDestroyDevice;
    t.get_device_queue = MockGetDeviceQueue;
    t.device_wait_idle = MockDeviceWaitIdle;
    t.create_buffer = MockCreateBuffer;
    t.destroy_buffer = MockDestroyBuffer;
    t.get_buffer_memory_requirements = MockGetBufferMemoryRequirements;
    t.bind_buffer_memory = MockBindBufferMemory;
    t.create_image = MockCreateImage;
    t.destroy_image = MockDestroyImage;
    t.get_image_memory_requirements = MockGetImageMemoryRequirements;
    t.bind_image_memory = MockBindImageMemory;
    t.allocate_memory = MockAllocateMemory;
    t.free_memory = MockFreeMemory;
    t.create_shader_module = MockCreateShaderModule;
    t.destroy_shader_module = MockDestroyShaderModule;
    t.create_command_pool = MockCreateCommandPool;
    t.destroy_command_pool = MockDestroyCommandPool;
    t.allocate_command_buffers = MockAllocateCommandBuffers;
    t.free_command_buffers = MockFreeCommandBuffers;
    t.begin_command_buffer = MockBeginCommandBuffer;
    t.end_command_buffer = MockEndCommandBuffer;
    t.queue_submit = MockQueueSubmit;
    t.create_fence = MockCreateFence;
    t.destroy_fence = MockDestroyFence;
    t.wait_for_fences = MockWaitForFences;
    t.reset_fences = MockResetFences;
    t.cmd_begin_render_pass = MockCmdBeginRenderPass;
    t.cmd_end_render_pass = MockCmdEndRenderPass;
    t.cmd_bind_pipeline = MockCmdBindPipeline;
    t.cmd_set_viewport = MockCmdSetViewport;
    t.cmd_set_scissor = MockCmdSetScissor;
    t.cmd_bind_vertex_buffers = MockCmdBindVertexBuffers;
    t.cmd_bind_index_buffer = MockCmdBindIndexBuffer;
    t.cmd_draw = MockCmdDraw;
    t.cmd_draw_indexed = MockCmdDrawIndexed;
    t.cmd_dispatch = MockCmdDispatch;
    t.cmd_pipeline_barrier = MockCmdPipelineBarrier;
    return t;
}

std::vector<uint32_t> MakeValidSpirv() {
    ShaderProgramIr ir;
    ir.stage = ShaderStage::Vertex;
    IrOp ex;
    ex.opcode = IrOpcode::Exit;
    ir.ops.push_back(ex);
    SpirvTranslator t;
    auto r = t.Translate(ir);
    assert(r.status == GpuResult::Success);
    return r.words;
}

void TestMockLifecycleMemoryAndSubmit() {
    ResetMock();
    const auto dispatch = MakeMockDispatch();
    GpuMemoryBudget budget{};
    VkBackendDevice dev;
    assert(dev.Initialize(budget, &dispatch) == GpuResult::Success);
    assert(dev.IsInitialized() && g_mock.live_instances == 1 && g_mock.live_devices == 1 && g_mock.live_pools == 1);

    VkAllocatedBuffer buf;
    assert(dev.CreateBuffer(1024, VK_BUFFER_USAGE_VERTEX_BUFFER_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &buf) ==
           GpuResult::Success);
    assert(g_mock.live_buffers == 1 && g_mock.live_memories == 1 && g_mock.bound_buffers == 1);
    assert(budget.UsedGpuBytes() == 4096);
    dev.DestroyBuffer(buf);
    assert(g_mock.live_buffers == 0 && g_mock.live_memories == 0 && budget.UsedGpuBytes() == 0);

    VkAllocatedImage img;
    assert(dev.CreateImage(GpuTextureDesc{.width = 1280, .height = 720, .format = NvnFormat::BGRA8_UNORM},
                           VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &img) ==
           GpuResult::Success);
    assert(g_mock.live_images == 1 && g_mock.live_memories == 1 && g_mock.bound_images == 1);
    assert(budget.UsedGpuBytes() == 16384);
    dev.DestroyImage(img);
    assert(g_mock.live_images == 0 && g_mock.live_memories == 0 && budget.UsedGpuBytes() == 0);

    assert(dev.SubmitOneTimeAndWait() == GpuResult::Success);
    assert(g_mock.live_cmdbufs == 3 && g_mock.live_fences == 3); // 3 persistent frame-in-flight resources

    // Asynchronous immutable-state replay test
    {
        GpuResourceManager mgr{dev.Caps(), budget};
        PipelineCache pcache{16};
        DescriptorAllocator dalloc{32};
        CommandRecorder rec{mgr, pcache, dalloc};

        uint32_t rt = 0, vb = 0, ib = 0;
        assert(mgr.CreateTexture(GpuTextureDesc{.width = 640, .height = 480, .format = NvnFormat::RGBA8_UNORM}, &rt) ==
               GpuResult::Success);
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &vb) == GpuResult::Success);
        assert(mgr.CreateBuffer(GpuBufferDesc{.size = 1024}, &ib) == GpuResult::Success);

        rec.BindShaders(1, 2);
        assert(rec.SetViewport(0, Viewport{.width = 640.0f, .height = 480.0f}) == GpuResult::Success);
        assert(rec.SetScissor(0, ScissorRect{.width = 640, .height = 480}) == GpuResult::Success);
        assert(rec.BindVertexBuffer(0, vb, 0, 32) == GpuResult::Success);
        assert(rec.BindIndexBuffer(ib, 0, 4) == GpuResult::Success);
        RenderPassDesc rp;
        rp.color_attachments.push_back(ColorAttachmentDesc{.texture_handle = rt});
        assert(rec.BeginRenderPass(rp) == GpuResult::Success);
        assert(rec.DrawIndexed(PrimitiveTopology::TriangleList, 12, 0, 0, 1) == GpuResult::Success);
        assert(rec.EndRenderPass() == GpuResult::Success);

        std::unordered_map<uint64_t, VkPipeline> pmap{{1ull, reinterpret_cast<VkPipeline>(uintptr_t{0xC000})}};
        std::unordered_map<uint32_t, VkBuffer> bmap{
            {vb, reinterpret_cast<VkBuffer>(uintptr_t{0xD000})},
            {ib, reinterpret_cast<VkBuffer>(uintptr_t{0xD001})},
        };
        assert(dev.BeginFrame(0) == GpuResult::Success);
        assert(dev.ReplayAndSubmitFrameAsync(0, rec, reinterpret_cast<VkRenderPass>(uintptr_t{0xE000}),
                                             reinterpret_cast<VkFramebuffer>(uintptr_t{0xF000}), 640, 480, pmap, bmap) ==
               GpuResult::Success);
        assert(g_mock.cmd_vb_binds == 1 && g_mock.cmd_ib_binds == 1 && g_mock.cmd_draws_indexed == 1);
        assert(g_mock.last_vp_w == 640.0f);
        assert(dev.BeginFrame(0) == GpuResult::Success); // waits & resets fence 0
    }

    VkShaderModule sm = VK_NULL_HANDLE;
    assert(dev.CreateShaderModule(MakeValidSpirv(), &sm) == GpuResult::Success && g_mock.live_shaders == 1);
    dev.DestroyShaderModule(sm);
    assert(g_mock.live_shaders == 0);

    dev.Shutdown();
    assert(!dev.IsInitialized() && g_mock.live_instances == 0 && g_mock.live_devices == 0 && g_mock.live_pools == 0);
    std::printf("vk_backend mock lifecycle, VkDeviceMemory & submit: passed\n");
}

void TestFailureInjectionAndRollback() {
    const auto dispatch = MakeMockDispatch();

    // Missing destroy_device must still safely roll back VkInstance without crashing.
    {
        ResetMock();
        auto bad = dispatch;
        bad.destroy_device = nullptr;
        GpuMemoryBudget budget{};
        VkBackendDevice dev;
        assert(dev.Initialize(budget, &bad) == GpuResult::BackendError);
        assert(g_mock.live_instances == 0);
    }

    // Memory allocation failure rolls back VkBuffer and budget
    {
        ResetMock();
        GpuMemoryBudget budget{};
        VkBackendDevice dev;
        assert(dev.Initialize(budget, &dispatch) == GpuResult::Success);
        g_mock.fail_allocate_memory = VK_ERROR_OUT_OF_DEVICE_MEMORY;
        VkAllocatedBuffer buf;
        assert(dev.CreateBuffer(1024, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &buf) ==
               GpuResult::OutOfMemory);
        assert(g_mock.live_buffers == 0 && g_mock.live_memories == 0 && budget.UsedGpuBytes() == 0);

        g_mock.fail_allocate_memory = VK_SUCCESS;
        g_mock.fail_bind_memory = VK_ERROR_DEVICE_LOST;
        assert(dev.CreateBuffer(1024, VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT, &buf) ==
               GpuResult::BackendError);
        assert(g_mock.live_buffers == 0 && g_mock.live_memories == 0 && budget.UsedGpuBytes() == 0);

        g_mock.fail_bind_memory = VK_SUCCESS;
        g_mock.fail_queue_submit = VK_ERROR_DEVICE_LOST;
        assert(dev.SubmitOneTimeAndWait() == GpuResult::BackendError);
        assert(g_mock.live_cmdbufs == 3 && g_mock.live_fences == 3);

        dev.Shutdown();
    }
    std::printf("vk_backend failure injection & rollback: passed\n");
}

} // namespace

int main(int argc, char** argv) {
    if (argc == 2 && std::strcmp(argv[1], "--real-vulkan-smoke") == 0) {
        GpuMemoryBudget budget{};
        VkBackendDevice dev;
        assert(dev.Initialize(budget, nullptr) == GpuResult::Success);
        VkAllocatedBuffer buf;
        assert(dev.CreateBuffer(4096, VK_BUFFER_USAGE_TRANSFER_SRC_BIT, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT, &buf) ==
               GpuResult::Success);
        assert(dev.SubmitOneTimeAndWait() == GpuResult::Success);
        dev.DestroyBuffer(buf);
        dev.Shutdown();
        std::printf("vk_backend real Vulkan smoke test: passed\n");
        return 0;
    }
    TestMockLifecycleMemoryAndSubmit();
    TestFailureInjectionAndRollback();
    std::printf("nvn_vk_backend: all tests passed\n");
    return 0;
}
#endif
