#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Content identity of authored engine inputs, separate from module ABI."""
import argparse
import hashlib
from pathlib import Path

def fingerprint(root):
    root=Path(root)
    patches=list(root.glob('patches/suyu/*.patch'))
    runtime=root/'runtime/kart_runtime'
    paths=[*patches,*(p for p in runtime.rglob('*') if p.is_file() and '__pycache__' not in p.parts),
           root/'packaging/windows/fetch-fork.sh',
           root/'packaging/build-engine.sh',
           root/'packaging/engine_source_id.py',
           root/'.github/workflows/linux-low-spec-engine.yml']
    if not patches or not runtime.is_dir():
        raise ValueError('engine inputs missing')
    h=hashlib.sha256(b'kart-engine-source-v1\0')
    for p in sorted(paths,key=lambda p:p.relative_to(root).as_posix()):
        if p.is_symlink() or not p.is_file():raise ValueError(f'invalid engine input: {p}')
        name=p.relative_to(root).as_posix().encode()
        data=hashlib.sha256()
        with p.open('rb') as f:
            for block in iter(lambda:f.read(1024*1024),b''):data.update(block)
        h.update(len(name).to_bytes(4,'big'));h.update(name);h.update(data.digest())
    return h.hexdigest()

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parent.parent)
    print(fingerprint(p.parse_args().root))
