#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Actual compiled CLI execve test, no game data or real engine.
set -euo pipefail
cli="$(realpath -e "$1")"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
unset RECOMPLAUNCHER_DATA KARTRECOMP_DECRYPTED KARTRECOMP_ROMFS_DIR
export XDG_DATA_HOME="$tmp/data" XDG_CONFIG_HOME="$tmp/config" XDG_CACHE_HOME="$tmp/cache"
export KARTRECOMP_ENGINE="$tmp/fork engine/mk8d-engine"
export KARTRECOMP_EXPORTER="$tmp/fork engine/kartrecomp-export"
export KARTRECOMP_NATIVE_TEX_BATCH=4
root="$XDG_DATA_HOME/kartrecomp"
mkdir -p "$root/module" "$root/content" "$XDG_CONFIG_HOME/kartrecomp" "$(dirname "$KARTRECOMP_ENGINE")"
printf '1234567890-abi6\n' > "$(dirname "$KARTRECOMP_ENGINE")/ENGINE_VERSION"
cat > "$KARTRECOMP_ENGINE" <<'SH'
#!/bin/bash
set -eu
[[ "$PWD" == "$(dirname "$KARTRECOMP_ENGINE")" ]]
[[ "$KARTRECOMP_APP_NAME" == kartrecomp ]]
[[ "$KARTRECOMP_NATIVE_TEX_BATCH" == 4 ]]
[[ "$#" == 6 ]]
[[ "$1" == --module-dir && "$2" == "$XDG_DATA_HOME/kartrecomp/module" ]]
[[ "$3" == --content-base && "$4" == "$XDG_DATA_HOME/kartrecomp/content/base.nsp" ]]
[[ "$5" == --content-update && "$6" == "$XDG_DATA_HOME/kartrecomp/content/update-3.0.4.nsp" ]]
printf '%s\n' "$$" > "$XDG_DATA_HOME/engine.pid"
exit 23
SH
chmod +x "$KARTRECOMP_ENGINE"
if "$cli" play-direct; then echo 'missing build accepted' >&2; exit 1; fi
touch "$root/module/recompiled_image.so"
printf '{"engineVersion":"wrong"}\n' > "$root/module/module.json"
if "$cli" play-direct; then echo 'wrong stamp accepted' >&2; exit 1; fi
printf '{"engineVersion":"1234567890-abi6"}\n' > "$root/module/module.json"
"$cli" play-direct &
pid=$!
rc=0
wait "$pid" || rc=$?
[[ "$rc" == 23 && "$(cat "$XDG_DATA_HOME/engine.pid")" == "$pid" ]]
rm "$XDG_DATA_HOME/engine.pid"
printf 'XDG_DATA_HOME=/wrong\n' > "$XDG_CONFIG_HOME/kartrecomp/launch.env"
if "$cli" play-direct; then echo 'profile override accepted' >&2; exit 1; fi
[[ ! -e "$XDG_DATA_HOME/engine.pid" ]]
echo 'Direct engine CLI execve PASS'
