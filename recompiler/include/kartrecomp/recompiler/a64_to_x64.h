// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>
#include <string>
#include <vector>

namespace KartRecomp::Recompiler {

// Architectural state used by this first, deliberately narrow translator slice.
// X0..X30 occupy the first 31 64-bit slots. SP/XZR and SIMD state are not supported yet.
struct GuestState {
    std::uint64_t x[31]{};
};

struct TranslationError {
    std::size_t instruction_index = 0;
    std::uint32_t instruction = 0;
    std::string message;
};

struct TranslationResult {
    // System V x86-64 function: void translated_block(GuestState* state).
    // The caller owns the buffer and must arrange executable permissions only
    // when it is ready to execute the completed, linked image.
    std::vector<std::uint8_t> code;
    std::optional<TranslationError> error;
    std::size_t instruction_count = 0;

    [[nodiscard]] bool Ok() const noexcept { return !error.has_value(); }
};

// Translate one already-decoded-in-memory AArch64 basic block to x86-64 machine
// code. Branches must resolve to instruction boundaries inside this block.
// No runtime dispatcher, guest instruction interpreter, or JIT fallback exists.
// This prototype is not yet used by the game exporter or engine.
[[nodiscard]] TranslationResultTranslateBasicBlock(std::span<const std::uint32_t> instructions,
                                                      std::uint64_t guest_pc);

} // namespace KartRecomp::Recompiler
