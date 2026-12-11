// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <bit>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <random>
#include <utility>
#include <vector>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
/* EXACT_TEXTURE_SLOT */
using TextureTable = std::array<std::array<u64, 32>, 6>;
struct ProgramEntry {
    /* EXACT_TEXTURE_QUERY_MEMBER */
};
namespace Shader {
enum class TextureType { Color2D, Other };
}
namespace Core::NvnHost {
using CbufQuery = std::function<u32(int, u32, u32)>;
std::vector<u32> visited;
u32 mismatch = ~u32{0};
Shader::TextureType TextureTypeForHandle(u32 raw) {
    visited.push_back(raw);
    return raw == mismatch ? Shader::TextureType::Other : Shader::TextureType::Color2D;
}
}
static bool CheckQueries(const ProgramEntry& e, const TextureTable& textures) {
    /* EXACT_QUERY_CHECK */
}

int main() {
    static_assert(sizeof(ProgramEntry) == 6 * sizeof(u32));
    TextureTable textures;
    for (u32 stage = 0; stage < textures.size(); ++stage)
        for (u32 slot = 0; slot < textures[stage].size(); ++slot)
            textures[stage][slot] = (u64{0x82FF0000 + 31 * slot + stage} << 32) | (1 + stage * 32 + slot);

    size_t count = 0;
    std::mt19937 rng(8411);
    for (unsigned program = 0; program < 640; ++program) {
        ProgramEntry entry;
        /* EXACT_QUERY_CAPTURE */
        std::vector<std::pair<int, u32>> expected;
        const auto ask = [&](int stage, u32 index, u32 offset) {
            u32 value = 0;
            if (index == 2 && stage >= 0 && stage < 6 && offset >= 0x20 && offset < 0x120) {
                const auto slot = (offset - 0x20) / 8;
                expected.emplace_back(stage, slot);
                const auto handle = textures[stage][slot];
                value = static_cast<u32>(offset % 8 == 0 ? handle : handle >> 32);
            }
            assert(cbuf(stage, index, offset) == value);
            ++count;
        };
        if (program % 3 == 0) {
            for (int stage = -1; stage <= 6; ++stage)
                for (u32 offset = 0x1f; offset <= 0x120; ++offset)
                    ask(stage, 2, offset);
        } else if (program % 3 == 1) {
            for (unsigned i = 0; i <= program; ++i)
                ask(int(rng() % 9) - 1, rng() % 4, rng() % 512);
        }
        ask(0, 2, ~u32{0});
        std::sort(expected.begin(), expected.end());
        expected.erase(std::unique(expected.begin(), expected.end()), expected.end());
        std::vector<u32> wanted;
        for (auto [stage, slot] : expected) wanted.push_back(static_cast<u32>(textures[stage][slot]));
        Core::NvnHost::visited.clear();
        Core::NvnHost::mismatch = ~u32{0};
        assert(CheckQueries(entry, textures));
        assert(Core::NvnHost::visited == wanted);
        if (!wanted.empty()) {
            const auto fail_at = rng() % wanted.size();
            Core::NvnHost::visited.clear();
            Core::NvnHost::mismatch = wanted[fail_at];
            assert(!CheckQueries(entry, textures));
            wanted.resize(fail_at + 1);
            assert(Core::NvnHost::visited == wanted);
        }
    }
    std::printf("%zu exact shader query results, 640 check sequences PASS\n", count);
}
