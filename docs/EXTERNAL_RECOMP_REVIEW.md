# External recompilation project review — 2026-12-09

Source archives supplied privately: Vnnc1/MK8-online (0.7.1) and dougchansan/mk8-recomp (native-runtime 0.1.1 recipe). These are source inspections and their reported measurements, not fresh independent game benchmarks. No external source, title-derived address maps, binaries or assets were copied into mk8dx-lite.

| Area | MK8-online | mk8-recomp | mk8dx-lite |
|---|---|---|---|
| CPU/native runtime | Pinned LASRecomp-based toolchain and native NVN work | Pinned Belmante runtime integration; older Suyu static path historical | Strict legacy AOT engine plus experimental independent frontend/runtime |
| UI | Rust/Tauri/WebView | Source recipe/scripts | First-party basic Qt Widgets target plus inherited advanced launcher |
| Reported gameplay | RX 580 tests, 58–60 FPS in cited trials | 59.50–59.96 FPS on discrete AMD GPU; integrated AMD 20–38 FPS, peak memory ~8.6 GB | No matched low-end real-title comparison established |

## Implemented from the review

MK8-online's technical performance log (docs/en/log/performance.md) identifies shader/pipeline worker competition on few-core systems. Its cited four-CPU cold-cache runs report frames >50 ms falling from 27/29 to 15/14, with similar mean FPS. Its Windows affinity implementation counts a process mask; its Linux source uses sysconf online CPUs rather than actual affinity.

Our independent implementation in patch 0056 measures actual Linux caller affinity with sched_getaffinity (inherited by new helpers), or the Windows process mask when available. For batches on <=8 available CPUs, at most half are used including the calling thread, with a minimum of one. Larger machines are capped at the available count. No worker is spawned for one job; no priority changes or extra scheduler thread are introduced. This applies to the existing four synchronous renderer batch call sites, including precompile. It can trade longer precompile time for lower contention; set KARTRECOMP_NATIVE_AFFINITY_BUDGET=0 for the previous policy in controlled A/B tests. CPU-set and worker-count tests preserve exactly-once processing. Do not claim FPS gains without a matched game benchmark.

Other useful external evidence:
- MK8-online median-based dynamic resolution avoids reallocations due to isolated loading hitches. Review our renderer before adapting it; never change game clock to inflate performance.
- mk8-recomp R282 moves diagnostics out of its hot dispatcher, reporting 6.649 -> 3.521 ns compiled dispatch, and R353 revalidates cached scalar texture properties under registry churn. Our dispatch architecture differs and already has a bounded native lookup; no claim of superiority based on unlike microbenchmarks. Scalar property reuse must not authorize stale resource bindings.
- mk8-recomp reports an integrated-GPU compressed BC3 render fix and substantial texture-memory pressure. Preserve actual rendering correctness before memory-policy changes.

The project remains aimed at low-end PCs across vendors. Phase 09 CFG acceptance remains open. The affinity change is a scoped performance experiment at the user's request; it does not close later phases. Full patched-engine build and game A/B remain necessary.

## Additional native libc optimization

Patch 0057 removes the redundant zero-initialization of the temporary snapshot used by large and overlapping SDK copies. Every byte is filled from the source before the destination is touched, preserving existing alias/fragmentation behavior. Allocation refusal or an incomplete read leaves the destination untouched and returns to the original compiled guest function; this is not interpreter/JIT fallback. It removes one full initialization pass over the temporary, not the allocation itself. Local worker policy validation: 280,962 policy assertions per configuration, GCC and Clang plus ASan/UBSan; actual affinity restricted to 1, 2 and 4 CPUs and all jobs processed once. Disabling the policy restored the former 16-participant test. Full engine and launcher CI remain required.
