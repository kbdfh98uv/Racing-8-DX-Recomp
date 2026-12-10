# mk8dx-lite — independent AArch64 recompiler

Experimental first-party NSO/ELF inspector, CFG discovery, deterministic AOT C emitter, bundle builder and native runtime. It does not use a runtime instruction interpreter or JIT. It is not a replacement for the existing production exporter until the acceptance gates pass.

## Quickstart

Python 3 (standard library), GCC or Clang for native C output, and a C++20 compiler for the runtime harness. Run from repository root:

```sh
python3 -m unittest discover -s recompiler -v
python3 recompiler/inspect_exefs.py --exefs /private/exefs
python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --strict-cfg --guest-cpu cortex-a57 > /private/strict-audit.json
```

Keep private input binaries and raw reports outside the repository. Strict audit exit 1 means blocked, not successful closure; exit 2 means an analysis/input error. Exit 0 is not a game certification.

## Private dossier cross-check

```sh
python3 recompiler/audit_dossier.py /private/main-dossier.zip /private/exefs-dossier.zip --cfg-report /private/strict-audit.json
```

The optional CFG report must be strict and have validated relocation preflight with matching original-module identities. The comparison is diagnostic; it never grants dynamic target coverage or bypasses the code guard.

## Experimental native build

```sh
python3 recompiler/build_bundle.py --exefs /private/exefs --out /private/native-bundle --cc gcc --profile portable --embedded-roots --validate-relocations --guest-cpu cortex-a57
c++ -std=c++20 -O2 -shared -fPIC runtime/kart_runtime/experimental_runner.cpp -o /tmp/kart-runner.so
python3 recompiler/run_bundle.py --exefs /private/exefs --bundle /private/native-bundle --runner /tmp/kart-runner.so
```

The portable profile is the default cross-hardware starting point. These commands describe the experimental path; the current private retail modules are blocked by coverage/semantics gates. The builder is fail-closed and does not publish a production-compatible manifest. Use only locally compiled trusted bundles.

## Optional NEGLIGENCE profiles

The independent experimental AOT path accepts a private catalog or supplied integration ZIP with `--negligence-catalog` and one `--negligence-profile`. Original inputs remain unchanged. Use the same private catalog when loading and certifying a modified bundle. See [NEGLIGENCE integration and exact verification](../docs/NEGLIGENCE.md). This does not enable the profile in the legacy production launcher.

## Status and reference

- [Active phase and exit gates](../docs/DEVELOPMENT_ROADMAP.md)
- [Detailed toolchain reference](REFERENCE.md) — preserved implementation history, supported forms, flags, ABI contracts and command examples.
- [Phase 09 evidence](../docs/PHASE09_EVIDENCE.md)
- [Native optimization results](../docs/NATIVE_FAST_PATHS_2026_12_09.md)
- [Independent runtime](../runtime/kart_runtime/README.md)

Do not infer title playability, independent engine certification or low-end PC frame rates from offline audits, synthetic tests or isolated native microbenchmarks.
