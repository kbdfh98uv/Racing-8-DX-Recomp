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

def manifest_entries(root, required):
    if not root.is_dir() or root.is_symlink():raise ValueError('invalid artifact root')
    for p in root.rglob('*'):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):raise ValueError('unsupported artifact entry')
    seen={}
    for line in (root/'SHA256SUMS').read_text().splitlines():
        m=re.fullmatch(r'([0-9a-f]{64})  (.+)',line)
        if not m:raise ValueError('invalid checksum line')
        name=m[2].removeprefix('./')
        parts=name.split('/')
        if any(x in ('','.','..') for x in parts) or name in seen:raise ValueError('invalid checksum path')
        p=root/name
        if not p.is_file():raise ValueError('missing artifact file: '+name)
        seen[name]=m[1]
    if not required<=seen.keys():raise ValueError('incomplete artifact checksums')
    return seen

def verified(root, required):
    expected=manifest_entries(root,required)
    for name,want in expected.items():
        if digest(root/name)!=want:raise ValueError('checksum mismatch: '+name)
    return set(expected)

def field(p,k):
    values=[x.split('=',1)[1] for x in p.read_text().splitlines() if x.startswith(k+'=')]
    if len(values)!=1:raise ValueError('missing or duplicate '+k)
    return values[0]

LEGACY_WRAPPER = 'tools/ultimate-n100.sh'
RELEASE_BRIDGE = 'tools/low-spec-use-release.sh'

RUN_HEADER = """#!/usr/bin/env bash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
export KARTRECOMP_VALIDATED_ENGINE_DIR="$here/engine"
"""
BRIDGE_RUN = r"""usage() { printf '%s\n' 'Usage: ./run.sh {check|setup|verify|play-direct} APPDIR PROFILE [setup options]'; }
if [[ ${1:-} == --help ]]; then usage; exit 0; fi
if [[ $# -lt 3 ]]; then usage >&2; exit 2; fi
mode="$1"; app="$2"; profile="$3"; shift 3
case "$mode" in
    check|setup|verify|play-direct) ;;
    *) usage >&2; exit 2 ;;
esac
exec bash "$here/cli/tools/low-spec-use-release.sh" "$app" "$here/cli" "$profile" "$mode" "$@"
"""

def assemble(cli,engine,out):
    cli=cli.resolve(strict=True);engine=engine.resolve(strict=True);out=out.absolute()
    if out.exists() or out.is_symlink():raise ValueError('output must not exist')
    if any(root==out.resolve() or root in out.resolve().parents for root in (cli,engine)):
        raise ValueError('output must be outside inputs')
    c=manifest_entries(cli,{'app/kartrecomp-setup','app/kartrecomp-build','ENGINE_PATCHSET.txt','BUILD_INFO.txt'})
    if not {LEGACY_WRAPPER, RELEASE_BRIDGE} & c.keys():
        raise ValueError('missing checksummed CLI launch script')
    e=manifest_entries(engine,{'mk8d-engine','kartrecomp-export','ENGINE_VERSION','ENGINE_SOURCE_SHA256','SOURCE_COMMIT'})
    if {p.relative_to(cli).as_posix() for p in cli.rglob('*') if p.is_file()} != c.keys()|{'SHA256SUMS'}:
        raise ValueError('unexpected CLI files')
    allowed={'LICENSE','LEGAL.md','engine-dependencies.txt','exporter-dependencies.txt'}
    if {p.relative_to(engine).as_posix() for p in engine.rglob('*') if p.is_file()}-e.keys()-{'SHA256SUMS'}-allowed:
        raise ValueError('unexpected engine files')
    if e.keys()!={'mk8d-engine','kartrecomp-export','ENGINE_VERSION','ENGINE_SOURCE_SHA256','SOURCE_COMMIT'}:
        raise ValueError('unexpected engine manifest')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as td:
        stage=Path(td)/'bundle';stage.mkdir()
        staged_cli=stage/'cli';staged_engine=stage/'engine'
        shutil.copytree(cli,staged_cli)
        shutil.copytree(engine,staged_engine)
        # Hash each staged input once. Verify the bytes being published, then
        # reuse those digests in the outer manifest instead of rereading inputs.
        hashes={}
        for staged,expected in ((staged_cli,c),(staged_engine,e)):
            if manifest_entries(staged,set(expected))!=expected:
                raise ValueError('artifact manifest changed during assembly')
            files=sorted(p for p in staged.rglob('*') if p.is_file())
            names={p.relative_to(staged).as_posix() for p in files}
            permitted=set(expected)|{'SHA256SUMS'}|(allowed if staged==staged_engine else set())
            if not names<=permitted:raise ValueError('unexpected staged files')
            for p in files:
                name=p.relative_to(staged).as_posix()
                actual=digest(p)
                if name in expected and expected[name]!=actual:
                    raise ValueError('checksum mismatch: '+name)
                hashes[p.relative_to(stage).as_posix()]=actual
        identity=field(staged_cli/'ENGINE_PATCHSET.txt','candidate_source_sha256')
        stamp=field(staged_cli/'ENGINE_PATCHSET.txt','candidate_patch_stamp')
        commit=field(staged_cli/'BUILD_INFO.txt','commit')
        engine_commit=(staged_engine/'SOURCE_COMMIT').read_text().strip()
        if not re.fullmatch(r'[0-9a-f]{64}',identity) or (staged_engine/'ENGINE_SOURCE_SHA256').read_text().strip()!=identity:
            raise ValueError('engine source mismatch')
        if not re.fullmatch(r'[0-9a-f]{10}-abi6',stamp) or (staged_engine/'ENGINE_VERSION').read_text().strip()!=stamp:
            raise ValueError('ABI stamp mismatch')
        if not all(re.fullmatch(r'[0-9a-f]{40}',v) for v in (commit,engine_commit)):
            raise ValueError('invalid commit')
        for p in (stage/'cli/app/kartrecomp-setup',stage/'cli/app/kartrecomp-build',stage/'engine/mk8d-engine',stage/'engine/kartrecomp-export'):
            p.chmod(p.stat().st_mode|0o111)
        legacy = LEGACY_WRAPPER in c
        launch = 'exec bash "$here/cli/tools/ultimate-n100.sh" "$@"\n' if legacy else BRIDGE_RUN
        (stage/'run.sh').write_text(RUN_HEADER+launch)
        (stage/'run.sh').chmod(0o755)
        (stage/'BUNDLE_INFO.txt').write_text(f'cli_commit={commit}\nengine_commit={engine_commit}\nengine_source={identity}\nengine_stamp={stamp}\n')
        guide = 'cli/docs/ULTIMATE_N100.md' if legacy and 'docs/ULTIMATE_N100.md' in c else 'cli/docs/LOW_SPEC_CLI.md'
        guide_note = f' See {guide} for setup requirements.' if guide.removeprefix('cli/') in c else ''
        (stage/'README.txt').write_text('Requires trusted matching official extracted AppDir for compiler and data; no game or toolchain bundled.\n'
                                        f'Use ./run.sh check APPDIR PROFILE, then setup, verify, and play-direct.{guide_note}\n'
                                        'Verify SHA256SUMS before running. Synthetic validation does not certify gameplay or performance.\n')
        for name in ('run.sh','BUNDLE_INFO.txt','README.txt'):
            hashes[name]=digest(stage/name)
        (stage/'SHA256SUMS').write_text(''.join(f'{hashes[name]}  {name}\n' for name in sorted(hashes)))
        stage.rename(out)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('cli',type=Path);p.add_argument('engine',type=Path);p.add_argument('out',type=Path)
    a=p.parse_args()
    try:assemble(a.cli,a.engine,a.out)
    except (OSError,ValueError) as e:p.exit(2,f'{e}\n')
