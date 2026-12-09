# Experimental Linux CLI kit

The CI artifact contains our **compiled Setup and Build tools**, not a complete AppImage or a new game engine. It contains no game, keys, firmware, recompiled game code, or Qt binaries. It uses a trusted official release you provide. Keep all generated game data private.

## Download and verify

Open a successful Linux low-spec tests run for this branch; download the artifact named ultimate-n100-experimental-linux-x86_64 (older runs: low-spec-cli-linux-x86_64). Unzip the GitHub artifact wrapper, then from that folder:

~~~sh
sha256sum -c SHA256SUMS
tar -xzf low-spec-cli-linux-x86_64.tar.gz
cd low-spec-cli
sha256sum -c SHA256SUMS
cat BUILD_INFO.txt
~~~

The separate source tarball is the exact corresponding tracked source for the binaries. The executables are x86-64 Linux binaries built on Ubuntu 24.04 with Qt 6.7.3; this is not a portable standalone binary bundle. The recorded glibc floor and dependency checks determine whether they can start on your machine. A current Arch install is a candidate, not a certified target. An older Mint installation may need to compile the source locally.

## Before Setup: read-only hardware snapshot

In a kit that includes the new preflight subcommand, run:

~~~sh
python3 tools/low-spec-metrics.py preflight
~~~

This prints JSON with CPU model, current available RAM, swap usage, shortfall to the 2 GiB build gate, and free space on the default profile filesystem. It does not create a profile, read game files, or upload anything. To check a different destination, pass `--profile /path/to/profile`. A green gate is not a successful compile or boot: the 8 GiB base disk budget assumes a shared default filesystem and excludes any additional game-file copies, firmware and optional content. Do not lower the memory safety gate when the snapshot reports insufficient RAM.

## Official release bridge

Extract a trusted compatible official AppImage locally and use its squashfs-root folder. Do not replace its binaries or edit ENGINE_VERSION/module.json. Choose an absolute dedicated profile directory outside both trees. From inside the extracted kit:

~~~sh
APPDIR=/absolute/path/squashfs-root
PROFILE="$HOME/racing8-low-spec"
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" check
~~~

The check inspects our two CLI binaries' dynamic dependencies, not game/engine ABI. If system Qt is missing, try the explicitly opt-in official release library directory:

~~~sh
export KARTRECOMP_USE_RELEASE_LIBS=1
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" check
~~~

This uses the system dynamic loader's --library-path only for the fork's CLI. It does not export a new LD_LIBRARY_PATH into the engine or compiler. If the check fails or the original engine cannot start, do not force library compatibility: use a matching system Qt or build locally. Keep the same official release for Setup, verify and play.

On an auxiliary Linux PC with adequate RAM and disk, run Setup using private inputs (replace paths). For the optional x86-64-v3 example below, check that the destination PC supports the complete ISA level first. For older hardware, use `KARTRECOMP_TARGET_ARCH=x86-64` instead. See [the benchmark protocol](LOW_END_BENCHMARK_PLAN.md).

~~~sh
KARTRECOMP_TARGET_ARCH=x86-64-v3 bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" setup \
  --skip-pipeline-precompile \
  --base /path/base.nsp --update /path/update.nsp \
  --keys /path/prod.keys --firmware /path/firmware
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" verify
~~~

The merged upstream policy requires 2 GiB of available RAM (one compile worker at this threshold) and the mandatory static test boot. No JIT, skipped blocks, or changes to simulation speed. The script preserves original game inputs. Cross-device shader preparation remains separate: retain export files if local precompile needs them.

Transfer the private profile data/config to the destination PC and keep the same engine release; do not transfer GPU caches. Use the bridge with the new paths on that PC:

~~~sh
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" check
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" verify
bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" play
~~~

The play route delegates to the official AppRun play, with the selected XDG profile. It is not a direct Qt-free engine invocation. Configure FG off, normal game speed, and low graphics in the original launcher before comparisons. Read LOW_SPEC_EXPERIMENTS.md for matched direct-memory/PGO variants. The optional official library route and actual game boot remain untested on target hardware; a dependency check alone does not certify M1.

## Optional Intel ANV runtime experiment (historical N100 profile)

On Arch, install the normal Mesa Intel Vulkan driver and vulkaninfo (packages vulkan-intel and vulkan-tools), if missing. Do not change ICD selection or global driver settings. From the kit:

~~~sh
python3 tools/n100-anv-profile.py probe
python3 tools/n100-anv-profile.py candidate
~~~

The first command is a read-only Vulkan capability snapshot. It requires one Intel integrated hardware GPU listed first, Mesa ANV driver ID and API >=1.3; a secondary CPU software device is acceptable. This does not prove actual surface selection or presentation. Explicit driver/device selector environment variables cause refusal rather than silent override. The second command prints the candidate plan without launching.

In the launcher choose the existing Low spec (360p internal) preset: 720p output, FSR1, low handheld effects, FIFO, HDR and frame generation off, normal 100% simulation speed, no pinning or mods. Repeat with the 240p preset only as a separate graphics experiment. Check the dedicated profile's config/kartrecomp/launch.env for overlapping keys; launcher-file values can supersede inherited environment. Keep settings identical across A/B. Use the same official engine and private profile for both commands:

~~~sh
python3 tools/n100-anv-profile.py baseline -- bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" play
python3 tools/n100-anv-profile.py candidate -- bash tools/low-spec-use-release.sh "$APPDIR" "$PWD" "$PROFILE" play
~~~

The official engine only recognizes its existing upload/snapshot helper settings, not the new fork-only worker/batch limits. A rebuilt matching fork engine is required to exercise the full candidate. The tool does not change your game or overlay files, shader cache, Mesa flags, driver selection or the upload ring size; the original 512 MiB ring and fallback remain because the upstream code warns of lost first-frame draws if it is too small. Both variants clear the same inherited experimental switches and keep driver defaults, original texture time budget, frame-in-flight and submission policies. Candidate: one upload helper, one snapshot helper, two program/pipeline and texture workers, two offline precompile workers, four decoded items per batch. Offline worker limits apply only to precompile commands, not gameplay. Background predecode remains off (presence-sensitive). No FPS/RSS claim; compare warm/cold native frames, 1% lows, swap, GPU memory counters, overflow count and visual fidelity. Check actual engine logs for selected device; reject runs using software rendering.

For the final convenience wrapper and package status see [ULTIMATE_N100.md](ULTIMATE_N100.md).
