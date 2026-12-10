# Phase 10 — native lowering and production ABI acceptance

Closed for the scoped Phase 10 exit gate; historical implementation notes below retain their original limitations. Phase 09 remains closed
only for its explicitly scoped CFG/native-address coverage. Phase 07 engine
acceptance remains deferred, not waived.

## Work and evidence

- Candidate-only exact local direct edges remove redundant dispatch checks
  at a negotiated base; retain all target instruction guards and budgets.
  Commit 178a7e8; exact independent recompiler workflow 48440221500 passed
  (320 tests; all informational A/B steps completed).
- Decoded scalar register access is emitted directly; W promotion,
  zero-extension, SP/XZR distinction and discarded-result side effects are
  preserved by design. O0/O2 regression and deterministic split DSO tests
  added in 970d1e3. Exact revision CI acceptance must be checked.
- The C++ router integration fixture loads two actual generated candidate
  DSOs with the shared ABI6 context, checks both module handshakes and
  dispatches BLR/RET cross-module transfers, stale-code rejection,
  generation invalidation and fail-closed address misses. This does not
  wire the production engine's loader or mapping lifecycle. CI pending.
- Local exact source archive for c544fba verified against the Actions SHA-256;
  all six focused register/reproducibility/direct-chain/router tests passed.
- Candidate ABI negotiation checks now run once per native entry when local
  chains are enabled; quiescent host reconfiguration is mandatory. Retained
  pointers still reject revoked capabilities, and every instruction checks
  generation, PC, original word and execution budget. Fourteen focused tests
  passed locally (GCC/Clang). No change to the unchained default.

## Exit checklist

- [x] Confirm independent suite for the final translator revision, including
  deterministic native binaries under the pinned compiler/flags. Exact
  archived source at b900ef1 passed workflow 48451957613; the subsequent
  e660cd7 changes only real-engine preflight tests.
- [x] Establish a real production contract for the six hosted system
  instruction forms (DSB SY/ISH, ISB, DC CIVAC/CVAU, IC IVAU), including
  address validation, cache/mapping invalidation and synchronization.
- [x] Establish real guest undefined-instruction exception delivery;
  the 78 explicit terminal entries in the experimental certificate cannot
  simply be silently skipped or marked as real delivered exceptions.
- [x] Rebuild the exact private four-module candidate with the SE1 ABI
  and verify native entry coverage and cross-module integration in the
  independent certification host (see exact evidence below). This does
  not certify legacy-engine compatibility.
- [x] Validate production host negotiation and memory/guard lifecycle
  against the pinned engine and reject any incomplete contract.
- [x] Record measured native A/B results and exact limitations. No game FPS
  claims from synthetic workloads, no production manifest before acceptance.

The phase 11 complete architectural semantics gate stays separate; any
required phase 10 dependency must be explicit and fail closed. No interpreter,
JIT, dummy success callbacks or fallback is permitted.

## Entry-gate local A/B (synthetic, not game FPS)

AMD EPYC 9V74 virtual x86-64 environment; GCC 14.2.0 and Clang 17.0.0,
-O2, portable x86-64, identical checksums, 7 samples (first discarded).
Compare the same local chains and cold-path guard with the former per-instruction
ABI gate. Guest instruction throughput in millions per second:

| Compiler | Dispatch old → new | Vector old → new | Executable bytes old → new |
|---|---:|---:|---:|
| GCC | 192.917 → 298.601 (+54.78%) | 119.777 → 205.475 (+71.55%) | 212040 → 208384 |
| Clang | 239.750 → 288.285 (+20.24%) | 261.472 → 264.014 (+0.97%) | 208128 → 179416 |

Unchained results were mixed (GCC vector -1.37%, Clang vector -3.59% and
Clang executable +4.96%), so entry-gate hoisting is enabled by default only
when native local chains are selected. This is a single synthetic benchmark
on a virtual host, not representative low-end hardware evidence. CI and
private-title production system/exception semantics remain open.

## Pinned engine trap incompatibility

Source audit of pinned Suyu `5949cab3ba93233ddd1c319bfc6f010f6cfa910a`
`src/core/arm/recomp/arm_recomp.cpp`: halt 2 is unhandled, halt 3 is an
instruction breakpoint, halt 4 is IC IVAU (address transported in pending_svc,
PC retained until the host invalidates the instruction cache). The experimental
undefined stop uses 3, which must not be presented to that host as genuine
undefined-instruction delivery. The existing IC IVAU handler is not proof of
complete address-translation/cache-maintenance semantics. Keep production
hosted-system lowering blocked until the explicit contracts are implemented.

## SE1 system and exception event candidate

Commit `79ff981` adds explicit opt-in `--candidate-system-events` (ABI6 candidate,
Cortex-A57 model only). Required feature bit 7; the legacy production loader
must reject it until it implements the host contract. Six system forms and
undefined instructions now have separate native candidate lowering. The
callback receives operation, precise guest PC, original word and effective
address. Result 1 retires a system operation, 2 accepts a synchronous fault
event (halt 5, original PC preserved), and 0 rejects. Undefined cannot retire
and does not use the legacy breakpoint halt 3. No ABI layout changes or
production stamp. Split full-text candidate compilation is opt-in. These
changes are native event transport, not actual Horizon exception delivery.

Local exact archive for 79ff981 was checked against its Actions SHA-256;
GCC initially rejected a missing brace in system-event C emission with
-Werror=misleading-indentation. Fixed in the following revision; both
SE1 focused tests passed locally under GCC and Clang. The four original
private NSOs were recovered from user-provided files, parsed as NSO0,
with 207,399 relocation writes validated. Independent raw word inventory
matches prior evidence: 78 explicit undefined entries and 20 system
instructions (15 DSB SY, 1 each DSB ISH, ISB, DC CIVAC, DC CVAU, IC IVAU).
This is not a new whole-title compiled native coverage certificate.

The complete private RTLD module was compiled as an SE1 candidate at -O2
under both GCC and Clang (all 1,528 aligned slots, 1,532 lookup checks per
compiler, four negative probes). With native word guards enabled, all 18
original undefined instruction entries produced an exact event and stopped
at the original PC, preserving other context fields. This is real RTLD
native entry acceptance for the candidate subset, not a four-module or
Horizon exception delivery certificate.

The first-party C++ SystemEventHost owns a per-thread precise fault mailbox
and explicitly delegates synchronization, address translation, cache-line
maintenance and alias invalidation to authoritative backend callbacks.
Missing callbacks and a pending mailbox reject further execution. The
native integration fixture exercises the C++ ABI6 layout, successful cache
maintenance, generation invalidation, translation and permission faults,
and precise undefined events. The fixture models synchronous coherent RAM,
not the production engine's complete cache/exception backend.


## Complete private SE1 candidate rebuild and native certificate

Exact source: `f13661c041dbd7e99374e239527b1b4c4decf76a` (all five changed
file blob identities checked against the local build/test sources).
Linux x86-64, Clang, split 2 MiB C translation units, three compile jobs,
relative entry tables, lld, certification-only -O0 build. The original
four private NSOs were rebuilt into actual native shared libraries.
No private inputs, generated code, addresses, native libraries or raw
reports are published. The candidate manifest is not a production stamp.

The new native C++ CandidateAbi registry checks all module identities,
mapping ranges, original translated text, features, mandatory handshakes,
guard generation and every aligned entry before publishing dispatch.
Incomplete setup fails closed and revokes partially negotiated modules.
The independent certification driver executed the following on the
complete four-module native build; all checks passed:

| Module | Native entries | Direct B/BL sites | Raw indirect execution cases | Precise undefined events | Other SE1 events |
|---|---:|---:|---:|---:|---:|
| RTLD | 1,528 | 130 | 540 | 18 | 0 |
| MAIN | 2,971,324 | 249,586 | 1,263,900 | 8 | 0 |
| SUBSDK0 | 796,682 | 76,839 | 308,280 | 10 | 12 |
| SDK | 1,063,208 | 91,208 | 606,015 | 42 | 8 |
| Total | 4,832,742 | 417,763 | 2,178,735 | 78 | 20 |

Raw indirect instruction inventory: 145,249 BR/BLR/RET instructions
(including RET; not the Phase 09 unresolved-site denominator).
32 successful two-instruction native dispatch cases across the module
inventory and 24 invalid-target rejection cases. 207,399 relocations
validated. Required feature union 227 (FM1, GG1, CT1, CG1, SE1).
The complete local certificate exited successfully, with
`production_ready=false`. The two-module synthetic certificate and
negative inventory/feature/artifact checks also passed.

Reproduction (paths are deliberately private):

```sh
python recompiler/build_bundle.py --exefs PRIVATE_EXEFS --out PRIVATE_CANDIDATE \
  --cc clang --candidate --engine-version phase10-se1-audit --update 4.0.1 \
  --expected-module rtld --expected-module main --expected-module subsdk0 \
  --expected-module sdk --embedded-roots --relocation-roots all \
  --guest-cpu cortex-a57 --abi-switch-roots --full-text-candidates \
  --candidate-system-events --unit-source-bytes 2097152 --compile-jobs 3 \
  --relative-entries --split-linker lld --certification-build
python recompiler/certify_candidate.py --exefs PRIVATE_EXEFS \
  --bundle PRIVATE_CANDIDATE --expected-module rtld --expected-module main \
  --expected-module subsdk0 --expected-module sdk
```

The verification host uses immutable coherent RAM, code-word checks and
a precise fault mailbox. It is not a device-capable production memory
backend or a Horizon exception dispatcher. Real production system/cache
semantics, actual guest exception delivery, pinned engine integration
and exact-revision CI acceptance remain open. Phase 10 stays active.

## Production SE1 integration (implementation and focused validation)

- `a4e0663`: authoritative native AddressSpace cache-line validation under
  the mapping lock; translation and read-permission faults; explicit refusal
  of unsupported memory types. Physical aliases retain their physical identity.
  GameKernel accepts a precise executor fault at the dispatch boundary,
  records the first fault and architectural thread context, terminates the
  retail process, cancels outstanding and future waits, and refuses new threads.
- `8bbd9b7`: final patch 0058 applies to the pinned fork. The dynamic
  loader negotiates SE1 only with GG1. ArmRecomp uses the actual native
  AddressSpace and memory cache maintenance callbacks; DSB publishes CPU
  writes through the existing GPU coherency backend, and IC IVAU/ISB
  conservatively invalidate all native guard aliases. A distinct terminal
  halt preserves the PC and delivers the mailbox to GameKernel without
  invoking an unsupported-opcode fallback. This implements the retail
  non-debug fatal exception policy, not userland handler continuation or
  debugger exception recovery.
- `701dd78`: actual-engine synthetic boot tests compile first-party SE1
  candidates and require exact undefined/translation fault diagnostics,
  six successful system operations before the deliberate undefined fault,
  and zero fallback transitions. The synthetic fixtures themselves build
  locally with required feature union 131.
- Independent translator suite at `f13661c`: workflow
  [48446939151](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48446939151)
  succeeded. The independent suite at `a4e0663` also succeeded
  ([48449840017](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48449840017)).
  Seven focused candidate/guard/SE1 tests passed locally with the exact
  archived recompiler source from that latter revision.
- GCC C++20 -O2 -Wall -Wextra -Werror runtime tests passed locally, including
  permission-hidden aliases, translated physical lines, exact fatal context
  preservation, and a second guest thread whose 60-second sleep is canceled
  when the first thread faults. Neither guest thread resumes after delivery.
- Exact pinned-patch recovery and Phase 3/4/5/6 focused workflows succeeded
  at `8bbd9b7`. Linux low-spec and Windows launcher tests succeeded at
  `701dd78` (runs 48450955004 and 48450954901). Full engine compilation and
  actual SE1 boot acceptance remain mandatory; these focused tests do not
  by themselves close that gate.

Do not promote the private candidate manifest or claim Phase 10 closed
until exact patched-engine SE1 integration has passed.

- Exact archived source at `b900ef1` passed the complete independent
  AArch64 recompiler workflow [48451957613](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48451957613).
  Its source tarball SHA-256 was verified locally; the recompiler tree is
  byte-identical to the original `f13661c` certificate source. Re-running
  the full private native candidate certificate reproduced every count
  exactly, with no discrepancy. Runtime address-space and game-kernel tests
  also passed under Clang AddressSanitizer and UndefinedBehaviorSanitizer.
- `e660cd7` extends real-engine preflight to 26 scenarios: missing SE1,
  SE1 without GG1, explicit SE1 refusal, and SE1 accepted before missing
  mandatory GG1 export must all reject without executing guest code.
  Full engine validation run [48452160433](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48452160433)
  has not yet returned a passing result. Phase 10 remains open.

## Closure — 2026-12-09 (Uruguay)

The previously pending exact engine run at `e660cd7` [48452160433](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48452160433) completed successfully. The patched engine and exporter compiled, all 26 preflight scenarios passed, and actual engine boot of first-party synthetic native modules passed `candidate-se1-all` (14 native blocks, all six system forms followed by the expected precise terminal undefined exception) and `candidate-se1-unmapped` (8 native blocks, precise translation fault), both with zero fallback transitions. The tests require exact PC, instruction word, kind, operation and address, a single terminal event and completed coverage. The other exact-revision Windows loader smoke, Linux low-spec tests and Windows launcher tests passed. The independent suite at `b900ef1` and repeated four-module offline certificate remain the translator evidence; `183097c` changes only this evidence document. This satisfies the scoped implementation gate, not full private-title boot, full FP/atomic semantics, or production manifest authorization. Retail non-debug fatal exception policy only; no debugger or resumable user exception claim. Phase 07 remains deferred, Phase 11 is active, and production_ready remains false for the private candidate.
