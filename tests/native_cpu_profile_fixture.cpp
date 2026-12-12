// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string_view>
#include <thread>
#if defined(__x86_64__) || (defined(_MSC_VER) && defined(_M_X64))
#include <immintrin.h>
#endif

using u64 = std::uint64_t;
#include "native_cpu_profile.inc"

int main(int argc, char** argv) {
    assert(argc == 2);
    if (std::string_view(argv[1]) == "wall") {
        const auto start = std::chrono::steady_clock::now();
        constexpr unsigned submissions = 500'000;
        unsigned work = 0;
        u64 elapsed_ns = 0;
        for (unsigned i = 0; i < submissions; ++i) {
            const Profile::WallTimer submit;
            work = work * 17 + i;
            const Profile::WallTimer copies;
            work ^= i >> 2;
            elapsed_ns += copies.ElapsedNs();
            elapsed_ns += submit.ElapsedNs();
        }
        assert((elapsed_ns > 0) == Profile::enabled);
        const auto elapsed = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start);
        std::cout << elapsed.count() / submissions << " ns/mock-submit; checksum=" << work << '\n';
        return 0;
    }
    const bool expected = std::string_view(argv[1]) == "on";
    assert(Profile::enabled == expected);
    Profile p;
    // Warm up calibration before measurement. It should have no effect on the disabled path.
    {
        Profile::Scope w{p, Profile::Wait};
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    assert((p.ns[Profile::Wait] > 0) == expected);
    const Profile::WallTimer outer;
    {
        const Profile::WallTimer copy;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
        assert((copy.ElapsedNs() > 0) == expected);
    }
    assert((outer.ElapsedNs() > 0) == expected);
    p = {};
    const auto start = std::chrono::steady_clock::now();
    constexpr unsigned draws = 200'000;
    unsigned checksum = 0;
    for (unsigned i = 0; i < draws; ++i) {
        Profile::Scope draw{p, Profile::DrawTotal};
        for (auto slot : {Profile::Upload, Profile::Pipelines, Profile::IndexScan,
                          Profile::Descriptors, Profile::TexCheck}) {
            Profile::Scope phase{p, slot};
            checksum = checksum * 17 + i;
        }
    }
    const auto elapsed = std::chrono::duration<double, std::nano>(std::chrono::steady_clock::now() - start);
    for (auto slot : {Profile::Upload, Profile::Pipelines, Profile::IndexScan,
                      Profile::Descriptors, Profile::TexCheck, Profile::DrawTotal})
        assert((p.ns[slot] > 0) == expected);
    assert(p.ns[Profile::Wait] == 0);
    assert(p.ns[Profile::Submit] == 0);
    std::cout << argv[1] << ": " << elapsed.count() / draws << " ns/mock-draw; checksum=" << checksum << '\n';
}
