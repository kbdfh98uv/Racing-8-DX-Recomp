# Phase 10 — native lowering and production ABI acceptance

Active implementation; not a closure certificate. Phase 09 remains closed
only for its explicitly scoped CFG/native-address coverage. Phase 07 engine
acceptance remains deferred, not waived.

## Work and evidence

- Candidate-only exact local direct edges remove redundant dispatch checks
  at a negotiated base; retain all target instruction guards and budgets.
  Commit 178a7e8; exact independent recompiler workflow 48440221500 passed.
- Decoded scalar register access is emitted directly; W promotion,
  zero-extension, SP/XZR distinction and discarded-result side effects are
  preserved by design. O0/O2 regression and deterministic split DSO tests
  added in 970d1e3. Exact revision CI acceptance must be checked.
- The C++ router integration fixture loads two actual generated candidate
  DSOs with the shared ABI6 context, checks both module handshakes and
  dispatches BLR/RET cross-module transfers, stale-code rejection,
  generation invalidation and fail-closed address misses. This does not
  wire the production engine's loader or mapping lifecycle. CI pending.

## Exit checklist

- [ ] Confirm independent suite for the final exact revision, including
  deterministic native binaries under the pinned compiler/flags.
- [ ] Establish a real production contract for the six hosted system
  instruction forms (DSB SY/ISH, ISB, DC CIVAC/CVAU, IC IVAU), including
  address validation, cache/mapping invalidation and synchronization.
- [ ] Establish real guest undefined-instruction exception delivery;
  the 78 explicit terminal entries in the experimental certificate cannot
  simply be silently skipped or marked as real delivered exceptions.
- [ ] Rebuild the exact private four-module candidate with required ABI
  contracts, and verify native entry coverage and cross-module integration.
- [ ] Validate production host negotiation and memory/guard lifecycle
  against the pinned engine and reject any incomplete contract.
- [ ] Record measured native A/B results and exact limitations. No game FPS
  claims from synthetic workloads, no production manifest before acceptance.

The phase 11 complete architectural semantics gate stays separate; any
required phase 10 dependency must be explicit and fail closed. No interpreter,
JIT, dummy success callbacks or fallback is permitted.
