#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Audit all private ExeFS modules without compiling or executing guest code."""
import argparse
import csv
import hashlib
import struct
import sys
from collections import Counter
from array import array
from bisect import bisect_left, bisect_right
import json
from itertools import islice
from operator import itemgetter
from pathlib import Path
from inspect_image import ImageError, LIMIT, parse, require
from flow_decode import GUEST_CTR_EL0
from cfg import DEFAULT_MAX_INSTRUCTIONS, discover, coverage_summary
from build_bundle import NAMES
from relocate import plan
from root_index import read_root_index
from dossier_cfg import audit_catalog
from phase9_evidence import unknown_classification, initial_pointer_tables, structural_text_evidence
from native_entry_map import entry_map, map_summary
from negligence import selected_plan
from unwind_roots import embedded_root_inventory, unwind_inventory
from relocation_roots import collect as collect_relocation_roots
from recover_targets import RelocationIndex

class _InitialTargetIndex:
    """Look up only aligned, file-backed executable words."""
    def __init__(self, mappings, graphs):
        self.graphs=graphs
        self.ranges=sorted((m.bias+s.va,m.bias+s.va+len(s.data),m.name,m.bias)
                           for m in mappings for s in m.image.segments
                           if 'x' in s.flags and s.data)
        self.starts=[r[0] for r in self.ranges]

    def locate(self, pointer):
        if pointer%4:return None
        i=bisect_right(self.starts,pointer)-1
        if i<0:return None
        lo,hi,module,bias=self.ranges[i]
        if not lo<=pointer<=hi-4:return None
        pc=pointer-bias
        decoded,_,unsupported=self.graphs[module]
        at=bisect_left(decoded,pc)
        lowering=(unsupported.get(pc,'supported') if at<len(decoded) and decoded[at]==pc
                  else 'not-decoded')
        return module,pc,lowering

def initial_plt_targets(mappings, writes, graphs, *, target_index=None):
    """Relocated initial pointers only; GOT mutation and real loader parity
    remain unproven. Never remove these sites from the strict missing list."""
    if not mappings:return []
    base=mappings[0].bias
    index=target_index if target_index is not None else _InitialTargetIndex(mappings,graphs)
    result=[]
    for m in mappings:
        if m.name not in graphs:continue
        _,sites,_=graphs[m.name]
        for site in sites:
            pointer=writes.get(m.bias+site['got']-base)
            item=dict(module=m.name,pc=site['pc'],status='not-executable')
            if pointer is None:item['status']='missing-relocation'
            elif pointer==0:item['status']='null-initial-pointer'
            else:
                entry=index.locate(pointer)
                if entry is not None:
                    dest,pc,lowering=entry
                    item.update(target_module=dest,target_pc=pc,target_lowering=lowering,
                                status='initial-decoded' if lowering!='not-decoded'
                                else 'initial-not-decoded')
            result.append(item)
    return result

def initial_relocation_entry_coverage(mappings, writes, graphs, *, target_index=None):
    """Account for every initial executable pointer and its lowering status.

    Pointer multiplicity and unique entries are separate. Even supported
    entries are not proof of any dynamic dispatch target or production ABI.
    Only exceptional candidate details are retained in this private report.
    """
    counts=Counter();by_type={};unique={};exceptional=[]
    if not mappings:return dict(counts={},by_type={},unique_entries={},exceptional_candidates=[])
    base=mappings[0].bias
    index=target_index if target_index is not None else _InitialTargetIndex(mappings,graphs)
    for m in mappings:
        for rel in m.image.relocations:
            kind=rel['type']
            if kind not in (257,1025,1026,1027):continue
            pointer=writes.get(m.bias+rel['target']-base)
            require(pointer is not None,'validated relocation write missing')
            status='non-executable'
            if pointer==0:status='null'
            else:
                entry=index.locate(pointer)
                if entry is not None:
                    dest,pc,status=entry
                    unique[(dest,pc)]=status
                    if status!='supported':
                        exceptional.append(dict(module=m.name,slot=rel['target'],relocation_type=kind,
                            target_module=dest,target_pc=pc,status=status))
            counts[status]+=1
            by_type.setdefault(str(kind),Counter())[status]+=1
    return dict(counts=dict(sorted(counts.items())),
                by_type={k:dict(sorted(v.items())) for k,v in sorted(by_type.items())},
                unique_entries=dict(sorted(Counter(unique.values()).items())),
                exceptional_candidates=exceptional,
                provenance='initial-relocated-pointers-not-dynamic-target-proof')


def initial_unknown_relocation_evidence(modules, mappings, exceptional):
    """Corroborate unknown-word evidence with the validated initial pointers.

    Never remove roots or change a lowering result. No static inbound edge
    does not rule out runtime address computation or a mutable pointer.
    """
    references={}
    for r in exceptional:
        if r['status']=='unknown':
            references.setdefault((r['target_module'],r['target_pc']),[]).append(r)
    images={m.name:m.image for m in mappings}
    items=[];counts=Counter()
    for module in modules:
        name=module['name']
        candidates=[(u,references[(name,u['pc'])]) for u in module['unknown_evidence']
                    if (name,u['pc']) in references]
        if not candidates:continue
        pcs={u['pc'] for u,_ in candidates}
        symbol_roots={s['value'] for s in images[name].symbols
                      if s['defined'] and s['type']==2 and s['value'] in pcs}
        for u,refs in candidates:
            kinds=Counter(str(r['relocation_type']) for r in refs)
            relative_only=set(kinds)=={'1027'}
            function_hint=(u['external_candidate'] or u.get('embedded_root',False)
                           or u['pc'] in symbol_roots)
            structural=u.get('nso_prefix')
            landing_pad=u.get('embedded_landing_pad',False)
            if u['incoming'] or function_hint or landing_pad or (structural and structural['overlaps_fde_hint']):
                category='control-flow-or-function-evidence'
            elif relative_only and structural:
                category='relative-reference-to-nso-prefix'
            elif relative_only and u['category']=='udf-or-data':
                category='relative-reference-to-udf-or-data'
            else:
                category='unresolved-relocation-reference'
            counts[category]+=1
            item=dict(module=name,pc=u['pc'],category=category,
                      relocation_types=dict(sorted(kinds.items())),
                      same_module_references=sum(r['module']==name for r in refs),
                      incoming_edges=len(u['incoming']),function_hint=function_hint,
                      relocation_seeded=u['relocation_candidate'])
            if u.get('embedded_root',False):item['embedded_root']=True
            if landing_pad:item['embedded_landing_pad']=True
            if structural:
                item['nso_prefix']=structural
                item['reference_modules']=dict(sorted(Counter(r['module'] for r in refs).items()))
            items.append(item)
    return dict(counts=dict(sorted(counts.items())),entries=items,
                provenance='initial-reference-evidence-not-runtime-reachability')


def is_nso_metadata_entry(image, name):
    """Identify an implicit NSO entry that starts with a MOD0-link prefix.

    NSO has no ELF-style entry field. Preserve rtld's bootstrap entry and
    every independently seeded target, including symbols and relocation roots.
    This is opt-in and does not alter the loader or generated native modules.
    """
    if image.kind!='NSO0' or name=='rtld':return False
    try:
        word,offset=struct.unpack('<II',image.read(image.entry,8))
        return word==0 and offset>=8 and offset%4==0 and image.read(image.entry+offset,4)==b'MOD0'
    except ImageError:return False

def _candidate_hits(instructions, pending):
    n=len(instructions)
    # Sparse input (including an empty root set) should not make us walk a
    # multi-million-instruction graph. Use its existing PC order, without
    # allocating a second full index. Dense input costs less in one sweep.
    if len(pending)*n.bit_length()<=n//16:
        for pc in pending:
            lo,hi=0,n
            while lo<hi:
                mid=(lo+hi)//2
                if instructions[mid]['pc']<pc:lo=mid+1
                else:hi=mid
            if lo<n and instructions[lo]['pc']==pc:yield instructions[lo]
    else:
        for ins in instructions:
            pc=ins['pc']
            if pc in pending:
                pending.remove(pc)
                yield ins
                if not pending:break

def candidate_coverage(graph, candidates):
    """Account for all candidate entry slots without certifying dynamic use."""
    pending=set(candidates)
    total=len(pending); supported=unlowered=unknown=0
    for ins in _candidate_hits(graph['instructions'],pending):
        if ins['op']!='UNSUPPORTED':supported+=1
        elif 'encoding_class' in ins['operands']:unlowered+=1
        else:unknown+=1
    return dict(candidates=total,supported=supported,unlowered=unlowered,unknown=unknown,
                not_decoded=total-supported-unlowered-unknown)

_AMBIGUOUS_FDE=object()


def _fde_owners(ranges, positions):
    """Map each queried PC to zero, one, or ambiguous original half-open FDEs.

    Only the two highest ends among intervals already started are needed:
    if the smaller end still covers the PC, at least two FDEs cover it.
    Touching ranges stay separate here even though coverage uses their union.
    """
    ranges=iter(ranges)
    pending=next(ranges,None)
    largest=None
    second_end=-1
    owners={}
    for pc in sorted(positions):
        while pending is not None and pending[0]<=pc:
            end=pending[1]
            if largest is None or end>largest[1]:
                if largest is not None:second_end=largest[1]
                largest=pending
            else:second_end=max(second_end,end)
            pending=next(ranges,None)
        if largest is None or largest[1]<=pc:owners[pc]=None
        elif second_end>pc:owners[pc]=_AMBIGUOUS_FDE
        else:owners[pc]=largest
    return owners


def _fde_branch_evidence(ranges, bounds):
    owners=_fde_owners(ranges,{pc for _,src,dst in bounds for pc in (src,dst)})
    slots=Counter()
    for gap,src,dst in bounds:
        origin,target=owners[src],owners[dst]
        if origin is _AMBIGUOUS_FDE or target is _AMBIGUOUS_FDE:
            label='overlapping-fde-endpoints'
        elif target is None:label='no-fde-at-target'
        elif target==origin:
            label='same-fde-forward-skip' if dst>=gap['end'] else 'same-fde-other'
        else:label='distinct-fde-start' if dst==target[0] else 'distinct-fde-interior'
        gap['direct_branch_fde_evidence']=label
        slots[label]+=gap['slots']
    return dict(sorted(slots.items()))


def fde_range_analysis(graph, ranges):
    """Measure FDE coverage and gaps in one sweep of sorted instructions.

    FDE intervals provide bounds, not a claim that the uncovered bytes are code.
    """
    ranges=sorted(ranges)
    merged=[]
    for lo,hi in ranges:
        if merged and lo<=merged[-1][1]:
            merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
        else:merged.append((lo,hi))
    ins=graph['instructions'];idx=0;gaps=[];counts=Counter();evidence_counts=Counter()
    direct_branch_bounds=[]
    nonreturn={site['pc'] for site in graph.get('proven_nonreturn_calls',())}
    literals={site['literal'] for site in graph.get('inline_link_literals',())}
    entries=graph.get('function_entries',()) # already sorted by discover()
    slots=inside=unsupported=0
    def record(start,end,previous):
        count=(end-start)//4
        boundary='range-start' if previous is None else previous.get('flow','unknown')
        counts[boundary]+=count
        evidence=boundary
        if previous is not None:
            if previous['pc'] in nonreturn:evidence='proven-nonreturn-call'
            elif count==1 and start in literals:evidence='inline-link-literal'
            elif previous.get('op')=='B':
                target=previous['target']
                if target==previous['pc']:evidence='self-branch'
                else:
                    at=bisect_left(entries,target)
                    if at<len(entries) and entries[at]==target:evidence='branch-to-entry-candidate'
        evidence_counts[evidence]+=count
        gap=dict(start=start,end=end,slots=count,previous_flow=boundary,boundary_evidence=evidence)
        gaps.append(gap)
        if previous is not None and previous.get('op')=='B':
            direct_branch_bounds.append((gap,previous['pc'],previous['target']))
    for lo,hi in merged:
        slots+=(hi-lo)//4
        while idx<len(ins) and ins[idx]['pc']<lo:idx+=1
        cursor=lo;previous=None
        while idx<len(ins):
            insn=ins[idx];pc=insn['pc']
            if pc>=hi:break
            if cursor<pc:record(cursor,pc,previous)
            cursor=pc+4;previous=insn;idx+=1
            inside+=1
            unsupported+=insn.get('op')=='UNSUPPORTED'
        if cursor<hi:record(cursor,hi,previous)
    require(inside<=slots,'invalid FDE coverage accounting')
    coverage=dict(hinted_slots=slots,decoded_inside=inside,unsupported_inside=unsupported,
                  unclassified_inside=slots-inside,decoded_outside=len(ins)-inside,
                  provenance='external-fde-ranges-not-code-classification')
    inventory=dict(ranges=gaps,unclassified_slots=sum(counts.values()),
                   slots_by_previous_flow=dict(sorted(counts.items())),
                   slots_by_boundary_evidence=dict(sorted(evidence_counts.items())),
                   slots_by_direct_branch_fde_evidence=_fde_branch_evidence(ranges,direct_branch_bounds),
                   provenance='fde-gap-boundaries-not-data-classification')
    return coverage,inventory


def fde_range_coverage(graph, ranges):
    return fde_range_analysis(graph,ranges)[0]


def fde_gap_inventory(graph, ranges):
    return fde_range_analysis(graph,ranges)[1]


def annotate_unknown_context(graph, ranges, relocations):
    """Describe static evidence without accepting or excluding unknown words."""
    unknown=graph['unknown_evidence']
    if not unknown:return
    idx={e['pc']:e for e in unknown}
    ins=graph['instructions']  # sorted, including unsupported reachable words
    get_pc=itemgetter('pc')
    relocs=RelocationIndex(relocations)
    if ranges is not None:
        starts=sorted(lo for lo,_ in ranges)
        ends=sorted(hi for _,hi in ranges)
    for pc,entry in idx.items():
        fde=None
        if ranges is not None:
            start_before=bisect_left(starts,pc); start_at=bisect_right(starts,pc)
            end_before=bisect_left(ends,pc); end_at=bisect_right(ends,pc)
            fde=dict(starting=start_at-start_before,
                     interior=start_before-end_at,ending=end_at-end_before)
        entry['context']=dict(fde=fde, incoming_opcodes={}, literal_reads=0,
                              literal_witnesses=[],
                              provenance='static-context-not-code-data-or-runtime-classification')
        incoming=Counter()
        for edge in entry['incoming']:
            src=edge['pc']
            n=bisect_left(ins,src,key=get_pc)
            require(n<len(ins) and ins[n]['pc']==src,'unknown edge source not decoded')
            incoming[('relocated-instruction' if relocs.overlap(src,4) else ins[n]['op'])]+=1
        entry['context']['incoming_opcodes']=dict(sorted(incoming.items()))
    # Architectural PC-relative loads provide independent read evidence.
    # Exclude instruction relocations and retain a bounded diagnostic sample.
    for row in ins:
        if row['op']!='LDR_LITERAL':continue
        o=row['operands']; start=o['address']; width=o['bytes']; pc=row['pc']
        if relocs.overlap(pc,4):continue
        for target in range(start,start+width,4):
            entry=idx.get(target)
            if entry is None:continue
            evidence=entry['context']
            evidence['literal_reads']+=1
            sample=evidence['literal_witnesses']
            if len(sample)<8:sample.append(dict(pc=pc,read_width=width,byte_offset=target-start))


def audit(exefs, max_instructions=DEFAULT_MAX_INSTRUCTIONS, check_relocations=False, root_index=None, root_policy='fde', strict_cfg=False, relocation_roots=None, skip_metadata_entry=False, *, guest_cpu=None, embedded_landing_pads=False, embedded_roots=False, dossier=None, abi_switch_roots=False, full_text_candidates=False, hosted_system=False, negligence_catalog=None, negligence_profile=None):
    require(guest_cpu is None or guest_cpu in GUEST_CTR_EL0,'unknown guest CPU profile')
    require(not hosted_system or guest_cpu=='cortex-a57','hosted system requires Cortex-A57 profile')
    require(not embedded_landing_pads or root_index is not None,
            'embedded landing pads require an external FDE index for comparison')
    require(not embedded_roots or (root_index is None and root_policy=='fde'),
            'embedded roots cannot be combined with an external index or inferred roots')
    require(dossier is None or embedded_roots,'dossier comparison requires independently validated embedded roots')
    require(not abi_switch_roots or embedded_roots,'ABI switch candidates require embedded roots')
    require(not full_text_candidates or embedded_roots,'full text candidates require embedded roots')
    use_pads=embedded_landing_pads or embedded_roots
    exefs=Path(exefs)
    require(exefs.is_dir(),'expected ExeFS directory')
    negligence=selected_plan(negligence_catalog,negligence_profile,exefs)
    require(negligence is None or (root_index is None and dossier is None),'NEGLIGENCE requires fresh analysis, not original external roots/dossier')
    if negligence is not None:check_relocations=True
    require(max_instructions>0,'invalid instruction budget')
    require((exefs/'main').exists() or (exefs/'main').is_symlink(),'missing main NSO')
    seed_roots={}; seed_digests={}; seed_counts=None
    if relocation_roots is not None:
        require(check_relocations,'relocation roots require relocation preflight')
        seed_roots,seed_digests,seed_counts=collect_relocation_roots(exefs,relocation_roots)
    images=[]; mapped_bytes=0; relocation_error=None; graphs={}
    modules=[]; totals=Counter(); opcodes=Counter(); unresolved=Counter(); words=Counter()
    for name in NAMES:
        path=exefs/name
        if not path.exists() and not path.is_symlink():continue
        try:
            require(path.is_file() and not path.is_symlink(),'invalid module file')
            require(path.stat().st_size<=LIMIT,'module too large')
            raw=path.read_bytes()
            digest=hashlib.sha256(raw).hexdigest()
            if seed_counts is not None:
                require(seed_digests.get(name)==digest,'module changed since relocation root preflight')
            im=parse(raw)
            require(im.kind=='NSO0','expected NSO0')
            if negligence is not None:negligence.apply(name,raw,im)
            if check_relocations and relocation_error is None:
                mapped_bytes+=sum(s.memsz for s in im.segments)
                if mapped_bytes>LIMIT:
                    relocation_error='combined mapped images exceed limit';images.clear();graphs.clear()
                else:images.append((name,im))
            roots=[]; root_info=None; fde_ranges=[]
            if root_index is not None:
                roots,root_info=read_root_index(root_index,name,raw,im,root_policy,include_ranges=True)
                fde_ranges=root_info.pop('fde_ranges')
            function_candidates=set(roots)
            relocation_candidates=seed_roots.get(name,set())
            roots=function_candidates|relocation_candidates
            seed_entry=not (skip_metadata_entry and is_nso_metadata_entry(im,name))
            pad_candidates=set()
            if use_pads:
                if embedded_roots:
                    embedded=embedded_root_inventory(im)
                    fde_ranges=embedded['fde_ranges']
                    embedded_fde=embedded['fde_roots']
                    embedded_plt=embedded['plt_roots']
                    roots.update(embedded_fde|embedded_plt)
                else:
                    embedded=unwind_inventory(im)
                    require(set(embedded['fde_ranges'])==set(fde_ranges),
                            'embedded FDE ranges differ from external root index')
                pad_candidates=set(embedded['landing_pads'])
                added_pad_roots=len(pad_candidates-roots-({im.entry} if seed_entry else set()))
                roots.update(pad_candidates)
            graph=discover(im,max_instructions=max_instructions,extra_roots=roots,build_blocks=False,seed_entry=seed_entry,diagnostics=True,guest_cpu=guest_cpu,compact_records=True,abi_switch_roots=abi_switch_roots,full_text_candidates=full_text_candidates,hosted_system=hosted_system)
            coverage=coverage_summary(im,graph)
            unknown=graph['unknown_evidence']
            annotate_unknown_context(graph,
                fde_ranges if root_info is not None or embedded_roots else None,im.relocations)
            for item in unknown:
                pc=item['pc']
                item['external_candidate']=pc in function_candidates
                item['relocation_candidate']=pc in relocation_candidates
                if embedded_roots:item['embedded_root']=pc in embedded_fde or pc in embedded_plt
                if use_pads:item['embedded_landing_pad']=pc in pad_candidates
                if pc==im.entry and im.nso_mod0_link and is_nso_metadata_entry(im,name):
                    # The candidate is the prefix, not the linked MOD0 magic.
                    # Record the parsed link and any independent FDE overlap,
                    # but leave roots, emitted code and readiness untouched.
                    mod0,dynamic=im.nso_mod0_link
                    item['category']='nso-prefix-root-conflict'
                    item['nso_prefix']=dict(mod0_pc=mod0,dynamic_pc=dynamic,
                        overlaps_fde_hint=(any(lo<pc+8 and pc<hi for lo,hi in fde_ranges)
                                           if root_info is not None or embedded_roots else None),
                        provenance='parsed-nso-entry-link-not-runtime-reachability')
                item['classification']=unknown_classification(item,guest_cpu)
            require(len(unknown)==coverage['unknown_encoding_slots'],'unknown evidence accounting mismatch')
            fde,gaps=(fde_range_analysis(graph,fde_ranges)
                      if root_info is not None or embedded_roots else (None,None))
            if embedded_roots:fde['provenance']='embedded-fde-ranges-not-code-classification'
            if gaps is not None:require(gaps['unclassified_slots']==fde['unclassified_inside'],'FDE gap accounting mismatch')
            if check_relocations and relocation_error is None:
                unsupported={i['pc']:('unlowered' if 'encoding_class' in i['operands'] else 'unknown')
                             for i in graph['instructions'] if i['op']=='UNSUPPORTED'}
                graphs[name]=(array('Q',(i['pc'] for i in graph['instructions'])),
                              graph['relocation_backed_plt'],unsupported)
            bad_fallthrough=[e for e in graph['unresolved']
                             if e['target'] is not None and e['kind']=='fallthrough']
            # Returns are dynamic by design; do not count them as missing static
            # branch targets. Traps need runtime semantics, not an invented edge.
            missing=[e for e in graph['unresolved'] if e['kind'] in
                     ('branch','call','indirect','indirect_call','fallthrough')]
            status='blocked' if graph['unsupported'] or bad_fallthrough or (strict_cfg and missing) else 'analyzed'
            catalog=(audit_catalog(dossier,name,digest,im,fde_ranges,embedded_plt,graph) if dossier is not None else None)
            envelope=None
            if full_text_candidates:
                envelope=dict(full_text_candidates=graph['full_text_candidates'],
                              native_entry_map=map_summary(entry_map(im,graph)),
                              structural_text_evidence=structural_text_evidence(im,graph,guest_cpu))
                require(envelope['native_entry_map']['supported']==coverage['supported_decoded_slots'] and
                        envelope['structural_text_evidence']['uncovered']==coverage['unclassified_slots'] and
                        envelope['structural_text_evidence']['unsupported']==coverage['unsupported_decoded_slots'],
                        'entry/structural coverage mismatch')
            modules.append(dict(name=name,status=status,
                                missing_static_targets=len(missing),
                                missing_target_locations=missing,
                                relocation_backed_plt=graph['relocation_backed_plt'],
                                inline_link_literals=graph['inline_link_literals'],
                                proven_nonreturn_calls=graph['proven_nonreturn_calls'],
                                branch_to_entry_candidates=graph['branch_to_entry_candidates'],
                                indirect_origin_counts=graph['indirect_origin_counts'],
                                double_read_first_storage=graph['double_read_first_storage'],
                                double_read_relocated_base_storage=graph['double_read_relocated_base_storage'],
                                double_read_unproven_base_origins=graph['double_read_unproven_base_origins'],
                                indirect_sites=graph['indirect_sites'],unknown_evidence=unknown,
                                fde_gap_inventory=gaps,
                                missing_target_counts=dict(Counter(e['kind'] for e in missing)),
                                root_index=root_info,relocation_root_count=len(relocation_candidates),
                                implicit_entry_seeded=seed_entry,
                                input_sha256=digest,coverage=coverage,
                                unresolved_fallthrough=bad_fallthrough,
                                recovered_switches=graph['recovered_switches'],
                                recovered_target_sets=graph['recovered_target_sets'],
                                fde_range_coverage=fde,
                                candidate_coverage=dict(external=candidate_coverage(graph,function_candidates),
                                                        relocation=candidate_coverage(graph,relocation_candidates))))
            if catalog is not None:modules[-1]['dossier_catalog']=catalog
            if abi_switch_roots:modules[-1]['abi_switch_candidates']=graph['abi_switch_candidates']
            if envelope is not None:modules[-1].update(envelope)
            if embedded_roots:
                modules[-1]['embedded_roots']=dict(fde=candidate_coverage(graph,embedded_fde),
                    plt=candidate_coverage(graph,embedded_plt),
                    provenance='embedded-fde-and-validated-veneers-not-dynamic-target-proof')
            if use_pads:
                modules[-1]['embedded_landing_pads']=dict(fde_ranges=len(fde_ranges),
                    added_roots=added_pad_roots,coverage=candidate_coverage(graph,pad_candidates),
                    provenance='embedded-lsda-metadata-not-runtime-exception-coverage')
            for key in ('executable_aligned_slots','decoded_slots','supported_decoded_slots',
                        'unsupported_decoded_slots','unclassified_slots','recognized_unlowered_slots',
                        'unknown_encoding_slots'):
                totals[key]+=coverage[key]
            opcodes.update(coverage['opcode_counts']);unresolved.update(coverage['unresolved_counts'])
            words.update(f"0x{i['word']:08x}" for i in coverage['unsupported_locations'])
            del raw,im,graph
        except (OSError,ImageError,UnicodeError,csv.Error) as exc:
            modules.append(dict(name=name,status='error',error=str(exc)))
    if seed_counts is not None:
        require(set(seed_digests)=={m['name'] for m in modules},'module inventory changed since relocation preflight')
    errors=sum(m['status']=='error' for m in modules)
    blocked=sum(m['status']=='blocked' for m in modules)
    report=dict(format='kart-exefs-audit-1',modules=modules,modules_analyzed=len(modules)-errors,
                modules_blocked=blocked,modules_error=errors,
                totals=dict(totals),opcode_counts=dict(opcodes),unresolved_counts=dict(unresolved),
                unsupported_word_counts=dict(words),coverage_complete=False,
                production_ready=False,strict_cfg=strict_cfg,skip_metadata_entry=skip_metadata_entry,
                missing_static_targets=sum(m.get('missing_static_targets',0) for m in modules))
    if negligence is not None:report['negligence']=negligence.manifest
    if guest_cpu is not None:report['guest_cpu']=guest_cpu
    if use_pads:report['embedded_landing_pads']=True
    if embedded_roots:report['embedded_roots']=True
    if abi_switch_roots:report['abi_switch_roots']=True
    if full_text_candidates:report['full_text_candidates']=True
    if hosted_system:report['hosted_system']=True
    if seed_counts is not None:
        report['relocation_roots']=dict(policy=relocation_roots,counts=seed_counts,
                                       provenance='initial-pointers-not-proven-dynamic-edges')
    if check_relocations:
        try:
            require(not errors,'relocation preflight requires all modules to parse and analyze')
            require(relocation_error is None,relocation_error)
            mappings,size,_,writes=plan(images)
            report['relocation_preflight']=dict(status='validated',mapped_bytes=size,writes=len(writes))
            target_index=_InitialTargetIndex(mappings,graphs)
            targets=initial_plt_targets(mappings,writes,graphs,target_index=target_index)
            report['initial_plt_targets']=targets
            report['initial_plt_target_counts']=dict(Counter(t['status'] for t in targets))
            report['initial_plt_target_lowering_counts']=dict(sorted(Counter(
                t['target_lowering'] for t in targets if 'target_lowering' in t).items()))
            initial=initial_relocation_entry_coverage(mappings,writes,graphs,target_index=target_index)
            report['initial_relocation_entry_coverage']=initial
            report['initial_pointer_tables']=initial_pointer_tables(mappings,writes,target_index.locate)
            report['initial_unknown_relocation_evidence']=initial_unknown_relocation_evidence(
                modules,mappings,initial['exceptional_candidates'])
        except ImageError as exc:
            report['relocation_preflight']=dict(status='blocked',error=str(exc))
    return report

def write_report(report, stream):
    """Write the same indented JSON without materializing it all at once."""
    chunks=json.JSONEncoder(sort_keys=True,indent=2).iterencode(report)
    # Coalesce small encoder tokens to avoid one stream write per token.
    while True:
        batch=list(islice(chunks,4096))
        if not batch:break
        stream.write(''.join(batch))
    stream.write('\n')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',required=True,type=Path)
    p.add_argument('--max-instructions',type=int,default=DEFAULT_MAX_INSTRUCTIONS)
    p.add_argument('--relocations',action='store_true',help='also validate experimental cross-module relocation plan')
    root_sources=p.add_mutually_exclusive_group()
    root_sources.add_argument('--root-index',type=Path,help='private inputs directory containing module metadata.json and functions.tsv')
    root_sources.add_argument('--embedded-roots',action='store_true',
                              help='derive FDE starts, exception destinations and validated PLT roots from the NSOs')
    p.add_argument('--root-policy',choices=('fde','all'),default='fde')
    p.add_argument('--strict-cfg',action='store_true',help='fail on unresolved static branches/calls as well as unsupported instructions')
    p.add_argument('--relocation-roots',choices=('plt','all'),help='seed candidate executable addresses from initial validated relocation writes')
    p.add_argument('--skip-metadata-entry',action='store_true',help='omit implicit non-rtld NSO MOD0 metadata root; retain all independent roots')
    p.add_argument('--guest-cpu',choices=GUEST_CTR_EL0,help='evaluate explicit experimental guest cache type')
    p.add_argument('--embedded-landing-pads',action='store_true',
                   help='seed validated embedded exception destinations after exact FDE index comparison')
    p.add_argument('--dossier',type=Path,help='private full ExeFS dossier ZIP: compare byte-validated edges against strict graph')
    p.add_argument('--abi-switch-roots',action='store_true',help='seed independent candidate switch entries under an AAPCS64 hypothesis; never certify those edges')
    p.add_argument('--full-text-candidates',action='store_true',help='cover all decoder-supported aligned text addresses as independent candidates, not certified runtime edges')
    p.add_argument('--hosted-system',action='store_true',help='experimental coherent RAM and terminal undefined-instruction model; not production')
    p.add_argument('--negligence-catalog',type=Path,help='private NEGLIGENCE catalog JSON or integration ZIP')
    p.add_argument('--negligence-profile',help='one explicit NEGLIGENCE profile or alias')
    a=p.parse_args()
    if a.dossier and not a.embedded_roots:p.error('--dossier requires --embedded-roots')
    if a.relocation_roots and not a.relocations:p.error('--relocation-roots requires --relocations')
    if a.root_policy!='fde' and a.root_index is None:p.error('--root-policy requires --root-index')
    if a.embedded_landing_pads and a.root_index is None:p.error('--embedded-landing-pads requires --root-index')
    try:
        result=audit(a.exefs,a.max_instructions,a.relocations,a.root_index,a.root_policy,a.strict_cfg,a.relocation_roots,a.skip_metadata_entry,guest_cpu=a.guest_cpu,
                     embedded_landing_pads=a.embedded_landing_pads,embedded_roots=a.embedded_roots,dossier=a.dossier,abi_switch_roots=a.abi_switch_roots,full_text_candidates=a.full_text_candidates,hosted_system=a.hosted_system,negligence_catalog=a.negligence_catalog,negligence_profile=a.negligence_profile)
        write_report(result,sys.stdout)
        return 2 if result['modules_error'] else 1 if result['modules_blocked'] or result.get('relocation_preflight',{}).get('status')=='blocked' else 0
    except (OSError,ImageError) as exc:p.exit(2,f'audit: {exc}\n')

if __name__=='__main__':raise SystemExit(main())
