# SPDX-License-Identifier: GPL-3.0-or-later
"""Production manifest schema preview; never publish the engine acceptance stamp."""
import json
import re
from pathlib import Path
from build_bundle import NAMES
from inspect_image import require

UPDATES=('3.0.4','4.0.1')
EXTENSIONS=('.so','.dll')

def ordered_names(names):
    names=tuple(names)
    require('main' in names and names==tuple(n for n in NAMES if n in names),
            'invalid ordered NSO inventory')
    return names

def render_manifest(engine_version,update,expected,built):
    require(isinstance(engine_version,str) and
            re.fullmatch(r'[A-Za-z0-9._-]{1,128}',engine_version) is not None,
            'invalid engine version')
    require(update in UPDATES,'unsupported update')
    expected=ordered_names(expected)
    built=ordered_names(built)
    require(built==expected,'native module inventory differs from expected content')
    return (json.dumps(dict(engineVersion=engine_version,update=update,
                            modules=['image' if n=='main' else n for n in expected]),
                       sort_keys=True,indent=2,ensure_ascii=True)+'\n').encode('ascii')

def preview(root,engine_version,update,expected,extension):
    """Expected names must come from the caller's authoritative content metadata.
    Checks exact file inventory only; it does not authenticate/load native code.
    """
    root=Path(root)
    require(root.is_dir() and not root.is_symlink(),'invalid candidate directory')
    require(extension in EXTENSIONS,'invalid native extension')
    names=ordered_names(expected)
    payload=render_manifest(engine_version,update,names,names)
    files={'recompiled_'+('image' if n=='main' else n)+extension for n in names}
    found=set()
    for path in root.iterdir():
        lower=path.name.lower()
        if not lower.startswith('recompiled_') or not lower.endswith(EXTENSIONS):continue
        require(path.name in files and path.is_file() and not path.is_symlink(),
                'unexpected or invalid native module: '+path.name)
        found.add(path.name)
    require(found==files,'missing native module')
    # Exclusive create, no overwrite or promotion to accepted/pending manifest.
    # Neither engine path recognizes this filename.
    path=root/'module.candidate.json'
    with path.open('xb') as stream:
        stream.write(payload)
    return path
