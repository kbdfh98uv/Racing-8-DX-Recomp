# SPDX-License-Identifier: GPL-3.0-or-later
"""Candidate code roots from initial experimental relocation writes.

These roots broaden offline coverage. They do not prove the dynamic target
of a particular branch, and are not a substitute for loader or GOT parity.
"""
from bisect import bisect_right
from collections import Counter
import hashlib
from inspect_image import require,parse,LIMIT
from relocate import plan
from inspect_exefs import NAMES

def roots_from_plan(mappings,writes,policy):
    require(policy in ('plt','all'),'invalid relocation root policy')
    roots={m.name:set() for m in mappings};counts=Counter()
    if not mappings:return roots,dict(counts)
    base=mappings[0].bias
    ranges=sorted((m.bias+s.va,m.bias+s.va+len(s.data),m.name,m.bias)
                  for m in mappings for s in m.image.segments if 'x' in s.flags and s.data)
    starts=[r[0] for r in ranges]
    types={1026} if policy=='plt' else {257,1025,1026,1027}
    for m in mappings:
        for rel in m.image.relocations:
            if rel['type'] not in types:continue
            counts['examined']+=1
            value=writes.get(m.bias+rel['target']-base)
            require(value is not None,'validated relocation write missing')
            if not value:
                counts['null']+=1;continue
            index=bisect_right(starts,value)-1
            if value%4 or index<0:
                counts['not_executable']+=1;continue
            lo,hi,name,bias=ranges[index]
            if value<lo or value+4>hi:
                counts['not_executable']+=1;continue
            roots[name].add(value-bias)
            counts['executable_pointers']+=1
    counts['unique_roots']=sum(map(len,roots.values()))
    return roots,dict(counts)

def collect(exefs,policy):
    images=[];digests={};mapped=0
    for name in NAMES:
        path=exefs/name
        if not path.exists() and not path.is_symlink():continue
        require(path.is_file() and not path.is_symlink() and path.stat().st_size<=LIMIT,
                'invalid module for relocation root preflight')
        raw=path.read_bytes();image=parse(raw)
        require(image.kind=='NSO0','expected NSO0')
        mapped+=sum(s.memsz for s in image.segments)
        require(mapped<=LIMIT,'combined mapped images exceed limit')
        digests[name]=hashlib.sha256(raw).hexdigest()
        images.append((name,image))
    require('main' in digests,'missing main NSO')
    mappings,_,_,writes=plan(images)
    roots,counts=roots_from_plan(mappings,writes,policy)
    return roots,digests,counts
