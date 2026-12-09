# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline classification and initial pointer-table coverage, never edge proof."""
from bisect import bisect_left
from collections import Counter, defaultdict
from inspect_image import require


def exception_encoding(word, guest_cpu=None):
    # Arm DDI0602: permanently undefined UDF, and top-level op1=0011
    # unallocated in A64. The latter is gated by the explicit guest model.
    if word >> 16 == 0:
        return 'UDF'
    if guest_cpu == 'cortex-a57' and (word >> 25) & 15 == 3:
        return 'A64-unallocated-major-group'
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
