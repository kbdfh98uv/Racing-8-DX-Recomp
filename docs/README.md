# mk8dx-lite — documentation

Start with the **[current roadmap](ULTIMATE_N100_ROADMAP.md)**. Only it defines phase numbers and status. Documents below provide implementation details, usage or dated evidence; they do not create parallel development phases.

## Start here

| Document | Purpose |
|---|---|
| [Project overview](../README.md) | Target hardware, architecture and scope |
| [Roadmap](ULTIMATE_N100_ROADMAP.md) | Active phase and exit gates |
| [Development policy](../CONTRIBUTING.md) | Branch, tests and source boundaries |
| [Legal and provenance](../LEGAL.md) | What may be distributed |

## Build, run and configure

[Basic launcher](LITE_LAUNCHER.md) · [External project comparison and optimization notes](EXTERNAL_RECOMP_REVIEW.md)

[Build pipeline](PIPELINE.md) · [Existing hardware-specific source/CLI kit](ULTIMATE_N100.md) · [CLI](LOW_SPEC_CLI.md) · [Windows handoff](HANDOFF-WINDOWS.md) · [Windows plugins](WINDOWS_PLUGINS.md) · [Precompilation](PRECOMPILE.md) · [Graphics startup](graphics-startup-n100.md)

## Architecture and development

[Recompiler quickstart](../recompiler/README.md) · [Detailed recompiler reference](../recompiler/REFERENCE.md) · [Independent runtime design](../INDEPENDENT_RUNTIME_ROADMAP.md) · [Engine ownership](ENGINE_OWNERSHIP.md) · [Exporter boundary](EXPORTER_OWNERSHIP_BOUNDARY.md) · [Static module loader](STATIC_MODULE_LOADER_SPEC.md) · [Runtime](../runtime/kart_runtime/README.md)

Inherited component reference (contains historical status): [native engine](NATIVE_ENGINE.md) · [GPU](NATIVE_GPU.md) · [kernel](NATIVE_KERNEL.md) · [upscaler](UPSCALER.md) · [development guidelines](DEVELOPMENT_GUIDELINES.md) · [cooperation notes](../COOPERATE.md)

## Performance and acceptance

[Low-end PC benchmark protocol](LOW_END_BENCHMARK_PLAN.md) · [Historical N100 reference protocol](N100_BENCHMARK_PLAN.md) · [Benchmark baseline](BENCHMARK.md) · [Native fast paths, 2026-12-09](N100_NATIVE_FAST_PATHS_2026_12_09.md) · [Phase 09 detailed evidence](PHASE09_EVIDENCE.md) · [Native performance history](NATIVE_PERF.md) · [Framerate](FRAMERATE.md) · [PGO](PGO.md)

[Phase 01](PHASE1_BINARY_VALIDATION.md) · [Phase 02](PHASE2_BINARY_VALIDATION.md) · [Phase 03](PHASE3_RELOCATION_READINESS.md) · [Phase 07](PHASE7_BINARY_VALIDATION.md) · [Pinned loader ABI audit](PINNED_LOADER_ABI_AUDIT.md) · [Strict loader blocker](STRICT_STATIC_LOADER_BLOCKER.md) · [SwitchRECOMP audit](SWITCHRECOMP_SOURCE_AUDIT.md) · [Backend evaluation](RECOMPILER_BACKEND_EVALUATION.md)

## Historical plans and experiments

Earlier Intel N100 and 4 GB experiments remain valid within their documented scope; they are reference cases, not the primary project target or minimum requirements.

These are retained for reproducibility; the dates and status in them are not current commitments.

[Development history](ULTIMATE_N100_HISTORY.md) · [Repository audit](REPOSITORY_AUDIT.md) · [Upstream roadmap](ROADMAP.md) · [Low-spec backlog](LOW_SPEC_BACKLOG.md) · [Low-spec experiments](LOW_SPEC_EXPERIMENTS.md) · [Legacy phase 18](LOW_SPEC_PHASE18.md) · [Legacy phase 18B](LOW_SPEC_PHASE18B.md) · [Pre-rebrand project reference](../README_UPSTREAM_REFERENCE.md)

## Optional content and upstream release history

[CTGP](CTGP.md) · [CTGP port](CTGP_PORT.md) · [Nextendo](NEXTENDO.md) · [Texture packs](TEXTURE_PACK.md)

[Release plan 0.2.5](RELEASE_PLAN_v0.2.5.md) · [0.2.5](RELEASE_NOTES_v0.2.5.md) · [0.2.5b](RELEASE_NOTES_v0.2.5b.md) · [beta2](RELEASE_NOTES_v0.2.5-beta2.md) · [beta4](RELEASE_NOTES_v0.2.5-beta4.md) · [beta5](RELEASE_NOTES_v0.2.5-beta5.md) · [beta6](RELEASE_NOTES_v0.2.5-beta6.md) · [0.2.4](RELEASE_NOTES_v0.2.4.md) · [0.2.3](RELEASE_NOTES_v0.2.3.md) · [0.2.2](RELEASE_NOTES_v0.2.2.md) · [0.2.1](RELEASE_NOTES_v0.2.1.md) · [0.2.0](RELEASE_NOTES_v0.2.0.md)
