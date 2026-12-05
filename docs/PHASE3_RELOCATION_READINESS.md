# Phase 3 readiness: guest module bases, imports and relocations

Date: 2026-12-05. This is a preparatory audit, not a phase-3 implementation or acceptance certificate.

## Gate

Active branch 54b9ef3: Linux low-spec tests run 47563269711 passed, ThreadSanitizer run 47563269678 passed. Engine run 47563269740 applied patches and configured but was still compiling at the time of this audit. Phase 2 candidate 211edf0 merges the active huge-code fix and adapts patch 0023 to the post-0022 source. Do not promote it until the earlier gate is satisfied and the complete candidate is compiled and tested.

## Supplied reference snapshots (not the pinned integration tree)

The user supplied suyu-main-mk8-recomp.zip, SwitchRECOMP-main.zip and Switch2RECOMP-main.zip. The Suyu reference contains standalone nso_dynamic, nso_image, nso_symbols, nso_relocations and nso_relocation_transaction components. Its arm_recomp.cpp InitializeProcess uses identity-and-base binding and mapped text hashes; multi-NSO programs beginning in rtld retain guest dynamic tables for the guest linker, whereas the single-NSO path plans host relocations, validates mapped writable NSO data, commits and clears dynamic size fields transactionally. Some error paths select FallbackOnly; do not transplant them into strict AOT execution. The SwitchRECOMP nxloader.py snapshots discover metadata and relocation-derived code targets; they are references, not replacement runtimes.

The supplied Suyu snapshot is not established to be the exact pinned engine source. No source was imported from those archives in this phase.

## Executed reference regression

Compiled five component translation units from the supplied Suyu snapshot and linked each of its four existing test suites independently. GCC: -std=c++20 -O2 -Wall -Wextra -Wpedantic -Werror -Wno-missing-field-initializers. Clang: -std=c++20 -O1 -g -Wall -Wextra -Wpedantic -Werror -Wno-missing-field-initializers -fsanitize=address,undefined. The initial GCC build with unqualified -Werror failed on three missing-field-initializers diagnostics; the narrow warning exception matches the integration engine's warning policy. Both final runs passed all four suites: dynamic metadata, dynamic symbols, relocation planning, relocation transaction. These are eight suite executions on the supplied reference, not tests of the target engine.

## Acceptance work after phase 2

1. Identify the authoritative mapped NSO list and ranges from the pinned loader; validate module count, exact identity/order, aligned bases, checked range arithmetic, non-overlap and entry executable permissions before publication.
2. Establish whether the target game rtld already applies dynamic relocations; assign exactly one owner per relocation, not both host and guest. Preserve the original load order and timing. Never use fallback interpretation or JIT.
3. Specify symbol scope and binding rules (strong, weak, visibility, absolute and defined symbols) from the actual exported modules and supported title versions. Reject unsupported relocation types explicitly; do not silently skip.
4. Test RELATIVE, ABS64, GLOB_DAT, JUMP_SLOT and NONE where supported; add signed addend overflow, unresolved strong/weak imports, duplicate/overlap and invalid write target cases. Treat IRELATIVE and other unsupported types as explicit blockers until verified semantics exist.
5. Stage relocations and finalizers before writes, require writable in-image destination ranges, test rollback including partial write failures, and stop execution on rollback failure. Publish the native registry only after successful validation and initialization.
6. Run real module loading with ABI 6 and actual game content for supported versions; confirm no JIT or instruction-interpreter fallback and no double relocation. Report actual results before phase 4.

No upload ring, renderer, simulation rate or optimization changes are included.
