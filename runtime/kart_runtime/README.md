# kart_runtime: the native engine's own runtime

Engine-independent building blocks for the native engine (kart-recomp `docs/NATIVE_ENGINE.md`). Rules:

- Nothing here includes or names anything from suyu (no `core/`, `common/`, kernel or HLE types). C++20 standard library only
  (SDL where a component needs a device). It must build and pass its tests on its own: `tests/build_and_run.sh`.
- The emulator side reaches these through thin adapters in its own files; when the emulator is gone, the adapters go and this stays.

| component | what it is |
|---|---|
| `core_scheduler.h` | Host threads sharing virtual CPU cores the way the console's threads do: one running thread per core, strict priority, FIFO among equals, a preemption request for the running thread. Replaces fibers and emulated-core threads. |
| `direct_memory.h` | The game's address space as one host range read and written in place by the recompiled code, and the fault handler that gives bad pointers the old behaviour: unmapped memory reads as zeros, writes to it are dropped, pages without permission are opened. Linux x86-64. |

| `handle_table.h` | Bounded generation-checked handle table with preallocated slots and explicit exhaustion. Rejects stale handles until generation wrap and malformed reserved bits. Standalone; not wired into NativeKernel. |
| `aot_dispatch.h` | First-party fixed-capacity AOT dispatch table: validates the expected NSO identity set and nonoverlapping executable ranges, then resolves native blocks without allocating or taking locks. |

### AOT dispatch integration boundary

`AotDispatch` is an independent, header-only component, not the missing full
`KartStaticRecomp` adapter. An adapter must obtain the expected module set from
trusted content metadata; load and retain native libraries; validate ABI,
features and code integrity; assign bases and supply verified absolute code
ranges; then configure the table before publishing it to guest threads.
All non-Found lookup results must stop execution or become explicit guest faults.
The component never invokes an interpreter or JIT. It does not yet implement
platform library loading, manifest parsing, actual host ABI negotiation, guest
relocations or fault delivery. The existing engine missing-file guard is unchanged.

The fixed capacity matches the documented 13 NSO slots. A sorted immutable
range table selects at most one module callback for a lookup; no heap or locks
are used by the table itself. This is a design property, not measured game FPS on low-end PCs.
The synthetic test uses four concurrent readers and native C++ function pointers;
it is not a game-module or engine integration test.

### Handle table integration boundary (phase 13)

Contributor-supplied component and tests, reviewed before integration. The 14-bit generation skips zero but repeats after 16,383 cycles on one slot; it is not permanent stale-handle prevention. Bit 29 and bit 31 are reserved and rejected. Plain-handle mode is not supported yet. Before replacing NativeKernel's vector, preserve the SDK lock-word convention (bit 30 clear in GameKernel), define guest exhaustion errors and audit all Add/OpenSession/IPC callers and rollback behavior. Do not silently issue zero or change handle semantics. Local component tests passed GCC, Clang ASan/UBSan and GCC TSan; full integration remains pending.

### Contributor follow-up: NativeFs resource cap

Imported the independently applicable filesystem portion of the supplied handle-table integration diff. A configurable shared file/directory cap defaults to 512; exhaustion is checked before opening or listing, with the contributor's provisional result code. Also reject exhaustion of the 48-bit handle counter before it can overwrite the tag. The bound does not cap directory-entry memory or certify the guest result code. Kernel/TLS/IPC portions of the contribution require separate review; no wholesale replacement.
