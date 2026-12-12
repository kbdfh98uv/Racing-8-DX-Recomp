// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <span>
#include <string_view>
#include <utility>
#include <vector>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
#include "native_stage_ranges.inc"

static u32 CodeSize(u64 data) {
    return data % 13 ? static_cast<u32>(data & 0x1ffff) : 0;
}
static auto OldRanges(std::span<const u64> datas) {
    std::vector<StageCodeRange> old;
    for (u64 data : datas) {
        const u32 size = CodeSize(data);
        old.emplace_back(data, size ? data + 0x30 + size : 0);
    }
    std::sort(old.begin(), old.end());
    return old;
}

template <bool optimized>
void bench(unsigned n) {
    std::array<u64, 24> d{};
    u64 checksum = 0;
    const auto begin = std::chrono::steady_clock::now();
    constexpr unsigned loops = 400'000;
    for (unsigned i=0;i<loops;++i) {
        for (unsigned j=0;j<n;++j) d[j] = ((i * 97 + j * 191) & 4095) * u64{64};
        auto input = std::span(d).first(n);
        const auto sum = [&](const auto& ranges) {
            for (const auto& [data, end] : ranges) checksum = checksum * 37 + data + end;
        };
        if constexpr (optimized) {
            std::array<StageCodeRange, 6> store;
            std::vector<StageCodeRange> overflow;
            sum(PrepareStageCodeRanges(input, CodeSize, store, overflow));
        } else {
            sum(OldRanges(input));
        }
    }
    std::cout << std::chrono::duration<double,std::nano>(std::chrono::steady_clock::now()-begin).count()/loops
              << ' ' << checksum << '\n';
}
int main(int argc,char** argv) {
    if (argc==3) {
        const auto n = static_cast<unsigned>(std::atoi(argv[2]));
        assert(n<=24);
        if (std::string_view(argv[1])=="new") bench<true>(n); else bench<false>(n);
        return 0;
    }
    unsigned count = 0;
    for (unsigned size=0;size<=24;++size) {
        for (unsigned pattern=0;pattern<513;++pattern) {
            std::array<u64,24> input{};
            for (unsigned j=0;j<size;++j) input[j]=(j*7919u + pattern*13) % (pattern+1);
            const auto data = std::span(input).first(size);
            const auto old = OldRanges(data);
            std::array<StageCodeRange,6> store;
            std::vector<StageCodeRange> overflow;
            const auto next = PrepareStageCodeRanges(data, CodeSize, store, overflow);
            assert(std::equal(old.begin(),old.end(),next.begin(),next.end()));
            if (size<=6) assert(!overflow.capacity() && next.data()==store.data());
            else assert(next.data()==overflow.data());
            ++count;
        }
    }
    std::cout << count << " identical stage-range arrays\n";
}
