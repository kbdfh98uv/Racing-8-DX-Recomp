# N100 native execution fast paths (2026-12-09)

Implemented on the active branch at the user's direction. The independent
CFG coverage gate remains open; no phase or commercial-title acceptance is
closed by these optimizations.

## Evidence from private ExeFS

The MAIN direct-call inventory contains 3,708 sites calling memcpy, 1,346
calling memset, 121 calling memcmp, and 109 calling strcmp. These are static
sites, not measured dynamic frequency. Existing SDK profiling in
NATIVE_ENGINE.md independently identified these libc functions as hot.
The original NSOs, generated C, private maps and raw reports remain local.

## Implementation

- Production AotDispatch: a fixed two-decision predecessor selection for
  four sorted module ranges, followed by the existing exact range and
  index/callback checks. Other module counts keep the previous search.
- Production native libc patch 0055: two page lookups for a single-page
  copy, one for a fill, zero allocation for these cases; overlapping virtual
  ranges within a page use memmove. Invalid ranges fail closed and fragmented
  copies retain the old path. Large zero-fill punching remains unchanged.
  SSE2 compares 16 bytes per iteration while retaining the exact first
  differing unsigned byte or first zero and never reading past the span.
- Independent emitter: immutable 4 KiB page windows narrow the compact
  native run search; 16-bit indices when possible, otherwise 32-bit.
  Sparse and small layouts retain the original lookup; missing entries
  remain missing. The N100 native chain can follow already proven direct
  edges across skipped inline words, bounded to 64 reached instructions
  and 8 KiB of address span. No new roots, indirect target assumptions,
  interpreter or JIT.

## Local evidence (isolated component measurements)

Host AMD EPYC 9V74, not an N100. A private lightweight direct-edge scan of
the original module text seeded from FDE starts (not the official strict
CFG; unknown instructions conservatively treated as fallthrough) provided
a run-table layout for lookup microbenchmarks. It selected 1,582 runs in
MAIN; 2,902 windows consume 11,608 bytes. 115,820 sampled/boundary queries
matched the old lookup; exhaustive byte-PC testing across the MAIN text
plus 8 KiB also matched. Five alternating runs on a million uniform
aligned queries gave medians of 42.568 and 7.040 ns per isolated lookup,
not a full guest CPU measurement. The SDK and subsdk0 proxy layouts used
4,156 and 3,116 additional bytes; mean search comparisons fell by 82.67%
and 84.15%. RTLD kept the old lookup.

Four-module range selection alone in a separate synthetic benchmark
using the four private analysis ranges: median 12.159 to 6.159 ns with
uniform destinations, 4.186 to 2.979 ns with an 85% MAIN/15% SDK mix.
A mirrored local dispatcher harness checked 20,561 PC values including
gaps, alignment, indexed hits, holes and callback fallback under ASan/UBSan.

The local byte helper harness passed 280,658 span cases in both SSE2 and
forced-scalar builds under ASan/UBSan, and 40,000 randomized copy/fill
checks plus invalid and overflowing inputs. An isolated equal-buffer
256-byte scan median fell from 85.01 to 9.44 ns; 64-byte from 21.93 to
3.87 ns. Synthetic data, not actual game frames. The new patch was
constructed and context-checked against the native_libc source in patch
0002. Full patched-engine compilation and final-revision CI still required.

No claim of exact Nintendo SDK replacement, full CFG closure, N100 FPS,
game boot, peak runtime RSS, or final maximum performance. The native
libc changes preserve the previous hook contract, not a new proof of all
SDK semantics. The existing multi-page path and strict AOT checks stay.
