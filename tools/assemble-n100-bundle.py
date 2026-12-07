#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Combine two already validated, extracted CI artifacts without changing inputs."""
import argparse
import hashlib
import re
import shutil
import tempfile
from pathlib import Path

def digest(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for data in iter(lambda:f.read(1024*1024),b''):h.update(data)
    return h.hexdigest()

def verified(root, required):
    if not root.is_dir() or root.is_symlink():raise ValueError('invalid artifact root')
    for p in root.rglob('*'):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):raise ValueError('unsupported artifact entry')
    seen=set()
    for line in (root/'SHA256SUMS').read_text().splitlines():
        m=re.fullmatch(r'([0-9a-f]{64})  (.+)',line)
        if not m:raise ValueError('invalid checksum line')
        name=m[2].removeprefix('./')
        parts=name.split('/')
        if any(x in ('','.','..') for x in parts) or name in seen:raise ValueError('invalid checksum path')
        p=root/name
        if not p.is_file() or digest(p)!=m[1]:raise ValueError('checksum mismatch: '+name)
        seen.add(name)
    if not required<=seen:raise ValueError('incomplete artifact checksums')
    return seen

def field(p,k):
    values=[x.split('=',1)[1] for x in p.read_text().splitlines() if x.startswith(k+'=')]
    if len(values)!=1:raise ValueError('missing or duplicate '+k)
    return values[0]

def assemble(cli,engine,out):
    cli=cli.resolve(strict=True);engine=engine.resolve(strict=True);out=out.absolute()
    if out.exists() or out.is_symlink():raise ValueError('output must not exist')
    if any(root==out.resolve() or root in out.resolve().parents for root in (cli,engine)):
        raise ValueError('output must be outside inputs')
    c=verified(cli,{'app/kartrecomp-setup','app/kartrecomp-build','tools/ultimate-n100.sh','ENGINE_PATCHSET.txt','BUILD_INFO.txt'})
    e=verified(engine,{'mk8d-engine','kartrecomp-export','ENGINE_VERSION','ENGINE_SOURCE_SHA256','SOURCE_COMMIT'})
    if {p.relative_to(cli).as_posix() for p in cli.rglob('*') if p.is_file()} != c|{'SHA256SUMS'}:
        raise ValueError('unexpected CLI files')
    allowed={'LICENSE','LEGAL.md','engine-dependencies.txt','exporter-dependencies.txt'}
    if {p.relative_to(engine).as_posix() for p in engine.rglob('*') if p.is_file()}-e-{'SHA256SUMS'}-allowed:
        raise ValueError('unexpected engine files')
    if e!={'mk8d-engine','kartrecomp-export','ENGINE_VERSION','ENGINE_SOURCE_SHA256','SOURCE_COMMIT'}:
        raise ValueError('unexpected engine manifest')
    identity=field(cli/'ENGINE_PATCHSET.txt','candidate_source_sha256')
    stamp=field(cli/'ENGINE_PATCHSET.txt','candidate_patch_stamp')
    commit=field(cli/'BUILD_INFO.txt','commit')
    engine_commit=(engine/'SOURCE_COMMIT').read_text().strip()
    if not re.fullmatch(r'[0-9a-f]{64}',identity) or (engine/'ENGINE_SOURCE_SHA256').read_text().strip()!=identity:
        raise ValueError('engine source mismatch')
    if not re.fullmatch(r'[0-9a-f]{10}-abi6',stamp) or (engine/'ENGINE_VERSION').read_text().strip()!=stamp:
        raise ValueError('ABI stamp mismatch')
    if not all(re.fullmatch(r'[0-9a-f]{40}',v) for v in (commit,engine_commit)):
        raise ValueError('invalid commit')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        stage=Path(td)/'bundle';stage.mkdir()
        shutil.copytree(cli,stage/'cli')
        shutil.copytree(engine,stage/'engine')
        for p in (stage/'cli/app/kartrecomp-setup',stage/'cli/app/kartrecomp-build',stage/'engine/mk8d-engine',stage/'engine/kartrecomp-export'):
            p.chmod(p.stat().st_mode|0o111)
        (stage/'run.sh').write_text('#!/usr/bin/env bash\nset -euo pipefail\nhere="$(cd "$(dirname "$0")" && pwd)"\nexport KARTRECOMP_VALIDATED_ENGINE_DIR="$here/engine"\nexec bash "$here/cli/tools/ultimate-n100.sh" "$@"\n')
        (stage/'run.sh').chmod(0o755)
        (stage/'BUNDLE_INFO.txt').write_text(f'cli_commit={commit}\nengine_commit={engine_commit}\nengine_source={identity}\nengine_stamp={stamp}\n')
        (stage/'README.txt').write_text('Requires trusted matching official extracted AppDir for compiler and data; no game or toolchain bundled.\nUse ./run.sh check APPDIR PROFILE, then setup, verify, and play-direct. See cli/docs/ULTIMATE_N100.md.\nVerify SHA256SUMS before running. Synthetic validation does not certify game or N100 performance.\n')
        files=sorted(p for p in stage.rglob('*') if p.is_file())
        (stage/'SHA256SUMS').write_text(''.join(f'{digest(p)}  {p.relative_to(stage).as_posix()}\n' for p in files))
        stage.rename(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('cli',type=Path);p.add_argument('engine',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args()
    try:assemble(a.cli,a.engine,a.out)
    except (OSError,ValueError) as e:p.exit(2,f'{e}\n')
