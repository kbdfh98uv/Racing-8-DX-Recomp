#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Package only our CLI executables, no engine, Qt libraries, compiler, or game files.
set -euo pipefail
[[ $# == 2 ]] || { echo "usage: bash tools/package-low-spec-cli.sh BUILD_DIR OUT_DIR" >&2; exit 2; }
here="$(cd "$(dirname "$0")/.." && pwd)"
build="$(realpath -e "$1")"
out="$(realpath -m "$2")"
commit="$(git -C "$here" rev-parse HEAD)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
stage="$tmp/low-spec-cli"
mkdir -p "$stage/app" "$stage/tools" "$stage/docs" "$out"
for name in kartrecomp-setup kartrecomp-build; do
  install -m 755 "$build/app/$name" "$stage/app/$name"
  report="$(ldd "$stage/app/$name" 2>&1)"
  [[ "$report" != *"not found"* ]] || { echo "$report" >&2; exit 1; }
  printf '%s\n' "$report" > "$stage/$name-build-host-dependencies.txt"
done
install -m 755 "$here/tools/low-spec-use-release.sh" "$here/tools/low-spec-metrics.py" "$here/tools/n100-anv-profile.py" "$here/tools/ultimate-n100.sh" "$here/tools/n100-graphics-preset.py" "$stage/tools/"
cp "$here/docs/LOW_SPEC_EXPERIMENTS.md" "$here/docs/LOW_SPEC_BACKLOG.md" "$here/docs/LOW_SPEC_CLI.md" "$here/docs/ULTIMATE_N100.md" "$stage/docs/"
cp "$here/LICENSE" "$here/LEGAL.md" "$stage/"
{
  printf 'commit=%s\n' "$commit"
  printf 'source=https://github.com/kbdfh98uv/Racing-8-DX-Recomp/tree/%s\n' "$commit"
  printf 'build_arch=%s\n' "$(uname -m)"
  printf 'build_host_glibc=%s\n' "$(getconf GNU_LIBC_VERSION)"
  bash "$here/packaging/glibc-floor.sh" "$stage"
} > "$stage/BUILD_INFO.txt"
# Record the exact intended engine patchset separately from the official engine stamp.
{
  printf 'engine_binary_included=no\nengine_status=external_engine_required_pending_full_validation\n'
  printf 'pinned_engine_source=5949cab3ba93233ddd1c319bfc6f010f6cfa910a\n'
  printf 'candidate_patch_stamp=%s-abi6\n' "$(cat "$here"/patches/suyu/*.patch | sha256sum | cut -c1-10)"
  printf 'candidate_source_sha256=%s\n' "$(python3 "$here/packaging/engine_source_id.py")"
  (cd "$here" && sha256sum patches/suyu/*.patch)
} > "$stage/ENGINE_PATCHSET.txt"
# The complete exact corresponding source is published with the archive.
git -C "$here" archive --format=tar.gz --prefix=low-spec-source/ "$commit" > "$out/low-spec-source.tar.gz"
(cd "$stage" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
tar -C "$tmp" -czf "$out/low-spec-cli-linux-x86_64.tar.gz" low-spec-cli
(cd "$out" && sha256sum low-spec-cli-linux-x86_64.tar.gz low-spec-source.tar.gz > SHA256SUMS)
# Extract and smoke-test the actual packaged executables with no private input.
mkdir "$tmp/smoke"
tar -C "$tmp/smoke" -xzf "$out/low-spec-cli-linux-x86_64.tar.gz"
cd "$tmp/smoke/low-spec-cli"
sha256sum -c SHA256SUMS
set +e
./app/kartrecomp-setup > "$tmp/setup-help" 2>&1
setup_rc=$?
./app/kartrecomp-build > "$tmp/build-help" 2>&1
build_rc=$?
set -e
[[ "$setup_rc" == 1 && "$build_rc" == 2 ]]
grep -q 'usage: kartrecomp-setup' "$tmp/setup-help"
grep -q 'usage: kartrecomp-build' "$tmp/build-help"
bash tools/ultimate-n100.sh --help > "$tmp/ultimate-help"
grep -q "NOT a rebuilt engine" "$tmp/ultimate-help"
echo "CLI archive smoke PASS"
