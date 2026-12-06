# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline relocation of the experimental native bundle, no guest code execution."""
from dataclasses import dataclass
import struct
from inspect_image import require, LIMIT, U64

PAGE=4096
def align(n):return (n+PAGE-1)&-PAGE

@dataclass
class Mapping:
    name: str
    image: object
    bias: int

def layout(images, start=0x10000):
    require(start>0 and start%PAGE==0,'invalid guest base')
    cursor=start; result=[]
    for name,im in images:
        require(im.kind=='NSO0' and im.segments,'expected mapped NSO')
        require(im.segments[0].va==0,'nonzero first NSO virtual address')
        size=align(max(s.va+s.memsz for s in im.segments))
        require(size>0 and cursor<=U64-size and cursor+size-start<=LIMIT,'guest mapping exceeds limit')
        require(all(s.va%PAGE==0 for s in im.segments),'unaligned NSO segment')
        result.append(Mapping(name,im,cursor));cursor+=size
    return result,cursor-start

def symbol_address(m,s):
    require(s['defined'],'undefined symbol')
    if s['section']==0xfff1:return s['value'] # SHN_ABS
    require(s['section']<0xff00,'unsupported special symbol section')
    require(any(seg.va<=s['value']<=seg.va+seg.memsz and s['size']<=seg.va+seg.memsz-s['value']
                for seg in m.image.segments),'symbol outside module')
    return m.bias+s['value']

def export_index(mappings):
    """First eligible definition in the existing experimental lookup order."""
    result={}
    for candidate in mappings:
        for s in candidate.image.symbols:
            if s['name'] and s['defined'] and s['binding'] in (1,2) and s['visibility'] in (0,3):
                result.setdefault(s['name'],(candidate,s))
    return result

def resolve(m,idx,mappings,exports=None):
    require(0<idx<len(m.image.symbols),'missing relocation symbol')
    s=m.image.symbols[idx]
    require(s['type'] in (0,1,2),'unsupported symbol type (TLS/IFUNC etc.)')
    require(s['binding'] in (0,1,2),'unsupported symbol binding')
    if s['defined'] and (s['binding']==0 or s['visibility']!=0):
        return symbol_address(m,s)
    if s['name']:
        if exports is None:exports=export_index(mappings)
        match=exports.get(s['name'])
        if match is not None:
            candidate,other=match
            require(other['type'] in (0,1,2),'unsupported exported symbol type')
            return symbol_address(candidate,other)
    if s['defined']:return symbol_address(m,s)
    require(s['binding']==2 and s['visibility']==0,f'unresolved strong/nondefault import {m.name}:{s["name"]}')
    return 0

def plan(images,start=0x10000):
    """Validate every relocation before allocating or writing guest memory."""
    mappings,size=layout(images,start)
    exports=export_index(mappings)
    regions=[]; writes={}
    for m in mappings:
        for s in m.image.segments:
            if s.memsz:regions.append((m.bias+s.va,s.memsz,('r' in s.flags)|(('w' in s.flags)<<1)))
        for rel in m.image.relocations:
            t,idx,addr,add=rel['type'],rel['symbol_index'],rel['target'],rel['addend']
            if t==0:continue
            require(addr%8==0 and any('w' in s.flags and 'x' not in s.flags and s.va<=addr and addr+8<=s.va+s.memsz for s in m.image.segments),'relocation destination not writable aligned data')
            if t==1027:
                require(idx==0,'RELATIVE relocation with symbol');value=m.bias+add
            elif t in (257,1025,1026):
                value=resolve(m,idx,mappings,exports)+add
            else:require(False,f'unsupported relocation {t} in {m.name}')
            pos=m.bias+addr-start
            require(pos not in writes,'duplicate relocation destination')
            writes[pos]=value&U64
    return mappings,size,sorted(regions),writes

def prepare(images,start=0x10000):
    mappings,size,regions,writes=plan(images,start)
    memory=bytearray(size)
    for m in mappings:
        for s in m.image.segments:
            pos=m.bias+s.va-start
            memory[pos:pos+len(s.data)]=s.data
    for pos,value in sorted(writes.items()):struct.pack_into('<Q',memory,pos,value)
    return mappings,memory,regions,len(writes)
