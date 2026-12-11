// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <cstddef>
#include <cstdio>
#include <vector>

using std::size_t;
enum Type { VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, Uniform, Storage, Unsupported };
struct Descriptor { Type type; size_t count; };
struct ImageInfo { size_t view, sampler, layout; };
struct Program {
    /* EXACT_DRAW_IMAGE_COUNT */
};

int main() {
    size_t cases = 0;
    for (size_t uniforms : {0u, 1u, 16u, 64u}) {
        for (size_t storage : {0u, 1u, 32u}) {
            for (size_t images : {0u, 1u, 8u, 32u}) {
                for (size_t array_size : {1u, 3u, 16u}) {
                    std::vector<Descriptor> descriptions;
                    for (size_t i = 0; i < uniforms; ++i) descriptions.push_back({Uniform, 1});
                    for (size_t i = 0; i < storage; ++i) descriptions.push_back({Storage, 4});
                    for (size_t i = 0; i < images; ++i) {
                        descriptions.push_back({VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, array_size});
                        descriptions.push_back({Uniform, 1});
                    }
                    descriptions.push_back({Unsupported, 4096});
                    Program entry;
                    const auto* prog = &entry;
                    for (auto desc : descriptions) {
                        const auto type = desc.type;
                        const std::array list{desc};
                        const size_t i = 0;
                        /* EXACT_COUNT_ACCUMULATION */
                    }
                    assert(entry.draw_image_elements == images * array_size);
                    std::vector<ImageInfo> image_infos;
                    /* EXACT_DRAW_IMAGE_RESERVE */
                    const auto* base = image_infos.data();
                    std::vector<const ImageInfo*> pointers;
                    for (auto desc : descriptions) {
                        if (desc.type != VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER) continue;
                        const auto first = image_infos.size();
                        for (size_t i = 0; i < desc.count; ++i)
                            image_infos.push_back({first + i, i, 0});
                        pointers.push_back(&image_infos[first]);
                    }
                    assert(image_infos.size() == entry.draw_image_elements);
                    assert(image_infos.data() == base);
                    for (size_t i = 0; i < pointers.size(); ++i)
                        for (size_t j = 0; j < array_size; ++j)
                            assert(pointers[i][j].view == i * array_size + j);
                    ++cases;
                }
            }
        }
    }
    std::printf("%zu descriptor image reserve/pointer stability comparisons PASS\n", cases);
}
