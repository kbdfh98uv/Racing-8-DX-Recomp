#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
# Exercise the exact header that the integration patch adds to the engine.
git -C "$tmp" apply --include=src/frontend_common/kart_native_library.h "$root/patches/suyu/0021-transactional-native-module-lifetime.patch"
header="$tmp/src/frontend_common"
test -s "$header/kart_native_library.h"
cc -std=c11 -Wall -Wextra -Werror -shared -fPIC "$root/tests/native_library_fixture.c" -o "$tmp/module.so"
g++ -std=c++20 -Wall -Wextra -Werror -O2 -I"$header" "$root/tests/test_native_library.cpp" -ldl -o "$tmp/gcc"
"$tmp/gcc" "$tmp/module.so" "$tmp/events-gcc"
clang++ -std=c++20 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -I"$header" "$root/tests/test_native_library.cpp" -ldl -o "$tmp/clang"
"$tmp/clang" "$tmp/module.so" "$tmp/events-clang"
