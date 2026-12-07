# Experimental graphics startup / N100 (phase 17)
 
The graphics system and device init hooks are ABI6 **interpositions**. They
leave the original AOT implementations and all guest NVN slot resolution in
place; the existing NVN trace and host resolver hooks remain authoritative.
No claim of a full native replacement of the 90-call initialization is made.

* Baseline: unset KARTRECOMP_NATIVE_DEVICE_CONTEXT and KARTRECOMP_LOW_SPEC.
* Experimental bridge: KARTRECOMP_NATIVE_DEVICE_CONTEXT=1.
* N100 budgets: additionally KARTRECOMP_LOW_SPEC=1.
* Queue budget experiment: additionally KARTRECOMP_LOW_SPEC_QUEUE=1. The
  128 KiB command / 32 KiB control candidates are not certified against NVN
  minima or workload peaks. Keep this off for the first A/B runs.
* Set KARTRECOMP_NVN_TRACE=1 for a separate resolver/call trace; use identical
  settings in A/B. Do not infer a complete native NVN backend from the trace.

The derived constructor hook only writes an exact matching original config
from the validated GraphicsSystem callsite. A mismatch keeps the guest
configuration. The original code retains its page/allocator alignments.
Main pool 0x281000 -> 0x141000, scratch 512 -> 256 KiB, secondary multiplier
4096 -> 2048; resolution 1920x1080 -> 1280x720 for scalable surfaces. Queue
cuts are additional 160 KiB nominal. No change to the 16 MiB graphics heap.
Secondary savings depend on NVN queries; 55.6% fewer pixels is not 55.6%
less total RAM. No measured performance or physical N100 certification yet.

Validation required: exact NSO signature and hook-hit log; original vs
experimental boot, 3-lap race, peak RSS/VRAM, NVN errors, frame time,
presentation and command/pool exhaustion. Disable flags on regression.

## Presentation and internal render targets

The user-supplied NSO analysis identifies flagBD as the presentation image
count selector. With the N100 budget active, flagBD is cleared by default;
KARTRECOMP_LOW_SPEC_DOUBLE_BUFFER=0 retains the original triple buffering.
The existing nvnWindowInitialize log reports the actual image count.
One RGBA8 image is 7.91 MiB at 1920x1080 or 3.52 MiB at 1280x720, before
alignment, tiling, or other storage overhead.

Internal RT mode (720 or 540) is experimental and opt-in via
KARTRECOMP_LOW_SPEC_RT=720 or 540, in exclusive native NVN mode with both
the bridge and low-spec enabled. The five exact candidate BL signatures
identify three wrappers. The sizing function entry at main+0x680b2c
receives the descriptor in X0, saves it into X19, and computes stride at
0x680b68. The signature checks the prologue, MOV, LDRH, unique stride store
within the bounded window, BLR class and both builder-helper calls, plus
the X20 loads and setter call classes. A mismatch leaves effective mode zero.

The recognized wrapper LR opens a scope tied to the GuestContext register
array and stack pointer. A valid descriptor's two adjacent dimensions
are written together once at the sizing entry, before the original guest
stride/storage calculation. The builder helper at 0x680c04 is read-only;
it distinguishes the sizing call at 0x680b90 from initialization at
0x634aec. A bounded ledger retains the generation, dimensions, observed
sizing setters and storage word at descriptor+0x14 across wrapper return.
Only a matching initialization pass can tag the builder, and
nvnTextureInitialize consumes that builder tag once. A mismatched context,
builder, size or setter value does not publish provenance.
Ambiguous descriptor-address reuse is conservatively suppressed (a reduced
540p full target can resemble an original half target). The ledger is
bounded at 4096 descriptors and reset on hook installation; it does not
evict tombstones or guess cross-context lifetimes. This is not proof of
all title-specific descriptor lifetimes or exact intermediate call paths.

KARTRECOMP_LOW_SPEC_RT_TRACE=1 logs recognized wrapper, sizing-entry,
storage and helper observations. With no RT mode it is read-only.
Synthetic tests use supplied signature words, a synthetic BLR register
and stride-store placement, and simulated stride/storage and hooks. They
do not certify AOT hook delivery, real NVN sizing, descriptor layout beyond
the supplied offsets, actual pool savings or correct rendering in a race.

The four viewport/scissor handlers use per-command-buffer attachment
provenance. Mixed, unknown or nontrivial views disable scaling. Begin/end
recording and nested command calls invalidate the bound state. Full original
rectangles are transformed, already reduced full rectangles are untouched.
Partial rectangles are ambiguous and require
KARTRECOMP_LOW_SPEC_RT_PARTIAL_RECTS=1 for endpoint-based scaling.
No guest array pointers are modified; rect handling is native exclusive only.
Copy regions, temporal shader constants, viewport order before target binding,
and actual allocation savings still need title testing. No N100 certification.
