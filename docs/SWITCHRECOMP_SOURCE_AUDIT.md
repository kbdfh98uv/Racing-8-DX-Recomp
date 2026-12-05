# SwitchRECOMP v190 — source audit for Racing 8 DX Recomp

Date: 2026-12-05  
Inspected artifact: user-provided `SwitchRECOMP-main.zip`  
SHA-256: `edfc44461377238434526bf689cffc27ecbc57804e013a54beec1d47fa24e5aa`

This audit records what was observed in the supplied source snapshot. It is not a claim that SwitchRECOMP has been built, tested with Mario Kart 8 Deluxe, or benchmarked on the Intel N100.

## Executive decision

SwitchRECOMP is the preferred external reference for the AArch64 ahead-of-time recompilation work, ahead of Yuzu/Suyu. Its architecture is substantially closer to our desired translator than using an emulator's JIT/runtime as the foundation: AArch64 is decoded during the build, C is emitted, and a host compiler creates native code.

However, the supplied v190 snapshot is **not a strict-static, no-interpreter, native-NVN implementation out of the box**. It contains runtime dynamic dispatch/interpreter fallback, a Horizon HLE runtime, and a Maxwell GPU emulation stack. It is a candidate source of design ideas and potentially a translator starting point only after a detailed license/provenance review and a strict-static adaptation plan. No code from this archive has been copied into Racing 8 DX Recomp.

## Files inspected

- `DEVELOPER_GUIDE.md`
- `NOTICE.txt`
- `LICENSE.txt`
- `CHANGELOG_v190.txt`
- `switchrecomp.py`
- `a64.py`
- `codegen.py`
- `runtime/cpu.h`
- `runtime/gpu.h`
- `runtime/entry.c`

## Recompiler architecture observed

### Translation pipeline

The source describes the pipeline as AArch64 → C → native. `switchrecomp.py` loads the executable modules, invokes the analysis/code-generation code, emits C translation units, and invokes a host C compiler. Game code is compiled ahead of execution into a native module, separate from the runtime.

`codegen.py` discovers functions using executable metadata and control-flow analysis, including `.eh_frame` ranges, symbols, relocation targets, BL targets, entry points and explicit hints. It walks control flow, identifies basic-block leaders, emits C functions and splits output into chunks for parallel compilation.

This is a useful design reference for:
- build-time function discovery and code layout;
- recovering basic blocks and direct branches;
- splitting large output into compile units;
- reusing instruction translations when the encoding is independent of PC;
- keeping the generated game module separate from host services.

### Instruction templates

`a64.py` contains 52 registered instruction-pattern templates in this snapshot. That count is **not** proof of complete AArch64 coverage: each template may represent a family of encodings, and unsupported or architecturally invalid encodings can still be rejected by the decoder/template.

The file explicitly shares templates between static code generation and a dynamic fallback interpreter. In static mode, instruction fields are constants and can be folded into generated C. In dynamic mode, fields are decoded at runtime.

For AdvSIMD, some common operations are inlined by static templates, while less common groups call `swr_simd(c, M, <constant instruction word>)`. This is a native C semantic helper for a known instruction encoding, not by itself evidence of a general instruction interpreter. It still needs individual correctness, performance and policy review before any equivalent helper design is accepted here.

### Strict-static gaps

The current snapshot contains several behaviors that conflict with our required fail-closed static contract:

- `runtime/cpu.h` defines `CALLDYN` and `swr_lookup()`; when a translated function lookup misses, it returns `swr_interp_entry`.
- `codegen.py` emits `CALLDYN` for indirect calls/branches and targets not found in the statically discovered function set. Some generated function-entry paths also use dynamic dispatch when the entry address differs.
- `switchrecomp.py` generates and wires an interpreter into the module.
- `a64.emit_static()` can return `None` for an unrecognized or unsupported instruction; the code generator has an undefined-instruction runtime path rather than universally proving that every instruction was resolved at build time.

For Racing 8 DX Recomp, unsupported guest instructions must be diagnosed during translation and stop the build. The project may still use runtime control-flow dispatch when the destination is computed at runtime, but only to select an already compiled x86-64 AOT block/function from a bounded module registry. This is native-code dispatch, not an instruction interpreter: it must never decode guest AArch64 instructions or compile new code during gameplay. A lookup miss or out-of-range target must produce an explicit error or architecturally defined guest fault; it must not fall back to interpretation or JIT.

An indirect branch is not automatically impossible to support in a strict-static engine. Static analysis should recover known targets where possible; genuinely computed targets can use an AOT-only lookup table at runtime. The acceptance rule is that every executable target is already present in the compiled module set, and an unknown target fails closed. This preserves support for function pointers and jump tables without relaxing the no-interpreter/no-JIT requirement.

## Runtime and GPU boundary

The developer guide describes a Horizon HLE runtime (kernel, SVCs, IPC and services) and a Maxwell GPU emulation stack. The runtime source list in `switchrecomp.py` includes memory, kernel, IPC, audio, HID, filesystem, VI, nvdrv, GPU and loader components.

The supplied Vulkan v190 changelog describes a Windows-only experimental renderer based on ScarletNX's GPU front end and Vulkan renderer, with GPU engines, macro interpreter and ASTC decoder attributed to ports from Eden/yuzu. This is still a GPU-emulation path; it is not an NVN API translation into native Vulkan resources and commands.

Therefore, Racing 8 DX Recomp must not adopt this runtime or renderer wholesale. The target remains:
- the project's own guest execution/runtime interfaces;
- only the minimum title-specific services required by MK8D;
- NVN-to-Vulkan translation, not Maxwell register/pushbuffer emulation;
- no dependency on Yuzu/Eden source implementations.

## License and attribution review

The supplied snapshot declares AGPL-3.0 for SwitchRECOMP and has an additional `NOTICE.txt`. The NOTICE requires preservation of legal notices and author attribution, including a visible SwitchRECOMP credit and a startup screen/logo shown when the recompiler and each game built with it start.

The developer guide says third-party components retain their own licenses. The v190 changelog identifies `runtime/snxvk` as GPL-3.0 and attributes its GPU engines, macro interpreter and ASTC decoder to Eden/yuzu ports. Those components must be assessed separately; the top-level AGPL notice does not automatically relicense third-party code.

Before copying or adapting any SwitchRECOMP source, obtain a file-by-file provenance/license inventory and decide whether the AGPL and additional startup/attribution conditions are compatible with the distribution goals of this repository. Reading the source to understand its design does not mean its code has been imported.

## Proposed evaluation path

1. **Keep the current project pipeline labelled as legacy.** It still fetches a Suyu-derived tree and is not the intended final foundation.
2. **Build an independent comparison harness.** Use small synthetic AArch64 modules and compare emitted native behavior against a trusted architectural oracle in tests, not in the shipped runtime.
3. **Measure static coverage.** Record every instruction encoding, unsupported instruction, unresolved direct/indirect branch, relocation, import and dynamic target. Fail closed.
4. **Evaluate SwitchRECOMP's translator design against the existing exporter.** Compare function discovery, branch recovery, instruction coverage, code-size growth, compile time, peak memory and correctness using identical input modules.
5. **Do not import its runtime/GPU stack.** Design the narrow project runtime and native NVN-to-Vulkan layer independently.
6. **Resolve licensing before any source-level reuse.** Record the decision and required notices in this repository.
7. **Only select a backend after a reproducible MK8D export/build/boot and N100 benchmark.** No performance claim is valid based on source inspection alone.

## Acceptance criteria before SwitchRECOMP could become the translator base

- Strict static mode has no generated `CALLDYN`, no `swr_interp_entry`, no interpreter module and no runtime decoding of guest instructions.
- Every guest instruction in the selected MK8D builds is translated or causes a clear build failure.
- Direct branches, imports and relocations are validated during the build. Computed/indirect branches may use a bounded runtime lookup only into already compiled AOT code; a missing or out-of-range target must fault explicitly, never interpret or compile guest instructions. Cross-module targets must resolve through the validated compiled-module registry.
- Native semantic tests cover integer, floating point, AdvSIMD, memory ordering, atomics, exceptions and control flow.
- Generated modules use a documented ABI that the first-party runtime can load without emulator types.
- The same MK8D build passes real-game acceptance before performance comparisons are published.
- Benchmarks record translation time, peak compiler memory, native output size, CPU frame-time percentiles, GPU time, RAM and swap on the N100 target.

## Current status

- Source archive inspected: yes.
- SHA-256 recorded: yes.
- Static AOT architecture understood at a high level: yes.
- Strict-static compatibility proven: no.
- MK8D compatibility proven: no.
- Linux/N100 performance measured: no.
- Code imported from this archive: no.
- License compatibility for code reuse approved: no.

This audit updates the project's research priority only. It does not claim that the SwitchRECOMP backend has been integrated or that the Suyu-derived legacy engine has already been replaced.
