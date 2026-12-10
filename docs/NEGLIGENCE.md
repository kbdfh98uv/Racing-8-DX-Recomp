
# NEGLIGENCE — private native AOT profile integration

2026-12-09: user-requested integration before phase 10. The pristine phase 09
certificate and canonical roadmap remain unchanged. This path is the independent
experimental recompiler/runner, **not** the legacy production exporter or Vulkan
HLE. The user-supplied integration archive is a private input; it is not vendored.
Its original instruction words, generated C, NSOs and native title libraries
must not be distributed.

## Select exactly one profile

| Alias | Profile | Changed MAIN / SDK words | Source evidence |
|---|---|---:|---|
| `ultra-low` | LowSpec v0.1.0 Ultra-Low | 5 / 0 | Reported without the black-track bug of v0.2.0 |
| `clay` | Clay v0.6.0 | 68 / 13 | Historical Switch report; not a PC benchmark |
| `visual-fix` | Visual Fix v0.9.1 | 62 / 1 | Reported visual correction in Eden; initial PC candidate |
| `ultimate-rc1` | Ultimate RC1 | 72 / 1 | Experimental additional pass/size changes |
| `microlod-rc2` | MicroLOD RC2 | 113 / 1 | Experimental aggressive shadow size/geometry LOD |

The catalog has 29 profiles; 28 performance profiles are selectable by exact
catalog name, including historical alternatives with known visual problems.
The separate 30FPS profile is rejected, in keeping with normal-speed project
scope. No profile is enabled by default; never combine versions or apply one on
top of another.

According to the supplied source reports, Visual Fix retains reduced view
dimensions (320x180 cap), shadow/SSAO/reflection size defaults, AA and selected
postprocess reductions, and 1x anisotropy; restores producers and filters
associated with prior black/incorrect-color artifacts. RC1 additionally skips
identified redundant blur/filter iterations and requests reduced background and
shadow dimensions. RC2 requests 2x2 shadows in specific routes and applies
`max(original_auto, max(0,count-2))` in automatic geometry LOD selection,
preserving explicit overrides and original no-display selection. These are
source-level effects, not measured physical render-target dimensions or FPS.
RC2 deliberately violates historical shadow minimum dimensions and may cause
artifacts or fail. Choose Visual Fix first for subsequent visual acceptance.

## Integration contract

- `recompiler/negligence.py` reads only the bounded private catalog JSON (or
  the exact integration/catalog.json member of the supplied ZIP). It does not
  extract or execute archive code. The Python bridge uses the documented C99
  catalog semantics; no proprietary patch table is embedded in the repository.
- Preflight both original MAIN/SDK NSO SHA-256, full build IDs, decompressed
  executable size/hash and every aligned expected word. Reject duplicate offsets,
  out-of-bounds writes, MOD0/relocation overlaps and incompatible inputs.
  Stage changes privately before CFG, root recovery, relocation planning and
  native generation; never mutate original files or host instructions.
- Every modified bundle is built into a fresh output directory. Record the
  selected canonical profile, catalog SHA-256 and full patched text digests in
  its manifest; the loader requires the same private catalog and reapplies the
  overlay before mapping. It verifies original/compiled artifacts and native
  word membership. A different profile/catalog cannot silently reuse a bundle.
- Do not combine with an original dossier/external root index or a production
  candidate. Run fresh analysis of modified text. The independent certifier
  requires the variant's own matching audit and catalog and labels the result
  `certificate_scope: negligence-variant`; it cannot borrow the pristine result.
- These are ARM64 changes translated by our AOT pipeline. If a native SDK/HLE
  replaces a routine, its equivalent Vulkan implementation must be reviewed
  separately. No legacy launcher/exporter, production shader or simulation
  change is claimed.

## Commands (private legal inputs only)

Run from repository root; use the original integration ZIP or catalog JSON for
the profile-selection commands. The IPS comparison requires the full ZIP.

```sh
python3 recompiler/negligence.py --catalog /private/NEGLIGENCE.zip --list
python3 recompiler/negligence.py --catalog /private/NEGLIGENCE.zip --exefs /private/exefs --profile visual-fix
python3 recompiler/verify_negligence.py --archive /private/NEGLIGENCE.zip --exefs /private/exefs

python3 recompiler/audit_exefs.py --exefs /private/exefs --embedded-roots --relocations --relocation-roots all --strict-cfg --guest-cpu cortex-a57 --abi-switch-roots --full-text-candidates --hosted-system --negligence-catalog /private/NEGLIGENCE.zip --negligence-profile visual-fix > /private/visual-fix-audit.json

python3 recompiler/build_bundle.py --exefs /private/exefs --out /private/visual-fix-bundle --cc clang --embedded-roots --relocation-roots all --guest-cpu cortex-a57 --abi-switch-roots --full-text-candidates --hosted-system --unit-source-bytes 2097152 --compile-jobs 1 --relative-entries --split-linker lld --certification-build --negligence-catalog /private/NEGLIGENCE.zip --negligence-profile visual-fix

c++ -std=c++20 -O2 -shared -fPIC runtime/kart_runtime/experimental_runner.cpp -o /private/runner.so
python3 recompiler/certify_indirect.py --exefs /private/exefs --audit /private/visual-fix-audit.json --bundle /private/visual-fix-bundle --runner /private/runner.so --negligence-catalog /private/NEGLIGENCE.zip
```

Static audit still exits 1 for retained indirect uncertainty. The certificate
checks native address/transfer coverage, not production execution. The builder
command is the full reproducible path; the measured local certificate below used
the previously verified mixed compilation units and freshly compiled changed
units rather than a single clean full-build invocation. Remove
`--certification-build` to request the default -O2 optimized experimental build;
no performance acceptance claimed.

## Verified local evidence

Archive SHA256SUMS: 318/318 members matched. All 28 selectable performance
profiles were independently compared to all 40 matching historical IPS files,
byte for byte on the full original MAIN/SDK text. Every replacement record
decoded in the explicit Cortex-A57 hosted profile. No original module changed.
The original 30FPS IPS was intentionally excluded from the build integration.

Full four-module hosted audits for Visual Fix and MicroLOD RC2 both found
4,832,742 decoded/lowerable aligned positions, zero unsupported/unclassified
positions, zero module errors, and 207,399 validated relocation writes.
The static strict audit retains 66,765 indirect sites; no dynamic finite-target
proof is asserted.

For MicroLOD RC2, extracted exact private LOD and shadow setter routines were
translated by our AOT emitter and compiled at -O2 with GCC and Clang. Per
compiler: 3,200 finite-input LOD cases (2,400 automatic, 400 locked, 400
external; 1,040 changed LOD, 822 original last-level selections preserved),
128 setter memory comparisons, and eight single-step dimension instructions
passed. LOD changes were checked against the original native routine and the
specified floor, and other memory was unchanged. This is isolated execution,
not a race.

Visual Fix real MAIN and SDK were generated anew from the modified images.
Using identical Clang -O0 flags and the same context/state header, only exact
same-name, byte-identical source units from the prior local certificate were
reused. This was a private verification procedure, not an automatic persistent
cache feature. The modified modules were relinked, and their native libraries
accepted the patched original-word arrays and rejected pristine arrays at both
load bases.

| Module | Native entries | Reused units | Recompiled units | Lookup checks (two bases) |
|---|---:|---:|---:|---:|
| MAIN | 2,971,324 | 729 | 58 | 5,942,656 |
| SDK | 1,063,208 | 560 | 2 | 2,126,424 |
| Total | 4,034,532 | 1,289 | 60 | 8,069,080 |

The full experimental variant bundle was assembled with these two libraries
and the unchanged RTLD/SubSDK0 libraries. All source, native and metadata
hashes and the profile identity were checked by the real loader.
`certify_indirect.py` exited 0 with
`cfg_native_coverage_certified: true`, `certificate_scope: negligence-variant`,
`production_ready: false`. It verified all 4,832,742 real compiled entries,
4,832,758 lookup probes, 19,330,978 native registry checks, 66,765/66,765
previously unresolved indirect sites, 2,178,735 BR/BLR/RET single-step cases,
417,775 direct B/BL steps, 32 valid cross-module transfers and 24 invalid
destinations rejected. This is a real modified native binary test, not a game
boot. The local four focused synthetic integration/negative tests passed.

No measured frame rate, GPU memory improvement, visual equivalence, production
Horizon exception semantics, or native Vulkan HLE performance is claimed.
A full comparable race and hardware A/B remain necessary before making these
profiles default in a production launcher. Keep private artifacts outside Git.
