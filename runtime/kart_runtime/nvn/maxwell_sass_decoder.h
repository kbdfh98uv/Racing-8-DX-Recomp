// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime/nvn: Hardware Maxwell (SM50 / GM20B Tegra X1) 64-bit SASS instruction decoder
// and bounded structured CFG recovery pass (Phase 14 component 6).
//
// Decodes SM50 SASS bitfield encodings:
//   [7:0]   Rd (destination GPR, 255 = RZ)
//   [15:8]  Ra (source A GPR, 255 = RZ)
//   [18:16] Pg (guard predicate P0..P6, 7 = PT)
//   [19]    Pg_neg (negated guard predicate)
//   [27:20] Rb (register form) or [33:20] cbuf offset / [38:34] cbuf slot / [43:20] BRA signed byte offset
//   [63:48] Primary opcode + modifier bits
//
// Standard library only (tests: tests/test_nvn_sass_decoder.cpp).
#pragma once

#include <cstdint>
#include <vector>

#include "maxwell_shader_ir.h"

namespace KartRuntime::Nvn::MaxwellSass {

constexpr uint32_t ExtractRd(uint64_t w) { return static_cast<uint32_t>(w & 0xFFu); }
constexpr uint32_t ExtractRa(uint64_t w) { return static_cast<uint32_t>((w >> 8) & 0xFFu); }
constexpr uint8_t ExtractPred(uint64_t w) { return static_cast<uint8_t>((w >> 16) & 0x7u); }
constexpr bool ExtractPredNeg(uint64_t w) { return ((w >> 19) & 1u) != 0; }
constexpr uint32_t ExtractRb(uint64_t w) { return static_cast<uint32_t>((w >> 20) & 0xFFu); }
constexpr uint32_t ExtractRc(uint64_t w) { return static_cast<uint32_t>((w >> 39) & 0xFFu); }
constexpr uint32_t ExtractCbufSlot(uint64_t w) { return static_cast<uint32_t>((w >> 34) & 0x1Fu); }
constexpr uint32_t ExtractCbufOffset(uint64_t w) { return static_cast<uint32_t>((w >> 20) & 0x3FFFu); }

/// Decodes a single 64-bit SM50 hardware SASS instruction word into `IrOp`.
inline GpuResult DecodeSassInstruction(uint64_t w, IrOp& out) {
    out = IrOp{};
    out.dst_reg = static_cast<uint8_t>(ExtractRd(w));
    out.pred = ExtractPred(w);
    out.pred_neg = ExtractPredNeg(w);

    const uint32_t op16 = static_cast<uint32_t>((w >> 48) & 0xFFFFu);
    const uint32_t op12 = op16 >> 4;

    // MOV32I (12-bit opcode 0x010, bits [51:20] = 32-bit immediate)
    if (op12 == 0x010u) {
        out.opcode = IrOpcode::Mov;
        out.src0 = IrOperand::Imm(static_cast<uint32_t>((w >> 20) & 0xFFFFFFFFu));
        return GpuResult::Success;
    }

    switch (op16 & 0xFFF0u) {
    case 0x50B0u: // NOP
        out.opcode = IrOpcode::Nop;
        return GpuResult::Success;
    case 0xE300u: // EXIT
        out.opcode = IrOpcode::Exit;
        return GpuResult::Success;
    case 0xE380u: // KIL
        out.opcode = IrOpcode::Kill;
        return GpuResult::Success;
    case 0x5980u: // FFMA (reg)
        out.opcode = IrOpcode::FFma;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        out.src2 = IrOperand::Reg(static_cast<uint8_t>(ExtractRc(w)));
        return GpuResult::Success;
    case 0x4980u: // FFMA (cbuf)
        out.opcode = IrOpcode::FFma;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Cbuf(ExtractCbufSlot(w), ExtractCbufOffset(w));
        out.src2 = IrOperand::Reg(static_cast<uint8_t>(ExtractRc(w)));
        return GpuResult::Success;
    case 0x5C50u: // FADD (reg)
        out.opcode = IrOpcode::FAdd;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x4C50u: // FADD (cbuf)
        out.opcode = IrOpcode::FAdd;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Cbuf(ExtractCbufSlot(w), ExtractCbufOffset(w));
        return GpuResult::Success;
    case 0x5C60u: // FMUL (reg)
        out.opcode = IrOpcode::FMul;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x4C60u: // FMUL (cbuf)
        out.opcode = IrOpcode::FMul;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Cbuf(ExtractCbufSlot(w), ExtractCbufOffset(w));
        return GpuResult::Success;
    case 0x5C10u: // IADD (reg)
        out.opcode = IrOpcode::IAdd;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5C20u: // ISUB (reg)
        out.opcode = IrOpcode::ISub;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5C30u: // IMUL (reg)
        out.opcode = IrOpcode::IMul;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5C90u: // MOV (reg)
        out.opcode = IrOpcode::Mov;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x4C90u: // MOV (cbuf)
        out.opcode = IrOpcode::Mov;
        out.src0 = IrOperand::Cbuf(ExtractCbufSlot(w), ExtractCbufOffset(w));
        return GpuResult::Success;
    case 0x5CA0u: // SEL (reg)
        out.opcode = IrOpcode::Sel;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        out.src2 = IrOperand::Reg(static_cast<uint8_t>((w >> 39) & 0x7u)); // predicate source
        return GpuResult::Success;
    case 0x5BB0u: // FSETP
        out.opcode = IrOpcode::FSetP;
        out.dst_pred = static_cast<uint8_t>((w >> 3) & 0x7u);
        out.cmp = static_cast<CompareOp>((w >> 43) & 0x7u);
        if (static_cast<uint8_t>(out.cmp) > static_cast<uint8_t>(CompareOp::Ge)) return GpuResult::UnsupportedOperation;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5B50u: // ISETP
        out.opcode = IrOpcode::ISetP;
        out.dst_pred = static_cast<uint8_t>((w >> 3) & 0x7u);
        out.cmp = static_cast<CompareOp>((w >> 43) & 0x7u);
        if (static_cast<uint8_t>(out.cmp) > static_cast<uint8_t>(CompareOp::Ge)) return GpuResult::UnsupportedOperation;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0xEF90u: { // LDC
        const uint32_t off = ExtractCbufOffset(w);
        if ((off & 3u) != 0) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::LoadConst;
        out.src0 = IrOperand::Cbuf(ExtractCbufSlot(w), off);
        return GpuResult::Success;
    }
    case 0xEFD0u: { // ALD
        const uint32_t attr_byte = static_cast<uint32_t>((w >> 20) & 0x3FFu);
        if ((attr_byte & 3u) != 0) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::LoadAttr;
        out.attr_location = (attr_byte >> 4) & 0x1Fu;
        out.attr_component = static_cast<uint8_t>((attr_byte >> 2) & 0x3u);
        return GpuResult::Success;
    }
    case 0xEFF0u: { // AST
        const uint32_t attr_byte = static_cast<uint32_t>((w >> 20) & 0x3FFu);
        if ((attr_byte & 3u) != 0) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::StoreAttr;
        out.attr_location = (attr_byte >> 4) & 0x1Fu;
        out.attr_component = static_cast<uint8_t>((attr_byte >> 2) & 0x3u);
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        return GpuResult::Success;
    }
    case 0xDEB0u: // TEX
        out.opcode = IrOpcode::TexSample;
        out.tex_binding = static_cast<uint32_t>((w >> 36) & 0x1Fu);
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5C40u: { // LOP (AND=0, OR=1, XOR=2 in bits [42:41])
        const uint32_t lop = static_cast<uint32_t>((w >> 41) & 0x3u);
        if (lop == 0) out.opcode = IrOpcode::BitAnd;
        else if (lop == 1) out.opcode = IrOpcode::BitOr;
        else if (lop == 2) out.opcode = IrOpcode::BitXor;
        else return GpuResult::UnsupportedOperation;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    }
    case 0x5C80u: // SHL (reg)
        out.opcode = IrOpcode::Shl;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5C70u: // SHR (reg)
        out.opcode = IrOpcode::Shr;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        out.src1 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5CB0u: // F2I
        out.opcode = IrOpcode::F2I;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5CC0u: // I2F
        out.opcode = IrOpcode::I2F;
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRb(w)));
        return GpuResult::Success;
    case 0x5080u: { // MUFU (subop in bits [23:20])
        const uint32_t sub = static_cast<uint32_t>((w >> 20) & 0xFu);
        if (sub > static_cast<uint32_t>(MufuOp::Log2)) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::Mufu;
        out.mufu_op = static_cast<MufuOp>(sub);
        out.src0 = IrOperand::Reg(static_cast<uint8_t>(ExtractRa(w)));
        return GpuResult::Success;
    }
    case 0xF0C0u: { // S2R (special register id in [27:20])
        const uint32_t sr = ExtractRb(w);
        // 0x21..0x23 = SR_TID.X/Y/Z, 0x25..0x27 = SR_CTAID.X/Y/Z
        if (sr == 0x21u) out.sys_reg = SysRegId::TidX;
        else if (sr == 0x22u) out.sys_reg = SysRegId::TidY;
        else if (sr == 0x23u) out.sys_reg = SysRegId::TidZ;
        else if (sr == 0x25u) out.sys_reg = SysRegId::CtaIdX;
        else if (sr == 0x26u) out.sys_reg = SysRegId::CtaIdY;
        else if (sr == 0x27u) out.sys_reg = SysRegId::CtaIdZ;
        else return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::SysRegLoad;
        return GpuResult::Success;
    }
    case 0xE240u: { // BRA (24-bit signed byte offset at bits [43:20], 8-byte instruction aligned)
        int32_t raw24 = static_cast<int32_t>((w >> 20) & 0xFFFFFFu);
        if (raw24 & 0x800000) raw24 |= ~0xFFFFFF; // sign-extend 24-bit
        if ((raw24 & 7) != 0) return GpuResult::UnsupportedOperation;
        out.opcode = IrOpcode::Branch;
        out.branch_target = raw24 / 8; // relative instruction count from next PC
        return GpuResult::Success;
    }
    default:
        return GpuResult::UnsupportedOperation;
    }
}

/// Converts linear decoded SASS ops containing structured forward/backward BRA into IfStart/Else/EndIf and LoopStart/LoopEnd.
/// Rejects irreducible or out-of-bounds branches explicitly with GpuResult::UnsupportedOperation.
inline GpuResult RecoverStructuredCfg(const std::vector<IrOp>& raw_ops, std::vector<IrOp>& out_ops) {
    if (raw_ops.empty() || raw_ops.size() > ShaderProgramIr::MaxInstructions) return GpuResult::InvalidArgument;

    struct Marker {
        size_t emit_before_idx = 0;
        IrOp op;
    };
    std::vector<Marker> close_markers;

    out_ops.clear();
    out_ops.reserve(raw_ops.size());

    // Pass 1: validate every branch target and identify structured forward-if / backward-loop pairs.
    struct ActiveRegion {
        bool is_loop = false;
        size_t start = 0;
        size_t end = 0;
    };
    std::vector<ActiveRegion> regions;

    for (size_t i = 0; i < raw_ops.size(); ++i) {
        const IrOp& op = raw_ops[i];
        if (op.opcode != IrOpcode::Branch) continue;
        const int64_t target64 = static_cast<int64_t>(i) + 1 + op.branch_target;
        if (target64 < 0 || static_cast<size_t>(target64) >= raw_ops.size()) {
            return GpuResult::UnsupportedOperation;
        }
        const size_t target = static_cast<size_t>(target64);
        if (target > i) {
            // Forward branch -> IfStart .. EndIf (must not cross existing region boundaries)
            for (const auto& r : regions) {
                if (target > r.end && i < r.end) return GpuResult::UnsupportedOperation; // irreducible crossing
            }
            regions.push_back(ActiveRegion{false, i, target});
        } else {
            // Backward branch -> LoopStart at target .. LoopEnd at i
            for (const auto& r : regions) {
                if (target < r.start && i > r.start && i < r.end) return GpuResult::UnsupportedOperation;
            }
            regions.push_back(ActiveRegion{true, target, i});
        }
    }

    // Pass 2: emit structured IR stream.
    for (size_t i = 0; i < raw_ops.size(); ++i) {
        for (const auto& r : regions) {
            if (r.is_loop && r.start == i) {
                IrOp ls;
                ls.opcode = IrOpcode::LoopStart;
                out_ops.push_back(ls);
            }
            if (!r.is_loop && r.end == i) {
                IrOp eif;
                eif.opcode = IrOpcode::EndIf;
                out_ops.push_back(eif);
            }
        }

        const IrOp& op = raw_ops[i];
        if (op.opcode == IrOpcode::Branch) {
            const int64_t target64 = static_cast<int64_t>(i) + 1 + op.branch_target;
            const size_t target = static_cast<size_t>(target64);
            if (target > i) {
                IrOp ifs;
                ifs.opcode = IrOpcode::IfStart;
                // Maxwell BRA @P0 target skips the then-block when P0 is true -> invert condition for IfStart.
                ifs.pred = op.pred;
                ifs.pred_neg = !op.pred_neg;
                out_ops.push_back(ifs);
            } else {
                IrOp le;
                le.opcode = IrOpcode::LoopEnd;
                le.pred = op.pred;
                le.pred_neg = op.pred_neg;
                out_ops.push_back(le);
            }
        } else {
            out_ops.push_back(op);
        }
        if (out_ops.size() > ShaderProgramIr::MaxInstructions) return GpuResult::ResourceLimitReached;
    }
    return GpuResult::Success;
}

/// Decodes a hardware SM50 SASS stream (scheduling word every 4th 64-bit word) and recovers structured CFG.
inline GpuResult DecodeSassProgram(ShaderStage stage, const uint64_t* words, size_t word_count,
                                   bool has_sched_words, ShaderProgramIr& out_ir) {
    if (!words || word_count == 0) return GpuResult::InvalidArgument;
    if (stage != ShaderStage::Vertex && stage != ShaderStage::Fragment && stage != ShaderStage::Compute) {
        return GpuResult::UnsupportedOperation;
    }

    std::vector<IrOp> raw_ops;
    raw_ops.reserve(std::min<size_t>(word_count, 256));

    for (size_t i = 0; i < word_count; ++i) {
        if (has_sched_words && (i & 3u) == 0) continue;
        if (raw_ops.size() >= ShaderProgramIr::MaxInstructions) return GpuResult::ResourceLimitReached;
        IrOp op;
        if (const GpuResult r = DecodeSassInstruction(words[i], op); r != GpuResult::Success) return r;
        if (op.opcode == IrOpcode::Kill && stage != ShaderStage::Fragment) return GpuResult::UnsupportedOperation;
        if ((op.opcode == IrOpcode::LoadAttr || op.opcode == IrOpcode::StoreAttr) && stage == ShaderStage::Compute) {
            return GpuResult::UnsupportedOperation;
        }
        raw_ops.push_back(op);
    }

    if (raw_ops.empty()) return GpuResult::InvalidArgument;

    out_ir = ShaderProgramIr{};
    out_ir.stage = stage;
    if (const GpuResult r = RecoverStructuredCfg(raw_ops, out_ir.ops); r != GpuResult::Success) return r;

    for (const auto& op : out_ir.ops) {
        if (op.pred == 7 && op.pred_neg) continue;
        if (op.opcode == IrOpcode::LoadConst) out_ir.used_cbuf_mask |= (1u << (op.src0.cbuf_slot & 15u));
        for (const auto* s : {&op.src0, &op.src1, &op.src2}) {
            if (s->kind == OperandKind::ConstBuf) out_ir.used_cbuf_mask |= (1u << (s->cbuf_slot & 15u));
        }
        if (op.opcode == IrOpcode::TexSample) out_ir.used_tex_mask |= (1u << (op.tex_binding & 31u));
        if (op.opcode == IrOpcode::LoadAttr) out_ir.used_input_attr_mask |= (1u << (op.attr_location & 31u));
        if (op.opcode == IrOpcode::StoreAttr) out_ir.used_output_attr_mask |= (1u << (op.attr_location & 31u));
    }
    return GpuResult::Success;
}

} // namespace KartRuntime::Nvn::MaxwellSass
