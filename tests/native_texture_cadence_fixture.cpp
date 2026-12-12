// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <string_view>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
struct SampledTexture {
    bool ok;
    u32 guest_size;
    u32 unchanged;
    u64 checked_frame;
};
struct Renderer {
    static bool RechecksSampledTexture(size_t size) { return size <= (4u << 20); }
#include "native_texture_cadence.inc"
    static bool Baseline(const SampledTexture& tex, u64 key, u64 frame) {
        static const bool backoff = [] {
            const char* v = std::getenv("KARTRECOMP_TEXCHECK_BACKOFF");
            return !(v && v[0] == '0');
        }();
        const u32 base = tex.guest_size <= (16u << 10) ? 1u : 8u;
        const u32 interval = base << (backoff ? std::min<u32>(tex.unchanged / 4, 2) : 0);
        const bool due = ((frame + (key >> 7)) & (interval - 1)) == 0;
        return tex.ok && RechecksSampledTexture(tex.guest_size) && tex.checked_frame != frame && due;
    }
};
template <bool optimized>
void Bench(unsigned pattern) {
    std::array<SampledTexture, 256> textures;
    for (unsigned i = 0; i < textures.size(); ++i) {
        const u32 size = pattern == 2 || i % 4 ? 256'000 : 8u << 20;
        textures[i] = {pattern == 2 || i % 8 != 0, size, i % 16, (i % 4 == 0 && pattern != 2) ? 96u : 95u};
    }
    const bool warm = optimized ? Renderer::TextureCheckDue(textures[0], 0, 96)
                                : Renderer::Baseline(textures[0], 0, 96);
    unsigned sum = warm;
    const auto start = std::chrono::steady_clock::now();
    constexpr unsigned count = 5'000'000;
    for (unsigned i = 0; i < count; ++i) {
        const SampledTexture& tex = textures[(pattern == 1 ? i / 24 : i * 37) % textures.size()];
        sum += optimized ? Renderer::TextureCheckDue(tex, i * 129u, 96)
                         : Renderer::Baseline(tex, i * 129u, 96);
    }
    std::cout << std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now()-start).count()/count
              << ' ' << sum << '\n';
}
int main(int argc, char** argv) {
    if (argc == 3) {
        const unsigned pattern = static_cast<unsigned>(std::atoi(argv[2]));
        if (std::string_view(argv[1]) == "new") Bench<true>(pattern); else Bench<false>(pattern);
        return 0;
    }
    unsigned checks = 0;
    for (u64 frame : {0ULL, 1ULL, 16ULL, 1001ULL, ~0ULL})
        for (u64 key = 0; key < (34u << 7); key += 63)
            for (u32 bytes : {0u, 1u, 16384u, 16385u, 4194304u, 4194305u, 0xffffffffu})
                for (u32 unchanged : {0u, 3u, 4u, 7u, 8u, 9u, 0xffffffffu})
                    for (bool ok : {false, true})
                        for (u64 checked : {frame, frame - 1}) {
                            const SampledTexture tex{ok, bytes, unchanged, checked};
                            assert(Renderer::TextureCheckDue(tex, key, frame) == Renderer::Baseline(tex, key, frame));
                            ++checks;
                        }
    std::cout << checks << " identical texture cadence decisions\n";
}
