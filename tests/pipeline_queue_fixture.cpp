// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

using VkPipeline = std::uint64_t;
constexpr VkPipeline VK_NULL_HANDLE = 0;
struct ProgramEntry {};
struct PipelineState { int state; };
using VkPrimitiveTopology = unsigned;
using VkVertexInputAttributeDescription = unsigned;
using VkVertexInputBindingDescription = unsigned;
struct Layout { std::vector<unsigned> attrs, binds; };

template <typename Map>
static bool Prebuild(Map& live, const std::vector<std::string>& input, bool no_parallel,
                     std::vector<std::size_t>& scheduled, unsigned& pipeline_failures) {
    const std::unordered_map<unsigned, ProgramEntry> p{{1, {}}};
    const auto it = p.begin();
    const int st = 3;
    const auto topology = &it->first;
    const Layout layout{{0, 1, 2, 3, 4}, {0, 2, 3}};
    Map pipelines;
    pipelines.swap(live);
    /* EXACT_QUEUE_TYPES */
    for (std::size_t i = 0; i < input.size(); ++i) {
        key = input[i];
        /* EXACT_QUEUE_DISCOVERY */
        scheduled.push_back(i);
    }
    if (jobs.size() < 2 || no_parallel) { pipelines.swap(live); return !jobs.empty(); }
    std::vector<VkPipeline> results(jobs.size());
    for (std::size_t i = 0; i < results.size(); ++i) {
        assert(jobs[i].prog == &it->second && jobs[i].st.state == 3 && jobs[i].topology == 1);
        assert(jobs[i].attrs == layout.attrs && jobs[i].binds == layout.binds);
        // Null is an attempted-but-failed pipeline, not a lookup miss.
        results[i] = i % 7 == 0 ? VK_NULL_HANDLE : i + 100;
    }
    /* EXACT_QUEUE_PUBLICATION */
    pipelines.swap(live);
    return true;
}

static std::string Key(unsigned i, std::size_t width) {
    std::string key(width, static_cast<char>(i * 73));
    for (unsigned j = 0; j < 4; ++j) key[j] = static_cast<char>(i >> (8 * j));
    key[width - 1] = '\0';
    return key;
}
struct Collide { std::size_t operator()(const std::string&) const noexcept { return 0; } };

template <typename Map>
static void Check(unsigned unique, unsigned draws, std::size_t width, bool no_parallel) {
    Map live{{Key(0, width), 999}, {Key(1, width), 998}};
    std::unordered_set<std::string> seen{Key(0, width), Key(1, width)};
    std::vector<std::string> input;
    std::vector<std::size_t> scheduled, expected;
    for (unsigned i = 0; i < draws; ++i) {
        input.push_back(Key((i * 17) % unique, width));
        if (seen.insert(input.back()).second) expected.push_back(i);
    }
    unsigned failures = 0, expected_failures = 0;
    assert(Prebuild(live, input, no_parallel, scheduled, failures) == !expected.empty());
    assert(scheduled == expected);
    if (expected.size() >= 2 && !no_parallel) {
        assert(live.size() == 2 + expected.size());
        for (std::size_t i = 0; i < expected.size(); ++i) {
            const auto handle = i % 7 == 0 ? VK_NULL_HANDLE : i + 100;
            expected_failures += handle == VK_NULL_HANDLE;
            assert(live.at(input[expected[i]]) == handle);
        }
    } else {
        assert(live.size() == 2);
    }
    assert(live.at(Key(0, width)) == 999 && live.at(Key(1, width)) == 998);
    assert(failures == expected_failures);
}

int main() {
    unsigned cases = 0;
    for (bool no_parallel : {false, true})
        for (auto draws : {0u, 1u, 2u, 31u, 512u})
            for (auto unique : {1u, 3u, 16u, 257u})
                for (auto width : {8u, 48u, 384u}) {
                    Check<std::unordered_map<std::string, VkPipeline>>(unique, draws, width, no_parallel);
                    Check<std::unordered_map<std::string, VkPipeline, Collide>>(unique, draws, width, no_parallel);
                    cases += 2;
                }
    std::printf("%u pending pipeline identity and publication cases PASS\n", cases);
}
