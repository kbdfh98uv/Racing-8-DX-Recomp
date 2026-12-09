# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative static target discovery, not an interpreter or runtime fallback.

Track only provable address-producing operations in one basic block. Reads
from immutable non-executable segments may supply signed table offsets or
relocated local function pointers. Never interpret mutable data as constants.
"""
from inspect_image import ImageError
from aarch64 import MASK,signed,decode
import struct

from bisect import bisect_left, bisect_right

# These integer SIMD forms leave GPRs and NZCV untouched and access no
# guest memory. Keep GPR extracts, mixed FP moves and writeback separate.
_REGISTER_ONLY_INTEGER_SIMD=frozenset((
    'VLOGIC','VINT','VSHIFT_IMM','VMAC','VPAIR','VACROSS','VWIDEN','VNARROW',
    'VSAT','VSHIFT','VMINMAX','VREV','VUNARY','VCMP_ZERO','VCMP','VMOV_IMM',
    'VSHLL','VSHRN','VTABLE','VEXT','VPERM','VDUP_SCALAR','VINS_LANE',
    'VDUP_LANE','VDUP','VINS',
))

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

def _readonly_backed(image, va, size):
    return any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags
               and s.va<=va and va+size<=s.va+len(s.data) for s in image.segments)

def relocated_readonly_pointer(image, va, relocations):
    """An exact image-relative pointer in immutable, non-executable bytes.
    Raw numeric values, preemptible imports, partial/duplicate relocations,
    writable storage and unbacked addresses never establish a target.
    """
    if not _readonly_backed(image,va,8):return None
    matches=relocations.overlap(va,8)
    if len(matches)!=1 or matches[0]['target']!=va:return None
    rel=matches[0]
    if rel['type']==1027 and rel['symbol_index']==0:return rel['addend']&MASK
    idx=rel['symbol_index']
    if rel['type'] in (257,1025,1026) and 0<idx<len(image.symbols):
        s=image.symbols[idx]
        if (s['defined'] and 0<s['section']<0xff00 and s['type'] in (0,1,2) and
                s['binding'] in (0,1,2) and (s['binding']==0 or s['visibility'] in (1,2,3))):
            return (s['value']+rel['addend'])&MASK
    return None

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
        if not _readonly_backed(image,va,n):return None
        overlaps=relocations.overlap(va,n)
        if overlaps:
            # A duplicate or partial relocation makes the pointer ambiguous.
            if len(overlaps)!=1 or overlaps[0]['target']!=va:return None
            rel=overlaps[0]
            if n!=8:return None
            pointer=relocated_readonly_pointer(image,va,relocations)
            return (pointer,1) if pointer is not None else None
        try:v=int.from_bytes(image.read(va,n),'little',signed=sign)
        except ImageError:return None
        return (v&((1<<width)-1),0)
    for i in instructions:
        if relocations.overlap(i['pc'],4):return None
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
        if op!='NOP' and op not in _REGISTER_ONLY_INTEGER_SIMD:values.clear()
    return None

def recover_bounded_switch(image, trace, executable, relocations):
    """Recognize guarded offset tables, including compiler compact forms.

    Caller proves no alternate known entry after the initial compare. Only
    immutable, relocation-free tables with a proven bounded unsigned index.
    """
    if not 7<=len(trace)<=9 or [i['op'] for i in trace[:2]]!=['SUBS','B.cond']:
        return None
    cmp,guard=(i['operands'] for i in trace[:2])
    index=cmp['rn']
    if cmp['width'] not in (32,64) or cmp['rd']!=31 or index==31:
        return None
    # Unsigned upper bounds: HI rejects > last, HS/CS rejects >= count.
    if guard['cond']==8:
        count=cmp['imm']+1
    elif guard['cond']==2:
        count=cmp['imm']
    else:return None
    if not 1<=count<=256:return None
    # A W compare cannot establish the upper half of the X register.
    # Signed extensions are equivalent because the proven index is <=255.
    index_options=(2,6) if cmp['width']==32 else (2,3,6,7)
    pos=2
    def address():
        nonlocal pos
        if pos>=len(trace):return None
        ins=trace[pos];o=ins['operands'];pos+=1
        if ins['op']=='ADR' and o['rd']!=31:return o['rd'],o['address'],{o['rd']}
        if ins['op']!='ADRP' or o['rd']==31 or pos>=len(trace):return None
        nxt=trace[pos];a=nxt['operands'];pos+=1
        if nxt['op']!='ADD' or a['width']!=64 or a['rn']!=o['rd'] or a['rd']==31:
            return None
        return a['rd'],(o['address']+a['imm'])&MASK,{o['rd'],a['rd']}
    table=address()
    if table is None or index in table[2] or pos>=len(trace) or trace[pos]['op']!='LDR':return None
    load=trace[pos]['operands'];pos+=1
    n=load['bytes']
    if (load['rn']!=table[0] or load.get('rm')!=index or load.get('option') not in index_options
            or n not in (1,2,4) or load.get('amount')!=n.bit_length()-1 or load['rt']==31):
        return None
    base=address()
    if base is None or load['rt'] in base[2] or pos+2!=len(trace) or trace[pos+1]['op']!='BR':
        return None
    add=trace[pos]['operands'];branch=trace[pos+1]['operands'];op=trace[pos]['op']
    if add.get('rn')!=base[0] or add.get('rm')!=load['rt'] or add.get('width')!=64 or add.get('rd')==31 or branch['rn']!=add.get('rd'):
        return None
    if n==4 and load['signed'] and load['width']==64:
        if op=='ADD_REG':
            if add['shift']!=0 or add['amount']!=0:return None
        elif op=='ADD_EXT':
            if add['option'] not in (3,7) or add['amount']!=0:return None
        else:return None
        shift=0;sign=True
    elif n in (1,2) and not load['signed'] and load['width']==32:
        if op!='ADD_EXT' or add['option'] not in (2,6) or add['amount']!=2:return None
        shift=2;sign=False
    else:return None
    va=table[1];size=n*count
    if not any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags
               and s.va<=va and va+size<=s.va+len(s.data) for s in image.segments):
        return None
    if relocations.overlap(va,size):return None
    data=image.read(va,size)
    targets=sorted({(base[1]+(int.from_bytes(data[i:i+n],'little',signed=sign)<<shift))&MASK
                    for i in range(0,size,n)})
    if not all(executable(t) for t in targets):return None
    return targets

def recognize_plt(image, start, relocations=None):
    """Recognize one standard AArch64 PLT veneer, not its dynamic target.

    A mutable GOT may change after relocation. This identifies only the
    relocation slot and stub identity; callers must not turn it into a
    proven direct branch or bypass runtime native target validation.
    """
    if start%4 or not any('x' in s.flags and s.va<=start and
                          start+16<=s.va+len(s.data) for s in image.segments):
        return None
    if relocations is None:relocations=RelocationIndex(image.relocations)
    if relocations.overlap(start,16):return None
    try:
        ins=[decode(word,start+4*i) for i,(word,) in
             enumerate(struct.iter_unpack('<I',image.read(start,16)))]
    except ImageError:return None
    if [i.op for i in ins]!=['ADRP','LDR','ADD','BR']:return None
    a,l,d,j=(i.operands for i in ins)
    if (a['rd']!=16 or l['rn']!=16 or l['rt']!=17 or l['bytes']!=8 or
            l['width']!=64 or l['signed'] or 'rm' in l or l.get('mode',2)!=2 or
            d['rn']!=16 or d['rd']!=16 or d['width']!=64 or d['imm']!=l['offset'] or
            j['rn']!=17):return None
    got=(a['address']+l['offset'])&MASK
    if got%8 or not any('w' in s.flags and 'x' not in s.flags and
                        s.va<=got and got+8<=s.va+s.memsz for s in image.segments):
        return None
    matches=relocations.overlap(got,8)
    if len(matches)!=1:return None
    rel=matches[0]
    idx=rel['symbol_index']
    if rel['target']!=got or rel['type']!=1026 or not 0<idx<len(image.symbols):
        return None
    return dict(start=start,pc=start+12,got=got,symbol_index=idx)


def discover_plt_roots(image):
    """Find standard veneers in file-backed text and validate their JUMP_SLOTs.

    Search for the fixed BR X17 fast, then require the same complete
    four-word and relocation proof as an imported PLT entry. The results
    seed stub entries, never destinations read from a mutable GOT.
    """
    if not any(r['type']==1026 for r in image.relocations):return set()
    relocations=RelocationIndex(image.relocations)
    tail=struct.pack('<I',0xd61f0220)
    roots=set()
    for seg in image.segments:
        if 'x' not in seg.flags:continue
        offset=seg.data.find(tail,12)
        while offset>=0:
            start=seg.va+offset-12
            if start%4==0 and recognize_plt(image,start,relocations) is not None:
                roots.add(start)
            offset=seg.data.find(tail,offset+1)
    return roots


# Deliberately small write set for backward address proof. Unknown operations
# invalidate the proof instead of assuming they preserve a register.
_ADDRESS_RD_OPS=frozenset((
    'ADR','ADRP','MOVZ','MOVN','MOVK','ADD','ADDS','SUB','SUBS',
    'ADD_REG','ADDS_REG','SUB_REG','SUBS_REG','ADD_EXT','SUB_EXT',
    'AND_REG','ORR_REG','EOR_REG','ANDS_REG',
    'AND_IMM','ORR_IMM','EOR_IMM','ANDS_IMM',
    'SBFM','BFM','UBFM','ADC','SBC','EXTR','CSEL','CSINC','CSINV','CSNEG',
    'MADD','MSUB','SMULH','UMULH','SMADDL','UMADDL','SMSUBL','UMSUBL',
))
_BACKWARD_RD_OPS=_ADDRESS_RD_OPS|frozenset((
    'SDIV','UDIV','SHIFT_VAR','RBIT','REV16','REV32','REV64','CLZ','CLS',
    'VUMOV','VSMOV','FP_TO_INT','FP_TO_INT_ROUND','FP_TO_FIXED','CRC32',
))
_ADDRESS_NO_GPR_WRITE=_REGISTER_ONLY_INTEGER_SIMD|frozenset((
    'NOP','B','B.cond','CBZ','CBNZ','TBZ','TBNZ','BR','CCMP','CCMN',
    # Explicit destination banks. An S/D/V destination is not a GPR even
    # if the encoded register numbers match. FP compares change NZCV; the
    # value proof does not depend on the condition flags.
    'FP_BINARY','FP_UNARY','FP_FUSED','FP_COMPARE','FP_CCMP','FP_SELECT',
    'FP_CVT_SD','FP_ROUND','FP_MINMAX','FMOV_IMM','INT_TO_FP','SIMD_INT_TO_FP',
    'VFP_BINARY','VFP_COMPARE','VFP_FUSED','VFP_PAIR_ADD','VFP_SQRT',
    'VFP_SIGN','VFP_RECIP_EST','VFP_RECIP_STEP','VFP_TO_INT_Z',
    'VINT_TO_FP','VFMUL_ELEMENT','VMUL_ELEMENT_S','VAES','VSHA1','VSHA256','VPMULL',
    'PRFM','YIELD','DMB','CLREX',
))

def _writes_rd(op,o):
    return op in _BACKWARD_RD_OPS or (op=='FMOV_BITS' and o['direction']=='to_gpr')

def _preserves_gprs(op,o):
    return op in _ADDRESS_NO_GPR_WRITE or (op=='FMOV_BITS' and o['direction'] in ('from_gpr','scalar'))

def _bounded_pointer_count(pc, load, seen, predecessors, roots, relocations):
    # A pointer load must have the original eight-byte scale. The only
    # range facts accepted here are adjacent masks or unsigned guards.
    option=load.get('option')
    if load.get('amount')!=3 or load['rm']==31 or option not in (2,3,6,7):return None
    def preceding(at):
        if at in roots:return None
        parents=predecessors.get(at,())
        if len(parents)!=1 or relocations.overlap(parents[0],4):return None
        return seen[parents[0]]
    bound=preceding(pc)
    if bound is None:return None
    o=bound['operands']
    adjacent=((bound['pc']+4)&MASK)==pc
    if bound['op']=='AND_IMM' and bound['flow']=='next' and adjacent:
        bits=o['imm']
        return bits+1 if o['rd']==load['rm'] and bits in (1,3,7,15) else None
    if bound['op']!='B.cond':return None
    taken=bound['target']==pc
    cond=o['cond']
    if taken==adjacent or cond not in ((3,9) if taken else (2,8)):return None
    compare=preceding(bound['pc'])
    if (compare is None or ((compare['pc']+4)&MASK)!=bound['pc'] or
            compare['op']!='SUBS' or compare['flow']!='next'):
        return None
    c=compare['operands']
    if c['rd']!=31 or c['rn']!=load['rm']:return None
    # CMP Wn leaves the upper half of Xn unproven. Do not use the bound
    # with an X index in that case. All accepted indices fit in signed Wn.
    if c['width']==32 and option not in (2,6):return None
    count=c['imm']+(cond in (8,9))
    return count if 1<=count<=16 else None


def prove_address_before(pc, reg, seen, predecessors, roots, budget=256, *, relocations=None, image=None, abi_call_hints=False):
    answers=prove_address_set_before(pc,reg,seen,predecessors,roots,budget,max_targets=1,
                                     relocations=relocations,image=image,abi_call_hints=abi_call_hints)
    return answers[0] if answers is not None else None

def prove_address_set_before(pc, reg, seen, predecessors, roots, budget=256, *,
                             max_targets=16, relocations=None, image=None, _load_depth=2, abi_call_hints=False):
    """Bounded conservative set over every known predecessor path.

    All paths must reach an image-relative definition. CSEL may choose either
    proven address; do not infer flag values. Unknown writes, calls, roots
    and excessive work invalidate the entire set, not merely one arm.
    This is not a proof about undiscovered incoming edges.
    """
    if not 1<=max_targets<=32:return None
    if image is not None and relocations is None:relocations=RelocationIndex(image.relocations)
    pending=[(pc,reg,0)]; visited=set(); answers=set(); work=0
    # Permit at most two proven immutable loads across a join. Charge each
    # reserved base-proof allowance to its caller so the total stays bounded.
    load_budget=64
    while pending:
        at,r,delta=pending.pop()
        state=(at,r,delta)
        if state in visited:continue
        if len(visited)>=budget or at in roots or r==31:return None
        visited.add(state)
        parents=predecessors.get(at,())
        if not parents:return None
        for prev in parents:
            work+=1
            if work>budget:return None
            if relocations is not None and relocations.overlap(prev,4):return None
            i=seen[prev]; op=i['op']; o=i['operands']
            # Optional candidate-only AAPCS64 hypothesis: calls returning to
            # their next instruction conventionally preserve X19-X28. This
            # is not a proof about an arbitrary actual guest callee. Never
            # enable this in certified edge recovery.
            if abi_call_hints and op in ('BL','BLR') and 19<=r<=28 and at==((prev+4)&MASK):
                pending.append((prev,r,delta));continue
            if _writes_rd(op,o):
                if o['rd']!=r:
                    pending.append((prev,r,delta));continue
                if op in ('ADR','ADRP'):
                    answers.add((o['address']+delta)&MASK)
                    if len(answers)>max_targets:return None
                    continue
                if op in ('ADD','SUB') and o['width']==64 and o['rn']!=31:
                    off=o['imm'] if op=='ADD' else -o['imm']
                    pending.append((prev,o['rn'],(delta+off)&MASK));continue
                if (op=='ORR_REG' and o['width']==64 and o['rn']==31 and
                        o['rm']!=31 and not o['invert'] and not o['amount'] and not o['shift']):
                    pending.append((prev,o['rm'],delta));continue
                if (max_targets>1 and op=='CSEL' and o['width']==64 and
                        o['rn']!=31 and o['rm']!=31):
                    pending.extend(((prev,o['rn'],delta),(prev,o['rm'],delta)));continue
                return None
            if (image is not None and _load_depth>0 and (
                    (op in ('LDR','LDR_LITERAL') and o['rt']==r and o.get('width')==64) or
                    (op=='LDP' and o['mode']==2 and r in (o['rt'],o['rt2'])))
                    and o['bytes']==8 and not o.get('signed',False)):
                if op=='LDR_LITERAL':
                    slots=[o['address']]
                elif o.get('mode',2) in (0,2) and o['rn']!=31:
                    count=1; indexed='rm' in o
                    if indexed:
                        count=_bounded_pointer_count(prev,o,seen,predecessors,roots,relocations)
                        if count is None:return None
                    allowance=min(load_budget,budget-work)
                    if allowance<=0:return None
                    work+=allowance
                    bases=prove_address_set_before(prev,o['rn'],seen,predecessors,roots,allowance,
                                                    max_targets=16,relocations=relocations,
                                                    image=image if _load_depth>1 else None,
                                                    _load_depth=_load_depth-1)
                    if bases is None:return None
                    slots=[(base+o['offset'])&MASK for base in bases]
                    if indexed:
                        work+=len(slots)*count
                        if work>budget or any(va%8 or va+8*count>MASK+1 for va in slots):return None
                        slots=[va+8*i for va in slots for i in range(count)]
                    if op=='LDP':
                        # A pair still reads both words. Require one aligned,
                        # immutable backing span even if only one word is a
                        # pointer, then select that register's exact slot.
                        if any(va%8 or not _readonly_backed(image,va,16) for va in slots):return None
                        if r==o['rt2']:slots=[va+8 for va in slots]
                else:return None
                for slot in slots:
                    target=relocated_readonly_pointer(image,slot,relocations)
                    if target is None:return None
                    answers.add((target+delta)&MASK)
                    if len(answers)>max_targets:return None
                continue
            if op in ('LDR','STR','LDP','STP','VLDR','VSTR','VLDP','VSTP'):
                if o.get('mode',2) in (1,3) and o['rn']==r:return None
                if op=='LDR' and o['rt']==r:return None
                if op=='LDP' and r in (o['rt'],o['rt2']):return None
            elif op=='LDR_LITERAL' or op=='MRS':
                if o['rt']==r:return None
            elif not _preserves_gprs(op,o):return None
            pending.append((prev,r,delta))
    return sorted(answers) if answers else None

def recover_hoisted_switch(image, trace, executable, relocations, address_before):
    """Bounded table with bases established before the unsigned range guard.

    Support signed word tables with a shared base and unsigned byte/halfword
    tables with a separate code base. Optional index copy zero-extends W.
    The caller proves guard dominance and the incoming values of both bases.
    """
    if len(trace) not in (5,6) or [i['op'] for i in trace[:2]]!=['SUBS','B.cond']:
        return None
    cmp,guard=(i['operands'] for i in trace[:2]); index=cmp['rn']
    if cmp['rd']!=31 or index==31 or cmp['width'] not in (32,64):return None
    cond=guard['cond']
    if cond not in (2,8):return None
    count=cmp['imm']+(cond==8)
    if not 1<=count<=256:return None
    options=(2,6) if cmp['width']==32 else (2,3,6,7)
    load_index=index; copied=None
    if len(trace)==6:
        mov=trace[2]; o=mov['operands']
        if (mov['op']!='ORR_REG' or o['width']!=32 or o['rn']!=31 or
                o['rm']!=index or o['rd']==31 or o['invert'] or o['amount'] or o['shift']):
            return None
        copied=o['rd'];load_index=copied;options=(2,3,6,7)
    load_i,add_i,branch_i=trace[-3:]
    if load_i['op']!='LDR' or branch_i['op']!='BR':return None
    load,add,branch=(i['operands'] for i in trace[-3:])
    base=load['rn'];dest=load['rt'];n=load['bytes']
    if (base==31 or dest in (31,base) or copied==base or
            load.get('rm')!=load_index or load.get('option') not in options or
            n not in (1,2,4) or load.get('amount')!=n.bit_length()-1):
        return None
    op=add_i['op']
    if op not in ('ADD_REG','ADD_EXT') or add['width']!=64 or add['rd']==31 or branch['rn']!=add['rd']:
        return None
    if n==4:
        if (not load['signed'] or load['width']!=64 or op!='ADD_REG' or
                {add['rn'],add['rm']}!={base,dest} or add['shift'] or add['amount']):
            return None
        code_reg=base
    else:
        code_reg=add['rn']
        if (load['signed'] or load['width']!=32 or op!='ADD_EXT' or add['rm']!=dest or
                code_reg in (31,dest,copied) or add['option'] not in (2,6) or add['amount']!=2):
            return None
    address=address_before(base)
    if address is None:return None
    size=n*count
    if not _readonly_backed(image,address,size) or relocations.overlap(address,size):return None
    code_base=address if code_reg==base else address_before(code_reg)
    if code_base is None:return None
    data=image.read(address,size)
    if n==4:
        targets=sorted({(code_base+off)&MASK for off, in struct.iter_unpack('<i',data)})
    else:
        targets=sorted({(code_base+(off<<2))&MASK for off, in struct.iter_unpack('<B' if n==1 else '<H',data)})
    return targets if all(executable(t) for t in targets) else None


def inline_link_prefix(image, pc, target, executable, relocations):
    """Evidence of a PC-relative inline word; not a proof of non-execution."""
    literal=pc+4
    if target!=pc+8 or not executable(literal) or relocations.overlap(pc,20):return None
    def at(addr):
        if not executable(addr):return None
        return decode(struct.unpack('<I',image.read(addr,4))[0],addr)
    branch=at(pc)
    if branch is None or branch.op!='BL' or branch.target!=target:return None
    ins=[at(target+4*i) for i in range(3)]
    if any(i is None for i in ins) or [i.op for i in ins]!=['LDR','SBFM','ADD_REG']:return None
    l,s,a=(i.operands for i in ins); reg=l['rt']
    if (reg in (30,31) or l['rn']!=30 or l['bytes']!=4 or l['width']!=32 or
            l['signed'] or l['offset']!=0 or 'rm' in l or l.get('mode',2)!=2 or
            s['rd']!=reg or s['rn']!=reg or s['width']!=64 or s['r']!=0 or s['s']!=31 or
            a['rd']!=reg or {a['rn'],a['rm']}!={reg,30} or a['width']!=64 or
            a['shift']!=0 or a['amount']!=0):return None
    offset=struct.unpack('<i',image.read(literal,4))[0]
    address=(literal+offset)&MASK
    if not offset or not any(seg.va<=address<=seg.va+seg.memsz for seg in image.segments):return None
    return dict(pc=pc,literal=literal,address=address)


def prove_inline_link_literal(image, pc, target, executable, relocations, *, obstruction=None):
    """Recognize BL +8 as PC acquisition, not an ordinary call.

    Suppress only its synthetic return edge, and only when every path
    through a short, forward-only region overwrites LR before it escapes.
    Explicit and independently recovered entries still decode the literal.
    This is not a proof against arbitrary computed entries. Optionally
    record the first blocking witness; that observation never changes the
    tested proof, roots, or emitted code.
    """
    evidence=inline_link_prefix(image,pc,target,executable,relocations)
    if evidence is None:return None
    def reject(reason, addr, opcode=None):
        if obstruction is not None:
            obstruction.update(reason=reason,pc=addr)
            if opcode is not None:obstruction['opcode']=opcode
        return None
    literal=evidence['literal']
    start=target+12
    limit=start+12*4
    pending=[start]; visited=set(); overwrites=set()
    while pending:
        addr=pending.pop()
        if addr in visited:continue
        if not start<=addr<limit or not executable(addr):
            return reject('outside-proof-window-or-text',addr)
        if relocations.overlap(addr,4):
            return reject('relocated-instruction',addr)
        visited.add(addr)
        i=decode(struct.unpack('<I',image.read(addr,4))[0],addr)
        o=i.operands
        if i.op=='BL':
            if i.target==literal or not executable(i.target):
                return reject('invalid-overwrite-target',addr,i.op)
            overwrites.add(addr)
            continue
        if i.op=='BLR':
            # The indirect target remains unresolved in the real graph.
            if o['rn'] in (30,31):return reject('link-or-zero-register-call-target',addr,i.op)
            overwrites.add(addr)
            continue
        if i.op=='B' or i.op in ('B.cond','CBZ','CBNZ','TBZ','TBNZ'):
            if i.target<=addr or o.get('rt')==30:
                return reject('back-edge-or-link-dependent-branch',addr,i.op)
            pending.append(i.target)
            if i.op!='B':pending.append(addr+4)
            continue
        if i.flow!='next':
            reason={'indirect':'indirect-tail-with-old-link',
                    'return':'return-before-link-overwrite'}.get(i.flow,'unproved-terminator')
            return reject(reason,addr,i.op)
        if i.op in _ADDRESS_RD_OPS:
            if any(o.get(k)==30 for k in ('rd','rn','rm','ra')):
                return reject('link-used-before-overwrite',addr,i.op)
        elif i.op in ('LDR','STR','LDP','STP'):
            if any(o.get(k)==30 for k in ('rt','rt2','rn','rm')):
                return reject('link-used-before-overwrite',addr,i.op)
        elif i.op!='NOP':return reject('unproved-register-effects',addr,i.op)
        pending.append(addr+4)
    if not overwrites:return None
    if len(overwrites)==1:return dict(evidence,link_overwritten_at=next(iter(overwrites)))
    return dict(evidence,link_overwrite_sites=sorted(overwrites))


# Scalar integer updates that cannot trap or change the PC. Exclude LR
# and SP destinations below, even where register 31 would instead be ZR.
_CLOSED_REGION_SCALAR=frozenset((
    'MOVZ','MOVN','MOVK','ADD','ADDS','SUB','SUBS',
    'AND_IMM','ORR_IMM','EOR_IMM','ANDS_IMM',
    'AND_REG','ORR_REG','EOR_REG','ANDS_REG',
))


def closed_branch_region(image, target, executable, relocations, budget=32):
    """Prove a bounded, closed region with direct branches and safe updates.

    Every ordinary successor must remain in the region. One forward direct
    call per path is allowed as a wrapper if its callee is also closed.
    Memory accesses, explicit LR/SP writes, traps, indirect transfers and
    returns are not permitted. This proves no normal return, not termination.
    """
    pending=[(target,False)]; visited=set()
    while pending:
        pc,nested=pending.pop()
        state=(pc,nested)
        if state in visited:continue
        if len(visited)>=budget or not executable(pc) or relocations.overlap(pc,4):return False
        visited.add(state)
        ins=decode(struct.unpack('<I',image.read(pc,4))[0],pc)
        if ins.op=='B':pending.append((ins.target,nested))
        elif ins.op=='BL' and not nested and ins.target>pc+4:
            # No synthetic return edge: the callee is checked in the same
            # bounded walk, and a reachable RET invalidates the caller proof.
            pending.append((ins.target,True))
        elif ins.op in ('B.cond','CBZ','CBNZ','TBZ','TBNZ'):
            pending.extend(((ins.target,nested),((pc+4)&MASK,nested)))
        elif ins.op=='NOP' or (ins.op in _CLOSED_REGION_SCALAR and ins.operands['rd'] not in (30,31)):
            pending.append(((pc+4)&MASK,nested))
        else:return False
    return bool(visited)


def _first_read_storage(image, load, seen, predecessors, roots, relocations):
    """Classify storage behind a double load; never return a branch address."""
    pc,op,o,reg=load
    if relocations.overlap(pc,4):return 'relocated-instruction'
    if o['bytes']!=8 or o.get('width',64)!=64 or o.get('signed',False):
        return 'not-pointer-width'
    span=16 if op=='LDP' else 8
    if op=='LDR_LITERAL':
        address=o['address']
    elif o['rn']==31:
        return 'stack-based'
    elif 'rm' in o:
        return 'indexed'
    elif o.get('mode',2) not in (0,2):
        return 'writeback'
    else:
        base=prove_address_before(pc,o['rn'],seen,predecessors,roots,relocations=relocations)
        if base is None:return 'unproven-base'
        address=(base+o['offset'])&MASK
    if not _readonly_backed(image,address,span):return 'not-readonly-backed'
    slot=address+(8 if op=='LDP' and reg==o['rt2'] else 0)
    if slot%8==0 and relocated_readonly_pointer(image,slot,relocations) is not None:
        return 'readonly-initial-pointer'
    return 'readonly-without-pointer-proof'


def indirect_origin(image, pc, seen, predecessors, roots, relocations, budget=64, *,
                    register=None, inspect_base=True, double_read_storage=None,
                    double_read_base_origins=None, double_read_relocated_bases=None, _load_evidence=None,
                    _base_diagnostic=False, _base_storage=None):
    """Diagnostic provenance, not a proof of a dynamic branch destination.

    Follow exact register copies along a single predecessor path. A load
    from an initially relocated slot is distinguished from general memory;
    even a proven slot can change and remains an unresolved branch target.
    """
    reg=seen[pc]['operands']['rn'] if register is None else register
    cur=pc;visited=set()
    for _ in range(budget):
        if (cur,reg) in visited:return 'cycle'
        visited.add((cur,reg))
        if cur in roots:return 'incoming-register'
        parents=predecessors.get(cur,())
        if len(parents)!=1:return 'ambiguous-predecessors' if parents else 'incoming-register'
        prev=next(iter(parents));i=seen[prev];op=i['op'];o=i['operands']
        if _base_diagnostic and relocations.overlap(prev,4):return 'relocated-instruction'
        if _writes_rd(op,o):
            if o['rd']==reg:
                if (_base_diagnostic and op in ('ADD','SUB') and
                        o['width']==64 and o['rn']==31):return 'stack-address'
                if (op=='ORR_REG' and o['width']==64 and o['rn']==31 and o['rm']!=31
                        and not o['invert'] and not o['amount'] and not o['shift']):reg=o['rm']
                else:return 'register-definition'
        elif op in ('LDR','LDR_LITERAL','LDP','STR','STP','VLDR','VSTR','VLDP','VSTP'):
            if op!='LDR_LITERAL' and o.get('mode',2) in (1,3) and o['rn']==reg:
                return 'register-definition'
            if (op in ('LDR','LDR_LITERAL') and o['rt']==reg) or (op=='LDP' and reg in (o['rt'],o['rt2'])):
                if _load_evidence is not None:_load_evidence.append((prev,op,o,reg))
                address=None
                if op=='LDR_LITERAL' and o['bytes']==8:address=o['address']
                elif op=='LDR' and o['bytes']==8 and o.get('mode',2) in (0,2) and 'rm' not in o:
                    base=prove_address_before(prev,o['rn'],seen,predecessors,roots,
                                              relocations=relocations if _base_diagnostic else None)
                    if base is not None:address=(base+o['offset'])&MASK
                if address is not None and address%8==0:
                    matches=relocations.overlap(address,8)
                    if len(matches)==1 and matches[0]['target']==address and matches[0]['type'] in (257,1025,1026,1027):
                        if _base_storage is not None:
                            if relocated_readonly_pointer(image,address,relocations) is not None:
                                storage='readonly-local-pointer'
                            elif _readonly_backed(image,address,8):
                                storage='readonly-without-local-proof'
                            elif any('w' in s.flags and s.va<=address and address+8<=s.va+s.memsz
                                     for s in image.segments):
                                storage='writable-mapped'
                            else:
                                storage='other-without-readonly-backing'
                            _base_storage[storage]+=1
                        return 'relocated-slot'
                # A double load is compatible with an object/vtable lookup,
                # but also with many unrelated data structures. Do not infer
                # type identity or a finite dynamic target set.
                if inspect_base and op=='LDR' and o['bytes']==8:
                    if o['rn']==31:return 'stack-loaded'
                    if 'rm' in o:return 'indexed-memory-loaded'
                    if o.get('mode',2) in (0,2) and o['offset']>=0 and o['offset']%8==0:
                        evidence=[] if double_read_storage is not None else None
                        base_origin=indirect_origin(image,prev,seen,predecessors,roots,relocations,
                                                   budget=budget,register=o['rn'],inspect_base=False,
                                                   _load_evidence=evidence)
                        if base_origin in ('memory-loaded','relocated-slot'):
                            if evidence is not None:
                                storage=_first_read_storage(image,evidence[0],seen,predecessors,roots,relocations)
                                double_read_storage[storage]+=1
                                if storage=='unproven-base' and double_read_base_origins is not None:
                                    first_pc,_,first_operands,_=evidence[0]
                                    # Observed provenance only: do not assign a value
                                    # to a load, call result, or register at a join.
                                    origin=indirect_origin(image,first_pc,seen,predecessors,roots,relocations,
                                        budget=budget,register=first_operands['rn'],
                                        inspect_base=False,_base_diagnostic=True,
                                        _base_storage=double_read_relocated_bases)
                                    double_read_base_origins[origin]+=1
                            return 'double-memory-loaded'
                return 'memory-loaded'
        elif op in ('BL','BLR','SVC'):return 'call-or-trap-boundary'
        elif op=='MRS':
            if o['rt']==reg:return 'register-definition'
        elif not _preserves_gprs(op,o):return 'unknown-write'
        cur=prev
    return 'trace-budget'


def prove_zero_extended_before(pc, reg, seen, predecessors, roots, budget=256, *, relocations=None):
    """All known predecessor paths must establish a 32-bit GPR write.

    A CMP Wn alone says nothing about the upper half of Xn. Calls, roots,
    ambiguous writes and budget exhaustion invalidate the proof.
    """
    if reg==31:return False
    pending=[pc];visited=set();proved=False;work=0
    while pending:
        at=pending.pop()
        if at in visited:continue
        if at in roots or len(visited)>=budget:return False
        visited.add(at);parents=predecessors.get(at,())
        if not parents:return False
        for prev in parents:
            work+=1
            if work>budget:return False
            if relocations is not None and relocations.overlap(prev,4):return False
            i=seen[prev];op=i['op'];o=i['operands']
            if _writes_rd(op,o):
                if o['rd']==reg:
                    if o.get('width')!=32:return False
                    proved=True;continue
            elif op in ('LDR','LDR_LITERAL','LDP','STR','STP','VLDR','VSTR','VLDP','VSTP'):
                if op!='LDR_LITERAL' and o.get('mode',2) in (1,3) and o['rn']==reg:return False
                if op in ('LDR','LDR_LITERAL') and o['rt']==reg:
                    if o.get('width')!=32:return False
                    proved=True;continue
                if op=='LDP' and reg in (o['rt'],o['rt2']):
                    if o['bytes']!=4 or o.get('signed',False):return False
                    proved=True;continue
            elif op=='MRS':
                if o['rt']==reg:return False
            elif not _preserves_gprs(op,o):return False
            pending.append(prev)
    return proved


def recover_shared_switch(image, trace, executable, relocations, zero_extended):
    """Guarded signed word table using one ADR/ADRP+ADD base.

    Handle either order of the final unshifted X-register ADD. The guard
    bounds the index; a 64-bit index following a W comparison additionally
    requires an independent upper-half-zero proof at the compare.
    """
    if len(trace) not in (6,7) or [i['op'] for i in trace[:2]]!=['SUBS','B.cond']:
        return None
    cmp,guard=(i['operands'] for i in trace[:2]);index=cmp['rn']
    if cmp['rd']!=31 or index==31 or cmp['width'] not in (32,64) or guard['cond'] not in (2,8):return None
    count=cmp['imm']+(guard['cond']==8)
    if not 1<=count<=256:return None
    a=trace[2];o=a['operands'];pos=3
    if a['op']=='ADR' and o['rd'] not in (31,index):base=o['rd'];address=o['address']
    elif a['op']=='ADRP' and o['rd'] not in (31,index) and len(trace)==7:
        nxt=trace[3];d=nxt['operands'];pos=4
        if nxt['op']!='ADD' or d['width']!=64 or d['rn']!=o['rd'] or d['rd'] in (31,index):return None
        base=d['rd'];address=(o['address']+d['imm'])&MASK
    else:return None
    if [i['op'] for i in trace[pos:]]!=['LDR','ADD_REG','BR']:return None
    load,add,branch=(i['operands'] for i in trace[pos:]);dest=load['rt'];option=load.get('option')
    if (load['rn']!=base or dest in (31,base) or load.get('rm')!=index or option not in (2,3,6,7)
            or load.get('amount')!=2 or load['bytes']!=4 or not load['signed'] or load['width']!=64):return None
    if cmp['width']==32 and option in (3,7) and not zero_extended(index):return None
    if ({add['rn'],add['rm']}!={base,dest} or add['width']!=64 or add['shift']!=0 or
            add['amount']!=0 or add['rd']==31 or branch['rn']!=add['rd']):return None
    size=4*count
    if not any('r' in s.flags and 'w' not in s.flags and 'x' not in s.flags and
               s.va<=address and address+size<=s.va+len(s.data) for s in image.segments):return None
    if relocations.overlap(address,size):return None
    data=image.read(address,size)
    targets=sorted({(address+off)&MASK for off, in struct.iter_unpack('<i',data)})
    return targets if all(executable(t) for t in targets) else None


SWITCH_TRACE_LIMIT=40
SWITCH_SCHEDULE_LIMIT=24


def _switch_value_survives(ins, *regs):
    # The unsigned guard has already been consumed. Do not cross a control
    # transfer or infer the effects of unknown or multiple destinations.
    op=ins['op'];o=ins['operands']
    if ins['flow']!='next':return False
    if op in ('LDR','STR','LDP','STP','VLDR','VSTR','VLDP','VSTP'):
        # No writeback; only integer loads write GPR destinations.
        if o.get('mode',2) not in (0,2):return False
        if op=='LDR':return o['rt'] not in regs
        if op=='LDP':return o['rt'] not in regs and o['rt2'] not in regs
        return True
    if op=='LDR_LITERAL':return o['rt'] not in regs
    return _preserves_gprs(op,o) or (_writes_rd(op,o) and o['rd'] not in regs)


def _guard_value_survives(ins, index):
    op=ins['op'];o=ins['operands']
    if op=='B':return True  # caller verifies the exact incoming branch edge
    # No change to the compared value or NZCV until the guard consumes it.
    if o.get('set_flags',False) or op in ('ADDS','SUBS','ADDS_REG','SUBS_REG',
            'ADDS_EXT','SUBS_EXT','ANDS_REG','ANDS_IMM','CCMP','CCMN',
            'FP_COMPARE','FP_CCMP'):
        return False
    return _switch_value_survives(ins,index)


def _switch_preceding_step(trace, end, earliest, matches, survives):
    # Permit a bounded sequence of scheduled, independently checked writes.
    for pos in range(end-1,max(earliest-1,end-SWITCH_SCHEDULE_LIMIT-2),-1):
        ins=trace[pos]
        if matches(ins):return pos
        if not survives(ins):return None
    return None


def prove_low_word_alias_before(pc, alias, index, seen, predecessors, roots,
                                relocations, budget=128):
    """Prove low-word equality at the comparison across every known path.

    True means the alias is also zero-extended; False means only the low
    word is proved; None means no proof. Do not cross calls, roots, writes
    to the compared register, or an unknown register effect.
    """
    if alias==index or alias==31 or index==31:return None
    pending=[pc];visited=set();wide=True;proved=False;work=0
    while pending:
        at=pending.pop()
        if at in visited:continue
        if at in roots or len(visited)>=budget:return None
        visited.add(at);parents=predecessors.get(at,())
        if not parents:return None
        for prev in parents:
            work+=1
            if work>budget or relocations.overlap(prev,4):return None
            ins=seen[prev];op=ins['op'];o=ins['operands']
            if _writes_rd(op,o) and o['rd']==alias:
                copy=(op=='ORR_REG' and o['rn']==31 and o['rm']==index and
                      not o['invert'] and not o['shift'] and not o['amount'])
                low_mask=(op=='AND_IMM' and o['rn']==index and o['imm']==0xffffffff)
                low_extract=(op=='UBFM' and o['rn']==index and o['r']==0 and o['s']==31)
                if not (copy or low_mask or low_extract):return None
                wide=wide and (o['width']==32 or low_mask or low_extract)
                proved=True;continue
            if op in ('B','B.cond','CBZ','CBNZ','TBZ','TBNZ'):
                pending.append(prev);continue
            if not _switch_value_survives(ins,alias,index):return None
            pending.append(prev)
    return wide if proved else None


def recover_interleaved_switch(image, trace, executable, relocations, address_before, zero_extended,
                               *, alias_before=None):
    """Guarded signed-word or compact unsigned table with scheduled gaps.

    Model only image-relative bases and aliases of the compared index. No
    arithmetic on a bounded index, unknown writes, mutable table reads, or
    ambiguous entry paths are permitted. The caller validates every edge.
    Recognized writes erase any previously tracked fact for their destination.
    """
    if not 5<=len(trace)<=SWITCH_TRACE_LIMIT or trace[0]['op']!='SUBS':return None
    cmp=trace[0]['operands'];index=cmp['rn']
    if cmp['rd']!=31 or index==31 or cmp['width'] not in (32,64):return None
    # Only traverse intervening instructions that preserve NZCV and the
    # compared GPR. The CFG caller checks the exact incoming branch edge.
    guard_pos=1
    while guard_pos<min(len(trace)-3,9) and trace[guard_pos]['op']!='B.cond':
        if not _guard_value_survives(trace[guard_pos],index):return None
        guard_pos+=1
    if guard_pos>=len(trace)-3 or trace[guard_pos]['op']!='B.cond':return None
    guard=trace[guard_pos]
    cond=guard['operands']['cond']
    next_pc=trace[guard_pos+1]['pc']
    taken=guard['target']==next_pc
    fallthrough=((guard['pc']+4)&MASK)==next_pc
    # Exactly one successor must enter the table trace. LO/LS on the taken
    # arm are complements of HS/HI on the fallthrough arm.
    if taken==fallthrough or cond not in ((3,9) if taken else (2,8)):return None
    count=cmp['imm']+(cond in (8,9))
    if not 1<=count<=256:return None
    if trace[-1]['op']!='BR':return None
    branch=trace[-1]['operands']
    add_pos=_switch_preceding_step(trace,len(trace)-1,guard_pos+2,
        lambda i:i['op'] in ('ADD_REG','ADD_EXT') and i['operands']['rd']==branch['rn'],
        lambda i:_switch_value_survives(i,branch['rn']))
    if add_pos is None:return None
    add=trace[add_pos]['operands']
    extended=trace[add_pos]['op']=='ADD_EXT'
    def late_code_base(i):
        if not extended or i['flow']!='next' or add['rn'] in (31,add['rm']):return False
        op=i['op'];o=i['operands']
        return (op in ('ADR','ADRP','ADD') and o['rd']==add['rn'] and
                (op!='ADD' or (o['width']==64 and o['rn']==o['rd'])))
    load_pos=_switch_preceding_step(trace,add_pos,guard_pos+1,
        lambda i:(i['op']=='LDR' and 'rm' in i['operands'] and
                  i['operands']['rt'] in (add['rn'],add['rm'])),
        lambda i:_switch_value_survives(i,add['rn'],add['rm']) or late_code_base(i))
    if load_pos is None:return None
    load=trace[load_pos]['operands']
    base=load['rn'];dest=load['rt'];size=load['bytes']
    if (base==31 or dest in (31,base) or size not in (1,2,4) or
            load.get('amount')!=size.bit_length()-1 or load.get('offset')!=0 or
            load.get('option') not in (2,3,6,7)):
        return None
    if add['width']!=64 or add['rd']==31 or branch['rn']!=add['rd']:return None
    if size==4:
        if (not load['signed'] or load['width']!=64 or trace[add_pos]['op']!='ADD_REG' or
                {add['rn'],add['rm']}!={base,dest} or add['shift'] or add['amount']):
            return None
        code_reg=base
    else:
        code_reg=add['rn']
        if (load['signed'] or load['width']!=32 or trace[add_pos]['op']!='ADD_EXT' or
                add['rm']!=dest or code_reg in (31,dest) or add['option'] not in (2,6) or
                add['amount']!=2):
            return None
    # None = inherited full-width state of the original W comparison;
    # True = proven zero-extended/bounded in all 64 bits.
    bounded={index:True if cmp['width']==64 else None}
    bases={};clobbered=set()
    def inherited_bound(reg):
        if reg not in bounded and reg not in clobbered and alias_before is not None:
            wide=alias_before(reg,index)
            if wide is not None:
                bounded[reg]=True if wide or cmp['width']==64 else None
        return reg in bounded
    # Track writes between CMP and its guard too: a scheduled instruction
    # can replace an inherited base or alias without touching NZCV.
    for ins in trace[1:guard_pos]+trace[guard_pos+1:load_pos]:
        op=ins['op'];o=ins['operands']
        if op=='B' or (ins['flow']=='next' and _preserves_gprs(op,o)):continue
        if ins['flow']!='next':return None
        if op in ('STR','STP') and o.get('mode',2) in (0,2):continue
        # Ignore the value of an unrelated load, not its destination.
        # Address writeback can clobber a second register; stop there.
        if op in ('LDR','LDR_LITERAL') and o.get('mode',2) in (0,2):
            rd=o['rt']
        elif _writes_rd(op,o):rd=o['rd']
        else:return None
        if rd==31:return None
        addr=None;is_bounded=False;wide=None
        if op in ('ADR','ADRP'):
            addr=o['address']
        elif op=='ADD' and o['width']==64 and o['rn']!=31:
            if o['rn'] in bases:addr=(bases[o['rn']]+o['imm'])&MASK
            elif o['rn'] not in clobbered:
                inherited=address_before(o['rn'])
                if inherited is not None:addr=(inherited+o['imm'])&MASK
        elif (op=='ORR_REG' and o['rn']==31 and not o['invert'] and
              not o['amount'] and not o['shift']):
            source=o['rm']
            if inherited_bound(source):
                is_bounded=True;wide=True if o['width']==32 else bounded[source]
            if o['width']==64 and source in bases:addr=bases[source]
        elif (op=='AND_IMM' and inherited_bound(o['rn']) and
              (o['width']==32 or o['imm']<=0xffffffff or bounded[o['rn']] is True)):
            # Bit masking cannot increase a nonnegative bounded index.
            # A W write or low-32 mask also establishes full-width bounds.
            is_bounded=True;wide=True
        elif (op=='UBFM' and inherited_bound(o['rn']) and o['r']==0 and
              (o['width']==32 or o['s']<=31 or bounded[o['rn']] is True)):
            # UBFX/UXTW with lsb=0 is a low-bit mask, not a rotation.
            is_bounded=True;wide=True
        bases.pop(rd,None);bounded.pop(rd,None);clobbered.add(rd)
        if addr is not None:bases[rd]=addr
        if is_bounded:bounded[rd]=wide
    reg=load.get('rm')
    if not inherited_bound(reg):return None
    if load['option'] in (3,7) and bounded[reg] is not True and not zero_extended(index):return None
    def known_base(reg):
        if reg in bases:return bases[reg]
        return address_before(reg) if reg not in clobbered else None
    address=known_base(base)
    if address is None:return None
    code_base=address if code_reg==base else known_base(code_reg)
    for ins in trace[load_pos+1:add_pos]:
        if late_code_base(ins):
            o=ins['operands']
            if ins['op'] in ('ADR','ADRP'):code_base=o['address']
            elif code_base is not None:code_base=(code_base+o['imm'])&MASK
    if code_base is None:return None
    span=count*size
    if not _readonly_backed(image,address,span) or relocations.overlap(address,span):return None
    data=image.read(address,span)
    if size==4:
        offsets=(off for off, in struct.iter_unpack('<i',data))
    else:
        offsets=(off*4 for off, in struct.iter_unpack('<B' if size==1 else '<H',data))
    targets=sorted({(code_base+off)&MASK for off in offsets})
    return targets if all(executable(t) for t in targets) else None
