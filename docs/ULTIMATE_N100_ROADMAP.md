# ULTIMATE N100 — 20-phase development roadmap

Snapshot: 2026-12-07, reviewed source through `79b209b`, active branch `low-spec-optimization`.
This is the canonical fork-specific plan. The upstream roadmap and older ten-sprint
optimization logs are historical/contextual, not substitutes for these gates.

Target: Intel N100, four Gracemont cores, Intel UHD / Mesa ANV, 4 GB RAM, Linux x86-64.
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
| 05 | 1 | Closed | DM1/GW1 direct-memory and whole-image guards, checked bounds and explicit rejection; historical synthetic positive/negative evidence in [phase 7](PHASE7_BINARY_VALIDATION.md). Latest negative engine termination regression remains open in 07. |
| 06 | 1 | Closed | AOT registry, native dispatch, publication and frontend callbacks without JIT; [dispatch CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47678465629), [frontend CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47702173022). |
| 07 | 1 | Certification | Historical corrupt-module termination regression resolved in synthetic engine CI [47737979395](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47737979395); later engine CI [47824569541](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47824569541) succeeded at `63f6cf0`. Latest patch stack must rebuild and pass its own gates; Windows engine and private title boot with complete AOT coverage remain open. |
| 08 | 2 | Closed | NSO/ELF parser, LZ4, symbols, SysV/GNU hash, RELA/REL/RELR and bounded malformed-input tests; private supplied title inventory passed 4/4 modules, 207399 relocations, zero errors or unsupported types. Scope is the supplied module set; any new module or update requires re-inventory. Production cross-module linker semantics remain in 12. |
| 09 | 2 | Partial | Primary focus: private root/PLT inventory, strict CFG audit, bounded wide and hoisted switch recovery. Complete whole-title CFG audit, classify inline data and tail/non-returning calls, prove remaining indirect targets or explicit native-only dispatch coverage. |
| 10 | 2 | Partial | Deterministic native C lowering, entry wrappers, block fusion and ABI bridge; complete required semantics, deterministic builds and strict native production ABI integration. |
| 11 | 2 | Partial | Scalar integer, NEON, FP and atomic coverage; differential tests including rounding, exceptions, exclusive/atomic memory behavior and title opcode inventory; zero unsupported reachable instructions for supported title modules. |
| 12 | 2 | Partial | Independent bundle builder/runner and coverage reports; replace external paths.exporter only after production manifest, static coverage, runtime and acceptance parity. No silent fallback to Suyu. |
| 13 | 3 | Partial | Independent scheduler, TLS, heap, events, RomFS and IPC prototypes; finish required services, synchronization, memory/exception semantics, bounded resources and title bring-up. |
| 14 | 3 | Partial | Independent NVN-to-Vulkan renderer: resources, shaders, synchronization, presentation and image correctness; no reliance on emulator GPU/runtime. Existing legacy renderer patches do not meet this gate. |
| 15 | 4 | Partial | Gracemont codegen, thread budget, hot/cold compilation and A/B profiling of all four cores; demonstrate reproducible CPU/frame-time gains without regressions. |
| 16 | 4 | Partial | Intel UHD/Mesa ANV profile, pipeline/descriptor/transfer optimization and shader cache; certify GPU correctness and performance on real N100. |
| 17 | 4 | Partial | Bound RAM, shared GPU memory, allocations, cache sizes and worker counts; certify no OOM and controlled swap on 4 GB hardware. |
| 18 | 5 | Pending | M1 menu without OOM; M2 three-lap race without crashes or swap-attributed stalls over 200 ms; M3 mean >=30 native FPS and 1% low >=24 at <=720p output and normal speed. Repeat matched runs. |
| 19 | 5 | Pending | Resolve remaining game/graphics/performance regressions; investigate M4 stable native 60 FPS at normal speed, not a guaranteed result or permission to alter simulation. |
| 20 | 5 | Pending | Publish one reproducible ULTIMATE N100 build, checksums, documentation, provenance/license audit, complete CI and real-device benchmark evidence. No release until applicable gates pass. |

## Block status

- Block 1 (01–07): six scoped implementation milestones closed, one certification open.
- Block 2 (08–12): one closed, four partial; current development priority.
- Block 3 (13–14): two partial.
- Block 4 (15–17): three partial; preliminary optimizations are not measurements.
- Block 5 (18–20): three pending.

Totals: 7 closed / 9 partial / 1 certification / 3 pending. 35% of phase
milestones closed; not a percentage of code, effort or actual game readiness.

## Current evidence and next work

**Latest review (2026-12-07):** the implementation-status table above supersedes
older progress notes below. Historical statements of pending CI or phase 08
inventory are dated evidence, not current blockers. The current delivery focus is
phase 16/17 on the existing engine in parallel with the independent phase 09–14
work. The independent renderer/exporter are not replaced by legacy renderer patches.

Independent recompiler: [56/56 CI tests](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47707125296)
at baseline fb9b6a5. Includes ELF/NSO symbol discovery, conditional compares,
extended multiplication, NEON comparisons and permutations. Synthetic correctness
only; no title opcode coverage percentage or N100 FPS inferred.

Priority: expand semantic and CFG coverage (08–11), build explicit coverage
accounting and production-exporter integration gates (12), then complete
independent runtime and renderer (13–14). Maintain the resolved 07 synthetic negative gate on every new engine identity;
real title and Windows acceptance remain open. Do not declare any partial phase
closed without updating this document with its exit-gate evidence.

M1, M2, M3 and M4: all **unverified**. See [benchmark protocol](N100_BENCHMARK_PLAN.md).
The original ten-sprint optimization package is historical; the 20-phase plan
is the active engineering and release authority. Update this table with every
milestone, including commit/CI references and blockers.

### Coverage accounting follow-up

Phase 09/12 prerequisite: the CFG summary command and per-module bundle metadata now distinguish decoded supported/unsupported slots from unclassified executable slots and report unresolved edges. No inferred percentage of title code or production compatibility. New CI pending at integration.

### Phase 09 milestone: guarded switch tables

Implemented bounded signed-offset jump-table recovery with strict guard, immutable data, no relocation overlaps, executable-target validation and final predecessor revalidation. Synthetic native execution and rejection tests added; CI pending. Phase remains partial until other required title patterns and full private-module analysis pass.

### Block 2 structural milestone: full private ExeFS audit

A single offline command now analyzes every available module, reports per-module and aggregate decoder coverage, ranks unsupported encodings and exposes analysis errors instead of stopping at the first module. This makes subsequent semantic work evidence-driven on private title data. Synthetic integration tests added; real title audit and production replacement remain pending.

### Block 3 / phase 13: bounded handle table contribution

Imported the user-supplied standalone `runtime/kart_runtime/handle_table.h` and `tests/test_handle_table.cpp`. Fixed reserved-bit-29 validation and documented/tested finite generation wrap. Local standalone tests passed GCC, Clang ASan/UBSan and GCC TSan. NativeKernel still uses its original table; plain-handle compatibility, explicit exhaustion propagation, service rollback and kernel/FS integration tests remain prerequisites. Phase 13 remains partial; phase 14 unchanged. Block 2 baseline: 65/65 tests passed (CI [47708920685](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47708920685)).

### Block 2 priority: relocation preflight (phases 08/12)

Split relocation planning from guest-memory allocation; index exports once, preserve existing experimental scope ordering, and expose optional whole-ExeFS cross-module preflight with actionable failures. Invalid imports/destinations fail before guest memory allocation. Added regression tests for native memory equivalence, duplicate/unsupported relocations, scope ordering and full audit. CI pending; private real-title audit and exact dynamic-linker parity remain open. Block 2 is the primary development focus; block 3 contributions are reviewed separately.

### Phase 08 focused milestone: packed and implicit relocation metadata

Added standard RELR dynamic/section parsing and bounded bitmap expansion, plus full-word REL dynamic/section/PLT parsing. Canonical addends come from mapped initial bytes or BSS. Added malformed-input and end-to-end synthetic NSO relocation tests. Phase remains partial pending CI, extended format validation and private title inventory. No changes to decoder, generator or runtime.

### Phase 08 focused milestone: independent linker fixtures and metadata consistency

Added checks for NSO header/dynamic hash agreement, header-only NSO symbol metadata, full instruction entry bounds, cumulative symbol limits and mapped-versus-section relocation bytes. Added genuine Clang/LLD AArch64 ELF fixture comparisons (SysV/GNU/both, mixed RELA/RELR, sectioned and sectionless) and malformed metadata tests. CI pending. Private title inventory remains the phase exit gate.

### Phase 08 exit-gate tooling

Added a dedicated phase-8-only `inspect_exefs.py` inventory command, independent of CFG/translation/runtime. It summarizes present modules and relocation types without disclosing symbol names or bytes and distinguishes unknown relocation classes from parser errors. Fixed premature rejection of large dynamic-table containing segments with early terminators. Phase 8 status stays partial until the independent CI and private title inventory pass; no progress inferred for other phases.

Phase 8 validation evidence: [75/75 passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47710852265) for REL/RELR; [78 passed, one skipped](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47710994162) for metadata consistency. The real-linker test was skipped because Clang/LLD were not both present; CI now explicitly installs and verifies both tools before the test suite. Do not count the skipped test as certified. The private title inventory remains required, independent of the other phases.

### Phase 08 acceptance hardening

82/82 prior tests passed, including the real-linker fixtures ([CI 47711160073](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47711160073)). Corrected REL JUMP_SLOT addend per Arm AAELF64, extended ELF numbering and symbol section metadata, bounded symbol names, validated PT_DYNAMIC mapped/file identity and rejected unsupported packed platform tags explicitly. Added acceptance tests. No changes to other phases; private title inventory remains unavailable and must not be inferred from synthetic fixtures.

### Phase 08 acceptance review

Sectioned ELF dynamic metadata now cross-checks the actual dynsym/dynstr sections, hash counts and mapped bytes, and requires dynamic relocations to link to the correct dynamic symbol table. Unsupported packed/platform relocation sections fail explicitly. Added negative fixtures. This is parser acceptance, not runtime symbol-resolution certification. Remaining commercial-input gate: run `python3 recompiler/inspect_exefs.py --exefs /private/exefs` against the complete legally obtained title ExeFS and inspect the result; no commercial files were available for this review. The phase cannot be certified for the title solely from CI.

### Block 2 resumption — phase 09

Phase 08 final synthetic suite [87/87 passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47714371638), no skips; private title inventory still pending. Work resumes on other block 2 phases without weakening that gate. Phase 09 now recognizes compact byte/halfword jump tables and ADRP+ADD address materialization, with native execution and rejection tests pending CI.

### Block 2 / phase 12: build-time relocation acceptance gate

Added opt-in relocation validation before native bundle compilation/publication, including failure before compiler invocation and a manifest record for a validated experimental plan. Also tightened phase-09 compact-switch proof to reject intermediate ADRP register clobbers. CI pending; production exporter remains unchanged.

### Block 2 / phases 10–11: scalar integer-to-FP conversion

Added SCVTF/UCVTF for W/X to S/D, exact nearest-even bit conversion and FPSR.IXC handling, with GCC/Clang differential tests including boundary/halfway values, zero register and unsupported FPCR rejection. CI pending. Nondefault rounding modes and other conversion families remain open.

### Phases 10–11: reverse scalar conversions

Baseline [90/90 tests](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47714974685) certified compact switch recovery, build relocation gate and SCVTF/UCVTF. Implemented FCVTZS/FCVTZU with exact bit decomposition, saturating conversion and exception flags, plus differential tests. CI pending. No claim of full FP coverage.

### Phase 12: preflight and bundle artifact integrity

Bound validated relocation input hashes to subsequent translation, reject output aliases into source directories, and verify generated source/header/metadata hashes before native loading. Added negative tests for changed preflight input, output symlinks and altered artifacts. CI pending; experimental manifest remains explicitly incompatible with the production engine.

### Phase 12: hosted ABI and translated-word verification

[94/94 tests](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47715378871) certified preceding conversion and artifact changes. Added experimental layout negotiation and translated-word verification, validated by the runner before dispatch; new actual C-to-C++ host ABI fixture tests. Production loader audit confirms mandatory FM1 and other negotiated contracts remain outstanding. No production ABI export or false feature declaration. CI pending.

### Phase 12: FM1 static read path and layout query

Prior hosted ABI and translated-word check [95/95 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47716041985). Implemented FM1 exact layout query and conservative direct read helper; stores/exclusives remain callbacks pending guard/monitor contracts. Added isolated exhaustive page-offset and invalid layout tests; CI pending. Per development directive, defer live binary debugging and title/engine runtime acceptance until implementation phases are built. No production feature/ABI advertisement yet. Next static requirement: GG1/GW1 code guard contract.

### Phase 13 contributor follow-up (separate from Block 2)

Imported the NativeFs shared capacity portion of the supplied patch, added zero-capacity and rejected-directory tests and a static C++ test entry in independent CI. Remaining HandleTable/NativeKernel/GameKernel changes are not yet merged. Block 2 remains primary; FM1 previous CI [96/96 passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47716469465). No live binary debugging.

### Phase 12: static GG1/GW1 module contracts

Added opt-in generation guard v2 negotiation, per-instruction verify-always/cached generation checks, explicit mapping validity, rebase cache reset, and exact whole-translated-image verification through the GW1 export. Added isolated GCC/Clang fixtures for invalid version, cache hit, generation bump, corruption, suffix entry, invalid mapping, concurrent-generation-change detection and rebasing. Host lifecycle/watch/invalidation parity and production ABI publication remain separate requirements. CI pending. No live game or engine debugging.

### Phase 12: static host generation lifecycle

[98/98 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47717985078) for prior GG1/GW1 module-side contracts. Added fixed-capacity host generation controller with transactional registration, one-shot proof-gated activation, page-rounded invalidation, sticky unsafe mappings, no generation wrap and explicit retirement. Static C++ fixtures cover positive and negative lifecycle cases. Production mapping provenance/watch hooks and ABI publication remain open; no live debugging. Host controller lives under `recompiler/` to avoid overlapping Block 3 contributor changes.

Phase 12 follow-up: added static `GuardMappingProof` over a complete sorted mapping snapshot, including cross-table physical alias detection, page coverage and permission/exposure checks, bounded comparison work and synthetic controller activation tests. Actual mapping collection and watch installation still deferred. CI pending.

### Phase 12: production ABI candidate source

[100/100 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47719090347) including host mapping proof. Added opt-in ABI6 source variant with FM1/GG1 negotiation, explicit guard-v2 and base readiness gates, private internal lookup and positive/negative C fixtures. No production manifest, exporter switch or live engine validation. Default build path unchanged. CI pending.

Phase 12 follow-up: added exact production manifest serialization and candidate-only inventory preview, tested against the actual loader header extracted from patch 0024, including malformed input, symlink, extra-file and overwrite rejection. The builder still does not publish module.json/module.pending.json for independent modules. Also gate retained native entry pointers after negotiation revocation. CI pending; remaining exporter integration and host mapping/watch lifecycle wiring are deferred static tasks, title/engine acceptance later.

### Phase 12: integrated offline candidate builder

[103/103 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47719392009) for prior manifest/ABI work. Added explicit candidate build mode with mandatory authoritative inventory, mandatory relocation preflight, ABI6 candidate generation and digest-bound candidate manifests. Output names deliberately exclude every engine/experimental runner acceptance stamp. Unit tests inspect compiled exports without loading the library and reject incomplete inventories and unresolved imports before compiler selection. CI pending. Production setup pipeline remains on existing exporter; no game debugging.

### Phases 09–11: expanded NEON integer semantics

Added ten vector instruction families (SMAX/SMIN/UMAX/UMIN/ABS/NEG/CNT/NOT/CLZ/CLS), valid arrangement checks, unsigned wrapping semantics and alias-safe lowering. Added differential fixtures across widths, arrangements, overlap, signed limits, random data and preserved flags. No live binary debugging. CI pending.

### Phases 09–11: NEON saturating arithmetic and variable shifts

Added SQADD/UQADD/SQSUB/UQSUB and SSHL/USHL vector forms, unsigned overflow-safe lowering and sticky QC, with differential edge/random fixtures. Verified representative instruction encodings with Clang AArch64 assembler; full synthetic CI pending. No live title execution.

Phases 09–11 follow-up: added ten widening/narrowing NEON families including *2 variants and sticky QC. Representative encodings cross-checked with Clang AArch64 assembler; edge/random Python-reference native fixtures cover overlap, upper-half semantics and reserved arrangements. CI pending.

### Phases 09–11: immediate NEON shifts

[108/108 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47720282090) for prior saturating and widening/narrowing operations. Added eleven immediate shift families including rounded, accumulated and bit-insert forms; checked representative encodings with Clang AArch64 assembler. All legal immediate counts decoded in fixtures, with representative edge counts compiled and compared against Python integer semantics. CI pending. No title execution or renderer changes.

### Phases 09–11: NEON multiply-accumulate and integer reductions

Added eighteen vector instruction families for MAC, pairwise and across-vector reductions, including widening upper-half variants. Representative encodings assembled independently with Clang AArch64; native fixtures compare against Python integer references. CI pending. No live game execution or Block 3 changes.

### Phases 09–11: exclusive register pairs

[110/110 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47721731255) for previous NEON MAC/reduction additions. Added LDXP/LDAXP/STXP/STLXP with ABI6 pair callback lowering, explicit experimental extension negotiation, alignment and fault handling, and synthetic C/C++ monitor fixture. No changes to Block 3 runtime. Pair callbacks still need wiring in the experimental runner; static CI pending.

Phases 09–11 follow-up: wired exclusive-pair callbacks to the isolated experimental runner and gated them via an explicit runner capability query. Added synthetic NSO fixtures for successful pair reservation/store, missing reservation, misalignment and read-only store failure. The production monitor/runtime remains outside this change. CI pending.

### Phases 09–11: experimental LSE atomics

[112/112 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47722191870) for exclusive pairs and runner wiring. Added ten LSE single-register families, independently assembled representative encodings, and explicit versioned callback negotiation without ABI6 changes. Cooperative runner uses complete permission checks and one RMW/CAS operation; production candidates fail closed on LSE because no production atomic callback exists. Added decoder/callback and native memory differential fixtures. CI pending; CASP and concurrent production runtime semantics remain open. No Block 3 renderer changes.

### Phases 09–11: scalar FP conversion rounding

Added eight scalar FCVT families with nearest-even, nearest-away and directed rounding. Unified exact bit-level rounding with existing truncation helper, preserving default-FPCR and non-subnormal scope. Added independent rational-arithmetic reference tests and verified representative instruction encodings with Clang AArch64. CI pending; LSE previous CI also pending. No live title execution or Block 3 changes.

### Phases 09–11: scalar FRINT and FPCR rounding selection

[115/115 tests passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47723111008) for prior FCVT rounding. Added seven scalar FRINT families, including FRINTI/X selected by all four FPCR.RMode settings, exact bit-level rounding, signed zero, NaN and FPSR behavior. Representative raw encodings independently assembled with Clang AArch64, and rational-reference test fixtures added. CI pending. Other FPCR fields, subnormals, fused arithmetic and production LSE remain open. No title execution or Block 3 changes.

### Block 2 performance consolidation

FRINT CI 47724213976 failed GCC misleading-indentation on generated C; fixed with an explicit braced return. Prior baseline remains 115/115. Replaced dense per-PC dispatch metadata with adaptive contiguous-run index and separate function/word arrays (12N+16R bytes versus 24N), preserving sparse fallback, exact code guards and full ABI6. Lowered selected integer NEON operations directly to baseline SSE2, preserving scalar differential path. No FPS claims; synthetic A/B benchmark and full CI required, then physical N100 validation. Block 3 unchanged.

Performance follow-up: added repeatable emitted-code A/B benchmark with semantic checksums, separate lookup/dispatch/vector workloads, six measured repetitions after warm-up, compiler/file-size metadata, and an informational CI step. Added adaptive dispatch/ABI tests and scalar/SSE2 byte-for-byte context comparisons. Optional N100 Alder Lake tuning keeps portable ISA baseline and strict FP flags. No measured game performance or physical N100 certification inferred.


#### Measured native A/B evidence

[Independent recompiler CI 47725973683](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47725973683), code revision `20dfd32`: **119 tests passed**, GCC/Clang fixtures, 113.320 seconds. FRINT and compact verification warning regressions corrected without weakening Werror. The benchmark step completed successfully on the CI x86-64 host (GCC 13.3, -O2, portable x86-64 ISA, six measured samples after one warm-up):

| Synthetic workload / artifact | Baseline | Compact index | Compact + SSE2 |
|---|---:|---:|---:|
| Random dense lookup, ns/call | 45.321 | 1.297 | 1.295 |
| Scalar branch-heavy dispatch, million guest instructions/s | 164.892 | 566.013 | 573.728 |
| Integer vector loop, million guest instructions/s | 102.245 | 102.515 | 375.268 |
| Dispatch metadata, bytes | 13848 | 6940 | 6940 |
| Native benchmark executable, bytes | 219328 | 215256 | 215304 |

All three versions produced identical benchmark state checksums `[1024000,16557819151151915142,7378833629891838617]`. This is an actual timed benchmark of generated native code, not a projected game result. The dense lookup represents one contiguous run and is not representative of arbitrary sparse modules; the vector benchmark exercises a selected integer instruction mix. No title data, graphics workload, real-device N100 frame times, or physical 4 GB memory budget was measured. Block 2 remains partial pending required private ExeFS coverage, complete FP/atomic semantics and production exporter/runtime acceptance. Future optimization must preserve exact state and demonstrate A/B improvement; the N100 tuning profile itself is not yet benchmarked on target hardware.

### Block 2: FP throughput and fused semantics

Added packed vector FP32/64 SSE/SSE2 arithmetic with one MXCSR transaction per active vector, neutralized inactive Q=0 lanes, and transactional fallback to the existing scalar path for exceptional conditions. Added scalar fused FMADD/FMSUB/FNMADD/FNMSUB via runtime-checked hardware FMA3 on the N100-class ISA, with finite normal/zero operands and FPCR.RMode. Other FP modes/operands fail closed. Representative encodings assembled with Clang AArch64; full-context scalar/packed differential fixtures and rational FMA tests added. CI pending; no title or target-device speed claim.

FP throughput follow-up: added native packed/scalar A/B timing of three lane arrangements with identical final registers, guest budget, FPSR and host MXCSR, alternating variant order and recording six measured samples after warmup. CI pending.

### Block 2: bounded native local chaining

N100 profile now groups adjacent direct CFG blocks into bounded regions, using ordinary compiled jumps for proven local successors while retaining every entry PC and per-instruction guard, budget and fault checks. Portable profile remains unchanged. Added budget/conditional/suffix differential fixtures and a production-candidate mutated-code guard test. Native performance benchmark adds a fourth chaining configuration. CI pending; no title execution or physical-device benchmark.

#### FP A/B follow-up: reject regressions, improve classification

[121/121 passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47727150445), including FMA rational and packed/scalar differential tests. The first measured FP A/B on Intel Xeon 6975P-C showed a regression in FP32x2 (46.357 -> 33.241 MIPS) and FP32x4 (26.396 -> 22.190), but a gain in FP64x2 (62.237 -> 92.671). Therefore replace per-lane FP32 classification by integer SSE2 parallel classification, keeping all exception/fallback checks. Remeasure before accepting the FP32 path as a performance improvement; if it still regresses, use scalar FP32 by default. No target-hardware claim.

Added a guarded synthetic A/B workload for local chaining with ABI6 candidate negotiation, FM1 layout validation and actual GG1 per-instruction guard execution in a stable synthetic generation. Verifies 577 cold code reads and equal final state; six measured runs after warm-up. This is a closer production-candidate workload than unguarded timing, but still not real engine/title/physical N100 performance. CI pending.

#### Validated chaining evidence and conservative FP32 policy

[123/123 passed](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47727512005), including budget and mutated-code guard tests. Synthetic unguarded dispatch on the CI host increased from 576.635 to 1097.815 million guest instructions/s with local chaining (+90.4% over the compact SSE2 configuration, 6.60x over the original 166.389 MIPS baseline). Benchmark executable size decreased from 215304 to 178808 bytes (-16.95%). Integer-vector throughput was effectively unchanged (374.807 vs 374.809 MIPS), with identical state checksums. This is not a game benchmark. FP64 packed measured 92.885 vs 62.513 MIPS (+48.6%); prior FP32 packed regressed. Keep FP32 scalar by default while the revised SIMD classification is remeasured; forced packed remains tested and benchmarked. Guarded candidate benchmark added, awaiting CI. Latest historical engine CI 47722801529 compiled successfully but still failed the corrupt-code termination gate (-9); phase 07 remains open.

### Block 2: hot/cold GG1 guard code size and throughput

Isolated the cold code verification path without changing any guard condition, atomic generation read or cache policy. Kept the previous inline helper as a reference, expanded the guarded A/B benchmark to four configurations, and run the complete code-guard regression fixture under both. Intended to reduce instruction-cache pressure and compiled code size, not to weaken validation. CI pending; retain the faster version only after measured evidence.

### Block 2: same-page normal-memory pair loads

Added bounded FM1 paired reads for integer LDP and 128-bit vector loads, retaining the existing scalar API and callback order. One page-table lookup instead of two on eligible normal-memory pairs; separate reads remain for any ineligible span. No writes or exclusive callbacks bypassed. Added exhaustive cross-page/alignment reference tests. CI pending; measure before claiming throughput improvement.

Previous selection CI 47728005791 passed 123/123. Revised packed FP32 on Intel Xeon 6975P-C measured 89.558 vs 46.726 MIPS (2 lanes), 128.639 vs 26.599 (4 lanes); packed FP64 79.271 vs 62.861. Default scalar FP32 / packed FP64 measured 47.600, 27.790, 103.045 MIPS. Results favor making revised packed FP32 available in the N100 profile; target-device validation still required.

Enabled revised packed FP32 for N100 profile only, following successful Intel and AMD measurements and full context equivalence. Added emitted-code FM1 pair A/B workload to CI. No global portable ISA change or game timing changes. Physical N100 measurement remains required.

### Block 2: fill paired memory ISA gaps

Added integer LDNP/STNP and LDPSW, plus S/D/Q SIMD/FP LDP/STP and non-temporal pair forms, using FM1 pair optimization for eligible reads. Covers common native stack prologues/epilogues and vector loads without new runtime layers. Fixed second-register sign extension for LDPSW. Independent assembled raw fixtures and all-mode generated-code tests include failure before destination/writeback commit. CI pending. Guard split CI 47728326667 passed 123/123; outlined chained dispatch 226.918 vs 193.750 MIPS (+17.1%), vector 317.196 vs 304.705, code size nearly equal (216112 vs 216008 bytes). Outlined non-chained compact image grew from 239704 to 318400 bytes; do not claim universal code-size reduction.

### Block 2: SIMD permutation lowering

Prior CI 47728766333 passed 124/124 including memory-pair additions. FM1 pair benchmark: 191.945 -> 227.286 million guest instructions/s (+18.4%), binary 44976 -> 49120 bytes. Added SSE2 ZIP/UZP/TRN and contiguous-copy EXT, with independent Python-reference tests for both scalar and optimized paths, plus emitted-code A/B. No new runtime layers or game timing changes. CI pending.

### Block 2: vector table coverage and shift lowering

Added native TBL/TBX with independent Clang raw fixtures, wrapping tables and aliasing tests. Added SSE2 immediate shift fast paths for 16/32-bit and unsigned 64-bit lanes with exact full-width count, rounding and accumulation semantics. Byte and signed 64-bit paths remain scalar. Existing immediate-shift reference suite checks generated code. CI pending; throughput not yet measured.

Shift regression coverage now runs both implementations against independent Python references, and CI includes a native shift A/B benchmark. No performance claim until its measurements complete.

### Block 3: import contributor foundation (Gemini delivery 7)

Integrated the final user-supplied 24-file unified patch against exact current branch context: generational kernel handles and IPC allocation rollback, TLS recycling, NVN resource and command foundations, Maxwell subset, SPIR-V, cache/staging/swapchain and Vulkan adapter, plus tests. No block 2 source replaced. Moved mandatory Vulkan/SPIR-V dependencies before runtime tests so CI cannot silently skip the official-header test. Six locally available NVN suites passed GCC; official Vulkan headers and spirv-val unavailable locally. This is an experimental foundation, not a title-ready renderer or certified phase closure. Descriptor binding, actual GPU resource lifetime through asynchronous fence completion, full viewport/scissor and WSI integration, SASS coverage and title acceptance remain open. CI pending; no title execution or FPS claims.

### Audit response: real engine startup and provenance

CI 47730647894 logs establish both positive actual-engine synthetic boots (baseline and fast, rtld→main and zero transitions). Only the corrupt case failed: the GW1 mismatch diagnostic was present, but the process did not terminate before timeout killed it (-9). Patch 0031 uses reserved exit status 86 via std::_Exit, bypassing signal handlers and teardown; the test requires that exact status within five seconds and still rejects any native dispatch on corrupt input. This is a targeted fix, not yet proven on the rebuilt engine. Added distinct full source input fingerprint (patches, runtime overlay, preparation and build inputs), source commit and checksum-bound engine metadata; manual artifact validation rejects mismatched runtime source even when module ABI stamps match. Corrected stale missing-loader package metadata. No guard or positive boot gate relaxed. CI pending.

### Audit response: compiler-content hash cost

Replaced the slow Qt compiler-file hash on Linux with an optional bounded AF_ALG kernel SHA256 path (64 KiB read buffer, same complete content digest, unchanged cache keys, Qt fallback). No timestamp-only trust or skipped verification. Local native harness matched Python SHA256 on nine boundary sizes and hashed 253 MiB in median 0.192 s (five runs, local host, not directly comparable to the audit's Qt result on another machine). Added Qt-reference equality and same-host 64 MiB A/B timing test; full Qt CI pending. No change to build concurrency or minimum memory safety gate.

### Audit response: select actual rebuilt fork engine

The CLI bridge now has an explicit opt-in validated-engine artifact path for setup/verify/play. Verifies fixed checksum inventory and exact source identity before choosing both fork binaries; forces installed-game launcher selection and binds a fresh profile to both executable hashes, refusing mixed original/candidate profiles and tampered artifacts. Official release remains the default; no binary replacement or silent fallback. Synthetic bridge regression added; real artifact and title validation pending.

### Audit response: actual renderer index scanning

Measured a four-independent-accumulator SSE2 maximum-index scan with short-list SIMD and in-register horizontal reduction, preserving primitive restart exclusion, compared with the exact previous algorithm. Local GCC -O2 benchmark, seven alternating runs, unaligned inputs and equal checksums: 4 indices 3.711→2.885 ns/call; 16 indices 9.630→5.600; 64 indices 14.511→6.972; 1024 indices 157.329→86.526; 4096 indices 558.576→313.835. All tested 0–4095 lengths and four byte offsets matched. Added patch 0032 to the actual src/suyu_cmd/native_gpu renderer, not the disconnected NVN prototype, and extended extracted-source tests for all restart/zero/random/edge and up to 4096 indices at 16 offsets. Full rebuilt engine and N100 frame-time evidence remain pending; microbenchmark is not game FPS.

### Audit response: benchmark semantics

Added nearest-rank p95/p99 native-frame durations to the existing telemetry tool and regression fixtures. Legacy replay logs are explicitly labeled one-second FPS sample statistics, not frame 1% lows, and no longer discard samples based on an FPS threshold. Actual game comparison still requires matched contiguous frame ranges, equivalent instrumentation and five alternating runs on the target N100. Corrected patch 0032 context after later descriptor helper insertions; extracted renderer ThreadSanitizer CI 47734382137 passed. Complete engine and launcher CI pending.

### December 7: phase 07 synthetic acceptance and phase 14 foundation

Engine CI [47737979395](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47737979395) at 354e375 passed both synthetic actual-engine boots with zero transitions and rejected the modified NSO before dispatch. Phase 07 remains certification pending real title and Windows engine acceptance. Independent CI [47730647923](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47730647923) passed 125 tests. Phase 14 now has a partial implementation, but no title graphics certification.

### Phases 10–11: AdvSIMD element copy

Added native signed SMOV and vector-element DUP, with reserved encoding checks, source/destination alias safety, 32-bit zero-extension and upper-half clearing. Ten encodings independently assembled using Clang; added generated-C regression tests for GCC/Clang against Python reference values. CI pending. No physical-device or game performance claim.

### Title-driven Block 2 coverage — private metadata audit

The user provided four NSO modules for a local-only audit. No private executable bytes, symbol names, hashes, or derived disassembly were published. Independent local NSO metadata verification found 12/12 segment hashes matching, 207399 relocations across four modules, all types in the existing supported set, no duplicate or out-of-range relocation destinations, and matching SysV/GNU symbol counts. This is not execution of the exact repository parser; phase 08 remains open until its acceptance tool passes. Linear scan of executable segments (not CFG reachability or execution frequency) identified 11031 scalar FMOV-immediate, 7837 SIMD signed immediate addressing and 1297 SIMD register-offset candidates. Implemented these families with exact immediate bit expansion and checked native load/store/writeback; GCC/Clang differential tests cover all 512 FMOV constants, addressing modes, signed offsets, SP, aliasing, and load faults. CI pending. No game FPS or full coverage claim.

### Phase 08 exit gate — CLOSED for supplied title modules

Executed the exact NSO code path from inspect_image.py and exact inspect_exefs.py from b4d1793 in the local sandbox with the four user-supplied modules (rtld/main/subsdk0/sdk). Local source snapshots matched the retrieved lengths and FNV-1a checksums for the NSO portion and inventory script. The inventory command exited 0: metadata_supported=true, 4 parsed, 0 errors, 0 unsupported; 12 segments, 32775 symbols, 1571 imports, 207399 relocations (ABS64 31262, GLOB_DAT 1942, JUMP_SLOT 16801, RELATIVE 157394). Prior phase 08 synthetic acceptance had 87/87 passed; the prior independent suite [47743933933](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47743933933) passed 127/127. The private inputs and raw reports are not stored in the repository. Phase 08 closed for this supplied set; if title modules/version change, repeat inventory. Production-ready remains false; this does not certify CFG, exact linker parity, runtime, graphics or physical N100 performance. Phase 09–12 remain partial. The latest title-driven FMOV/SIMD changes have their own CI gate.

### Title-driven SIMD matrix and structure memory

Prior FMOV/addressing CI [47744722596](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47744722596) passed 129/129. Added vector and indexed-element FMLA/FMLS (including scalar indexed), LD1/ST1 lane and contiguous lists, and LD1R. Clang-assembled fixtures cover indexed upper lanes and register wrapping. Generated native code reuses checked FMA3 and memory contracts, stages all load results and preserves destination/writeback on read failure. FMA special values and unsupported FPCR modes still fail explicitly, as in scalar implementation; no claim of full FP semantics. CI pending. No private title bytes published, no performance claim.

### Phase 12: private cross-module relocation preflight passed

Ran the repository's exact relocate.py (local text length 4172, FNV-1a a91c86f5 matched retrieved source) against the four supplied NSOs parsed locally, in rtld/main/subsdk0/sdk order. plan() succeeded without guest allocation: 207399 planned writes, 12 mapped regions, 38645760 bytes of experimental address span (~36.86 MiB), 0.371 seconds on the local sandbox host. All required symbols for this plan resolved according to the existing experimental lookup policy. This is not exact Horizon dynamic-linker parity, total process RAM or real game boot. The 08 private metadata gate remains closed; 12 stays partial until static coverage, production ABI/host integration and acceptance gates pass. No title files, symbol names or disassembly published.

Private executable-slot scan against the new SIMD decode masks counted 2770 indexed fused, 441 register fused, 2489 LD1/ST1 lane and 156 LD1R candidate patterns (5856 total); zero list candidates under these masks. This linear scan does not establish reachability or runtime frequency. The next semantic priority is remaining title-observed FP/SIMD forms and exact CFG coverage; do not treat candidate counts as a completion percentage.

### Delivery priority: existing-engine N100 candidate

Prioritize a usable strict-AOT optimized candidate on the existing compiled engine in parallel with the independent architecture. Added Linux-only direct installed-game CLI execution through execve, with exact validated artifact selection, existing module stamp checks and launch arguments, and profile override rejection. Avoids a resident Qt launcher without relaxing engine checks. Dedicated clean single-player profile only; GUI remains for graphics configuration and mod preparation. Actual compiled CLI regression checks process identity, exit propagation and negative stamp/profile cases. CI pending; physical RAM/FPS gains and title boot not certified. This does not close independent phases 09–14 or M1–M4.

### Existing-engine N100 delivery: pitched texture row memory

Patch 0033 extends the packed-row reuse from patch 0016 to near-packed padded rows using forward memmove, with capacity overhead limited to 12.5%. The original full guest hash remains before packing, and the heavily padded path is unchanged. Local isolated helper GCC/Clang and ASan/UBSan checks each passed 360 byte-exact cases plus the 32 MiB no-extra-allocation case. Added regression to the exact reconstructed renderer patch test. Full renderer application/build/engine CI pending. No real-title performance claim or reduction in image fidelity; no independent-recompiler changes. This changes the engine fingerprint and requires new matching CLI/engine artifacts and private modules. Keep prior validated pair as fallback.

### Phase 14/17 follow-up: bounded upload retirement bookkeeping

The independent NVN staging ring records frame boundaries in a fixed 16-entry
FIFO, so initialization no longer allocates a separate marker vector, and
reclaiming completed frames does not shift remaining markers under the mutex.
The pending-frame limit, byte accounting and completion order are unchanged.
Tests cover queue saturation and retry, repeated wraparound, partial/batch
reclaim, restart, and zero heap allocations even at initialization. A synthetic
host-side A/B test (seven alternating runs, five million single-frame retire
and append pairs with the queue full) measured medians of 90.82 ms before and
72.32 ms after. This measures the queue only, not the active game renderer,
Intel N100 frame times, or any phase acceptance gate.

### Phase 14 follow-up: cheaper block-linear texture conversion

The independent NVN converter copies four contiguous 16-byte sectors per
full 64-byte row tile, reusing the row offset and handling the partial
tile separately. The scalar oracle checks every tail length, all six block
heights, unaligned buffers, and exact destination bounds. On the cloud x86-64
host (GCC -O3 x86-64-v2, seven alternating trials), converting 64 MiB in
1024x1024 RGBA8 chunks took a median 5.36 -> 4.40 ms; 1023x1023 chunks
took 5.92 -> 4.28 ms. Output hashes match. This is independent-renderer
CPU conversion, not the current engine's upload path or N100 gameplay.

### Existing engine: right-size block-linear texture decode buffers

Patch 0035 uses the pinned Suyu decoder's exact packed mip-chain size for
bounded single-layer 2D textures with compatible power-of-two block sizes.
The guest read, content hash, decoder and staging bytes are unchanged; ASTC,
array and 3D inputs keep the previous allocation path. A 1024x1024 RGBA8
base level with 4 MiB of guest data now requests 4 MiB of output storage,
instead of 8 MiB + 4 KiB. Local tests apply the exact engine patch and check
the sizing and fallback cases; full build and real-title rendering are
separate gates. No measured whole-process memory or in-race FPS claim.

### Existing engine: skip redundant initialization of tiled texture input

Patch 0036 allocates block-linear guest input without zeroing it first.
The existing reader overwrites the full range and zero-fills unreadable
chunks or an unmapped tail. A read that fails before the first mapped
chunk remains rejected before hashing or decoding. The exact reader is
tested with mocked mappings and partial failures. Linear texture packing,
which can transfer ownership of its input vector, is unchanged. This
eliminates one zero-write pass of up to 64 MiB per eligible decode;
it does not change buffer capacity or certify in-game performance.

### Existing engine: bounded bulk I/O for the Vulkan pipeline cache

Patch 0037 loads the optional driver cache with one sized read instead
of growing a vector byte by byte. Read and save scratch space is capped
at 128 MiB. Failed/short reads use an empty cache, while failed or oversized
saves retain the previous cache. Local tests exercised the exact helpers
with binary data, short reads, oversized files, and mocked Vulkan results.
For four repeated reads of an 8 MiB synthetic cached file, the median on the
cloud host was 49.6 -> 6.4 ms over seven alternating trials. That excludes
real disk variance, driver setup, shader compilation and race FPS.


### December 7 review — phases 15–17, existing-engine delivery

- Patches 0038–0045: prefetch scratch reuse, texture ID bitmap, vertex layout cache,
  prebuild settling, exact read-only upload and push-descriptor reuse, batched image
  initialization, present full-write guard. Preserve their individual opt-in controls.
- Patch 0046: guarded local integer/read CSE (modes 1–4), structural vector/conversion/
  address/select optimization (5–6), exact fragment math and attribute reads (7).
  Local SSA and SPIR-V flow counters are static proxies; ANV compiler-log parser
  separates SIMD8/16/32 spills/fills but does not measure physical EU occupancy.
- Patch 0047: exact SPIR-V module sharing, at most 64 slots / 2 MiB comparison
  bytes, reference-counted lifetime; separate opt-in depth key normalization.
  [Linux low-spec tests 47825319917](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47825319917)
  passed at `1892a5f` (isolated tests, not full engine or game certification).
- Patch 0048: capture independent stencil write mask, optionally clear only the
  requested full depth/stencil aspects, and skip empty clears before ending rendering.
  Partial stencil masks retain the legacy path; full fidelity is not yet implemented.
  Engine run [47829466424](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47829466424)
  was pending at review; no latest full-stack validation claimed.
- At `ff55c73`, the ANV wrapper gained nine named isolated experimental arms;
  they start from baseline, enable exactly one listed knob and leave the original
  candidate profile unchanged. Tests exercise environment isolation and exec.
  Latest CI pending. No physical benchmarks or graphical acceptance yet.

**Next exit-gate work:** (1) complete latest full engine compile, positive and
negative boot gates, and pair matching CLI/engine artifacts; (2) benchmark each
experimental arm independently with matched captures and five alternating runs;
(3) implement actual partial stencil-mask correctness, conservative cross-stage
varying liveness, Early-Z safety proof, render-target load/store and texture locality
analysis; do not disable effects or reorder draws without proof; (4) continue
independent CFG/semantic/production ABI integration (09–12), runtime and native
renderer (13–14). M1–M4 remain unverified, no release gate closed by this review.


### Phase 09 priority — December 7 private root and control-flow review

The supplied four original NSOs match the archive metadata hashes. A local independent
metadata/range audit found 87,834 function-index rows, 87,808 FDE-end-marked rows,
4,832,742 aligned text slots and 16,801 distinct PLT entries. Every PLT entry matched
the original four instruction bytes (ADRP/LDR/ADD/BR) and the exported JUMP_SLOT
metadata in a separate local byte-level check. The supplied disassembly contains
22,254 BR and 46,131 BLR occurrences (linear counts, not reachable or unresolved
counts); eleven BL+8 inline-data candidates require further classification. One
five-entry hoisted-base switch table was locally checked against original NSO
segment hashes, bounds, relocation overlaps and executable alignment. These
checks are not execution of the whole repository CFG analysis.

Implemented: hash-bound private function/PLT hints, strict unresolved-target
acceptance, pending-target deduplication, widened bounded guards, exact PLT
classification and initial relocation-target correlation, and bounded backward
must-proof for hoisted signed-offset switch bases across known predecessor edges.
All new root hints remain advisory; mutable GOT dispatch is not frozen into a
static direct edge. Calls, unknown writes, inconsistent paths and root entry
invalidate hoisted address proof. No guest data or raw reports are committed.
Early independent CI [47832365599](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47832365599)
passed. Later PLT test failed on incomplete synthetic symbol metadata; fixed in
`510e436`. Latest combined CI still requires confirmation.

Run on a private offline build/analysis host (not the 4 GB target):

```sh
python3 recompiler/audit_exefs.py --exefs /private/archive/original_exefs \\
  --root-index /private/archive/inputs --root-policy fde \\
  --strict-cfg --relocations --max-instructions 3000000 > /private/phase9-audit.json
```

The complete CFG pass was not executed during that earlier review; this is
superseded by the verified source-artifact audits below. Phase 09 remains
partial: budget/unknown instructions, inline data versus code, nonreturn/tail
calls, remaining switch shapes, dynamic register dispatch/vtables, complete
cross-module entry coverage and the final exit gate are open. Strict audit exit
zero alone is not proof of exhaustive reachability; graph.complete remains false.
Do not mark phase 09 closed until all required native targets have evidence.


### Phase 09 — actual private ExeFS CFG audits (supersedes prior access blocker)

The offline environment could not clone GitHub. Recovered the exact tracked
source from GitHub Actions source-only artifacts (no private game material
uploaded). Independent workflow now emits a checksummed source snapshot.
The pre-compaction analysis of main was killed at the sandbox 4 GiB memory
limit. Compact predecessor storage, queue deduplication, direct instruction
records, and coverage-only traversal (omit native basic block materialization)
made the entire private audit feasible. Focused full/coverage-only equivalence
fixtures passed; [independent CI 47835203115](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47835203115)
passed at cce2823.

Exact local audit using source snapshot cce2823, FDE/PLT root hints, strict CFG,
relocations and a 3,000,000-instruction per-module budget:

| Module | Executable slots | Decoded slots | Unsupported slots |
|---|---:|---:|---:|
| rtld | 1528 | 1469 | 7 |
| main | 2971324 | 2721887 | 1789 |
| subsdk0 | 796682 | 730704 | 183 |
| sdk | 1063208 | 944424 | 417 |
| Total | 4832742 | 4398484 | 2396 |

Four modules analyzed, zero analysis errors, four blocked, 65038 unresolved
static targets. Initial PLT pointer correlation: 16797 decoded, 3 not decoded,
1 null. All 207399 planned relocations validated; this is experimental initial
linker behavior, not production loader parity.

Then implemented bounded BL+8 inline-literal proof: only suppress the artificial
return edge after exact LR-relative signed-word read, sign extension, addition,
and a later direct BL overwriting LR before another control transfer or LR escape.
Real BL semantics and explicit alternate entries stay intact. Six rtld false
unknown slots removed; one ambiguous case remains. Recognized frequently observed
non-control FP/AdvSIMD/system encodings without enabling native lowering. The
emitter still rejects every unsupported instruction; known-unlowered and
unknown-encoding counts are separate. Local LLVM disassembly confirmed all
classifications of the observed baseline words selected by the new masks.

Exact second local audit (core source blobs verified against commits a86fd5f /
4056ce9 / 24e9aaf): 4522841 decoded slots (+124357), 4515692 with supported
lowering, 6766 recognized but unlowered, 383 unknown encodings, 309901 unclassified
slots, 65803 unresolved branch/call sites. Four modules analyzed, zero analysis
errors, four blocked; strict exit 1, peak RSS 3319476 KiB on sandbox, no swaps.
More reachable instructions legitimately expose additional lowering and indirect
targets. Do not claim 93.6% title execution coverage from slot accounting.

Added opt-in initial relocation root seeding (plt/all) with validated plan,
executable range/alignment checks, identity binding and explicit candidate
provenance. Local private plan yields 16800 executable JUMP_SLOT pointers (16107
unique roots, one null) and 175536 executable pointer writes (55806 unique
candidate roots) across all supported relocation types. No dynamic GOT target
is frozen, and initial candidates do not prove branch reachability.
29 focused local CFG/audit tests plus 3 updated coverage-summary checks passed.
CI at 24e9aaf failed one legacy exact dictionary assertion because the report
has three new fields; fixed in 43b6cc4. Full latest CI must pass.

Phase 09 stays partial. Remaining: remaining unknown encodings/code-data
classification, nonreturn and tail calls, bounded additional table shapes,
dynamic indirect targets/vtables and authoritative native dispatch coverage.
Known-unlowered instructions also require phases 10/11 semantic implementation.
No raw private addresses, code or reports included.


### Phase 09 — initial PLT destination coverage gate

The third exact local audit (db53afc core source, d7b6d36 relocation-root
fixtures) enabled `--relocation-roots plt`. All 16,800 non-null initial PLT
destinations are now decoded (three previously missing destinations in sdk,
148 additional positions); one null initial pointer remains explicitly
reported. Total: 4,522,989 decoded, 4,515,840 supported lowering, 6,766 known
unlowered, 383 unknown encoding slots, 309,753 unclassified. 65,803 unresolved
branch/call sites remain, including mutable PLT dispatch. 4/4 modules analyzed,
zero analysis errors, four blocked, strict exit 1; 207,399 relocation writes
validated again. Peak local RSS 3,327,468 KiB, no swaps. This closes only
the initial non-null PLT destination coverage sub-gate, not dynamic dispatch
or whole phase 09. Do not publish private root addresses or game data.


### Phase 09 — shared-base switch recovery and expanded private audit

Previous independent suite [47837107011](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47837107011)
passed. Subsequent [47842214175](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47842214175)
passed at fb86bf3. Changes in this iteration:

- Narrow valid fallthrough classification for additional FP, AdvSIMD, crypto,
  CRC and system encodings; all remain UNSUPPORTED until semantic lowering.
  Independently disassembled 8,132 synthetic variations of the intermediate
  new masks with LLVM, no unknown/UDF among that sample.
- Conservative joined-path indirect address proof; optional omission of
  the implicit non-rtld MOD0 metadata seed, never excluding independent
  symbol, relocation, or discovered targets. All relocation roots can
  reintroduce a metadata address. Do not silently classify such bytes as code.
- Extend inline-link return-edge proof to safe BLR and stack operations
  without direct LR escape; indirect dispatch stays unresolved.
- Bounded closed branch-only region proof for non-returning direct calls.
  Positive and negative synthetic tests passed, but zero title calls met
  this deliberately narrow proof. Direct B to a different known entry
  remains a tail-call candidate, not certified function ownership.
- Diagnostic origin counts for unresolved register transfers, without
  turning mutable memory slots into direct edges.
- Recover a shared ADR/ADRP+ADD base used for both signed table loading and
  target construction. A W compare followed by an X-indexed load requires
  a bounded all-known-predecessors proof of a 32-bit defining write; retain
  range, immutable-table, relocation-overlap, and final-predecessor checks.

Exact local private audit, with core source Git blob identities matched to
the branch at 4a15fdd, FDE/PLT hints and all 55,806 initial relocation root
candidates, strict CFG and opt-in metadata-entry policy:

| Module | Decoded slots | Known unlowered | Unknown encoding slots | Recovered switch sites |
|---|---:|---:|---:|---:|
| rtld | 1494 | 0 | 1 | 1 |
| main | 2927114 | 9662 | 12 | 591 |
| subsdk0 | 760587 | 372 | 3 | 159 |
| sdk | 986634 | 1832 | 18 | 155 |
| Total | 4675829 | 11866 | 34 | 906 |

4,832,742 aligned executable-segment slots, 4,663,929 supported-lowering
slots, 156,913 unclassified slots. 96.75% is decoded slot accounting,
not reachability or native execution certification. Compared with the
previous PLT-only audit, +152,840 decoded slots and 383 -> 34 unknown
encoding occurrences. The intermediate all-roots audit had 4,546,587
decoded slots and 4 recovered switch sites; the final shared-base audit
added 129,242 decoded slots and 902 switch sites. 5,874 switch-target
entries summed across recovered sites (not unique global destinations).
All 16,800 non-null initial PLT destinations decoded; one null pointer
reported. All 207,399 relocation writes validated. Four modules analyzed,
zero analysis errors, four blocked; strict exit 1, peak RSS 3,548,124 KiB
on offline sandbox, no swaps.

The larger graph now exposes 66,390 unresolved BR/BLR sites, up from
65,803 in the earlier smaller graph; not a regression inferred from
coverage alone. Diagnostic origins:

| Origin | Count |
|---|---:|
| memory-loaded | 45240 |
| plt | 16801 |
| ambiguous-predecessors | 1539 |
| unknown-write | 1021 |
| call-or-trap-boundary | 922 |
| register-definition | 804 |
| incoming-register | 35 |
| relocated-slot | 28 |

21,429 direct branches to distinct known entries are tail-call candidates,
not proven tail calls. Nine proven inline-link literal sites. Remaining
34 unknown slots include valid not-yet-classified SIMD/SHA instructions,
unallocated/padding-like words, a remaining inline literal candidate,
and zero words including metadata reachable from conservative relocation
roots. Do not skip any of these without proof. 39 focused local unit
tests passed, including positive/negative shared-base guard and mutable
table rejection. Latest combined CI [47843810205](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47843810205)
was running when recorded.

Reproduction (private offline host only):

```sh
python3 recompiler/audit_exefs.py --exefs /private/archive/original_exefs \
  --root-index /private/archive/inputs --strict-cfg --relocations \
  --relocation-roots all --skip-metadata-entry --max-instructions 3000000 \
  > /private/phase9-audit.json
```

Phase 09 remains partial. Required next work: prove or explicitly account
for dynamic memory-loaded targets and runtime dispatch inventory, expand
other switch patterns, classify unresolved code/data and non-return/tail
paths, and independently verify all required native entries. Known
unlowered instructions belong to the semantic lowering gates (10/11);
the emitter still rejects them. No JIT or interpreter fallback, no
private addresses, title data or raw reports committed.


### Phase 09 — finite target sets, double-pointer diagnostics and FDE coverage

Independent CI [47843810205](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47843810205)
passed at 4a15fdd. Extended bounded address proof to return a finite set of
up to 16 candidates over all known predecessor paths, including 64-bit CSEL
of independently proven image-relative values. Reject unknown paths,
unproven values, relocated instruction bytes, invalid targets and excessive
work; revalidate against final predecessors. This discovers conservative
native entry candidates, not arbitrary computed incoming edges. Preserve
actual BR/BLR runtime dispatch. One additional finite target set was recovered
in the private title audit.

Separate double-memory-loaded, indexed-memory-loaded and stack-loaded
origins from generic memory-loaded transfers. A double load can represent
virtual dispatch but does not establish class identity or a finite target
set. The initial relocated slot is not immutable. Audit actual external and
relocation candidate entry counts (supported, unlowered, unknown, missing),
and merged external FDE interval coverage without treating every word inside
an FDE interval as code. The 30 private external noreturn hints were reviewed;
many are PLT entries and none was accepted simply from its label.

Additional fallthrough masks cover observed FNEG, SCVTF, FCMLT, FCMGT, SHA1P,
SHA256H2, SHA1M, SHA256SU1 and BSL forms. LLVM independently disassembled all
101,376 combinations of the first six narrow masks, then 98,304 combinations
of the three remaining masks, without unknown encodings. Semantic lowering
is still required. The exact source archive at a5e9662 passed 43 focused local
tests and the full private four-module strict audit:

| Module | Decoded slots | Known unlowered | Unknown slots | Unclassified within external FDE ranges |
|---|---:|---:|---:|---:|
| rtld | 1,494 | 0 | 1 | 0 |
| main | 2,927,946 | 9,878 | 1 | 43,367 |
| subsdk0 | 760,587 | 372 | 3 | 36,084 |
| sdk | 987,673 | 2,442 | 6 | 75,019 |
| Total | 4,677,700 | 12,692 | 11 | 154,470 |

Total 4,832,742 aligned slots, 4,664,997 supported-lowering slots, 155,042
unclassified; 4,763,748 slots in the union of external FDE intervals.
906 recovered switch sites and one finite indirect target set; 66,389
unresolved branch/call sites, including 42,584 double-memory-loaded, 16,801
PLT, 2,511 other memory-loaded, 85 indexed-memory-loaded and 60 stack-loaded.
All 104,609 selected external candidate entries and all 55,806 initial
relocation candidate entries decoded (sets overlap); the latter have 55,795
supported-lowering entries, 6 recognized unlowered and 5 unknown. All 16,800
non-null initial PLT destinations decoded, one null; 207,399 relocations
validated. Four analyzed, four blocked, zero analysis errors, strict exit 1.
Peak offline RSS 3,553,492 KiB, zero swap. No actual title execution.

A final valid vector FCVTZU was exposed by expanded SHA/SIMD reachability.
Added six FCVTZS/FCVTZU vector arrangements, independently verified all
6,144 register combinations with LLVM; code/test Git blob identities matched
79b209b. The 9 focused target tests passed. A targeted rerun of sdk using the
same all-module relocation preflight and exact root policy yielded 987,685
decoded (+12), 985,236 supported-lowering, 2,444 unlowered, five unknown,
75,523 unclassified. The previously observed unknowns in the other modules
do not match the added masks; the combined latest complete four-module audit
has not been rerun. Ten residual unknown occurrences across that incremental
comparison consist of null words, an inline-link literal candidate, and
unallocated A64 marker words. Do not treat these as valid instructions or
suppress them without evidence of data or exception behavior.

Phase 09 remains partial: the initial candidate entry inventory is covered
as decoded slots, but this is not a proof of dynamic native entry coverage.
Required next work is evidence-driven classification of the residual data /
exception candidates and proof of dynamic dispatch coverage (especially the
double-pointer sites), remaining FDE interval gaps and tail/nonreturn paths.
Never mark the phase closed based on slot percentages or bypass strict CFG
and emitter rejection. No private code or addresses committed.

### Phase 09: reuse the stable predecessor index

The final discovery round already has the complete predecessor index when
no indirect edge is retracted. Reuse it for PLT classification and block
construction; rebuild only after a retraction. Tests cover a recovered
edge that stays valid and a proof that is withdrawn. A synthetic 140,001-slot
audit produced identical full CFG output across seven alternating runs;
median time was 2.35 -> 2.28 seconds on the cloud host. This removes one
offline graph pass in the stable case, not a game runtime change or a new
phase acceptance result.

### Phase 09: compact single-predecessor entries

Store a lone incoming source PC directly, allocating a list only at joins.
The proof helpers see the same order and same-source edge deduplication;
address zero remains a valid predecessor. A synthetic 280,001-slot offline
audit had the same complete graph digest in six fresh processes. Median
Linux peak RSS was 256,200 -> 243,064 KiB (12.8 MiB less). This does not
measure private-title audit memory, game RAM or physical N100 performance.

### Phase 09: compact offline CFG edges

Use `(target, kind)` pairs internally and keep the public successor objects
and their order unchanged. Materialize those objects only at block exits.
In two synthetic 280,001-slot fixtures (three fresh Linux processes per
version and fixture), graph digests matched across versions. Peak RSS
medians for coverage-only discovery fell from 243,084 to 207,756 KiB
(34.5 MiB, 14.5%). A branch-heavy fixture with public block output stayed
within 120 KiB of baseline (398,624 vs 398,744 KiB). Another 500 seeded
graph comparisons matched with and without block output. These are
offline measurements, not title, race, or physical N100 results.

### Phase 09: store single CFG exits without a list

Keep an empty source slot so recovered exits preserve predecessor ordering.
For a single exit, store its pair directly; fan-out keeps an ordered list.
Synthetic Linux tests (200,001 slots per fixture, three fresh processes per
variant) produced identical graph digests. The coverage-only audit peak
RSS median dropped from 163,440 to 144,688 KiB (18.3 MiB, 11.5%). The
branch-heavy fixture with block output stayed essentially unchanged
(304,136 vs 304,140 KiB). Another 500 seeded graph comparisons matched.
These are offline measurements, not title RAM or race performance.
