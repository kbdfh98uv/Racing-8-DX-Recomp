# Phase 11 — AArch64 architectural semantics

Status: active; no closure or production-ready claim.

## Exit checklist

- [ ] Inventory exact private title instruction forms and required architectural state, distinguishing decoded coverage from runtime semantic support.
- [ ] Validate scalar integer and control/flag behavior against independent references, including edge cases and aliases.
- [ ] Validate NEON lane semantics and FPSR sticky flags, reserved encodings and destination aliasing.
- [ ] Complete required FP32/FP64 rounding, NaN, subnormal, FPCR/FPSR and exception behavior; document any architecturally valid state that still fails closed.
- [ ] Validate exclusive/atomic ordering, faults and monitor invalidation with the actual production backend; no non-atomic fallback.
- [ ] Rebuild and verify all four private modules with exact source, zero unsupported reachable instruction forms and independent differential evidence, then run exact applicable CI. Do not infer reachability from a static scan or certify game boot here.

## Initial audit

Phase 10 established native entry coverage and scoped SE1 host acceptance. The current translator still has explicit restricted floating-point modes, experimental LSE contract and host-dependent FMA capability. Review current code rather than historical claims in REFERENCE.md. No JIT, interpreter, unsupported-op success or change to guest simulation timing. Keep raw private title inputs and reports local.
