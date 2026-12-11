// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <utility>
#include <vector>

using u32 = std::uint32_t;
/* EXACT_FINISH_STAGE */

int main() {
    unsigned cases = 0;
    for (bool keep : {false, true})
        for (unsigned normal : {0u, 1u, 33u, 8192u})
            for (unsigned capture : {0u, 1u, 99u, 2048u}) {
                std::vector<u32> spirv(normal), xfb(capture), retained;
                for (u32 j = 0; j < normal; ++j) spirv[j] = (j * 2654435761u) ^ 0x07230203;
                for (u32 j = 0; j < capture; ++j) xfb[j] = (j * 2654435761u) ^ 901;
                // Include preallocated-but-empty vectors and capacity slack.
                spirv.reserve(normal + 17);
                xfb.reserve(capture + 8);
                const auto expected = spirv;
                const auto* data = spirv.data();
                FinishStageBytecode(retained, spirv, xfb, keep);
                assert(spirv.empty() && spirv.capacity() == 0);
                assert(xfb.empty() && xfb.capacity() == 0);
                if (keep) {
                    assert(retained == expected);
                    if (normal) assert(retained.data() == data);
                } else {
                    assert(retained.empty() && retained.capacity() == 0);
                }
                ++cases;
            }
    std::printf("%u stage bytecode ownership and retention cases PASS\n", cases);
}
