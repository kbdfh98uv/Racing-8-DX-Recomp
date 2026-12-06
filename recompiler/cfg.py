#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative, deterministic reachable instruction graph and block discovery."""
import argparse
from collections import deque
from dataclasses import asdict
import json
import struct
from pathlib import Path
from inspect_image import parse, ImageError, require, LIMIT
from aarch64 import decode, MASK

def discover(image, max_instructions=2_000_000, extra_roots=()):
    require(max_instructions>0,'invalid instruction budget')
    executable=[s for s in image.segments if 'x' in s.flags]
    def executable_pc(pc):
        return pc%4==0 and any(s.va<=pc and pc+4<=s.va+len(s.data) for s in executable)
    roots=set(image.report()['function_entries']) | set(extra_roots)
    queue=deque(sorted(roots))
    functions=set(roots); leaders=set(roots); seen={}; edges={}; unresolved=[]
    def add(src,dst,kind):
        if dst is None or not executable_pc(dst):
            unresolved.append(dict(pc=src,target=dst,kind=kind))
            return
        edges[src].append(dict(target=dst,kind=kind))
        queue.append(dst)
        if kind!='fallthrough':leaders.add(dst)
        if kind=='call':functions.add(dst)
    while queue:
        pc=queue.popleft()
        if pc in seen:continue
        require(len(seen)<max_instructions,'CFG instruction budget exhausted')
        require(executable_pc(pc),f'invalid executable root {pc:#x}')
        word,=struct.unpack('<I',image.read(pc,4))
        ins=decode(word,pc); seen[pc]=dict(word=word,**asdict(ins));edges[pc]=[]
        after=(pc+4)&MASK
        if ins.flow in ('branch','conditional','call'):
            add(pc,ins.target,'call' if ins.flow=='call' else 'branch')
        if ins.flow in ('next','conditional','call','indirect_call','trap'):
            add(pc,after,'fallthrough')
            if ins.flow!='next' and executable_pc(after):leaders.add(after)
        if ins.flow in ('indirect','indirect_call','return','unsupported','trap'):
            unresolved.append(dict(pc=pc,target=None,kind=ins.flow))
    # Split at every target, including a target into a previously scanned block.
    predecessors={}
    for src,targets in edges.items():
        for edge in targets:predecessors.setdefault(edge['target'],set()).add(src)
    leaders.update(pc for pc in seen if len(predecessors.get(pc,()))!=1)
    blocks=[];assigned=set()
    for start in sorted(leaders):
        if start not in seen or start in assigned:continue
        pcs=[];pc=start
        while pc in seen and pc not in assigned:
            assigned.add(pc);pcs.append(pc)
            nxt=(pc+4)&MASK
            if seen[pc]['flow']!='next' or nxt in leaders or nxt not in seen:break
            pc=nxt
        blocks.append(dict(start=start,pcs=pcs,successors=edges[pcs[-1]]))
    require(len(assigned)==len(seen),'unassigned reachable instruction')
    return dict(entry=image.entry,function_entries=sorted(functions),blocks=blocks,
                instructions=[dict(pc=pc,**seen[pc]) for pc in sorted(seen)],
                unresolved=sorted(unresolved,key=lambda x:(x['pc'],x['kind'])),
                complete=False, # Indirect targets and code/data classification not yet recovered.
                unsupported=sum(i['flow']=='unsupported' for i in seen.values()))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image',type=Path);p.add_argument('--max-instructions',type=int,default=2_000_000);a=p.parse_args()
    try:
        require(a.image.stat().st_size<=LIMIT,'input too large')
        print(json.dumps(discover(parse(a.image.read_bytes()),a.max_instructions),indent=2,sort_keys=True))
    except (OSError,ImageError) as exc:p.exit(2,f'cfg: {exc}\n')

if __name__=='__main__':main()
