# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline classification and initial pointer-table coverage, never edge proof."""
from bisect import bisect_left
from collections import Counter, defaultdict
from inspect_image import require


def exception_encoding(word, guest_cpu=None):
    # Arm DDI0602: UDF, Reserved, top-level unallocated groups, and
    # the unallocated SIMD/FP op0=1111 major selector. Keep profile-
    # specific encoding evidence separate from runtime exception delivery.
    if word >> 16 == 0:
        return 'UDF'
    if guest_cpu == 'cortex-a57':
        group=(word >> 25) & 15
        if group in (1,3):return 'A64-unallocated-major-group'
        if group==0 and not word & (1<<31):return 'A64-reserved-group'
        if word & 0xfe000000==0xfe000000:return 'A64-unallocated-simd-fp-group'
    return None


def unknown_classification(item, guest_cpu=None):
    """Record architectural and structural facts independently of reachability."""
    encoding = exception_encoding(item['word'], guest_cpu)
    role = ('nso-metadata-prefix' if item.get('nso_prefix') else
            'pc-relative-inline-literal' if item.get('inline_literal') else None)
    return dict(exception_if_executed=encoding, structural_role=role,
                provenance='encoding-or-structural-evidence-not-exclusion-proof')


def initial_pointer_tables(mappings, writes, locate):
    """Inventory named Itanium objects and anonymous contiguous code pointers.

    The validated plan is an initial image only. Even a symbol-backed table
    can be mutated. Do not infer object type, address point, or dynamic targets.
    """
    if not mappings:
        return []
    base = mappings[0].bias
    reports = []
    for m in mappings:
        image = m.image
        symbols = defaultdict(list)
        rejected = 0
        for s in image.symbols:
            if not (s['defined'] and s['type'] == 1 and s['name'].startswith(('_ZTV', '_ZTC'))):
                continue
            lo, size = s['value'], s['size']
            hi = lo + size
            if not (0 < s['section'] < 0xff00 and size >= 8 and not (lo | size) & 7 and
                    any('w' in seg.flags and 'x' not in seg.flags and
                        seg.va <= lo < hi <= seg.va + seg.memsz for seg in image.segments)):
                rejected += 1
                continue
            symbols[(lo, hi)].append(s['name'])
        slots = {}
        for rel in image.relocations:
            if rel['type'] not in (257, 1025, 1027):
                continue  # GOT PLT slots are accounted for separately.
            addr = rel['target']
            pointer = writes.get(m.bias + addr - base)
            require(pointer is not None and addr not in slots, 'invalid pointer table relocation plan')
            slots[addr] = (pointer, locate(pointer) if pointer else None)
        addresses = sorted(slots)
        named = []
        owned = set()
        def group(lo, hi, group_slots):
            counts = Counter()
            unique = set()
            exceptional = []
            for addr in group_slots:
                pointer, target = slots[addr]
                if target is None:
                    counts['null' if not pointer else 'non-executable'] += 1
                    continue
                dest, pc, status = target
                counts[status] += 1
                unique.add((dest, pc))
                if status != 'supported':
                    exceptional.append(dict(slot=addr, target_module=dest,
                                            target_pc=pc, status=status))
            return dict(start=lo, end=hi, slots=len(group_slots),
                        counts=dict(sorted(counts.items())), unique_targets=len(unique),
                        exceptional=exceptional)
        for (lo, hi), aliases in sorted(symbols.items()):
            selected = addresses[bisect_left(addresses, lo):bisect_left(addresses, hi)]
            record = group(lo, hi, selected)
            record['symbols'] = sorted(set(aliases))
            named.append(record)
            owned.update(selected)
        anonymous = []
        run = []
        def flush():
            if len(run) >= 2:
                anonymous.append(group(run[0], run[-1] + 8, run))
            run.clear()
        for addr in addresses:
            if addr in owned or slots[addr][1] is None:
                flush()
                continue
            if run and addr != run[-1] + 8:
                flush()
            run.append(addr)
        flush()
        reports.append(dict(module=m.name, named_tables=named,
                            rejected_named_symbols=rejected, anonymous_runs=anonymous,
                            provenance='initial-relocated-pointer-candidates-not-dynamic-target-proof'))
    return reports


def structural_text_evidence(image, graph, guest_cpu=None):
    """Account for every uncovered or unsupported text word without dropping it.

    Also report *decoded* MOD0 fields as conflicts. Zero words alone establish
    only a padding candidate; even a proven inline literal is not proof that
    an independent computed transfer cannot enter it.
    """
    import struct
    from recover_targets import RelocationIndex
    reloc=RelocationIndex(image.relocations)
    structural={}
    link=getattr(image,'nso_mod0_link',None)
    if image.kind=='NSO0' and link is not None:
        mod,dynamic=link
        # The parser validates MOD0 magic and dynamic-table identity; verify
        # the full standard header is file-backed and relocation-free here.
        text=[s for s in image.segments if 'x' in s.flags]
        def backed(pc,n):return any(s.va<=pc and pc+n<=s.va+len(s.data) for s in text)
        if backed(image.entry+4,4) and not reloc.overlap(image.entry+4,4):
            if image.entry+struct.unpack('<I',image.read(image.entry+4,4))[0]==mod:
                structural[image.entry+4]='MOD0-link'
        if backed(mod,28) and not reloc.overlap(mod,28):
            raw=image.read(mod,28)
            if raw[:4]==b'MOD0' and mod+struct.unpack_from('<i',raw,4)[0]==dynamic:
                for i,field in enumerate(('magic','dynamic','bss-start','bss-end',
                                          'eh-frame-hdr-start','eh-frame-hdr-end','module-object')):
                    structural[mod+4*i]='MOD0-'+field
    for item in graph.get('inline_link_literals',()):
        structural.setdefault(item['literal'],'proved-link-literal')
    for item in graph.get('unknown_evidence',()):
        if item.get('inline_literal'):structural.setdefault(item['pc'],'unproved-link-literal')
    findings=[];counts=Counter();uncovered=0;unsupported=0
    instructions=iter(graph['instructions']);ins=next(instructions,None)
    for seg in image.segments:
        if 'x' not in seg.flags:continue
        start=(seg.va+3)&~3
        n=max(0,(seg.va+len(seg.data)-start)//4)
        if not n:continue
        for pc,(word,) in zip(range(start,start+4*n,4),
                struct.iter_unpack('<I',memoryview(seg.data)[start-seg.va:start-seg.va+4*n])):
            require(ins is None or ins['pc']>=pc,'text evidence entry ordering mismatch')
            decoded=ins is not None and ins['pc']==pc
            op=ins['op'] if decoded else None
            enc=ins['operands'].get('encoding_class') if decoded and op=='UNSUPPORTED' else None
            if decoded:ins=next(instructions,None)
            if decoded and op not in ('UNSUPPORTED','HOSTED_UNDEFINED') and pc not in structural:continue
            state='not-decoded' if not decoded else 'unlowered' if enc else 'unknown' if op=='UNSUPPORTED' else 'supported'
            uncovered+=not decoded;unsupported+=op=='UNSUPPORTED'
            role=structural.get(pc)
            if role is None and not decoded and word==0:role='zero-fill-candidate'
            evidence=enc or exception_encoding(word,guest_cpu)
            # Terminal hosted faults are native entries, not normal semantics.
            # Keep their architectural evidence visible even without a data role.
            counts[(state,role or 'none',evidence or 'none')]+=1
            findings.append(dict(pc=pc,word=word,state=state,structural_role=role,
                                 encoding=evidence))
    require(ins is None,'text evidence entry outside text')
    return dict(uncovered=uncovered,unsupported=unsupported,
                counts=[dict(state=s,structural_role=r,encoding=e,count=n)
                        for (s,r,e),n in sorted(counts.items())],findings=findings,
                provenance='structural-and-encoding-evidence-not-entry-exclusion-proof')
