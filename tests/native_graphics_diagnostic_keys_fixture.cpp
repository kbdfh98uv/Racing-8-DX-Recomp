// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <set>

using u64 = std::uint64_t;
namespace KartRe {
bool Enabled() {
    static const bool value = std::getenv("FIXTURE_LOG") != nullptr;
    return value;
}
}
#include "native_graphics_diagnostic_keys.inc"

int main(int argc, char**) {
    std::array<std::set<u64>,3> actual, baseline;
    std::array<unsigned,3> outputs{}, old_outputs{};
    constexpr unsigned events = 500'000;
    const bool enabled = KartRe::Enabled();
    unsigned through = 0;
    const auto start = std::chrono::steady_clock::now();
    for (unsigned i=0;i<events;++i) {
        unsigned k=i%actual.size();
        u64 key=(i%10'000)*371u;
        // This mirrors the unchanged caps at the renderer call sites.
        if ((k != 0 || actual[k].size()<40) && FirstGraphicsDiagnostic(actual[k],key) &&
            (k != 1 || actual[k].size()<400)) ++outputs[k];
        ++through; // normal operation keeps counting events regardless of logging
    }
    const double new_ns = std::chrono::duration<double,std::nano>(std::chrono::steady_clock::now()-start).count()/events;
    const auto old_start = std::chrono::steady_clock::now();
    for (unsigned i=0;i<events;++i) {
        unsigned k=i%baseline.size();
        u64 key=(i%10'000)*371u;
        if ((k != 0 || baseline[k].size()<40) && baseline[k].insert(key).second &&
            (k != 1 || baseline[k].size()<400) && enabled) ++old_outputs[k];
    }
    const double old_ns = std::chrono::duration<double,std::nano>(std::chrono::steady_clock::now()-old_start).count()/events;
    assert(outputs==old_outputs && through==events);
    if (enabled) assert(actual==baseline);
    else for(const auto& keys:actual) assert(keys.empty());
    if (argc>1) {
        const auto size=[](const auto& sets) { return sets[0].size()+sets[1].size()+sets[2].size(); };
        std::cout << old_ns << ' ' << new_ns << ' ' << size(baseline) << ' ' << size(actual) << '\n';
    }
}
