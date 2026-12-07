// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn/maxwell_sass_decoder.h: SM50 bitfield decoding,
// structured CFG recovery (forward if / backward loop), SPIR-V translation, and negative cases.
#include "../nvn/maxwell_sass_decoder.h"
#include "../nvn/spirv_translator.h"

#include <cassert>
#include <cstdio>
#include <vector>

using namespace KartRuntime::Nvn;
using namespace KartRuntime::Nvn::MaxwellSass;

namespace {

void TestSassBitfieldDecoding() {
    IrOp op;

    // SM50 FADD R3, R1, R2 (PT: pred=7 at [18:16]): op16=0x5C58, pred=7<<16, Rb=2<<20, Ra=1<<8, Rd=3
    const uint64_t fadd = (0x5C58ull << 48) | (7ull << 16) | (2ull << 20) | (1ull << 8) | 3ull;
    assert(DecodeSassInstruction(fadd, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::FAdd && op.pred == 7 && !op.pred_neg &&
           op.dst_reg == 3 && op.src0.reg == 1 && op.src1.reg == 2);

    // SM50 FFMA R5, R1, R2, R4 with @!P2 (pred=2, neg=1): Rc=4<<39, Rb=2<<20, pred_neg=1<<19, pred=2<<16, Ra=1<<8, Rd=5
    const uint64_t ffma = (0x5980ull << 48) | (4ull << 39) | (2ull << 20) | (1ull << 19) | (2ull << 16) | (1ull << 8) | 5ull;
    assert(DecodeSassInstruction(ffma, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::FFma && op.pred == 2 && op.pred_neg &&
           op.dst_reg == 5 && op.src0.reg == 1 && op.src1.reg == 2 && op.src2.reg == 4);

    // SM50 MOV32I R7, 0x3F800000 (op12=0x010): (0x010<<52) | (0x3F800000<<20) | (7<<16) | 7
    const uint64_t mov32i = (0x010ull << 52) | (0x3F800000ull << 20) | (7ull << 16) | 7ull;
    assert(DecodeSassInstruction(mov32i, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::Mov && op.dst_reg == 7 &&
           op.src0.kind == OperandKind::Imm32 && op.src0.imm == 0x3F800000u);

    // SM50 LDC R8, c[0x2][0x40] (slot=2<<34, off=0x40<<20, pred=7<<16, Rd=8)
    const uint64_t ldc = (0xEF90ull << 48) | (2ull << 34) | (0x40ull << 20) | (7ull << 16) | 8ull;
    assert(DecodeSassInstruction(ldc, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::LoadConst && op.dst_reg == 8 &&
           op.src0.cbuf_slot == 2 && op.src0.cbuf_offset == 0x40);

    // Unaligned LDC offset (6) rejected
    const uint64_t bad_ldc = (0xEF90ull << 48) | (2ull << 34) | (6ull << 20) | (7ull << 16) | 8ull;
    assert(DecodeSassInstruction(bad_ldc, op) == GpuResult::UnsupportedOperation);

    // Unknown SM50 opcode rejected
    assert(DecodeSassInstruction(0xDEAD000000070000ull, op) == GpuResult::UnsupportedOperation);
    std::printf("maxwell sass bitfield decoding: passed\n");
}

void TestSassCfgRecoveryAndSpirv() {
    // Fragment shader with:
    //   0: sched
    //   1: ALD R0, attr[0].x
    //   2: FSETP P0, GT, R0, RZ
    //   3: @P0 BRA +8 bytes (+1 inst -> skips inst 4, lands on inst 5)
    //   4: sched
    //   5: MOV32I R1, 0x3F800000
    //   6: AST attr[0].x, R1
    //   7: EXIT
    const uint64_t ald = (0xEFD0ull << 48) | (7ull << 16) | 0ull;
    const uint64_t fsetp = (0x5BB0ull << 48) | (static_cast<uint64_t>(CompareOp::Gt) << 43) | (7ull << 16) | (255ull << 8) | (0ull << 3);
    const uint64_t bra_fwd = (0xE240ull << 48) | (8ull << 20) | (0ull << 16); // @P0 BRA +1 inst
    const uint64_t mov32i = (0x010ull << 52) | (0x3F800000ull << 20) | (7ull << 16) | 1ull;
    const uint64_t ast = (0xEFF0ull << 48) | (7ull << 16) | (1ull << 8);
    const uint64_t exit_op = (0xE300ull << 48) | (7ull << 16);

    const std::vector<uint64_t> stream = {
        0ull, ald, fsetp, bra_fwd,
        0ull, mov32i, ast, exit_op,
    };

    ShaderProgramIr ir;
    assert(DecodeSassProgram(ShaderStage::Fragment, stream.data(), stream.size(), true, ir) == GpuResult::Success);

    SpirvTranslator translator;
    auto spv = translator.Translate(ir);
    assert(spv.status == GpuResult::Success && ValidateSpirvModule(spv.words));

    // Backward loop test:
    //   0: MOV32I R2, 0
    //   1: IADD R2, R2, R3
    //   2: ISETP P1, LT, R2, R4
    //   3: @P1 BRA -24 bytes (-3 insts -> jumps back to inst 1)
    //   4: EXIT
    const uint64_t init = (0x010ull << 52) | (0ull << 20) | (7ull << 16) | 2ull;
    const uint64_t iadd = (0x5C10ull << 48) | (7ull << 16) | (3ull << 20) | (2ull << 8) | 2ull;
    const uint64_t isetp = (0x5B50ull << 48) | (static_cast<uint64_t>(CompareOp::Lt) << 43) | (7ull << 16) | (4ull << 20) | (2ull << 8) | (1ull << 3);
    const uint32_t neg24 = static_cast<uint32_t>(-24) & 0xFFFFFFu;
    const uint64_t bra_back = (0xE240ull << 48) | (uint64_t{neg24} << 20) | (1ull << 16);

    const std::vector<uint64_t> loop_stream = {init, iadd, isetp, bra_back, exit_op};
    ShaderProgramIr loop_ir;
    assert(DecodeSassProgram(ShaderStage::Compute, loop_stream.data(), loop_stream.size(), false, loop_ir) == GpuResult::Success);
    auto loop_spv = translator.Translate(loop_ir);
    assert(loop_spv.status == GpuResult::Success && ValidateSpirvModule(loop_spv.words));

    // Out-of-bounds BRA rejected explicitly
    const uint64_t bad_bra = (0xE240ull << 48) | (0x1000ull << 20) | (7ull << 16);
    const std::vector<uint64_t> bad_stream = {bad_bra, exit_op};
    assert(DecodeSassProgram(ShaderStage::Vertex, bad_stream.data(), bad_stream.size(), false, ir) ==
           GpuResult::UnsupportedOperation);

    std::printf("maxwell sass CFG recovery & SPIR-V: passed\n");
}


void TestSassExtendedInstructionsAndSpirv() {
    // Compute shader exercising S2R (TidX, CtaIdX), SHL, LOP (AND), I2F, MUFU (RSQ), F2I, EXIT
    const uint64_t s2r_tid = (0xF0C0ull << 48) | (0x21ull << 20) | (7ull << 16) | 0ull; // R0 = TID.X
    const uint64_t s2r_cta = (0xF0C0ull << 48) | (0x25ull << 20) | (7ull << 16) | 1ull; // R1 = CTAID.X
    const uint64_t shl_op  = (0x5C80ull << 48) | (7ull << 16) | (1ull << 20) | (0ull << 8) | 2ull; // R2 = R0 << R1
    const uint64_t lop_and = (0x5C40ull << 48) | (0ull << 41) | (7ull << 16) | (1ull << 20) | (2ull << 8) | 3ull; // R3 = R2 & R1
    const uint64_t i2f_op  = (0x5CC0ull << 48) | (7ull << 16) | (3ull << 20) | 4ull; // R4 = float(R3)
    const uint64_t rsq_op  = (0x5080ull << 48) | (static_cast<uint64_t>(MufuOp::Rsq) << 20) | (7ull << 16) | (4ull << 8) | 5ull;
    const uint64_t f2i_op  = (0x5CB0ull << 48) | (7ull << 16) | (5ull << 20) | 6ull; // R6 = int(R5)
    const uint64_t exit_op = (0xE300ull << 48) | (7ull << 16);

    const std::vector<uint64_t> stream = {s2r_tid, s2r_cta, shl_op, lop_and, i2f_op, rsq_op, f2i_op, exit_op};
    ShaderProgramIr ir;
    assert(DecodeSassProgram(ShaderStage::Compute, stream.data(), stream.size(), false, ir) == GpuResult::Success);

    SpirvTranslator translator;
    auto spv = translator.Translate(ir);
    assert(spv.status == GpuResult::Success && ValidateSpirvModule(spv.words));

    // S2R must be rejected in Fragment stage
    assert(DecodeSassProgram(ShaderStage::Fragment, stream.data(), stream.size(), false, ir) == GpuResult::Success);
    assert(translator.Translate(ir).status == GpuResult::UnsupportedOperation);

    std::printf("maxwell sass extended ops (S2R/MUFU/LOP/SHL/F2I/I2F) -> SPIR-V: passed (%zu words)\n", spv.words.size());
}

} // namespace

int main() {
    TestSassBitfieldDecoding();
    TestSassCfgRecoveryAndSpirv();
    TestSassExtendedInstructionsAndSpirv();
    std::printf("nvn_sass_decoder: all tests passed\n");
    return 0;
}
