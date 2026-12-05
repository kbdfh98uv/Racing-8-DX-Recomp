#!/usr/bin/env bash
# Builds and runs kart_runtime's tests on their own (no emulator, no CMake): proof that the runtime stands alone.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="${1:-$(mktemp -d)}"
for t in "$here"/test_*.cpp; do
  n="$(basename "$t" .cpp)"
  "${CXX:-g++}" -std=c++20 -O2 -Wall -Wextra -Werror -pthread ${CXXFLAGS:-} "$t" -o "$out/$n"
  "$out/$n"
done
