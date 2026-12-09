# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-check private reverse-engineering inventories against original NSOs.

An encoded BL/BLR/B inside an FDE is evidence of bytes, not of execution.
Do not add roots, certify indirect destinations or suppress CFG failures here.
"""
import csv
import io
import json
import struct
from collections import Counter
from zipfile import ZipFile, BadZipFile
from inspect_image import ImageError, require
from recover_targets import recognize_plt, RelocationIndex

MAX_MEMBER=32<<20
MAX_ROWS=500_000
WORD=struct.Struct('<I')


def rows(z,name,columns):
    info=z.getinfo(name)
    require(info.file_size<=MAX_MEMBER,'oversized dossier member')
    with z.open(info) as raw, io.TextIOWrapper(raw,encoding='utf-8',newline='') as stream:
        reader=csv.DictReader(stream,delimiter='\t')
        require(reader.fieldnames==columns,'unexpected dossier columns')
        for n,row in enumerate(reader,1):
            require(n<=MAX_ROWS and None not in row and
                    all(v is not None for v in row.values()),'malformed dossier row')
            yield row


def address(s):
    require(isinstance(s,str) and s.startswith('0x') and 2<len(s)<=18 and
            all(c in '0123456789abcdefABCDEF' for c in s[2:]),'invalid dossier address')
    return int(s,16)


def inventory(z,module,digest,image,fde_ranges,plt_roots):
    require(len(z.infolist())<=2000 and len(set(z.namelist()))==len(z.infolist()),
            'duplicate or excessive dossier members')
    prefix=module+'/input/'
    info=z.getinfo('original_validation.json')
    require(info.file_size<=1<<20,'oversized dossier identity')
    identity=json.loads(z.read(info))
    require(isinstance(identity,dict) and isinstance(identity.get(module),dict) and
            identity[module].get('sha256')==digest,'dossier NSO identity mismatch')
    text=[s for s in image.segments if 'x' in s.flags]
    require(len(text)==1,'dossier requires one executable segment')
    seg=text[0]
    member=z.getinfo(prefix+'text.bin')
    require(member.file_size==len(seg.data) and member.file_size<=MAX_MEMBER and
            z.read(member)==seg.data,'dossier text differs from original')
    ranges={}
    for r in rows(z,prefix+'functions.tsv',['start','end_exclusive','size','fde','symbol']):
        lo,hi=address(r['start']),address(r['end_exclusive'])
        require(lo not in ranges and str(hi-lo)==r['size'] and
                seg.va<=lo<hi<=seg.va+len(seg.data) and not (lo|hi)&3,'invalid dossier FDE')
        ranges[lo]=hi
    require(len(ranges)==len(fde_ranges) and set(ranges.items())==set(fde_ranges)
            and identity[module].get('fde')==len(ranges),'dossier FDE mismatch')
    plt={}
    relocations=RelocationIndex(image.relocations)
    for r in rows(z,prefix+'plt.tsv',['address','symbol']):
        pc=address(r['address'])
        entry=recognize_plt(image,pc,relocations)
        require(pc not in plt and entry is not None and
                image.symbols[entry['symbol_index']]['name']==r['symbol'],
                'dossier PLT symbol or relocation mismatch')
        plt[pc]=r['symbol']
    require(set(plt)==set(plt_roots),'dossier PLT root inventory mismatch')
    sites={}; other=set()
    def check(row,external=False):
        owner,pc=address(row['function']),address(row['instruction'])
        require(owner in ranges and owner<=pc<ranges[owner] and pc%4==0 and
                seg.va<=pc<=seg.va+len(seg.data)-4 and pc not in sites,
                'invalid/duplicate dossier instruction owner')
        word=WORD.unpack_from(seg.data,pc-seg.va)[0]
        kind='external_branch' if external else row['kind']
        require(kind in ('external_branch','fde','plt','other','indirect'),'invalid dossier edge kind')
        if kind=='indirect':
            require(row['target']=='indirect' and word&0xfffffc1f==0xd63f0000 and
                    row['symbol_or_register']==f'x{(word>>5)&31}','dossier BLR mismatch')
            target=None
        else:
            target=address(row['target'])
            imm=word&0x3ffffff
            if imm&0x2000000:imm-=1<<26
            require(word>>26==(5 if external else 0x25) and pc+4*imm==target,
                    'dossier direct edge mismatch')
            if external:
                require(not owner<=target<ranges[owner],'dossier branch is not external to FDE')
            if kind=='fde':require(target in ranges,'dossier FDE call target mismatch')
            if kind=='plt':
                require(target in plt and row['symbol_or_register']==plt[target],
                        'dossier PLT call mismatch')
            if kind=='other':
                require(target not in ranges and target not in plt,
                        'dossier other call aliases indexed entry')
                other.add(target)
        sites[pc]=(kind,target)
    for r in rows(z,prefix+'calls.tsv',['function','instruction','target','symbol_or_register','kind']):
        check(r)
    for r in rows(z,prefix+'external_branches.tsv',['function','instruction','target','symbol']):
        check(r,True)
    # Independently enumerate every encoded BL/BLR and external B in the
    # verified FDE spans. A truncated but otherwise valid TSV cannot pass.
    # These are raw encoding sites, not proof that inline data executes.
    count=0
    view=memoryview(seg.data)
    last=seg.va
    for lo,hi in sorted(ranges.items()):
        require(lo>=last,'overlapping dossier FDE spans')
        last=hi
        for pc,(word,) in zip(range(lo,hi,4),struct.iter_unpack('<I',view[lo-seg.va:hi-seg.va])):
            if word>>26==0x25 or word&0xfffffc1f==0xd63f0000:
                expected=True
            elif word>>26==5:
                imm=word&0x3ffffff
                if imm&0x2000000:imm-=1<<26
                expected=not lo<=pc+4*imm<hi
            else:expected=False
            if expected:
                require(pc in sites,'missing encoded edge in dossier')
                count+=1
    require(count==len(sites),'dossier raw edge inventory mismatch')
    return sites,dict(fde=len(ranges),plt=len(plt),records=len(sites),
                      raw_edge_inventory_complete=True,
                      kinds=dict(sorted(Counter(k for k,_ in sites.values()).items())),
                      other_call_targets=len(other))


def compare_graph(sites,graph):
    """Account for every catalog edge, without changing any CFG result."""
    needed=set(sites)
    needed.update(t for _,t in sites.values() if t is not None)
    decoded={}
    for ins in graph['instructions']:
        pc=ins['pc']
        if pc in needed:decoded[pc]=ins['op']
    unresolved={x['pc'] for x in graph['unresolved']
                if x['kind'] in ('indirect','indirect_call')}
    recovered={x['pc'] for key in ('recovered_indirect','recovered_target_sets','recovered_switches')
               for x in graph.get(key,())}
    counts=Counter(); missing=Counter(); gaps=[]
    for pc,(kind,target) in sites.items():
        op=decoded.get(pc)
        expected='B' if kind=='external_branch' else 'BLR' if target is None else 'BL'
        if op is None:
            counts['site_not_decoded']+=1
            missing[kind]+=1
            gaps.append(dict(pc=pc,kind=kind,target=target,reason='site-not-decoded'))
        elif op!=expected:
            counts['site_decode_mismatch']+=1
            gaps.append(dict(pc=pc,kind=kind,target=target,reason='site-decode-mismatch',decoded_op=op))
        else:
            counts['site_decoded']+=1
            if target is None:
                state=('indirect_recovered' if pc in recovered and pc not in unresolved else
                       'indirect_unresolved' if pc in unresolved else 'indirect_unaccounted')
                counts[state]+=1
                if state=='indirect_unaccounted':gaps.append(dict(pc=pc,kind=kind,reason=state))
            else:
                counts['direct_target_decoded' if target in decoded else 'direct_target_not_decoded']+=1
                if target not in decoded:
                    gaps.append(dict(pc=pc,kind=kind,target=target,reason='direct-target-not-decoded'))
                elif decoded[target]=='UNSUPPORTED':
                    counts['direct_target_unsupported']+=1
    require(sum(counts[k] for k in ('site_not_decoded','site_decode_mismatch','site_decoded'))==len(sites),
            'dossier site accounting mismatch')
    return dict(counts=dict(sorted(counts.items())),missing_site_kinds=dict(sorted(missing.items())),gaps=sorted(gaps,key=lambda x:x['pc']))


def audit_catalog(path,module,digest,image,fde_ranges,plt_roots,graph):
    try:
        with ZipFile(path) as z:
            sites,report=inventory(z,module,digest,image,fde_ranges,plt_roots)
        report.update(compare_graph(sites,graph))
        report['provenance']='byte-validated-catalog-not-dynamic-target-proof'
        return report
    except (BadZipFile,KeyError,UnicodeError,ValueError,csv.Error) as exc:
        if isinstance(exc,ImageError):raise
        raise ImageError(f'invalid dossier catalog: {exc}') from exc
