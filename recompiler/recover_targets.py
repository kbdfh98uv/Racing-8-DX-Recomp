# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative static target discovery, not an interpreter or runtime fallback.

Track only provable address-producing operations in one basic block. Reads
from immutable non-executable segments may supply signed table offsets or
relocated local function pointers. Never interpret mutable data as constants.
"""
from inspect_image import ImageError
from aarch64 import MASK,signed

from bisect import bisect_left, bisect_right

class RelocationIndex:
    """Index conservative eight-byte relocation footprints once per CFG."""
    def __init__(self, relocations):
        self.records=sorted(relocations,key=lambda r:r['target'])
        self.addresses=[r['target'] for r in self.records]

    def overlap(self, va, n):
        # Exactly the same conservative predicate as the linear scan:
        # va < target+8 and target < va+n. Preserve duplicates.
        lo=bisect_right(self.addresses,va-8)
        hi=bisect_left(self.addresses,va+n)
        return self.records[lo:hi]

def recover(image, instructions, executable, relocations=None):
    if relocations is None:relocations=RelocationIndex(image.relocations)
    # Value = (numeric part, coefficient of the module's load bias).
    # Only coefficient 1 can be a valid image-relative branch destination.
    values={}
    def get(r):return (0,0) if r==31 else values.get(r)
    def put(r,v):
        if r!=31:
            if v is None:values.pop(r,None)
            else:values[r]=v
    def load(address,n,sign,width):
        if address is None or address[1]!=1:return None
        va=address[0]
        # Mutable GOT/data pointers may have been changed at any earlier
        # point. Never claim a static proof from their initial relocations.
        if not any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags and s.va<=va and va+n<=s.va+len(s.data) for s in image.segments):return None
        overlaps=relocations.overlap(va,n)
        if overlaps:
            # A duplicate or partial relocation makes the pointer ambiguous.
            if len(overlaps)!=1 or overlaps[0]['target']!=va:return None
            rel=overlaps[0]
            # RELATIVE and local/nonpreemptible symbol relocation only.
            if n!=8:return None
            if rel['type']==1027 and rel['symbol_index']==0:return (rel['addend']&MASK,1)
            i=rel['symbol_index']
            if rel['type'] in (257,1025,1026) and 0<i<len(image.symbols):
                s=image.symbols[i]
                if s['defined'] and s['section']<0xff00 and (s['binding']==0 or s['visibility'] in (1,2,3)):
                    return ((s['value']+rel['addend'])&MASK,1)
            return None
        try:v=int.from_bytes(image.read(va,n),'little',signed=sign)
        except ImageError:return None
        return (v&((1<<width)-1),0)
    for i in instructions:
        op=i['op'];o=i['operands'];width=o.get('width',64)
        if op in ('BR','BLR'):
            v=get(o['rn'])
            return v[0] if v and v[1]==1 and executable(v[0]) else None
        if op in ('ADR','ADRP'):
            put(o['rd'],(o['address'],1));continue
        if op in ('MOVZ','MOVN','MOVK'):
            v=o['imm']<<o['shift'];mask=(1<<width)-1
            if op=='MOVN':v=~v
            if op=='MOVK':
                old=get(o['rd'])
                if old is None or old[1]:put(o['rd'],None);continue
                v=(old[0]&~(65535<<o['shift']))|v
            put(o['rd'],(v&mask,0));continue
        if op in ('ADD','SUB','ADD_REG','SUB_REG','ADD_EXT','SUB_EXT'):
            a=get(o['rn']) if o['rn']!=31 else None
            # SP is not known. Shifted-register forms use ZR.
            if op.endswith('_REG'):a=get(o['rn'])
            b=(o['imm'],0) if 'imm' in o else get(o['rm'])
            if b and 'rm' in o:
                amount=o['amount']
                if op.endswith('_EXT'):
                    bits=8<<(o['option']&3)
                    if b[1] and (bits!=64 or amount):b=None
                    elif not b[1]:
                        n=b[0]&((1<<bits)-1)
                        if o['option']>=4:n=signed(n,bits)
                        b=(n<<amount,0)
                elif o['shift']!=0 or amount:
                    if b[1] or o['shift']!=0:b=None
                    else:b=(b[0]<<amount,0)
            if a is None or b is None or (width!=64 and (a[1] or b[1])):
                put(o['rd'],None);continue
            sign=-1 if op.startswith('SUB') else 1
            put(o['rd'],((a[0]+sign*b[0])&((1<<width)-1),a[1]+sign*b[1]));continue
        if op=='ORR_REG' and o['rn']==31 and not o['invert'] and not o['amount']:
            v=get(o['rm'])
            put(o['rd'],v if width==64 else ((v[0]&0xffffffff,0) if v and not v[1] else None));continue
        if op=='LDR_LITERAL':
            put(o['rt'],load((o['address'],1),o['bytes'],o['signed'],width));continue
        if op=='LDR' and o.get('mode',2) in (0,2):
            a=get(o['rn']) if o['rn']!=31 else None
            offset=o['offset']
            if 'rm' in o:
                index=get(o['rm'])
                if index is None or index[1]:put(o['rt'],None);continue
                bits=8<<(o['option']&3);n=index[0]&((1<<bits)-1)
                if o['option']>=4:n=signed(n,bits)
                offset=n<<o['amount']
            address=((a[0]+offset)&MASK,a[1]) if a else None
            put(o['rt'],load(address,o['bytes'],o.get('signed',False),width));continue
        # Unknown writes or memory side effects destroy all facts. This is
        # intentionally conservative; the graph remains incomplete.
        if op!='NOP':values.clear()
    return None

def recover_bounded_switch(image, trace, executable, relocations):
    """Recognize a guarded 32-bit signed-offset switch table, fail closed.

    Caller proves the seven instructions have no alternate known entry after
    the initial compare. No speculative scan, writable table, or partial list.
    """
    if [i['op'] for i in trace]!=['SUBS','B.cond','ADR','LDR','ADR','ADD_REG','BR']:
        return None
    cmp,guard,table,load,base,add,branch=(i['operands'] for i in trace)
    index=cmp['rn']
    if cmp['width']!=32 or cmp['rd']!=31 or index==31 or cmp['imm']>=256:
        return None
    if guard['cond']!=8: # B.HI after CMP Windex,#last
        return None
    if (table['rd']==31 or table['rd']==index or load['rn']!=table['rd']
            or load.get('rm')!=index or load.get('option')!=2
            or load.get('amount')!=2 or load['bytes']!=4
            or not load['signed'] or load['width']!=64 or load['rt']==31):
        return None
    if base['rd']==31 or base['rd']==load['rt']:
        return None
    if (add['rn']!=base['rd'] or add['rm']!=load['rt'] or add['width']!=64
            or add['shift']!=0 or add['amount']!=0 or add['rd']==31
            or branch['rn']!=add['rd']):
        return None
    va=table['address'];size=4*(cmp['imm']+1)
    if not any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags
               and s.va<=va and va+size<=s.va+len(s.data) for s in image.segments):
        return None
    if relocations.overlap(va,size):return None
    import struct
    targets=sorted({(base['address']+off)&MASK
                    for (off,) in struct.iter_unpack('<i',image.read(va,size))})
    if not all(executable(t) for t in targets):return None
    return targets
