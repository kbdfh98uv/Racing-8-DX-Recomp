// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/suyu_cmd/native_gpu/low_spec_readonly_upload.h"
#include <cassert>
#include <cstdio>

namespace LowSpec = KartRecomp::LowSpec;
using u64 = std::uint64_t;
using Byte = std::uint8_t;
enum class Op { UpdateUniformBuffer };
struct Payload { std::vector<Byte> bytes; };
struct Command {
    Op op = Op::UpdateUniformBuffer;
    u64 address, size, raw;
    Payload payload;
    const Payload& Ex() const { return payload; }
};
struct FrameCommand { u64 snap = 0, snap_size = 0; };
struct Snapshot {
    std::vector<Byte> data;
    size_t grow(size_t len) {
        const auto at = data.size();
        data.resize(at + len);
        return at;
    }
};
struct Job { u64 address; size_t at; u64 bytes; };

int main() {
    size_t cases = 0;
    for (u64 size : {0u, 1u, 16u, 17u, 256u, 65536u, 65537u}) {
        const u64 seed_len = size == 0 || size > 65536 ? 65536 : size;
        for (u64 offset : {0u, 1u, 31u, 65536u}) {
            for (u64 len : {u64{0}, seed_len - 1, seed_len, seed_len + 1}) {
                // Interleave an ordinary partial write after every candidate.
                // The following job must get the correct aligned offset.
                const Command first{Op::UpdateUniformBuffer, 1, size, offset,
                                    {std::vector<Byte>(len, 0xAB)}};
                const Command next{Op::UpdateUniformBuffer, 2, 33, 28, {{1, 2, 3}}};
                const Command* commands[]{&first, &next};
                FrameCommand copies[2]{};
                u64 snap_bytes = 0;
                std::vector<Job> snap_jobs;
                struct { Snapshot snapshot; } building;
                unsigned i = 0;
                for (const Command* c : commands) {
                    auto& copy = copies[i++];
                    /* EXACT_UNIFORM_SUBMIT */
                }
                const bool covers = offset == 0 && len >= seed_len;
                assert(snap_jobs.size() == (covers ? 1 : 2));
                assert(snap_bytes == 33 + (covers ? 0 : seed_len));
                assert(copies[0].snap == (covers ? 0 : 1));
                assert(copies[0].snap_size == (covers ? 0 : seed_len));
                assert(copies[1].snap == 1 + (covers ? 0 : ((seed_len + 15) & ~u64{15})));
                assert(copies[1].snap_size == 33);
                for (const auto& job : snap_jobs) {
                    std::fill_n(building.snapshot.data.begin() + job.at,
                                job.bytes, static_cast<Byte>(job.address));
                }
                for (unsigned j = 0; j < 2; ++j) {
                    const auto& c = *commands[j];
                    const auto& fc = copies[j];
                    const auto& bytes = c.Ex().bytes;
                    const auto* seed = fc.snap ? building.snapshot.data.data() + fc.snap - 1 : nullptr;
                    for (size_t existing : {0u, 7u, 128u}) {
                        std::vector<Byte> actual(existing, 0xD1), expected = actual;
                        if (expected.empty()) expected.assign(j ? 33 : seed_len, c.address);
                        if (expected.size() < c.raw + bytes.size())
                            expected.resize(c.raw + bytes.size());
                        std::copy(bytes.begin(), bytes.end(), expected.begin() + c.raw);
                        LowSpec::UpdateUniformShadow(actual, seed, fc.snap_size, c.raw,
                                                      bytes.data(), bytes.size());
                        assert(actual == expected);
                        ++cases;
                    }
                }
            }
        }
    }
    std::printf("%zu uniform submit/execute byte comparisons PASS\n", cases);
}
