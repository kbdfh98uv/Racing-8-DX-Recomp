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

Internal RT mode (720 or 540) now uses the five supplied callers of
main+0x680c04, not presentation SetSize2D. The runtime signature requires
each BL to target the helper, two direct LDRH W1 loads from descriptor
offsets 8 and 10 into the respective setter calls, and a MOV from an
argument register into their shared preserved base register.
A mismatch does not modify guest memory. TRACE=1 logs signature status
and recognized descriptor extents; no original instruction dump was supplied.
Only native exclusive mode with the experimental bridge and low-spec enabled
can modify descriptors. Half-size targets scale by the same ratio (960x540
to 640x360 or 480x270). Probes 128x128 are never selected. A scoped record
correlates both setters; only successfully initialized, decoded matching
2D textures are tagged. The original NVN sizing/alignment is unchanged.
A descriptor changed at helper entry cannot shrink a pool allocated before
that entry; actual allocation order and size need a title trace. Pool bytes
are logged, not represented as individual texture storage size.

The four viewport/scissor handlers use per-command-buffer attachment
provenance. Mixed, unknown or nontrivial views disable scaling. Begin/end
recording and nested command calls invalidate the bound state. Full original
rectangles are transformed, already reduced full rectangles are untouched.
Partial rectangles are ambiguous and require
KARTRECOMP_LOW_SPEC_RT_PARTIAL_RECTS=1 for endpoint-based scaling.
No guest array pointers are modified; rect handling is native exclusive only.
Copy regions, temporal shader constants, viewport order before target binding,
and actual allocation savings still need title testing. No N100 certification.
