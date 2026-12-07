// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/nvn/maxwell_shader_ir.h and spirv_translator.h (Phase 14 components 6 & 7).
#include "../nvn/maxwell_shader_ir.h"
#include "../nvn/spirv_translator.h"

#include <cassert>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

using namespace KartRuntime::Nvn;

namespace {

bool ContainsOpcode(const std::vector<uint32_t>& words, uint16_t target_op) {
    size_t i = 5;
    while (i < words.size()) {
        const uint16_t wc = static_cast<uint16_t>(words[i] >> 16);
        const uint16_t op = static_cast<uint16_t>(words[i] & 0xFFFFu);
        if (op == target_op) return true;
        i += wc;
    }
    return false;
}

void MaybeDumpSpirv(const char* dump_dir, const char* name, const std::vector<uint32_t>& words) {
    if (!dump_dir) return;
    std::filesystem::create_directories(dump_dir);
    const std::string path = std::string(dump_dir) + "/" + name;
    std::ofstream out(path, std::ios::binary);
    assert(out.good());
    out.write(reinterpret_cast<const char*>(words.data()), static_cast<std::streamsize>(words.size() * sizeof(uint32_t)));
    assert(out.good());
}

void TestIndependentRawMaxwellFixtures() {
    // Raw 64-bit hex encodings verified independently against bit layout:
    // [63:52 op12][51 pred_neg][50:48 pred][47:32 imm16][31:24 src2][23:16 src1][15:8 src0][7:0 dst]
    IrOp op;

    // 0x5C5 (FADD), pred=7 (PT), pred_neg=0, imm=0, src2=0, src1=R2, src0=R1, dst=R3 -> 0x5C57000000020103
    assert(MaxwellDecoder::DecodeInstruction(0x5C57000000020103ull, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::FAdd && op.pred == 7 && !op.pred_neg && op.dst_reg == 3 &&
           op.src0.reg == 1 && op.src1.reg == 2);

    // 0x598 (FFMA), pred=2, pred_neg=1 -> top nibble 0x598A, imm=0, src2=R4, src1=R2, src0=R1, dst=R5 -> 0x598A000004020105
    assert(MaxwellDecoder::DecodeInstruction(0x598A000004020105ull, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::FFma && op.pred == 2 && op.pred_neg && op.dst_reg == 5 &&
           op.src0.reg == 1 && op.src1.reg == 2 && op.src2.reg == 4);

    // 0xEF9 (LDC), pred=7, imm16=0x0040 (offset 64), src1=0x03 (slot 3), dst=R8 -> 0xEF97004000030008
    assert(MaxwellDecoder::DecodeInstruction(0xEF97004000030008ull, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::LoadConst && op.dst_reg == 8 && op.src0.kind == OperandKind::ConstBuf &&
           op.src0.cbuf_slot == 3 && op.src0.cbuf_offset == 64);

    // 0xDEB (TEX), pred=7, imm16=0x0002 (binding 2), src1=R11 (v), src0=R10 (u), dst=R2 -> 0xDEB70002000B0A02
    assert(MaxwellDecoder::DecodeInstruction(0xDEB70002000B0A02ull, op) == GpuResult::Success);
    assert(op.opcode == IrOpcode::TexSample && op.tex_binding == 2 && op.dst_reg == 2 &&
           op.src0.reg == 10 && op.src1.reg == 11);

    std::printf("maxwell independent raw hex fixtures: passed\n");
}

void TestVertexShaderDecodeAndSpirv(const char* dump_dir) {
    using namespace MaxwellDecoder;
    const std::vector<uint64_t> stream = {
        0x0000000000000000ull, // sched word 0
        Encode(OpAld, 0, 0, 0, 0),                 // ALD R0, attr[0].x
        Encode(OpLdc, 1, 0, 0, 16),                // LDC R1, c[0][16]
        Encode(OpFMul, 2, 0, 1),                   // FMUL R2, R0, R1
        0x0000000000000000ull, // sched word 1
        Encode(OpFFma, 3, 2, 1),                   // FFMA R3, R2, R1, R0
        Encode(OpAst, 0, 3, 0, (1 << 2) | 0),      // AST attr[1].x, R3
        Encode(OpExit, 0, 0, 0),                   // EXIT
    };

    ShaderProgramIr ir;
    assert(DecodeProgram(ShaderStage::Vertex, stream.data(), stream.size(), true, ir) == GpuResult::Success);
    assert(ir.stage == ShaderStage::Vertex);
    assert(ir.ops.size() == 6);

    SpirvTranslator translator;
    auto res = translator.Translate(ir);
    assert(res.status == GpuResult::Success);
    assert(ValidateSpirvModule(res.words));
    assert(ContainsOpcode(res.words, SpirvSpec::OpEntryPoint));
    assert(ContainsOpcode(res.words, SpirvSpec::OpFMul));
    assert(ContainsOpcode(res.words, SpirvSpec::OpExtInst));
    assert(ContainsOpcode(res.words, SpirvSpec::OpAccessChain));
    assert(ContainsOpcode(res.words, SpirvSpec::OpReturn));
    MaybeDumpSpirv(dump_dir, "vertex.spv", res.words);
    std::printf("maxwell vertex shader -> spirv: passed (%zu words)\n", res.words.size());
}

void TestFragmentShaderPredicatesTexAndKill(const char* dump_dir) {
    using namespace MaxwellDecoder;
    // Regression 1: TEX targets R2 where R3, R4, R5 are never referenced elsewhere (all 4 must be predeclared).
    // Regression 2: Predicated @P0 KILL must emit OpSelectionMerge before OpBranchConditional.
    const std::vector<uint64_t> stream = {
        Encode(OpAld, 0, 0, 0, 0),                         // R0 = uv.x
        Encode(OpAld, 1, 0, 0, 1),                         // R1 = uv.y
        Encode(OpTex, 2, 0, 1, 0),                         // TEX R2..R5, tex[0], (R0, R1)
        Encode(OpFSetP, 0, 2, 255, static_cast<uint16_t>(CompareOp::Lt)), // P0 = (R2 < 0)
        Encode(OpKill, 0, 0, 0, 0, 0, false),              // @P0 KILL
        Encode(OpSel, 6, 2, 5, 0),                         // SEL R6, R2, R5, P0
        Encode(OpAst, 0, 6, 0, 0),                         // AST out[0].x, R6
        Encode(OpExit, 0, 0, 0),
    };

    ShaderProgramIr ir;
    assert(DecodeProgram(ShaderStage::Fragment, stream.data(), stream.size(), false, ir) == GpuResult::Success);

    SpirvTranslator translator;
    auto res = translator.Translate(ir);
    assert(res.status == GpuResult::Success);
    assert(ValidateSpirvModule(res.words));
    assert(ContainsOpcode(res.words, SpirvSpec::OpSelectionMerge));
    assert(ContainsOpcode(res.words, SpirvSpec::OpImageSampleImplicitLod));
    assert(ContainsOpcode(res.words, SpirvSpec::OpKill));
    MaybeDumpSpirv(dump_dir, "fragment.spv", res.words);
    std::printf("maxwell fragment shader -> spirv: passed (%zu words)\n", res.words.size());
}

void TestShaderTranslationDefectRegressions(const char* dump_dir) {
    using namespace MaxwellDecoder;
    SpirvTranslator translator;

    // Regression 3: IrOpcode::Branch must be explicitly rejected (both decoder and translator).
    {
        const uint64_t bra = Encode(OpBra, 0, 0, 0, 4);
        ShaderProgramIr ir;
        assert(DecodeProgram(ShaderStage::Vertex, &bra, 1, false, ir) == GpuResult::UnsupportedOperation);

        ShaderProgramIr direct_ir;
        direct_ir.stage = ShaderStage::Vertex;
        IrOp bra_op; bra_op.opcode = IrOpcode::Branch; bra_op.branch_target = 1; direct_ir.ops.push_back(bra_op);
        assert(translator.Translate(direct_ir).status == GpuResult::UnsupportedOperation);
    }

    // Regression 4: Constant-buffer offset >= 1024 (or unaligned) must be rejected, not wrapped modulo UboArrayElements.
    {
        ShaderProgramIr ir;
        ir.stage = ShaderStage::Vertex;
        IrOp lc; lc.opcode = IrOpcode::LoadConst; lc.dst_reg = 0; lc.src0 = IrOperand::Cbuf(0, 1024); ir.ops.push_back(lc);
        IrOp ex; ex.opcode = IrOpcode::Exit; ir.ops.push_back(ex);
        assert(translator.Translate(ir).status == GpuResult::UnsupportedOperation);

        ir.ops[0].src0 = IrOperand::Cbuf(0, 6); // unaligned
        assert(translator.Translate(ir).status == GpuResult::UnsupportedOperation);
    }

    // Regression 5: Negated PT (@!PT) must be treated as statically false (never terminates or emits).
    {
        const std::vector<uint64_t> stream = {
            Encode(OpExit, 0, 0, 0, 0, 7, true), // @!PT EXIT (dead!)
            Encode(OpMov, 0, 0, 0, 42),          // R0 = 42 (must still execute!)
            Encode(OpAst, 0, 0, 0, 0),           // AST out[0].x, R0
            Encode(OpExit, 0, 0, 0, 0, 7, false),
        };
        ShaderProgramIr ir;
        assert(DecodeProgram(ShaderStage::Vertex, stream.data(), stream.size(), false, ir) == GpuResult::Success);
        assert(ir.ops.size() == 4); // did NOT stop at @!PT EXIT
        auto res = translator.Translate(ir);
        assert(res.status == GpuResult::Success);
        assert(ValidateSpirvModule(res.words));
        MaybeDumpSpirv(dump_dir, "neg_pt.spv", res.words);
    }

    // Regression 6: Compute stage must reject Kill and LoadAttr/StoreAttr.
    {
        const uint64_t kill_inst = Encode(OpKill, 0, 0, 0);
        ShaderProgramIr ir;
        assert(DecodeProgram(ShaderStage::Compute, &kill_inst, 1, false, ir) == GpuResult::UnsupportedOperation);

        ShaderProgramIr direct_compute;
        direct_compute.stage = ShaderStage::Compute;
        IrOp k; k.opcode = IrOpcode::Kill; direct_compute.ops.push_back(k);
        assert(translator.Translate(direct_compute).status == GpuResult::UnsupportedOperation);

        IrOp la; la.opcode = IrOpcode::LoadAttr; la.dst_reg = 0; la.attr_location = 0; direct_compute.ops[0] = la;
        assert(translator.Translate(direct_compute).status == GpuResult::UnsupportedOperation);
    }

    // Regression 7: ValidateSpirvModule must reject malformed instructions, missing OpSelectionMerge, and post-return ops.
    {
        // Bad magic
        assert(!ValidateSpirvModule({0x12345678u, SpirvSpec::Version13, 0, 10, 0}));
        // Valid header + minimal structure, then corrupt OpStore with id 0
        ShaderProgramIr ir;
        ir.stage = ShaderStage::Vertex;
        IrOp mv; mv.opcode = IrOpcode::Mov; mv.dst_reg = 0; mv.src0 = IrOperand::Imm(1); ir.ops.push_back(mv);
        IrOp ex; ex.opcode = IrOpcode::Exit; ir.ops.push_back(ex);
        auto valid = translator.Translate(ir);
        assert(valid.status == GpuResult::Success && ValidateSpirvModule(valid.words));

        // Corrupt: insert an instruction after OpReturn before OpFunctionEnd
        auto post_ret = valid.words;
        assert((post_ret[post_ret.size() - 2] & 0xFFFFu) == SpirvSpec::OpReturn);
        post_ret.insert(post_ret.end() - 1, (uint32_t{1} << 16) | SpirvSpec::OpReturn);
        assert(!ValidateSpirvModule(post_ret));

        // Corrupt: OpStore with target ID 0
        auto bad_store = valid.words;
        size_t idx = 5;
        bool corrupted = false;
        while (idx < bad_store.size()) {
            const uint16_t wc = static_cast<uint16_t>(bad_store[idx] >> 16);
            const uint16_t op = static_cast<uint16_t>(bad_store[idx] & 0xFFFFu);
            if (op == SpirvSpec::OpStore) {
                bad_store[idx + 1] = 0; // invalid ID 0
                corrupted = true;
                break;
            }
            idx += wc;
        }
        assert(corrupted && !ValidateSpirvModule(bad_store));
    }

    std::printf("maxwell shader translation defect regressions: passed\n");
}

void TestDecoderNegativeCases() {
    using namespace MaxwellDecoder;
    ShaderProgramIr ir;
    assert(DecodeProgram(ShaderStage::Vertex, nullptr, 0, false, ir) == GpuResult::InvalidArgument);
    const uint64_t bad_op = Encode(0xAAA, 0, 0, 0);
    assert(DecodeProgram(ShaderStage::Vertex, &bad_op, 1, false, ir) == GpuResult::UnsupportedOperation);
    const uint64_t nop = Encode(OpNop, 0, 0, 0);
    assert(DecodeProgram(ShaderStage::Geometry, &nop, 1, false, ir) == GpuResult::UnsupportedOperation);
    std::vector<uint64_t> huge(ShaderProgramIr::MaxInstructions + 1, nop);
    assert(DecodeProgram(ShaderStage::Vertex, huge.data(), huge.size(), false, ir) == GpuResult::ResourceLimitReached);
    std::printf("maxwell decoder negative cases: passed\n");
}


void TestAdversarialShaderRegressions(const char* dump_dir) {
    using namespace MaxwellDecoder;
    SpirvTranslator translator;

    // Regression 6: Raw Maxwell LDC offset 6 must NOT be silently rounded down to 4.
    {
        // OpLdc (0xEF9), pred=7, imm16=6, src1=0, src0=0, dst=R1 -> 0xEF97000600000001
        IrOp op;
        assert(DecodeInstruction(0xEF97000600000001ull, op) == GpuResult::UnsupportedOperation);
        const uint64_t raw_ldc6 = 0xEF97000600000001ull;
        ShaderProgramIr ir;
        assert(DecodeProgram(ShaderStage::Vertex, &raw_ldc6, 1, false, ir) == GpuResult::UnsupportedOperation);
    }

    // Regression 7: Compute-stage texture sampling must emit OpImageSampleExplicitLod (valid in Compute), NOT ImplicitLod.
    {
        const std::vector<uint64_t> stream = {
            Encode(OpMov, 0, 0, 0, 0),
            Encode(OpMov, 1, 0, 0, 0),
            Encode(OpTex, 2, 0, 1, 0),
            Encode(OpExit, 0, 0, 0),
        };
        ShaderProgramIr ir;
        assert(DecodeProgram(ShaderStage::Compute, stream.data(), stream.size(), false, ir) == GpuResult::Success);
        auto res = translator.Translate(ir);
        assert(res.status == GpuResult::Success);
        assert(ValidateSpirvModule(res.words));
        assert(!ContainsOpcode(res.words, SpirvSpec::OpImageSampleImplicitLod));
        assert(ContainsOpcode(res.words, SpirvSpec::OpImageSampleExplicitLod));
        MaybeDumpSpirv(dump_dir, "compute_tex.spv", res.words);
    }

    // Regression 8: SpirvTranslator must reject direct IR exceeding MaxInstructions.
    {
        ShaderProgramIr huge_ir;
        huge_ir.stage = ShaderStage::Vertex;
        IrOp nop_op;
        nop_op.opcode = IrOpcode::Nop;
        huge_ir.ops.assign(ShaderProgramIr::MaxInstructions + 1, nop_op);
        assert(translator.Translate(huge_ir).status == GpuResult::ResourceLimitReached);
    }

    std::printf("nvn adversarial shader regressions: passed\n");
}


void TestStructuredCfgLowering(const char* dump_dir) {
    SpirvTranslator translator;

    // Structured If/Else + Loop -> valid SPIR-V with OpSelectionMerge & OpLoopMerge
    {
        ShaderProgramIr ir;
        ir.stage = ShaderStage::Fragment;

        IrOp ld; ld.opcode = IrOpcode::LoadAttr; ld.dst_reg = 0; ld.attr_location = 0;
        IrOp cmp; cmp.opcode = IrOpcode::FSetP; cmp.dst_pred = 0; cmp.cmp = CompareOp::Gt;
        cmp.src0 = IrOperand::Reg(0); cmp.src1 = IrOperand::Zero();

        IrOp ifs; ifs.opcode = IrOpcode::IfStart; ifs.pred = 0;
        IrOp m1; m1.opcode = IrOpcode::Mov; m1.dst_reg = 1; m1.src0 = IrOperand::Imm(0x3F800000u);
        IrOp el; el.opcode = IrOpcode::Else;
        IrOp m2; m2.opcode = IrOpcode::Mov; m2.dst_reg = 1; m2.src0 = IrOperand::Imm(0);
        IrOp eif; eif.opcode = IrOpcode::EndIf;

        IrOp ls; ls.opcode = IrOpcode::LoopStart;
        IrOp add; add.opcode = IrOpcode::IAdd; add.dst_reg = 2; add.src0 = IrOperand::Reg(2); add.src1 = IrOperand::Imm(1);
        IrOp lcmp; lcmp.opcode = IrOpcode::ISetP; lcmp.dst_pred = 1; lcmp.cmp = CompareOp::Lt;
        lcmp.src0 = IrOperand::Reg(2); lcmp.src1 = IrOperand::Imm(4);
        IrOp le; le.opcode = IrOpcode::LoopEnd; le.pred = 1;

        IrOp st; st.opcode = IrOpcode::StoreAttr; st.attr_location = 0; st.src0 = IrOperand::Reg(1);
        IrOp ex; ex.opcode = IrOpcode::Exit;

        ir.ops = {ld, cmp, ifs, m1, el, m2, eif, ls, add, lcmp, le, st, ex};
        auto res = translator.Translate(ir);
        assert(res.status == GpuResult::Success);
        assert(ValidateSpirvModule(res.words));
        assert(ContainsOpcode(res.words, SpirvSpec::OpSelectionMerge));
        assert(ContainsOpcode(res.words, SpirvSpec::OpLoopMerge));
        MaybeDumpSpirv(dump_dir, "structured_cfg.spv", res.words);
    }

    // Unbalanced IfStart without EndIf must fail with InvalidArgument
    {
        ShaderProgramIr bad;
        bad.stage = ShaderStage::Vertex;
        IrOp ifs; ifs.opcode = IrOpcode::IfStart; ifs.pred = 0;
        IrOp ex; ex.opcode = IrOpcode::Exit;
        bad.ops = {ifs, ex};
        assert(translator.Translate(bad).status == GpuResult::InvalidArgument);
    }

    std::printf("maxwell structured CFG lowering: passed\n");
}

} // namespace

int main(int argc, char** argv) {
    const char* dump_dir = nullptr;
    if (argc == 3 && std::strcmp(argv[1], "--dump-spirv") == 0) {
        dump_dir = argv[2];
    }
    TestIndependentRawMaxwellFixtures();
    TestVertexShaderDecodeAndSpirv(dump_dir);
    TestFragmentShaderPredicatesTexAndKill(dump_dir);
    TestShaderTranslationDefectRegressions(dump_dir);
    TestDecoderNegativeCases();
    TestAdversarialShaderRegressions(dump_dir);
    TestStructuredCfgLowering(dump_dir);
    std::printf("nvn_shader_spirv: all tests passed\n");
    return 0;
}
