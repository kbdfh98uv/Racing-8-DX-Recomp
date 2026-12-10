# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent CFG entry bitmap and exhaustive native lookup verification.

A bitmap proves membership, not guest semantics or legitimate reachability.
The experimental loader verifies it before executing guest code. Keep maps
private; their source identity is bound by the existing artifact hashes.
"""
import hashlib
import re
from inspect_image import U64, require

MAX_SLOTS = 16_000_000
HEX_BITMAP = re.compile(r'[0-9a-f]*')
POPCOUNT_CHUNK = 8192


def spans(image):
    result=[]
    for seg in image.segments:
        if 'x' not in seg.flags:continue
        start=(seg.va+3)&~3
        count=max(0,(seg.va+len(seg.data)-start)//4)
        if count:result.append((start,count))
    require(sum(n for _,n in result)<=MAX_SLOTS,'entry bitmap slot budget exceeded')
    return result


def entry_map(image, graph):
    """Record exactly the supported decoded PCs, independently of C tables."""
    ranges=spans(image)
    parts=[bytearray((n+7)//8) for _,n in ranges]
    instructions=iter(graph['instructions']);ins=next(instructions,None)
    count=0;previous=-1
    for (start,n),bits in zip(ranges,parts):
        end=start+4*n
        while ins is not None and ins['pc']<end:
            pc=ins['pc']
            require(start<=pc and pc%4==0 and pc>previous,'invalid or duplicate CFG entry')
            previous=pc
            if ins['op']!='UNSUPPORTED':
                i=(pc-start)//4;bits[i//8]|=1<<(i%8);count+=1
            ins=next(instructions,None)
    require(ins is None,'CFG entry outside executable spans')
    return dict(format='kart-native-entry-map-1',supported=count,
                spans=[dict(start=start,slots=n,bits=bits.hex())
                       for (start,n),bits in zip(ranges,parts)])


def validated_parts(image, record, expected_count):
    require(isinstance(record,dict) and record.get('format')=='kart-native-entry-map-1' and
            type(expected_count) is int and 0<=expected_count<=MAX_SLOTS and
            type(record.get('supported')) is int and record['supported']==expected_count,
            'invalid entry bitmap identity/count')
    ranges=spans(image);parts=record.get('spans')
    require(isinstance(parts,list) and len(parts)==len(ranges),'entry bitmap span mismatch')
    result=[];count=0
    for (start,n),part in zip(ranges,parts):
        require(isinstance(part,dict) and type(part.get('start')) is int and
                type(part.get('slots')) is int and (part['start'],part['slots'])==(start,n),
                'entry bitmap span mismatch')
        raw=part.get('bits');size=(n+7)//8
        require(isinstance(raw,str) and len(raw)==2*size and
                HEX_BITMAP.fullmatch(raw) is not None,'invalid entry bitmap encoding')
        bits=bytes.fromhex(raw)
        require(not n%8 or bits[-1]>>(n%8)==0,'entry bitmap padding bits set')
        # Use machine-word popcount without making an integer the size
        # of the whole bitmap. No per-byte Python loop or sliced copy.
        view=memoryview(bits)
        count+=sum(int.from_bytes(view[i:i+POPCOUNT_CHUNK],'little').bit_count()
                   for i in range(0,len(view),POPCOUNT_CHUNK))
        result.append((start,n,bits))
    require(count==expected_count,'entry bitmap popcount mismatch')
    return result


def verify_lookup(image, record, expected_count, bias, lookup, *, check_span=None):
    parts=validated_parts(image,record,expected_count)
    return verify_validated_lookup(parts,expected_count,bias,lookup,check_span=check_span)


def verify_validated_lookup(parts, expected_count, bias, lookup, *, check_span=None):
    """Compare every aligned text address to the real native lookup function.

    Pass the exact parts and count from validated_parts. No guest code
    runs; additionally reject unaligned and boundary addresses.
    A runner may check aligned spans in one call and return the first
    mismatching PC, or None. Boundary probes still use the scalar lookup.
    A checked map is not a proof of correctness of the native function body.
    """
    require(type(bias) is int and 0<=bias<=U64 and bias%4==0,'invalid entry bitmap load bias')
    checked=0
    def check(pc,expected):
        nonlocal checked
        require(0<=pc<=U64,'entry bitmap address overflow')
        if bool(lookup(pc))!=expected:
            require(False,f'native entry map mismatch at {pc:#x}')
        checked+=1
    # Probe gaps adjacent to mapped spans only when not another span's entry.
    # All aligned text slots are checked, including every hole in the table.
    starts={start for start,_,_ in parts};ends={start+4*n for start,n,_ in parts}
    for start,n,bits in parts:
        require(bias<=U64-start-4*n+1,'entry bitmap span overflow')
        if check_span is None:
            for i in range(n):
                pc=bias+start+4*i
                check(pc,bool(bits[i//8]&(1<<(i%8))))
        else:
            mismatch=check_span(lookup,bias+start,n,bits)
            if mismatch is not None:
                require(False,f'native entry map mismatch at {mismatch:#x}')
            checked+=n
        for pc in (bias+start+1,bias+start+4*(n-1)+3):check(pc,False)
        if start not in ends and bias+start>=4:check(bias+start-4,False)
        if start+4*n not in starts and bias+start+4*n<=U64:check(bias+start+4*n,False)
    return dict(aligned_slots=sum(n for _,n,_ in parts),supported=expected_count,
                lookup_checks=checked,rejected_checks=checked-expected_count)


def map_summary(record):
    """Small digest for the private audit; no duplicate multi-MiB JSON map."""
    h=hashlib.sha256()
    for part in record['spans']:
        h.update(part['start'].to_bytes(8,'little'))
        h.update(part['slots'].to_bytes(8,'little'))
        h.update(bytes.fromhex(part['bits']))
    return dict(format=record['format'],supported=record['supported'],
                sha256=h.hexdigest(),aligned_slots=sum(p['slots'] for p in record['spans']))
