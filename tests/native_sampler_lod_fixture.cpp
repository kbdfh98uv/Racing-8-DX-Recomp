// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <cassert>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string_view>
#include <shared_mutex>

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

template <bool optimized, class Lookup>
std::pair<u64, bool> SamplerPolicy(const Sampler& sampler, bool consider, bool depth, bool pinned,
                                  bool no_mips, bool ultra_mode, bool res_steps, Lookup lookup) {
    bool material;
    int steps;
    if constexpr (optimized) {
        const bool bias = consider && sampler.SamplerSceneLodMayMatter(depth, pinned, no_mips);
        material = (bias || (consider && ultra_mode)) && lookup();
        steps = material && bias ? sampler.SceneLodQuarterSteps() : 0;
    } else {
        material = consider && lookup();
        steps = material && !depth && !pinned && !no_mips
                    ? static_cast<int>(sampler.Baseline(res_steps) * 4.0f) : 0;
    }
    const bool ultra = ultra_mode && material;
    return {Sampler::SceneLodKey(steps) ^ (ultra ? 0x5851F42D4C957F2DULL : 0),
            ultra && !no_mips && !depth && !pinned};
}

template <bool optimized>
void BenchPolicy(bool res_steps, unsigned mode) {
    std::shared_mutex lock;
    Sampler state;
    state.out_height = mode == 1 ? 2160 : 1080;
    state.post_phase = mode == 2;
    state.split_mode = state.upscaler.enabled = (mode == 3);
    state.scene_ratio = (mode == 3) ? .6f : 1.0f;
    u64 sum = 0;
    size_t reads = 0;
    const auto start = std::chrono::steady_clock::now();
    constexpr unsigned n = 1'000'000;
    for (unsigned i = 0; i < n; ++i) {
        const bool ultra = mode == 4;
        const auto r = SamplerPolicy<optimized>(state, true, false, false, i % 5 == 1, ultra, res_steps, [&] {
            std::shared_lock l(lock);
            ++reads;
            return (i & 7) != 0;
        });
        sum += r.first + r.second;
    }
    const double ns = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start).count();
    std::cout << ns / n << ' ' << sum << ' ' << reads << '\n';
}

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
    if (argc == 4) {
        const unsigned mode = static_cast<unsigned>(std::atoi(argv[3]));
        if (std::string_view(argv[1]) == "new") BenchPolicy<true>(res_steps, mode);
        else BenchPolicy<false>(res_steps, mode);
        return 0;
    }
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
    unsigned policies=0;
    for (int height : {720, 1080, 1440, 2160}) {
        for (unsigned f = 0; f < 1024; ++f) {
            Sampler s;
            s.out_height=height;
            s.split_mode=f&1; s.upscaler.enabled=f&2; s.post_phase=f&4; s.jitter_frame=f&8;
            s.scene_ratio=(f&16) ? .625f : 1.0f;
            const bool consider=f&32, depth=f&64, pinned=f&128, no_mips=f&256, ultra=f&512;
            for (bool material : {false,true}) {
                const auto baseline=SamplerPolicy<false>(s,consider,depth,pinned,no_mips,ultra,res_steps,
                                                          [&] { return material; });
                unsigned lookups=0;
                const auto changed=SamplerPolicy<true>(s,consider,depth,pinned,no_mips,ultra,res_steps,
                                                       [&] { ++lookups; return material; });
                assert(baseline==changed);
                if (!consider || (!ultra && (depth || pinned || no_mips || s.post_phase))) assert(!lookups);
                ++policies;
            }
        }
    }
    std::cout << policies << " exact material lookup policies\n";
    std::cout << count << " exact sampler bias/key comparisons\n";
}
