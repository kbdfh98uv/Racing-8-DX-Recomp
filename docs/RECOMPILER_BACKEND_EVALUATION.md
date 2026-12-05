# Recompiler backend evaluation: SwitchRECOMP

**Evaluated:** 2026-12-05  
**Target branch:** `low-spec-optimization`  
**Candidate:** [SwitchRECOMP-Dev/SwitchRECOMP](https://github.com/SwitchRECOMP-Dev/SwitchRECOMP), inspected at commit [`713c8618689afb26b904673a0f2f9901eb6baf7b`](https://github.com/SwitchRECOMP-Dev/SwitchRECOMP/commit/713c8618689afb26b904673a0f2f9901eb6baf7b).

## Decision

**Do not replace the current game pipeline with SwitchRECOMP as-is, and do not vendor its runtime.** Keep it as a technical reference while the project develops a first-party, strict-static translation toolchain.

This is not a judgement that SwitchRECOMP is a bad project. It has useful work in AArch64 instruction templates, control-flow discovery, and parallel C generation. The problem is architectural fit: its full execution path includes runtime interpretation/dispatch fallbacks and a Horizon/Maxwell emulation runtime. Racing 8 DX Recomp's target is stricter: translated game instructions must be accounted for ahead of time, and the game must run on the project's own kernel/services and direct NVN-to-Vulkan renderer, not an emulated Maxwell GPU.

No SwitchRECOMP source code has been copied into this repository. The incomplete local translator scaffold created during the initial evaluation was removed rather than left as dead code.

## What was inspected

The upstream repository's default branch was at one commit during this evaluation. GitHub reported its latest pushed commit as 2026-11-08; release v190 was published on 2026-11-08. The repository page described it as an AArch64-to-C static recompiler with OpenGL and optional Vulkan. That date alone does not prove it is faster or more complete than the pinned exporter used here.

The inspection covered:

- `README.md`: project layout and stated execution model.
- `a64.py`: 52 declarative instruction-pattern templates, shared static/dynamic generation context, scalar integer/FP handling, and an AdvSIMD fast subset.
- `codegen.py`: function discovery, control-flow recovery, per-function C output, and generated interpreter support.
- `switchrecomp.py`: runtime build and module generation flow.
- `DEVELOPER_GUIDE.md`, `CHANGELOG_v190.txt`, and `REGRESSION.md`: runtime architecture, recent changes, and stated game/GPU validation.
- `NOTICE.txt` and `LICENSE.txt`: AGPL-3.0 and additional attribution conditions.

## Technical comparison

| Area | SwitchRECOMP | Racing 8 DX Recomp target |
|---|---|---|
| Translation output | AArch64 to C, then host compiler | AOT native host code; C/IR output is acceptable if fully resolved before launch |
| Control flow | Static functions and direct branches where recovered; unresolved targets use `CALLDYN` | Resolve/import/relocation/branch edges during the build; unresolved guest control flow is a build error |
| Unsupported instructions | Shared templates also generate a dynamic interpreter; uncommon AdvSIMD operations can call `swr_simd` | No guest instruction interpreter or runtime decoding fallback |
| Runtime OS | C runtime for Horizon kernel, IPC and services | First-party `runtime/kart_runtime/` and narrow platform adapters |
| Graphics | Maxwell GPU command processing, OpenGL and optional Vulkan path | Native translation of the game's NVN calls to Vulkan; no Maxwell GPU emulation |
| Vulkan status | v190 changelog marks its Vulkan renderer as a test and Windows-only; it uses ScarletNX's GPU front end | Linux and Windows are targets; the Vulkan path is already part of the project's native-renderer direction |
| N100 evidence | No matched N100 benchmark against this project was found in the inspected release/test material | Must be measured on the actual Intel N100 with repeatable CPU/GPU/frame-time/RAM tests |

### Important implementation details

1. `a64.py` explicitly describes its instruction templates as serving both static translation and dynamic interpretation. The static mode is useful, but `codegen.py` also emits interpreter support and dynamic dispatch for unresolved control flow. This is not a strict-static-only pipeline.
2. Less common AdvSIMD operations use the runtime helper `swr_simd`; the source emits a runtime call carrying the guest instruction word. That is an understandable compatibility strategy for a general-purpose recompiler, but it is not acceptable as a hidden fallback in this project's strict-static engine.
3. The SwitchRECOMP README describes a C runtime that emulates Horizon OS and the Maxwell GPU. Its v190 changelog describes the optional Vulkan backend as Windows-only and says its GPU engines/macro interpreter/ASTC decoder are ported from Eden and yuzu. This is not the native NVN-to-Vulkan route already pursued here.
4. Its control-flow analysis and C chunking are worth studying conceptually. However, generated code depends on its `CPU` structure, runtime callback ABI, loader, and service/GPU conventions. Dropping the Python translator into the current engine would not be a safe backend swap; it would require an ABI and runtime rewrite plus full game-specific coverage proof.

## Licensing and provenance

SwitchRECOMP is licensed under AGPL-3.0 and its `NOTICE.txt` adds terms requiring:
- the SwitchRECOMP startup screen and its logo/copyright text to remain visible at startup of the recompiler and every game built from a derivative;
- the NOTICE/copyright notice to be retained;
- visible credit to “SwitchRecomp by MZ Labs”.

The optional Vulkan renderer has its own GPL-3.0 notice. The additional startup-screen requirement is a material product requirement, not a harmless file-header attribution. It would need to be accepted deliberately before any source reuse. This project currently identifies itself as GPL-3.0-or-later; combining code must be reviewed for the exact obligations rather than assumed to be a drop-in library integration.

## What we can learn without copying code

- Discover functions from symbols, unwind metadata and relocation/control-flow evidence, then validate the recovered graph.
- Separate instruction decoding, semantic lowering, control-flow recovery and code emission instead of mixing them in one exporter.
- Generate code in bounded chunks and compile independent pieces in parallel, while preserving deterministic output.
- Maintain a machine-readable instruction-coverage report, with each unsupported instruction tied to a guest PC and an explicit build failure.
- Use independent test fixtures for guest integer, FP, memory, flags, SIMD and branch semantics.

These are engineering ideas, not permission to import an interpreter fallback or Maxwell runtime.

## Replacement gates

A first-party backend must not replace the existing exporter until all of these gates pass:

1. **Input coverage:** every executable AArch64 instruction in both supported MK8D module sets (3.0.4 and 4.0.1) is classified. The report is reproducible and names every address.
2. **Strict translation:** all supported instructions are lowered at build time. Unsupported instructions, unresolved indirect branches, missing imports and unresolved relocations stop the build with actionable diagnostics. No runtime interpreter, `CALLDYN`, `swr_simd` or JIT fallback is permitted.
3. **ABI and loader:** module ordering, cross-module calls, relocation types, function pointers, jump tables, TLS, stack/unwind behavior and imports are tested explicitly.
4. **Semantic correctness:** golden and differential tests cover integer widths/flags, FP corner cases, loads/stores, atomics, SIMD and control flow. Host C/C++ undefined behavior must not alter guest semantics.
5. **Runtime separation:** generated modules run through `kart_runtime` without fetching or linking an emulator runtime. The renderer remains native NVN-to-Vulkan.
6. **Game acceptance:** boot, menus, audio, controller input, saves, 1P/2P/4P races and long sessions pass on real game data.
7. **Low-spec performance:** measure translation time, compiler peak memory, output size, CPU frame time, 1% lows, GPU time, RAM and swap on the N100. No claimed speedup without matched runs.

Until those gates pass, the existing exporter is a **legacy reference path**, not proof that the final independent toolchain is finished. The first-party runtime in `runtime/kart_runtime/` remains the destination architecture; this evaluation does not change that ownership boundary.


## Current branch buildability

The full engine is not yet a validated clean-checkout build on this branch. `docs/ENGINE_OWNERSHIP.md` records that the pinned integration tree is missing the authored strict-static loader source expected by `packaging/windows/fetch-fork.sh`; the fetch script deliberately stops instead of generating a stub. The low-spec package metadata also labels the engine as `blocked_missing_authored_static_loader`.

The repository does have an end-to-end static-coverage acceptance check: `tests/acceptance-linux.sh` launches the locally built game and requires `recomp_coverage.txt` to contain `fully static`. The smaller `tests/test_module_guard.sh` checks engine/module presence, ABI and engine-version mismatches; it is not a substitute for the real-game coverage check.

This matters for backend comparisons: there is no valid performance comparison until the same MK8D build can be exported, linked and booted through a reproducible engine build. Do not infer performance from synthetic codegen tests or from another project's game results.
