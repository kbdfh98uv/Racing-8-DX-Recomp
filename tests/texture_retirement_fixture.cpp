// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <bit>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <unordered_map>
#include <utility>
#include <variant>
#include <vector>

using u64 = std::uint64_t;
using u32 = std::uint32_t;
using VkImage = u64;
using VkDeviceMemory = u64;
using VkImageView = u64;
using VkFormat = u32;
using VkImageViewType = u32;
constexpr VkImageViewType VK_IMAGE_VIEW_TYPE_2D = 1, VK_IMAGE_VIEW_TYPE_3D = 2,
    VK_IMAGE_VIEW_TYPE_CUBE = 3, VK_IMAGE_VIEW_TYPE_2D_ARRAY = 5, VK_IMAGE_VIEW_TYPE_CUBE_ARRAY = 6;
struct VkComponentMapping { u32 r, g, b, a; };
constexpr u64 VK_NULL_HANDLE = 0;
constexpr u32 VK_FORMAT_UNDEFINED = 0;
constexpr u32 VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO = 1, VK_IMAGE_ASPECT_COLOR_BIT = 1;
struct VkImageViewCreateInfo {
    u32 sType;
    VkImage image{};
    VkImageViewType viewType{};
    VkFormat format{};
    VkComponentMapping components{};
    struct { u32 aspect, mip, levels, base, layers; } subresourceRange{};
};
namespace Shader { enum class TextureType { Color2D, Color3D, ColorCube, ColorArray2D, ColorArrayCube }; }
/* EXACT_SAMPLED_TEXTURE */

struct Driver {
    std::vector<VkImageView> views;
    std::vector<VkImageViewCreateInfo> made;
    bool fail_view = false;
    int vkCreateImageView(int, const VkImageViewCreateInfo* v, void*, VkImageView* out) {
        made.push_back(*v);
        if (fail_view) return -1;
        *out = 500 + made.size();
        return 0;
    }
    std::vector<VkImage> images;
    std::vector<VkDeviceMemory> memory;
    void vkDestroyBuffer(int, u64, void*) { assert(false); }
    void vkDestroyImageView(int, VkImageView view, void*) { views.push_back(view); }
    void vkDestroyImage(int, VkImage image, void*) { images.push_back(image); }
    void vkFreeMemory(int, VkDeviceMemory mem, void*) { memory.push_back(mem); }
};
struct Backend {
    int device = 0;
    Driver vk;
    std::vector<RetiredTexture> retired, retired_prev;
    std::vector<std::pair<u64, u64>> staging_retired, staging_retired_prev;
    std::unordered_map<u64, SampledTexture> sampled;
    size_t textures_refreshed = 0, texture_view_mismatch = 0;
    VkImageView ResolveView(SampledTexture& tex, Shader::TextureType type) {
        const auto log_fail = [](const char*, u64) {};
        const u64 key = 3;
        /* EXACT_VIEW_CHOICE */
    }
    /* EXACT_RETIRE_TEXTURE */
    /* EXACT_DESTROY_RETIRED */
    void Replace(u64 key, SampledTexture fresh) {
        auto it = sampled.find(key);
        assert(it != sampled.end());
        /* EXACT_REPLACE_TEXTURE */
    }
};

int main() {
    static_assert(sizeof(RetiredTexture) < sizeof(SampledTexture));
    static_assert(SampledViewCache::types ==
                  std::array<VkImageViewType, 5>{1, 2, 3, 5, 6});
    using Type = Shader::TextureType;
    const std::array requested{Type::Color2D, Type::Color3D, Type::ColorCube,
                               Type::ColorArray2D, Type::ColorArrayCube};
    const std::array<u32, 5> layers{1, 1, 6, 12, 12};
    for (size_t i = 0; i < requested.size(); ++i) {
        Backend b;
        SampledTexture tex;
        tex.image = 90;
        tex.format = 8;
        tex.levels = 4;
        tex.layers = 12;
        assert(!b.ResolveView(tex, Type::ColorCube));
        assert(b.vk.made.empty() && b.texture_view_mismatch == 1);
        tex.is_3d = i == 1;
        tex.cube = true;
        const bool fail = (i % 2) != 0;
        b.vk.fail_view = fail;
        assert(b.ResolveView(tex, requested[i]) == (fail ? 0u : 501u));
        b.vk.fail_view = !fail; // both successes and null failures are cached
        assert(b.ResolveView(tex, requested[i]) == (fail ? 0u : 501u));
        assert(b.vk.made.size() == 1);
        const auto& view = b.vk.made.front();
        assert(view.viewType == SampledViewCache::types[i] && view.format == 8 && view.image == 90);
        assert(view.subresourceRange.levels == 4 && view.subresourceRange.layers == layers[i]);
    }
    size_t cases = 0;
    for (u32 mask = 0; mask < 32; ++mask) {
        for (u32 nulls = 0; nulls < 32; ++nulls) {
            Backend b;
            SampledTexture first;
            first.ok = true;
            first.image = 100;
            first.memory = 200;
            std::vector<VkImageView> expected;
            // Insert out of order; retirement visits ascending Vulkan type.
            for (u32 j = 5; j-- > 0;) {
                auto slot = static_cast<SampledViewCache::Slot>(j);
                assert(!first.views.Find(slot));
                if ((mask >> j) & 1u) first.views.Store(slot, (nulls >> j) & 1u ? 0 : 1000 + j);
            }
            for (u32 j = 0; j < 5; ++j) {
                const auto* ptr = first.views.Find(static_cast<SampledViewCache::Slot>(j));
                assert((ptr != nullptr) == (((mask >> j) & 1u) != 0));
                if (ptr) {
                    const u64 view = (nulls >> j) & 1u ? 0 : 1000 + j;
                    assert(*ptr == view);
                    expected.push_back(view);
                }
            }
            auto it = b.sampled.emplace(3, std::move(first)).first;

            SampledTexture rejected;
            b.Replace(3, std::move(rejected));
            assert(b.retired.empty() && !b.textures_refreshed);

            SampledTexture fresh;
            fresh.ok = true;
            fresh.image = 101;
            fresh.memory = 201;
            fresh.views.Store(SampledViewCache::kCubeArray, 2000);
            b.Replace(3, std::move(fresh));
            assert(b.textures_refreshed == 1);
            assert(it->second.image == 101 && *it->second.views.Find(SampledViewCache::kCubeArray) == 2000);
            assert(b.retired.size() == 1 && b.retired[0].image == 100);
            // Keep the other retirement representation in the same queue.
            b.retired.emplace_back();
            auto& target = b.retired.back();
            target.image = 102;
            target.memory = 202;
            target.TargetViews().emplace(1001, 3001);
            target.TargetViews().emplace(1000, 3000);
            expected.push_back(3000);
            expected.push_back(3001);
            b.DestroyRetired();
            assert(b.vk.views.empty() && b.vk.images.empty() && b.vk.memory.empty());
            b.RetireTexture(std::move(it->second));
            b.sampled.erase(it);
            b.DestroyRetired();
            assert(b.vk.views == expected);
            assert((b.vk.images == std::vector<VkImage>{100, 102}));
            assert((b.vk.memory == std::vector<VkDeviceMemory>{200, 202}));
            b.DestroyRetired();
            b.DestroyRetired();
            expected.push_back(2000);
            assert(b.vk.views == expected);
            assert((b.vk.images == std::vector<VkImage>{100, 102, 101}));
            assert((b.vk.memory == std::vector<VkDeviceMemory>{200, 202, 201}));
            ++cases;
        }
    }
    std::printf("%zu sampled view combinations, cached failures and retirement-order scenarios PASS\n", cases);
}
