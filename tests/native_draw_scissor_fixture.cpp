// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <limits>
#include <string_view>

using s32 = std::int32_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;
struct VkRect2D {
    struct Offset { s32 x, y; } offset;
    struct Extent { u32 width, height; } extent;
};
struct Renderer {
#include "native_draw_scissor.inc"
    static VkRect2D Baseline(const s32* rect, float sy, float sx, float x) {
        const auto vertical = [&](s32 v) { return static_cast<s32>(ScaleDim(std::max(0, v), sy)); };
        const auto horizontal = [&](s32 v, float add) {
            return static_cast<s32>(std::lround(static_cast<double>(std::max(0, v)) * sx + add));
        };
        return {{std::max(0, horizontal(rect[0], x)), std::max(0, vertical(rect[1]))},
                {static_cast<u32>(std::max(1, horizontal(rect[2], 0.0f))),
                 static_cast<u32>(std::max(1, vertical(rect[3])))}};
    }
};

template <bool optimized, bool scaled>
void Bench() {
    u64 check = 0;
    const auto begin = std::chrono::steady_clock::now();
    constexpr u32 n = 2'000'000;
    for (u32 i = 0; i < n; ++i) {
        const s32 rect[]{static_cast<s32>(i % 1920), static_cast<s32>(i % 1080),
                         static_cast<s32>(i % 640 + 1), static_cast<s32>(i % 480 + 1)};
        const float sy = scaled ? 0.5f + (i % 60) * 0.01f : 1.0f;
        const float sx = scaled ? sy * 1.25f : 1.0f;
        const float x = scaled ? 72.5f : 0.0f;
        const auto r = optimized ? Renderer::DrawScissor(rect, sy, sx, x) : Renderer::Baseline(rect, sy, sx, x);
        check += r.offset.x + r.offset.y + r.extent.width + r.extent.height;
    }
    const auto elapsed = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - begin);
    std::cout << elapsed.count() / n << ' ' << check << '\n';
}

int main(int argc, char** argv) {
    if (argc == 3) {
        const bool optimized = std::string_view(argv[1]) == "new";
        if (std::string_view(argv[2]) == "scaled") {
            if (optimized) Bench<true, true>(); else Bench<false, true>();
        } else {
            if (optimized) Bench<true, false>(); else Bench<false, false>();
        }
        return 0;
    }
    constexpr std::array values{-1920, -1, 0, 1, 2, 719, 720, 1920};
    unsigned count = 0;
    const auto check = [&](const s32* rect, float sy, float sx, float x) {
        const auto a = Renderer::Baseline(rect, sy, sx, x);
        const auto b = Renderer::DrawScissor(rect, sy, sx, x);
        assert(a.offset.x == b.offset.x && a.offset.y == b.offset.y);
        assert(a.extent.width == b.extent.width && a.extent.height == b.extent.height);
        ++count;
    };
    for (s32 left : values)
        for (s32 top : values)
            for (s32 width : values)
                for (s32 height : values) {
                    const s32 rect[]{left, top, width, height};
                    for (float sy : {0.0f, .5f, .9999f, 1.0f, 1.5f})
                        for (float sx : {.75f, 1.0f, 1.25f})
                            for (float x : {-20.5f, -0.0f, 0.0f, 21.5f})
                                check(rect, sy, sx, x);
                }
    const s32 endpoints[]{std::numeric_limits<s32>::max(), std::numeric_limits<s32>::min(),
                          std::numeric_limits<s32>::min(), std::numeric_limits<s32>::max()};
    check(endpoints, 1, 1, 0);
    std::cout << count << " exact scissor comparisons\n";
}
