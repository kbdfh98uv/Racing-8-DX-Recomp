// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <cstdint>
#include <iostream>
#include <vector>

using u32 = std::uint32_t;
using VkShaderStageFlags = u32;
enum VkDescriptorType {
    VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
    VK_DESCRIPTOR_TYPE_UNIFORM_TEXEL_BUFFER, VK_DESCRIPTOR_TYPE_STORAGE_TEXEL_BUFFER,
    VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE
};
struct VkDescriptorSetLayoutBinding {
    u32 binding;
    VkDescriptorType type;
    u32 count;
    VkShaderStageFlags flags;
    const void* immutable;
};
struct ProgramEntry {
    struct Descriptor { VkDescriptorType type; u32 binding, count; int stage; u32 index; };
    std::vector<Descriptor> descriptors;
    size_t draw_image_elements{};
    bool unsupported_resources{};
};
using Descs = std::vector<struct Desc>;
struct Desc { u32 count; };
namespace Shader {
struct Info {
    Descs constant_buffer_descriptors, storage_buffers_descriptors, texture_buffer_descriptors,
          image_buffer_descriptors, texture_descriptors, image_descriptors;
};
}
#include "native_program_bindings.inc"

int main() {
    unsigned total=0;
    for (unsigned r=0;r<512;++r) {
        std::array<Shader::Info,6> stages;
        std::array<std::array<unsigned,6>,6> lengths{};
        size_t expected_total = 0, image_elements = 0;
        bool unsupported = false;
        for (unsigned stage=0;stage<stages.size();++stage) {
            auto& t=stages[stage];
            std::array<Descs*,6> lists{&t.constant_buffer_descriptors,&t.storage_buffers_descriptors,
                &t.texture_buffer_descriptors,&t.image_buffer_descriptors,&t.texture_descriptors,&t.image_descriptors};
            for (unsigned type=0;type<lists.size();++type) {
                const unsigned len=(r>>(type%5))%7 + (r && (stage+type)%3==0);
                lengths[stage][type]=len;
                expected_total+=len;
                if (len && (type==2 || type==3 || type==5)) unsupported=true;
                for(unsigned index=0;index<len;++index) {
                    const unsigned count=1+(r+stage+type+index)%8;
                    lists[type]->push_back({count});
                    if(type==4) image_elements+=count;
                }
            }
        }
        ProgramEntry entry;
        std::vector<VkDescriptorSetLayoutBinding> bindings;
        size_t actual_total=0;
        for(const auto& t:stages) actual_total+=ProgramBindingCount(t);
        assert(actual_total==expected_total);
        entry.descriptors.reserve(actual_total);
        bindings.reserve(actual_total);
        auto* entry_data=entry.descriptors.data();
        auto* bindings_data=bindings.data();
        u32 binding=0;
        unsigned expected=0;
        for (unsigned stage=0;stage<stages.size();++stage) {
            Shader::Info owned=stages[stage];
            AppendProgramBindings(entry,bindings,owned,1u<<stage,stage,binding);
            for(unsigned type=0;type<6;++type)
                for(unsigned index=0;index<lengths[stage][type];++index) {
                    const unsigned count=1+(r+stage+type+index)%8;
                    const auto& d=entry.descriptors[expected];
                    const auto& b=bindings[expected];
                    assert(d.binding==expected && b.binding==expected);
                    assert(d.type==static_cast<VkDescriptorType>(type) && b.type==d.type);
                    assert(d.stage==static_cast<int>(stage) && d.index==index);
                    assert(b.flags==(1u<<stage) && b.immutable==nullptr);
                    assert(d.count==count && b.count==count);
                    ++expected;
                }
        }
        assert(entry.descriptors.data()==entry_data && bindings.data()==bindings_data);
        assert(entry.unsupported_resources==unsupported && entry.draw_image_elements==image_elements);
        assert(binding==expected_total && expected==expected_total);
        total+=expected;
    }
    std::cout << total << " identical binding records\n";
}
