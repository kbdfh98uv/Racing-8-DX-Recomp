# Repository organization audit — 2026-12-07

Reviewed `low-spec-optimization` at adb46d5592963f4d6a7b9be7cffaf529b05dcfa9. Default branch already correct. Recursive Git tree: 640 entries, 592 tracked blobs, no truncation. This is a source-layout, branch and CI configuration audit, not full semantic, security, licensing or gameplay certification.

## Branches

| Branch | Exclusive commits | Behind active | Disposition |
|---|---:|---:|---|
| low-spec-optimization | — | — | Sole active development |
| main | 0 | 461 | Preserve upstream reference |
| android-port | 9 | 852 | Preserve historical platform work |
| windows-port | 1 | 461 | Preserve until Windows equivalence reviewed |
| ab/windows-354e375 | 1 | 146 | Preserve A/B reproducibility |

Windows exclusive ded666a adds missing legacy static loader files; Linux success does not prove Windows equivalence. A/B exclusive 90a850c only adds a Windows workflow trigger. No branch deleted, merged or rebased; main untouched.

## Tracked source inventory

| Area | Blobs | Role |
|---|---:|---|
| recompiler | 76 | Independent frontend, CFG, emitter, tests |
| runtime | 56 | Independent runtime |
| patches | 52 | Ordered pinned legacy patches |
| app | 87 | Qt launcher |
| tests | 88 | Integration fixtures |
| tools | 93 | Build and profiling utilities |
| packaging | 22 | Build and packaging |
| plugins | 23 | Upscalers |
| data | 7 | Existing versioned metadata |
| docs | 61 | Documentation |
| .github | 18 | Workflows |
| root | 9 | Project metadata |

Largest blobs: two legacy patches (~6.7 MB) and hot-block/pipeline lists (~11.9 MB). They are build inputs, not confirmed trash. No tracked filenames matching common game container, executable, library, key, object, archive or log extensions. Filename checks do not certify contents or provenance; metadata needs a dedicated release provenance review. Identical ABI headers in plugins/dlss and plugins/fsr3 are retained for separate plugin packaging.

## CI

18 workflows. Several target obsolete candidate branches. Normalize automatic filters to the sole active branch, keep focused tests, including formerly orphaned phases 03/05/06. Windows full builds and phase 07 boot remain manual. Do not remove distinct gates just to reduce workflow count.

Verified historical runs: [independent HEAD](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47948650061), [Linux engine](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917334743), [Linux tests](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917458067), [TSan](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917457998), [Windows launcher](https://github.com/kbdfh98uv/Racing-8-DX-Recomp/actions/runs/47917458094). These apply to exact revisions only.

## Decisions

Preserve all engine/runtime code and historical evidence. Keep patch filenames/order because they are build and stamp inputs. Phase 09 only active implementation; phase 07 certification deferred, phase 18–20 pending. No new FPS claims. Remaining gates: exact-source private CFG audit, dispatch/data classification, Windows equivalence, provenance and real-device acceptance.

## 2026-12-09 — Phase 10 scoped closure

Exact engine run [48452160433](https://github.com/kbdfh98uv/mk8dx-lite/actions/runs/48452160433) succeeded; 26 preflight cases and both SE1 actual-engine synthetic boot cases passed. The independent private certificate remains offline, not game boot. Phase 11 is the sole active implementation phase. See [phase 10](PHASE10_EVIDENCE.md) and [phase 11](PHASE11_EVIDENCE.md).
