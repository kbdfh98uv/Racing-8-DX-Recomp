#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/cases"
# Apply just the header's new-file hunk from the integration patch.
git -C "$tmp" apply --include=src/frontend_common/kart_module_manifest.h "$root/patches/suyu/0022-strict-module-manifest.patch"
git -C "$tmp" apply --include=src/frontend_common/kart_module_manifest.h "$root/patches/suyu/0024-strict-module-inventory.patch"
header="$tmp/src/frontend_common"
test -s "$header/kart_module_manifest.h"
g++ -std=c++20 -Wall -Wextra -Werror -O2 -I"$header" "$root/tests/test_module_manifest.cpp" -o "$tmp/gcc"
"$tmp/gcc" "$tmp/cases"
clang++ -std=c++20 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -I"$header" "$root/tests/test_module_manifest.cpp" -o "$tmp/clang"
"$tmp/clang" "$tmp/cases"
mkdir -p "$tmp/inventory-gcc" "$tmp/inventory-clang"
g++ -std=c++20 -Wall -Wextra -Werror -O2 -I"$header" "$root/tests/test_module_inventory.cpp" -o "$tmp/inventory-gcc-bin"
"$tmp/inventory-gcc-bin" "$tmp/inventory-gcc"
clang++ -std=c++20 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined -I"$header" "$root/tests/test_module_inventory.cpp" -o "$tmp/inventory-clang-bin"
"$tmp/inventory-clang-bin" "$tmp/inventory-clang"
