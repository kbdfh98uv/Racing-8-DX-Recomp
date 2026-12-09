# mk8dx-lite — Independent Runtime Architecture

> Architecture reference only. The active phase and work order are defined exclusively by [the canonical roadmap](docs/ULTIMATE_N100_ROADMAP.md). The older immediate-work list is historical.

> See the [canonical 20-phase roadmap](docs/ULTIMATE_N100_ROADMAP.md) for the active numbered milestones and acceptance status.

## Non-negotiable direction

The goal is a native static recompilation project for modest x86-64 PCs. The finished runtime must be independently designed and implemented.

Do not copy, vendor, link against, or require Suyu, Yuzu, Ryujinx, or another console emulator's runtime, kernel, GPU emulation, services, memory manager, or frontend. Do not disguise an emulator fork behind a new executable name. Existing emulator-derived engine code is temporary legacy infrastructure, not the foundation of the final project.

For external recompilation research, prioritize SwitchRECOMP over Yuzu/Suyu as the first reference. This is a research preference, not permission to import its runtime wholesale: its current code has dynamic/interpreter fallback paths and an emulated Maxwell GPU runtime, so it must be adapted and audited before it could satisfy this project's strict-static and native-NVN goals. Do not use Yuzu/Eden code as a source implementation.

## Current-state disclosure

The current engine build pipeline still fetches and patches a Suyu-derived fork (`packaging/build-engine.sh`, `packaging/windows/fetch-fork.sh`, and `patches/suyu/`). The current executable is therefore **not an independent runtime**.

Application-side tooling, launcher, profiling scripts, static module generation workflow, and tests can be audited and retained where provenance and licenses permit. Emulator-derived engine code must not silently become part of the independent implementation.

## Target architecture

1. **Static recompilation toolchain:** documented guest AArch64/ABI model; build-time translation to host x86-64; direct-branch/relocation/import validation; deterministic native objects; machine-readable instruction-coverage report. Runtime dispatch is allowed only to select already compiled AOT native blocks/functions (for computed branches and function pointers); it must never decode guest instructions, interpret them, or generate code during gameplay. A lookup miss fails explicitly—no interpreter/JIT fallback.
2. **Independent runtime core:** guest address-space model; guest thread/context and scheduler; synchronization, atomics, TLS and exceptions; explicit module loader and relocations; narrow host interface.
3. **Platform services:** implement only service contracts actually required by the title, driven by a traceable inventory and isolated behind narrow interfaces.
4. **Native graphics:** title-focused NVN-to-Vulkan translation, not a Maxwell GPU emulator; explicit resources, command submission, synchronization and shader translation; correctness tests before optimization.
5. **Low-end performance:** portable x86-64/SSE2 baseline with optional host-supported ISA and CPU tuning; avoid oversubscription and excess memory; reproducible frame pacing, 1% lows, CPU/GPU time, RAM and swap measurements.

## Engineering gates

- **A — Provenance:** inventory every engine dependency and license; no emulator runtime code in the independent target.
- **B — Translator:** instruction and relocation tests, deterministic output, complete static coverage for a synthetic module.
- **C — Runtime:** execute a generated host-code module with guest memory, threads and imports without an emulator runtime.
- **D — Services:** implement and test the minimum contracts needed to reach the title.
- **E — Graphics:** render a controlled scene through the native backend and validate output.
- **F — Game bring-up:** boot locally supplied game data with strict static dispatch and actionable diagnostics.
- **G — Performance:** publish repeatable benchmarks on representative low-end PCs against a known-correct baseline.

Missing static coverage or unsupported behavior must fail loudly. Never skip a gate by enabling an emulator fallback.

## Immediate work order

1. Audit provenance and map the Suyu-derived engine boundary.
2. Preserve independent app/tooling improvements, but label the current engine as legacy.
3. Compare candidate backends before adopting them. SwitchRECOMP is the preferred external recompilation reference; its source inspection, license constraints and strict-static gaps are recorded in [RECOMPILER_BACKEND_EVALUATION.md](docs/RECOMPILER_BACKEND_EVALUATION.md). Do not use Yuzu/Suyu as the new backend. SwitchRECOMP is not a drop-in replacement for the strict-static, native-GPU target.
4. Specify guest ISA subset, module format, ABI, memory model and runtime interfaces.
5. Build a standalone translator prototype with a machine-readable coverage report, synthetic fixtures and no runtime interpreter fallback.
6. Build a standalone runtime prototype that executes generated host code through `kart_runtime`.
7. Replace the legacy engine integration only after static coverage, semantic tests, game acceptance and low-end PC performance gates pass.

## Definition of done

A clean checkout builds translator and runtime without fetching any emulator repository. It executes statically translated modules using its own runtime and native graphics backend, with no JIT or emulator fallback. Every dependency has audited origin and license.


## Historical N100 reference validation — 2026-12-05

The host-code build selection now uses complete x86-64 psABI ISA-level detection (`x86-64-v3`, then `x86-64-v2`, otherwise the SSE2 `x86-64` baseline). It no longer treats AVX2+BMI2+FMA alone as proof of v3, and an explicit target override may lower the detected level but cannot exceed it. Unknown compiler platforms fall back to baseline rather than assuming v3. `native` is not an accepted target.

The synthetic codegen test now always exercises the x86-64/SSE2 baseline and conditionally adds x86-64-v2/v3 variants only when executable on the test host. The N100 kit adds an explicit `setup-sse2` profile, holding Gracemont tuning constant so the SSE2 and v3 builds can be compared as an ISA A/B test. See the [low-end PC benchmark protocol](docs/LOW_END_BENCHMARK_PLAN.md) for current acceptance and the [historical N100 protocol](docs/N100_BENCHMARK_PLAN.md) for this particular reference experiment.

This is an ISA-safety/test improvement, not evidence that the engine pipeline builds or that MK8D runs on the N100. The static loader files remain the active clean-checkout blocker.


## Exporter ownership gate — 2026-12-05

The current codebase has a first-party launcher/setup pipeline, native generated-C compiler, post-export optimization tools and standalone `runtime/kart_runtime`. It does **not** yet own the actual AArch64 translator: `app/src/setup_pipeline.cpp` invokes the external `paths.exporter` executable, and tools such as `recomp-chain.py` / `recomp-regcache.py` post-process generated C after the export. The exporter source remains external/Suyu-derived.

The next independent-backend milestone is therefore not adding more C post-processors. It is a first-party NSO/ELF input and metadata reader, AArch64 decoder/semantic lowering, branch/relocation recovery, deterministic native module emitter and machine-readable per-PC coverage report. See [EXPORTER_OWNERSHIP_BOUNDARY.md](docs/EXPORTER_OWNERSHIP_BOUNDARY.md) for the evidence and staged plan. Until this replaces `paths.exporter`, the project must be described as using a Suyu-derived exporter with first-party surrounding components—not as an independent recompilation toolchain.
