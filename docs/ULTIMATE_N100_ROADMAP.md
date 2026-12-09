# ULTIMATE N100 — 20-phase development roadmap

Snapshot: 2026-12-07, reviewed source through `11a269a`, active branch `low-spec-optimization`.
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
| 15 | 4 | Partial | Gracemont codegen, thread budget, hot/cold compilation and A/B profiling of all four cores; demonstrate reproducible CPU/frame-time gains without regressions. |
| 16 | 4 | Partial | Intel UHD/Mesa ANV profile, pipeline/descriptor/transfer optimization and shader cache; certify GPU correctness and performance on real N100. |
| 17 | 4 | Partial | Bound RAM, shared GPU memory, allocations, cache sizes and worker counts; certify no OOM and controlled swap on 4 GB hardware. |
| 18 | 5 | Pending | M1 menu without OOM; M2 three-lap race without crashes or swap-attributed stalls over 200 ms; M3 mean >=30 native FPS and 1% low >=24 at <=720p output and normal speed. Repeat matched runs. |
| 19 | 5 | Pending | Resolve remaining game/graphics/performance regressions; investigate M4 stable native 60 FPS at normal speed, not a guaranteed result or permission to alter simulation. |
| 20 | 5 | Pending | Publish one reproducible ULTIMATE N100 build, checksums, documentation, provenance/license audit, complete CI and real-device benchmark evidence. No release until applicable gates pass. |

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

- [x] Run a fresh strict four-module ExeFS audit on exact candidate source (`11a269a`); exit 1, all four modules remain blocked.
- [ ] Classify every remaining unknown word as code, data or exception with independently checkable evidence; never hide unknowns by dropping roots.
- [ ] Account for required entry points and unresolved BR/BLR, including double-pointer and memory-loaded dispatch: prove finite targets or explicit strict native-only dispatch coverage, without interpreter/JIT.
- [ ] Account for FDE interval gaps, tail calls, non-returning paths and switch recovery; preserve conservative roots and revalidate withdrawn edges.
- [ ] Publish reproducible coverage counts, source revision, positive and negative tests and successful independent CI. Never publish private title bytes, addresses or raw reports.

Known unlowered semantics belong to phases 10/11 but must remain explicitly accounted for. Decoded-slot counts do not prove native execution.

### Verified evidence

The strict audit first found no recognized-but-unlowered instructions in main at `5cd2120`. At `3d31bfe`, after adding more SDK arithmetic and interleaved memory lowering, 71 recognized-but-unlowered instructions remained (59 SDK and 12 subsdk0). There were still 10 unknown words, 114,376 unclassified slots and 66,482 unresolved indirect or static destinations. All four complete builds remained blocked. [Independent CI at 3d31bfe](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48208623465) passed.

Initial relocation values referring to main's lone unknown word point to the NSO entry prefix, not to the MOD0 header itself. The audit records the parsed prefix-to-MOD0/dynamic-table link, available FDE overlap and the source modules of the initial relocations. It retains independent roots and does not assume there is no runtime control flow.

At `70c2770`, the private four-module audit attributed 37,867 unresolved
double-load sites to unproven first-load bases. The supplemental trace found
15,094 earlier loads, 9,566 joins and 8,576 call/trap boundaries. All 900
relocation-backed bases in this subset are writable mappings; none can be
promoted to a static target. The underlying strict audit still records
4,718,366 decoded slots, 22 recognized but unlowered, 10 unknown, 114,376
unclassified and 66,482 unresolved destinations; all four modules are blocked.
[Independent CI at 70c2770](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48235656798)
covers a synthetic cross-module BLR, a changed pointer, and rejection of
non-native targets by the independent runtime.

The [strict engine fixture](../tests/test_engine_guest_boot.py) complements
that test with a cross-module BR through three linked writable slots.
It reuses the same compiled modules for both target selections, changing
only the source NSO's data selector and its data digest. Baseline and
DM1/GW1 runs must observe the selected native entry, with zero lookup
misses and zero transitions. [Engine CI at c059f0a](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48239406259)
passed the positive and corrupt-text checks. Two data-only negative cases
exercise a misaligned target and an aligned address with no native entry.
Both must terminate the guest thread after exactly one lookup miss and
explicitly refuse fallback. The legacy transition counter counts this
rejected attempt; it is not proof a JIT ran. Changed executable bytes must
still fail before dispatch. This is synthetic evidence for the mechanism,
not coverage of every private-title destination or a retail-title boot.

#### Switch recovery across floating-point and vector instructions

The backward value proof distinguishes general-purpose registers from
floating-point/vector registers with the same encoded index. It follows
an explicit list of non-clobbering forms, distinguishes the direction of
FMOV, and stops at actual GPR clobbers, unclassified effects, independent
entries and relocated instructions. It neither infers NZCV nor relaxes
read-only table or final predecessor checks.

In the same four-module embedded-roots Cortex-A57 audit, this proved 33
additional switch tables (7 main, 21 subsdk0, 5 sdk) and reached 1,879
more supported instruction slots. No prior switch proof changed. The
unresolved static destination count fell from 66,525 to 66,505 after
accounting for newly reached code. Ten unknown encodings, 20 recognized
but unlowered instructions and the four incomplete modules remain.
This is coverage, not additional supported opcodes or a retail boot.

The interleaved table proof also distinguishes instructions before and
after the unsigned guard. Before the guard, intervening operations must
preserve NZCV and the compared GPR. After it, known writes invalidate only
their destination; unrelated loads do not supply values for the proof,
and writeback loads still stop it. Read-only table bounds, relocations,
all targets and the incoming path are validated as before.

Against the preceding register-bank audit, the same four modules proved
62 more tables (19 main, 21 subsdk0, 22 sdk) and reached 14,256 additional
supported instruction slots. All existing table proofs were preserved.
The unresolved static destination count rose by 38, from 66,505 to
66,543, as newly reached code exposed pending transfers. The unknown and
unlowered counts and the four incomplete modules were unchanged. A native
synthetic fixture followed all three legal table entries and took the
default branch for two out-of-range unsigned indices.

For a signed-word table, the final load, address addition and indirect
branch can now have up to two intervening instructions between each
pair. Only the registers still needed by the next step must survive.
Unknown effects, clobbers of live values, alternate entries, writable
tables and relocations remain disqualifying.

The next identical-input audit proved 185 new tables and left one former
SDK table unresolved, for a net 184 additional tables (57 main, 58 subsdk0,
69 sdk). It reached 38,314 more supported instruction slots and exposed
121 more unresolved static destinations (66,664 total). Unknown and
unlowered counts and the four incomplete modules did not change. A native
synthetic check exercised three table entries and two guard failures; the
regression tests also reject live clobbers, excess gaps and alternate roots.

The scheduled tail proof also accepts unsigned byte and halfword tables
with a separate code base. That base can be established by ADR/ADRP and
a same-register immediate ADD after the table load, provided nothing
clobbers the offset or the eventual target. The image offset and the code
base are proved separately; the table must remain read-only and
relocation-free, with the exact guard widths and scale.

The four-module embedded audit found one additional SDK table and 61
more supported instruction slots, without changing any earlier table
proof. The unresolved count fell from 66,664 to 66,663. The two compact
table widths each passed six synthetic native runs, including the
unsigned guard default and a nonzero upper half in the incoming index
register. The complete retail bundle remains blocked.

A guarded table may also be entered on a taken unsigned LO/LS branch
instead of the fallthrough of HS/HI. The proof now follows the exact
incoming arm, rejects a shared destination for both arms, and uses the
appropriate exclusive or inclusive limit. It still rejects independent
entries, signed conditions, relocations, and unproven high index bits.

The four-module audit proved 34 more tables (12 main, 3 subsdk0, 19 sdk)
and reached 2,791 additional supported instruction slots without
withdrawing any existing table proof. Unresolved static destinations
fell from 66,663 to 66,648; unknown encodings and unlowered semantics
were unchanged. Twelve native synthetic runs covered the two taken
conditions, their default paths and the W-index width. No retail boot.

#### Native bundle build memory

The bundle emitter now reuses compact, read-only decoding records internally
and looks up each instruction through its existing guard index. Native regions
are yielded as needed, and the builder releases the image, CFG, C text and
metadata before launching the system compiler. Public CFG JSON, native
instructions, source and metadata formats are unchanged.

On Linux with Python 3.10, two opposite-order pairs of a synthetic N100-profile
bundle with 250,002 decoded instructions produced byte-identical C and module
metadata. Median peak builder RSS up to compiler launch dropped from 686,606 to
552,568 KiB (131 MiB, 19.5%). Builder RSS at the launch boundary fell from
403,988 to 59,452 KiB (336 MiB); the benchmark replaced the compiler invocation
with a checkpoint, so this is not compiler memory, a full build memory ceiling,
or game performance.

#### Audit memory

The offline audit now keeps reached instructions in fixed-field records
rather than allocating a dictionary per PC. Public CFG and emitted-code paths
retain the normal row representation. On the same Linux/Python 3.10 host,
two serial comparisons in opposite orders of the strict four-module
Cortex-A57 audit produced byte-identical reports. Median peak RSS dropped
from 3,070,802 to 2,228,278 KiB (823 MiB, 27.4%); median wall time was
70.4 → 61.6 seconds. This measures offline analysis only, not game memory,
FPS, or native bundle compilation.

The audit also shares immutable decodes of common position-independent
words in a per-module cache capped at 32,768 entries. Relative targets and
PC-derived address operands are always decoded at their own PC. Compared
with the fixed-record audit above, a new pair of measurements in each run
order kept the report byte-identical and reduced median peak RSS from
2,226,366 to 1,723,270 KiB (491 MiB, 22.6%). Median runtime in these
comparisons fell from 62.2 to 56.9 seconds. No cache is used by the
native emitter or the game runtime.


#### Inline words and forward branches

The bounded inline-word proof can now follow short forward conditional paths
when every arm overwrites the link register. Synthetic native execution
verifies both arms, the link values and the distinct resulting service calls.
An indirect tail jump that can retain the original link still blocks the
proof; so do backward branches, relocated paths and possible link escapes.
An independent entry into the word is always kept.

#### Direct branches next to FDE gaps

The audit now compares each direct branch bordering a gap against its original half-open FDE ranges, not their merged coverage union. In the private Cortex-A57 audit, 926 such gaps span 42,205 unclassified slots. Of them, 531 are skipped by a forward branch inside the same FDE (28,985 slots), 192 have another same-FDE target (10,870), 151 target an address not covered by an FDE (1,424), and 52 target the start of a different FDE (926). The last group is a narrower starting point for reviewing tail-call candidates, not proof of a tail call. Overlapping endpoint ranges remain explicitly ambiguous. No extra instructions, code/data classifications, entries, or edges changed; apart from the new fields, the previous audit report is identical.

#### Embedded exception entry candidates

With `--embedded-landing-pads` and the pinned private root index, the
embedded ranges match all 87,808 external FDE ranges across the four modules.
The SDK contains 4,663 LSDA landing pads, of which 4,198 fell in previously
unclassified gaps. The opt-in audit adds 15,640 supported decoded slots in
the SDK (67,325 → 51,685 unclassified SDK slots), without introducing unknown
or unlowered encodings. It exposes 43 additional unresolved indirect calls;
the other modules' decoded coverage is unchanged. Default analysis, native
candidate output and runtime unwinding semantics are unchanged.

The separate `--embedded-roots` option removes the external index dependency
for the strict offline audit. The four-module comparison recovered all 87,808
FDE starts, the same 16,801 relocation-validated standard PLT entries, and
the same 4,663 exception destinations. Decoded coverage and unresolved
transfers match the indexed exception-entry audit; the default remains
unchanged. No ABI or native runtime behavior changed.

The independent builder can opt into the same source with `--embedded-roots`.
It preflights each input before selecting a compiler, then rechecks the original
bytes before C emission. In the N100-profile synthetic bundle, the ordinary
entry still returns the same result; calling a landing entry directly in the
native harness succeeds only with the extra roots enabled. The ABI6 candidate
variant emits a manifest preview only. This does not implement exception
unwinding or establish a full title build.



#### Remaining system contracts

The strict audit at `0deab6b` found 64 recognized-but-unlowered slots. [Independent CI at 0deab6b](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48212912689) passed. The remaining work is distinct from ordinary arithmetic:

- **Counter versus cache geometry:** `CNTPCT_EL0` returns a guest system count, while `CTR_EL0` describes guest cache geometry and coherency. The independent hosted runner negotiates an explicit callback without reading past the short bridge prefix; both `CNTPCT_EL0` and `GetSystemTick` use its same monotonic 19.2 MHz clock. The [pinned engine source](https://github.com/suyu-emu/suyu-v0.0.4/blob/5949cab3ba93233ddd1c319bfc6f010f6cfa910a/src/core/arm/recomp/arm_recomp.cpp) already reads `CoreTiming::GetClockTicks` through `HostReadCntpct`, and the strict dynamic loader negotiates the CT1 (counter) feature before publishing a requiring image. Older or statically linked loaders without the handshake still reject CT1. A module without guest-counter reads does not require CT1. The loader-side and generated-code tests use synthetic modules; this does not establish a complete game build. The ARM [generic timer](https://support.arm.com/documentation/102379/0104/The-processor-timers/Count-and-frequency) distinguishes count from frequency. Do not substitute host TSC, host cache data or zero. In the independent emitter and audit, `--guest-cpu cortex-a57` explicitly selects the [Cortex-A57 CTR_EL0 value](https://documentation-service.arm.com/static/5e906b9fc8052b1608760c7b#page=126) for the guest, matching the [pinned reference CPU configuration](https://github.com/suyu-emu/suyu-v0.0.4/blob/5949cab3ba93233ddd1c319bfc6f010f6cfa910a/src/core/arm/dynarmic/arm_dynarmic_64.cpp). A production candidate with this opt-in requires CG1: the strict dynamic loader must accept the image and bind the exact modeled cache type before native execution. Previous and statically linked loaders still reject CG1; default builds and audits still treat CTR_EL0 as unlowered. This does not model cache maintenance or barriers. The [Linux preflight at 3c21772](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48260498941) passed the four CG1 loader scenarios. The independent N100-profile synthetic boot test also exercises an actual generated CTR read: an exact match and a deliberately different comparison select different cross-module native entries with zero fallback. The test manifest is temporary and does not mark private-title candidates as engine-compatible.
- **Ordering and cache maintenance:** `DSB SY`, `DSB ISH`, `ISB`, `DC CIVAC`, `DC CVAU` and `IC IVAU` remain fail-closed. The [Arm system instruction definitions](https://support.arm.com/documentation/ddi0601/2023-09/AArch64-Instructions) distinguish their effects and scopes. Do not substitute a compiler fence or drop them until host ordering, memory completion and native-code invalidation are modeled.
- **Optional scheduling hint:** `YIELD` is a [processor hint](https://support.arm.com/documentation/ddi0602/2026-06/Base-Instructions/YIELD--Yield-?lang=en), not a guest kernel yield or a synchronization fence. The native backend discards this hint and maintains the usual slice budget. Wait and event instructions are not included.

Earlier checkpoint:

The strict private audit at `1e795aa` found 4,718,366 decoded of 4,832,742 aligned executable slots. Of these, 783 were recognized but not lowered (493 in main, 278 in SDK, 12 in subsdk0); 10 words remained unknown and 114,376 slots unclassified. It validated 207,399 relocation writes and recovered 1,218 switch sites. There were 66,482 unresolved indirect or static destinations and all four module builds remained blocked. [Independent CI for this revision](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48170543554) passed. These are static-coverage and regression results, not a boot or frame-rate result.

Historical baseline:

Fresh private four-module audit at `11a269a` (exact source artifact checked with SHA-256): 4,718,356 / 4,832,742 aligned executable slots decoded (97.63%); 4,705,545 supported-lowering slots, 12,801 recognized but unlowered, 10 unknown, 114,386 unclassified. All 207,399 relocation writes validated; 1,217 switch sites recovered, up from 906. 66,483 unresolved indirect/static targets remain; the larger graph exposed additional sites. Four modules analyzed, four blocked, zero analysis errors, strict exit 1. 53 focused local tests passed. [Independent CI at 202f179](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47964800823) passed 168 recompiler tests and two repository-policy tests; [baseline code CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47965167309) passed. No game performance inferred. Remaining target coverage is dominated by 42,861 double-memory-loaded and 16,801 PLT sites, not proof of a finite target set. FDE gap inventory: 2,196 runs, 113,814 slots. The phase remains partial.

Legacy renderer work formerly called Phase 18/18B belongs to phases 15–17 as experimental evidence. It does not close canonical phase 18 or prove 60 FPS. See [legacy notes](LOW_SPEC_PHASE18B.md). [Linux engine CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917334743) passed at a57aa68; corrected fixture/launcher checks passed at 2307dee. Independent engine and real-device acceptance remain separate.

## Historical evidence

The previous roadmap narrative and dated results are preserved verbatim in [ULTIMATE_N100_HISTORY.md](ULTIMATE_N100_HISTORY.md). Historical plans, benchmark claims and pending CI are not active tasks. See the [documentation index](README.md) and [repository audit](REPOSITORY_AUDIT.md).
