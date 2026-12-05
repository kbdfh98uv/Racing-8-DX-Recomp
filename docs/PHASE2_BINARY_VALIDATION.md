# Phase 2 binary validation

Date: 2026-12-05. This report distinguishes tested binaries from later candidate changes.

## Linux binary without inventory extension

Commit c6d7533dbdb5edafb418468132f862bff20819f7, engine Actions run 47564055464 (success), artifact 15950659704. Version 1a0c7cb4d8-abi6.
- mk8d-engine SHA-256: ea4e00194c20f46bfa070d16eeb94b1130509fa80f5d039614d19c903bc21441
- kartrecomp-export SHA-256: 240013dedb4b261112c0bb8250e14fc7a04cb6466a9dc1dbc9b962b807ee1281
- Both `sha256sum -c SHA256SUMS` checks passed; both ELF x86-64. `ldd mk8d-engine` had no missing libraries in the local test environment.

Rebuilt synthetic modules from tests/native_preflight_fixture.c with clang -std=c11 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden. For each scenario, wrote a two-field manifest (this binary predates the inventory schema), set KART_PREFLIGHT_EVENTS to an empty event log, and executed mk8d-engine --module-dir <dir> --help in an isolated temporary directory. Exit status and constructor/destructor markers were checked. L=load, U=unload.

| Case | Exit | Events |
|---|---:|---|
| valid | 0 | LU |
| ABI5 | 4 | LU |
| missing base | 4 | LU |
| missing features | 4 | LU |
| unknown feature | 4 | LU |
| FM1 refusal | 4 | LU |
| missing GG1 | 4 | LU |
| missing FPX1 | 4 | LU |
| missing DM1 | 4 | LU |
| missing GW1 | 4 | LU |
| rollback: valid rtld, ABI5 image | 4 | LLUU |
| valid rtld and image | 0 | LLUU |
| wrong engine version | 4 | none |
| missing manifest | 4 | none |
| malformed manifest | 4 | none |
| wrong update | 4 | none |

16/16 matched. This fixes five of the six baseline preflight deficiencies from PHASE1_BINARY_VALIDATION.md; extra libraries are addressed by 0024, not this binary. Successful --help does not establish Register(), guest base assignment or AOT block execution.

## Inventory and ownership test

Commit 683a113463fc5c1546fe453686488e7e92254ee4 adds tests/windows/test_native_loader.cpp and Windows smoke CI. The exact source was tested locally on Linux against the current candidate headers (including inventory): GCC C++20 -O2 -Wall -Wextra -Werror and Clang C++20 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined. Both returned PASS 17 native module ownership/inventory cases. RTLD_NOLOAD confirmed actual shared-library presence and absence; Windows uses GetModuleHandleW for equivalent observation.

Windows run 47566312196 built the fixture DLL but failed compiling C++ against VS 18.12 STL: STL1000 requires Clang >=22, runner LLVM 20. Commit 22f6eb9a2c7e63f8fabd661de2960a26352eda6e switches C++ smoke tests to matching MSVC, with /W4 /WX. New run 47566406747 pending at the time of writing. No compatibility checks disabled.

## Remaining acceptance gates

Linux full inventory engine run 47565140392 is still compiling; its low-spec companion 47565140354 passed. Do not promote the inventory candidate or claim phase 2 completely certified until its engine guard and integration tests pass. Windows smoke is not a full Windows engine build. No game modules, guest execution, or N100 measurements were tested. No phase 3 implementation, renderer or simulation changes in this report.
