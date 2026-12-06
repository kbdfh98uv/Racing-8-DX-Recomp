#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase-8-only private NSO inventory; no CFG, compiler or runtime dependency."""
import argparse
from collections import Counter
import json
from pathlib import Path
from inspect_image import parse, require, LIMIT, ImageError

NAMES=('rtld','main',*(f'subsdk{i}' for i in range(10)),'sdk')
# Canonical full-word classes understood by the existing experimental relocator.
KNOWN_RELOCATIONS=frozenset((0,257,1025,1026,1027))

def inventory(exefs):
    root=Path(exefs)
    require(root.is_dir(),'expected ExeFS directory')
    require((root/'main').exists() or (root/'main').is_symlink(),'missing main NSO')
    modules=[]; totals=Counter(); kinds=Counter()
    for name in NAMES:
        path=root/name
        if not path.exists() and not path.is_symlink():continue
        try:
            require(path.is_file() and not path.is_symlink(),'invalid module file')
            require(path.stat().st_size<=LIMIT,'module too large')
            im=parse(path.read_bytes())
            require(im.kind=='NSO0','expected NSO0')
            types=Counter(r['type'] for r in im.relocations)
            unknown=sorted(set(types)-KNOWN_RELOCATIONS)
            counts=dict(segments=len(im.segments),mapped_bytes=sum(s.memsz for s in im.segments),
                        symbols=len(im.symbols),defined_symbols=sum(s['defined'] for s in im.symbols),
                        imports=sum(bool(s['name']) and not s['defined'] for s in im.symbols),
                        relocations=len(im.relocations),dynamic_tags=len(im.dynamic))
            modules.append(dict(name=name,status='unsupported' if unknown else 'parsed',
                                counts=counts,relocation_types=dict(types),unsupported_types=unknown))
            totals.update(counts);kinds.update(types)
            del im
        except (ImageError,OSError) as exc:
            # Avoid exposing absolute paths when sharing aggregate metadata.
            modules.append(dict(name=name,status='error',error=str(exc) if isinstance(exc,ImageError) else 'module read failed'))
    errors=sum(m['status']=='error' for m in modules)
    unsupported=sum(m['status']=='unsupported' for m in modules)
    return dict(format='kart-phase8-inventory-1',modules=modules,totals=dict(totals),
                relocation_types=dict(kinds),modules_parsed=len(modules)-errors,
                modules_error=errors,modules_unsupported=unsupported,
                metadata_supported=not errors and not unsupported,
                production_ready=False)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',type=Path,required=True)
    a=p.parse_args()
    try:
        result=inventory(a.exefs)
        print(json.dumps(result,sort_keys=True,indent=2))
        return 2 if result['modules_error'] else 1 if result['modules_unsupported'] else 0
    except (OSError,ImageError) as exc:p.exit(2,f'inspect ExeFS: {exc}\n')

if __name__=='__main__':raise SystemExit(main())
