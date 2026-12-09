# mk8dx-lite — 20-phase development roadmap

Documentation review: 2026-12-09; implementation snapshot `af41b50`, active branch `low-spec-optimization`. Historical evidence is pinned to its own source revisions.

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
| 09 | 2 | Partial | **ACTIVE IMPLEMENTATION:** private root/PLT inventory, strict CFG audit, bounded wide and hoisted switch recovery. Complete whole-title CFG audit, classify inline data and tail/non-returning calls, prove remaining indirect targets or explicit native-only dispatch coverage. |
| 10 | 2 | Partial | Deterministic native C lowering, entry wrappers, block fusion and ABI bridge; complete required semantics, deterministic builds and strict native production ABI integration. |
| 11 | 2 | Partial | Scalar integer, NEON, FP and atomic coverage; differential tests including rounding, exceptions, exclusive/atomic memory behavior and title opcode inventory; zero unsupported reachable instructions for supported title modules. |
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
- Block 2 (08–12): one closed, four partial; only phase 09 is active.
- Block 3 (13–14): two partial.
- Block 4 (15–17): three partial; preliminary optimizations are not measurements.
- Block 5 (18–20): three pending.

Totals: 7 closed / 9 partial / 1 certification / 3 pending. 35% of phase
milestones closed; not a percentage of code, effort or actual game readiness.

## Active implementation phase: 09

Phase 07 certification remains open (private-title boot and Windows engine), explicitly deferred, not waived. Phase 08 is closed for the inventoried private module set. Phases 10–17 contain earlier work: retain it but freeze new feature development until the preceding implementation gates close. Phase 18–20 are acceptance phases and remain pending. Follow [CONTRIBUTING.md](../CONTRIBUTING.md).

### Phase 09 exit checklist

- [x] Run a fresh strict four-module ExeFS audit on exact candidate source (`8ef8708`); exit 1, all four modules remain blocked. The optional conservative full-text candidate envelope accounts for every decoder-supported aligned text address, not runtime reachability.
- [ ] Classify every remaining unknown word as code, data or exception with independently checkable evidence; never hide unknowns by dropping roots.
- [ ] Account for required entry points and unresolved BR/BLR, including double-pointer and memory-loaded dispatch: prove finite targets or explicit strict native-only dispatch coverage, without interpreter/JIT.
- [ ] Account for FDE interval gaps, tail calls, non-returning paths and switch recovery; preserve conservative roots and revalidate withdrawn edges.
- [ ] Publish reproducible coverage counts, source revision, positive and negative tests and successful independent CI. Never publish private title bytes, addresses or raw reports.

Known unlowered semantics belong to phases 10/11 but must remain explicitly accounted for. Decoded-slot counts do not prove native execution.

### Current evidence and limitations

- Phase 08: four private modules inventoried, 207,399 relocation writes validated; this is not production loader parity.
- Phase 09: strict audit at `8ef8708` remains blocked. Full-text candidate mode covers 354,808/354,808 raw dossier sites; all 78 nonlowerable unknown/unclassified words have architectural encoding evidence. Compiled compact lookup geometry passed 77,323,904 checks on GCC/Clang using synthetic ordinals, but 20 known-unlowered positions, exception delivery and 66,765 unresolved indirect sites still prevent actual full native-bundle certification. See [detailed evidence](PHASE09_EVIDENCE.md); candidate coverage is not native runtime certification.
- The dossier cross-check and native fast paths are implemented: [recompiler guide](../recompiler/README.md), [optimization evidence](NATIVE_FAST_PATHS_2026_12_09.md). The independent recompiler CI at `4d3fa3f` passed ([run](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48381068320)); this does not certify subsequent engine changes.
- Full patched-engine compilation, private-title boot, production ABI parity and real-device performance still require exact-revision acceptance. No new phase is closed by the documentation reorganization or the broader hardware scope.

## Historical evidence

- [Phase 09 detailed evidence](PHASE09_EVIDENCE.md) — prior audit results, benchmarks and system contracts.
- [Legacy phase 18/18B experiments](LOW_SPEC_PHASE18B.md) — not canonical phase 18 acceptance.
- [Documentation index](README.md) and [historical repository audit](REPOSITORY_AUDIT.md).
