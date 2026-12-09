# ULTIMATE N100 — v0.30 experimental source and CLI kit

> Historical experimental kit and usage instructions. The [canonical roadmap](ULTIMATE_N100_ROADMAP.md) controls current progress.

Historical kit reference configuration: Intel N100 (4 Gracemont cores), Intel UHD integrated GPU, 4 GB RAM, Arch Linux x86-64. This hardware-specific experiment is not the primary project target, a minimum specification or a certified full game/engine release. The current goal is low-end PCs in general; see the [benchmark protocol](LOW_END_BENCHMARK_PLAN.md).

> Historical ten-sprint kit description; see the [canonical 20-phase roadmap](ULTIMATE_N100_ROADMAP.md) for current progress and certification (including later loader recovery).

## What is actually included

* Compiled fork CLI Setup/Build tools, original-engine bridge, N100 profile wrapper, RAM/DRM/frame-time diagnostics, checksums, exact tracked source tarball including the engine patch inventory for the exact kit revision (through 0048 at the December 7 review).
* An opt-in generated-C tuning profile for the bundled compiler, and a separate opt-in ANV worker profile.
* No game files, firmware, keys, generated game modules, Qt binaries, or new engine binary. Patch 0020 restores the authored strict-static loader; the complete engine must pass its positive and negative startup gates before distribution. Do not bypass it or edit ABI stamps. The official engine cannot execute the fork's patches merely by using this kit.

## Installation

Download the artifact **ultimate-n100-experimental-linux-x86_64** from a successful Linux low-spec tests run on the low-spec-optimization branch. Unzip it, then:

~~~sh
sha256sum -c SHA256SUMS
tar -xzf low-spec-cli-linux-x86_64.tar.gz
cd low-spec-cli
sha256sum -c SHA256SUMS
cat BUILD_INFO.txt
cat ENGINE_PATCHSET.txt
bash tools/ultimate-n100.sh --help
~~~

Use the same trusted official v0.2.5b AppImage for the compiler/exporter/engine, extracted with its --appimage-extract option. Do not modify its contents. Set these paths from the kit folder:

~~~sh
APPDIR="$HOME/Downloads/squashfs-root"
PROFILE="$HOME/racing8-n100"
bash tools/ultimate-n100.sh check "$APPDIR" "$PROFILE"
bash tools/ultimate-n100.sh preflight "$APPDIR" "$PROFILE"
~~~

On Arch the standard Intel Vulkan packages are mesa, vulkan-intel and vulkan-tools (install missing packages using your normal system-update policy). Qt compatibility must be checked; the kit does not bundle Qt. If necessary use the documented KARTRECOMP_USE_RELEASE_LIBS=1 option; never force incompatible libraries. See LOW_SPEC_CLI.md.

## Build and play

The build needs at least 2 GiB available RAM (not swap) and sufficient disk; 8 GiB is the base work/data budget and excludes additional content/input copies. An auxiliary Linux x86-64 build host with 8 GiB or more RAM is recommended; x86-64-v3 is required only for the optional v3 candidate. The bundled compiler is probed before Setup, which still runs its mandatory static verification. Keep the original files.

~~~sh
# Optional AVX2-class candidate: full x86-64-v3 + Gracemont scheduling tune.
bash tools/ultimate-n100.sh setup "$APPDIR" "$PROFILE_V3" \
  --base /path/base.nsp --update /path/update.nsp \
  --keys /path/prod.keys --firmware /path/firmware
bash tools/ultimate-n100.sh verify "$APPDIR" "$PROFILE_V3"

# Compatibility A/B: x86-64/SSE2 baseline with the same Gracemont tune.
bash tools/ultimate-n100.sh setup-sse2 "$APPDIR" "$PROFILE_SSE2" \
  --base /path/base.nsp --update /path/update.nsp \
  --keys /path/prod.keys --firmware /path/firmware
bash tools/ultimate-n100.sh verify "$APPDIR" "$PROFILE_SSE2"
~~~

`setup` uses x86-64-v3 + Gracemont, hot O3/cold O0, and upstream's automatic matching PGO when available; it refuses to select v3 unless the build host reports that complete ISA level. `setup-sse2` uses plain x86-64 (the SSE2 baseline) with the same Gracemont tune, so the ISA is the only intended difference. `setup-baseline` leaves ISA selection and scheduling tune at the matching release defaults; it is **not** the SSE2 baseline. Use separate private profiles for every build variant. All modes keep no fast-math/LTO, no extra flags and no global driver settings. Skip pipeline precompile on the build machine; GPU caches stay local. Move only private profile data/config to the N100, with the same release. Do not share game material.

In the original launcher select Low spec (360p internal, 720p output, FSR1, low effects, no HDR or FG, normal speed); disable CPU pinning and mods. Use the 240p preset only for a separate comparison. Then run:

~~~sh
bash tools/ultimate-n100.sh play "$APPDIR" "$PROFILE"
# Matched runtime baseline, same build and graphics:
bash tools/ultimate-n100.sh play-baseline "$APPDIR" "$PROFILE"
~~~

The wrapper rejects conflicting launch.env keys; the launcher can also override settings through its UI. The original engine knows only the original upload/snapshot helper settings, not the fork's new worker and texture batch controls. The ANV probe is not proof of actual presentation; verify selected device in engine log. Do not lower the original upload ring blindly.

## Acceptance status

All eight optimization phases and the regression/packaging phases are represented in source. The historical corrupt-image termination regression was resolved by engine CI 47737979395; subsequent full engine CI 47824569541 passed at 63f6cf0. The latest patched engine still requires its own complete CI. CI also tests isolated renderer helpers; actual title rendering remains uncertified. Actual hardware boot/menu, 3-lap race without OOM/crash, mean >=30 native FPS and 1% low >=24 FPS at normal game speed are pending. No measured improvement versus the original game or promised FPS. Compare at least three alternating matched runs with FG off and log native frame times, swap, memory and fidelity.

## Opt-in rebuilt engine path

After the Linux low-spec engine workflow passes **all** checks, extract its `linux-low-spec-engine-validation` artifact. Use the CLI kit from matching authored engine inputs and set `KARTRECOMP_VALIDATED_ENGINE_DIR=/absolute/path/to/artifact` for setup, verify and play. The bridge checks both executable SHA-256 hashes, source fingerprint, source commit and ABI stamp and requires a new separate profile bound to the exact engine/exporter pair. No official binary is replaced or copied into that profile; the original AppDir supplies the toolchain and launcher. A missing/mismatched artifact is rejected, not silently replaced with the official engine. Do not use a failed engine artifact or claim real game performance from synthetic CI.

## Direct low-memory launch (candidate)

After successful Setup and verify with the matching validated fork artifact, configure the clean single-player graphics settings once with the launcher. Then run `bash tools/ultimate-n100.sh play-direct "$APPDIR" "$PROFILE"` with the same KARTRECOMP_VALIDATED_ENGINE_DIR. This Linux-only route uses the existing installed-package checks and launch arguments, then execve replaces the CLI with the selected engine (no resident launcher or QtCore parent). The strict engine module checks still run. It does not prepare mods or merge UI archives, or change graphics settings or game speed. Use a clean profile; fall back to ordinary play for launcher features. `play-direct-baseline` uses the same engine with baseline runtime worker controls. New CLI/bridge tests pending; no measured PSS or FPS claim.

## Pitched texture upload memory candidate

Patch 0033 reuses a near-packed pitch-linear CPU buffer after hashing the original guest bytes, compacting rows in place. The extra retained capacity is limited to 12.5% of the packed size; more heavily padded inputs keep the old allocation path. Local isolated helper checks with GCC, Clang and ASan/UBSan each passed 360 byte-exact combinations plus a 32 MiB payload that retained its original buffer. This avoids the second full payload allocation in eligible cases; it does not establish a game-wide peak RAM or FPS improvement. The full engine and CLI source fingerprints change, so obtain a matching pair of new artifacts after their CI gates; rebuild private modules under the new stamp. The previous validated artifact remains the fallback, never edit the stamp.

## Integrated artifact assembly

After both matching CI artifacts pass, extract the CLI archive into its `low-spec-cli` folder and extract the engine artifact. From the source checkout run `python3 tools/assemble-n100-bundle.py /path/low-spec-cli /path/engine /path/new-bundle`. The tool verifies input manifests, engine source fingerprint and ABI stamp, creates a new directory with both artifacts, and adds a checksum manifest and run.sh. It still requires the matching trusted official AppDir for the compiler and data and private game inputs. No automatic release or game boot claim. Patch 0034 builds on the existing patch 0004 staging binding/mapping checks, adds cleanup for a successful map returning null, and reuses host bookkeeping capacity while preserving the two-generation GPU retirement schedule. Fault-injection and bundle regression added; CI pending.

CI correction: revision 8bd6335 failed patch application because 0004 already changed CreateStaging. Rebased 0034 on that existing implementation; no existing Vulkan checks removed. New CI required.

## Explicit graphics preset for direct launch

With the game completely stopped, after setup on a dedicated validated profile, run `./run.sh preset-360 "$APPDIR" "$PROFILE"` (or `preset-240` if needed). This saves the existing overlay's native FSR1 spatial upscaler, 720p output, low graphics, no FG/HDR/jitter/ultra, FIFO and 100% speed. Existing SDL2 Core speed settings are also normalized if that file exists; other settings are preserved. The commands are explicit and do not run automatically on play or baseline. Set both comparison profiles to the same preset. Do not run while the game/launcher is writing configuration. No renderer or engine source identity changes. Actual rendering, speed and FPS still need physical verification.

## Prefetch batch metadata reuse (0038)

Reuse the decoded metadata vector across chunks of each prefetch call and use a bounded 16-byte flag array. Each payload is still released after texture creation; the final partial batch only visits active entries. The budget and processing order are unchanged. GCC and Clang each passed 1152 mocked combinations (batch 1, 4, 16; 2–129 textures; all hits, no hits, mixed). A 600-texture burst with batch size 4 and no time-budget cutoff would reduce auxiliary vector backing allocations from 300 to one, not GPU image or texture payload allocations. No title FPS or RAM reduction claim. New engine CI required; retain the previous compatible bundle.

## Renderer preparation reuse (0039–0041)

0039 replaces the 20-bit texture ID membership set with an exact lazy-initialized bitmap. 0040 caches bounded vertex layouts with full input equality, no guest pointers or Vulkan handles. Enabled in the ANV candidate, cleared in baseline. 0041 permits early retirement of quiet pipeline warmup passes via KARTRECOMP_NATIVE_PREBUILD_SETTLE=1; leave off in the default candidate until title A/B validation. Both environment paths retain original on-demand pipeline creation. Exact-source fixtures test the layout differential (210,000 cases per mode), all 1,048,576 texture IDs, and 248 warmup combinations. These are isolated/mock tests, not title performance. Full engine CI and actual N100 testing remain required. Retain the compatible previously validated 2fe5953 engine/e54452b CLI bundle; do not mix new engine identities.

## Read-only upload reuse (0042)

The opt-in KARTRECOMP_NATIVE_READONLY_REUSE=1 candidate (cleared by baseline) shares immutable snapshot prefixes for vertex and uniform uploads only when source identity, available bytes, padding, size and alignment match. Separate shadow uniform entries are invalidated before every in-stream update; all new entries expire at the flight ring reset. For indices up to 64 KiB, guest memory is still read on every draw and compared byte-for-byte against the previous eligible upload in CPU memory; a match reuses the ring offset and index maximum. No GPU-written storage buffers are added to these caches. The fixed additional CPU metadata and two index scratch slots cost roughly 148 KiB; the existing large-index fallback remains. Local GCC, Clang and ASan/UBSan passed 101,300 helper cases each on the prepared patch. Full patched engine and physical N100 A/B remain required; no title FPS or total RAM reduction claim. Preserve the validated 2fe5953/e54452b bundle.

## Descriptor and synchronization reuse (0043)

The N100 candidate enables exact consecutive ordinary push-descriptor reuse for supported complete writes (up to 128 elements); changes to any explicit descriptor field, pipeline bind, command buffer or ordinary allocated set invalidate reuse. Unsupported writes take the original driver path. WaitPrevFrame waits for both original fences in one wait-all call. Remove only the duplicate global barrier after a successful FSR upscale, which already ends in FsrDraw's identical barrier; leave other render paths untouched. KARTRECOMP_NATIVE_FSR_FLIGHT_SETS=1 optionally allocates fresh FSR sets from the fenced current-flight pool in SDR without FG, allowing the descriptor update without waiting for the previous frame. Allocation failure falls back to persistent sets and the original wait; this experiment is NOT enabled by default in the N100 candidate until real rendering validation. Local git apply --check and exact extracted mock fixture passed GCC, Clang and ASan/UBSan (1000 repeated writes, field/invalidation cases, 16 FSR mode/allocation combinations per mode). The 0042 Linux test failure was a stale structural assertion using index_scratch.data(); corrected to the new index_data path. New full CI required. No actual GPU wait duration or game FPS claim.

## Batched independent image initialization and compact upload metadata (0044)

KARTRECOMP_NATIVE_BATCH_IMAGE_INIT=1 batches only pending newly allocated image transitions, at most sixteen distinct handles per barrier call, with the original access masks, layouts and ranges. Before opening a render pass it can initialize pending images that would otherwise force a later pass suspension. Keep this experiment opt-in until actual renderer validation; the default end-of-frame flush retains the original per-image calls. Prepare now re-finds its pending iterator after EndRendering, which can recursively prepare images. No general render-pass merging or live image layout elision. The read-only upload entry shrinks from 40 to at most 24 bytes on x86-64, saving 8 KiB across the two 256-entry caches; requests outside representable bounds bypass caching. Mock tests cover 516 batch configurations per setting, reentrant preparation, duplicate handles and 32-bit boundaries. CI must run before declaring success. Also correct the 0043 scratch fixture extraction to exclude the newly added unrelated read-only helper; the earlier descriptor fixture itself passed. No physical GPU or L2 counter claim.

## Presentation and single-pass FSR options (0045)

The explicit `preset-360-fast` and `preset-240-fast` commands retain 720p output, FSR1 EASU, normal speed and no FG/HDR while disabling optional RCAS sharpening. This saves one output-size fragment pass and avoids allocating its intermediate on a fresh profile; appearance becomes softer. The original presets retain low sharpening. `KARTRECOMP_NATIVE_PRESENT_FULL_WRITE=1` optionally skips the black swapchain clear only for a full-coverage normal SDR blit with a valid non-depth/non-compressed source, no FG and no FSR present path. The global dependency is preserved and all other clears remain. Leave experimental flag off in controlled ANV/baseline profiles until physical A/B. The local guard fixture passed 7200 combinations each under GCC, Clang and ASan/UBSan against the unchanged presentation section of the earlier source snapshot; full latest patch-stack and rendering validation are CI/hardware gates. At 1280x720 RGBA8, omitting one full clear represents 3.52 MiB of logical writes, not measured DRAM traffic (fast clears and compression may reduce actual cost). No changes to original game shaders or lighting. Engine CI concurrency no longer cancels running expensive builds on new commits; queued revisions can still be superseded. Preserve earlier validated artifacts.

## Maxwell IR local common-subexpression elimination (0046)

The existing Maxwell translator already performs SSA, constant propagation and dead-code elimination. The optional KARTRECOMP_NATIVE_SHADER_CSE=1 pass runs immediately before the three NVN SPIR-V emission paths. It only aliases identical integer/boolean expressions inside the same basic block, at most eight instructions apart, with identical operands and flags and no associated pseudo-operations. It clears its candidate window at side effects and does not modify floating-point math, textures, loads, subgroup ops, or descriptor metadata. Both ANV profiles clear the experimental flags until title validation. KARTRECOMP_NATIVE_SHADER_CSE_STATS=1 reports per-stage removed expressions, local live SSA values before/after, and emitted SPIR-V word count. Local liveness omits cross-block values and phi edge operands; it is a proxy only, not Intel physical register usage, occupancy or spills. In a synthetic two-expression case the local peak fell from two to one. GCC, Clang and ASan/UBSan each passed 100,000 mock IR combinations plus block-isolation and local-liveness assertions. The real Maxwell IR integration, SPIR-V validity and physical ANV results require CI and title A/B; no FPS or register-pressure reduction claimed. Preserve the running full engine build and previous validated bundle.


## December 7 update: isolated renderer experiments (0046–0048)

Use the matching rebuilt engine and CLI kit, not the original official engine,
for the new controls. The normal baseline and candidate profiles intentionally
clear the unvalidated switches. The ANV wrapper now exposes these independent
baseline-derived modes (no implicit stacking with the worker candidate):

| Mode | Switch enabled | Scope |
|---|---|---|
| shader-cse-4 | KARTRECOMP_NATIVE_SHADER_CSE=4 | guarded local integer/read reuse |
| shader-cse-6 | KARTRECOMP_NATIVE_SHADER_CSE=6 | above plus structural simplification |
| shader-cse-7 | KARTRECOMP_NATIVE_SHADER_CSE=7 | above plus fragment math/input reuse |
| shader-stats | KARTRECOMP_NATIVE_SHADER_CSE_STATS=1 | static diagnostics only |
| module-reuse | KARTRECOMP_NATIVE_MODULE_REUSE=1 | exact modules, 64 entries / 2 MiB keys |
| depth-key | KARTRECOMP_NATIVE_DEPTH_KEY=1 | disabled-depth pipeline key normalization |
| clear-aspects | KARTRECOMP_NATIVE_CLEAR_ASPECTS=1 | full-aspect clears; partial stencil fallback |
| batch-image-init | KARTRECOMP_NATIVE_BATCH_IMAGE_INIT=1 | independent new-image barriers |
| present-full-write | KARTRECOMP_NATIVE_PRESENT_FULL_WRITE=1 | guarded swapchain clear elision |

Run `python3 tools/n100-anv-profile.py MODE` for a read-only plan, or append
`-- command args...` to execute an explicitly selected matching engine command.
The wrapper rejects ambiguous/non-ANV devices; launch.env may still override
settings, so verify effective environment. Diagnostics are a separate arm, not
part of timed runs. Compare identical rendering settings, same scene and cache
conditions, and five alternating runs against baseline. Mode 7 is cumulative,
not a single-pass attribution; compare mode 6 with mode 7 to isolate its delta.
The Mesa log parser `tools/n100-anv-shader-stats.py` summarizes static SIMD
compiler records, not runtime occupancy. No physical FPS or fidelity claim.
See the canonical roadmap for full-engine and independent architecture gates.
