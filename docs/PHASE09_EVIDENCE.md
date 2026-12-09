# Phase 09 — detailed historical evidence

Preserved from the canonical roadmap at `af41b50`. Individual measurements and CI results retain their original scope and revisions; this is not the active work plan. See [current roadmap](DEVELOPMENT_ROADMAP.md).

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

On Linux with Python 3.10, two opposite-order pairs of a synthetic hardware-profile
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
bytes before C emission. in the synthetic bundle, the ordinary
entry still returns the same result; calling a landing entry directly in the
native harness succeeds only with the extra roots enabled. The ABI6 candidate
variant emits a manifest preview only. This does not implement exception
unwinding or establish a full title build.



#### Remaining system contracts

The strict audit at `0deab6b` found 64 recognized-but-unlowered slots. [Independent CI at 0deab6b](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48212912689) passed. The remaining work is distinct from ordinary arithmetic:

- **Counter versus cache geometry:** `CNTPCT_EL0` returns a guest system count, while `CTR_EL0` describes guest cache geometry and coherency. The independent hosted runner negotiates an explicit callback without reading past the short bridge prefix; both `CNTPCT_EL0` and `GetSystemTick` use its same monotonic 19.2 MHz clock. The [pinned engine source](https://github.com/suyu-emu/suyu-v0.0.4/blob/5949cab3ba93233ddd1c319bfc6f010f6cfa910a/src/core/arm/recomp/arm_recomp.cpp) already reads `CoreTiming::GetClockTicks` through `HostReadCntpct`, and the strict dynamic loader negotiates the CT1 (counter) feature before publishing a requiring image. Older or statically linked loaders without the handshake still reject CT1. A module without guest-counter reads does not require CT1. The loader-side and generated-code tests use synthetic modules; this does not establish a complete game build. The ARM [generic timer](https://support.arm.com/documentation/102379/0104/The-processor-timers/Count-and-frequency) distinguishes count from frequency. Do not substitute host TSC, host cache data or zero. In the independent emitter and audit, `--guest-cpu cortex-a57` explicitly selects the [Cortex-A57 CTR_EL0 value](https://documentation-service.arm.com/static/5e906b9fc8052b1608760c7b#page=126) for the guest, matching the [pinned reference CPU configuration](https://github.com/suyu-emu/suyu-v0.0.4/blob/5949cab3ba93233ddd1c319bfc6f010f6cfa910a/src/core/arm/dynarmic/arm_dynarmic_64.cpp). A production candidate with this opt-in requires CG1: the strict dynamic loader must accept the image and bind the exact modeled cache type before native execution. Previous and statically linked loaders still reject CG1; default builds and audits still treat CTR_EL0 as unlowered. This does not model cache maintenance or barriers. The [Linux preflight at 3c21772](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48260498941) passed the four CG1 loader scenarios. The independent synthetic boot test also exercises an actual generated CTR read: an exact match and a deliberately different comparison select different cross-module native entries with zero fallback. The test manifest is temporary and does not mark private-title candidates as engine-compatible.
- **Ordering and cache maintenance:** `DSB SY`, `DSB ISH`, `ISB`, `DC CIVAC`, `DC CVAU` and `IC IVAU` remain fail-closed. The [Arm system instruction definitions](https://support.arm.com/documentation/ddi0601/2023-09/AArch64-Instructions) distinguish their effects and scopes. Do not substitute a compiler fence or drop them until host ordering, memory completion and native-code invalidation are modeled.
- **Optional scheduling hint:** `YIELD` is a [processor hint](https://support.arm.com/documentation/ddi0602/2026-06/Base-Instructions/YIELD--Yield-?lang=en), not a guest kernel yield or a synchronization fence. The native backend discards this hint and maintains the usual slice budget. Wait and event instructions are not included.

Earlier checkpoint:

The strict private audit at `1e795aa` found 4,718,366 decoded of 4,832,742 aligned executable slots. Of these, 783 were recognized but not lowered (493 in main, 278 in SDK, 12 in subsdk0); 10 words remained unknown and 114,376 slots unclassified. It validated 207,399 relocation writes and recovered 1,218 switch sites. There were 66,482 unresolved indirect or static destinations and all four module builds remained blocked. [Independent CI for this revision](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/48170543554) passed. These are static-coverage and regression results, not a boot or frame-rate result.

Historical baseline:

Fresh private four-module audit at `11a269a` (exact source artifact checked with SHA-256): 4,718,356 / 4,832,742 aligned executable slots decoded (97.63%); 4,705,545 supported-lowering slots, 12,801 recognized but unlowered, 10 unknown, 114,386 unclassified. All 207,399 relocation writes validated; 1,217 switch sites recovered, up from 906. 66,483 unresolved indirect/static targets remain; the larger graph exposed additional sites. Four modules analyzed, four blocked, zero analysis errors, strict exit 1. 53 focused local tests passed. [Independent CI at 202f179](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47964800823) passed 168 recompiler tests and two repository-policy tests; [baseline code CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47965167309) passed. No game performance inferred. Remaining target coverage is dominated by 42,861 double-memory-loaded and 16,801 PLT sites, not proof of a finite target set. FDE gap inventory: 2,196 runs, 113,814 slots. The phase remains partial.

Legacy renderer work formerly called Phase 18/18B belongs to phases 15–17 as experimental evidence. It does not close canonical phase 18 or prove 60 FPS. See [legacy notes](LOW_SPEC_PHASE18B.md). [Linux engine CI](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917334743) passed at a57aa68; corrected fixture/launcher checks passed at 2307dee. Independent engine and real-device acceptance remain separate.

## Historical evidence

Historical plans and pending CI are not active tasks. See the [documentation index](README.md) and [repository audit](REPOSITORY_AUDIT.md).

## Four-module reverse-engineering catalog cross-check (2026-12-09)

The new private full archive and compact knowledge archive have identical common member CRCs, including their 87,808-function SQLite and TSV catalog. SQLite integrity_check passed locally. Against the four original NSOs supplied earlier, locally re-extracted all twelve segments and independently parsed FDE starts/ends from the embedded unwind headers; all twelve segments and all 87,808 FDE ranges matched exactly.

| Module | FDE | BL/BLR records | External direct B records | PLT entries in dossier |
|---|---:|---:|---:|---:|
| main | 56,238 | 210,136 | 14,796 | 775 |
| sdk | 21,743 | 66,236 | 3,894 | 9,486 |
| subsdk0 | 9,806 | 56,774 | 2,907 | 6,538 |
| rtld | 21 | 62 | 3 | 2 |
| Total | 87,808 | 333,208 | 21,600 | 16,801 |

All 354,808 branch/call records matched the original instruction encodings and claimed FDE ownership in a local independent check. The 46,123 BLR records specify a register, not its target. There are 61 distinct module-qualified direct-call destinations labeled other (57 SDK, 4 RTLD); they are not new roots automatically. The supplied pseudocode has 11,639 bodies with warnings and 61,816 containing undefined types. These counts certify neither reachability nor semantic equivalence.

The new `--dossier` option requires embedded roots, checks the original hash and text, exact FDE range equality, PLT stub/symbol/relocation identities, branch encodings and catalog ownership, then compares all catalog sites with the discovered graph. It reports missing sites, mismatched instruction classes, missing direct targets, and recovered/unresolved/unaccounted indirect sites separately. It does not modify roots, proof decisions or strict build readiness. The compact ZIP is useful for local search but lacks the original text/edge tables required by this option.

```sh
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --strict-cfg --guest-cpu cortex-a57 --dossier /private/full-dossier.zip > /private/catalog-cfg.json
```

The actual full strict graph with the new catalog comparison has not yet been rerun here: the container cannot clone the repository (DNS unavailable); connector changes are committed and CI provides synthetic regression checks. No private bytes, raw reports, maps or pseudocode are committed. Phase 09 stays open: indirect targets and remaining code/data classifications require independent proof.

Additional local checks: independently enumerated every raw BL/BLR and external B encoding in all non-overlapping FDE ranges. The 354,808 recorded sites are an exact set match, with zero missing or extra sites in that scope. Compact SQLite call rows matched the full TSV rows exactly. All 16,801 PLT entries passed a separate check of the four actual instructions, DT_JMPREL relocation type and dynamic symbol name. The 477 distinct native NVN SDK destinations match original RELATIVE relocations, exact FDE sizes and both modules' function-name strings; MAIN's writable runtime slots still do not prove active call targets. The verifier now rejects omitted encoded sites and emits private actionable CFG gap locations, not just counts. Raw encoding completeness within FDEs does not imply whole executable or runtime CFG completeness.

## Exact-source local dossier audit and initial pointer coverage

Recovered a source archive from the successful Linux CI artifact for `48ac8e3` and synchronized the changed auditor/catalog sources. Git blob identities of the audit, CFG, recovery, decoder and bundle builder matched `5e76c13`. The previous two-million-instruction per-module default truncated MAIN; the four-million bound completed the same analysis. No original bytes were changed.

| Metric | Embedded roots | Embedded + all initial relocation roots |
|---|---:|---:|
| Decoded aligned slots | 4,791,047 | 4,791,307 |
| Unclassified slots | 41,695 | 41,435 |
| Unresolved transfers | 66,645 | 66,648 |
| Initial executable pointer destinations not decoded | 10 | 0 |
| Initial PLT destinations not decoded | 3 | 0 |

Both audits had four blocked modules, zero module errors and 207,399 validated relocation writes. The additional 260 decoded slots exposed three additional pending transfers and one additional UDF-shaped root. The 55,806 unique initial executable pointer destinations are now all accounted for: 55,801 supported and five unknown. Of 16,801 PLT sites, 16,799 point initially to supported entries, one to an exception-encoding entry and one to a null pointer. Mutable GOT state remains unproven.

The full `--dossier` run on the all-relocation-root configuration passed the byte/FDE/PLT catalog validation in all four modules, with 352,437 of 354,808 catalog sites decoded; 2,371 remain outside the discovered graph. Every decoded direct catalog edge had a decoded destination (306,494). One catalog BLR was statically recovered; 45,942 decoded BLR sites were unresolved. These counts are not a dynamic coverage certificate.

The new evidence module classifies the ten unsupported unknown words by their architectural behavior if fetched: five UDF encodings, five A64 unallocated major-group encodings with the explicit Cortex-A57 model. Three UDFs have MOD0-prefix evidence and one has PC-relative inline-literal evidence; the latter has an unresolved LR escape. The remaining UDF is a relocation-root conflict. See [Arm UDF](https://support.arm.com/documentation/ddi0602/2021-09/Base-Instructions/UDF--Permanently-Undefined-) and [A64 top-level encodings](https://support.arm.com/documentation/ddi0602/2023-12/Index-by-Encoding). No root was dropped, no trap lowered and no claim of non-execution made.

Initial table inventory from the validated relocation plan: 1,146 named vtable/construction-table ranges in SDK/SubSDK0; 7,556 anonymous contiguous executable-pointer runs across all four modules (6,602 in MAIN). These are initial candidate tables, not reconstructed object classes or immutable runtime vtables. Named ranges had 15,869 initially supported executable pointer slots and 1,745 non-executable slots; anonymous runs included 141,040 supported slots and five exceptional slots. Overlapping named symbol ranges may count a slot more than once; table counts are not a global partition. Two focused evidence tests and 29 existing audit tests passed locally. Strict exit remains 1. Use the latest CI to confirm the integrated changes.

```sh
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --relocation-roots all --strict-cfg --guest-cpu cortex-a57 --dossier /private/full-dossier.zip > /private/phase09.json
```


## Scheduled switch recovery and complete local audit (2026-12-09)

The actual four-module strict audit completed on `5fa07048`, with all
initial relocation roots and the private dossier enabled. This change
allows up to 40 uniquely connected instructions in the scheduled-switch
trace and up to 24 intervening operations in the gap checks, verifies
index/flag preservation before the conditional guard, and checks the
relevant indexed load instead of mistaking an unrelated load for the
table access. Unknown writes, alternate entries and mutable tables
remain disqualifying. The earlier short-path proof remains available.

| Metric | Before scheduled-switch changes (all roots) | After |
|---|---:|---:|
| Decoded aligned slots | 4,791,307 | 4,808,433 |
| Supported decoded slots | 4,791,277 | 4,808,403 |
| Unclassified aligned slots | 41,435 | 24,309 |
| Recovered switch sites | 1,532 | 1,620 |
| Unclassified FDE runs | 447 | 307 |
| Unclassified slots inside FDEs | 40,875 | 23,749 |
| Decoded dossier sites | 352,437 | 353,333 |
| Dossier sites not decoded | 2,371 | 1,475 |
| Decoded direct dossier edges with decoded target | 306,494 | 307,358 |
| Unresolved indirect transfers/calls | 66,648 | 66,608 |

The four modules analyzed without module errors; all 207,399 relocation
writes validated and all 55,806 initial executable pointer destinations
were decoded (55,801 supported, five exception-encoding conflicts).
Initial PLT entries: 16,799 supported, one unknown/exception encoding,
one null. The new table inventory reports 1,146 named table ranges and
7,556 anonymous executable-pointer runs. These initial values are not
immutable runtime destinations.

The remaining 66,608 unresolved indirect sites include 44,122
double-memory-loaded sites and 16,801 PLT sites. There are still ten
unknown/exception-encoding slots and twenty recognized but unlowered
slots; none was suppressed. The total decoded-slot coverage is 99.497%
of 4,832,742 aligned executable slots. This is not a game execution or
performance measurement, nor proof that the remaining slots are data.
All four modules remain blocked, strict exit 1 and production_ready false.

Local regression checks: 64 target/CFG recovery tests, 2 focused
evidence tests, 29 audit tests, and 4 dispatch-page tests passed.
Native dispatcher tests passed with optimized GCC and with Clang
AddressSanitizer/UndefinedBehaviorSanitizer, including native calls,
misses and concurrent readers. These are synthetic dispatch tests,
not certification of the game's complete runtime target set.

The earlier [independent workflow at 5e76c13](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48416521144)
passed. The [workflow for the recovery change](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48419894593)
was still running at the time of recording. Phase 09 remains partial:
the audit, initial target coverage, and regression checks are evidence,
not a waiver of unresolved dynamic dispatch or exception contracts.


## Conservative native entry envelope (2026-12-09)

The four original modules and full private dossier were audited locally on
the exact changed source blobs (verified against GitHub). No title bytes or
raw reports are published. All modes retain strict failure on unsupported
instructions and unresolved edges.

- `162b02e`: masked/zero-extended switch indices and optional
  `--abi-switch-roots`. The latter only seeds independent possible entries
  under a bounded AAPCS64 call-preservation hypothesis, never certified edges.
  59 sites, 481 new candidate roots; the native BR still reads the actual
  computed register. A native test changes the table base and verifies both
  a different valid destination and a missing native entry.
- `64219ea`: prove index copies before comparisons across all known
  predecessor paths. Track writes between comparison and guard rather than
  incorrectly inheriting stale base/index values. Compared with the previous
  candidate audit, nine recovered switch proofs were lost and three gained;
  decoded coverage fell by 1,504 slots, a conservative correction, while
  dossier gaps fell from 301 to 280. This is not a monotonic accuracy claim.
- `8ef8708`: opt-in `--full-text-candidates` in discovery, auditor and
  bundle builder. Seed every remaining aligned decoder-supported file-backed
  text word independently. Revalidate existing recovered edges with the
  added roots. Explicitly count all remaining nonlowerable raw slots. This
  covers a superset of possible code and is not a code/data reachability
  certificate. The option does not lower an unsupported instruction, invent
  a stub, enable JIT or publish an engine-compatible manifest.

| Metric | Prior strict baseline 5fa0704 | ABI candidates + corrected aliases | Full-text candidates |
|---|---:|---:|---:|
| Decoded aligned text slots | 4,808,433 | 4,818,821 | 4,832,678 |
| Decoder-supported decoded slots | 4,808,403 | 4,818,791 | 4,832,644 |
| Unclassified slots | 24,309 | 13,921 | 64 |
| Unclassified slots within FDEs | 23,749 | — | 0 |
| Dossier encoded sites not decoded | 1,475 | 280 | 0 |
| Recovered switch sites | 1,620 | 1,619 | 1,619 |
| Unresolved indirect sites | 66,608 | 66,756 | 66,765 |
| Decoded unknown slots | 10 | 10 | 14 |
| Recognized but unlowered slots | 20 | 20 | 20 |

The full-text mode added 13,853 independent candidate roots. All 354,808
dossier encoded call/branch sites and all 4,763,748 FDE-aligned slots
are decoded; there are zero decoder-supported aligned file-backed slots
without a candidate entry. These are offline graph facts, **not** a complete
native module build. 308,685 direct catalog sites have decoded destinations;
46,123 indirect catalog sites include one recovered target and 46,122
unresolved calls. The total unresolved indirect count also includes other
indirect sites outside that catalog. All 207,399 relocations validate.
All four modules analyze without error but remain blocked (strict exit 1).
Initial PLT counts are unchanged: 16,799 supported, one exception-encoding
conflict and one null pointer.

An independent raw-word rescan accounts for the 64 still-unclassified
positions: four NSO MOD0 link words, 15 words in MOD0 headers, nine inline
literals matching the existing proved BL+8 link-acquisition pattern, and
36 zero-fill candidates. Of the 64 encodings, 45 are UDF-shaped and 19
are other unknown/data words. This is structural evidence, not proof of
non-execution. Three of the four additional decoded unknowns follow an
artificial entry at a MOD0 magic word (which itself decodes as ADR);
the fourth is another PC-relative inline literal. The 14 decoded unknown
words comprise 11 with architectural exception evidence and three with
MOD0-field evidence. Preserve conflicting independent roots, and do not
silently exclude an entry to achieve a green audit.

Local: 117 focused tests passed, followed by a separate passing
bundle/audit integration test (118 focused tests total), including actual
native lookup with GCC and Clang, invalid/misaligned addresses, unsupported
path rejection, manifest gates, and address-budget exhaustion.
Independent CI passed for [162b02e](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48421789487)
and [64219ea](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48422538772).
[8ef8708 CI](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48423163948)
and its full engine workflow were not complete at recording time.
No game FPS or title boot claim is made.

```sh
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --relocation-roots all --strict-cfg --guest-cpu cortex-a57 --dossier /private/full-dossier.zip --abi-switch-roots --full-text-candidates > /private/phase09-envelope.json
```

Phase 09 stays partial: candidate address coverage is no substitute for
certified native dispatch of legitimate runtime targets, exception/data
conflict resolution and a strict successful audit. Do not move the active
implementation gate or publish an acceptance manifest until those
requirements are demonstrated.


## Native entry map and full retail geometry verification (2026-12-09)

Commit `cd2bc63` derives an independent one-bit-per-aligned-slot entry
map from the discovered CFG, records its digest in the full-text audit,
embeds the exact map in experimental build metadata, and checks the
actual compiled native lookup at each aligned address before guest
execution. The loader rejects even a changed map with the same popcount.
Structural text evidence accounts for every absent or unsupported slot;
it also records MOD0 fields that happen to decode as instructions.

The fresh local audit on the four original NSOs analyzed all modules,
zero module errors, 207,399 relocation writes validated. Exact candidate
counts remain 4,832,644 supported decoded positions, 20 recognized but
unlowered positions, 14 decoded unknowns, 64 unclassified positions.
Of the 98 non-native positions, 22 are validated MOD0 link/header fields
(including three decoded dynamic fields), 11 are inline link literals
(nine with the bounded LR-overwrite proof and two without it), 36 are
zero-fill candidates, nine other decoded words have architectural
exception evidence, and 20 have known but unlowered semantics. Structural
roles and exception behavior are independent; no roots were dropped.
The map also records three MOD0 magic words that decode as ADR candidates.
Strict audit exit is still 1.

The new `audit_entry_geometry.py` independently reconstructs the supported
PC set from all absent positions and requires an exact match to the
auditor bitmap digest. It compiles the actual generated compact lookup
footer and run/page table, using synthetic ordinals instead of guest
function pointers. It checks each aligned slot, all three misaligned
byte addresses, and both text boundaries at two distinct load bases.

| Module | Slots | Candidate entries | Absent | Lookup checks per compiler |
|---|---:|---:|---:|---:|
| RTLD | 1,528 | 1,510 | 18 | 12,228 |
| MAIN | 2,971,324 | 2,971,316 | 8 | 23,770,596 |
| SubSDK0 | 796,682 | 796,660 | 22 | 6,373,460 |
| SDK | 1,063,208 | 1,063,158 | 50 | 8,505,668 |
| Total | 4,832,742 | 4,832,644 | 98 | 38,661,952 |

GCC and Clang both passed all checks (77,323,904 combined). This certifies
the lookup geometry and exact ordinal selection, not the title's native
function bodies. No original executable or raw private address report
is committed. The actual game-native bundle still cannot be generated
because of unsupported semantic/exception contracts; runtime coverage
and production acceptance remain blocked. Phase 09 is not closed.

```sh
python3 recompiler/audit_entry_geometry.py --exefs /private/exefs --audit /private/phase09-envelope.json --cc gcc
python3 recompiler/audit_entry_geometry.py --exefs /private/exefs --audit /private/phase09-envelope.json --cc clang
```


## Architectural classification of every remaining nonlowerable raw word

The 78 not-decoded/unknown positions (64 + 14) contain 31 distinct words.
A local LLVM 17 disassembly for Cortex-A57 recognized 10 distinct UDF
words and rejected the other 21. This is a disassembler cross-check,
not the sole evidence of exception semantics. The updated auditor
classifies all 78 using general encoding groups from Arm DDI0602:
[Reserved](https://support.arm.com/documentation/ddi0602/2022-09/Index-by-Encoding/Reserved),
[top-level](https://support.arm.com/documentation/ddi0602/2023-12/Index-by-Encoding),
and [Scalar FP/Advanced SIMD](https://support.arm.com/documentation/ddi0602/2023-06/Index-by-Encoding/Data-Processing----Scalar-Floating-Point-and-Advanced-SIMD).

| Architectural encoding evidence | Positions |
|---|---:|
| UDF | 51 |
| Reserved group | 21 |
| Unallocated major group | 5 |
| Unallocated SIMD/FP selector | 1 |
| Total | 78 |

All 78 have explicit architectural evidence; 20 other slots remain
recognized but unlowered (DSB SY/ISH, ISB, DC CIVAC/CVAU, IC IVAU).
No title-specific words or addresses are encoded into the classifier.
The extension is diagnostic only; it does not implement exception
delivery, remove independently rooted data or permit JIT/fallback.
The classification was applied to every finding in the exact prior
full-text audit, so the counts do not require treating undecoded data
as reachable code. Full strict CFG exit remains blocked. Native entry
geometry testing is not the missing title-native binary acceptance.

Local regression suite: 145 tests passed with the user's `30c97cd`
compact block/guard changes retained; seven additional focused tests
passed after adding the encoding rules and geometry regression.


## Experimental system model and complete native source generation

`bbb23c5` adds the opt-in `--hosted-system` model (explicit
Cortex-A57 profile required). Its six system operations use a separately
negotiated v1 callback with the original guest address, rejecting
unmapped/inaccessible addresses. The experimental runner models only
coherent ordinary RAM, synchronous memory accesses, immutable native text
and cooperative threads. Its cache/barrier service uses a conservative
sequentially consistent host fence. This is not a Horizon device-memory,
NVN, or guest cache-invalidation contract. UDF/reserved/unallocated words
become explicit terminal undefined-instruction entries (halted=3,
runner status 10, unchanged fault PC), not NOPs or guest exception
delivery. Production-candidate generation rejects the option.

The exact local four-module strict audit with this model, all embedded and
relocation roots, ABI switch candidates, full-text candidates and the full
private dossier analyzed 4/4 modules with zero analysis errors. All
4,832,742 aligned text slots had native entry candidates, zero
unsupported/unclassified slots. There are 78 terminal undefined entries
and 20 hosted system operations (15 DSB SY and one each DSB ISH, ISB,
DC CIVAC, DC CVAU, IC IVAU). 207,399 relocation writes validate.
66,765 indirect sites remain unresolved and all four modules remain
strict-blocked (exit 1); no finite-target or complete game-runtime proof
is claimed. The report still sets production_ready false.

Local deterministic C generation on the four original NSOs completed
and the independently calculated native entry bitmap digest matched the
audit for each module:

| Module | Generated entry candidates | Generated C bytes |
|---|---:|---:|
| RTLD | 1,528 | 924,406 |
| SubSDK0 | 796,682 | 483,183,896 |
| SDK | 1,063,208 | 647,134,406 |
| MAIN | 2,971,324 | 1,815,585,249 |
| Total | 4,832,742 | 2,946,827,957 |

Actual retail RTLD C compiled with GCC and Clang at portable x86-64
-O2. Both real libraries passed ABI layout, original instruction word
verification, and all 1,528 native lookup entries plus four boundary/
alignment probes at each of two load bases. No title execution asserted.
144 local focused regressions passed, including hosted system callback
negotiation, invalid addresses, terminal fault PC, and writable-text
rejection.

The optional Linux experimental split compiler keeps whole native
regions and their wrappers in bounded source units (64 KiB to 16 MiB),
one hidden shared module state, and the unchanged run/page dispatcher.
The large pointer and word arrays are emitted as ELF assembler data
rather than millions of C AST nodes. One compiler job by default, up to
eight explicitly requested. Link uses a response file and rejects
undefined symbols. Sparse layouts and oversized individual regions
fail closed. This bounds body-unit source size, not total peak RAM of
the assembler/linker or full title build time.

RTLD also compiled and linked through 14 body units with Clang, with
the same exact lookup and original word checks at both bases. Two
additional local split compiler tests passed (GCC/Clang cross-unit
native execution, rebase, visibility and malformed-table rejection).
The three larger real modules have generated source only; no complete
retail bundle, actual runtime target coverage, or production
system/exception contract has been certified. Phase 09 remains partial.

```sh
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --relocation-roots all --strict-cfg --guest-cpu cortex-a57 --dossier /private/full-dossier.zip --abi-switch-roots --full-text-candidates --hosted-system > /private/phase09-hosted.json
python3 recompiler/build_bundle.py --exefs /private/exefs --out /private/native-bundle --cc clang --embedded-roots --relocation-roots all --guest-cpu cortex-a57 --abi-switch-roots --full-text-candidates --hosted-system --unit-source-bytes 2097152 --compile-jobs 1
```

The second command is the experimental full-build path, not a claim
that its complete retail invocation has succeeded.

Private source partition validation: at 1 MiB body-unit budget, RTLD,
SubSDK0 and SDK split successfully into 1, 418 and 560 units. MAIN has
one generated native region of 1,353,167 bytes; the 1 MiB bound correctly
rejected it. With a 2 MiB bound MAIN partitioned into 785 body units.
All four modules' complete generated sources have thus passed partitioning
with the stated per-module budgets. The dispatcher source remains under
4.4 KiB per module and the separate MAIN assembler table is about 130 MB;
its actual assembly/link resource requirements are not yet certified.
The independent recompiler and Linux low-spec tests at [bbb23c5](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48430040446) passed; the full engine workflow was cancelled. Split-compiler CI at [846d0b9](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48430901615) was still running at recording time.


## Phase 09 scoped exit: actual native binary and registry coverage

2026-12-09. Implementation `d19b00a`, `d4d1601`, `3ab01bf`.
All four private original NSOs were compiled and linked into actual
experimental native x86-64 shared libraries; the original C sources were
the exact previously generated hosted-system sources. The private
certification bundle was assembled locally from those sources, matching
ABI headers, entry maps and compiled libraries, with all artifact and
original NSO hashes checked by Bundle. It was not a single invocation
of the final builder. RTLD used Clang -O2; MAIN, SDK and SubSDK0 used
Clang -O0 for binary verification only. SDK/MAIN used relative ELF
entry tables and LLD, SubSDK0 the absolute pointer table and LLD.
RTLD also passed the relative-table variant. Default optimized builds
remain -O2. No production manifest was emitted.

| Module | Actual compiled entries | Unresolved indirect sites checked | BR/BLR/RET single-step cases | Native file bytes |
|---|---:|---:|---:|---:|
| RTLD | 1,528 | 9 | 540 | 576,360 |
| MAIN | 2,971,324 | 36,643 | 1,263,900 | 1,325,747,696 |
| SubSDK0 | 796,682 | 10,977 | 308,280 | 380,015,608 |
| SDK | 1,063,208 | 19,136 | 606,015 | 479,241,216 |
| Total | 4,832,742 | 66,765 | 2,178,735 | 2,185,580,880 |

All modules independently passed original-word, ABI layout and exhaustive
native lookup verification at load biases 0x10000 and 0x100000000.
MAIN completed 785 body units plus dispatcher/assembler, linked and
verified locally. No OOM kills occurred. The relative-table option stores
signed ELF PC-relative 32-bit entries instead of 64-bit dynamically
relocated pointers; link overflow is fatal. Synthetic GCC/Clang tests
verify rebasing, hidden symbol visibility, cross-unit execution and the
exact reduction of one dynamic relocation per entry. This is not a
game FPS measurement.

The actual four-module bundle passed the strict native-coverage
certifier `recompiler/certify_indirect.py` on `3ab01bf`, exit 0,
`cfg_native_coverage_certified: true`, `production_ready: false`.
It checked 4,832,758 aligned lookup/boundary probes, 19,330,978 real
C++ AotDispatch registry checks including every misaligned byte
offset, 32 valid and 24 invalid computed transfers through the real
runner, 417,763 direct B/BL single steps, all 145,249 raw BR/BLR/RET
sites with 15 target cases each, and all 78 terminal undefined entries.
All 20 hosted ordinary-RAM system instructions also executed with the
negotiated callback in the local bundle; three invalid cache addresses
stopped at their original PC. These are controlled single-step/two-step
tests, not a continuous title boot. 207,399 relocation writes and
55,806 unique initial executable destinations are accounted for;
16,800 initial PLT entries decode and one is null. All 354,808 dossier
sites and all 4,763,748 FDE-aligned slots are covered, with zero FDE
gaps, zero unresolved direct/fallthrough edges and zero unsupported
or unclassified slots under the hosted model.

The static-only strict CFG audit still exits 1 and retains 66,765
unresolved indirect sites; their dynamic finite target sets are not
claimed. The existing exit gate explicitly permits strict native-only
dispatch coverage instead of finite target sets. Actual compiled
lookup membership covers every aligned executable position; original
computed targets and LR are preserved and missing/misaligned targets
are rejected without interpreter/JIT. Tail-call candidates, non-returning
paths and switch targets need not assume a specific return or indirect
edge: the conservative native entry envelope covers every continuation,
and the static report retains its recovered edges and uncertainty.
All residual data/exception conflicts are retained; the hosted terminal
fault is explicit and is not Horizon exception delivery. Production
cache/device semantics, real guest exception delivery, native
production ABI integration, full game boot and performance remain
open in phases 07/10/11/12/13 and later acceptance gates.

Regression: independent full workflow passed on [d19b00a](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48432886321)
and [d4d1601](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48433077706).
The exact strengthened certificate revision [3ab01bf](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48434042435)
passed the repository policy and entire independent unittest step;
informational performance A/B steps were still running at recording.
The broad Linux Qt suite on d4d1601 exposed an unrelated fake exporter
fixture matching the random parent directory instead of the filename.
`8dc4325` fixes only the fixture and makes its good-run regression
explicitly use a misleading parent path. Its broad Linux and Windows
launcher CI were still in progress. The phase-09 scoped closure uses
the passed exact independent regression step and real binary
certificate, not a claim that all engine/launcher CI or production
acceptance is complete.

Reproduce the experimental certificate locally with legal private
inputs (never publish the bundle, generated sources or raw reports):

```sh
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --relocation-roots all --strict-cfg --guest-cpu cortex-a57 --dossier /private/full-dossier.zip --abi-switch-roots --full-text-candidates --hosted-system > /private/phase09-hosted.json
# Static-only audit returns 1 for retained indirect uncertainty.
python3 recompiler/build_bundle.py --exefs /private/exefs --out /private/native-bundle --cc clang --embedded-roots --relocation-roots all --guest-cpu cortex-a57 --abi-switch-roots --full-text-candidates --hosted-system --unit-source-bytes 2097152 --compile-jobs 1 --certification-build --relative-entries --split-linker lld
c++ -std=c++20 -O2 -shared -fPIC runtime/kart_runtime/experimental_runner.cpp -o /private/runner.so
python3 recompiler/certify_indirect.py --exefs /private/exefs --audit /private/phase09-hosted.json --bundle /private/native-bundle --runner /private/runner.so
```

The combined all-relative builder command is the reproducible proposed
path; the measured private certificate used the mixed compiled variants
listed above, not an assertion that this exact all-relative command was
run end to end. Phase 09 is closed as the scoped CFG/native-address
coverage milestone for the four inventoried original NSOs. No claim
of production game compatibility or semantic equivalence is made.
