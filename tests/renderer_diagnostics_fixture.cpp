// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>
#include <vector>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
namespace KartRe { bool Enabled() { return std::getenv("KARTRECOMP_NVN_RE") != nullptr; } }
namespace fmt {
static unsigned formats, traces;
std::string format(const char*, const char* reason, int type) {
    ++formats;
    return std::string(reason) + " type=" + std::to_string(type);
}
std::string format(const char*, u32 width, u32 height, int kind) {
    ++formats;
    return std::to_string(width) + "x" + std::to_string(height) + ":" + std::to_string(kind) + " ";
}
std::string format(const char*, u32 width, u32 height) {
    ++formats;
    return "| d" + std::to_string(width) + "x" + std::to_string(height);
}
template<class... T> void print(FILE*, const char*, T&&...) { ++traces; }
}
struct TextureDesc { bool valid{}; u32 width{}, height{}, format{}, levels{}, target{}; };
namespace Core::NvnHost {
static unsigned reads;
TextureDesc LookupTextureId(u32) { ++reads; return {}; }
}
namespace Shader {
struct TextureDescriptor { u32 cbuf_index{}; bool is_depth{}; u32 type{}; };
}
struct Image {
    u32 width{}, height{}, guest_width{}, guest_height{};
    struct { u32 format{}; } info;
};
struct DrawState {
    std::array<std::array<u64,32>,6> textures{};
    std::vector<Image*> colors;
    Image* depth{};
};
struct Backend {
    u64 frames = 0;
    std::map<std::string,u64> frame_draws, dummy_reasons;
/* EXACT_DIAGNOSTICS */
};

#ifndef BENCHMARK
int main() {
    const bool enabled = KartRe::Enabled();
    const bool trace = std::getenv("KARTRECOMP_FACE_TRACE") && std::getenv("KARTRECOMP_FACE_TRACE")[0] == '1';
    Backend b;
    Image color{128, 256, 128, 256, {37}}, depth{640, 360, 640, 360, {0}};
    DrawState st;
    st.colors = {&color, nullptr}; st.depth = &depth;
    st.textures[1][0] = 21;
    assert(!Backend::FrameDrawSummaryEnabled(298));
    assert(!Backend::FrameDrawSummaryEnabled(300));
    assert(Backend::FrameDrawSummaryEnabled(299) == enabled);
    assert(Backend::FrameDrawSummaryEnabled(599) == enabled);
    if (Backend::FrameDrawSummaryEnabled(299)) {
        b.RecordFrameDrawSummary(st, true);
        b.RecordFrameDrawSummary(st, false);
        assert(b.frame_draws.at("128x256:37 null | d640x360") == 1);
        assert(b.frame_draws.at("128x256:37 null | d640x360 SKIPPED") == 1);
    }
    for (int i = 0; i < 111; ++i) b.TraceDummyTexture(st, 1, {2, false, 2}, 0);
    b.TraceDummyTexture(st, 1, {2, false, 2}, 1);
    b.TraceDummyTexture(st, 1, {2, true, 2}, 0);
    b.TraceDummyTexture(st, 1, {2, true, 2}, 32);
    b.TraceDummyTexture(st, 1, {1, false, 2}, 0);
    if (enabled) {
        assert(b.dummy_reasons.size() == 5);
        assert(b.dummy_reasons.at("upload/view failed type=2") == 111);
        assert(b.dummy_reasons.at("no handle bound type=2") == 1);
        assert(b.dummy_reasons.at("depth compare texture type=2") == 1);
        assert(b.dummy_reasons.at("slot>=32 type=2") == 1);
        assert(b.dummy_reasons.at("not cbuf2 (bindless) type=2") == 1);
        assert(fmt::formats == 119);
    } else {
        assert(b.frame_draws.empty() && b.dummy_reasons.empty() && fmt::formats == 0);
    }
    assert(fmt::traces == (trace ? 100u : 0u));
    assert(Core::NvnHost::reads == fmt::traces);
    std::puts("Render log off/on and independent face trace PASS");
}
#endif
