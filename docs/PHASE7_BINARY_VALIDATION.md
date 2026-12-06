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

## Real-content gate (local only)

The CI engine artifact contains no commercial content and does not certify a game boot. The existing Qt `verify_build` integration test can exercise the **same rebuilt engine**, using a private data root with matching `content/`, `keys/`, `nand/` and `module/`. It must use modules generated with the matching engine stamp; never edit `module.json` or copy an old stamp to force compatibility.

From a clean checkout with Qt6 development dependencies, CMake and Ninja:

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel 2 --target test_verify_build
KARTRECOMP_REAL_ENGINE=/absolute/path/to/mk8d-engine \
KARTRECOMP_REAL_DATA=/absolute/path/to/private/kartrecomp \
QT_QPA_PLATFORM=offscreen ctest --test-dir build -R '^verify_build$' -V
```

Inspect the specific `aRealBuildBootsHeadlessAndIsAccepted` result. A successful CTest invocation with that case **skipped** is not a real-content pass. This is a headless CPU/native execution check, not a rendered-menu or N100 performance certification. Use a dedicated private profile and keep all content, keys and firmware on the local machine. Report the test result, engine stamp, update identifier and any failure message with private paths redacted; do not publish keys, firmware, generated game modules or game data.

The Setup verifier now requires a complete coverage snapshot, valid decimal counters, no hidden lookup miss/unimplemented opcode, no import traps, no JIT transitions and no killed threads. A partial snapshot is ignored until a complete report is available. This does not transform the existing headless progress heuristic into proof of gameplay or graphics fidelity.

Windows: the previous failure applying patch 0002 was resolved in CI 47690441215 after forcing LF patch checkouts. CMake configuration succeeded; complete Windows engine build and guard testing are still required. Linux coverage validator and line-ending regression passed in CI 47690441213.

## Actual engine guest-process regression

A locally executed regression now constructs original synthetic NPDM/NSO files and a tiny RomFS, exports them with the compiled exporter, builds both native libraries from the unmodified emitted C, then boots them in the actual engine using its documented decrypted-file mode. No commercial game files or private keys are required.

Executable: artifact 15998770764, stamp 7e898a9fe4-abi6; SHA256SUMS verified. The exact test script was run locally with GCC and exited 0. The local helper implements the checked-in strict coverage format; CI uses the checked-in coverage validator.

```text
PASS real engine baseline: 5007564802 observed native blocks; rtld -> main; zero transitions
PASS real engine fast: 3910287362 observed native blocks; rtld -> main; zero transitions
PASS GW1 rejected modified NSO before native dispatch
```

The first two cases use intentional 10-second limits (timeout exit 124), not a throughput benchmark. Both have real engine `system.Load returned: 0`, first dispatch in rtld, return PC at the main NSO base, and subsequent dispatch in main. In the fast case the engine reports GW1 verification of two modules before DM1 activation and before the first dispatch. The negative case modifies one main text word and updates its NSO segment hash, but leaves the native module unchanged; the engine aborts with an explicit mismatch diagnostic before native dispatch. The two supported positive configurations are baseline and DM1+GW1. The generated program is a small intentional loop with no game behavior, graphics, commercial content, or performance implications. It does not exercise nonempty relocation tables or the game's real imports. The commercial-content gate remains open.

The dedicated short workflow reuses the already certified binary with a checked matching patch stamp. The full Linux engine workflow will also execute the regression for future builds.
