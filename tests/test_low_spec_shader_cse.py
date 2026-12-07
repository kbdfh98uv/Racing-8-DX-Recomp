#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Apply the exact translator patch and compile its bounded CSE helper."""
import os
from pathlib import Path
import subprocess
import tempfile
ROOT = Path(__file__).resolve().parents[1]
path = 'src/core/nvn_host/shader_translate.cpp'
patches = ROOT / 'patches/suyu'
original = (patches / '0002-host-hooks-and-nvn-trace.patch').read_text()
start = original.index(f'diff --git a/{path} b/{path}\n')
end = original.index('\ndiff --git ', start + 1)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    base = root / 'base.patch'
    base.write_text(original[start:end] + '\n')
    for patch in (base, patches / '0046-low-spec-shader-cse.patch'):
        subprocess.run(['git', 'apply', '--check', str(patch)], cwd=root, check=True)
        subprocess.run(['git', 'apply', str(patch)], cwd=root, check=True)
    source = (root / path).read_text()
    assert source.count('= EmitN100Spirv(') == 3
    assert source.count('Shader::Backend::SPIRV::EmitSPIRV(') == 1
    binary = root / 'shader_cse_test'
    subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                    '-I', str(root / 'src'), str(ROOT / 'tests/shader_cse_fixture.cpp'), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=120)
