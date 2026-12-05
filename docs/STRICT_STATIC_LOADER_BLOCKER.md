# Strict-static loader blocker — source audit

**Date:** 2026-12-05  
**Branch:** `low-spec-optimization`  
**Pinned integration source:** `dougchansan/suyu-v0.0.4` at `5949cab3ba93233ddd1c319bfc6f010f6cfa910a`  
**CI evidence:** [Linux low-spec engine run 47488317038](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47488317038)

## Executive finding

The current engine pipeline is blocked before CMake configuration. After cloning the pinned source, initializing submodules, applying patches 0001–0019, and overlaying the first-party runtime, `packaging/windows/fetch-fork.sh` checks for two required files and finds neither:

- `src/frontend_common/kart_static_recomp.cpp`
- `src/frontend_common/kart_static_recomp.h`

The fetch script exits with status 1 by design. The CI run confirms this exact result. No engine compile or module-coverage test ran in that workflow.

This is a real missing-implementation problem, not a dependency-download or compiler failure.

## Patch-set evidence

Inspection of the repository's patch sources found:

- `0001-static-explicit-content-and-dlc.patch` changes CMake to include `kartrecomp_static_recomp.cmake` and adds `../frontend_common/kart_static_recomp.cpp` to the `mk8d-engine` target. It also adds an include of `frontend_common/kart_static_recomp.h` to the frontend source.
- That patch does **not** add either required `kart_static_recomp` source/header file, nor does it add a frontend_common implementation file.
- `0002-host-hooks-and-nvn-trace.patch` adds hook-side interfaces whose comments explicitly identify `frontend_common/kart_static_recomp.cpp` as the implementation that owns the hook map / main-module hook registration. It does not add that implementation either.
- The remaining low-spec patches 0003–0019 apply successfully in CI and are not the cause of this stop.

This means the patch set contains call sites, build references and integration expectations for an authored strict-static loader, but the loader implementation is absent from the reproducible source set.

## What this does and does not prove

It proves that the current clean-checkout fetch pipeline cannot produce the engine from its declared pin and patches.

It does not prove that the intended loader design is impossible, nor that a matching implementation never existed in an untracked local workspace, a deleted branch, or another repository. No such source has yet been recovered or verified. The implementation must not be reconstructed by guessing from call sites alone.

It also does not establish that the current full engine is independent of Suyu. The build still fetches a Suyu-derived source tree and uses its integration types and selected libraries. The first-party `runtime/kart_runtime/` is a meaningful extraction, but it is not the whole execution stack.

## Recovery plan

1. Search reachable project history, branches, tags, release archives and documented build artifacts for the exact authored source. Record the source URL and commit SHA before considering recovery.
2. If found, compare the source against the call sites in patches 0001 and 0002; inspect the loader ABI, module registration, hook-map ownership, address-space setup, relocation behavior, imports, error handling and shutdown path.
3. Audit provenance and license compatibility. Do not copy an opaque binary or source from an unknown origin.
4. If no recoverable source exists, write a first-party loader specification before implementation. The specification must define module manifest format, module ordering, native entry points, image ABI, guest base-address assignment, relocation rules, cross-module calls, hook registration, memory permissions, thread entry and failure behavior.
5. Implement the loader in a standalone component with synthetic modules and tests. It must reject unknown ABI/features and unresolved symbols instead of falling back to JIT or guest instruction interpretation.
6. Integrate only after unit tests and module-guard tests pass. Then run the full real-game acceptance suite and publish its result.

## Non-negotiable constraints

- Do not remove the missing-file guard.
- Do not create empty or placeholder files to satisfy CMake.
- Do not label the current pipeline as buildable or independent until a clean checkout builds without relying on an emulator runtime.
- Do not introduce Suyu's JIT, Dynarmic, interpreter dispatch or emulated GPU as a fallback.
- Keep work on `low-spec-optimization`; do not push this investigation to `main`.

## Loader contract drafted — 2026-12-05

The call sites and generated-code interfaces have now been separated from unknown implementation details in [STATIC_MODULE_LOADER_SPEC.md](STATIC_MODULE_LOADER_SPEC.md). The specification records the verified preflight/registration call sequence, manifest version field, expected module ordering comment, AOT slice/dispatch interfaces and current negative-only module-guard coverage. It explicitly leaves signatures, manifest schema, memory mapping, relocations, complete exports and fault semantics unresolved until source recovery or an authored ABI design.

Important correction to the execution contract: a bounded runtime lookup into already compiled native AOT blocks is allowed for computed branches and cross-module function pointers. It is not an interpreter or JIT. A lookup miss must fail explicitly. The legacy null-call recovery in patch 0002, which skips a null indirect call by returning to its link register, is not acceptable in the final strict runtime.

The specification is documentation only; it creates no loader source and does not unblock the current CI job.


## Next engineering decision

The immediate next task is **source recovery or a first-party loader specification**, not performance tuning. Optimizing the renderer or compiler before the strict-static loader can be built and validated would produce measurements for an execution path that is not yet reproducible.


## Recovery search update — 2026-12-05

The current branch tree was checked for the missing filenames and matching frontend path; neither source file is present. Additional branch snapshots were checked:

- `main`: neither required filename nor a `kart_static_recomp` / `frontend_common` match in its recursive tree.
- `windows-port`: no matching path in its recursive tree.
- `android-port`: no matching path in its recursive tree.
- GitHub commit search for the exact term `kart_static_recomp` returned no matching commits.

The repository advertises a `backup/low-spec-before-v025b` branch, but its listed head could not be resolved by the commit/tree API during this check; that branch is **not** counted as inspected. This search therefore narrows the likely recovery options but does not prove the files never existed in an unpushed workspace, inaccessible history, or an external artifact.

The CI job log independently confirms all patches 0001–0019 applied before the explicit missing-source check failed. The subsequent CMake configure, engine/exporter compile, strict module guard and artifact steps were skipped. This is the reproducible blocker, not a compiler diagnostic.


## Static execution contract: AOT code dispatch is not interpretation

The loader/runtime may need to resolve a computed guest PC at runtime (for function pointers, virtual calls or jump tables). That is compatible with static recompilation only when the lookup selects a block/function that was already translated and compiled into a validated native module. The dispatcher must not decode the guest instruction at the destination, generate machine code, or transfer to an interpreter.

A lookup miss, an address outside all compiled guest ranges, or an ABI mismatch must be reported explicitly (or raised as the guest fault defined by the runtime contract). It must never silently execute an empty function, skip a call, or fall back to a JIT/interpreter. This permits efficient AOT block chaining and native function-pointer dispatch without weakening the project's no-interpreter/no-JIT rule.


## Pinned source inspection update — 2026-12-05

The pinned commit was resolved under the canonical repository `suyu-emu/suyu-v0.0.4` (the old `dougchansan/suyu-v0.0.4` URL redirects there). At the exact commit `5949cab3ba93233ddd1c319bfc6f010f6cfa910a`, the following all return 404:

- `src/frontend_common/kart_static_recomp.cpp`
- `src/frontend_common/kart_static_recomp.h`
- `src/kartrecomp_static_recomp.cmake`

Patch 0001 references the first two from the C++ target and the CMake include from `src/suyu_cmd/CMakeLists.txt`, but does not add any of these files. Current CI stops earlier on the C++ pair. Even after those two files are supplied, CMake configuration will encounter the missing `src/kartrecomp_static_recomp.cmake` include unless the build definition is corrected too.

The pinned `src/suyu_cmd/suyu.cpp` does contain an existing Windows DLL compatibility loader with the module naming order and native exports documented in [STATIC_MODULE_LOADER_SPEC.md](STATIC_MODULE_LOADER_SPEC.md) and [PINNED_LOADER_ABI_AUDIT.md](PINNED_LOADER_ABI_AUDIT.md). That is a narrow historical ABI reference, not the missing platform-neutral `KartStaticRecomp` implementation. The original project's `docs/PIPELINE.md` records a Linux `.so` spike under `KARTRECOMP_MODULE_DIR`, and its earlier builder plan proposes `LoadRecompModules`; neither document is the actual loader implementation. No code has been copied from the Suyu tree.

**CMake qualification:** `0001` places the missing `kartrecomp_static_recomp.cmake` include inside the conditional `if (SUYU_CMD_RECOMP_DIR AND EXISTS "${SUYU_CMD_RECOMP_DIR}/recomp_registration.c")`. The current Linux engine workflow does not pass `SUYU_CMD_RECOMP_DIR`, so this missing helper is a separate blocker for the optional compiled-in static-registry target, not the cause of the default `mk8d-engine` CI configure. The missing C++ implementation pair remains the immediate engine blocker.
