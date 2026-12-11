// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <cstdint>
#include <vector>

using u32 = std::uint32_t;
constexpr int VK_IMAGE_ASPECT_COLOR_BIT=1, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL=2;
struct Subresource { u32 aspect, level, layer, layers; };
struct Offset { int x,y,z; };
struct Extent { u32 width,height,depth; };
struct VkBufferImageCopy {
    std::uint64_t bufferOffset;
    u32 bufferRowLength, bufferImageHeight;
    Subresource imageSubresource;
    Offset imageOffset;
    Extent imageExtent;
};
struct SourceRegion {
    std::uint64_t buffer_offset;
    u32 buffer_row_length, buffer_image_height;
    struct { u32 base_level, base_layer, num_layers; } image_subresource;
    Offset image_offset;
    Extent image_extent;
};
struct Mock {
    const std::vector<SourceRegion>& expected;
    std::uint64_t start;
    bool is_3d;
    void vkCmdCopyBufferToImage(int, int, int, int, u32 count, const VkBufferImageCopy* regions) {
        assert(count==expected.size());
        for (u32 i=0;i<count;++i) {
            const auto& a=regions[i]; const auto& b=expected[i];
            assert(a.bufferOffset==start+b.buffer_offset && a.bufferRowLength==b.buffer_row_length
                   && a.bufferImageHeight==b.buffer_image_height);
            assert(a.imageSubresource.aspect==VK_IMAGE_ASPECT_COLOR_BIT &&
                   a.imageSubresource.level==b.image_subresource.base_level &&
                   a.imageSubresource.layer==(is_3d?0:b.image_subresource.base_layer) &&
                   a.imageSubresource.layers==(is_3d?1:b.image_subresource.num_layers));
            assert(a.imageOffset.x==b.image_offset.x && a.imageOffset.y==b.image_offset.y &&
                   a.imageOffset.z==b.image_offset.z);
            assert(a.imageExtent.width==b.image_extent.width && a.imageExtent.height==b.image_extent.height &&
                   a.imageExtent.depth==b.image_extent.depth);
        }
    }
};
void Upload(const std::vector<SourceRegion>& copies, bool is_3d, std::uint64_t src_offset) {
    Mock vk{copies,src_offset,is_3d};
    const int cmd=1, src_buffer=2;
    const struct { int image; } tex{3};
/* EXACT_REGIONS */
}
int main() {
    for (u32 count : {0u,1u,8u,16u,17u,48u,96u}) {
        std::vector<SourceRegion> src;
        for(u32 i=0;i<count;++i) {
            int v=static_cast<int>(i);
            src.push_back({4ull*i+1,2*i,3*i,{i,i+1,i+2},{-v,2*v,42+v},{i+8,i+6,i+4}});
        }
        Upload(src,false,0);
        Upload(src,true,1ull<<40);
    }
}
