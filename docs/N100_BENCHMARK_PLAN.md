# Intel N100 reference benchmark plan (historical)

> Preserved hardware-specific protocol. The current project-wide target is low-end PCs; use the [low-end PC benchmark protocol](LOW_END_BENCHMARK_PLAN.md) for new acceptance work.

**Date:** 2026-12-07 (status review)  
**Branch:** `low-spec-optimization`  
**Status:** protocol and ISA-safety work in progress; no real-game N100 benchmark has been recorded.

This document defines how the project will decide whether a change improves the Dell Latitude 3140-class Intel N100 target. It deliberately separates synthetic compiler checks, the old desktop measurements, and actual N100 game results.

## 1. Acceptance gates before performance claims

A frame-rate result is meaningful only after all of the following are true:

1. A clean checkout builds the intended first-party translator, engine/runtime and renderer without missing-source workarounds or empty stubs.
2. The build translates game instructions ahead of time into native x86-64 code. During gameplay there is no JIT, no AArch64 instruction interpreter and no guest-instruction fallback. A runtime dispatcher may select only blocks/functions already compiled into validated native modules; a missing target fails explicitly.
3. The real game modules load with a verified ABI and module manifest. The acceptance report proves that the tested session remained fully AOT-covered.
4. The CPU backend is independent of Suyu/Yuzu runtime, kernel and GPU-emulation code. The final graphics backend is native NVN-to-Vulkan, not Maxwell emulation.
5. The same game build, settings, content version and benchmark scenario can be reproduced between A/B runs.

**Current blocker:** the historical corrupt-image termination gate was resolved in engine CI [47737979395](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47737979395); later engine CI [47824569541](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47824569541) passed at 63f6cf0. Revalidate the complete current patch stack with matching engine/CLI identities. Real title, Windows engine and physical N100 acceptance remain open. The existing-engine delivery track may collect explicitly labeled interim A/B evidence, but it cannot close the independent architecture or final release gates.

## 2. CPU ISA policy

The portable minimum is **x86-64 baseline (SSE2)**. Higher ISA levels are optional and selected only when the full level is available.

| Build target | Purpose | Rule |
|---|---|---|
| `x86-64` | Mandatory compatibility baseline; includes SSE2 | Must remain runnable without AVX2 |
| `x86-64-v2` | Optional intermediate level | Select only after full v2 detection |
| `x86-64-v3` | Optional AVX2-class level | Select only after full v3 detection, including OS-enabled vector state |

Do not infer x86-64-v3 support from AVX2, BMI2 and FMA alone. The v3 level includes additional requirements such as AVX, BMI1, F16C, LZCNT and MOVBE; runtime detection must test the complete ABI level. GCC documents `__builtin_cpu_supports` for the x86 ISA levels, and the x86-64-v3 feature set is defined by the x86-64 psABI. References: [GCC x86 built-ins](https://gcc.gnu.org/onlinedocs/gcc-12.1.0/gcc/x86-Built-in-Functions.html), [GCC x86 options](https://gcc.gnu.org/onlinedocs/gcc/x86-Options.html), [Debian ISA level checks](https://sources.debian.org/src/isa-support/27/isa-list/).

The current `BuildRunner::TargetArch()` change uses the complete `x86-64-v3` / `x86-64-v2` compiler built-ins when available and otherwise falls back to `x86-64`. That conservative fallback is important for compiler platforms without a complete runtime-level probe. An explicit `KARTRECOMP_TARGET_ARCH` override may lower the level for compatibility/A-B testing, but it cannot exceed the host-detected level; `native` and unsupported overrides are rejected before build. This keeps an override from producing code the current machine cannot execute.

`-mtune=gracemont` is a scheduling preference, not an instruction-set guarantee. Keep it constant when comparing `-march=x86-64` with `-march=x86-64-v3`; compare `-mtune=generic` and `-mtune=gracemont` separately after the ISA comparison.

## 3. Test ladder

### A. Synthetic compiler smoke test

`tests/test_n100_codegen.sh` compiles a small deterministic integer/floating-point fixture with Clang and GCC at `-O0`, `-O2` and `-O3`. It now always tests the x86-64/SSE2 baseline and adds x86-64-v2 and x86-64-v3 independently only when the host can execute each level. It checks a deterministic checksum and records binary size.

This test proves only that these synthetic variants compile and produce the same result on the test host. It does **not** measure the game, validate the AArch64 translator, prove whole-image coverage or predict frame rate. The 2026-12-05 local run of the checked-in test logic passed 72 variants (Clang and GCC; x86-64, x86-64-v2 and x86-64-v3) on a non-N100 x86-64 host. This is a synthetic correctness check only, not an N100 result, not an engine build and not a game-performance measurement; it must not be entered in the performance table below.

### B. Translator/runtime correctness

Before game profiling, tests must cover:
- AArch64 instruction semantic tests, including scalar/vector and floating-point edge cases.
- Static coverage accounting for all executable ranges and all supported modules.
- Unsupported instructions fail during export/build, never defer to a guest interpreter.
- Direct and computed branch dispatch resolve only into already compiled native code.
- Unknown targets, ABI mismatch, corrupted/stale modules and code-integrity mismatches fail explicitly.
- No JIT/interpreter symbol or fallback path is reachable in the packaged runtime.

### C. Real N100 game runs

Use the same clean game build and benchmark scenario for each variant. Capture at least five independent runs after one warm-up run. The current effects TAS in `tools/make-menu-tas.py --effects` has a known player-kart wall-sticking issue; it may be used for carefully controlled A/B comparisons only while unchanged, but not for absolute performance claims. Fix or replace it before publishing absolute game performance.

Run these comparisons separately:

1. **ISA A/B:** `-march=x86-64` versus the detected optional ISA level, with the same compiler version, `-mtune=gracemont`, optimization levels, hot/cold function lists and runtime settings.
2. **Scheduling tune A/B:** generic versus `gracemont`, with the same `-march` and all other settings fixed.
3. **Optimization A/B:** hot-code `-O2` versus `-O3`, with ISA and tune fixed.
4. **Renderer A/B:** only after CPU backend results are stable; vary resolution/render scale, shader cache state and renderer settings independently.

Do not combine an ISA change, compiler change, renderer change and different game update in one A/B pair.

## 4. Required measurements

For every run, record:

| Area | Required data |
|---|---|
| Identity | Git commit, branch, engine/runtime version, translator/export hash, game update identifier |
| Hardware/software | CPU model and microcode, detected ISA level, RAM, kernel/OS, compiler version, Mesa/ANV version, Vulkan device/API |
| Build | wall time, compiler job count, peak RSS, swap-in/out, generated C size, object/module size |
| CPU | frame-time p50/p95/p99, 1% low, average FPS, game-thread CPU time, thread/core profile split |
| GPU | GPU frame time and per-pass Vulkan timestamp queries, resolution, render scale, shader/pipeline cache cold/warm |
| Memory | process RSS/PSS over time, guest-memory backing, host heap, peak while loading and during a race |
| Reliability | crashes, validation errors, visual mismatches, coverage report, unsupported-instruction count |

Report the median across runs and the range. Keep per-run raw logs so a mean does not hide a noisy session. A result within the run-to-run noise band is **inconclusive**, not a win. The previous desktop report observed more than 3% variation between some runs; measure the N100 noise band independently.

For the 4 GiB N100, never blindly increase compile parallelism. The build runner budgets roughly 2 GiB per compiler job and refuses to start below its configured free-memory threshold. Record actual peak memory and swap activity, and use the smallest job count that avoids sustained swapping.

## 5. Performance table — intentionally empty

No result is entered until it comes from the actual Intel N100 and a build that passes the strict AOT acceptance gates.

| Commit / variant | ISA | Tune | Runs | p50 / p95 / p99 frame time | 1% low | CPU / GPU split | Peak RAM / swap | Verdict |
|---|---|---|---:|---|---:|---|---|---|
| — | — | — | — | — | — | — | — | Not measured |

## 6. Interpretation rules

- A synthetic checksum pass is a compiler-correctness smoke test, not a performance win.
- A desktop AMD/NVIDIA result is not an Intel N100 result.
- A menu average FPS is not a race frame-time profile.
- GPU utilization is not GPU time; use Vulkan timestamp queries per pass where supported.
- A faster mean with worse p95/p99 or 1% lows is not automatically an improvement.
- A runtime/driver setting that helps one Mesa release may regress another; record exact versions.
- Do not state “60 FPS on N100” until repeated real-game runs meet the target with verified full AOT coverage and no interpreter/JIT path.


### Audit follow-up: reporting

Per-second replay FPS samples must never be called a native frame 1% low. The replay tool retains all samples, rather than choosing an FPS-dependent warm-up cutoff. For a measured race, select matched contiguous native frame ranges and use the `frames` or `present` command in `tools/low-spec-metrics.py`; it reports mean FPS, mean of the slowest 1% converted to FPS, nearest-rank p95/p99 frame duration and worst frame. Use five alternating matched runs per variant for the audit. Native present-return timing is not a display scanout measurement.

For A/B comparison, run `tools/low-spec-metrics.py compare --baseline BASE1.json BASE2.json BASE3.json BASE4.json BASE5.json --candidate FORK1.json FORK2.json FORK3.json FORK4.json FORK5.json` on the individual `present` summaries. When supplied by every run, p95/p99 durations are compared in milliseconds (lower is better). Regenerate older summaries before mixing them with newer ones. Non-overlap is a screening signal, not proof of significance or N100 certification.


### Isolated ANV experiments (December 7)

The wrapper exposes baseline-derived named modes for shader CSE (4, 6, 7),
shader statistics, module reuse, depth key, clear aspects, batch image init and
present full write. See [the mode table](ULTIMATE_N100.md#december-7-update-isolated-renderer-experiments-00460048).
For attribution, compare baseline with each arm, and compare shader mode 6 with
7 for the incremental fragment pass. Run instrumentation separately from timed
runs. Record effective environment, exact engine/source identity and identical
cold/warm cache policy. The normal candidate and baseline clear these knobs.
Compare image captures before declaring a fidelity-preserving performance win;
partial stencil masks, varying liveness, Early-Z and attachment load/store
proofs remain open. Static compiler spills/fills are not EU occupancy.
