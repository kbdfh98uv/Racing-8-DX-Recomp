#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Real engine preflight only; no guest execution or proprietary game data.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
bin="${KARTRECOMP_ENGINE_BIN:?set engine binary path}"
version="${ENGINE_VERSION:?set engine version}"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
unset KARTRECOMP_MODULE_DIR KARTRECOMP_VERIFY_BOOT KARTRECOMP_PRECOMPILE KARTRECOMP_SYSARCHIVE_EXTRACT
export KART_PREFLIGHT_EVENTS="$tmp/events"
build() {
    local dir="$1" module="$2"; shift 2
    mkdir -p "$dir"
    printf '{"engineVersion":"%s","update":"4.0.1","modules":["image"]}\n' "$version" > "$dir/module.json"
    clang -std=c11 -Wall -Wextra -Werror -shared -fPIC -fvisibility=hidden "$@" \
        "$root/tests/native_preflight_fixture.c" -o "$dir/recompiled_$module.so"
}
check() {
    local expected="$1" dir="$2" expected_events="$3"; shift 3
    rm -f "$KART_PREFLIGHT_EVENTS"
    local rc=0 out
    out=$(timeout 30 "$bin" --module-dir "$dir" --help "$@" 2>&1) || rc=$?
    if [[ "$rc" != "$expected" || "$(cat "$KART_PREFLIGHT_EVENTS" 2>/dev/null || true)" != "$expected_events" ]]; then
        printf 'FAIL %s: exit=%s expected=%s events=%s expected=%s\n%s\n' "$dir" "$rc" "$expected" "$(cat "$KART_PREFLIGHT_EVENTS" 2>/dev/null || true)" "$expected_events" "$out"
        exit 1
    fi
    printf 'PASS %s: exit %s, lifecycle %s\n' "$(basename "$dir")" "$rc" "$expected_events"
}
build "$tmp/valid" image
check 0 "$tmp/valid" LU
build "$tmp/abi5" image -DABI=5
check 4 "$tmp/abi5" LU
build "$tmp/missing-base" image -DOMIT_BASE
check 4 "$tmp/missing-base" LU
build "$tmp/missing-features" image -DOMIT_FEATURES
check 4 "$tmp/missing-features" LU
build "$tmp/unknown-feature" image -DFEATURES=0x80000001u
check 4 "$tmp/unknown-feature" LU
build "$tmp/fm-refuse" image -DFM_RESULT=0
check 4 "$tmp/fm-refuse" LU
build "$tmp/missing-gg1" image -DFEATURES=3
check 4 "$tmp/missing-gg1" LU
build "$tmp/missing-fpx1" image -DFEATURES=5
check 4 "$tmp/missing-fpx1" LU
build "$tmp/missing-dm1" image -DFEATURES=9
check 4 "$tmp/missing-dm1" LU
build "$tmp/missing-gw1" image -DFEATURES=17
check 4 "$tmp/missing-gw1" LU
build "$tmp/missing-counter" image -DFEATURES=33
check 4 "$tmp/missing-counter" LU
build "$tmp/refused-counter" image -DFEATURES=33 -DEXPORT_COUNTER=2
check 4 "$tmp/refused-counter" LCU
build "$tmp/bound-counter" image -DFEATURES=33 -DEXPORT_COUNTER=1
check 0 "$tmp/bound-counter" LCU
build "$tmp/missing-cache-type" image -DFEATURES=65
check 4 "$tmp/missing-cache-type" LU
build "$tmp/refused-cache-type" image -DFEATURES=65 -DEXPORT_CACHE_GEOMETRY=2
check 4 "$tmp/refused-cache-type" LGU
build "$tmp/bound-cache-type" image -DFEATURES=65 -DEXPORT_CACHE_GEOMETRY=1
check 0 "$tmp/bound-cache-type" LGU
build "$tmp/bound-counter-and-cache" image -DFEATURES=97 -DEXPORT_COUNTER=1 -DEXPORT_CACHE_GEOMETRY=1
check 0 "$tmp/bound-counter-and-cache" LCGU
# SE1 is an explicit negotiated contract and cannot bypass GG1.
build "$tmp/missing-system-events" image -DFEATURES=131
check 4 "$tmp/missing-system-events" LU
build "$tmp/system-events-without-gg1" image -DFEATURES=129 -DEXPORT_SYSTEM_EVENTS=1
check 4 "$tmp/system-events-without-gg1" LU
build "$tmp/refused-system-events" image -DFEATURES=131 -DEXPORT_SYSTEM_EVENTS=2
check 4 "$tmp/refused-system-events" LEU
build "$tmp/system-events-incomplete-gg1" image -DFEATURES=131 -DEXPORT_SYSTEM_EVENTS=1
check 4 "$tmp/system-events-incomplete-gg1" LEU

build "$tmp/rollback" rtld
build "$tmp/rollback" image -DABI=5
printf '{"engineVersion":"%s","update":"4.0.1","modules":["rtld","image"]}\n' "$version" > "$tmp/rollback/module.json"
check 4 "$tmp/rollback" LLUU
build "$tmp/two-valid" rtld
build "$tmp/two-valid" image
printf '{"engineVersion":"%s","update":"4.0.1","modules":["rtld","image"]}\n' "$version" > "$tmp/two-valid/module.json"
check 0 "$tmp/two-valid" LLUU
# No loading at all before manifest is accepted.
build "$tmp/bad-manifest" image
printf '{"engineVersion":"wrong","update":"4.0.1","modules":["image"]}\n' > "$tmp/bad-manifest/module.json"
check 4 "$tmp/bad-manifest" ''
build "$tmp/missing-library" image
printf '{"engineVersion":"%s","update":"4.0.1","modules":["image","sdk"]}\n' "$version" > "$tmp/missing-library/module.json"
check 4 "$tmp/missing-library" ''
build "$tmp/extra-library" sdk
build "$tmp/extra-library" image
check 4 "$tmp/extra-library" ''
echo 'PASS: 26 real-engine preflight scenarios (no game execution)'
