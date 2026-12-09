// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <bit>
#include <cstddef>
#include <cstdint>
#if !defined(KART_NATIVE_BYTES_SCALAR) && (defined(__SSE2__) || defined(_M_X64))
#include <emmintrin.h>
#endif

namespace KartRuntime::NativeBytes {

// First differing byte, or first zero in a when stop_at_zero is true.
// Caller provides readable spans of exactly n bytes. Never read outside them.
// Returning an offset (rather than host libc's unspecified nonzero magnitude)
// lets the guest adapter preserve its existing exact unsigned-byte difference.
template <bool stop_at_zero>
[[nodiscard]] inline std::size_t FirstEvent(const std::uint8_t* a,
                                            const std::uint8_t* b,
                                            std::size_t n) noexcept {
    std::size_t i = 0;
#if !defined(KART_NATIVE_BYTES_SCALAR) && (defined(__SSE2__) || defined(_M_X64))
    for (; n - i >= 16; i += 16) {
        const auto x = _mm_loadu_si128(reinterpret_cast<const __m128i*>(a + i));
        const auto y = _mm_loadu_si128(reinterpret_cast<const __m128i*>(b + i));
        unsigned events = static_cast<unsigned>(~_mm_movemask_epi8(_mm_cmpeq_epi8(x, y))) & 0xffffu;
        if constexpr (stop_at_zero)
            events |= static_cast<unsigned>(_mm_movemask_epi8(_mm_cmpeq_epi8(x, _mm_setzero_si128())));
        if (events) return i + std::countr_zero(events);
    }
#endif
    for (; i < n; ++i)
        if (a[i] != b[i] || (stop_at_zero && a[i] == 0)) return i;
    return n;
}

} // namespace KartRuntime::NativeBytes
