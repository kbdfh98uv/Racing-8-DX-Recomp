// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <vector>

using u8 = std::uint8_t;
using u64 = std::uint64_t;
struct TexturePack {
    bool enabled = false, dump = false;
    static inline unsigned queries = 0;
    static TexturePack& Instance() {
        static TexturePack pack;
        ++queries;
        return pack;
    }
    bool Enabled() const { return enabled; }
    bool DumpEnabled() const { return dump; }
};
static size_t read_bytes;
static u64 HashBytes(const u8* bytes, size_t size) {
    read_bytes += size;
    u64 sum = 1;
    for (size_t i = 0; i < size; ++i) sum = sum * 31 + bytes[i];
    return sum;
}
struct Backend {
/* EXACT_TEXTURE_HASH */
};
int main() {
    constexpr size_t limit = 4u << 20, large = 10u << 20;
    std::vector<u8> bytes(large, 0xAB);
    const u64 expected = HashBytes(bytes.data(), large);
    auto& pack = TexturePack::Instance();
    for (bool replacement : {false,true})
        for (bool dump : {false,true})
            for (bool tiled : {false,true})
                for (size_t size : {size_t{0},size_t{4096},limit-1,limit,limit+1,large}) {
                    pack.enabled = replacement; pack.dump = dump;
                    const bool recheck = size <= limit;
                    const bool hash = recheck || (tiled && (replacement || dump));
                    const u64 original = hash ? HashBytes(bytes.data(), size) : 0;
                    read_bytes = 0; TexturePack::queries = 0;
                    assert(Backend::RechecksSampledTexture(size) == recheck);
                    assert(Backend::TextureContentHash(bytes.data(), size, tiled) == original);
                    assert(read_bytes == (hash ? size : 0));
                    assert(TexturePack::queries == static_cast<unsigned>(!recheck && tiled));
                }
    assert(Backend::TextureContentHash(bytes.data(), large, true) == expected);
    pack.enabled = pack.dump = false;
    read_bytes = 0;
    for (unsigned i = 0; i < 32; ++i)
        assert(Backend::TextureContentHash(bytes.data(), large, true) == 0);
    assert(read_bytes == 0);
    std::puts("Large texture hash: 48 cap/texture/pack combinations PASS; 320 MiB of unused hash input skipped");
}
