// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <map>
#include <unordered_map>
#include <utility>
#include <vector>

using u64 = std::uint64_t;
using u32 = std::uint32_t;
using VkImage = u64;
using VkDeviceMemory = u64;
using VkImageView = u64;
using VkFormat = u32;
struct VkComponentMapping { u32 r, g, b, a; };
constexpr u64 VK_NULL_HANDLE = 0;
constexpr u32 VK_FORMAT_UNDEFINED = 0;
/* EXACT_SAMPLED_TEXTURE */

struct Driver {
    std::vector<VkImageView> views;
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
    size_t textures_refreshed = 0;
    /* EXACT_RETIRE_TEXTURE */
    /* EXACT_DESTROY_RETIRED */
    void Replace(u64 key, SampledTexture fresh) {
        auto it = sampled.find(key);
        assert(it != sampled.end());
        /* EXACT_REPLACE_TEXTURE */
    }
};

int main() {
    size_t cases = 0;
    static_assert(sizeof(RetiredTexture) < sizeof(SampledTexture));
    for (u64 count = 0; count <= 8; ++count) {
        Backend b;
        SampledTexture first;
        first.ok = true;
        first.image = 100;
        first.memory = 200;
        for (u64 j = 0; j < count; ++j) first.views.emplace(j, 1000 + j);
        const auto* first_node = first.views.empty() ? nullptr : &*first.views.begin();
        auto it = b.sampled.emplace(3, std::move(first)).first;
        if (count) assert(&*it->second.views.begin() == first_node);

        SampledTexture rejected;
        b.Replace(3, std::move(rejected));
        assert(b.retired.empty() && !b.textures_refreshed);

        SampledTexture fresh;
        fresh.ok = true;
        fresh.image = 101;
        fresh.memory = 201;
        fresh.views.emplace(8, 2000);
        const auto* fresh_node = &*fresh.views.begin();
        b.Replace(3, std::move(fresh));
        assert(b.textures_refreshed == 1);
        assert(it->second.image == 101 && &*it->second.views.begin() == fresh_node);
        assert(b.retired.size() == 1 && b.retired[0].image == 100);
        if (count) assert(&*b.retired[0].views.begin() == first_node);
        b.DestroyRetired();
        assert(b.vk.views.empty() && b.vk.images.empty() && b.vk.memory.empty());
        b.RetireTexture(std::move(it->second));
        b.sampled.erase(it);
        b.DestroyRetired();
        assert(b.vk.views.size() == count);
        assert(b.vk.images == std::vector<VkImage>{100});
        assert(b.vk.memory == std::vector<VkDeviceMemory>{200});
        for (u64 j = 0; j < count; ++j) assert(b.vk.views[j] == 1000 + j);
        b.DestroyRetired();
        b.DestroyRetired();
        assert(b.vk.views.size() == count + 1 && b.vk.views.back() == 2000);
        assert((b.vk.images == std::vector<VkImage>{100, 101}));
        assert((b.vk.memory == std::vector<VkDeviceMemory>{200, 201}));
        ++cases;
    }
    std::printf("%zu texture view move, replacement and retirement scenarios PASS\n", cases);
}
