// SPDX-License-Identifier: GPL-3.0-or-later
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <string_view>
#include <vector>

using u32 = std::uint32_t;
using VkPipeline = std::uint64_t;
constexpr VkPipeline VK_NULL_HANDLE = 0;
constexpr u32 VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO = 18;
namespace Shader {
enum class Stage { VertexB, Fragment, Geometry, TessellationControl, TessellationEval };
}
u32 VkStage(Shader::Stage stage) { return 1u << static_cast<u32>(stage); }
struct VkPipelineShaderStageCreateInfo {
    u32 sType;
    const void* pNext;
    u32 flags;
    u32 stage;
    std::uint64_t module;
    const char* pName;
    const void* pSpecializationInfo;
};
struct VkGraphicsPipelineCreateInfo {
    u32 stageCount;
    const VkPipelineShaderStageCreateInfo* pStages;
};
struct Stage {
    Shader::Stage stage;
    std::uint64_t module;
    std::uint64_t module_xfb;
};
struct Program { std::vector<Stage> stages; };
constexpr u32 objmv_fs = 0xBA55;

static VkPipeline Prepare(const Program& prog, bool motion) {
    /* EXACT_PIPELINE_STAGE_BUILD */
    VkGraphicsPipelineCreateInfo gpci{};
    /* EXACT_PIPELINE_STAGE_USE */
    assert(gpci.stageCount == prog.stages.size());
    assert((gpci.pStages == nullptr) == prog.stages.empty());
    for (u32 i = 0; i < gpci.stageCount; ++i) {
        const auto& actual = gpci.pStages[i];
        const auto& orig = prog.stages[i];
        assert(actual.sType == VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO);
        assert(!actual.pNext && !actual.flags && !actual.pSpecializationInfo);
        assert(actual.stage == VkStage(orig.stage));
        assert(std::string_view(actual.pName) == "main");
        assert(actual.module == (!motion ? orig.module :
                                orig.stage == Shader::Stage::Fragment ? objmv_fs : orig.module_xfb));
    }
    return 1;
}

int main() {
    size_t cases = 0;
    using enum Shader::Stage;
    for (u32 count = 0; count <= 48; ++count) {
        Program prog;
        for (u32 k = 0; k < count; ++k) {
            constexpr std::array stages{VertexB, Fragment, Geometry};
            prog.stages.push_back({stages[k % stages.size()], 10 + k, k % 4 ? 100 + k : 0});
        }
        for (bool motion : {false, true}) {
            assert(Prepare(prog, motion) == 1);
            ++cases;
            for (u32 k = 0; k < count; ++k) {
                const auto saved = prog.stages[k];
                for (const auto kind : {TessellationControl, TessellationEval}) {
                    prog.stages[k].stage = kind;
                    assert(Prepare(prog, motion) == VK_NULL_HANDLE);
                    ++cases;
                }
                prog.stages[k] = saved;
                prog.stages[k].module = 0;
                assert(Prepare(prog, motion) == VK_NULL_HANDLE);
                prog.stages[k] = saved;
                ++cases;
            }
        }
    }
    std::printf("%zu graphics pipeline stage list/validation comparisons PASS\n", cases);
}
