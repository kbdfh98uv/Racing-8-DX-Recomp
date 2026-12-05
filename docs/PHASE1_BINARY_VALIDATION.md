# Phase 1 binary validation / phase 2 baseline

2026-12-05. Recovered Linux engine from active commit 54b9ef362855554898b732040a9f48685e200701, Actions run 47563269740, artifact 15951268446. Engine stamp: 7325bbff82-abi6.

## Independent artifact verification

The downloaded artifact was extracted on Linux x86-64. Both SHA-256 checks passed:
- mk8d-engine: 2904c219f785603dabe8e02f3c0b5600d13b7170de55d9b0d32149491f88b264
- kartrecomp-export: 68cecc874fb2b7bc9f075570abdc55f4069f3e5095a3d2ee0e8970d803187c79

Commands: `sha256sum -c SHA256SUMS`, `file mk8d-engine kartrecomp-export`, `ldd` on both executables (no missing dependencies in the test environment), `KARTRECOMP_ENGINE_BIN=<absolute-engine-path> bash tests/test_module_guard.sh` using the historical guard script (PASS). Engine without modules returned 5; exporter without arguments printed usage and returned 2.

`readelf -n mk8d-engine` reports x86-64-baseline. `nm -C mk8d-engine` shows RunFallback but no matching Dynarmic:: or ArmDynarmic symbol. `objdump -d -C --disassemble='Core::ArmRecomp::RunFallback(Kernel::KThread*)' mk8d-engine` shows endbr64, mov $0x20000000,%eax, ret. This proves that this particular function is a constant-return stub in this binary, not an interpreter; it does not prove absence of all other reachable fallback paths or correct error propagation.

## Baseline preflight defects reproduced on the actual engine

Compile tests/native_preflight_fixture.c with clang -std=c11 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden, using the applicable defines below. Write module.json with engineVersion 7325bbff82-abi6 and update 4.0.1 unless a case specifies otherwise. Run `mk8d-engine --module-dir <case-dir> --help` with no other KARTRECOMP_ variables except KART_PREFLIGHT_EVENTS pointing at an event file. Each case loaded then unloaded the fixture (LU); no guest code or real content was run.

| Case | Flags / modification | Actual exit | Strict expectation |
|---|---|---:|---:|
| Valid synthetic module | none | 0 | 0 |
| Missing manifest | absent module.json | 0 | 4 |
| Malformed manifest | literal {invalid | 0 | 4 |
| Wrong update | update 9.9.9 | 0 | 4 |
| Legacy ABI | -DABI=5 | 0 | 4 |
| Missing base setter | -DOMIT_BASE | 0 | 4 |
| Extra library | copy image to recompiled_unknown.so | 0 | 4 |
| Unsupported ABI | -DABI=99 | 4 | 4 |
| Unknown feature | -DFEATURES=0x80000001u | 4 | 4 |
| FM1 refusal | -DFM_RESULT=0 | 4 | 4 |

Six real baseline deficiencies reproduced, not six new failures of the candidate. A successful --help only establishes preflight acceptance, not registration or guest execution. The strict candidate's inventory field is required and must be supplied in its own fixture manifests.

## Gate status

Linux phase 1 build and original guard passed. Candidate 78117a7 launcher/low-spec tests run 47565140354 passed, including manifest and native-library regressions. Engine candidate runs 47564055464 and 47565140392 remained in progress at this observation. Do not promote an uncertified engine or claim phase 3 implementation, Windows certification, real-game execution or N100 performance from this report. No code or simulation changes in this documentation commit.
