# Low-spec engineering backlog

Target: Intel N100, 4 E-cores / 4 threads, 3.5 GiB usable RAM, LPDDR5-4800 (effective bus width unknown), Intel ANV; Arch Linux. No JIT, interpreter fallback, missing-block bypass, speed reduction, or publication of game-derived files. Main remains untouched. M1 menu, M2 3-lap 1P race without OOM/crash or swap-induced >200 ms stalls, M3 mean >=30 native FPS, 1% low >=24 FPS, normal simulation speed. Then investigate 60 FPS.

## Status (2026-12-04)

Baseline main 365f2f3e; initial low-spec branch 3946f783. No real N100 run yet. No game dump, keys or firmware in engineering environment. Container has Python/Clang/CMake/Ninja but no Qt6 and GitHub DNS resolution failed; remote source read/write works via GitHub connector. No Qt/engine compilation or CTest result claimed. Existing manual Actions workflows not dispatched. No measured game FPS/RAM delta. Changes are isolated to this branch until tested.

| ID | Status / evidence |
|---|---|
| B1 | External Linux build + private transfer recommended; verify exact engine stamp and x86-64-v3 support on target. |
| B2 | Initial 360p/240p internal presets committed, not compiled or validated. No temporal FG for baseline. |
| B3/B9 | --nolauncher still creates Qt MainWindow; direct AppRun engine path confirmed. Measure PSS difference. |
| B4 | Existing KARTRECOMP_NO_DIRECT_MEM=1 at Setup time; compare two separately built module sets. No default change. Linux uses direct memory by default. |
| B5 | Existing pipeline preparation; list present for 4.0.1. GPU/driver caches must be generated locally, not transferred. |
| B6 | FRAMERATE.md documents frame-counted simulation; no proven 30 FPS real-time single-player mode. Compare game timer and wall time. Do not skip graphics commands blindly. |
| B7 | Original 3 commits: linker concurrency, streaming hashes, presets and regression test. Qt build/CTest pending. |
| B8 | Renderer audit: NATIVE_GPU.md identifies a historical 256 MB upload ring, dedicated staging for large textures, and two frames in flight. Confirm actual code and measure before changes; do not assume upstream emulator caches. |
| B10 | TargetArch override exists; verify N100 x86-64-v3, no -march=native for transferred modules. |
| B11 | Cold -O1 option exists; historical 1.3 GB -> 0.7 GB modules, ~70 MB RSS saved, longer build. A/B pending. |
| B12 | Existing PGO; tools/recomp/hot_from_profile.py supports adding sampled blocks to list, not dropping unobserved blocks. Docs/PGO.md reports historical CPU gains; no N100 gain established. |
| B13 | Disk-backed TMPDIR if /tmp is tmpfs; measure, not assumed. |
| B14 | Both build and setup reject MemAvailable <3 GiB; no bypass added. External build first. |
| B15 | 2978bfe1 / 55a87508: UnitSplit uses ranges into one line table, bounded output buffer, atomic writes, validation of malformed declarations/parts. Expected lower transient allocations; no Qt benchmark or test execution yet. Byte-exact and error regression tests added. |
| B16 | 21cd166f / 67eba0bf: tools/low-spec-metrics.py, tests/test_low_spec_metrics.py. Local Python 3.13.5: 5 unittest cases passed, py_compile passed, live process sampling and CSV smoke passed. Synthetic/host tests only. |
| B17 | efbd8257: kartrecomp-setup verify reuses VerifyBuild on compatible stamped installation without rebuilding; C++ compilation and N100 boot pending. |

## Measurement protocol

Use identical engine stamp, game update, input recording, settings, no mods/FG, same course and race interval; at least three runs per configuration, alternate A/B; report individual runs, median and spread. Do not call the 1% tail of per-second FPS log samples a per-frame 1% low (legacy replay-benchmark.py does this). Use actual native-frame durations. Do not count interpolated frames. Record the game clock vs wall clock, and compare native frames only. Separate cold-cache and warm-cache runs, separate Vulkan validation pass.

On Linux with game running (choose the actual engine PID, do not kill by process name):
```sh
pgrep -a -x mk8d-engine
python3 tools/low-spec-metrics.py memory PID local/n100-memory.csv --seconds 180 --interval 1
python3 tools/low-spec-metrics.py frames local/native-frametimes-ms.txt
python3 tests/test_low_spec_metrics.py
```
Replace PID with actual numeric PID. The frame file must contain one measured native frame duration in milliseconds per line; no source of such a file has yet been certified for this release. Memory CSV contains process-tree PSS, SwapPss, MemAvailable and system page-in/out counters. PSS is proportional, not total GPU memory; do not sum it blindly with DRM/Vulkan allocations. Missing samples are reported. Sampling may miss transient peaks and perturb timing; use separate measured passes. System swap counters include other processes, so cannot attribute a hitch solely to the game. Save logs locally, not in Git.

## Next steps / blockers

1. Validate launcher CMake/CTest on Linux or manual CI with Qt6; compare split output against real generated units locally (never publish them).
2. Obtain matching Linux AppImage, build externally with user's own files, transfer modules privately. Re-run the formal verifier using the fork's compiled setup executable: `kartrecomp-setup verify` (or AppRun setup verify once packaged), then actual graphical boot. Do not modify module stamp manually.
3. N100: measure clean RAM, disk, swap, Vulkan heap, CPU/iGPU clocks, thermal/PL1, cold/warm race, coverage and timer. M1-M3 all pending.
4. Measure direct memory off/on, 720p 100/50/33%, low effects, direct engine vs launcher, then single vs two frames in flight only if indicated. Document before/after.
5. Reconstruct patched source tree using packaging/windows/fetch-fork.sh on a networked development machine (script removes destination first; use fresh path). Inspect NVN renderer actual allocation sizes/types and lifetimes, shader worker concurrency and frame pacing. No speculative renderer change merged without evidence.
6. Investigate native 30 FPS output at normal 60 Hz simulation only if baseline requires it. Preserve all resource/state updates and simulation timing.
7. PGO and locality experiments only against measured CPU bottleneck. Keep a known-good baseline.

Discarded or deferred: duplicate zero-page release, generic cache rewrites, new upscaler, unverified driver tweaks, lowering simulation speed, reducing hot list without evidence, disabling memory safety gate. Historical negative results: shared dispatch cache +7% core-0 samples, hot inline loads no meaningful gain (NATIVE_PERF.md); do not repeat without new evidence.

## Session 2026-12-04 — native telemetry and build safety (Low Spec Dev 0.3)

- B8 source audit: reconstructed the complete 10,668-line native backend from patch 0001; patch 0002 has no diff for this file. Actual default upload ring is 512 MiB, not the historical 256 MiB in earlier documentation. Allocate and reset use fixed kFlights=2 partitions, including when frames_in_flight=1. CreateDescriptorPool allocates for all flight slots; setting one active flight does not establish that pool RAM is halved. Allocation fallback halves the ring after vkAllocateMemory failure down to 128 MiB. Existing large staging buffers, per-frame upload reuse, and sampled texture eviction (>1200 frames, scanned every 600 frames) verified in code. Source comments warn that reducing each ring partition below 128 MiB lost draws in CTGP. Reserved allocation is not equivalent to measured physical residency. Do not change default capacity or texture lifetime before target measurements.
- B18: 2c994e81 adds patch 0003-low-spec-present-telemetry.patch, opt-in successful native queue-present return intervals with per-frame upload-ring occupancy/capacity/cumulative overflow count. Both hunks checked by exact reconstruction/application to the 0001 source; no full engine build. Existing frame generation and failed presents reset the measurement interval. Default off. This is queue pacing, not display scanout, GPU execution time, or game simulation rate. CSV may be incomplete on abnormal termination. Enabling recording can perturb timing; compare with recording off.
- B19: ffc01951/e19092b5 extend low-spec-metrics.py with explicit inclusive frame range analysis, reject gaps and inconsistent counters. Local py_compile and 9/9 Python tests passed; both local file Git blob hashes matched the published files. CLI synthetic smoke: two intervals 16/32 ms => mean 41.6667 FPS, 1% low 31.25 FPS, missing frame rejected (exit 1). Not a game benchmark.
- B20: 7f91b32d adds branch-only Linux GitHub Actions launcher/Qt/Python tests; no game data. Initial run lookup returned empty; no CI result claimed. Local clone still fails DNS and Qt6 is absent.
- B21: ccb80647 clamps positive CLI --jobs to JobsForRam budget (previously explicit jobs bypassed the calculated cap). Does not lower the 3 GiB available memory safety gate. C++ build and integration validation pending.

### Native measurement workflow (requires a freshly compiled patched engine)

The extra patch changes the default engine stamp hash. Use matching engine/exporter/toolchain and build normally, do not edit module.json or spoof the stamp to reuse an incompatible module set. The fork's fetch-fork.sh applies all patches in order. No engine binary published this session.

Use a fresh private CSV path, with FG disabled and no mods. The file is overwritten by the renderer when enabled. Example, from the repo with an existing verified installation:

```sh
mkdir -p local
export KARTRECOMP_LOW_SPEC_PRESENT_CSV="$PWD/local/n100-present.csv"
# Launch matching patched engine using normal verified installation, complete a 3-lap race, exit cleanly.
unset KARTRECOMP_LOW_SPEC_PRESENT_CSV
# Set FIRST/LAST to observed contiguous race-frame bounds, not guessed frame indices.
python3 tools/low-spec-metrics.py present local/n100-present.csv --first "$FIRST" --last "$LAST"
```

Each row records the interval from the previous successful non-FG present to the named frame. Select a window whose preceding frame is also in the race. The overflow delta excludes the first row's earlier overflows; inspect its cumulative count too. If any samples are missing, do not certify M3 from this range. Verify 60 Hz game clock separately against wall clock. Compare ring occupancy across course loading and races (including worst case); do not infer RSS from ring size. If a later opt-in smaller ring experiment is justified, require zero overflow and visual comparison, same native pacing, no regression in load transitions.

Priorities: get Qt CI result, fix any build failures; compile matching engine on networked Linux; acquire target M1 and measurements; only then tune runtime ring/flight resource usage and UMA allocations. No measured N100 gains or M1/M2/M3 completion yet.

### CI follow-up

- Linux workflow run 47416414290: configure succeeded, build failed in existing storage.cpp:250 because Ubuntu's distro Qt lacks QFileInfo::readSymLink. Qt and telemetry steps skipped. This failure is an environment mismatch, not evidence of a regression in low-spec code.
- 4482ea8b: switched CI to Qt 6.7.3, matching packaging/linux/build-release-ubuntu2204.sh, and retained the Linux native build dependencies. Run 47416718590 reported in progress at last check; no passing CTest result yet. Check the run and fix actual compiler/test failures at next continuation.

## Session — Low Spec Dev 0.4

- B7/B15/B17/B20/B21: Linux CI run 47416718590, commit 4482ea8b, Qt 6.7.3: compiled successfully; 21/21 CTest targets passed in 11.77 s; Python 9/9 passed. CTest success is not proof of the real game or full engine build; real-unit splitter comparison requires private generated input. This is the first green launcher integration baseline.
- B22: b7cc6037/d523d9a5/fd43cd66 fix incremental build cache identity: SHA-256 of actual compiler content (resolve bare name through PATH), profile contents hashed once per profile path per Build, fail on unreadable module headers, include header names in hash. Before this, a changed profile at the same path could reuse old objects despite the changed Setup stamp; compiler identity was only its file size. Added regression checks for same-size replacements and no-change reuse. Expected effect: correct incremental PGO A/B, not a measured FPS gain. One-time cache invalidation for old markers; no ABI change. New CI pending.
- B23: aa16710c/e7b2e01d stream Setup FileHash instead of readAll (same truncated digest on success), and reject combined cache+data+cross-disk copy budget when both reside on same filesystem. Previously separate checks could both pass while the sum exceeded free space. Added a fake-input test confirming rejection before install. Potential peak heap avoidance equals the hashed file size (e.g. a historical ~35 MB profile); no measured peak or duration change.
- B24: 0b3d6df2 adds --delete-build-files to kartrecomp-setup, using existing SetupInputs.deleteBuildFiles and post-verification cleanup. Explicit opt-in, not default; future builds need to regenerate temporary files and local shader preparation may need NSOs again. Historical peak work files ~4.9 GB, actual reclaim unknown. Existing pipeline test covers deletion and shader preparation, new CLI compilation pending.
- B20: b604880d adds branch-specific CI concurrency cancellation to avoid redundant builds from successive commits. Prior run 47416718590 remains known-good; do not treat newer uncompleted CI as green.

N100 runtime changes remain gated on target evidence. No new renderer allocation/simulation changes, no game FPS or RAM measurements. Next: inspect latest CI, correct failures if any, validate patch application and compile real engine, then measure target M1/M2/M3. For a disk-limited headless setup use the new --delete-build-files only after deciding whether retaining export data for future local precompile is necessary.

## Session — Low Spec Dev 0.5

- B22/B23/B24: run 47417719704 at b604880d completed successfully, 21/21 CTest groups (11.64 s) and 9/9 Python tests; previous session's code certified on Linux runner, not N100.
- B25: 7e88d7fc adds a separate Linux engine/exporter CI in Ubuntu 22.04 using the pinned source and release build configuration, SUYU_NO_JIT=ON and module guard tests. Triggered only by edits to that workflow on this branch or manual dispatch, not every commit. Run 47418284897: container/dependencies/checkout succeeded, applying pinned patches in progress at last check. No engine binary or guard test result yet. If produced, the short-lived engine-only artifact is not an AppImage and may require runtime dependencies listed in it. No game data.
- B26: d5c708f1/c2572024 adds GPU JSONL sampling of /proc/PID/fdinfo and system PSI, with per-driver/device/client identity deduplication, original counters/units preserved, owners and missing data reported. Two new synthetic tests for duplicate descriptors/device distinction/missing data; CI pending. See Linux kernel DRM client usage stats (https://docs.kernel.org/gpu/drm-usage-stats.html). Shared objects across distinct clients can still overlap; never sum those counters blindly or add them to PSS. Empty clients is not zero GPU usage.
- B27: b384992a/e967e83b bounds compiler stderr retention to 64 KiB (plus transient read chunk), discards unused stdout, retains disk-full marker across reads, and handles a stopped QProcess in the wait loop. Tests generate 2 MB diagnostics, check useful tail and disk-full reporting after truncation. Expected lower peak launcher heap under noisy compilation, unmeasured; CI pending (47418572212).
- B8: inspected native backend FindMemory, CreateUploadRing, CreateStaging, texture upload and worker pools. Host-visible/coherent mapped vertex/uniform/storage ring already exists; optimal texture images use device-local memory and buffer-to-image copies. FindMemory selects first matching type; no VK_EXT_memory_budget query in inspected backend. Existing texture prefetch chunks at least 16, workers min(hardware_concurrency,16), parallel program/pipeline build workers clamp(hardware_concurrency/2,1,8); optional predecode off by default; releases decoded CPU output after upload. Existing KARTRECOMP_NATIVE_NOPREFETCH, KARTRECOMP_NATIVE_NOPARALLEL, KARTRECOMP_NATIVE_TEX_BUDGET_MS and KARTRECOMP_SNAP_THREADS warrant controlled A/B only; disabling prefetch/parallelism can worsen load times and texture budget can affect visible streaming. No defaults modified.

Target measurements (when engine running; PID numeric, file path unused):
```sh
python3 tools/low-spec-metrics.py gpu PID local/n100-drm.jsonl --seconds 180 --interval 1
```
Collect in a separate pass if sampling overhead is significant. Kernel support/permissions determine which fields exist. Inspect per-client engine time deltas and system memory/CPU/IO PSI; do not infer GPU occupancy from a counter without accounting for engine capacity or wall time. Actual N100 RAM, FPS and M1–M3 still unmeasured. Next: check engine CI and new Qt/Python run; fix actual failures; then deploy matching engine and measure target before changing resource allocations.

## Session — Low Spec Dev 0.6

- B26/B27: Linux CI 47418572212 (e967e83b) completed successfully. 21/21 CTest groups in 11.84 s, 11/11 Python tests. This certifies launcher diagnostic retention and synthetic DRM sampler tests, not target GPU measurements.
- B25: engine CI 47418284897 FAILED at CMake generation, after all patches applied and dependencies configured. Missing src/frontend_common/kart_static_recomp.cpp (CMake target mk8d-engine). Both .cpp and .h are absent from pinned 5949cab3ba93233ddd1c319bfc6f010f6cfa910a in the publicly accessible suyu-emu/suyu-main and nullhaunt/suyu trees. The original dougchansan URL redirects; checked suyu-emu/suyu-main main and mk8-recomp frontend_common directories too, no matching files. Patch 0001 references the file and invokes KartStaticRecomp::CheckEngineModules, ForceHleApplets, Register; neither original patch adds the loader. Upstream Racing repo tree queried as well, no standalone matching source found. No stub, no bypass, no invented source. Full engine build and module guard test blocked until exact compatible authored source (or corrected upstream patch series) is provided. This is a blocker for new Vulkan engine builds, not proof that the released original AppImage fails.
- B28: 90608c16 adds fail-fast checks for both missing loader files in fetch-fork.sh after applying patches. Do not rerun expensive engine CI until source is recovered. Use the original compatible release engine for baseline tests when available, with the caveat that our new engine CSV telemetry is not in that binary.
- B29: dfa4a696/6f3a3da7 add conservative repeated-run comparison of native queue-present summaries: >=3 per group, medians, raw values, percentage deltas, non-overlapping range screening, stalls, rejects duplicate input paths, invalid data and any known ring overflow. Not statistical significance; never auto-certifies M3. Two new tests added, CI 47419321522 pending. Compare requires matched course/settings/cache/clock/fidelity independently.

```sh
python3 tools/low-spec-metrics.py compare --baseline local/a1.json local/a2.json local/a3.json --candidate local/b1.json local/b2.json local/b3.json
```

Each input is a JSON result from the existing present subcommand. Use independently collected measurements, not copies. Original engine does not emit this CSV unless the telemetry patch is compiled against recovered source. Baseline original-vs-fork can instead use an identical external native frame capture method on both (FG off), subject to clock/fidelity validation. No FPS/RAM improvement in gameplay demonstrated relative to the original. Comparison is against fork base 365f2f3e, not necessarily latest upstream. Next priority: resolve missing authored loader with maintainer/source archive; meanwhile use original engine for M1/M2 and matched baseline on N100. No changes to game logic, Vulkan allocation policy or JIT guard.

## Session — Low Spec Dev 0.7

- B29: CI 47419321522 at 6f3a3da7 passed 21/21 CTest groups (11.83 s) and 13/13 Python tests.
- B25: further source recovery checked suyu-emu/suyu-v0.0.4, Anonymous-Mouse420/suyu-v0.0.4, newrandom/suyu-v0.0.4, wowjinxy/suyu-v0.0.4 at pinned revision (and mk8-recomp where available), no matching loader files. dougchansan/mk8-recomp's native-runtime.patch and belmante-runtime/mk8d.patch contain no matching frontend loader diff. Global code search returned no implementation. Racing upstream main now 7020270c (v0.2.5b); still same pinned source in fetch-fork.sh, original patch pair only. Upstream issue #44 confirms matching engine stamp and XDG data/config transfer. Need exact compatible upstream authored loader; no full engine build or source substitution. No upstream issue posted on user's behalf.
- B30: 247da2b8/7179d118/e27b953c/bf4f813e add tools/low-spec-use-release.sh, a bridge using the user's trusted extracted original release binaries and our compiled CLI. Retains original stamp, explicit private XDG profile, no binary replacement or download, automatically preserves original input files, rejects stored storage overrides. Local bash syntax and synthetic integration PASS (paths with spaces, original stamp retained, setup/verify routing, nested profile rejection, missing stamp rejection, stored redirect rejection); Git blob hashes 7657a3efd22093e0c3eb2510a57c3365dc017295 and 9541da1048e6141b25bd600382533a8b098fb4d5. Actual release/game ABI and dynamic dependencies not tested. Integrated in Linux CI.
- B31: ea5618cd/bc908431/ea29e639/aede08a7 add explicit --skip-pipeline-precompile to Setup. For cross-device build: avoids generating a Vulkan cache for the build machine's GPU, still exports every block, links and executes mandatory test boot before module stamp; default unchanged. Added synthetic test. CI 47420242207 pending. Retain export files if target precompile will need NSOs; no new target precompile command implemented in this session.

### Interim route using the official engine (not the instrumented engine)

Compile our CLI on auxiliary Linux with Qt 6.7.3 or compatible, use a trusted extracted official release compatible with the fork base. Example (replace paths; do not share keys or game data):

```sh
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build build --parallel 2
QT_QPA_PLATFORM=offscreen ctest --test-dir build --output-on-failure
KARTRECOMP_TARGET_ARCH=x86-64-v3 KARTRECOMP_NO_DIRECT_MEM=1 bash tools/low-spec-use-release.sh /path/squashfs-root build "$HOME/racing8-nodm" setup --skip-pipeline-precompile --base /path/base.nsp --update /path/update.nsp --keys /path/prod.keys --firmware /path/firmware
bash tools/low-spec-use-release.sh /path/squashfs-root build "$HOME/racing8-nodm" verify
```

Confirm N100 ISA level before using v3. No-direct-memory is existing experimental comparison variant, not a proven low-RAM win on Linux. Build the default direct-memory control separately if storage allows. For play, use the very same release AppRun with XDG_DATA_HOME=$PROFILE/data, XDG_CONFIG_HOME=$PROFILE/config, XDG_CACHE_HOME=$PROFILE/cache and matching module stamp; transfer private data/config only and keep caches GPU-local. Use native external frame capture with FG off for both variants; our patched engine telemetry is unavailable in the official binary. This bridge is not a full new engine or a certified AppImage. Target M1-M3 and actual runtime gains still pending. Next: verify new CI, collect target baseline and resolve upstream loader.

## Session — Low Spec Dev 0.8

- B32: 29b43fdf/1c5d48e6/d6c6094b/7cea0df4/9468e782 add KARTRECOMP_HOT_OPT=-O2|-O3 (default -O3, rejects invalid before install), and KARTRECOMP_NO_PGO=1 (disable automatic matching profile, not arbitrary extra flags). Cold tier stays unchanged; no fast-math or FP-contract change. Per-object options determine cache invalidation. Three new C++ regression cases added. Historical upstream -O3 was ~2% lower game-thread CPU vs -O2; not an N100 measurement.
- B33: 31d9ed17/785d1af1 local build-variant.json generated atomically after mandatory test boot, before module.json. Records requested architecture/tier/fast/direct/regions/PGO choices, profile/hot-list short hashes, toolchain version, extra flags, and precompile skip. No changes to engine ABI or stamp semantics. Test verifies no metadata from failed boot and no-PGO metadata. Local only, not for publication; extra flags may override requested defaults.
- B34: 5b526b1f docs/LOW_SPEC_EXPERIMENTS.md provides matched direct-memory A/B, cold O1, hot O2, PGO and optional tuning experiments. Local Clang 17.0.0 on AMD EPYC 9V74 successfully compiled empty C with -march=x86-64-v3 -mtune=alderlake -O2 -fno-fast-math -ffp-contract=off; not an N100 benchmark, nor proof for bundled Clang 20.1.8. No new compiler flag defaults. No profile or game files available.
- CI 47420242207 for Dev 0.7 was cancelled by superseding pushes; latest full CI pending. Last confirmed green remains 47419321522 (21 CTest groups, 13 Python tests). No new game runtime measurements or motor binary. Missing authored module loader still blocks engine builds. Need N100 physical execution with matching official engine, user's own files and auxiliary build resources; do not add speculative renderer allocation or simulation changes. 

## Session — Low Spec Dev 0.9

- B30–B33: Linux CI 47421092118 at 785d1af1 passed 21/21 CTest groups (12.38 s), 13/13 Python cases, and synthetic release bridge shell test (PASS). This supersedes cancelled 0.7 CI. No real unit supplied for the optional Python-vs-C++ splitter equivalence test; no game boot on target.
- B35: 33398fbf/35604a8e avoid rewriting byte-identical split C files. The same bounded emitter is used for exact comparison and atomic replacement. Comparison reads at most 64 KiB at a time, checks EOF/error and does not trust size or mtime. Tests cover preservation of an explicit old timestamp, repair of same-length corruption and trailing junk. Changed pieces may require an extra comparison pass; unchanged pieces avoid all output writes. Potential benefit for repeated builds on eMMC, no measured wall time or total bytes saved yet.
- B36: ebd85865/e3c2e74f include include-directory and sysroot arguments in object cache keys (previously omitted), create only min(pending jobs, budget) compiler worker threads, and provide a nonempty diagnostic for silent compiler failure. Cache tests cover changed paths and unchanged reuse. One-time recompilation of earlier markers and recompilation after moving installation paths are intentional conservative tradeoffs. In-place changes to external headers/sysroot are not fully fingerprinted: use a fresh work cache if the external toolchain tree is changed.
- CI 47421968793 pending for these changes; local clone still fails GitHub DNS, Qt6 absent. No relink shortcut added: normal Setup deletes existing modules before building, and link identity would have to cover every object, linker and library input. Do not bypass test boot or reuse modules by timestamp alone.
- B25 remains blocked by absent authored strict loader. M1–M3 remain unmeasured. Further speculative runtime optimizations are not justified without physical target evidence. Prioritize the official-engine direct-memory A/B in LOW_SPEC_EXPERIMENTS.md after latest CI passes; obtain missing loader or corrected upstream sources for actual renderer changes.

## Session — Low Spec Dev 0.10

- B35/B36: CI 47421968793 at e3c2e74f completed successfully: 21/21 CTest groups (12.59 s), 13/13 Python cases, synthetic release bridge PASS. Byte-exact incremental writes and include/sysroot invalidation now certified by synthetic Linux tests. No actual eMMC or game benchmark.
- B37: 243eba9e/2f244783/2fb174ab extend official-engine bridge with check (dynamic CLI dependencies) and play (original AppRun play, same XDG profile), optional KARTRECOMP_USE_RELEASE_LIBS=1 uses the system loader --library-path only for fork CLI, not globally exported to its children. Explicit opt-in; actual original release library compatibility unverified. Play still uses the official launcher, not a Qt-free engine path. Added synthetic play routing/extra args regression.
- B38: b09ca352/3b8cf48d/54496e43 add tools/package-low-spec-cli.sh, docs/LOW_SPEC_CLI.md and post-test packaging/upload in branch CI. The kit contains only compiled kartrecomp-setup and kartrecomp-build, bridge, metrics, docs and licenses, with an exact tracked-source archive alongside it. No engine, Qt binaries, game input or game-derived module output. Build commit, glibc symbol floor and build-host dependency list recorded; SHA256SUMS inside and outside the archive; extraction and actual CLI usage smoke required before CI artifact upload. Not a self-contained AppImage: Ubuntu 24.04/Qt 6.7.3 build, host compatibility must be checked. CI artifact retention 14 days.
- Local packaging validation: exact published script blob 2e4f3f59e753be2e42c86788675cc83a592f096d matched; bash -n passed; synthetic git repository with two compiled ELF C fixtures, usage codes 1/2, exact glibc-floor.sh, archive extraction, internal and external SHA256SUMS and smoke PASS. These fixtures are not the real Qt CLI; no distributable game or real CLI kit was produced locally.
- New real kit CI 47422831578 at 54496e43 still running at last check; artifact existence not yet verified. Only use/download it if workflow and packaging step succeed. See docs/LOW_SPEC_CLI.md for commands. No M1/M2/M3 or game FPS/RAM gains certified. Next: verify artifact, fix packaging failures if any, then use physical N100 and auxiliary PC for direct-memory A/B and target baseline. B25 missing loader remains unresolved; do not change runtime allocation defaults without evidence.

## Session — Low Spec Dev 0.11 (upstream v0.2.5b integration)

- B38: CI 47422831578 at 54496e43 completed successfully: 21/21 CTest groups (12.50 s), 13/13 Python tests, shell bridge PASS and real CLI archive smoke PASS. Uploaded artifact 15888472519, 4,296,799 bytes, expires 2026-12-18. Download from the run; SHA-256 artifact digest 8825f02f913a2c0af945d0fa967ca2992169b0fc15c34b4acb7dacfe2045ff06. This is the pre-merge 0.10 kit; not a new engine or a certified game build.
- B39: main synced by owner to upstream 7020270c; 15 commits since common base 365f2f3e. Saved all 65 pre-merge low-spec commits as backup/low-spec-before-v025b at e2d139e1. Direct PR #1 reported merge conflicts. Resolved upstream memory policy in low-spec commits 19e1440c/8ef77bfa/c54fe998/a82f2aa3/f68cc34d (2 GiB available floor, one worker at threshold, updated messages/test). Then built explicit two-parent merge 171cc1d4 with parents f68cc34d and 7020270c. Verified tree before updating branch: 21 files exact upstream blobs, 2 files merged with exact context hunks (main_window.cpp and setup_cli.cpp), no files removed; 2 other upstream file changes already applied in memory policy commits. Branch update was fast-forward with expected old SHA; compare confirmed 0 behind main. Closed redundant internal PR #1. Main unchanged by this session. Integrated upstream ultrawide menus, revision-tag updater, Windows DLSS/RecompLauncher and MSVC fixes. No new game benchmark.
- B14: 2 GiB available RAM floor supersedes older 3 GiB gate statements in historical backlog entries. Updated current CLI/experiment docs (4c675dba/93d923ff). Upstream change is not proof that local build or game fits the N100; external build remains recommended until measured.
- B18/B25: new original renderer source has both telemetry patch contexts exactly once, at line 9861 and 10191 (+50 lines each). No full engine compile. Upstream still does not add kart_static_recomp.cpp/.h to the inspected patch series or source tree; original pinned base unchanged. Engine build remains blocked. New engine stamp from upstream release must be respected; do not reuse incompatible generated modules or edit stamps.
- Post-merge Linux CI triggered (47424021178, superseded by doc-triggered run if applicable), pending at time of entry. Verify new CI/kit before claiming certification. Previous 0.10 kit is available but does not include v0.2.5b source changes. No M1–M3 or FPS/RAM improvement on target demonstrated.

## Session — Low Spec Dev 0.12

- B39/B38: merged-source CI 47424083588 at 4c675dba succeeded, 21/21 CTest groups (12.27 s), 13/13 Python cases, bridge PASS and real archive smoke PASS. Artifact 15889519623, 4,309,736 bytes, expires 2026-12-18; SHA-256 artifact digest 50474c94995245b6fc2a02e3471bb6a24f9419a85cd873dddc2352403f686e3c. This kit is based on v0.2.5b and should be paired with the trusted official v0.2.5b AppImage; actual compatibility and target boot still untested. Verified branch 74 ahead/0 behind main before this session's commits.
- B40: e75246b4/aa921bbf/f0ac59d3 add read-only preflight subcommand to low-spec-metrics.py, tests for low available RAM (swap not included), exact 2 GiB/8 GiB base disk thresholds and no profile creation, and documentation. Reports CPU model, available CPU affinity, RAM, swap, shortfall, and filesystem free space; no file paths or private game inputs in report. Base budget excludes input copies, firmware and DLC, and assumes default shared filesystem without mounts or storage overrides. Does not inspect GPU compatibility or cgroup limits, and is only a snapshot, not a guarantee of Setup. New CI pending. Use python3 tools/low-spec-metrics.py preflight once new kit is published; current certified kit predates this subcommand.
- User is preparing a local trial. Prioritize collecting physical target evidence; no more unsupported performance estimates. B25 missing loader, M1-M3 and original-vs-fork runtime gains remain unverified. No game-derived material published or changed.

## Session — Low Spec Dev 0.13 (in-game renderer)

- B40: CI 47425827340 at f0ac59d3 passed 21/21 CTest groups (12.33 s), 15/15 Python tests, bridge and archive smoke tests. This kit includes preflight, but not the renderer changes below.
- B41: da69b399 adds 0004-low-spec-render-workers.patch: shared C++20 RunJobs helper lets the calling render thread process shader/pipeline/texture jobs while up to count-1 helpers work. Same upper concurrency bound and per-job results/order of insertion; zero helper creation for single-worker jobs; skip all worker creation if all textures are predecoded, cap helpers to missing texture count. Relaxed atomic index distributes distinct jobs; join before reading results. Thread creation system_error reduces parallelism rather than terminating. Expected fewer transient threads and scheduling overhead in loading/first-use paths; steady-state FPS gain unknown. Vulkan bind/map results checked for upload ring and standalone staging; release staging allocations on error, preserve existing retry/failure paths. No changes to texture size, budget, shader math, simulation, ring size or frame generation.
- B42: 43ba759e adds 0005-low-spec-render-membership.patch: membership-only sets for texture IDs, texture keys and pending pipeline keys become unordered_set. Jobs remain in original discovery-order vectors; no iteration over the changed sets. Expected less tree traversal in per-frame scans; possible hash-table memory overhead, not measured.
- B43: 209e5b59/1258c4ab/58ca27a8 add CI renderer-only patch-chain test: reconstruct upstream added source, assert original patch 0002 does not touch it, apply 0003/0004/0005 via git apply --check and git apply, compile actual extracted helper and test 100 batches of 257 jobs across worker bounds 0/1/2/4/16, zero and single job cases. This is not compilation of the entire Vulkan renderer. Latest CI pending; no actual game, GPU or N100 benchmark. Patches authored against v0.2.5b source plus telemetry, exact unique contexts verified by script. B25 missing loader still prevents a runnable new engine; original engine bridge cannot exercise new patches. User requested speculative runtime optimization, so these conservative source-level improvements are prioritized, not guaranteed gains.

## Session — Low Spec Dev 0.14 (renderer key reuse)

- B43: CI run 47426776753 at 58ca27a8 completed successfully (renderer patch chain and worker helper, Qt tests, telemetry, release bridge, CLI packaging/upload steps all green). Documentation-only head 5131dfde has no push run.
- B44: 0006-low-spec-render-keys.patch shares the exact program-key builder between GetProgram and PrebuildPipelines, reuses lookup vectors/strings within the pipeline prebuild walk, copies keys only for newly queued jobs, and avoids a duplicate program-map search in PrebuildPrograms (explicitly resets the iterator after speculative erase). Existing byte encoding, job order, lookup containers, speculative validation, shader math and synchronization are unchanged. Potential reduced transient heap allocation and CPU time during prebuild bursts; upstream already skips the pipeline walk once settled, so do not claim a continuous-race gain. A new pipeline job now copies its key instead of moving it; this tradeoff must be benchmarked. No target measurements.
- B45: extended renderer-only CI to apply 0006 and compile/test the actual shared program-key generator across empty/nonempty stage sequences and masks, plus structural checks. Exact context and hunk counts verified in connector-side reconstruction; real git apply and compilation pending CI. Missing authored module loader B25 still blocks complete engine build. Next: verify CI; profile Prebuild/PrebuildPipelines on real N100 once engine source is available, and compare native FPS/1% low/RAM with FG off. No M1–M3 certification.

## Session — Low Spec Dev 0.15 (texture temporary lifetime)

- B44/B45: CI 47428796939 at 026efcdc succeeded, including the renderer patch chain, shared key-generator and worker tests, Qt tests, telemetry, release bridge, and CLI packaging/upload. No full renderer compilation or physical N100 execution.
- B46: 0007-low-spec-texture-lifetime.patch limits the compressed guest input vector to the read/hash/unswizzle scope. Its storage is freed before ASTC RGBA expansion or texture-pack work. No change to the unswizzle output capacity, hash, decoder, texture format, mip levels or upload bytes. On an ASTC decode, the simultaneously live allocated payload decreases by the input vector capacity (guest_size, up to 64 MiB per worker under the existing size guard); this is a source-level bound, not RSS or a measurement. Allocator retention and overlapping workers can change observable RAM.
- B47: after a successful synchronous staging copy (ring memcpy or CreateStaging's mapped memcpy), CreateTexture now releases the decoded vector before Vulkan image creation/allocation. Both callers discard the decoded texture after CreateTexture; neither reads output afterward. The original retry path on staging failure is unchanged. Region vector reserves known copy count. Potential reduced overlap of decoded bytes and image allocations; no change to transfer sizes or GPU memory policy. No FPS claim.
- B48: renderer-only CI test extends exact git apply chain to 0007 and adds structural checks of release placement and no subsequent output access. Connector-side reconstructed all prior hunks and checked all three new hunks against exact source; full CI pending. No ASTC or Vulkan execution test yet. B25 missing authored strict loader remains blocked. Prioritize target profiling when source is recovered. No M1–M3 certification.

## Session — Low Spec Dev 0.16 (pipeline vertex scratch)

- B46–B48: prior CI 47430055334 still running when checked at session start (configure green, build ongoing); do not report 0.15 green until independently confirmed.
- B49: 0008-low-spec-pipeline-layout.patch reuses VertexLayout scratch across PrebuildPipelines draws, using the exact existing ComputeVertexLayoutInto routine already used in Draw. Only newly queued jobs copy attribute and binding vectors; stream index vectors are not retained because CreatePipeline reads only attrs/binds. Full DrawState snapshot deliberately retained pending dependency audit, so no semantics change to pipeline recording. Potential fewer transient allocations during cache hits, with extra copy on misses; actual timing unknown.
- B50: CreatePipeline reserves the known stage count and uses an 8-element stack array for attachment formats with the original bounded count (zero for motion). Vulkan receives the same active formats and count; no change to color formats or blend state. Zero count has a non-null ignored array pointer. Potential modest allocation reduction during pipeline compilation.
- B51: tests extend exact patch application to 0008 and compile the actual color-count expression for 34 cases (0–16 attachments, motion on/off) plus structural assertions. Updated previous key-job assertion to reflect the new job payload. Connector-side hunk reconstruction passed; new CI pending. No full Vulkan engine compilation or target FPS/RAM data. B25 still blocked; no new default quality, timing or memory-policy changes. Next: validate 0.15/0.16 CI and audit actual pipeline-state dependencies before any compact snapshot refactor.

## Session — Low Spec Dev 0.17 (CI regression repair)

- B48: run 47430055334 passed build and renderer patch tests; later Qt test stage was cancelled by superseding push. Not a fully green run.
- B51: run 47430396741 failed at git apply --check for 0008 at source line 3534. Root cause: adjacent hunks shared a context line; connector-side independent matching had missed git's overlapping-hunk constraint. Merged the two hunks into one, preserving old/new source content and all optimization semantics. The 34-case count test was authored but not executed in that failed CI; previous report of a pass was premature. New real git apply/C++ test pending. No target FPS/RAM data.
