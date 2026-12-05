# Static native module loader — specification draft

**Date:** 2026-12-05  
**Branch:** `low-spec-optimization`  
**Status:** interface/behavior specification only; no loader implementation is present in this document.

This document defines the minimum contract to recover or reimplement the missing static module loader without guessing its ABI. It is based on call sites and generated-module code visible in patches `0001` and `0002`, and on the current module-guard and real-game acceptance scripts. Where those sources do not establish a detail, it is marked **unknown** rather than invented.

## 1. Intended execution model

Each game module is translated ahead of time from AArch64 to native x86-64 code and built as a host-loadable module (`recompiled_*.so` on Linux or `.dll` on Windows). The engine loads these already compiled modules; it does not translate guest instructions while the game runs.

The runtime may dispatch a computed guest PC to a block or function that already exists in a validated AOT module. That is an ordinary native-code lookup and is required for indirect calls, function pointers and jump tables. It is allowed only when:
- the destination is inside a registered executable range and resolves to an AOT-compiled native entry;
- the host does not decode the guest instruction or generate code at runtime;
- a missing, misaligned or out-of-range target causes an explicit failure/guest fault, never an interpreter or JIT fallback.

Direct-block chaining is also allowed when it calls already compiled native functions and preserves interrupt/SVC/dispatch-budget checks. The no-interpreter/no-JIT rule does not prohibit these AOT-only dispatch optimizations.

## 2. Facts established by the current integration patches

### Engine startup and registration call sites

Patch `patches/suyu/0001-static-explicit-content-and-dlc.patch` establishes the following call sequence:

1. The engine target is built with `KARTRECOMP_ENGINE=ON`, `SUYU_CMD_STATIC_RECOMP=1` and `SUYU_CMD_STATIC_RECOMP_STRICT=1`. The CMake comment says the engine itself contains no game code and loads user modules named `recompiled_*.so` / `.dll` from a module directory.
2. `KartStaticRecomp::CheckEngineModules(argc, argv)` is called early in startup, except for the special sysarchive-extraction tool path. A nonzero result is returned from startup.
3. `KartStaticRecomp::ForceHleApplets()` is called when strict static mode is compiled.
4. After content setup, `KartStaticRecomp::Register()` is called. In the `KARTRECOMP_ENGINE` target, a false result exits with code 4.

These are observed call sites, not recovered method implementations. This specification does not infer their exact signatures, internal side effects, search paths or error messages.

### Module version metadata

The same CMake hunk says the builder stamps `KARTRECOMP_ENGINE_VERSION` into each module's `module.json`. The visible module-guard test writes an `engineVersion` field and expects a mismatched value to be rejected with exit code 4.

The existing test also checks:
- no module directory: exit code 5 and a “No game has been built yet” message;
- an empty module directory: the same exit code/message;
- a module whose reported ABI is 99: exit code 4 and an ABI diagnostic;
- a module manifest with a different `engineVersion`: exit code 4 and a version diagnostic.

The test's tiny shared object exports `recomp_image_abi`, `recomp_image_lookup` and `recomp_image_set_base` only to reach the rejection path. This does **not** establish that those three exports are the complete successful-module ABI, nor does the current test exercise a valid module load.

### Generated AOT module entry points visible in patch 0002

The modified code generator emits or references the following interfaces in the generated runtime/module source:

- `recomp_image_run_slice(GuestContext*)`: executes the translated blocks for one module until the guest context halts, raises a pending SVC, exhausts its block budget, or block lookup stops.
- `recomp_image_set_base(uint64_t)`: sets the module's guest base and builds its block index before guest threads run.
- `recomp_image_entry()`: reports the module's guest entry PC.
- `recomp_image_extern_v1(...)`: installs a host-provided resolver used by generated code for cross-module native targets.
- Optional feature handshakes and checks are emitted by configuration, including ABI/features, direct-memory and whole-image code verification interfaces. Their exact enablement and compatibility rules must be read from the matching generated header before implementation.

The code generator's slice runner looks up a `BlockFn` in an index of already generated block functions and calls it. The cross-module resolver is likewise intended to return a native block/function entry. This is AOT code dispatch, not instruction interpretation.

Patch comments describe module order as `rtld`, `main`, `subsdk0...`, then `sdk`. Treat that as the observed expected NSO order and verify it against the exporter's actual module manifest before relying on it as a loader rule.

## 3. Required loader behavior

The implementation must eventually provide these behaviors. They are requirements for a future implementation, not claims about the missing source.

### Preflight

- Resolve the module directory deterministically from the supported command-line/configuration inputs.
- Reject absent or empty game-module sets with an actionable diagnostic.
- Parse the manifest strictly; reject malformed JSON, missing/empty version fields, unsupported schema versions if one is defined, duplicate module identities and paths escaping the module directory.
- Compare the manifest's `engineVersion` against the engine's compiled `KARTRECOMP_ENGINE_VERSION` before loading executable code.
- Validate the full expected module set and order for the selected game build. Do not infer completeness from filenames alone.
- Preserve the documented sysarchive-extraction exception without accidentally allowing a normal game launch to bypass module checks.

### Binary loading and registration

- Load only native host binaries for the current host architecture and platform.
- Validate every required exported symbol and ABI/version handshake before making any guest module callable.
- Validate that modules do not overlap in guest virtual address ranges and that all address arithmetic, section sizes and alignments are checked.
- Assign each module's guest base and call its base/index setup before starting any guest thread.
- Register the module's native slice runner and entry PC in the game's expected module order.
- Connect cross-module calls only through the validated AOT resolver. A target must resolve to a native entry in a registered module or be rejected explicitly.
- Validate optional features as a closed handshake: an engine must not assume a feature merely because an export exists, and a module must not enable a feature the engine does not implement.
- Preserve any code-integrity checks required by the generated modules; a changed game-code image must be rejected rather than running a stale native translation.

The precise binary loading API, guest base allocation strategy, segment/relocation format, manifest schema beyond `engineVersion`, complete export list, ABI numbers and failure semantics are **unknown from the present call sites**. Recover these from the original authored loader/exporter source or define them explicitly before writing implementation.

### Runtime execution and fail-closed policy

- Execute only host-native AOT code.
- Permit a runtime lookup for a computed guest PC only when it searches already compiled native code in validated module ranges.
- Never interpret AArch64 instructions, compile guest instructions, or invoke JIT during gameplay.
- A missing native target must not be treated as an empty successful call or silently skipped. The legacy patch contains an optional null-call recovery that advances to the guest link register and returns zero; that compatibility workaround must not be inherited by the final strict runtime. Null/invalid calls need an explicit error or guest exception policy.
- Do not use `RunFallback`, Dynarmic or an interpreter for a missing static block. A build may not claim “fully static” unless the acceptance report proves coverage for the tested game session.

## 4. Tests required before integration

The existing module-guard script covers only a subset of negative preflight checks. Add focused tests for:

1. A valid minimal native module loads, registers, receives its base and executes a synthetic AOT function.
2. Missing module, empty module directory, malformed manifest, missing version field and mismatched engine version.
3. Unsupported ABI, absent required export, incompatible optional-feature handshake and duplicate module identity.
4. Guest module order, address-range overlap, misaligned entry point, overflowed segment range and invalid relocation.
5. Direct cross-module native call and computed/indirect target lookup into another registered module.
6. Lookup miss, null function pointer and out-of-range target fail explicitly; none may be silently skipped or sent to a guest interpreter/JIT.
7. Code-integrity mismatch prevents execution.
8. A static-analysis check confirms the packaged engine has no reachable JIT/interpreter fallback path.

Tests 1, 4–8 are not covered by the current `tests/test_module_guard.sh` / `.ps1` dummy-module checks.

## 5. Acceptance gates

The loader is not complete when it merely opens a shared library. It is complete only when:

- a clean checkout can build the engine and exporter without creating placeholder source files;
- a minimal synthetic AOT module passes all loader/ABI/relocation/dispatch tests;
- the real game modules for the supported updates load in the documented order;
- the real-game acceptance test confirms the game session is fully covered by AOT code, with no interpreter/JIT path;
- missing or stale native modules fail before gameplay with useful diagnostics;
- the same build is reproducible on Linux and Windows, with the x86-64 baseline and optional CPU features explicitly gated.

N100 frame-time and memory benchmarks begin only after this functional acceptance gate. Synthetic code-generation smoke tests are not a substitute for a real N100 game run.

## 6. Unknowns and source-recovery checklist

Before implementation, recover or specify:

- exact `KartStaticRecomp` API and ownership/lifetime model;
- exact manifest schema, module naming/order and update-version mapping;
- required native exports and ABI/version compatibility rules;
- host dynamic-library loading/search path and module lifetime;
- guest virtual address allocation, segment permissions, mapping and relocation format;
- `GuestContext` layout/ABI and module entry/slice calling convention;
- cross-module lookup contract and semantics for function pointers/jump tables;
- optional fast-memory, code-guard and FP feature handshakes;
- exception/fault behavior for missing, null or invalid branch targets;
- shutdown/unload behavior and thread-safety guarantees.

Do not invent any of these details to make the project compile. If the original source cannot be recovered, write the ABI specification and synthetic fixture format first, then implement and test it as first-party code.

## 7. Evidence references

- `patches/suyu/0001-static-explicit-content-and-dlc.patch`: engine CMake target, version-stamped manifest comment, early module check, strict applet policy and module registration call.
- `patches/suyu/0002-host-hooks-and-nvn-trace.patch`: generated AOT module slice runner, native block index, module-base setup, cross-module native resolver and strict no-JIT behavior.
- `tests/test_module_guard.sh` and `tests/test_module_guard.ps1`: current negative ABI/version/empty-module checks.
- `tests/acceptance-linux.sh`: real-game acceptance requirement for a `fully static` coverage report and menu performance.
- `docs/STRICT_STATIC_LOADER_BLOCKER.md`: reproducible clean-checkout blocker and recovery status.

This document is a contract and investigation record only. It does not implement the loader, prove strict-static operation, or claim that the current Suyu-derived engine pipeline is independently buildable.


## 8. Recovered Windows loader and module-build history — 2026-12-05

The missing adapter's intended behavior is now better constrained by inspecting the exact pinned source commit `5949cab3ba93233ddd1c319bfc6f010f6cfa910a` in the canonical `suyu-emu/suyu-v0.0.4` repository. This was a narrow inspection of the existing module interface, not a choice to use Suyu as the new engine base.

### Existing Windows compatibility loader at the pinned revision

In `src/suyu_cmd/suyu.cpp`, the Windows compatibility path loads modules next to the executable, in this order:

`recompiled_rtld.dll`, `recompiled_image.dll` (guest `main`), `recompiled_subsdk0.dll` through `recompiled_subsdk9.dll`, then `recompiled_sdk.dll`.

It uses `LoadLibraryW` and resolves these core exports:
- `recomp_image_lookup(u64)`
- `recomp_image_set_base(u64)`
- `recomp_image_run_slice(void*)` (optional in the old path)
- `recomp_image_abi()`

The old source accepts ABI 5 or 6 and rejects a bundle that mixes ABI versions. It also negotiates optional ABI 6 interfaces when the module advertises them, including feature bits, fast-memory layout, generated code guard and exact floating-point state. The shared block lookup asks each registered module's `lookup(pc)`; when an entry is found, it returns that module's `run_slice` when available, otherwise the block function. A base-setter callback assigns the guest base to the module at the corresponding NSO load-order index.

This is the concrete historical ABI baseline. It is not automatically the final ABI for the independent runtime: the new runtime must define and version its own stable C ABI rather than inheriting emulator-specific `GuestContext` and feature layouts by default.

### Linux/shared-library experiment recorded by this repository

The original project documents a shared-library spike using `KARTRECOMP_MODULE_DIR` and filenames `recompiled_<module>.so`. `tools/spike/build-modules.sh` builds separate module projects for `rtld`, `main` (renamed to `image`), `subsdk0` and `sdk`; the top-level project comments also describe the wider supported name range through `subsdk9`.

The prior plan proposed extracting a cross-platform `LoadRecompModules(directory)` returning `LoadedModule` records with a library handle, lookup/run-slice callbacks, guest base and ABI. This is a documented design proposal, not a checked-in implementation of the missing `KartStaticRecomp` wrapper. The older plan proposed an engine manifest with `engineVersion`, `exportHash` and `unitCount`; the actual current `app/src/setup_pipeline.cpp` writer stamps only `engineVersion` and `update`. The loader must validate what the actual builder writes, not silently assume fields from an earlier plan.

The historical module-vs-static experiment in `docs/PIPELINE.md` reported 40,682 vs 38,045 core-0 samples (within its stated ~3% noise band) and both runs reported `fully static`. Those figures were from the project's previous test machine and scripted race; they are **not N100 measurements** and do not establish current clean-checkout reproducibility.

### Implications for the missing source

The current integration patch switches the engine path to `KartStaticRecomp::CheckEngineModules`, `ForceHleApplets` and `Register`, but neither patch 0001 nor the inspected repository's main branch adds `kart_static_recomp.cpp/.h`. The old Windows loader gives us a proven export/ABI reference; the Linux module directory and manifest behavior are documented; the missing first-party adapter still needs to be implemented or recovered and tested.

Do not port the entire old loader wholesale. Use its narrow ABI facts to define a platform-neutral loader boundary, then keep the new project's own AOT module contract independent of Suyu's runtime types.


## 9. Pinned-source existence check — 2026-12-05

The exact engine source pin was resolved in the canonical repository `suyu-emu/suyu-v0.0.4` at commit `5949cab3ba93233ddd1c319bfc6f010f6cfa910a`. At that exact commit, GitHub's repository contents API returns 404 for all three paths expected by patch 0001:

- `src/frontend_common/kart_static_recomp.cpp`
- `src/frontend_common/kart_static_recomp.h`
- `src/kartrecomp_static_recomp.cmake`

Patch 0001 references the CMake file and the two C++ files, but adds none of them. The CI fetch script currently checks for the C++ pair and exits before CMake configuration; it does not reach the missing CMake include. Therefore, supplying only the C++ pair would not be enough: the CMake include must also be recovered, supplied or removed as part of a corrected first-party build definition.

The old Windows loader in the pinned `src/suyu_cmd/suyu.cpp` is present and gives the DLL ABI reference described above. It does not supply the missing `KartStaticRecomp` adapter or a Linux `KARTRECOMP_MODULE_DIR` implementation. The repository's own `docs/PIPELINE.md` and `tools/spike/build-modules.sh` document the Linux shared-library experiment, but they are not implementation source for that adapter.

## Pinned loader ABI audit

The exact pinned Suyu revision has a Windows-only shared-library compatibility loader and a separate compiled-in static registry. Their interfaces and strict-mode gaps are documented in [PINNED_LOADER_ABI_AUDIT.md](PINNED_LOADER_ABI_AUDIT.md). The Windows DLL path is useful ABI evidence, but it is not the missing Linux `.so` loader or the first-party `KartStaticRecomp` implementation. Do not copy the newer Suyu static-registry ABI into this integration.
