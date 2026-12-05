# Exporter ownership boundary

**Date:** 2026-12-05  
**Branch:** `low-spec-optimization`  
**Status:** source-ownership audit; the independent AArch64 translator is not implemented yet.

## Executive finding

The repository contains first-party orchestration, native-code build tooling, generated-C optimization passes and a first-party runtime. It does **not** contain the source implementation of the AArch64 instruction decoder/semantic translator and NSO code exporter used by the current game pipeline.

The actual translator is supplied as the separate `paths.exporter` executable. `RunSetupPipeline()` invokes it with package/exefs inputs and an output directory. The current fetch/build path obtains the pinned Suyu-derived source tree and applies this project's patches. Therefore the project is not yet an independent recompilation toolchain, even though several surrounding components are first-party.

## Ownership map

| Component | Location | Owns | Does not own |
|---|---|---|---|
| Setup orchestration | `app/src/setup_pipeline.cpp`, `setup_pipeline.h` | Input validation, content installation, exporter invocation, build plan, verification and shader preparation | AArch64 instruction decoding or semantic lowering |
| Native C module compilation | `app/src/build_runner.cpp`, `build_runner.h` | Scheduling generated-C compile jobs, ISA/tune flags, RAM-aware parallelism, incremental object reuse and host linking | Generating C from guest AArch64 instructions |
| Exporter executable | `paths.exporter` from the packaged/pinned engine toolchain | NSO/module export and AArch64-to-C translation in the current pipeline | First-party ownership in this repository; its source remains external/Suyu-derived |
| Direct-branch chaining | `tools/recomp-chain.py` | Rewrites known direct branch exits in generated C into tail calls to already generated block functions | Decoding raw AArch64 or recovering unknown indirect targets |
| Guest-register cache | `tools/recomp-regcache.py` | Rewrites generated C blocks to cache guest registers in C locals where safe | AArch64 instruction semantics |
| Unit splitting/hot-cold layout | `tools/recomp/split_export.py`, `split_units.py` | Splits generated C and separates profiled hot blocks to reduce compiler memory and tune parallelism | Instruction translation or coverage |
| Native block hooks | `tools/recomp/add_block_hooks.py` and related hook tools | Inserts project-specific hook checks into generated C | The guest instruction translator |
| First-party runtime | `runtime/kart_runtime/` | Standalone C++20 scheduler, address-space/direct-memory, kernel primitives and narrow services | Complete active engine integration; adapters are still in the Suyu-derived engine |
| Legacy integration | `patches/suyu/`, `packaging/windows/fetch-fork.sh` | Current engine/exporter integration and native-renderer work on the pinned tree | Final independent runtime and native NVN-to-Vulkan architecture |

## Evidence in source

### Export is an external process

`app/src/setup_pipeline.cpp` starts `paths.exporter` as a child process. For package inputs it passes `--base`, `--update`, `--keys` and `--out`; for decrypted content it passes `--exefs` and `--out`. Fast-code options include `--native-calls`, `--chain-cond`, optional `--regions` and game-specific `--roots`. Only after export succeeds does `BuildRunner::Build()` compile the generated C into native host modules.

This boundary matters: the launcher and build runner orchestrate and compile exporter output, but do not implement guest ISA translation.

### First-party optimization scripts are post-export transformations

- `recomp-chain.py` explicitly describes its input as generated C and identifies the source generator as the Suyu fork's `arm64_to_c.h ChainTo`. It changes direct exits only when a known target block function exists.
- `recomp-regcache.py` operates on generated `blk_*` C functions and rewrites `GuestContext::x[]` accesses into local variables when conservative escape checks allow it.
- `split_export.py` and `split_units.py` partition generated C into pieces and optional hot/cold groups.
- `add_block_hooks.py` inserts first-party hook checks into generated main-module C and adjusts generated runtime declarations.

These are useful first-party optimizations, but none reads raw AArch64 opcodes and produces their semantics. They are not an independent translator.

### Runtime ownership

`runtime/kart_runtime/README.md` says the runtime avoids Suyu types and builds as standalone C++20 components. It also says the current engine reaches these components through adapters in the emulator-side tree; those adapters are meant to disappear when the emulator is removed. The first-party runtime is real, but the active engine still has a legacy/hybrid integration boundary.

## What independence requires

The first-party translator must replace the external `paths.exporter` executable and own these responsibilities:

1. Parse supported NSO/ELF and module metadata, or consume a documented validated intermediate representation.
2. Discover executable sections, symbols, relocations, imports, function boundaries and computed control-flow targets.
3. Decode the documented AArch64 subset and lower each instruction to native x86-64 semantics before launch.
4. Track translation coverage per address. Unsupported or undefined instructions in executable ranges stop export with the module and guest PC.
5. Emit deterministic native objects/modules, a complete manifest and machine-readable coverage evidence.
6. Resolve direct calls and relocations at build time. Runtime lookup for a computed PC may select only a block/function already compiled into a validated module; it must never decode guest instructions, interpret them or generate code.
7. Run generated code through `runtime/kart_runtime` and a small host ABI, with no emulator kernel/service/GPU runtime dependency.

No empty exporter, placeholder loader or synthetic coverage file satisfies these requirements.

## Recommended engineering order

1. Freeze the guest ABI, module format, guest address-space model and runtime call boundary.
2. Build a standalone input/metadata inspector that reports executable sections, symbols and relocations without translating or modifying game code.
3. Assemble an instruction corpus from supported game modules and semantic fixtures for each instruction family.
4. Implement a first-party decoder and semantic lowering in a separate buildable target. Unsupported encodings must produce build-time diagnostics.
5. Add branch/relocation recovery and an AOT-only native module registry, with explicit miss handling.
6. Compare generated semantics against independent golden tests, then add the first-party runtime adapter.
7. Replace the external exporter only after clean-checkout builds and full-game AOT coverage pass.
8. Profile the N100 only after correctness gates pass; optimize measured CPU/GPU/memory bottlenecks.

## Relationship to SwitchRECOMP

SwitchRECOMP remains the preferred external technical reference for studying AArch64-to-C translation and function/control-flow discovery. It is not adopted wholesale: its interpreter fallback, Horizon/Maxwell runtime, licensing and third-party Vulkan renderer do not match this project's target. Use concepts and independently written implementations; do not treat either SwitchRECOMP or the current Suyu-derived exporter as the final base.

## Status

- [x] First-party setup orchestration identified.
- [x] Native C module compiler identified.
- [x] First-party post-export optimizers classified.
- [x] First-party standalone runtime documented.
- [x] External translator boundary confirmed in source.
- [ ] First-party AArch64 translator implemented.
- [ ] First-party native module loader/runtime integration completed.
- [ ] Suyu-derived exporter and emulator dependencies removed from the clean build.
- [ ] Full strict-static game acceptance completed.
- [ ] Real Intel N100 benchmark completed.

This audit records the missing core rather than overstating project independence.