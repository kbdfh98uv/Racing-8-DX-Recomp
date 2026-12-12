// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string_view>

using u64 = std::uint64_t;
struct Sampler {
    struct Scaler {
        bool enabled{};
        bool Enabled() const { return enabled; }
    } upscaler;
    bool post_phase{}, split_mode{}, jitter_frame{};
    int out_height{};
    float scene_ratio{};
#include "native_sampler_lod.inc"

    float Baseline(bool res_steps) const {
        if (post_phase) return 0.0f;
        float bias = 0.0f;
        if (res_steps && out_height > 1080) bias -= out_height > 1440 ? 2.0f : 1.0f;
        if (split_mode && upscaler.Enabled() && scene_ratio < 0.999f)
            bias += std::log2(std::max(scene_ratio, 0.1f)) - (jitter_frame ? 0.5f : 0.0f);
        return std::round(std::max(bias, -3.0f) * 4.0f) / 4.0f;
    }
    static u64 BaselineKey(float bias) {
        return static_cast<u64>(std::lround(bias * 4.0f) + 64) * 0xD6E8FEB86659FD93ULL;
    }
};

template <bool optimized, bool scaled>
void Bench(bool res_steps) {
    Sampler s;
    s.split_mode = s.upscaler.enabled = scaled;
    u64 check = 0;
    const auto start = std::chrono::steady_clock::now();
    constexpr unsigned total = 2'000'000;
    for (unsigned i = 0; i < total; ++i) {
        s.out_height = 720 + (i % 7) * 240;
        s.scene_ratio = scaled ? 0.45f + (i % 64) * 0.006f : 1.0f;
        s.post_phase = i % 11 == 0;
        s.jitter_frame = (i & 1) != 0;
        const bool material = i % 4 != 0;
        if constexpr (optimized)
            check += s.SceneLodKey(material ? s.SceneLodQuarterSteps() : 0);
        else
            check += s.BaselineKey(material ? s.Baseline(res_steps) : 0.0f);
    }
    const auto elapsed = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start);
    std::cout << elapsed.count() / total << ' ' << check << '\n';
}

int main(int argc, char** argv) {
    const char* setting = std::getenv("KARTRECOMP_LOD_RES");
    const bool res_steps = !setting || *setting != '0';
    if (argc == 3) {
        const bool optimized = std::string_view(argv[1]) == "new";
        if (std::string_view(argv[2]) == "scaled") {
            if (optimized) Bench<true, true>(res_steps); else Bench<false, true>(res_steps);
        } else {
            if (optimized) Bench<true, false>(res_steps); else Bench<false, false>(res_steps);
        }
        return 0;
    }
    unsigned count = 0;
    assert(Sampler::SceneLodKey(0) == Sampler::BaselineKey(0.0f));
    for (int height : {0, 720, 1080, 1081, 1440, 1441, 2160}) {
        for (unsigned flags = 0; flags < 16; ++flags) {
            Sampler s;
            s.post_phase = flags & 1;
            s.split_mode = flags & 2;
            s.upscaler.enabled = flags & 4;
            s.jitter_frame = flags & 8;
            s.out_height = height;
            for (int i = 0; i <= 4'000; ++i) {
                s.scene_ratio = static_cast<float>(i) / 4000.0f;
                const float base = s.Baseline(res_steps);
                const int steps = s.SceneLodQuarterSteps();
                assert(steps * 0.25f == base);
                assert(s.SceneLodKey(steps) == s.BaselineKey(base));
                ++count;
            }
        }
    }
    std::cout << count << " exact sampler bias/key comparisons\n";
}
