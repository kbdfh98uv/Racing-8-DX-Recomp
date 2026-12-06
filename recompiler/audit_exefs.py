#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Audit all private ExeFS modules without compiling or executing guest code."""
import argparse
from collections import Counter
import json
from pathlib import Path
from inspect_image import ImageError, LIMIT, parse, require
from cfg import discover, coverage_summary
from build_bundle import NAMES
from relocate import plan

def audit(exefs, max_instructions=2_000_000, check_relocations=False):
    exefs=Path(exefs)
    require(exefs.is_dir(),'expected ExeFS directory')
    require(max_instructions>0,'invalid instruction budget')
    require((exefs/'main').exists() or (exefs/'main').is_symlink(),'missing main NSO')
    images=[]; mapped_bytes=0; relocation_error=None
    modules=[]; totals=Counter(); opcodes=Counter(); unresolved=Counter(); words=Counter()
    for name in NAMES:
        path=exefs/name
        if not path.exists() and not path.is_symlink():continue
        try:
            require(path.is_file() and not path.is_symlink(),'invalid module file')
            require(path.stat().st_size<=LIMIT,'module too large')
            raw=path.read_bytes()
            import hashlib
            im=parse(raw)
            require(im.kind=='NSO0','expected NSO0')
            if check_relocations and relocation_error is None:
                mapped_bytes+=sum(s.memsz for s in im.segments)
                if mapped_bytes>LIMIT:
                    relocation_error='combined mapped images exceed limit';images.clear()
                else:images.append((name,im))
            graph=discover(im,max_instructions=max_instructions)
            coverage=coverage_summary(im,graph)
            bad_fallthrough=[e for e in graph['unresolved']
                             if e['target'] is not None and e['kind']=='fallthrough']
            modules.append(dict(name=name,status='blocked' if graph['unsupported'] or bad_fallthrough else 'analyzed',
                                input_sha256=hashlib.sha256(raw).hexdigest(),coverage=coverage,
                                unresolved_fallthrough=bad_fallthrough,
                                recovered_switches=graph['recovered_switches']))
            for key in ('executable_aligned_slots','decoded_slots','supported_decoded_slots',
                        'unsupported_decoded_slots','unclassified_slots'):
                totals[key]+=coverage[key]
            opcodes.update(coverage['opcode_counts']);unresolved.update(coverage['unresolved_counts'])
            words.update(f"0x{i['word']:08x}" for i in coverage['unsupported_locations'])
            del raw,im,graph
        except (OSError,ImageError) as exc:
            modules.append(dict(name=name,status='error',error=str(exc)))
    errors=sum(m['status']=='error' for m in modules)
    blocked=sum(m['status']=='blocked' for m in modules)
    report=dict(format='kart-exefs-audit-1',modules=modules,modules_analyzed=len(modules)-errors,
                modules_blocked=blocked,modules_error=errors,
                totals=dict(totals),opcode_counts=dict(opcodes),unresolved_counts=dict(unresolved),
                unsupported_word_counts=dict(words),coverage_complete=False,
                production_ready=False)
    if check_relocations:
        try:
            require(not errors,'relocation preflight requires all modules to parse and analyze')
            require(relocation_error is None,relocation_error)
            _,size,_,writes=plan(images)
            report['relocation_preflight']=dict(status='validated',mapped_bytes=size,writes=len(writes))
        except ImageError as exc:
            report['relocation_preflight']=dict(status='blocked',error=str(exc))
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',required=True,type=Path)
    p.add_argument('--max-instructions',type=int,default=2_000_000)
    p.add_argument('--relocations',action='store_true',help='also validate experimental cross-module relocation plan')
    a=p.parse_args()
    try:
        result=audit(a.exefs,a.max_instructions,a.relocations)
        print(json.dumps(result,sort_keys=True,indent=2))
        return 2 if result['modules_error'] else 1 if result['modules_blocked'] or result.get('relocation_preflight',{}).get('status')=='blocked' else 0
    except (OSError,ImageError) as exc:p.exit(2,f'audit: {exc}\n')

if __name__=='__main__':raise SystemExit(main())
