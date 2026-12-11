// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <bit>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <memory>
#include <new>
#include "reservation_journal.h"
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
    if constexpr (!stop_at_zero) {
        if (n >= 64) {
            // Many comparisons differ in the first few bytes. Keep two short
            // early-exit probes before pairing vectors in the long-prefix path.
            for (; i < 32; i += 16) {
                const auto x = _mm_loadu_si128(reinterpret_cast<const __m128i*>(a + i));
                const auto y = _mm_loadu_si128(reinterpret_cast<const __m128i*>(b + i));
                const auto mask = static_cast<unsigned>(_mm_movemask_epi8(_mm_cmpeq_epi8(x, y)));
                if (mask != 0xffffu) return i + std::countr_one(mask);
            }
            for (; n - i >= 32; i += 32) {
                const auto ax = _mm_loadu_si128(reinterpret_cast<const __m128i*>(a + i));
                const auto bx = _mm_loadu_si128(reinterpret_cast<const __m128i*>(b + i));
                const auto ay = _mm_loadu_si128(reinterpret_cast<const __m128i*>(a + i + 16));
                const auto by = _mm_loadu_si128(reinterpret_cast<const __m128i*>(b + i + 16));
                const auto lo = _mm_cmpeq_epi8(ax, bx);
                const auto hi = _mm_cmpeq_epi8(ay, by);
                if (_mm_movemask_epi8(_mm_and_si128(lo, hi)) != 0xffff) {
                    const auto mask = static_cast<unsigned>(_mm_movemask_epi8(lo));
                    if (mask != 0xffffu) return i + std::countr_one(mask);
                    return i + 16 + std::countr_one(static_cast<unsigned>(_mm_movemask_epi8(hi)));
                }
            }
        }
    }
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

// These helpers only handle operations contained within a single mapped
// page per operand. The caller retains its ordinary fragmented/large path.
enum class PageResult { Done, Fragmented, Invalid };
constexpr std::uint64_t PageSize = 4096;
constexpr std::uint64_t PageRemaining(std::uint64_t address) noexcept {
    return PageSize - (address & (PageSize - 1));
}
constexpr bool ValidRange(std::uint64_t address, std::uint64_t length) noexcept {
    return length <= ~std::uint64_t{0} - address;
}

template <class Page>
[[nodiscard]] inline PageResult CopySinglePage(Page&& page, std::uint64_t dst,
                                                std::uint64_t src, std::uint64_t n) {
    if (!n) return PageResult::Done;
    if (!ValidRange(dst,n) || !ValidRange(src,n)) return PageResult::Invalid;
    if (n > PageRemaining(dst) || n > PageRemaining(src)) return PageResult::Fragmented;
    auto* d = page(dst);
    const auto* s = page(src);
    if (!d || !s) return PageResult::Invalid;
    auto journal=ReservationJournal::Process().Acquire();
    std::memmove(d,s,static_cast<std::size_t>(n));
    journal.RecordWrite(d,static_cast<std::size_t>(n));
    return PageResult::Done;
}

template <class Page>
[[nodiscard]] inline PageResult FillSinglePage(Page&& page, std::uint64_t dst,
                                                int value, std::uint64_t n) {
    if (!n) return PageResult::Done;
    if (!ValidRange(dst,n)) return PageResult::Invalid;
    if (n > PageRemaining(dst)) return PageResult::Fragmented;
    auto* d = page(dst);
    if (!d) return PageResult::Invalid;
    auto journal=ReservationJournal::Process().Acquire();
    std::memset(d,value,static_cast<std::size_t>(n));
    journal.RecordWrite(d,static_cast<std::size_t>(n));
    return PageResult::Done;
}

namespace Detail {
constexpr std::size_t SnapshotStackLimit = 512;

// Keep the scratch stack frame out of large copies.
template <class Read, class Write>
#if defined(_MSC_VER)
__declspec(noinline)
#elif defined(__GNUC__) || defined(__clang__)
[[gnu::noinline]]
#endif
inline bool CopySmallSnapshot(std::size_t n, Read& read, Write& write) {
    std::uint8_t scratch[SnapshotStackLimit];
    if (!read(scratch, n)) return false;
    write(scratch, n);
    return true;
}
} // namespace Detail

// Read the entire source into uninitialized scratch storage before
// touching the destination. Preserve the existing snapshot semantics for
// fragmented and aliased mappings, without zeroing bytes about to be written.
// The read callback must initialize all n bytes and report success; no write
// is allowed on allocation or read failure.
template <class Read, class Write>
[[nodiscard]] inline bool CopySnapshot(std::size_t n, Read&& read, Write&& write) {
    if (!n) return true;
    if (n > static_cast<std::size_t>(PTRDIFF_MAX)) return false;
    // Overlaps straddling a page can be small. Avoid the allocator for
    // those copies without retaining a per-thread buffer.
    if (n <= Detail::SnapshotStackLimit) return Detail::CopySmallSnapshot(n, read, write);
    std::unique_ptr<std::uint8_t[]> scratch;
    try {
        scratch = std::make_unique_for_overwrite<std::uint8_t[]>(n);
    } catch (const std::bad_alloc&) {
        return false;
    }
    if (!read(scratch.get(), n)) return false;
    write(scratch.get(), n);
    return true;
}

} // namespace KartRuntime::NativeBytes
