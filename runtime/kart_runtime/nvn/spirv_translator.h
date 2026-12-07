// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: zero-dependency static Maxwell IR -> SPIR-V 1.3 binary translator and structural validator.
//
// Standard library only (tests: tests/test_nvn_shader_spirv.cpp).
#pragma once

#include <array>
#include <cstdint>
#include <cstring>
#include <string>
#include <vector>

#include "maxwell_shader_ir.h"

namespace KartRuntime::Nvn {

namespace SpirvSpec {
constexpr uint32_t MagicNumber = 0x07230203u;
constexpr uint32_t Version13 = 0x00010300u;
constexpr uint32_t GeneratorId = 0x4B525431u; // "KRT1"

// Opcodes
constexpr uint16_t OpExtInstImport = 11;
constexpr uint16_t OpExtInst = 12;
constexpr uint16_t OpMemoryModel = 14;
constexpr uint16_t OpEntryPoint = 15;
constexpr uint16_t OpExecutionMode = 16;
constexpr uint16_t OpCapability = 17;
constexpr uint16_t OpTypeVoid = 19;
constexpr uint16_t OpTypeBool = 20;
constexpr uint16_t OpTypeInt = 21;
constexpr uint16_t OpTypeFloat = 22;
constexpr uint16_t OpTypeVector = 23;
constexpr uint16_t OpTypeImage = 25;
constexpr uint16_t OpTypeSampledImage = 27;
constexpr uint16_t OpTypeArray = 28;
constexpr uint16_t OpTypeStruct = 30;
constexpr uint16_t OpTypePointer = 32;
constexpr uint16_t OpTypeFunction = 33;
constexpr uint16_t OpConstantTrue = 41;
constexpr uint16_t OpConstantFalse = 42;
constexpr uint16_t OpConstant = 43;
constexpr uint16_t OpFunction = 54;
constexpr uint16_t OpFunctionEnd = 56;
constexpr uint16_t OpVariable = 59;
constexpr uint16_t OpLoad = 61;
constexpr uint16_t OpStore = 62;
constexpr uint16_t OpAccessChain = 65;
constexpr uint16_t OpDecorate = 71;
constexpr uint16_t OpMemberDecorate = 72;
constexpr uint16_t OpCompositeConstruct = 80;
constexpr uint16_t OpCompositeExtract = 81;
constexpr uint16_t OpImageSampleImplicitLod = 87;
constexpr uint16_t OpImageSampleExplicitLod = 88;
constexpr uint32_t ImageOperandsLod = 0x2u;
constexpr uint16_t OpConvertFToS = 110;
constexpr uint16_t OpConvertSToF = 111;
constexpr uint16_t OpBitcast = 124;
constexpr uint16_t OpFDiv = 136;
constexpr uint16_t OpShiftRightLogical = 194;
constexpr uint16_t OpShiftLeftLogical = 196;
constexpr uint16_t OpBitwiseOr = 197;
constexpr uint16_t OpBitwiseXor = 198;
constexpr uint16_t OpBitwiseAnd = 199;
constexpr uint16_t OpIAdd = 128;
constexpr uint16_t OpFAdd = 129;
constexpr uint16_t OpISub = 130;
constexpr uint16_t OpIMul = 132;
constexpr uint16_t OpFMul = 133;
constexpr uint16_t OpSelect = 169;
constexpr uint16_t OpIEqual = 170;
constexpr uint16_t OpINotEqual = 171;
constexpr uint16_t OpSGreaterThan = 173;
constexpr uint16_t OpSGreaterThanEqual = 175;
constexpr uint16_t OpSLessThan = 177;
constexpr uint16_t OpSLessThanEqual = 179;
constexpr uint16_t OpFOrdEqual = 180;
constexpr uint16_t OpFOrdNotEqual = 182;
constexpr uint16_t OpFOrdLessThan = 184;
constexpr uint16_t OpFOrdGreaterThan = 186;
constexpr uint16_t OpFOrdLessThanEqual = 188;
constexpr uint16_t OpFOrdGreaterThanEqual = 190;
constexpr uint16_t OpLoopMerge = 246;
constexpr uint16_t OpSelectionMerge = 247;
constexpr uint16_t OpLabel = 248;
constexpr uint16_t OpBranch = 249;
constexpr uint16_t OpBranchConditional = 250;
constexpr uint16_t OpSwitch = 251;
constexpr uint16_t OpKill = 252;
constexpr uint16_t OpReturn = 253;
constexpr uint16_t OpReturnValue = 254;
constexpr uint16_t OpUnreachable = 255;

// Constants
constexpr uint32_t CapabilityShader = 1;
constexpr uint32_t AddressingLogical = 0;
constexpr uint32_t MemoryModelGLSL450 = 1;
constexpr uint32_t ExecVertex = 0;
constexpr uint32_t ExecFragment = 4;
constexpr uint32_t ExecGLCompute = 5;
constexpr uint32_t ModeOriginUpperLeft = 7;
constexpr uint32_t ModeLocalSize = 17;
constexpr uint32_t StorageUniformConstant = 0;
constexpr uint32_t StorageInput = 1;
constexpr uint32_t StorageUniform = 2;
constexpr uint32_t StorageOutput = 3;
constexpr uint32_t StorageFunction = 7;
constexpr uint32_t DecBlock = 2;
constexpr uint32_t DecArrayStride = 6;
constexpr uint32_t DecLocation = 30;
constexpr uint32_t DecBinding = 33;
constexpr uint32_t DecBuiltIn = 11;
constexpr uint32_t BuiltInWorkgroupId = 26;
constexpr uint32_t BuiltInLocalInvocationId = 27;
constexpr uint32_t DecDescriptorSet = 34;
constexpr uint32_t GlslSin = 13;
constexpr uint32_t GlslCos = 14;
constexpr uint32_t GlslExp2 = 27;
constexpr uint32_t GlslLog2 = 28;
constexpr uint32_t GlslSqrt = 31;
constexpr uint32_t GlslInverseSqrt = 32;
constexpr uint32_t GlslFMin = 37;
constexpr uint32_t GlslFMax = 40;
constexpr uint32_t DecOffset = 35;
constexpr uint32_t Dim2D = 1;
constexpr uint32_t GlslFma = 50;
} // namespace SpirvSpec

struct SpirvTranslationResult {
    GpuResult status = GpuResult::Success;
    std::vector<uint32_t> words;
};

/// Structural validator for generated SPIR-V 1.3 modules.
/// Verifies header, word lengths, ID bounds, section ordering, structured merge pairs, and block termination.
inline bool ValidateSpirvModule(const std::vector<uint32_t>& words) {
    if (words.size() < 5) return false;
    if (words[0] != SpirvSpec::MagicNumber) return false;
    if (words[1] != SpirvSpec::Version13) return false;
    const uint32_t bound = words[3];
    if (bound == 0 || words[4] != 0) return false;

    auto is_terminator = [](uint16_t op) {
        return op == SpirvSpec::OpBranch || op == SpirvSpec::OpBranchConditional || op == SpirvSpec::OpSwitch ||
               op == SpirvSpec::OpKill || op == SpirvSpec::OpReturn || op == SpirvSpec::OpReturnValue ||
               op == SpirvSpec::OpUnreachable;
    };

    bool has_capability = false;
    bool has_memory_model = false;
    bool has_entry_point = false;
    bool has_function_end = false;

    bool in_function = false;
    bool expect_first_label = false;
    bool in_block = false;
    bool block_terminated = false;
    bool expect_merge_branch = false;

    size_t i = 5;
    while (i < words.size()) {
        const uint32_t hdr = words[i];
        const uint16_t wc = static_cast<uint16_t>(hdr >> 16);
        const uint16_t op = static_cast<uint16_t>(hdr & 0xFFFFu);
        if (wc == 0 || i + wc > words.size()) return false;

        if (expect_merge_branch) {
            if (op != SpirvSpec::OpBranch && op != SpirvSpec::OpBranchConditional && op != SpirvSpec::OpSwitch) return false;
            expect_merge_branch = false;
        }

        if (!in_function) {
            if (op == SpirvSpec::OpCapability) {
                if (wc < 2) return false;
                has_capability = true;
            } else if (op == SpirvSpec::OpMemoryModel) {
                if (wc != 3) return false;
                has_memory_model = true;
            } else if (op == SpirvSpec::OpEntryPoint) {
                if (wc < 4 || words[i + 2] == 0 || words[i + 2] >= bound) return false;
                has_entry_point = true;
            } else if (op == SpirvSpec::OpFunction) {
                if (wc != 5 || !has_capability || !has_memory_model || !has_entry_point) return false;
                if (words[i + 1] == 0 || words[i + 1] >= bound || words[i + 2] == 0 || words[i + 2] >= bound ||
                    words[i + 4] == 0 || words[i + 4] >= bound) {
                    return false;
                }
                in_function = true;
                expect_first_label = true;
                in_block = false;
                block_terminated = false;
            } else if (op == SpirvSpec::OpFunctionEnd || op == SpirvSpec::OpLabel || is_terminator(op)) {
                return false;
            }
        } else {
            if (op == SpirvSpec::OpFunction) return false; // no nested functions
            if (op == SpirvSpec::OpFunctionEnd) {
                if (wc != 1 || expect_first_label || (in_block && !block_terminated)) return false;
                in_function = false;
                in_block = false;
                block_terminated = false;
                has_function_end = true;
            } else if (op == SpirvSpec::OpLabel) {
                if (wc != 2 || words[i + 1] == 0 || words[i + 1] >= bound) return false;
                if (in_block && !block_terminated) return false;
                expect_first_label = false;
                in_block = true;
                block_terminated = false;
            } else {
                if (expect_first_label || !in_block || block_terminated) return false;
                if (op == SpirvSpec::OpSelectionMerge) {
                    if (wc != 3 || words[i + 1] == 0 || words[i + 1] >= bound) return false;
                    expect_merge_branch = true;
                } else if (op == SpirvSpec::OpLoopMerge) {
                    if (wc < 4 || words[i + 1] == 0 || words[i + 1] >= bound || words[i + 2] == 0 || words[i + 2] >= bound) {
                        return false;
                    }
                    expect_merge_branch = true;
                } else if (is_terminator(op)) {
                    if (op == SpirvSpec::OpBranch && (wc != 2 || words[i + 1] == 0 || words[i + 1] >= bound)) return false;
                    if (op == SpirvSpec::OpBranchConditional &&
                        (wc < 4 || words[i + 1] == 0 || words[i + 1] >= bound || words[i + 2] == 0 ||
                         words[i + 2] >= bound || words[i + 3] == 0 || words[i + 3] >= bound)) {
                        return false;
                    }
                    block_terminated = true;
                } else if (op == SpirvSpec::OpStore) {
                    if (wc < 3 || words[i + 1] == 0 || words[i + 1] >= bound || words[i + 2] == 0 || words[i + 2] >= bound) {
                        return false;
                    }
                } else if (op == SpirvSpec::OpLoad) {
                    if (wc < 4 || words[i + 1] == 0 || words[i + 1] >= bound || words[i + 2] == 0 ||
                        words[i + 2] >= bound || words[i + 3] == 0 || words[i + 3] >= bound) {
                        return false;
                    }
                }
            }
        }

        i += wc;
    }

    return i == words.size() && !in_function && !expect_merge_branch && has_capability && has_memory_model &&
           has_entry_point && has_function_end;
}

/// Static translator from Maxwell ShaderProgramIr to SPIR-V 1.3 binary words.
class SpirvTranslator {
public:
    static constexpr size_t MaxSpirvWords = 262144; // 1 MiB cap
    static constexpr uint32_t UboArrayElements = 256;
    static constexpr uint32_t UboVec4Elements = UboArrayElements / 4; // 64 vec4s = 1024 bytes (std140 ArrayStride 16)

    SpirvTranslationResult Translate(const ShaderProgramIr& ir) {
        if (ir.ops.empty()) return {GpuResult::InvalidArgument, {}};
        if (ir.ops.size() > ShaderProgramIr::MaxInstructions) return {GpuResult::ResourceLimitReached, {}};
        if (ir.stage != ShaderStage::Vertex && ir.stage != ShaderStage::Fragment && ir.stage != ShaderStage::Compute) {
            return {GpuResult::UnsupportedOperation, {}};
        }

        // Upfront validation of stage-specific ops, control flow, and UBO bounds.
        uint32_t effective_cbuf_mask = 0;
        uint32_t effective_tex_mask = 0;
        uint32_t effective_in_mask = 0;
        uint32_t effective_out_mask = 0;
        bool use_tid = false;
        bool use_ctaid = false;

        for (const auto& op : ir.ops) {
            if (op.opcode == IrOpcode::Branch) return {GpuResult::UnsupportedOperation, {}};
            if (op.opcode == IrOpcode::Kill && ir.stage != ShaderStage::Fragment) {
                return {GpuResult::UnsupportedOperation, {}};
            }
            if ((op.opcode == IrOpcode::LoadAttr || op.opcode == IrOpcode::StoreAttr) &&
                ir.stage == ShaderStage::Compute) {
                return {GpuResult::UnsupportedOperation, {}};
            }
            if (op.opcode == IrOpcode::SysRegLoad && ir.stage != ShaderStage::Compute) {
                return {GpuResult::UnsupportedOperation, {}};
            }
            for (const auto* s : {&op.src0, &op.src1, &op.src2}) {
                if (s->kind == OperandKind::ConstBuf) {
                    if ((s->cbuf_offset & 3u) != 0 || (s->cbuf_offset / 4u) >= UboArrayElements) {
                        return {GpuResult::UnsupportedOperation, {}};
                    }
                }
            }
            if (op.pred == 7 && op.pred_neg) continue; // statically dead @!PT
            if (op.opcode == IrOpcode::LoadConst) effective_cbuf_mask |= (1u << (op.src0.cbuf_slot & 15u));
            if (op.opcode == IrOpcode::TexSample) effective_tex_mask |= (1u << (op.tex_binding & 31u));
            if (op.opcode == IrOpcode::LoadAttr) effective_in_mask |= (1u << (op.attr_location & 31u));
            if (op.opcode == IrOpcode::StoreAttr) effective_out_mask |= (1u << (op.attr_location & 31u));
            if (op.opcode == IrOpcode::SysRegLoad) {
                if (static_cast<uint8_t>(op.sys_reg) <= 2) use_tid = true;
                else use_ctaid = true;
            }
        }

        Reset();

        std::vector<uint32_t> body;
        EmitInst(body, SpirvSpec::OpCapability, {SpirvSpec::CapabilityShader});
        const uint32_t glsl_ext = NextId();
        EmitStringInst(body, SpirvSpec::OpExtInstImport, {glsl_ext}, "GLSL.std.450");
        EmitInst(body, SpirvSpec::OpMemoryModel, {SpirvSpec::AddressingLogical, SpirvSpec::MemoryModelGLSL450});

        const uint32_t entry_fn = NextId();
        std::vector<uint32_t> io_vars;

        // Types & constants
        const uint32_t t_void = NextId();
        const uint32_t t_bool = NextId();
        const uint32_t t_u32 = NextId();
        const uint32_t t_i32 = NextId();
        const uint32_t t_f32 = NextId();
        const uint32_t t_vec2 = NextId();
        const uint32_t t_vec4 = NextId();
        const uint32_t t_uvec3 = NextId();
        const uint32_t t_ptr_in_uvec3 = NextId();
        const uint32_t t_fn = NextId();

        const uint32_t t_ptr_fn_u32 = NextId();
        const uint32_t t_ptr_fn_bool = NextId();
        const uint32_t t_ptr_in_vec4 = NextId();
        const uint32_t t_ptr_out_vec4 = NextId();

        const uint32_t c_true = NextId();
        const uint32_t c_false = NextId();
        const uint32_t c_zero_u32 = NextId();
        const uint32_t c_zero_i32 = NextId();
        const uint32_t c_zero_f32 = NextId();
        const uint32_t c_one_f32 = NextId();
        const uint32_t c_ubo_vec4_len = NextId();

        std::vector<uint32_t> annotations;
        std::vector<uint32_t> types_globals;

        EmitInst(types_globals, SpirvSpec::OpTypeVoid, {t_void});
        EmitInst(types_globals, SpirvSpec::OpTypeBool, {t_bool});
        EmitInst(types_globals, SpirvSpec::OpTypeInt, {t_u32, 32, 0});
        EmitInst(types_globals, SpirvSpec::OpTypeInt, {t_i32, 32, 1});
        EmitInst(types_globals, SpirvSpec::OpTypeFloat, {t_f32, 32});
        EmitInst(types_globals, SpirvSpec::OpTypeVector, {t_vec2, t_f32, 2});
        EmitInst(types_globals, SpirvSpec::OpTypeVector, {t_vec4, t_f32, 4});
        EmitInst(types_globals, SpirvSpec::OpTypeVector, {t_uvec3, t_u32, 3});
        EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_in_uvec3, SpirvSpec::StorageInput, t_uvec3});
        EmitInst(types_globals, SpirvSpec::OpTypeFunction, {t_fn, t_void});

        EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_fn_u32, SpirvSpec::StorageFunction, t_u32});
        EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_fn_bool, SpirvSpec::StorageFunction, t_bool});
        EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_in_vec4, SpirvSpec::StorageInput, t_vec4});
        EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_out_vec4, SpirvSpec::StorageOutput, t_vec4});

        EmitInst(types_globals, SpirvSpec::OpConstantTrue, {t_bool, c_true});
        EmitInst(types_globals, SpirvSpec::OpConstantFalse, {t_bool, c_false});
        EmitInst(types_globals, SpirvSpec::OpConstant, {t_u32, c_zero_u32, 0});
        EmitInst(types_globals, SpirvSpec::OpConstant, {t_i32, c_zero_i32, 0});
        EmitInst(types_globals, SpirvSpec::OpConstant, {t_f32, c_zero_f32, 0});
        EmitInst(types_globals, SpirvSpec::OpConstant, {t_f32, c_one_f32, 0x3F800000u});
        EmitInst(types_globals, SpirvSpec::OpConstant, {t_u32, c_ubo_vec4_len, UboVec4Elements});
        uint32_t tid_var = 0, ctaid_var = 0;
        if (use_tid) {
            tid_var = NextId();
            io_vars.push_back(tid_var);
            EmitInst(annotations, SpirvSpec::OpDecorate, {tid_var, SpirvSpec::DecBuiltIn, SpirvSpec::BuiltInLocalInvocationId});
            EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_in_uvec3, tid_var, SpirvSpec::StorageInput});
        }
        if (use_ctaid) {
            ctaid_var = NextId();
            io_vars.push_back(ctaid_var);
            EmitInst(annotations, SpirvSpec::OpDecorate, {ctaid_var, SpirvSpec::DecBuiltIn, SpirvSpec::BuiltInWorkgroupId});
            EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_in_uvec3, ctaid_var, SpirvSpec::StorageInput});
        }

        // Input / output vec4 variables per used attribute location.
        std::array<uint32_t, 32> in_attr_vars{};
        std::array<uint32_t, 32> out_attr_vars{};
        for (uint32_t loc = 0; loc < 32; ++loc) {
            if (effective_in_mask & (1u << loc)) {
                const uint32_t v = NextId();
                in_attr_vars[loc] = v;
                io_vars.push_back(v);
                EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecLocation, loc});
                EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_in_vec4, v, SpirvSpec::StorageInput});
            }
            if (effective_out_mask & (1u << loc)) {
                const uint32_t v = NextId();
                out_attr_vars[loc] = v;
                io_vars.push_back(v);
                EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecLocation, loc});
                EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_out_vec4, v, SpirvSpec::StorageOutput});
            }
        }

        // Uniform buffers (set 0, binding = slot) using std140-compliant vec4 array (ArrayStride 16).
        uint32_t t_ubo_arr = 0, t_ubo_struct = 0, t_ptr_ubo = 0, t_ptr_ubo_vec4 = 0;
        std::array<uint32_t, 16> ubo_vars{};
        if (effective_cbuf_mask != 0) {
            t_ubo_arr = NextId();
            t_ubo_struct = NextId();
            t_ptr_ubo = NextId();
            t_ptr_ubo_vec4 = NextId();
            EmitInst(types_globals, SpirvSpec::OpTypeArray, {t_ubo_arr, t_vec4, c_ubo_vec4_len});
            EmitInst(annotations, SpirvSpec::OpDecorate, {t_ubo_arr, SpirvSpec::DecArrayStride, 16});
            EmitInst(types_globals, SpirvSpec::OpTypeStruct, {t_ubo_struct, t_ubo_arr});
            EmitInst(annotations, SpirvSpec::OpDecorate, {t_ubo_struct, SpirvSpec::DecBlock});
            EmitInst(annotations, SpirvSpec::OpMemberDecorate, {t_ubo_struct, 0, SpirvSpec::DecOffset, 0});
            EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_ubo, SpirvSpec::StorageUniform, t_ubo_struct});
            EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_ubo_vec4, SpirvSpec::StorageUniform, t_vec4});

            for (uint32_t slot = 0; slot < 16; ++slot) {
                if (effective_cbuf_mask & (1u << slot)) {
                    const uint32_t v = NextId();
                    ubo_vars[slot] = v;
                    EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecDescriptorSet, 0});
                    EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecBinding, slot});
                    EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_ubo, v, SpirvSpec::StorageUniform});
                }
            }
        }

        // Sampled 2D textures (set 1, binding = tex_binding)
        uint32_t t_image2d = 0, t_sampled_img = 0, t_ptr_sampled_img = 0;
        std::array<uint32_t, 32> tex_vars{};
        if (effective_tex_mask != 0) {
            t_image2d = NextId();
            t_sampled_img = NextId();
            t_ptr_sampled_img = NextId();
            EmitInst(types_globals, SpirvSpec::OpTypeImage, {t_image2d, t_f32, SpirvSpec::Dim2D, 0, 0, 0, 1, 0});
            EmitInst(types_globals, SpirvSpec::OpTypeSampledImage, {t_sampled_img, t_image2d});
            EmitInst(types_globals, SpirvSpec::OpTypePointer, {t_ptr_sampled_img, SpirvSpec::StorageUniformConstant, t_sampled_img});

            for (uint32_t b = 0; b < 32; ++b) {
                if (effective_tex_mask & (1u << b)) {
                    const uint32_t v = NextId();
                    tex_vars[b] = v;
                    EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecDescriptorSet, 1});
                    EmitInst(annotations, SpirvSpec::OpDecorate, {v, SpirvSpec::DecBinding, b});
                    EmitInst(types_globals, SpirvSpec::OpVariable, {t_ptr_sampled_img, v, SpirvSpec::StorageUniformConstant});
                }
            }
        }

        // EntryPoint & ExecutionMode
        const uint32_t exec_model = (ir.stage == ShaderStage::Vertex)   ? SpirvSpec::ExecVertex
                                  : (ir.stage == ShaderStage::Fragment) ? SpirvSpec::ExecFragment
                                                                        : SpirvSpec::ExecGLCompute;
        EmitEntryPoint(body, exec_model, entry_fn, "main", io_vars);
        if (ir.stage == ShaderStage::Fragment) {
            EmitInst(body, SpirvSpec::OpExecutionMode, {entry_fn, SpirvSpec::ModeOriginUpperLeft});
        } else if (ir.stage == ShaderStage::Compute) {
            EmitInst(body, SpirvSpec::OpExecutionMode, {entry_fn, SpirvSpec::ModeLocalSize, 1, 1, 1});
        }

        // Function body
        std::vector<uint32_t> fn;
        EmitInst(fn, SpirvSpec::OpFunction, {t_void, entry_fn, 0, t_fn});
        const uint32_t entry_lbl = NextId();
        EmitInst(fn, SpirvSpec::OpLabel, {entry_lbl});

        std::array<uint32_t, 256> reg_vars{};
        std::array<uint32_t, 8> pred_vars{};
        auto get_reg_var = [&](uint32_t r) -> uint32_t {
            if (r >= 255) return 0; // R255 = RZ
            if (reg_vars[r] == 0) {
                reg_vars[r] = NextId();
                EmitInst(fn, SpirvSpec::OpVariable, {t_ptr_fn_u32, reg_vars[r], SpirvSpec::StorageFunction, c_zero_u32});
            }
            return reg_vars[r];
        };
        auto get_pred_var = [&](uint32_t p) -> uint32_t {
            if (p >= 7) return 0; // P7 = PT
            if (pred_vars[p] == 0) {
                pred_vars[p] = NextId();
                EmitInst(fn, SpirvSpec::OpVariable, {t_ptr_fn_bool, pred_vars[p], SpirvSpec::StorageFunction, c_true});
            }
            return pred_vars[p];
        };

        // Pre-scan to declare all used Function OpVariables in the entry block (SPIR-V rule).
        for (const auto& op : ir.ops) {
            if (op.pred == 7 && op.pred_neg) continue;
            if (op.opcode == IrOpcode::TexSample) {
                for (uint32_t c = 0; c < 4; ++c) {
                    const uint32_t r = static_cast<uint32_t>(op.dst_reg) + c;
                    if (r < 255) (void)get_reg_var(r);
                }
            } else if (op.dst_reg < 255) {
                (void)get_reg_var(op.dst_reg);
            }
            if (op.pred < 7) (void)get_pred_var(op.pred);
            if (op.dst_pred < 7) (void)get_pred_var(op.dst_pred);
            for (const auto* s : {&op.src0, &op.src1, &op.src2}) {
                if (s->kind == OperandKind::Register && s->reg < 255) (void)get_reg_var(s->reg);
            }
        }

        auto load_u32 = [&](const IrOperand& op) -> uint32_t {
            if (op.kind == OperandKind::Imm32) {
                const uint32_t c = NextId();
                EmitInst(types_globals, SpirvSpec::OpConstant, {t_u32, c, op.imm});
                return c;
            }
            if (op.kind == OperandKind::ConstBuf) {
                const uint32_t elem_idx = op.cbuf_offset / 4u;
                const uint32_t vec_idx = elem_idx / 4u;
                const uint32_t comp = elem_idx % 4u;
                const uint32_t idx_c = NextId();
                EmitInst(types_globals, SpirvSpec::OpConstant, {t_u32, idx_c, vec_idx});
                const uint32_t ptr = NextId();
                EmitInst(fn, SpirvSpec::OpAccessChain, {t_ptr_ubo_vec4, ptr, ubo_vars[op.cbuf_slot & 15u], c_zero_i32, idx_c});
                const uint32_t vec = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_vec4, vec, ptr});
                const uint32_t fcomp = NextId();
                EmitInst(fn, SpirvSpec::OpCompositeExtract, {t_f32, fcomp, vec, comp});
                const uint32_t uval = NextId();
                EmitInst(fn, SpirvSpec::OpBitcast, {t_u32, uval, fcomp});
                return uval;
            }
            if (op.reg >= 255) return c_zero_u32;
            const uint32_t val = NextId();
            EmitInst(fn, SpirvSpec::OpLoad, {t_u32, val, reg_vars[op.reg]});
            return val;
        };

        auto to_f32 = [&](uint32_t u32_id) -> uint32_t {
            if (u32_id == c_zero_u32) return c_zero_f32;
            const uint32_t fid = NextId();
            EmitInst(fn, SpirvSpec::OpBitcast, {t_f32, fid, u32_id});
            return fid;
        };
        auto to_i32 = [&](uint32_t u32_id) -> uint32_t {
            if (u32_id == c_zero_u32) return c_zero_i32;
            const uint32_t iid = NextId();
            EmitInst(fn, SpirvSpec::OpBitcast, {t_i32, iid, u32_id});
            return iid;
        };
        auto f32_to_u32 = [&](uint32_t f32_id) -> uint32_t {
            const uint32_t uid = NextId();
            EmitInst(fn, SpirvSpec::OpBitcast, {t_u32, uid, f32_id});
            return uid;
        };
        auto store_u32 = [&](uint32_t dst, uint32_t u32_id) {
            if (dst < 255) EmitInst(fn, SpirvSpec::OpStore, {reg_vars[dst], u32_id});
        };

        struct CfgFrame {
            bool is_loop = false;
            bool in_else = false;
            uint32_t header_lbl = 0;
            uint32_t body_lbl = 0;
            uint32_t else_lbl = 0;
            uint32_t continue_lbl = 0;
            uint32_t merge_lbl = 0;
            uint8_t pred = 7;
            bool pred_neg = false;
        };
        std::vector<CfgFrame> cfg_stack;

        bool terminated = false;
        for (const auto& op : ir.ops) {
            if (op.opcode == IrOpcode::IfStart) {
                if (terminated) return {GpuResult::InvalidArgument, {}};
                const uint32_t then_lbl = NextId();
                const uint32_t else_lbl = NextId();
                const uint32_t merge_lbl = NextId();
                uint32_t cond = c_true;
                if (op.pred < 7) {
                    cond = NextId();
                    EmitInst(fn, SpirvSpec::OpLoad, {t_bool, cond, pred_vars[op.pred]});
                } else if (op.pred_neg) {
                    cond = c_false;
                }
                EmitInst(fn, SpirvSpec::OpSelectionMerge, {merge_lbl, 0});
                if (op.pred < 7 && op.pred_neg) {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {cond, else_lbl, then_lbl});
                } else {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {cond, then_lbl, else_lbl});
                }
                EmitInst(fn, SpirvSpec::OpLabel, {then_lbl});
                cfg_stack.push_back(CfgFrame{false, false, 0, then_lbl, else_lbl, 0, merge_lbl, op.pred, op.pred_neg});
                continue;
            }
            if (op.opcode == IrOpcode::Else) {
                if (cfg_stack.empty() || cfg_stack.back().is_loop || cfg_stack.back().in_else) {
                    return {GpuResult::InvalidArgument, {}};
                }
                if (!terminated) EmitInst(fn, SpirvSpec::OpBranch, {cfg_stack.back().merge_lbl});
                terminated = false;
                cfg_stack.back().in_else = true;
                EmitInst(fn, SpirvSpec::OpLabel, {cfg_stack.back().else_lbl});
                continue;
            }
            if (op.opcode == IrOpcode::EndIf) {
                if (cfg_stack.empty() || cfg_stack.back().is_loop) return {GpuResult::InvalidArgument, {}};
                const CfgFrame frame = cfg_stack.back();
                cfg_stack.pop_back();
                if (!terminated) EmitInst(fn, SpirvSpec::OpBranch, {frame.merge_lbl});
                if (!frame.in_else) {
                    EmitInst(fn, SpirvSpec::OpLabel, {frame.else_lbl});
                    EmitInst(fn, SpirvSpec::OpBranch, {frame.merge_lbl});
                }
                terminated = false;
                EmitInst(fn, SpirvSpec::OpLabel, {frame.merge_lbl});
                continue;
            }
            if (op.opcode == IrOpcode::LoopStart) {
                if (terminated) return {GpuResult::InvalidArgument, {}};
                const uint32_t hdr_lbl = NextId();
                const uint32_t body_lbl = NextId();
                const uint32_t cont_lbl = NextId();
                const uint32_t merge_lbl = NextId();
                EmitInst(fn, SpirvSpec::OpBranch, {hdr_lbl});
                EmitInst(fn, SpirvSpec::OpLabel, {hdr_lbl});
                EmitInst(fn, SpirvSpec::OpLoopMerge, {merge_lbl, cont_lbl, 0});
                EmitInst(fn, SpirvSpec::OpBranch, {body_lbl});
                EmitInst(fn, SpirvSpec::OpLabel, {body_lbl});
                cfg_stack.push_back(CfgFrame{true, false, hdr_lbl, body_lbl, 0, cont_lbl, merge_lbl, op.pred, op.pred_neg});
                continue;
            }
            if (op.opcode == IrOpcode::LoopEnd) {
                if (cfg_stack.empty() || !cfg_stack.back().is_loop) return {GpuResult::InvalidArgument, {}};
                const CfgFrame frame = cfg_stack.back();
                cfg_stack.pop_back();
                if (!terminated) EmitInst(fn, SpirvSpec::OpBranch, {frame.continue_lbl});
                terminated = false;
                EmitInst(fn, SpirvSpec::OpLabel, {frame.continue_lbl});
                uint32_t cond = c_false; // default single-iteration if PT
                if (op.pred < 7) {
                    cond = NextId();
                    EmitInst(fn, SpirvSpec::OpLoad, {t_bool, cond, pred_vars[op.pred]});
                } else if (!op.pred_neg && op.pred == 7) {
                    cond = c_false; // avoid infinite loop if P7
                }
                if (op.pred < 7 && op.pred_neg) {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {cond, frame.merge_lbl, frame.header_lbl});
                } else {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {cond, frame.header_lbl, frame.merge_lbl});
                }
                EmitInst(fn, SpirvSpec::OpLabel, {frame.merge_lbl});
                continue;
            }

            if (op.pred == 7 && op.pred_neg) continue; // @!PT: statically dead, never executes
            if (fn.size() + body.size() + types_globals.size() + annotations.size() > MaxSpirvWords) {
                return {GpuResult::ResourceLimitReached, {}};
            }

            uint32_t merge_lbl = 0;
            if (op.pred < 7) {
                const uint32_t pval = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_bool, pval, pred_vars[op.pred]});
                const uint32_t then_lbl = NextId();
                merge_lbl = NextId();
                EmitInst(fn, SpirvSpec::OpSelectionMerge, {merge_lbl, 0});
                if (op.pred_neg) {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {pval, merge_lbl, then_lbl});
                } else {
                    EmitInst(fn, SpirvSpec::OpBranchConditional, {pval, then_lbl, merge_lbl});
                }
                EmitInst(fn, SpirvSpec::OpLabel, {then_lbl});
            }

            switch (op.opcode) {
            case IrOpcode::Nop:
                break;
            case IrOpcode::Branch:
                return {GpuResult::UnsupportedOperation, {}};
            case IrOpcode::Exit:
                EmitInst(fn, SpirvSpec::OpReturn, {});
                terminated = (op.pred == 7);
                break;
            case IrOpcode::Kill:
                EmitInst(fn, SpirvSpec::OpKill, {});
                terminated = (op.pred == 7);
                break;
            case IrOpcode::Mov:
            case IrOpcode::LoadConst:
                store_u32(op.dst_reg, load_u32(op.src0));
                break;
            case IrOpcode::FAdd: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t b = to_f32(load_u32(op.src1));
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpFAdd, {t_f32, res, a, b});
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::FMul: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t b = to_f32(load_u32(op.src1));
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpFMul, {t_f32, res, a, b});
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::FFma: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t b = to_f32(load_u32(op.src1));
                const uint32_t c = to_f32(load_u32(op.src2));
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpExtInst, {t_f32, res, glsl_ext, SpirvSpec::GlslFma, a, b, c});
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::IAdd: {
                const uint32_t a = load_u32(op.src0);
                const uint32_t b = load_u32(op.src1);
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpIAdd, {t_u32, res, a, b});
                store_u32(op.dst_reg, res);
                break;
            }
            case IrOpcode::ISub: {
                const uint32_t a = load_u32(op.src0);
                const uint32_t b = load_u32(op.src1);
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpISub, {t_u32, res, a, b});
                store_u32(op.dst_reg, res);
                break;
            }
            case IrOpcode::IMul: {
                const uint32_t a = load_u32(op.src0);
                const uint32_t b = load_u32(op.src1);
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpIMul, {t_u32, res, a, b});
                store_u32(op.dst_reg, res);
                break;
            }
            case IrOpcode::FSetP: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t b = to_f32(load_u32(op.src1));
                const uint16_t cmp_op = MapFloatCmp(op.cmp);
                const uint32_t res = NextId();
                EmitInst(fn, cmp_op, {t_bool, res, a, b});
                if (op.dst_pred < 7) EmitInst(fn, SpirvSpec::OpStore, {pred_vars[op.dst_pred], res});
                break;
            }
            case IrOpcode::ISetP: {
                const uint32_t a = to_i32(load_u32(op.src0));
                const uint32_t b = to_i32(load_u32(op.src1));
                const uint16_t cmp_op = MapIntCmp(op.cmp);
                const uint32_t res = NextId();
                EmitInst(fn, cmp_op, {t_bool, res, a, b});
                if (op.dst_pred < 7) EmitInst(fn, SpirvSpec::OpStore, {pred_vars[op.dst_pred], res});
                break;
            }
            case IrOpcode::Sel: {
                const uint32_t a = load_u32(op.src0);
                const uint32_t b = load_u32(op.src1);
                const uint32_t p_idx = op.src2.reg & 7u;
                uint32_t cond = c_true;
                if (p_idx < 7 && pred_vars[p_idx] != 0) {
                    cond = NextId();
                    EmitInst(fn, SpirvSpec::OpLoad, {t_bool, cond, pred_vars[p_idx]});
                }
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpSelect, {t_u32, res, cond, a, b});
                store_u32(op.dst_reg, res);
                break;
            }
            case IrOpcode::LoadAttr: {
                const uint32_t vec = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_vec4, vec, in_attr_vars[op.attr_location & 31u]});
                const uint32_t comp = NextId();
                EmitInst(fn, SpirvSpec::OpCompositeExtract, {t_f32, comp, vec, op.attr_component & 3u});
                store_u32(op.dst_reg, f32_to_u32(comp));
                break;
            }
            case IrOpcode::StoreAttr: {
                const uint32_t var = out_attr_vars[op.attr_location & 31u];
                const uint32_t cur = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_vec4, cur, var});
                std::array<uint32_t, 4> elems{};
                for (uint32_t c = 0; c < 4; ++c) {
                    if (c == (op.attr_component & 3u)) {
                        elems[c] = to_f32(load_u32(op.src0));
                    } else {
                        elems[c] = NextId();
                        EmitInst(fn, SpirvSpec::OpCompositeExtract, {t_f32, elems[c], cur, c});
                    }
                }
                const uint32_t next_vec = NextId();
                EmitInst(fn, SpirvSpec::OpCompositeConstruct, {t_vec4, next_vec, elems[0], elems[1], elems[2], elems[3]});
                EmitInst(fn, SpirvSpec::OpStore, {var, next_vec});
                break;
            }
            case IrOpcode::TexSample: {
                const uint32_t img = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_sampled_img, img, tex_vars[op.tex_binding & 31u]});
                const uint32_t u = to_f32(load_u32(op.src0));
                const uint32_t v = to_f32(load_u32(op.src1));
                const uint32_t uv = NextId();
                EmitInst(fn, SpirvSpec::OpCompositeConstruct, {t_vec2, uv, u, v});
                const uint32_t rgba = NextId();
                if (ir.stage == ShaderStage::Fragment) {
                    EmitInst(fn, SpirvSpec::OpImageSampleImplicitLod, {t_vec4, rgba, img, uv});
                } else {
                    EmitInst(fn, SpirvSpec::OpImageSampleExplicitLod, {t_vec4, rgba, img, uv, SpirvSpec::ImageOperandsLod, c_zero_f32});
                }
                for (uint32_t c = 0; c < 4; ++c) {
                    const uint32_t r = static_cast<uint32_t>(op.dst_reg) + c;
                    if (r < 255) {
                        const uint32_t comp = NextId();
                        EmitInst(fn, SpirvSpec::OpCompositeExtract, {t_f32, comp, rgba, c});
                        store_u32(r, f32_to_u32(comp));
                    }
                }
                break;
            }
            case IrOpcode::FMin:
            case IrOpcode::FMax: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t b = to_f32(load_u32(op.src1));
                const uint32_t res = NextId();
                const uint32_t ext_op = (op.opcode == IrOpcode::FMin) ? SpirvSpec::GlslFMin : SpirvSpec::GlslFMax;
                EmitInst(fn, SpirvSpec::OpExtInst, {t_f32, res, glsl_ext, ext_op, a, b});
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::F2I: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpConvertFToS, {t_i32, res, a});
                const uint32_t ures = NextId();
                EmitInst(fn, SpirvSpec::OpBitcast, {t_u32, ures, res});
                store_u32(op.dst_reg, ures);
                break;
            }
            case IrOpcode::I2F: {
                const uint32_t a = to_i32(load_u32(op.src0));
                const uint32_t res = NextId();
                EmitInst(fn, SpirvSpec::OpConvertSToF, {t_f32, res, a});
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::Mufu: {
                const uint32_t a = to_f32(load_u32(op.src0));
                const uint32_t res = NextId();
                if (op.mufu_op == MufuOp::Rcp) {
                    EmitInst(fn, SpirvSpec::OpFDiv, {t_f32, res, c_one_f32, a});
                } else {
                    uint32_t ext_op = SpirvSpec::GlslSqrt;
                    switch (op.mufu_op) {
                    case MufuOp::Rsq: ext_op = SpirvSpec::GlslInverseSqrt; break;
                    case MufuOp::Sqrt: ext_op = SpirvSpec::GlslSqrt; break;
                    case MufuOp::Sin: ext_op = SpirvSpec::GlslSin; break;
                    case MufuOp::Cos: ext_op = SpirvSpec::GlslCos; break;
                    case MufuOp::Exp2: ext_op = SpirvSpec::GlslExp2; break;
                    case MufuOp::Log2: ext_op = SpirvSpec::GlslLog2; break;
                    default: break;
                    }
                    EmitInst(fn, SpirvSpec::OpExtInst, {t_f32, res, glsl_ext, ext_op, a});
                }
                store_u32(op.dst_reg, f32_to_u32(res));
                break;
            }
            case IrOpcode::BitAnd:
            case IrOpcode::BitOr:
            case IrOpcode::BitXor:
            case IrOpcode::Shl:
            case IrOpcode::Shr: {
                const uint32_t a = load_u32(op.src0);
                const uint32_t b = load_u32(op.src1);
                const uint32_t res = NextId();
                const uint16_t sop = (op.opcode == IrOpcode::BitAnd) ? SpirvSpec::OpBitwiseAnd
                                   : (op.opcode == IrOpcode::BitOr)  ? SpirvSpec::OpBitwiseOr
                                   : (op.opcode == IrOpcode::BitXor) ? SpirvSpec::OpBitwiseXor
                                   : (op.opcode == IrOpcode::Shl)    ? SpirvSpec::OpShiftLeftLogical
                                                                     : SpirvSpec::OpShiftRightLogical;
                EmitInst(fn, sop, {t_u32, res, a, b});
                store_u32(op.dst_reg, res);
                break;
            }
            case IrOpcode::SysRegLoad: {
                const uint8_t sr = static_cast<uint8_t>(op.sys_reg);
                const uint32_t var = (sr <= 2) ? tid_var : ctaid_var;
                const uint32_t comp = sr % 3u;
                const uint32_t vec = NextId();
                EmitInst(fn, SpirvSpec::OpLoad, {t_uvec3, vec, var});
                const uint32_t val = NextId();
                EmitInst(fn, SpirvSpec::OpCompositeExtract, {t_u32, val, vec, comp});
                store_u32(op.dst_reg, val);
                break;
            }
            case IrOpcode::IfStart:
            case IrOpcode::Else:
            case IrOpcode::EndIf:
            case IrOpcode::LoopStart:
            case IrOpcode::LoopEnd:
                break; // handled by structured CFG lowering below
            }

            if (merge_lbl != 0) {
                if (op.opcode != IrOpcode::Exit && op.opcode != IrOpcode::Kill) {
                    EmitInst(fn, SpirvSpec::OpBranch, {merge_lbl});
                }
                EmitInst(fn, SpirvSpec::OpLabel, {merge_lbl});
                terminated = false;
            } else if (terminated) {
                break; // unconditional Exit/Kill ends the basic block; do not emit instructions after terminator
            }
        }

        if (!cfg_stack.empty()) return {GpuResult::InvalidArgument, {}};
        if (!terminated) EmitInst(fn, SpirvSpec::OpReturn, {});
        EmitInst(fn, SpirvSpec::OpFunctionEnd, {});

        std::vector<uint32_t> out;
        out.reserve(5 + body.size() + annotations.size() + types_globals.size() + fn.size());
        out.push_back(SpirvSpec::MagicNumber);
        out.push_back(SpirvSpec::Version13);
        out.push_back(SpirvSpec::GeneratorId);
        out.push_back(next_id);
        out.push_back(0);
        out.insert(out.end(), body.begin(), body.end());
        out.insert(out.end(), annotations.begin(), annotations.end());
        out.insert(out.end(), types_globals.begin(), types_globals.end());
        out.insert(out.end(), fn.begin(), fn.end());

        if (out.size() > MaxSpirvWords) return {GpuResult::ResourceLimitReached, {}};
        if (!ValidateSpirvModule(out)) return {GpuResult::BackendError, {}};
        return {GpuResult::Success, std::move(out)};
    }

private:
    void Reset() { next_id = 1; }
    uint32_t NextId() { return next_id++; }

    static void EmitInst(std::vector<uint32_t>& buf, uint16_t op, std::initializer_list<uint32_t> args) {
        const uint16_t wc = static_cast<uint16_t>(1 + args.size());
        buf.push_back((uint32_t{wc} << 16) | op);
        buf.insert(buf.end(), args.begin(), args.end());
    }

    static void EmitStringInst(std::vector<uint32_t>& buf, uint16_t op, std::initializer_list<uint32_t> prefix, const char* str) {
        const size_t slen = std::strlen(str) + 1;
        const size_t swords = (slen + 3) / 4;
        const uint16_t wc = static_cast<uint16_t>(1 + prefix.size() + swords);
        buf.push_back((uint32_t{wc} << 16) | op);
        buf.insert(buf.end(), prefix.begin(), prefix.end());
        const size_t base = buf.size();
        buf.resize(base + swords, 0);
        std::memcpy(buf.data() + base, str, slen);
    }

    static void EmitEntryPoint(std::vector<uint32_t>& buf, uint32_t exec_model, uint32_t fn_id, const char* name,
                               const std::vector<uint32_t>& io_vars) {
        const size_t slen = std::strlen(name) + 1;
        const size_t swords = (slen + 3) / 4;
        const uint16_t wc = static_cast<uint16_t>(3 + swords + io_vars.size());
        buf.push_back((uint32_t{wc} << 16) | SpirvSpec::OpEntryPoint);
        buf.push_back(exec_model);
        buf.push_back(fn_id);
        const size_t base = buf.size();
        buf.resize(base + swords, 0);
        std::memcpy(buf.data() + base, name, slen);
        buf.insert(buf.end(), io_vars.begin(), io_vars.end());
    }

    static uint16_t MapFloatCmp(CompareOp c) {
        switch (c) {
        case CompareOp::Eq: return SpirvSpec::OpFOrdEqual;
        case CompareOp::Ne: return SpirvSpec::OpFOrdNotEqual;
        case CompareOp::Lt: return SpirvSpec::OpFOrdLessThan;
        case CompareOp::Le: return SpirvSpec::OpFOrdLessThanEqual;
        case CompareOp::Gt: return SpirvSpec::OpFOrdGreaterThan;
        case CompareOp::Ge: return SpirvSpec::OpFOrdGreaterThanEqual;
        }
        return SpirvSpec::OpFOrdEqual;
    }

    static uint16_t MapIntCmp(CompareOp c) {
        switch (c) {
        case CompareOp::Eq: return SpirvSpec::OpIEqual;
        case CompareOp::Ne: return SpirvSpec::OpINotEqual;
        case CompareOp::Lt: return SpirvSpec::OpSLessThan;
        case CompareOp::Le: return SpirvSpec::OpSLessThanEqual;
        case CompareOp::Gt: return SpirvSpec::OpSGreaterThan;
        case CompareOp::Ge: return SpirvSpec::OpSGreaterThanEqual;
        }
        return SpirvSpec::OpIEqual;
    }

    uint32_t next_id = 1;
};

} // namespace KartRuntime::Nvn
