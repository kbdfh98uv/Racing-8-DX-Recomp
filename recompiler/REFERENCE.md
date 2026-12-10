> Historical and detailed technical reference preserved at `af41b50`. Use the [quickstart](README.md) and [canonical roadmap](../docs/DEVELOPMENT_ROADMAP.md) for current status.

# Independent AArch64 recompilation toolchain

> Component implementation history and usage. The [canonical roadmap](../docs/DEVELOPMENT_ROADMAP.md) controls the active phase and exit gates. Older 'next' statements are historical.

Phase 8: read-only NSO0/ELF64 input inspector. This component uses Python 3 standard library only. It does not link or invoke Suyu or SwitchRECOMP, and does not execute guest instructions. The production exporter is deliberately unchanged.

```
python3 recompiler/inspect_image.py /path/to/decrypted/main
python3 -m unittest discover -s recompiler -v
```

JSON records contain segment virtual ranges, permissions, content digests, entry point, symbol identities, RELA records, dynamic tags and candidate function entry addresses (entry and defined executable function symbols). NSO LZ4 blocks and optional SHA-256 checks are supported. ELF support covers little-endian AArch64 executables/shared objects with ordinary program and section tables. Sectionless dynamic ELF and NSO without header symbol tables can discover symbols using bounded SysV DT_HASH or GNU DT_GNU_HASH metadata; when both are present their symbol counts must agree. Symbol-free RELA records, standard RELR packed relative relocations and a restricted full-word REL subset (NONE, ABS64, GLOB_DAT, JUMP_SLOT, RELATIVE) are supported. Other implicit relocation classes remain unsupported. Extended ELF header numbering and companion extended symbol section indexes are parsed; existing runtime consumers still reject unsupported special sections. GNU hash parsing validates structural bounds and chain termination, not name-hash authenticity. This is a metadata reader, not a loader; relocations are reported, not applied. Stripped NSO symbol discovery uses header or bounded dynamic hash metadata. Function entries are seeds, not a complete CFG. The input and mapped-image limits are 512 MiB; this is an offline tool, not a runtime memory budget.

Next: independent AArch64 decoder, direct-branch and call graph discovery, deterministic C lowering. The final exporter must fail closed on unsupported reachable instructions. Commercial coverage and game execution remain unverified; phase 7's outstanding certification is deferred at the user's direction.

## Initial decoder and CFG

```sh
python3 recompiler/cfg.py /path/to/decrypted/main
```

The first decoder recognizes direct/conditional branches, register branches, calls/returns, PC-relative address generation, move-wide, immediate add/subtract, integer unsigned-offset loads/stores, NOP and SVC. It reports all other encodings explicitly as unsupported. Reachability begins at the entry and executable function symbols, follows known edges and splits blocks at discovered targets. Unknown indirect targets remain explicit unresolved edges. No code is interpreted; no C semantics are emitted yet. The graph is intentionally marked incomplete until indirect target discovery and full instruction coverage are implemented.

## First native C emitter (phase 10)

```sh
python3 recompiler/emit_c.py /path/to/decrypted/main --out /tmp/aot-image
cc -std=c11 -O2 -shared -fPIC /tmp/aot-image/image.c -o /tmp/aot-image/image.so
```

This initial translator emits real native functions for supported reachable instructions, with ABI6 context offsets, explicit flags and bounded memory access. It uses immutable sorted native lookup entries and a native-only slice runner. Unknown destinations leave the slice, and unsupported reachable instructions stop generation. Extra known entry addresses can be supplied with --root. The independent module deliberately exports an experimental ABI symbol, not the strict engine ABI handshake: GG1/FM1/FPX1/DM1, relocation integration, exact timing and full coverage remain unfinished. The existing game exporter is not replaced.

The decoder and emitter also support shifted-register ADD/SUB and their flag-setting forms, logical register operations (including complemented operands), and integer multiply-add/subtract. Invalid 32-bit shift amounts and reserved encodings are rejected offline.

## Native basic blocks and integer function support

The emitter now groups straight-line instructions in a native C body per recovered block. Each known PC keeps a native entry wrapper for indirect entry or budget resumption; the existing instruction budget is charged inside the body, not once per fused block. Added logical immediates, bitfields, conditional selects, integer divide, variable shifts, unscaled/pre/post-index loads/stores and stack register pairs. These are initial integer semantics only; the full guest memory ABI, exact fault semantics, floating point/NEON, atomics and game coverage remain open.

## Multi-module native bundle

```sh
python3 recompiler/build_bundle.py --exefs /private/exefs --out /tmp/native-bundle --cc gcc
```

The builder compiles rtld, main, subsdk0..9 and sdk in canonical order, one module at a time to bound compiler concurrency. Each module has its generated C, context header, native shared library, metadata and unresolved-edge report. The experimental manifest records source/input/native hashes. Failed builds remove only the newly created output. It does not emit the production module.json or claim full ABI6 compatibility. On Linux and MinGW-targeted GCC/Clang it uses the x86-64 baseline; Windows runtime testing remains deferred. It does not apply module relocations itself.

## Independent native runtime bridge

Linux x86-64, from repository root:
```sh
c++ -std=c++20 -O2 -shared -fPIC runtime/kart_runtime/experimental_runner.cpp -o /tmp/kart-runner.so
python3 recompiler/run_bundle.py --exefs /private/exefs --bundle /tmp/native-bundle --runner /tmp/kart-runner.so
```

The setup layer maps original NSO segments into a bounded flat address space, resolves ordinary ABS64/GLOB_DAT/JUMP_SLOT/RELATIVE relocations, rejects unsupported/strong unresolved imports and nonwritable targets, validates hashes and loads native libraries. The C++ runner uses the existing lock-free AotDispatch and ABI6 host-memory callbacks. It rejects unmapped and nonwritable accesses, missing native entry points and nonprogressing slices; all runtime dispatch stays native. SVC returns to the caller; no services, renderer, guest scheduler, TLS relocations or complete game support are claimed. Only load your own trusted locally compiled bundles. There is no runtime opcode decoding or JIT.

## Experimental guest process scheduler (phase 13)

The native runner now exports kart_experimental_process and Bundle.process(). It
implements a bounded cooperative scheduler for up to 16 guest threads on one
host thread, with a shared instruction budget, a wall-clock deadline, and
monotonic host-time sleeps. The initial SVC subset covers CreateThread,
StartThread, ExitThread, ExitProcess, SleepThread, CloseHandle and GetThreadId.
Unknown services stop with status 2; invalid operations stop with status 7
rather than returning an invented Horizon result code.

This is an experimental native-only process runner, not the full Horizon kernel:
thread priorities/affinity are validated but not enforced, TLS allocation,
waitable objects, IPC, memory allocation SVCs, exact result codes and guest
thread-return trampolines remain unimplemented. Process state is local to one
process() call and cannot be resumed after it returns. The original run()
interface still stops at the first SVC and is unchanged.

## Expanded scalar and integer SIMD coverage

The initial native translator now includes system-register moves (TPIDR_EL0, TPIDRRO_EL0 read, NZCV, FPCR and FPSR), signed and register-offset loads, literal loads, ADC/SBC, extended operands, EXTR and integer unary operations. NEON integer lane arithmetic ADD/SUB/MUL, logical AND/ORR/EOR/BIC, DUP/UMOV/INS, scalar FMOV bit transfers and unsigned-offset SIMD B/H/S/D/Q memory operations are implemented. FP arithmetic, FPCR/FPSR exception/rounding semantics, additional SIMD instructions, exclusive operations and full decoder coverage are not yet implemented. No production ABI claim.

Scalar LDXR/LDAXR/STXR/STLXR, LDAR/STLR, CLREX and DMB now use ABI6 host memory callbacks and C11 fences. The cooperative runner tracks one reservation, invalidates it on stores and scheduling/SVC boundaries, rejects misalignment and enforces permissions. This is not a multicore memory-model certification; pair exclusives, LSE atomics, device ordering and DSB/ISB remain pending.

Scalar FP32/FP64 FADD, FSUB, FMUL, FDIV, FSQRT, FABS, FNEG, FCMP/FCMPE and FCSEL now have native lowering. The arithmetic path uses explicit baseline x86-64 SSE2 with saved/restored MXCSR, default ARM FPCR only, NaN quieting/propagation and FPSR exception mapping. Subnormal operands/results, underflow and nondefault FPCR stop explicitly; vector floating-point arithmetic, fused operations, conversions and full FP exception/rounding semantics remain incomplete.

The process runner now provides a 64 KiB default stack with an unmapped guard page, a zeroed 0x200-byte TLS slot per guest thread exposed through TPIDRRO_EL0, and opt-in bounded heap backing (Bundle(..., heap_capacity=...)). SVC SetHeapSize commits/shrinks logical heap access in 2 MiB increments, zeroing changed bytes; heap backing is initially reserved in the host bytearray and the logical commit is not an OS lazy physical allocation. TLS slots are cleared on thread creation/reuse. Memory permissions are checked by the native callbacks. This is not complete Horizon virtual memory, ELF TLS or IPC; heap mapping is scoped to a single process() invocation.

Static indirect discovery follows bounded single-predecessor traces, tracks module-relative addresses, constants and read-only data, and keeps unknown indirect targets explicit. It does not use mutable GOT contents as proof or claim complete jump-table coverage. NEON FP32/FP64 FADD, FSUB, FMUL, FDIV and FSQRT use the same restricted scalar bit semantics, accumulating FPSR and committing the destination only if every lane succeeds. General FPCR rounding, denormals, FMA and FP conversions remain open.

The cooperative scheduler now has separate readable/writable event endpoints, CreateEvent, SignalEvent, ClearEvent, ResetSignal, WaitSynchronization and CancelSynchronization, with bounded handle arrays, multi-object wait, thread-exit signaling, timeout and cancellation. Waits preserve object lifetime by explicitly rejecting concurrent handle closure; full Horizon reference-counting, priority inheritance, mutex arbitration, IPC and real multicore semantics remain incomplete. Unsupported requests are rejected rather than faked.

## Native RomFS reader

`runtime/kart_runtime/native_romfs.h` mounts an already decrypted raw RomFS image, indexes its validated directory/file records, and streams only requested file ranges from disk. It validates bounds, parent/sibling chains, duplicate/orphaned entries, metadata overlaps, names and file extents. It does not extract files to host paths or require Suyu. This is a read-only filesystem foundation, not yet a guest IPC filesystem service; NCA/IVFC integrity and crypto are outside this reader, and the RomFS hash chains are not used for lookup or authenticated.

The optional decrypted RomFS mount (`Bundle(...,romfs=path)`) is connected to the native process via SVC ConnectToNamedPort/SendSyncRequest. A restricted version-0 non-domain CMIF path implements sm: Initialize/GetService(fsp-srv), FSP SetCurrentProcess/OpenDataStorageByCurrentProcess, IStorage GetSize/Read with a single B descriptor and bounded streaming reads. Session handles are distinct from thread/event handles. Unknown services, unsupported message layouts, domains, TIPC, user-buffer IPC and writes stop explicitly. No claim of full libnx/Horizon compatibility or commercial boot.

CMIF storage sessions also support ConvertCurrentObjectToDomain, object creation and closure, monotonic per-session object IDs and domain response headers. Only storage commands already implemented are accepted; domain input objects, cloning, context tokens and unsupported message layouts remain rejected.

The independent runner now caches permissions for fully mapped 4 KiB pages (one byte per page, bounded to 256 KiB), preserving exact range checks for partial or cross-page accesses. Heap changes update the cache and stores still invalidate the exclusive monitor. This is a callback fast path, not yet generated-code DM1 or an N100 performance result.

Conditional compare CCMP/CCMN (32/64-bit, register and immediate) now lowers directly to native NZCV arithmetic or the encoded fallback flags. The native regression covers all condition codes and incoming NZCV combinations, with integer overflow/carry boundary inputs. This is not full AArch64 coverage.

Widening integer multiply-add/subtract (SMADDL/SMSUBL/UMADDL/UMSUBL) and high-half multiply (SMULH/UMULH) now emit native unsigned arithmetic with signed correction. The high-half helper uses compiler wide multiply where available and a portable 32-bit limb fallback otherwise. Tests cover both paths, register aliases, ZR and unchanged NZCV against Python big integers.

Integer NEON register comparisons CMEQ/CMGT/CMGE/CMHI/CMHS/CMTST now lower to native lane masks, with signed comparisons using unsigned sign-bit bias. Valid 64/128-bit arrangements, alias-safe writes, upper-half clearing and unchanged NZCV/FPSR are tested against independent Python results. Reserved 1D encodings remain rejected.

NEON EXT, ZIP1/2, UZP1/2 and TRN1/2 now lower to native byte/lane permutation helpers. All valid 64/128-bit vector arrangements and EXT offsets are covered by independent Python reference tests, including destination aliases, upper-half clearing and unchanged NZCV/FPSR. Reserved arrangements and offsets are rejected offline.

## Explicit coverage accounting (phase 12 prerequisite)

Run `python3 recompiler/cfg.py /private/exefs/main --summary` before export to obtain aligned executable slots, decoded/supported/unsupported slots, unclassified slots, opcode histogram, unresolved edge histogram and unsupported PC/word records. Unclassified slots may be code or embedded data; supported decoded slots are not proof of emitted or executed code. Successful bundles now include this report in each hashed `image.json`. Coverage remains explicitly incomplete; this is not production exporter integration.

### Guarded switch table recovery

The CFG recognizes the bounded `CMP Windex,#last; B.HI default; ADR table; LDRSW offset,[table,Windex,UXTW #2]; ADR base; ADD target,base,offset; BR target` pattern. Every table entry must be file-backed read-only non-executable data, relocation-free, and point to an aligned executable instruction. The bound is at most 256 entries. Known alternate entries invalidate the proof, including after discovery. `recovered_switches` records the proven local targets; native dispatch still checks actual computed PCs. Other switch shapes and whole-program reachability remain incomplete.

### Whole-ExeFS audit (phases 08–12)

Run locally with your own decrypted modules: `python3 recompiler/audit_exefs.py --exefs /private/exefs > audit.json`. It scans rtld/main/subsdk0..9/sdk sequentially without compiling, reports aggregate coverage and unsupported raw instruction frequencies, and continues past malformed modules. Exit 0 means analyzed without the current explicit emitter blockers (not production-ready); 1 means unsupported reachable instructions or invalid fallthrough; 2 means analysis errors. Keep the report private unless you intentionally share redacted aggregate counts. Unclassified slots are not assumed to be code, and unknown indirect branches remain open. No commercial input is bundled.

### Cross-module relocation preflight

Use `python3 recompiler/audit_exefs.py --exefs /private/exefs --relocations` to additionally validate the experimental module layout, symbol resolution and relocation destinations before any guest memory allocation or native compilation. It retains parsed images for this optional check (bounded mapped-byte budget, not a bound on total Python RSS). Symbol resolution indexes eligible definitions once in the existing experimental lookup order; it does not claim exact title dynamic-linker semantics. A blocked relocation plan produces a nonzero exit. Neither a validated plan nor a successful audit certifies production compatibility.

### Phase 8 relocation metadata

REL JUMP_SLOT uses a zero addend per AAELF64 (the initial word is a resolver stub, not an addend). Standard DT_RELR/SHT_RELR entries expand into canonical RELATIVE records with the original mapped word as signed addend, including zero-filled BSS. DT_REL/SHT_REL and REL PLT entries support only the explicitly listed full-word classes; instruction-field, TLS and other implicit addends fail explicitly. Table sizes, alignment, bitmap ordering/overflow and cumulative relocation count are bounded. Existing experimental relocation planning consumes the same canonical records; no production linker semantics or title compatibility is inferred.

Phase 8 also checks NSO header symbol tables without MOD0, consistency of available dynamic hash counts with header symbol ranges, cumulative ELF symbol bounds, and equality between section-described and mapped dynamic relocation bytes. Real AArch64 ELF fixtures are assembled/linked by Clang/LLD for SysV, GNU and dual hash modes with mixed RELA/RELR, and compared after stripping section headers.

### Phase 8 acceptance inventory (independent of CFG)

`python3 recompiler/inspect_exefs.py --exefs /private/exefs > phase8-inventory.json` inventories only NSO metadata, without decoding or compiling instructions. Reports module names, aggregate segment/symbol/import/relocation counts and unsupported relocation type IDs; no symbol names, guest bytes, hashes or private absolute paths. Exit 0 means all recognized present modules parsed and no unknown relocation classes were observed, not commercial compatibility; exit 1 means unknown relocation types, exit 2 means a parse/read error. A private real-title inventory is still required. The dynamic table parser bounds scanned records rather than rejecting large containing segments with an early DT_NULL.

Phase 8 final hardening: extended ELF numbering, symbol index companion tables, reversible symbol name decoding and cumulative name-byte limits, PT_DYNAMIC file/mapped consistency, and explicit rejection of unsupported packed relocation metadata. Reference: [Arm AAELF64, dynamic relocations](https://github.com/ARM-software/abi-aa/blob/main/aaelf64/aaelf64.rst#dynamic-relocations). This does not implement nonstandard packed formats or static instruction relocation application.

Guarded switch recovery additionally recognizes ADRP+ADD address materialization and compact unsigned byte/halfword offset tables with UXTW #2 target scaling. The unsigned W-index guard, immutable file-backed table, full target validation and predecessor revalidation remain mandatory. Unrecognized forms remain unresolved.

Phase 12 preparation: `build_bundle.py --validate-relocations` explicitly checks the experimental cross-module relocation plan before compiler selection or output creation. The default experimental behavior is unchanged for existing fixtures. A valid plan is recorded in the experimental manifest, not a production ABI acceptance certificate.

Scalar unscaled SCVTF/UCVTF (W/X to S/D) now produce correctly rounded IEEE bit patterns with default FPCR, preserving NZCV, clearing the upper vector half and accumulating FPSR.IXC. Conversion uses integer magnitude and exact round-to-nearest-even, avoiding host FP environment changes or double rounding. Nondefault FPCR remains an explicit unsupported stop. Tests use exact rational comparisons against adjacent representable values.

Scalar unscaled FCVTZS/FCVTZU (S/D to W/X) use integer-only IEEE decomposition, truncation, saturation, NaN/infinity and FPSR IOC/IXC handling. Subnormal inputs and nondefault FPCR still stop explicitly. Tests compare normal inputs and special values against Python integer truncation and clamping.

Phase 12 integrity: relocation preflight hashes are bound to the exact bytes subsequently translated. The runner verifies the generated C, copied ABI header, metadata and native-library digests before loading any module. Output paths are resolved to reject aliases into input directories; manifest size and aggregate mapped bytes are bounded. Hashes identify local artifacts, not authenticity; concurrent hostile file mutation is outside this trusted-local workflow.

Phase 12 hosted ABI verification: generated experimental modules export a full context-layout and used host-callback-prefix descriptor, plus bounded translated-word verification. The runner checks both before dispatch, using relocated guest code for verification. C++ integration tests link generated C against the actual `guest_context_abi.h` and exercise hosted load/store, state, and corrupt-code rejection. This is not the production FM1/GG1/GW1 negotiation and does not expose `recomp_image_abi` or claim engine compatibility.

### Phase 12 — FM1 static module contract

FM1 layout is pinned to the host's 4 KiB pages, 32-byte entries, two-bit tag and ABI6 offsets 872/880. Generated modules now expose the real `recomp_image_fastmem_v1` layout query, but still do not advertise production `recomp_image_abi` or features. Ordinary same-page reads from regular mapped entries can use the biased pointer, atomically reading the entry. Disabled, null, malformed, tagged, out-of-range and cross-page accesses fall through to existing host callbacks. All writes and exclusive accesses remain callbacks deliberately: no bypass of watch/permission/exclusive bookkeeping. Host owns backing/table lifetime; this is not live engine acceptance. Isolated C fixtures cover all byte offsets, scalar sizes and layout negatives under GCC/Clang. Pinned reference: suyu-v0.0.4 commit 5949cab3ba93233ddd1c319bfc6f010f6cfa910a, src/core/arm/recomp/arm_recomp.cpp and src/common/page_table.h.

### Phase 12 — static GG1/GW1 interfaces

Generated experimental modules now expose `recomp_image_guard_gen_v1` (host version 2), `recomp_image_guard_v2`, and `recomp_image_verify_code_v1`. GG1 is opt-in via the generation handshake, starts in verify-always, checks each translated instruction before consuming its budget, and caches only valid nonzero non-sentinel host generations. Hosted misses require the guard-v2 size-zero callback and bit-32 mapping validity; standalone memory is checked without caching. Rebase/renegotiation clears cached generations at a quiescent boundary. GW1 verifies every translated word exactly, not undiscovered code; its unbounded ABI pointer requires a trusted host providing the mapped image. The existing bounded experimental verification API remains available. This is a module-side implementation, not a host generation/watch lifecycle implementation or production ABI advertisement. Stores/exclusives remain callbacks. No live binary debugging.

### Phase 12 — static host generation controller

`host_generation.h` owns a fixed 13-module GG1 registration, validates expected module identities, mapped guard spans, pointer alignment and nonoverlap before publication, starts all words in verify-always, and allows one activation only after a host-supplied full-page stability/watch proof. Known writes/invalidation advance generation; mapping/protection/exposure changes pin affected modules, unknown provenance pins all. Generation numbers never wrap; exhaustion is sticky. Mutations require quiescent guest execution, and the host must supply alias/protection/exposure tracking and keep native libraries alive through Retire. Not yet wired to production memory hooks. Independent C++20 fixtures under GCC/Clang; no game execution.

`guard_mapping_proof.h` provides a bounded, allocation-free snapshot proof of complete page coverage, immutable mappings and absence of physical aliases across all tracked tables. It rejects malformed/overlapping snapshots, writable/exposed/device pages, holes and excessive comparison work. The caller still owns complete mapping provenance, actual watch installation and future mutation notification; a synthetic proof is not live host integration.

### Phase 12 — opt-in production ABI candidate source

`generate(..., production_candidate=True)` emits ABI6 and feature bits FM1|GG1, with mandatory GG1 v2 then FM1 matching, guard-v2 negotiation and valid mapped base before lookup/slice dispatch. It retains instruction checks and does not advertise FPX1, DM1 or GW1 skip-check mode. Invalid/repeated negotiation clears readiness as appropriate. Candidate internal lookup is private to avoid ELF symbol interposition. The default experimental exporter remains unchanged and never publishes production manifests. This is a static candidate interface only, not engine acceptance or full title support.

`production_manifest.py` renders the current closed production schema (engineVersion/update/modules), compares authoritative expected and built inventories, validates exact SO/DLL filenames and refuses symlinks/unexpected native modules. It writes only `module.candidate.json`, exclusively, never an engine-recognized manifest. Unit fixtures extract the actual parser from patch 0024 and test round trips for both extensions. No claim that placeholder test files are native libraries. The ABI candidate also rechecks readiness in retained native entry pointers after quiescent revocation.

### Phase 12 — integrated candidate builder

The existing offline builder now accepts explicit candidate mode:
```sh
python3 recompiler/build_bundle.py --exefs /private/exefs --out /private/candidate \
  --candidate --engine-version ENGINE_ID --update 4.0.1 \
  --expected-module rtld --expected-module main --expected-module sdk
```
Supply the actual ordered inventory from trusted content metadata, including every
present subsdk; the above names are illustrative, not a title inventory. This mode
requires relocation preflight, binds validated inputs to compilation, generates
ABI6 FM1/GG1 candidates, and checks exact native filenames against expected content.
It writes bundle.candidate.json and module.candidate.json, never module.json,
module.pending.json, or bundle.experimental.json. The experimental runner does
not accept candidates. Both readiness flags remain false. Static export inspection
and fail-before-compiler tests are included; no title execution or launcher switch.

Phases 09–11: NEON integer SMAX/SMIN/UMAX/UMIN and ABS/NEG/CNT/NOT/CLZ/CLS now decode and lower to native C. Valid Q/lane combinations only, modulo arithmetic, destination aliasing, high-half clearing and unchanged flags. Tests compare edge/random lanes against Python integer semantics under GCC/Clang; no saturating variants or full title coverage claimed.

Phases 09–11: vector SQADD/UQADD/SQSUB/UQSUB and SSHL/USHL now decode and lower for all legal 8/16/32/64-bit arrangements, including sticky FPSR.QC and signed low-byte shift counts. Differential fixtures cover saturation, overshifts, aliasing, inactive high-half zeroing and unchanged NZCV. No rounded/saturating shift or scalar saturating forms claimed.

Phases 09–11: widening SADDL/UADDL/SSUBL/USUBL/SMULL/UMULL and narrowing XTN/SQXTN/UQXTN/SQXTUN, including upper-half *2 forms. Sticky QC, preserved low half for narrow *2, alias-safe results, bounded shifts and unsigned arithmetic. No scalar narrowing or other widening families claimed.

Phases 09–11: immediate vector SHL/SSHR/USHR/SRSHR/URSHR/SSRA/USRA/SRSRA/URSRA/SLI/SRI. All valid immediate counts decoded; full-width shifts and rounded 64-bit lanes avoid undefined shifts and rounding overflow. Alias-safe, preserved flags. Representative encodings checked with Clang AArch64 assembler; differential native edge tests added.

Phases 09–11: integer MLA/MLS, SMLAL/UMLAL/SMLSL/UMLSL and upper variants, ADDP/SMAXP/SMINP/UMAXP/UMINP, ADDV/SMAXV/SMINV/UMAXV/UMINV/SADDLV/UADDLV. Representative encodings verified with Clang AArch64 assembler. Differential fixtures cover legal arrangements, source/destination aliasing, wrapping arithmetic, widening and scalar upper-bit clearing. No floating-point reduction or indexed MAC variants claimed.

Phases 09–11: LDXP/LDAXP/STXP/STLXP 32/64-bit register pairs use one ABI6 exclusive monitor callback, never two scalar accesses. Pair layout offsets 56/64, size 72; experimental modules require explicit layout attestation (kart_aot_experimental_pair_v1), production candidates rely on the full pinned ABI6 host contract. Alignment, fault-before-register-commit, constrained overlap and status checks included. Independent C/C++ ABI fixtures; the experimental runner's pair monitor is not yet wired, so it fails closed. Representative encodings verified using Clang AArch64 assembler. No live game debugging.

Experimental pair support now connects to the single-thread-at-a-time cooperative runner. Whole-pair bounds/permissions checked before memory mutation, distinct scalar/pair reservations, conservative reservation clearing on stores and context switches. The Python loader checks the runner's explicit extension capability before enabling the module's pair callbacks. This is not a concurrent production monitor; no live engine changes.

Phases 09–11: FEAT_LSE single-register LDADD/LDCLR/LDEOR/LDSET/LDSMAX/LDSMIN/LDUMAX/LDUMIN/SWP/CAS and acquire/release variants (8/16/32/64 bits). Uses an explicitly negotiated experimental callback, not an ABI6 tail or non-atomic scalar fallback. Cooperative runner checks permissions and commits indivisibly within its single executing guest thread. Production-candidate generation rejects LSE until a production atomic contract exists. CASP, other atomic extensions, and actual concurrent monitor parity remain unsupported. Tests compare decoding and callback arguments, alias/zero-register behavior, and runner memory results. Representative encodings assembled with Clang. No live title execution.

Phases 09–11: scalar FCVTNS/NU, FCVTAS/AU, FCVTPS/PU, FCVTMS/MU (S/D to W/X), sharing exact integer-magnitude rounding and saturating IOC/IXC semantics with FCVTZS/ZU. Handles ties, signed/unsigned limits, NaN/infinity, zero register and sticky flags. Default FPCR and non-subnormal inputs only; other states fail closed as before. Representative encodings independently assembled with Clang AArch64. Fraction-reference fixtures cover all widths, modes and randomized operands; CI pending.

Phases 09–11: scalar FRINTN/A/P/M/Z/I/X for binary32/64. Bit-level integral rounding, signed zero, NaN quieting, FRINTX-only inexact flag, and all four FPCR.RMode values. Other FPCR features and subnormal operands fail closed. Representative raw encodings assembled with Clang AArch64; rational-reference fixtures cover aliasing, edge and random inputs. CI pending.

Performance consolidation: fixed GCC FRINT emission (-Wmisleading-indentation). Adaptive dispatch chooses sorted PC runs or a sparse table. When every image-relative offset fits in 32 bits, sparse rows use 16 bytes per entry instead of 24; split tables use 12 bytes per entry plus 12 per run instead of 16 per run. Wider images retain the 64-bit table layouts. Guest addresses, rebasing and guard bounds remain 64-bit in either case. Integer NEON add/sub/mul, basic MAC, min/max, comparisons and 8/16-bit saturating arithmetic use portable SSE2, with KART_AOT_SCALAR_VECTOR for A/B reference. Exact lane and sticky QC semantics retained; no runtime ISA dispatch, JIT or game timing changes. CI and actual N100 measurements pending.

Use `python3 recompiler/benchmark_native.py --cc gcc` for a real native A/B comparison (baseline, compact dispatch, compact plus SSE2), with repeated timing samples and identical checksums. It measures synthetic lookup and guest-instruction throughput, not game FPS. `build_bundle.py --profile n100` enables `-mtune=alderlake` without changing the portable x86-64 instruction baseline. Default remains portable. The suite adds explicit scalar/SSE2 equivalence, sparse and high-VA dispatch, rebase alignment and production candidate handshake tests.

FP performance: packed SSE/SSE2 vector add/sub/mul/div/sqrt executes all active lanes with one MXCSR save/restore, with exact scalar fallback for exceptional operands/results. `KART_AOT_SCALAR_FP` selects the comparison path. Scalar FMADD/FMSUB/FNMADD/FNMSUB use an isolated AVX/FMA3 target function guarded by OS-enabled feature detection, supporting finite normal/zero operands and all four FPCR rounding modes. NaNs/infinities, subnormal/underflow, other FPCR bits and hosts lacking FMA fail closed. No double rounding, JIT, or global ISA upgrade. CI pending.

`python3 recompiler/benchmark_fp.py --cc gcc` measures emitted packed vs scalar FP with identical state and host MXCSR checks on FP32x2, FP32x4, FP64x2. Seven runs per variant, alternated order, median excluding warmup. CI executes it after the correctness suite. No real N100 or game frame-rate inference.

Bounded native direct chaining: `generate(..., local_chains=True)` groups adjacent proven CFG blocks into regions of at most 64 instructions (larger original blocks unchanged), using native gotos instead of repeated PC lookup for direct intra-region edges. Every instruction retains its original guard, budget, fault and SVC checks; unresolved transfers/calls/returns/traps exit to dispatcher. Every PC still has an entry wrapper. Phase 10 candidate-only exact direct edges omit redundant lookup-alignment/range branches when the full successor set is local; ABI6 base negotiation and all destination checks remain mandatory. Experimental output and incomplete/indirect transfers retain their existing dispatch. Synthetic equivalence regression added; performance and CI acceptance pending. Enabled for `build_bundle.py --profile n100`, portable profile unchanged. The native A/B benchmark adds a fourth comparison variant. CI pending.

`python3 recompiler/benchmark_guarded.py --cc gcc` benchmarks the same generated branch and integer-vector workloads with actual production-candidate ABI6 negotiation and GG1 per-instruction checks. Verifies exactly one cold read per translated instruction in the stable generation, identical guest results, and no bypass of the guard. This does not test a real engine mapping/watch lifecycle.

Performance policy: FP64 packed is enabled based on the measured gain. FP32 packed is an explicitly tested opt-in (`-DKART_AOT_PACKED_FP32`) while its revised classification is remeasured; scalar FP32 is the conservative default. The benchmark reports scalar, forced packed and default configurations separately. No slower path should be enabled solely because it is vectorized.

Guard hot/cold split: generation, PC and cached-word tests remain inline; cache misses call one cold verification function per native translation unit. `KART_AOT_INLINE_GUARD` restores the prior exact implementation for A/B. No validation is skipped. The guarded benchmark compares both guard implementations with and without local chains, and the full code-guard regression fixture runs under both configurations. CI pending.

FM1 paired normal-memory reads: LDP W/X and 128-bit VLDR may use one same-page FM1 lookup for both halves. Cross-page, special mappings and callback accesses preserve the original separate-read order and fault behavior; no stores/exclusives bypass the host. `KART_AOT_SCALAR_PAIR` selects the reference path. Expanded FM1 exhaustive byte-alignment tests for both configurations. CI pending.

After successful revised FP32 A/B on Intel Xeon and two AMD CI hosts, N100 builds now opt into packed FP32 (`-DKART_AOT_PACKED_FP32`). Portable default stays conservative. Added `benchmark_fm_pair.py` with generated LDP/VLDR code, actual synthetic normal-memory FM1 mapping, abort-on-fallback callback, state/budget checks, alternated sample ordering and scalar reference. CI pending; no target N100 FPS claim.

Memory coverage: integer LDNP/STNP and LDPSW, SIMD/FP LDP/STP and LDNP/STNP S/D/Q, signed offsets, pre/post indexing, SP, scalar upper clearing, complete load destination commit and preserved sequential store callbacks. Non-temporal forms are treated as memory hints, not exclusive or atomic transfers. Representative encodings independently assembled with Clang AArch64; generated native tests exercise all supported modes and second/late-load faults.

Vector permutation fast paths: SSE2 ZIP/UZP/TRN and contiguous-copy EXT, preserving Q=0 clearing and source/destination aliasing. `KART_AOT_SCALAR_PERMUTE` keeps the previous reference; existing all-arrangement independent Python fixtures run both variants on GCC/Clang. `benchmark_permute.py` measures generated native code with identical state and alternating order. CI pending.

Added TBL/TBX with 1–4 consecutive source vectors, wrap V31→V0, unsigned index bounds, Q=0 clearing and alias-safe destination preservation. Representative raw encodings checked by Clang AArch64 assembler. Immediate vector shifts use SSE2 for 16/32-bit lanes and unsigned 64-bit forms, including rounded/accumulating/inserting forms; byte and signed 64-bit shifts keep the reference. `KART_AOT_SCALAR_SHIFT` provides the scalar comparison. CI pending.

`benchmark_shift.py` compares native generated immediate vector shifts against `KART_AOT_SCALAR_SHIFT` with exact output checks and alternating variant order. The independent shift suite compiles and executes both variants with GCC and Clang. This supplements, rather than replaces, title/device benchmarks.


## Phase 09: private function/PLT roots and strict audit

`audit_exefs.py --root-index /private/archive/inputs --root-policy fde` imports
only FDE-end-marked function hints by default, validates all input rows against
exact original NSO SHA-256 and executable ranges, and validates optional PLT
rows against actual instructions and unique JUMP_SLOT relocation metadata.
`--root-policy all` includes inferred-only entries for a separate exploratory
run. No private inputs are needed for the unit tests. The root metadata is not
proof of actual function boundaries or exhaustive reachability.

Add `--embedded-landing-pads` to that audit to read supported embedded
`.eh_frame` and LSDA records, require an exact FDE range match against the
external index, and seed exception destinations as a separate class of
candidate roots. A malformed record or range mismatch fails that module's
opt-in audit. The default is unchanged. This only audits reachability;
it does not add an exception unwinder or enable these roots in native bundles.

Use `--embedded-roots` instead of the external index to audit supported NSOs
directly. This reads the embedded FDE starts and landing pads and scans
file-backed executable bytes for complete standard PLT stubs backed by a valid
JUMP_SLOT relocation. It does not turn mutable GOT loads into resolved branches
or import inferred-only function hints. Unsupported unwind metadata is a module
analysis error in this opt-in mode. Leave the option off for the existing
default or use the external index for an independent cross-check.

`build_bundle.py --embedded-roots` can seed the same validated entries before
C emission, including with `--profile n100` or `--candidate`. The source
bytes are hashed in preflight and checked again before emission. Do not combine
it with `--root-index`; explicit `--root` and validated relocation-root
options still compose. Unsupported instructions and invalid metadata remain
build errors. Candidate output is still a preview, not a launchable bundle,
and including an exception destination is not runtime exception handling.




`build_bundle.py --root-index /private/archive/inputs` uses the same default
FDE-marked function and validated PLT hints in the native build. It checks the
index for each supplied NSO before starting the compiler, rechecks the pinned
NSO hashes as it emits code, and unions the imported roots with manual
`--root` entries. Use a private output directory outside both inputs. Counts
and hint provenance are recorded in each module's private report. An indexed
entry becomes a candidate for native translation, not a known target of any
indirect branch. Dynamic transfers still use their runtime register value and
reject destinations without a compiled native entry. This option does not
enable candidate bundles in the production engine or establish coverage.

`build_bundle.py --relocation-roots plt|all` also imports executable
candidate entries from a single validated initial relocation plan. `plt`
uses JUMP_SLOT entries; `all` adds the other supported full-word pointer
classes. This implies `--validate-relocations` and combines with manual and
indexed roots. The bundle records the policy, candidate counts and provenance.
These are not proven dynamic edges: runtime transfers still use the actual
guest value and only enter a native block if one was compiled for it. The
wider policy can expose additional compilation blockers rather than hide them.

`build_bundle.py` and `emit_c.py` also accept `--max-instructions`, with
the same default of 2,000,000 reachable instructions **per module** as the
audit. Increase it explicitly for larger modules, for example
`--max-instructions 3000000`. Exceeding the limit fails the build rather
than publishing incomplete native output. A larger budget does not bypass
unsupported instructions or other compilation checks. Unsupported-instruction
errors include the full count and at most eight locations; use the private
audit for the complete inventory.

The scalar Advanced SIMD `SCVTF` and `UCVTF` S/D forms lower natively using
the same integer-only, nearest-even conversion as the GPR-source forms.
They read the low lane, clear the upper destination bits, and accumulate
FPSR.IXC on inexact rounding. Only default FPCR is supported; other modes stop
at the original instruction without changing the destination or FPSR.

Scalar [FCVT](https://support.arm.com/documentation/111108/2026-09/SIMD-FP-Instructions/FCVT--Floating-point-convert-precision--scalar--?lang=en)
between S and D lowers using integer bit operations under default FPCR:
nearest-even, gradual underflow with tininess before rounding, signed zero,
and NaN sign/payload propagation with signaling NaNs quieted. Non-default FPCR
still stops before writing the destination or FPSR. FP16 is not enabled.

Scalar FMIN/FMAX and FMINNM/FMAXNM S/D use integer ordering of IEEE bits
instead of host MIN/MAX instructions. With default FPCR this preserves exact
subnormals and signed zero; signaling NaNs are quieted and set FPSR.IOC, and
only the number variants prefer a numeric operand over one quiet NaN. Other
FPCR modes still stop without changing the destination or FPSR.

Scalar FNMUL S/D negates the rounded product, not an operand, using the
existing default-FPCR multiply path. FCCMP and FCCMPE S/D use the incoming
NZCV to decide whether to compare or install their literal NZCV; the skipped
comparison does not touch FPSR or evaluate its inputs. Evaluated operations
retain the existing fail-closed limits for non-default FPCR and subnormals.

The Advanced SIMD AES round and column instructions (AESE, AESD, AESMC,
AESIMC) use [Intel AES-NI](https://cdrdv2-public.intel.com/843827/253665-sdm-vol-1-dec-24.pdf#page=140)
when available. The default compiler ISA remains x86-64; other hosts use
fixed-loop byte arithmetic without data-indexed lookup tables. The flag
`KART_AOT_DISABLE_AESNI` allows the portable path to be tested on AES-NI hosts.

Scalar [FCVTZS](https://support.arm.com/documentation/dui0801/j/A64-Floating-point-Instructions/FCVTZS--scalar--fixed-point-?lang=en)
and FCVTZU fixed-point S/D to W/X convert using the encoded fractional-bit
scale and round toward zero, with integer-only scaling and ARM saturation
and exception flags. Non-default FPCR and FP16 stay outside this path.

[FADDP](https://documentation-service.arm.com/static/6245c734b059dc5ff9a8bdab#page=1288)
lowers adjacent FP32/FP64 pairs, with sticky exception flags committed only
after every pair succeeds. The scalar form writes just the low result.
Vector FABS/FNEG use sign masks under default FPCR, preserving all other
operand bits and leaving FPSR unchanged.

`--strict-cfg` returns a nonzero exit when any unresolved static branch/call or
unsupported instruction remains. Dynamic returns are not counted as missing
static destinations. With `--relocations`, proven PLT veneers are correlated with
the experimental initial module mappings and decoded destinations. These are
initial pointers only; mutable GOT dispatch remains unresolved and must retain
native-only runtime target validation. The report is private.

When relocation validation succeeds, the private audit correlates unknown
decoded words with initial relocation pointers. It distinguishes a relative
reference to a recognized MOD0 header, a relative reference to a UDF-shaped
word, and independently observed control-flow or function-entry evidence.
None of these categories excludes a runtime entry, removes a root, or lowers
a previously unsupported instruction. Publish only aggregate counts.

Guarded table discovery additionally accepts unsigned HS/HI bounds for 32/64-bit
indices (never uses an unproven high half), signed/unsigned extensions when the
index is bounded, and a hoisted shared base with optional W-index copy. The
latter uses a bounded must-proof across known predecessor edges and rejects
unknown writes, calls, conflicting definitions and alternate entry. Final CFG
predecessor validation still applies. No claim of exhaustive title coverage.
See the canonical roadmap for remaining gates and private audit command.


### Phase 09: real private coverage and relocation-root candidates

The independent CI source-only artifact contains a commit identifier and
SHA-256 manifest, making offline private audits reproducible even when the
analysis host cannot clone GitHub. Coverage-only mode omits unnecessary basic
block materialization, preserving analysis and unsupported-op rejection.

The CFG classifies selected validated non-control encodings as recognized but
unlowered, traversing their ordinary successor while retaining UNSUPPORTED as
the opcode. Unknown encoding still stops discovery. The native emitter rejects
both categories. The report distinguishes these counts; no runtime interpreter
or newly implemented instruction semantics is implied. A narrowly proven inline
BL+8 link-literal pattern suppresses its artificial return edge, not the actual
link write. The short forward-only proof accepts conditional paths only if
every arm overwrites the link register before it can escape. A possible
indirect tail transfer, backward branch, relocation or LR escape preserves
the edge; any independently discovered entry into the literal is still decoded.

```sh
python3 recompiler/audit_exefs.py --exefs /private/archive/original_exefs \
  --root-index /private/archive/inputs --strict-cfg --relocations \
  --relocation-roots plt --max-instructions 3000000 > /private/phase9-audit.json
```

`--relocation-roots plt` adds candidate executable initial JUMP_SLOT destinations;
`all` additionally includes ABS64/GLOB_DAT/RELATIVE initial pointer writes.
The option requires relocation preflight; all module hashes and inventory must
match on subsequent analysis. This seeds conservative candidates, not resolved
dynamic edges. Use a separate offline analysis host where possible, keep the
private report local, and see the canonical roadmap for measured slot counts
and blockers. No title boot or phase closure implied.


### Phase 09: shared-base guarded switches and dynamic-origin diagnostics

Use `--relocation-roots all --skip-metadata-entry` with the strict private
audit to include initial executable pointer candidates while omitting the
implicit non-rtld NSO entry only if its bytes match a MOD0 header. An
independently discovered target or relocation may reintroduce that address.
The option changes offline audit seeds, not the engine loader.

The CFG also recovers shared-base signed-word switch tables. For a 32-bit
compare followed by a 64-bit index load, all known incoming paths must
prove the upper half zero via a 32-bit defining write. Without this proof,
or with a mutable/relocated table, invalid destination, excessive budget
or alternate entry, the site stays unresolved. The final graph is checked
again after discovery. Withdrawn destinations remain possible entries, but
other proofs can no longer inherit their incoming register facts. Additional
fallthrough encodings are classified
without claiming native semantics, and still block the emitter.

Bounded indirect-target proof accepts either register from a 64-bit
offset-mode `LDP` when the full pair is aligned and backed by one
immutable data segment, and the selected word has an exact relocation.
Writeback, writable data and unproven incoming paths remain unresolved.
A sole fallthrough from a small contiguous index mask or adjacent unsigned
CMP/B.HI or CMP/B.HS guard can bound an eight-byte indexed pointer load.
A 32-bit compare cannot justify a 64-bit index. All candidate table words
must be backed, immutable and exactly relocated; partial tables never
resolve the branch.

The audit reports `indirect_origin_counts`, `proven_nonreturn_calls`, and
`branch_to_entry_candidates`. Origin labels are diagnostics, not resolved
edges: a relocation-backed slot can change at runtime. For two successive
loads, the supplemental `double_read_unproven_base_origins` histogram
partitions the first-load addresses that lack a static base proof. The
bounded trace distinguishes observations such as a call boundary, a join,
an earlier load, or an SP-derived address without assigning pointer values,
inferring object types, or changing reachability. For relocation-backed
bases, `double_read_relocated_base_storage` distinguishes writable mappings
from immutable local pointers. An immutable first pointer alone does not
prove later dereferences. The private
`initial_plt_target_lowering_counts` splits executable initial PLT targets
into supported, known unlowered, unknown and not decoded. A supported slot
does not establish native module readiness or resolve the mutable branch.

Nonreturn proof accepts bounded closed regions of direct branches and a narrow
scalar allowlist, with no relocations, memory, traps, or returns. A wrapper may
make one forward direct call per path if its callee is also closed within
the same instruction budget. A direct B to another known entry is only a
tail-call candidate. The FDE gap inventory keeps its flow counts and breaks
out gaps
after proven nonreturning calls, inline link literals, self-branches and
branch-to-entry candidates. This does not classify the gap as data or
remove a root. No private Ghidra label alone is authoritative.

The independent emitter now lowers NEON `BSL`, `BIT` and `BIF` directly
for 64-bit and 128-bit vectors, including source/destination aliases.
The 64-bit forms clear the upper half of the vector register. These
forms are no longer counted as known-but-unlowered by the strict audit
([encoding fixtures](https://github.com/llvm/llvm-project/blob/main/llvm/test/MC/AArch64/neon-bitwise-instructions.s)).

NEON `REV16`, `REV32` and `REV64` also have native lowering for their
valid element arrangements. They reverse lane order within each group
without byte-swapping the lanes themselves
([Arm Neon intrinsics reference](https://arm-software.github.io/acle/neon_intrinsics/advsimd.html#reverse-elements)).

Native integer vector comparisons against zero now include `CMEQ`,
`CMGT`, `CMGE`, `CMLT` and `CMLE`. They reuse the existing SSE2 and
portable comparison paths; floating-point comparisons are unchanged.

The scalar form of NEON `DUP` now copies a vector element and clears the
rest of the destination. Vector-element `INS` writes only the selected
lane, preserving other lanes even when source and destination alias
([Arm Neon intrinsics reference](https://arm-software.github.io/acle/neon_intrinsics/advsimd.html)).

The latest measured private audit at 4a15fdd discovered 906 switch sites,
4,675,829 decoded slots and 34 unknown encoding occurrences; 66,390
register-transfer sites remain unresolved. See the canonical roadmap for
the full measured counts, semantic-lowering blockers, and CI references.
Phase 09 remains open.

### Private dossier cross-check (phase 09)

```sh
python3 recompiler/audit_dossier.py /private/main-dossier.zip /private/exefs-dossier.zip
python3 -m unittest discover -s recompiler -p 'test_audit_dossier.py' -v
```

Optional offline evidence comparison for the MAIN Ghidra/C99 export and linked
ExeFS analysis archive. It reads only bounded named ZIP members without
extracting or executing archive content, checks matching MAIN bytes, Build ID
and text digest, and compares all three FDE inventories. It decodes direct
branch/call immediates and standard four-instruction PLT veneers from the
hash-matched text, then cross-checks the archived GOT relocation, import
and provider function symbol. Provider text digests are checked against the
NSO headers. The provider FDE-start versus other function-symbol split is
diagnostic, not native entry coverage. Only aggregate counts are printed.
Archive metadata and symbol/relocation tables are evidence, not an independent
reconstruction of the linker. Keep the original archives and any derived
game material private.

Both supplied MAIN archive variants produced identical results locally:
56,238 matching FDE ranges, 150,727 direct FDE calls, 26,360 direct PLT calls,
14,796 external branch records, and 775 standard PLT entries with an initial
unique provider in the archive policy (771 FDE starts, four other function
symbols). 33,049 reported indirect calls remain unverified by this tool.
Counts are records rather than disjoint reachable instructions. Five focused
synthetic tests passed locally. The comparison never adds or removes CFG
roots, proves dynamic GOT stability, executes game code, or changes strict
readiness gates. No full build or performance result is implied.

The optional `--cfg-report /private/strict-audit.json` argument compares
the unique initial PLT targets against a strict `audit_exefs.py` report
with successful relocation preflight. All four original NSO identities must
match. It separately counts supported decoded targets, unlowered or unknown
encodings, not-decoded targets, absent PLT sites and different initial
targets. An absent site or different initial target exits 1; malformed or
wrong-version evidence exits 2. The optional JSON input is limited to 256 MiB
on disk, not a bound on Python memory. The comparison is not a proof of
emitted native entries or mutable GOT behavior. Synthetic comparison tests
passed locally; a fresh real strict report has not yet been joined.

### Phase 10 — decoded scalar register operands

The emitter now specializes decoded register indices and W/X/SP/XZR access directly in generated C, with unsigned 64-bit W-read promotion, zero-extension of W writes, and explicit evaluation of discarded results to preserve flag updates. No guest context layout or guard change. Regression fixtures exercise O0/O2 on GCC/Clang and split native output reproducibility across directory and worker counts. Optimized compilers may already fold equivalent helpers; no throughput or binary-size gain is claimed before measurement. Exact-revision CI pending.
