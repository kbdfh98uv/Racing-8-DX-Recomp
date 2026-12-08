# Legacy N100 renderer experiment B — bounded effects and frame pacing

> Historical label: Phase 18B. This is preliminary phases 15–17 evidence, not canonical phase 18. See [active roadmap](ULTIMATE_N100_ROADMAP.md). Remaining experiments are frozen until their phase is active.
Minimum / Medium / Original is saved in the launcher. Minimum and Medium reduce the existing identified 480x272 five-mip bloom target's linear scale by 0.5 / 0.75 relative to the renderer scale, with a floor preserving all five levels. Original leaves the bloom scale unchanged. The guard excludes other shapes, depth/compressed images, multisampled or layered targets. This is a pixel-work reduction, not a reduction in the number of guest passes. Visual validation is required because shader rescaling and sampling may differ by pass. No tone-map, geometry, HUD or guest draw is dropped.

KARTRECOMP_LOW_SPEC_PARTICLES is populated with 0.35 / 0.65 / 1.0 and can be overridden, but is not yet consumed by game emitters: no verified secondary particle classifier or radial blur program signature was established. Do not use these preferences as proof of pruning. To collect evidence, set KARTRECOMP_LOW_SPEC_EFFECT_TRACE_FRAME to a nonzero render frame number. The bounded 4096-row trace reports shader code hash, render target, mip, depth, blend and draw arguments; compare normal, purple boost, star and bullet frames. Trace is off by default.

Low-spec defaults to the existing independent image-initialization barrier batching and exact push descriptor reuse, with explicit 0 opt-outs. No barrier is moved across a draw, no live attachment transitions are combined, no command pool is shared across threads. The launcher's existing pipeline jobs use up to three participants and texture jobs two; snapshot and upload pools each default to one helper (explicit env overrides preserved). Secondary command recording is not implemented because the renderer has mutable persistent draw state, image ownership and descriptor/upload ring dependencies. No new queue submission or synchronization shortcut is introduced.

For the Linux CLI kit, `./run.sh play-direct-low-spec "$APPDIR" "$PROFILE"`
selects the same checksum-verified engine route as `play-direct` and
explicitly enables low-spec and native device context for that process.
Plain `play-direct` and its baseline retain their previous behavior. The
new mode rejects a conflicting `launch.env` rather than changing the file.
Explicit RT and effects preferences still apply.

The run script no longer forces a minimum GPU clock on --tune; the default keeps kernel DVFS. Set KARTRECOMP_N100_GPU_MIN_MHZ=600 explicitly if thermal and power telemetry support it. No change to the 540p RT default. CPU performance governor remains optional. A/B physical testing and full engine CI are required before claiming lock60.
