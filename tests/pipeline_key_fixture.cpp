// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/suyu_cmd/native_gpu/low_spec_shader_modules.h"
#include <algorithm>
#include <array>
#include <cstring>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <string>
#include <vector>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
using VkFormat = u32;
using VkPrimitiveTopology = u32;
constexpr VkFormat VK_FORMAT_UNDEFINED = 0;
struct VkVertexInputAttributeDescription { u32 location, binding, format, offset; };
struct VkVertexInputBindingDescription { u32 binding, stride, inputRate; };
struct ProgramEntry {};
struct Image { struct { VkFormat format; } info; };
struct DrawState {
    Image* depth{};
    u64 depth_stencil{0xf3}, color{0xff00};
    u32 channel_mask{0xeadb10c9}, polygon{17}, polygon_offset{4};
    std::array<u64,8> blend{0xabcdef41000000ull,0x12345678000000ull};
    bool depth_clamp{true}, shadow{};
    std::vector<Image*> colors;
    std::vector<VkFormat> color_formats;
};
static bool IsShadowMapPass(const DrawState& st) { return st.shadow; }
/* EXACT_PIPELINE_KEY */
static std::string Reference(const ProgramEntry& prog, const DrawState& st, VkPrimitiveTopology topology,
                             const std::vector<VkVertexInputAttributeDescription>& attrs,
                             const std::vector<VkVertexInputBindingDescription>& binds) {
    std::string key;
    const auto put=[&](const auto& v) { key.append(reinterpret_cast<const char*>(&v),sizeof(v)); };
    put(&prog);
    put(topology);
    for (const auto& a : attrs) put(a);
    for (const auto& b : binds) put(b);
    const auto* normalize = std::getenv("KARTRECOMP_NATIVE_DEPTH_KEY");
    const bool ignore = normalize && *normalize == '1' && !(st.depth_stencil & 1);
    put(st.depth && !ignore ? st.depth_stencil & 0xf3 : u64{0});
    for (size_t i=0;i<st.colors.size() && i<8;++i) {
        put(static_cast<u32>((st.channel_mask>>(4*i))&15));
        const u64 raw=st.blend[i];
        put(raw && ((st.color>>(8+i))&1) ? (raw>>24)|(u64{1}<<63) : u64{0});
    }
    put(static_cast<u32>(st.polygon&7));
    put(static_cast<bool>(st.polygon_offset&4));
    put(st.depth_clamp);
    put(IsShadowMapPass(st));
    for (size_t i=0;i<st.colors.size();++i)
        put(st.colors[i]?st.color_formats[i]:VK_FORMAT_UNDEFINED);
    put(st.depth?st.depth->info.format:VK_FORMAT_UNDEFINED);
    return key;
}
int main() {
    ProgramEntry prog;
    std::string key;
    Image depth{{11}}, color{{12}};
    DrawState state;
    unsigned cases = 0;
    for (u32 num_attrs : {32u,0u,1u,4u,8u,16u})
        for (u32 num_binds : {17u,0u,1u,4u,9u})
            for (u32 num_colors : {8u,0u,1u,2u,3u,4u,7u,9u})
                for (bool depth_bound : {true,false})
                    for (bool shadow : {true,false}) {
                        std::vector<VkVertexInputAttributeDescription> attrs;
                        std::vector<VkVertexInputBindingDescription> binds;
                        for (u32 i=0;i<num_attrs;++i) attrs.push_back({i,i/3,i%3+1,i*4});
                        for (u32 i=0;i<num_binds;++i) binds.push_back({i,i*8,i%2});
                        state.depth=depth_bound?&depth:nullptr;
                        state.shadow=shadow;
                        state.colors.assign(num_colors,&color);
                        state.color_formats.assign(num_colors,color.info.format);
                        if (num_colors>1) state.colors[0]=nullptr;
                        for (u64 raw : {0xf2u,0xf3u}) {
                            state.depth_stencil=raw;
                            for (u32 enabled : {0u, 1u, 0x54u, 0xffu}) {
                                state.color = static_cast<u64>(enabled) << 8;
                                state.channel_mask = 0xeadb10c9u ^ (enabled * 0xa0f0a3u);
                                for (u32 i = 0; i < state.blend.size(); ++i)
                                    state.blend[i] = (i & 1) ? 0 : (u64{0xa502} + i + enabled) << 24;
                                PipelineKeyInto(key,prog,state,3,attrs,binds);
                                assert(key==Reference(prog,state,3,attrs,binds));
                                ++cases;
                            }
                        }
                    }
    std::printf("%u pipeline key byte comparisons PASS\n", cases);
}
