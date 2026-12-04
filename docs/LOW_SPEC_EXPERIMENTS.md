# Controlled native-code experiments (Intel N100)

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
unset KARTRECOMP_EXTRA_CFLAGS KARTRECOMP_EXTRA_LDFLAGS KARTRECOMP_NO_FAST_CODE KARTRECOMP_NO_REGIONS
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
| F | KARTRECOMP_EXTRA_CFLAGS=-mtune=alderlake | Optional tuning-only experiment after verifying exact bundled compiler accepts it; no change to target ISA |

New fork variables HOT_OPT and NO_PGO are implemented in this branch, not compiler or Mesa flags. HOT_OPT accepts exactly -O2 or -O3; NO_PGO=1 skips only the automatic bundled profile (extra flags can still request PGO). The compiler flags -O2/-O3 are longstanding Clang features; -mtune=alderlake accepted by local Clang 17 but not yet checked on the shipped 20.1.8 compiler. Validate locally using the command above with the added tuning flag. No use of -Ofast, fast-math, native ISA, AVX-512 or simulation speed adjustments. Do not choose a winner without measurements. Record 3 independent matched runs per variant and check race timer vs wall clock, image fidelity, crashes, swap and native FPS. Original engine cannot emit the fork's new present telemetry; use a consistent external frame-capture method for both and distinguish display presentation from native simulation.

Local build metadata is generated only after the normal verifier passes; it does not replace module.json or certify graphical M1. If the profile is absent, E is not a PGO experiment. Re-record profiles after exporter/hot-list/toolchain changes. Do not train on the evaluation courses.
