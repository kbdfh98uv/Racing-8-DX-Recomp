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

KARTRECOMP_LOW_SPEC_RT_TRACE=1 records up to 128 full-HD Size2D callsites.
KARTRECOMP_LOW_SPEC_RT=720 or =540 enables an additional experiment with both
KARTRECOMP_NATIVE_DEVICE_CONTEXT=1 and KARTRECOMP_LOW_SPEC=1. It changes
actual guest NVN setter arguments, not merely host descriptors, only at the
listed GBuffer/PrevFrameBuffer dimension addresses if the live caller is a
BLR and the tracked builder is unbound, 2D, single-level and non-MSAA.
No match means no change. This is intentionally not a blanket texture resize.
The supplied offsets describe dimension sites; the original NSO instructions
and whether these are direct Size2D callsites are not independently available.
If no eligible call is observed, use the trace to locate the true callsites
and dimension producers. Existing storage sizing/alignment is left to NVN;
preallocated upstream pools might not shrink. Bloom, shadow maps, UI/fonts,
and other sites are not selected. No automatic scaling of viewport/scissor,
copy extents, shader constants or temporal history is asserted; verify these
before treating the experimental flag as safe for production. The default
internal render target mode is off. No real title or N100 savings certified.
