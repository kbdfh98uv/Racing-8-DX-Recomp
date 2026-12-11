// SPDX-License-Identifier: GPL-3.0-or-later
// The tiled texture scratch buffer depends on the exact reader writing every byte.
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <bit>
#include <memory>
#include <utility>
#include <cstdint>
#include <cstring>
#include <shared_mutex>
#include <vector>
using u8 = std::uint8_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;

namespace Core {
struct Memory {
    bool ReadBlock(u64 address, u8* out, size_t size) {
        if (address == 0x2000) {
            // Model a partially written failed backing read.
            std::memset(out, 0xee, size / 2);
            return false;
        }
        for (size_t i = 0; i < size; ++i) out[i] = static_cast<u8>(address + i);
        return true;
    }
};
struct System {
    Memory backing;
    Memory& ApplicationMemory() { return backing; }
};
}

struct State {
    struct Range { u64 base, size, storage; };
    std::vector<Range> ranges;
    std::shared_mutex range_lock;
    std::atomic<Core::System*> system_ptr{nullptr};
};

/* PATCHED_GPU_READER */

namespace Core::NvnHost {
State* state = nullptr;
bool ReadGpuMemory(u64 address, void* out, size_t size) {
    return ReadGpu(*state, address, out, size);
}
}

struct TextureCheck {
    size_t tex_check_bytes = 0;
    /* CHECK_SCRATCH_MEMBERS */
    std::vector<u8> Read(u64 address,size_t size) {
        struct Texture { u64 gpu_address; size_t guest_size; };
        const std::pair<int,Texture> texture{0,{address,size}};
        const auto* it = &texture;
        /* CHECK_SCRATCH_READ */
        return {now,now + check_bytes};
    }
};


int main() {
    Core::System system;
    State s;
    s.system_ptr.store(&system);
    s.ranges = {{0x4000, 4, 0x1005}, {0x4004, 4, 0x2000}, {0x4008, 4, 0x300d}};
    std::array<u8, 18> dest;
    dest.fill(0xaa);
    assert(ReadGpu(s, 0x4000, dest.data() + 1, 16));
    const std::array<u8, 18> expected{
        0xaa, 5, 6, 7, 8, 0, 0, 0, 0, 13, 14, 15, 16, 0, 0, 0, 0, 0xaa};
    assert(dest == expected);
    dest.fill(0xaa);
    assert(!ReadGpu(s, 0x4004, dest.data() + 1, 8));
    const std::array<u8, 8> failed_first{0, 0, 0, 0, 13, 14, 15, 16};
    assert(std::equal(failed_first.begin(), failed_first.end(), dest.begin() + 1));
    assert(dest.front() == 0xaa && dest[9] == 0xaa);
    Core::NvnHost::state = &s;
    TextureCheck check;
    assert(check.Read(0x4000,16)==std::vector<u8>(expected.begin()+1,expected.end()-1));
    const auto* initial = check.tex_check_scratch.get();
    assert(check.Read(0x4008,3)==std::vector<u8>({13,14,15}));
    assert(check.Read(0x4004,8)==std::vector<u8>(failed_first.begin(),failed_first.end()));
    assert(check.tex_check_scratch.get()==initial && check.tex_check_capacity==16);
    const auto expanded = check.Read(0x4000,130);
    assert(std::equal(expected.begin()+1,expected.end()-1,expanded.begin()));
    assert(std::all_of(expanded.begin()+16,expanded.end(),[](u8 x){return !x;}));
    assert(check.tex_check_capacity==256 && check.tex_check_bytes==157);

    for (int i = 0; i < 2; ++i) {
        dest.fill(0xaa);
        // Unmapped (non-null system), then mapped (null system).
        if (i == 1) s.system_ptr.store(nullptr);
        assert(!ReadGpu(s, i == 0 ? 0x9000 : 0x4000, dest.data() + 1, 16));
        assert(std::all_of(dest.begin() + 1, dest.end() - 1, [](u8 b) { return b == 0; }));
        assert(dest.front() == 0xaa && dest.back() == 0xaa);
    }
}
