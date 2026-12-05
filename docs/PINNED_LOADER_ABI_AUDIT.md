# Pinned Suyu loader ABI audit

**Date:** 2026-12-05  
**Branch:** `low-spec-optimization`  
**Pinned source:** `suyu-emu/suyu-v0.0.4` at `5949cab3ba93233ddd1c319bfc6f010f6cfa910a`  
**Purpose:** record the exact loader behavior available in the pinned source before implementing the missing first-party `KartStaticRecomp` layer.

This is a source audit, not an implementation and not proof that the Racing 8 DX engine currently builds.

## 1. Two distinct module paths exist in the pinned source

### Compiled-in static registry

The pinned `src/suyu_cmd/suyu.cpp` declares `SuyuRecompStaticModule` and consumes `suyu_recomp_static_modules_v4(unsigned*)` when `SUYU_CMD_STATIC_RECOMP` is defined. Its modules are compiled into the executable through `SUYU_CMD_RECOMP_DIR` and `recomp_registration.c`.

The registration struct contains:

- `name`
- `lookup(u64)`
- `set_base(u64)`
- `run_slice(void*)`
- `image_abi()`

This is the compile-time static-library route. It does not load per-game shared objects at runtime.

### Windows shared-library compatibility path

The same pinned `suyu.cpp` has a separate Windows-only path under `#ifdef _WIN32`. It searches beside the executable for these files in NSO load order:

1. `recompiled_rtld.dll`
2. `recompiled_image.dll` (the main module)
3. `recompiled_subsdk0.dll` through `recompiled_subsdk9.dll`
4. `recompiled_sdk.dll`

For each library it obtains:

- Required in practice: `recomp_image_lookup`
- Base setter: `recomp_image_set_base`
- Optional in this compatibility implementation: `recomp_image_run_slice`
- ABI query: `recomp_image_abi`
- Optional correctness guard: `recomp_image_guard_v2`

For ABI 6 it additionally queries `recomp_image_features`, `recomp_image_fastmem_v1`, and, when advertised, `recomp_image_guard_gen_v1` and `recomp_image_fpx_v1`.

**Important:** this compatibility path is Windows-only in the pinned source. It is not a Linux `.so` loader and does not implement `KartStaticRecomp`.

## 2. ABI and feature negotiation observed in the pinned source

The pinned host accepts ABI 5 or ABI 6, but rejects a bundle that mixes ABI versions. ABI 6 requires a feature registry and a successful fast-memory layout handshake. Unknown advertised features are rejected. Guard-generation and FPX1 handshakes are required when the corresponding feature bits are advertised.

The feature negotiation order matters:

1. Read and validate ABI.
2. For ABI 6, read feature bits and reject unsupported bits.
3. If GuardGen1 is advertised, require its host-version handshake.
4. Require the FastmemV1 layout handshake.
5. If ExactFpX1 is advertised, require its FP-layout handshake and ensure the bundle does not mix FPX1 and non-FPX1 modules.
6. Negotiate the optional guard-v2 handshake across the complete bundle.

Do not copy just the ABI integer check and omit the feature handshakes. A module compiled for a different host layout must not be called.

## 3. Runtime registration observed in the pinned source

After loading, the host installs a combined lookup through `Core::SetRecompLookup`. The existing implementation asks module lookup functions in registration order until one returns a native block. It enables long slices only when every module has ABI >= 4 and a non-null `run_slice`. It then configures code-guard state, fastmem readiness, generation-guard modules, and FPX1 readiness.

The base setter routes each guest image base to the module at the corresponding load-order index and calls that module's `set_base` before guest execution.

This is native AOT dispatch: the host selects an already compiled native block. It is not guest-instruction interpretation or runtime code generation.

## 4. Existing behavior that must be strengthened for strict mode

The legacy Windows compatibility path is permissive in ways that are unsuitable for the final strict loader:

- A failed `LoadLibraryW` logs a warning and continues.
- A library with no `recomp_image_lookup` is not registered, rather than causing an immediate bundle failure.
- The loop does not itself prove that every expected module is present.
- The legacy combined lookup returns null on a miss; the engine's strict runtime must turn an unresolved native target into an explicit fault/error, never JIT or interpreter fallback.
- The Windows path does not validate the project's `module.json` engine-version stamp. That is a separate Racing 8 DX contract.

The first-party loader must fail closed: validate the complete module set, version stamp, required exports, ABI, features and base-registration state before any guest thread can execute.

## 5. What the project still needs to implement

The current Racing 8 DX patches call `KartStaticRecomp::CheckEngineModules(argc, argv)`, `ForceHleApplets()`, and `Register()`. The patch set also references the missing `src/frontend_common/kart_static_recomp.cpp/.h` and `src/kartrecomp_static_recomp.cmake`.

The current project documentation describes Linux `.so` modules in `KARTRECOMP_MODULE_DIR`, while the pinned Suyu source only supplies the Windows `.dll` compatibility implementation and the separate compiled-in registry. The missing layer therefore needs a deliberate cross-platform implementation; it cannot be recovered by simply enabling the pinned Windows block on Linux.

Before writing the loader, inspect the generated module's actual ABI-6 headers and all patch-0002 hook call sites. The exact manifest schema, module completeness rules, hook ownership/lifetime and strict lookup-fault path must be implemented against those interfaces, not guessed from filenames.

## 6. N100 optimization constraints for the loader

The Intel N100 has four Gracemont E-cores and limited memory. Loader optimization should prioritize:

- Perform filesystem, JSON, symbol and ABI validation once during startup, not in the guest dispatch hot path.
- Freeze the module table before guest threads start; make dispatch read-only and lock-free afterward.
- Avoid allocations, string operations and logging in the block-lookup hot path.
- Keep the common lookup path short, but do not add a cache or guessed address-range index until correctness and hit/miss behavior are measurable.
- Preserve a compatibility x86-64 baseline. Treat x86-64-v3 as an optional separately built candidate only after verifying CPU support on the actual host.
- Measure startup time, RSS/PSS, lookup cost and native frame time independently. A synthetic lookup microbenchmark is not a game-performance result.

No N100 performance improvement is claimed by this audit.
