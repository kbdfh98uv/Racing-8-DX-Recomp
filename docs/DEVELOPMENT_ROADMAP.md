# mk8dx-lite — 20-phase development roadmap

Documentation review: 2026-12-09; implementation snapshot `183097c`, active branch `low-spec-optimization`. Historical evidence is pinned to its own source revisions.

This is the canonical fork-specific plan. The upstream roadmap and older optimization logs are historical/contextual, not substitutes for these gates.

Target: low-end PCs with varied CPU, GPU and memory configurations. Optimize for portable x86-64 execution, compatible Vulkan graphics, low memory overhead and scalable worker budgets. Hardware-specific profiles and benchmarks are optional reference cases, not project-wide requirements. Minimum system requirements remain unverified.
Native AOT only, no guest interpretation/JIT or fallback, normal game speed,
single player, no frame generation, no HDR/DLSS requirement. Use only locally
supplied legal game data; no game modules, keys or firmware in published artifacts.

Status vocabulary: **Closed** means the scoped implementation milestone is
complete according to the working plan, not that the game or latest full engine
is certified. **Partial** means code exists but the gate remains open.
**Certification** means implementation/build exists but acceptance is outstanding.
**Pending** means the phase's main deliverable has not been achieved.

## Scope and gates

| Phase | Block | Status | Work and exit gate |
|---|---|---|---|
| 01 | 1 | Closed | Recover static loader and CMake integration; clean source build and loader guard. Historical Linux binary evidence: [phase 1](PHASE1_BINARY_VALIDATION.md). |
| 02 | 1 | Closed | Strict SO/DLL inventory, ABI6 validation, ownership and rollback; reject malformed/stale modules. [Phase 2 evidence](PHASE2_BINARY_VALIDATION.md); full Windows certification remains in 07. |
| 03 | 1 | Closed | Module bases, mapping and relocation ownership, imports, symbols and transactional writes; focused relocation CI [47678465584](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47678465584). Real title relocation acceptance remains in 07. |
| 04 | 1 | Closed | GuestContext ABI6 layout, native hooks and callbacks; [ABI CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47678465588) and [hooks CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47678465611). |
| 05 | 1 | Closed | DM1/GW1 direct-memory and whole-image guards, checked bounds and explicit rejection; historical synthetic positive/negative evidence in [phase 7](PHASE7_BINARY_VALIDATION.md). Later synthetic termination evidence is recorded in 07; full acceptance remains open. |
| 06 | 1 | Closed | AOT registry, native dispatch, publication and frontend callbacks without JIT; [dispatch CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47678465629), [frontend CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47702173022). |
| 07 | 1 | Certification | Historical corrupt-module termination regression resolved in synthetic engine CI [47737979395](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47737979395); later engine CI [47824569541](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47824569541) succeeded at `63f6cf0`. Latest patch stack must rebuild and pass its own gates; Windows engine and private title boot with complete AOT coverage remain open. |
| 08 | 2 | Closed | NSO/ELF parser, LZ4, symbols, SysV/GNU hash, RELA/REL/RELR and bounded malformed-input tests; private supplied title inventory passed 4/4 modules, 207399 relocations, zero errors or unsupported types. Scope is the supplied module set; any new module or update requires re-inventory. Production cross-module linker semantics remain in 12. |
| 09 | 2 | Closed | Whole-title CFG/native-address coverage: all four original modules compiled in the explicit experimental hosted model, 4,832,742 native entries, 66,765 unresolved sites checked, strict native-coverage certificate passed. Static uncertainty retained; production semantics remain open. [Evidence](PHASE09_EVIDENCE.md). |
| 10 | 2 | Closed | Scoped deterministic native lowering, entry wrappers, ABI6/SE1 integration and four-module native certificate; exact engine acceptance [48452160433](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48452160433). [Evidence](PHASE10_EVIDENCE.md). |
| 11 | 2 | Partial | **ACTIVE IMPLEMENTATION:** Scalar integer, NEON, FP and atomic coverage; differential tests including rounding, exceptions, exclusive/atomic memory behavior and title opcode inventory; zero unsupported reachable instructions for supported title modules. |
| 12 | 2 | Partial | Independent bundle builder/runner and coverage reports; replace external paths.exporter only after production manifest, static coverage, runtime and acceptance parity. No silent fallback to Suyu. |
| 13 | 3 | Partial | Independent scheduler, TLS, heap, events, RomFS and IPC prototypes; finish required services, synchronization, memory/exception semantics, bounded resources and title bring-up. |
| 14 | 3 | Partial | Independent NVN-to-Vulkan renderer: resources, shaders, synchronization, presentation and image correctness; no reliance on emulator GPU/runtime. Existing legacy renderer patches do not meet this gate. |
| 15 | 4 | Partial | Portable x86-64 codegen, host-supported ISA and CPU tuning, scalable thread budgets, hot/cold compilation and A/B profiling on low-end PCs; demonstrate reproducible CPU/frame-time gains without regressions. |
| 16 | 4 | Partial | Cross-vendor Vulkan profiles for integrated and entry-level discrete GPUs, pipeline/descriptor/transfer optimization and shader cache; certify correctness and performance on representative low-end hardware. |
| 17 | 4 | Partial | Bound RAM, shared GPU memory, allocations, cache sizes and worker counts; certify no OOM and controlled swap within the measured memory budgets of representative low-end PCs. |
| 18 | 5 | Pending | M1 menu without OOM; M2 three-lap race without crashes or swap-attributed stalls over 200 ms; M3 mean >=30 native FPS and 1% low >=24 at <=720p output and normal speed. Repeat matched runs on documented low-end configurations using the [benchmark protocol](LOW_END_BENCHMARK_PLAN.md). |
| 19 | 5 | Pending | Resolve remaining game/graphics/performance regressions; investigate M4 stable native 60 FPS at normal speed, not a guaranteed result or permission to alter simulation. |
| 20 | 5 | Pending | Publish a reproducible mk8dx-lite low-end PC build, checksums, documentation, provenance/license audit, complete CI and real-device benchmark evidence. No release until applicable gates pass. |

## Block status

- Block 1 (01–07): six scoped implementation milestones closed, one certification open.
- Block 2 (08–12): three closed, two partial; only phase 11 is active.
- Block 3 (13–14): two partial.
- Block 4 (15–17): three partial; preliminary optimizations are not measurements.
- Block 5 (18–20): three pending.

Totals: 9 closed / 7 partial / 1 certification / 3 pending. 45% of phase
milestones closed; not a percentage of code, effort or actual game readiness.

## Active implementation phase: 11

Phase 07 certification remains open (private-title boot and Windows engine), explicitly deferred, not waived. Phases 08 and 09 are closed for the inventoried private module set and scoped CFG/native-address coverage. Phase 10 is closed for its scoped native lowering and production SE1 ABI integration ([evidence](PHASE10_EVIDENCE.md)). Phase 11 owns architectural semantic correctness; [exit gates](PHASE11_EVIDENCE.md). Phases 12–17 retain earlier work but remain frozen until preceding implementation gates close. Phase 18–20 are acceptance phases and remain pending. Follow [CONTRIBUTING.md](../CONTRIBUTING.md).

### Phase 09 exit checklist (closed)

- [x] Run a fresh strict four-module ExeFS audit on exact candidate source (`bbb23c5`); all four modules analyzed, zero analysis errors, strict exit 1. Explicit experimental hosted-system mode covers every aligned text word, including terminal undefined entries.
- [x] Classify every remaining unknown word as code, data or exception with independently checkable encoding/structural evidence; all 78 residual words accounted for, no roots dropped. Guest exception delivery remains a separate open execution contract.
- [x] Account for required entry points and unresolved BR/BLR, including double-pointer and memory-loaded dispatch: explicit strict native-only dispatch coverage demonstrated by actual compiled binaries, 66,765/66,765 pending sites checked, no interpreter/JIT. No finite-target claim.
- [x] Account for FDE interval gaps, tail calls, non-returning paths and switch recovery: all FDE slots and catalog sites covered; no direct/fallthrough gaps, conservative entry envelope covers continuations without assuming returns; withdrawn proofs remain withdrawn.
- [x] Publish reproducible coverage counts, source revision, positive and negative tests and successful independent CI regression. Actual certificate at `3ab01bf`, exact independent unittest step passed; informational A/B pending at recording. Never publish private title bytes, addresses or raw reports.

Known unlowered semantics belong to phase 11 but must remain explicitly accounted for. Decoded-slot counts do not prove native execution.

### Current evidence and limitations

- Phase 08: four private modules inventoried, 207,399 relocation writes validated; this is not production loader parity.
- Phase 09: scoped native coverage certified at `3ab01bf`; 4,832,742/4,832,742 actual compiled entries and 66,765/66,765 unresolved indirect sites checked. Static-only audit still exits 1; strict native certificate exits 0 and production_ready remains false. See [detailed evidence](PHASE09_EVIDENCE.md). Phase 10 SE1 contract acceptance is scoped; phase 11 complete architectural semantics remain open.
- The dossier cross-check and native fast paths are implemented: [recompiler guide](../recompiler/README.md), [optimization evidence](NATIVE_FAST_PATHS_2026_12_09.md). The independent recompiler CI at `4d3fa3f` passed ([run](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48381068320)); this does not certify subsequent engine changes.
- Private-title boot, full production ABI parity and real-device performance still require exact-revision acceptance. No new phase is closed by the documentation reorganization or the broader hardware scope.

## Historical evidence

- [Phase 09 detailed evidence](PHASE09_EVIDENCE.md) — prior audit results, benchmarks and system contracts.
- [Legacy phase 18/18B experiments](LOW_SPEC_PHASE18B.md) — not canonical phase 18 acceptance.
- [Documentation index](README.md) and [historical repository audit](REPOSITORY_AUDIT.md).
