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

## FP conversion and rounding — first increment

Removed the scalar unscaled-subnormal rejection in FPToFixed and FRINT. All four FPCR.RMode values are accepted for instruction-encoded FCVT rounding; FRINTI/X continue to use the current mode. Both operate on integer bit representations without changing the host FP environment. FZ, DN and exception trap enables still reject explicitly. Expanded exact rational and native generated-code regression cases for FP32/FP64 subnormals, rounding modes, signed/unsigned limits, sticky flags and register preservation; CI acceptance pending. References: Arm A64 FCVTZS, FRINTX and FPCR architectural descriptions. This is not complete FP semantic certification.

## Integer to FP — second increment

Scalar GPR and SIMD integer-to-FP conversions and vector SCVTF now implement all four FPCR.RMode values using the existing integer magnitude and significand path. Directed rounding increments only for nonzero discarded bits and the appropriate sign; IXC remains sticky. No host FP state change or ISA increase. Exact rational neighbor reference covers generated scalar/vector code, sign, aliasing and upper-half clearing. FZ, DN and trap enables remain explicitly rejected. Exact CI acceptance pending.

## FP comparisons and sign — third increment

FCMP/FCMPE and FCCMP/FCCMPE now compare unflushed FP32/64 subnormals exactly and support FZ (signed zero, sticky IDC) as well as rounding/default-NaN/AHP controls that do not change comparisons. Existing NEON FP32 comparisons use SSE2 integer masks for FZ and record IDC only in active lanes. Vector FABS/FNEG accept defined Cortex-A57 FPCR controls without arithmetic or quieting signaling NaNs, consistent with scalar bitwise lowering. Unimplemented trap handling for arithmetic comparisons remains explicitly rejected. Expanded native tests include conditional paths, NaN/denormal interaction, inactive lanes and status preservation. Architectural reference: Arm A64 FPCompare, FPCompareEQ/GE, FPUnpack, FPAbs and FPNeg. CI pending.
