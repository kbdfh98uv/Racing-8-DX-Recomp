# Engine ownership and dependency boundary

## Validation caveat — 2026-12-05

The ownership map below describes the intended boundaries and source ownership, and includes work exercised in earlier local engine builds. It must not be read as proof that the current branch can reproduce that engine from a clean checkout.

The current reproducible fetch path is blocked: CI run [47488317038](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47488317038) applied patches 0001–0019, then stopped because the pinned source tree lacks `src/frontend_common/kart_static_recomp.cpp` and `.h`. CMake configuration, compilation, module guard and artifact staging were skipped. The script intentionally refuses to create placeholders.

`SUYU_NO_JIT=ON` is present in the build configuration, and the project intends to use ahead-of-time native modules. That flag alone does not prove that the absent loader is implemented, that every guest instruction is statically resolved, or that no interpreter/dynamic dispatch path can be reached. Until the exact loader source is recovered or reimplemented and a clean build passes, describe strict-static operation as the target/previously exercised path, not as a currently reproducible clean-checkout result.

The first-party `runtime/kart_runtime/` is real and independently tested as a component, but it does not remove the engine's remaining Suyu-derived source and selected-library dependencies. The final independent engine remains unfinished.

This document describes the current architecture of the `low-spec-optimization` branch. It is deliberately precise about the difference between **code owned by this project**, **selected libraries reused from Suyu/Eden**, and **the old emulator architecture that is no longer used**.

## The engine is not a normal Suyu emulator

The game is translated ahead of time from AArch64 into C and compiled for the host. The strict path has no JIT fallback. The renderer maps the game's NVN calls to a native Vulkan backend; it does not render through an emulated Maxwell GPU.

The native-engine work recorded in [NATIVE_ENGINE.md](NATIVE_ENGINE.md), [NATIVE_KERNEL.md](NATIVE_KERNEL.md) and [NATIVE_GPU.md](NATIVE_GPU.md) reports that the emulated kernel and emulated service modules were removed from the engine source, the runtime supplies the game's kernel/services, and the emulated GPU is not created on the native-renderer path.

That does **not** mean every Suyu dependency is gone. Some mature libraries remain underneath the native adapters.

## Ownership map

| Layer | Current owner / location | Dependency status |
|---|---|---|
| Launcher, setup and build orchestration | `app/` | First-party |
| Static translation generator and exporter integration | Engine integration patchset; `core/recompiler/arm64_to_c.h` in the pinned engine tree | Suyu-derived engine tree, project-maintained changes |
| Game kernel, address space, handles, HIPC and native service logic | `runtime/kart_runtime/` | First-party source; C++20 standard library only; standalone tests |
| Thin adapters from engine callbacks, SVCs and services into the runtime | `patches/suyu/0002-host-hooks-and-nvn-trace.patch` | Still integrated into the pinned engine tree |
| NVN-to-Vulkan renderer, command recording, pipeline / descriptor caches and GPU hooks | `patches/suyu/0001-static-explicit-content-and-dlc.patch`, plus `0003`–`0019` | Project code, but currently integrated into the pinned engine tree and coupled to its types |
| Content readers and crypto | Suyu/Eden `core/file_sys` and crypto libraries | Retained library dependency |
| Audio DSP / renderer | Suyu/Eden `audio_core` | Retained library dependency |
| Controller and input resource management | Suyu/Eden `hid_core` | Retained library dependency |
| Mii / profile managers | Suyu/Eden library code | Retained library dependency |
| Maxwell shader translation | Suyu/Eden `shader_recompiler` | Retained library dependency; the output is consumed by our native renderer |
| NVIDIA driver-service helpers and video decode | Selected Suyu/Eden driver / codec code | Retained where the runtime still calls it |

The important distinction is that Suyu/Eden is currently a **source and library base for selected pieces**, not the game's execution model. The branch still fetches a pinned Suyu source tree because integration adapters and some libraries live there; a standalone engine build is therefore not yet independent of that checkout.

## First-party runtime extraction

The reusable runtime now lives in `runtime/kart_runtime/` instead of being maintained only as added-file hunks inside the multi-megabyte Suyu integration patch.

It contains the address-space model, virtual-core scheduler, direct-memory support, game kernel, HIPC/native handles, native file-system layer, service implementations and standalone tests. Its own README records the boundary: no Suyu headers or emulator types are included in this component.

`packaging/windows/fetch-fork.sh` still prepares the pinned integration tree, but after applying the historical patches it replaces the copy of `src/kart_runtime` with this repository's canonical `runtime/kart_runtime` directory. This gives us one source of truth without pretending the remaining adapters have already been extracted.

CI runs `runtime/kart_runtime/tests/build_and_run.sh` independently of any Suyu checkout, then checks that the fetch script overlays the canonical directory.

## What should remain external for now

Do not remove the retained libraries merely to reduce the Suyu footprint. The content readers / crypto, audio DSP, hid input, Mii/profile code and shader translator provide real functionality that the project still calls. Reimplementing all of them at once would create correctness risk and would not automatically improve frame time.

The native-engine profiling notes report that the kernel/HLE service layer accounted for less than 1% of the profiled main-thread samples in the measured scenario; removing it was useful for ownership and simplification, not a large frame-time optimization by itself. Keep the small set of libraries that remain until profiling shows a real hot path or a replacement has passed compatibility tests.

## Performance-first order of work

1. **Measure the N100 baseline.** Use the same game build, track, racer count, resolution, render scale, Vulkan driver and settings for at least three alternating baseline/candidate runs. Record native frame-time percentiles, CPU time per game/render thread, GPU timestamps per pass, RAM peak, swap and renderer warnings. Queue-present intervals alone are not GPU execution time.
2. **Profile the native game thread.** The existing notes identify memory access and cross-module dispatch as material CPU costs on other hardware. Those results are useful hypotheses, not N100 measurements. Prefer optimizations that reduce work per frame and preserve the original game result.
3. **Profile the native Vulkan renderer.** Separate command recording, uploads/copies, pipeline creation, descriptor work, shader compilation and actual GPU execution. The present telemetry patch records successful present intervals and upload-ring counters; it does not replace per-pass GPU timestamps.
4. **Move renderer ownership gradually.** Extract project-owned renderer code behind narrow interfaces; leave only compatibility adapters in the Suyu tree. Do not rewrite the Vulkan backend and its Suyu-facing adapters in one risky change.
5. **Remove a retained library only with evidence.** First show it is unused or replace it behind an interface, then run static coverage, boot, 1P / 4P, audio, controller, save and long-session tests before removing its source from the build.

## Current limitations

- The pinned engine checkout and its adapters are still needed to produce the complete engine.
- The strict-static loader files noted in `packaging/windows/fetch-fork.sh` are still a build blocker in the pinned source/patch combination; this extraction does not bypass that check.
- The low-spec patch tests exercise extracted helpers and synthetic scenarios. They are not a full engine build or a real N100 race.
- The Intel N100 hardware acceptance criteria remain pending. Do not claim a specific FPS gain until matched tests have actually run on that machine.

The goal is a small, first-party runtime and renderer around only the mature libraries we still need—not a rushed rewrite of every dependency.
