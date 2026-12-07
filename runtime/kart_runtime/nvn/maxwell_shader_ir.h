// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: Maxwell (SM50 / Tegra X1) shader instruction decoder and bounded Intermediate Representation.
//
// Standard library only (tests: tests/test_nvn_shader_spirv.cpp).
#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

#include "vk_device_caps.h"

namespace KartRuntime::Nvn {

enum class ShaderStage : uint8_t {
    Vertex = 0,
    Fragment = 1,
    Compute = 2,
    Geometry = 3,
    TessControl = 4,
    TessEval = 5,
};

enum class IrOpcode : uint8_t {
    Nop = 0,
    Exit,
    Mov,
    FAdd,
    FMul,
    FFma,
    FSetP,
    IAdd,
    ISub,
    IMul,
    ISetP,
    Sel,
    LoadConst,  // c[slot][offset]
    LoadAttr,   // input/varying attribute
    StoreAttr,  // output/varying/fragColor
    TexSample,  // texture2D sample
    Branch,
    Kill,
    IfStart,   // structured selection: pred / pred_neg selects branch
    Else,
    EndIf,
    LoopStart, // structured loop: pred / pred_neg is continue condition
    LoopEnd,
    FMin,
    FMax,
    F2I,
    I2F,
    Mufu,       // transcendental / special math (Rcp, Rsq, Sqrt, Sin, Cos, Exp2, Log2)
    BitAnd,
    BitOr,
    BitXor,
    Shl,
    Shr,
    SysRegLoad, // S2R (LocalInvocationId / WorkgroupId)
};

enum class MufuOp : uint8_t { Rcp = 0, Rsq = 1, Sqrt = 2, Sin = 3, Cos = 4, Exp2 = 5, Log2 = 6 };
enum class SysRegId : uint8_t { TidX = 0, TidY = 1, TidZ = 2, CtaIdX = 3, CtaIdY = 4, CtaIdZ = 5 };

enum class CompareOp : uint8_t {
    Eq = 0,
    Ne = 1,
    Lt = 2,
    Le = 3,
    Gt = 4,
    Ge = 5,
};

enum class OperandKind : uint8_t {
    Register = 0, // R0..R255 (R255 = RZ zero)
    Imm32 = 1,
    ConstBuf = 2, // c[slot][offset]
};

struct IrOperand {
    OperandKind kind = OperandKind::Register;
    uint32_t reg = 255;       // R255 = RZ
    uint32_t cbuf_slot = 0;
    uint32_t cbuf_offset = 0; // byte offset (4-byte aligned)
    uint32_t imm = 0;

    static constexpr IrOperand Reg(uint8_t r) { return IrOperand{OperandKind::Register, r, 0, 0, 0}; }
    static constexpr IrOperand Zero() { return IrOperand{OperandKind::Register, 255, 0, 0, 0}; }
    static constexpr IrOperand Imm(uint32_t v) { return IrOperand{OperandKind::Imm32, 255, 0, 0, v}; }
    static constexpr IrOperand Cbuf(uint32_t slot, uint32_t off) { return IrOperand{OperandKind::ConstBuf, 255, slot, off, 0}; }
};

struct IrOp {
    IrOpcode opcode = IrOpcode::Nop;
    uint8_t pred = 7;          // P7 = PT (always true)
    bool pred_neg = false;
    uint8_t dst_reg = 255;     // R255 = RZ
    uint8_t dst_pred = 7;      // P0..P6, P7 = PT
    CompareOp cmp = CompareOp::Eq;
    IrOperand src0;
    IrOperand src1;
    IrOperand src2;
    uint32_t attr_location = 0;
    uint8_t attr_component = 0;
    uint32_t tex_binding = 0;
    int32_t branch_target = 0; // relative instruction index
    MufuOp mufu_op = MufuOp::Rcp;
    SysRegId sys_reg = SysRegId::TidX;
};

struct ShaderProgramIr {
    static constexpr size_t MaxInstructions = 16384;
    static constexpr size_t MaxUniformBuffers = 16;
    static constexpr size_t MaxTextures = 32;

    ShaderStage stage = ShaderStage::Vertex;
    std::vector<IrOp> ops;
    uint32_t used_cbuf_mask = 0;
    uint32_t used_tex_mask = 0;
    uint32_t used_input_attr_mask = 0;
    uint32_t used_output_attr_mask = 0;
};

/// Maxwell (SM50) 64-bit instruction decoder.
/// Top-12-bit primary opcode families (bits 52..63) + sub-fields for Tegra X1 AOT/static translation.
namespace MaxwellDecoder {

// Primary 12-bit opcode tags (bits 52..63 of 64-bit Maxwell instruction word).
constexpr uint32_t OpNop    = 0x50B;
constexpr uint32_t OpExit   = 0xE30;
constexpr uint32_t OpMov    = 0x5C9;
constexpr uint32_t OpFAdd   = 0x5C5;
constexpr uint32_t OpFMul   = 0x5C6;
constexpr uint32_t OpFFma   = 0x598;
constexpr uint32_t OpFSetP  = 0x5BB;
constexpr uint32_t OpIAdd   = 0x5C1;
constexpr uint32_t OpISub   = 0x5C2;
constexpr uint32_t OpIMul   = 0x5C3;
constexpr uint32_t OpISetP  = 0x5B5;
constexpr uint32_t OpSel    = 0x5CA;
constexpr uint32_t OpLdc    = 0xEF9;
constexpr uint32_t OpAld    = 0xEFD;
constexpr uint32_t OpAst    = 0xEFF;
constexpr uint32_t OpTex    = 0xDEB;
constexpr uint32_t OpBra    = 0xE24;
constexpr uint32_t OpKill   = 0xE38;

/// Helper to encode a 64-bit Maxwell-format instruction word for tests and static fixtures.
constexpr uint64_t Encode(uint32_t op12, uint8_t dst, uint8_t src0, uint8_t src1,
                          uint16_t imm16 = 0, uint8_t pred = 7, bool pred_neg = false) {
    return (uint64_t{op12 & 0xFFFu} << 52) |
           (uint64_t{pred_neg ? 1u : 0u} << 51) |
           (uint64_t{pred & 0x7u} << 48) |
           (uint64_t{imm16} << 32) |
           (uint64_t{src1} << 16) |
           (uint64_t{src0} << 8) |
           uint64_t{dst};
}

inline GpuResult DecodeInstruction(uint64_t word, IrOp& out) {
    const uint32_t op12 = static_cast<uint32_t>((word >> 52) & 0xFFFu);
    const bool pred_neg = ((word >> 51) & 1u) != 0;
    const uint8_t pred = static_cast<uint8_t>((word >> 48) & 0x7u);
    const uint32_t imm16 = static_cast<uint32_t>((word >> 32) & 0xFFFFu);
    const uint8_t src2_or_aux = static_cast<uint8_t>((word >> 24) & 0xFFu);
    const uint8_t src1 = static_cast<uint8_t>((word >> 16) & 0xFFu);
    const uint8_t src0 = static_cast<uint8_t>((word >> 8) & 0xFFu);
    const uint8_t dst = static_cast<uint8_t>(word & 0xFFu);

    out = IrOp{};
    out.pred = pred;
    out.pred_neg = pred_neg;
    out.dst_reg = dst;

    switch (op12) {
    case OpNop:
        out.opcode = IrOpcode::Nop;
        return GpuResult::Success;
    case OpExit:
        out.opcode = IrOpcode::Exit;
        return GpuResult::Success;
    case OpKill:
        out.opcode = IrOpcode::Kill;
        return GpuResult::Success;
    case OpMov:
        out.opcode = IrOpcode::Mov;
        out.src0 = (imm16 != 0) ? IrOperand::Imm(imm16) : IrOperand::Reg(src0);
        return GpuResult::Success;
    case OpFAdd:
        out.opcode = IrOpcode::FAdd;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpFMul:
        out.opcode = IrOpcode::FMul;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpFFma:
        out.opcode = IrOpcode::FFma;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        out.src2 = IrOperand::Reg(src2_or_aux);
        return GpuResult::Success;
    case OpFSetP:
        out.opcode = IrOpcode::FSetP;
        out.dst_pred = static_cast<uint8_t>(dst & 0x7u);
        out.cmp = static_cast<CompareOp>(imm16 & 0x7u);
        if (static_cast<uint8_t>(out.cmp) > static_cast<uint8_t>(CompareOp::Ge)) return GpuResult::UnsupportedOperation;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpIAdd:
        out.opcode = IrOpcode::IAdd;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpISub:
        out.opcode = IrOpcode::ISub;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpIMul:
        out.opcode = IrOpcode::IMul;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpISetP:
        out.opcode = IrOpcode::ISetP;
        out.dst_pred = static_cast<uint8_t>(dst & 0x7u);
        out.cmp = static_cast<CompareOp>(imm16 & 0x7u);
        if (static_cast<uint8_t>(out.cmp) > static_cast<uint8_t>(CompareOp::Ge)) return GpuResult::UnsupportedOperation;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        return GpuResult::Success;
    case OpSel:
        out.opcode = IrOpcode::Sel;
        out.src0 = IrOperand::Reg(src0);
        out.src1 = IrOperand::Reg(src1);
        out.src2 = IrOperand::Reg(src2_or_aux); // predicate index in low 3 bits
        return GpuResult::Success;
    case OpLdc:
        if ((imm16 & 0x3u) != 0) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::LoadConst;
        out.src0 = IrOperand::Cbuf(src1 & 0xFu, imm16);
        return GpuResult::Success;
    case OpAld:
        out.opcode = IrOpcode::LoadAttr;
        out.attr_location = (imm16 >> 2) & 0x1Fu;
        out.attr_component = static_cast<uint8_t>(imm16 & 0x3u);
        return GpuResult::Success;
    case OpAst:
        out.opcode = IrOpcode::StoreAttr;
        out.attr_location = (imm16 >> 2) & 0x1Fu;
        out.attr_component = static_cast<uint8_t>(imm16 & 0x3u);
        out.src0 = IrOperand::Reg(src0);
        return GpuResult::Success;
    case OpTex:
        out.opcode = IrOpcode::TexSample;
        out.tex_binding = imm16 & 0x1Fu;
        out.src0 = IrOperand::Reg(src0); // U coord register
        out.src1 = IrOperand::Reg(src1); // V coord register
        return GpuResult::Success;
    case OpBra:
        // Control flow (BRA) requires structured CFG lowering (OpLoopMerge/OpSelectionMerge); reject explicitly until implemented.
        return GpuResult::UnsupportedOperation;
    default:
        return GpuResult::UnsupportedOperation;
    }
}

/// Decodes a Maxwell shader binary stream into bounded IR.
/// When `has_sched_words` is true, every 4th 64-bit word (index % 4 == 0) is a Maxwell scheduling control word.
inline GpuResult DecodeProgram(ShaderStage stage, const uint64_t* words, size_t word_count,
                               bool has_sched_words, ShaderProgramIr& out_ir) {
    if (!words || word_count == 0) return GpuResult::InvalidArgument;
    if (stage != ShaderStage::Vertex && stage != ShaderStage::Fragment && stage != ShaderStage::Compute) {
        return GpuResult::UnsupportedOperation;
    }

    out_ir = ShaderProgramIr{};
    out_ir.stage = stage;
    out_ir.ops.reserve(std::min<size_t>(word_count, 256));

    for (size_t i = 0; i < word_count; ++i) {
        if (has_sched_words && (i & 3u) == 0) continue; // skip scheduling control word
        if (out_ir.ops.size() >= ShaderProgramIr::MaxInstructions) {
            return GpuResult::ResourceLimitReached;
        }
        IrOp op;
        if (const GpuResult r = DecodeInstruction(words[i], op); r != GpuResult::Success) {
            return r;
        }
        if (op.opcode == IrOpcode::Kill && stage != ShaderStage::Fragment) {
            return GpuResult::UnsupportedOperation;
        }
        if ((op.opcode == IrOpcode::LoadAttr || op.opcode == IrOpcode::StoreAttr) && stage == ShaderStage::Compute) {
            return GpuResult::UnsupportedOperation;
        }
        if (op.opcode == IrOpcode::Branch) {
            return GpuResult::UnsupportedOperation;
        }
        // Statically dead @!PT instructions do not execute and must not contribute resource usage or terminate the stream.
        if (op.pred == 7 && op.pred_neg) {
            out_ir.ops.push_back(op);
            continue;
        }
        if (op.opcode == IrOpcode::LoadConst) {
            out_ir.used_cbuf_mask |= (1u << (op.src0.cbuf_slot & 15u));
        } else if (op.opcode == IrOpcode::TexSample) {
            out_ir.used_tex_mask |= (1u << (op.tex_binding & 31u));
        } else if (op.opcode == IrOpcode::LoadAttr) {
            out_ir.used_input_attr_mask |= (1u << (op.attr_location & 31u));
        } else if (op.opcode == IrOpcode::StoreAttr) {
            out_ir.used_output_attr_mask |= (1u << (op.attr_location & 31u));
        }
        out_ir.ops.push_back(op);
        if (op.opcode == IrOpcode::Exit && op.pred == 7 && !op.pred_neg) break;
    }

    if (out_ir.ops.empty()) return GpuResult::InvalidArgument;
    return GpuResult::Success;
}

} // namespace MaxwellDecoder
} // namespace KartRuntime::Nvn
