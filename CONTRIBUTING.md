# Development policy — mk8dx-lite

The [20-phase roadmap](docs/DEVELOPMENT_ROADMAP.md) is the sole source of truth for phase numbering, status and exit gates. The only active implementation branch is `low-spec-optimization`. Main is a preserved upstream reference; platform and A/B branches are historical.

## Work order

1. Read the canonical roadmap and current HEAD before choosing work.
2. Work only on its single active implementation phase. Existing later-phase code stays but does not authorize parallel later milestones.
3. Prior certification may remain explicitly deferred for private inputs/hardware (phase 07). Never count it as closed. Narrow fixes for broken CI, safety or actual prerequisites are allowed with recorded justification.
4. Close a phase only with documented scoped exit evidence. Update canonical status and next phase together; keep dated evidence in [historical repository audit](docs/REPOSITORY_AUDIT.md).
5. Separate synthetic tests, offline title audits, engine compilation, actual title boot and physical low-end PC acceptance. Never infer FPS, independence or full AOT coverage from a synthetic test or compile.

## Source boundaries

- `recompiler/`, `runtime/kart_runtime/`: first-party independent work.
- `patches/suyu/`: legacy compatibility infrastructure, not independent-runtime certification.
- `app/`, `tools/`, `packaging/`, `tests/`: shared tooling; keep ownership/evidence explicit.
- Follow [LEGAL.md](LEGAL.md): private game inputs, keys, generated code and raw audits stay out of Git and CI artifacts.

## Review and CI

Small commits on the active branch. Inspect exact path-specific GitHub Actions; do not substitute older successful runs for changed components. Never remove tests, weaken fail-closed AOT or change simulation speed to pass gates. No force pushes, branch deletion or cross-platform merges without reviewed justification. Windows full builds remain manual. Prioritize portable low-end PC optimizations; Linux x86-64 remains the current primary development platform. Hardware-specific tuning must remain optional and must not regress the portable baseline. Use the [benchmark protocol](docs/LOW_END_BENCHMARK_PLAN.md) and report the exact tested hardware.
