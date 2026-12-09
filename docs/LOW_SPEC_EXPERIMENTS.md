# Controlled native-code experiments (historical Intel N100 reference)

> Hardware-specific experimental record, not the project's primary target. For current cross-hardware acceptance, see [low-end PC benchmark protocol](LOW_END_BENCHMARK_PLAN.md).

These are local experiments, not a release profile or game FPS claims. Keep the original engine/executable, exporter, compiler and input dump identical. Use separate private XDG profiles for each successful Setup; never publish generated modules, profile data or game files. The engine build is still blocked by the missing authored strict loader. This workflow uses the original engine bridge from Low Spec Dev 0.7.

## First comparison: direct memory

On a Linux auxiliary PC with Qt 6.7.3 and adequate storage, compile the fork CLI using the commands in LOW_SPEC_BACKLOG.md. Extract a trusted matching official AppImage locally. Check target ISA with the N100's glibc loader --help output (x86-64-v3 must be supported). Confirm the original compiler:

~~~sh
APPDIR=/absolute/path/squashfs-root
"$APPDIR/usr/lib/kartrecomp/toolchain/bin/clang" --version
"$APPDIR/usr/lib/kartrecomp/toolchain/bin/clang" -x c -c /dev/null -o /tmp/kr-isa-check.o -march=x86-64-v3 -O2 -fno-fast-math -ffp-contract=off
rm -f /tmp/kr-isa-check.o
~~~

Use the same cold/hot selection and no automatic PGO in both. Clear any inherited experimental extra flags. These env assignments are for Setup, not the running game.

~~~sh
unset KARTRECOMP_EXTRA_CFLAGS KARTRECOMP_EXTRA_LDFLAGS KARTRECOMP_NO_FAST_CODE KARTRECOMP_NO_REGIONS KARTRECOMP_TARGET_TUNE
export KARTRECOMP_TARGET_ARCH=x86-64-v3 KARTRECOMP_HOT_OPT=-O3 KARTRECOMP_COLD_OPT=-O0 KARTRECOMP_NO_PGO=1
# Fill in your own absolute input paths.
ARGS=(--skip-pipeline-precompile --base /path/base.nsp --update /path/update.nsp --keys /path/prod.keys --firmware /path/firmware)
KARTRECOMP_NO_DIRECT_MEM=0 /usr/bin/time -v bash tools/low-spec-use-release.sh "$APPDIR" build "$HOME/kr-A" setup "${ARGS[@]}"
KARTRECOMP_NO_DIRECT_MEM=1 /usr/bin/time -v bash tools/low-spec-use-release.sh "$APPDIR" build "$HOME/kr-B" setup "${ARGS[@]}"
~~~

Linux direct memory is enabled by default when fast code is enabled. Upstream v0.2.5b lowers the available-RAM gate to 2 GiB, allowing one compile worker at this threshold. Actual peak RAM and completion on the N100 remain unmeasured. Inspect each local data/kartrecomp/module/build-variant.json (requested options, not proof that extra flags do not override them) and module.json before private transfer. Do not overwrite either engine stamp. Verify and play both using the same original engine and corresponding XDG profile on the N100. Preserve saves/inputs privately. Keep Vulkan caches local and use identical warm/cold conditions.

## Next experiments — one change at a time

| Variant | Difference from the matched control | Reason |
|---|---|---|
| C | KARTRECOMP_COLD_OPT=-O1 | Historical upstream smaller modules and lower RSS, longer Setup |
| D | KARTRECOMP_HOT_OPT=-O2 | Compare hot-tier optimizer workload, code size and native FPS; default -O3 remains |
| E | unset KARTRECOMP_NO_PGO | Use automatic PGO only if matching profile exists next to the original hot list |
| F | KARTRECOMP_TARGET_TUNE=gracemont | N100 E-core scheduling candidate; fixed x86-64-v3 ISA, compare against unset tuning |
| G | KARTRECOMP_TARGET_TUNE=alderlake | Alternative scheduling model, compare separately |

New fork variables HOT_OPT and NO_PGO are implemented in this branch, not compiler or Mesa flags. HOT_OPT accepts exactly -O2 or -O3; NO_PGO=1 skips only the automatic bundled profile (extra flags can still request PGO). The compiler flags -O2/-O3 are longstanding Clang features. Both gracemont and alderlake tuning were accepted by local Clang 17, but the shipped 20.1.8 compiler still needs the separate check below. No use of -Ofast, fast-math, native ISA, AVX-512 or simulation speed adjustments. Do not choose a winner without measurements. Record 3 independent matched runs per variant and check race timer vs wall clock, image fidelity, crashes, swap and native FPS. Original engine cannot emit the fork's new present telemetry; use a consistent external frame-capture method for both and distinguish display presentation from native simulation.

Local build metadata is generated only after the normal verifier passes; it does not replace module.json or certify graphical M1. If the profile is absent, E is not a PGO experiment. Re-record profiles after exporter/hot-list/toolchain changes. Do not train on the evaluation courses.

## Sprint 7: explicit N100 code-generation candidate

Keep `KARTRECOMP_TARGET_ARCH=x86-64-v3` only after confirming the target supports that ISA. Set `KARTRECOMP_TARGET_TUNE=gracemont` for candidate F, or leave it unset for the baseline. Accepted values: empty, generic, gracemont, alderlake. The selected flag is passed to every generated C unit, including runtime/index, without changing the existing hot/cold optimization tier, floating-point flags, or strict verification. Extra CFLAGS still take precedence; clear them for matched tests. The existing argument-content cache hash invalidates changed objects, and Setup records targetTune in build-variant.json after test boot. Separate profiles remain recommended to avoid replacing working modules.

Check the actual shipped compiler before starting Setup (not merely the system compiler):

~~~sh
cc="$APPDIR/usr/lib/kartrecomp/toolchain/bin/clang"
obj="$(mktemp)"
"$cc" -x c -c /dev/null -o "$obj" -march=x86-64-v3 -mtune=gracemont -O3 -fno-fast-math -ffp-contract=off
rm -f "$obj"
~~~

For the F comparison, add `KARTRECOMP_TARGET_TUNE=gracemont` to the same Setup invocation in a new private profile. Use `KARTRECOMP_NO_PGO=1` in both profiles for the isolated comparison. Record compile wall time, peak RSS, generated module size, verified native frame times, 1% lows, swap and simulation clock. Neither -O3 nor tuning is guaranteed faster on the target. Do not enable LTO globally on a 4 GiB build, and do not change engine ABI or assume that the official engine itself is now tuned. The original loader blocker remains.

A standalone synthetic code-generation check is available in the source tree: `bash tests/test_n100_codegen.sh`. It requires Clang, GCC and an x86-64-v3 capable machine (the glibc loader gate skips execution on incompatible hosts). It checks result equality, not gameplay or speed. Code size can increase with tuning; this is why it stays opt-in.
