# Phase 7 — compiled-binary and generated NSO evidence

Base: 99ff5d159da13d7cfbbbb674783fb90541bedc30; engine build from b95d93f (CI 47672094038).

Artifact 15998770764, stamp 7e898a9fe4-abi6, both SHA256SUMS verified:
- mk8d-engine: 175839ef4e306c8f749329f929b59eba1295708ca9e550500c28ef24d9416ead
- kartrecomp-export: 1e2f124e94b5c6c96b8b3bdb820a2bb2f29701fe08f4cbadcb064b377d5ab948

Linux ELF64 x86-64 baseline. The engine symbol table contains the strict AotDispatch registry and ValidateRecompMappings; no Dynarmic:: or ArmDynarmic symbols were observed. RunFallback disassembly is endbr64; mov $0x20000000,%eax; ret. This is binary evidence for the stub, not proof of every possible execution path.

Local command:
```sh
python3 tests/test_exported_nso_pipeline.py --engine /path/to/mk8d-engine --exporter /path/to/kartrecomp-export --version 7e898a9fe4-abi6
```

Observed exit 0:
```
PASS actual exporter, 2 NSOs -> C -> 2 native libraries -> actual engine ABI6 preflight
[recomp] unsupported code change or unavailable code at 0x13000 (expected 14000002, read 14000000)
PASS generated native instructions: chain budget, cross-module PC, X0=42, RET, invalid instruction halt, code mutation abort
```

The negative code-change diagnostic is expected. The two generated modules intentionally contain one unreachable MOD0 metadata word each, emitted as an unsupported instruction side entry. The test verifies that entering this word halts rather than stepping over it. Native execution is in a separate flat-memory host harness, not the original engine's guest process. An offscreen startup attempt using actual exporter-produced libraries and synthetic ExeFS passed Register (ABI6, GG1, FM1, FPX1 negotiated) but stopped with exit 2 at missing keys/firmware checks. An empty test key file did not supply keys or firmware and the attempt was stopped there. No full game boot, proprietary content, Windows engine build, GPU validation or N100 performance measurement is claimed.

Phase 7 remains gated on actual engine execution with the legally obtained game modules and applicable firmware, and Windows build verification. The newly added generated-NSO regression is a prerequisite, not a replacement for those checks.
