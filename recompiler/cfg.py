#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Conservative, deterministic reachable instruction graph and block discovery."""
import argparse
from array import array
from collections import deque
from functools import partial
from operator import attrgetter, itemgetter
from types import MappingProxyType
import json
import struct
from pathlib import Path
from inspect_image import parse, ImageError, require, LIMIT
from aarch64 import Instruction, MASK
from flow_decode import GUEST_CTR_EL0, decode_for_cfg as decode
from phase9_evidence import exception_encoding
from recover_targets import (recover, RelocationIndex, recover_bounded_switch, recognize_plt,
                             prove_address_before, recover_hoisted_switch, prove_inline_link_literal,
                             closed_branch_region, indirect_origin, inline_link_prefix,
                             prove_zero_extended_before, recover_shared_switch, prove_address_set_before,
                             recover_interleaved_switch, SWITCH_TRACE_LIMIT, SWITCH_SCHEDULE_LIMIT,
                             _switch_value_survives, prove_low_word_alias_before)

# Per-module budget: the retail MAIN exceeds two million aligned words.
DEFAULT_MAX_INSTRUCTIONS=4_000_000
_INSTRUCTION_WORD=struct.Struct('<I')


# A word can recur at an arbitrary PC. Only these explicitly position-
# independent decoder forms may share results across instruction addresses.
_AUDIT_REUSABLE_OPS=frozenset((
    'NOP','LDR','STR','LDP','STP','VLDR','VSTR','VLDP','VSTP','LDAR','STLR',
    'ADD','ADDS','SUB','SUBS','ADD_REG','ADDS_REG','SUB_REG','SUBS_REG',
    'ADD_EXT','ADDS_EXT','SUB_EXT','SUBS_EXT','MOVZ','MOVN','MOVK',
    'AND_REG','ORR_REG','EOR_REG','ANDS_REG','AND_IMM','ORR_IMM','EOR_IMM','ANDS_IMM',
    'SBFM','BFM','UBFM','CSEL','CSINC','CSINV','CSNEG','MADD','MSUB','SHIFT_VAR',
    'FP_BINARY','FP_COMPARE','FMOV_IMM','FMOV_BITS','VLOGIC','RET','BR','BLR',
))
_AUDIT_DECODE_CACHE_LIMIT=32_768


class _AuditDecoder:
    __slots__=('_decode','_entries','_limit')

    def __init__(self, decode_word, limit=_AUDIT_DECODE_CACHE_LIMIT):
        self._decode=decode_word
        self._entries={}
        self._limit=limit

    def __call__(self, word, pc):
        # discover() already validated that pc addresses a file-backed word.
        # This cache lives only for one image and one fixed guest CPU profile.
        entries=self._entries
        ins=entries.get(word)
        if ins is not None:return ins
        ins=self._decode(word,pc)
        if (len(entries)<self._limit and ins.op in _AUDIT_REUSABLE_OPS
                and ins.target is None and 'address' not in ins.operands):
            ins=Instruction(ins.op,MappingProxyType(ins.operands),ins.flow)
            entries[word]=ins
        return ins


class _CompactInstruction:
    # Internal audit and bundle consumers do not serialize instruction rows.
    # Avoid a six-key dictionary per PC while preserving read access for
    # shared proofs and emission. Public CFG output still uses dictionaries.
    __slots__=('pc','word','op','operands','flow','target')
    __getitem__=object.__getattribute__

    def __init__(self, pc, word, ins):
        self.pc=pc
        self.word=word
        self.op=ins.op
        self.operands=ins.operands
        self.flow=ins.flow
        self.target=ins.target

    def get(self, key, default=None):
        return getattr(self,key,default)


class _DenseInstructions:
    """Compact internal PC index for a substantially reached text span."""
    __slots__=('_base','_rows','_count')

    def __init__(self, base, slots, initial):
        self._base=base
        self._rows=rows=[None]*slots
        self._count=len(initial)
        for pc,row in initial.items():rows[(pc-base)>>2]=row

    def __len__(self):
        return self._count

    def get(self, pc, default=None):
        offset=pc-self._base
        slot=offset>>2
        if not offset&3 and 0<=slot<len(self._rows):
            row=self._rows[slot]
            if row is not None:return row
        return default

    def __contains__(self, pc):
        return self.get(pc) is not None

    def __getitem__(self, pc):
        row=self.get(pc)
        if row is None:raise KeyError(pc)
        return row

    def __setitem__(self, pc, row):
        # Only validated, aligned, executable PCs enter discovery's queue.
        slot=(pc-self._base)>>2
        if self._rows[slot] is None:self._count+=1
        self._rows[slot]=row

    def __iter__(self):
        return (row.pc for row in self.values())

    def values(self):
        return (row for row in self._rows if row is not None)


_MISSING_EDGE=object()
_FALLTHROUGH_EDGE=object()


class _DenseEdges:
    """Compact outgoing edges in original discovery order."""
    __slots__=('_base','_rows','_order','_count')

    def __init__(self, base, slots, initial):
        self._base=base
        self._rows=[_MISSING_EDGE]*slots
        self._order=array('I')
        self._count=0
        for pc,row in initial.items():self[pc]=row

    def __len__(self):
        return self._count

    def __setitem__(self, pc, row):
        # The only bare integer is the next, aligned PC from add().
        slot=(pc-self._base)>>2
        if self._rows[slot] is _MISSING_EDGE:
            self._order.append(slot)
            self._count+=1
        self._rows[slot]=_FALLTHROUGH_EDGE if isinstance(row,int) else row

    def __getitem__(self, pc):
        offset=pc-self._base
        slot=offset>>2
        if offset&3 or not 0<=slot<len(self._rows):raise KeyError(pc)
        row=self._rows[slot]
        if row is _MISSING_EDGE:raise KeyError(pc)
        return (pc+4)&MASK if row is _FALLTHROUGH_EDGE else row

    def pop(self, pc):
        row=self[pc]
        # Popping is confined to final block construction, after the last
        # predecessor index. No source can be reinserted after this point.
        self._rows[(pc-self._base)>>2]=_MISSING_EDGE
        self._count-=1
        return row

    def items(self):
        base=self._base
        rows=self._rows
        for slot in self._order:
            row=rows[slot]
            if row is _MISSING_EDGE:continue
            pc=base+(slot<<2)
            yield pc,((pc+4)&MASK if row is _FALLTHROUGH_EDGE else row)


class _PredecessorIndex:
    __slots__=('_parents',)

    def __init__(self, parents):
        self._parents=parents

    def get(self, pc, default=None):
        # Preserve the sequence view required by the bounded proof helpers.
        parents=self._parents.get(pc)
        if parents is None:return default
        return (parents,) if isinstance(parents,int) else parents

    def __getitem__(self, pc):
        parents=self._parents[pc]
        return (parents,) if isinstance(parents,int) else parents

    def only(self, pc):
        parents=self._parents.get(pc)
        return parents if isinstance(parents,int) else None


# A dense table is cheaper only for bounded, substantially reached spans.
_DENSE_TEXT_MAX_SLOTS=4_000_000


class _DensePredecessorIndex:
    __slots__=('_base','_single','_joins')

    def __init__(self, base, single, joins):
        self._base=base
        self._single=single
        self._joins=joins

    def _slot(self, pc):
        offset=pc-self._base
        slot=offset>>2
        return slot if not offset&3 and 0<=slot<len(self._single) else -1

    def get(self, pc, default=None):
        slot=self._slot(pc)
        if slot<0:return default
        value=self._single[slot]
        if value:return (self._base+((value-1)<<2),)
        return self._joins.get(slot,default)

    def __getitem__(self, pc):
        value=self.get(pc)
        if value is None:raise KeyError(pc)
        return value

    def only(self, pc):
        slot=self._slot(pc)
        if slot<0:return None
        value=self._single[slot]
        return self._base+((value-1)<<2) if value else None


def _outgoing(entry):
    if entry is None:return ()
    if isinstance(entry,int):return ((entry,'fallthrough'),)
    return (entry,) if isinstance(entry,tuple) else entry


def _predecessors(edges):
    # Most PCs have one incoming edge. Store the source PC directly in that
    # case; only joins need a separately allocated list. Edges from one
    # source are contiguous, so repeated sources can be deduplicated in O(1).
    result={}
    for src,targets in edges.items():
        # A unique fallthrough into a fresh key needs no temporary tuple.
        # At a join, use the same duplicate-source logic as explicit edges.
        if isinstance(targets,int) and targets not in result:
            result[targets]=src
            continue
        for dst,_ in _outgoing(targets):
            parents=result.get(dst)
            if parents is None:result[dst]=src
            elif isinstance(parents,int):
                if parents!=src:result[dst]=[parents,src]
            elif parents[-1]!=src:parents.append(src)
    return _PredecessorIndex(result)


def _dense_predecessors(edges, base, slots):
    # Every source and destination passed by discover() is validated as
    # aligned and in this one file-backed executable span. Store a source
    # slot plus one, with zero representing missing or a sparse join.
    single=array('I',[0])*slots
    joins={}
    for src,targets in edges.items():
        if targets is None:continue
        value=((src-base)>>2)+1
        if isinstance(targets,int):
            slot=(targets-base)>>2
            if not single[slot] and slot not in joins:
                single[slot]=value
                continue
        for dst,_ in _outgoing(targets):
            slot=(dst-base)>>2
            previous=single[slot]
            if previous:
                if previous!=value:
                    single[slot]=0
                    joins[slot]=[base+((previous-1)<<2),src]
            else:
                parents=joins.get(slot)
                if parents is None:single[slot]=value
                elif parents[-1]!=src:parents.append(src)
    return _DensePredecessorIndex(base,single,joins)


def discover(image, max_instructions=DEFAULT_MAX_INSTRUCTIONS, extra_roots=(), *, build_blocks=True, seed_entry=True, diagnostics=False, guest_cpu=None, compact_records=False, abi_switch_roots=False, full_text_candidates=False, hosted_system=False):
    require(max_instructions>0,'invalid instruction budget')
    require(guest_cpu is None or guest_cpu in GUEST_CTR_EL0,'unknown guest CPU profile')
    require(not hosted_system or guest_cpu=='cortex-a57','hosted system requires Cortex-A57 profile')
    decode_word=decode if guest_cpu is None else partial(decode,guest_cpu=guest_cpu,hosted_system=hosted_system)
    if compact_records:decode_word=_AuditDecoder(decode_word)
    executable=[(s.va,s.va+len(s.data)-4,s.data) for s in image.segments
                if 'x' in s.flags and len(s.data)>=4]
    relocations=RelocationIndex(image.relocations)
    if len(executable)==1:
        # A single file-backed text segment is the normal NSO layout.
        text_start,text_last,text_data=executable[0]
        def executable_pc(pc):
            return text_start<=pc<=text_last and (pc&3)==0
        def fetch_word(pc):
            return _INSTRUCTION_WORD.unpack_from(text_data,pc-text_start)[0]
    else:
        def executable_pc(pc):
            if pc&3:return False
            for start,last,_ in executable:
                if start<=pc<=last:return True
            return False
        def fetch_word(pc):
            for start,last,data in executable:
                if start<=pc<=last:return _INSTRUCTION_WORD.unpack_from(data,pc-start)[0]
            raise AssertionError('validated executable PC has no backing segment')
    dense_span=None
    if compact_records and len(executable)==1:
        start=(text_start+3)&~3
        slots=((text_last-start)>>2)+1
        if 0<slots<=_DENSE_TEXT_MAX_SLOTS:
            dense_span=(start,slots)

    instruction_promotion=max(1,(dense_span[1]+3)//4) if dense_span is not None else None
    dense_predecessors=dense_span is not None and array('I').itemsize==4

    def index_predecessors(edges):
        if dense_predecessors and dense_span[1]<=4*len(edges):
            return _dense_predecessors(edges,*dense_span)
        return _predecessors(edges)

    roots=set(extra_roots)
    if seed_entry:roots.add(image.entry)
    roots.update(s['value'] for s in image.symbols if s['defined'] and s['type']==2
                 and executable_pc(s['value']))
    require(len(roots)<=max_instructions,'CFG root budget exhausted')
    require(all(executable_pc(pc) for pc in roots),'invalid executable root')
    queue=deque(sorted(roots)); queued=set(roots)
    functions=set(roots); leaders=set(roots); seen={}; edges={}; unresolved=[]; indirect_pcs=[]
    unknown_pcs=[];unsupported_count=0
    # Store a lone fallthrough as a bare destination. Other single exits
    # retain kind, and only fan-out allocates a list. Empty entries retain
    # source order for later recovery.
    def add(src,dst,kind):
        if dst is None or not executable_pc(dst):
            unresolved.append(dict(pc=src,target=dst,kind=kind))
            return
        old=edges[src]
        if old is None:edges[src]=dst if kind=='fallthrough' else (dst,kind)
        elif isinstance(old,list):old.append((dst,kind))
        else:edges[src]=[*_outgoing(old),(dst,kind)]
        if dst not in seen and dst not in queued:
            queue.append(dst);queued.add(dst)
        if kind!='fallthrough':leaders.add(dst)
        if kind=='call':functions.add(dst)
    # Repeat reachability as new proven indirect destinations appear.
    recovered={}; recovered_tables={}; recovered_sets={}; inline_link=[]; nonreturn_cache={}; nonreturn_calls=[]
    abi_candidates={}; abi_added_roots=set(); abi_rounds=0
    text_scanned=False; text_roots=[]; text_rejected={}
    def switch_targets(pc, predecessors, *, abi_candidate=False):
        def address_at(at, reg):
            return prove_address_before(at,reg,seen,predecessors,roots,relocations=relocations,
                                        abi_call_hints=abi_candidate)
        # ADR or ADRP+ADD may materialize either address.
        for count in range(5,17):
            # All supported guarded switches start at the compare. Avoid
            # constructing a candidate path for every nonmatching PC.
            start=pc-4*(count-1)
            cmp=seen.get(start)
            if cmp is None or cmp['op']!='SUBS':continue
            pcs=range(start,pc+1,4)
            if not all(p in seen for p in pcs):continue
            if relocations.overlap(pcs[0],4*count):continue
            if any(cur in roots or predecessors.only(cur)!=prev
                   or [e for e in _outgoing(edges[prev]) if e[0]==cur]!=[(cur,'fallthrough')]
                   for prev,cur in zip(pcs,pcs[1:])):continue
            if count in (6,7):
                targets=recover_shared_switch(image,[seen[p] for p in pcs],executable_pc,relocations,
                    lambda reg:prove_zero_extended_before(pcs[0],reg,seen,predecessors,roots,relocations=relocations))
                if targets is not None:return targets
            if count in (5,6):
                targets=recover_hoisted_switch(image,[seen[p] for p in pcs],executable_pc,relocations,
                    lambda reg:address_at(pcs[0],reg))
            else:
                targets=recover_bounded_switch(image,[seen[p] for p in pcs],executable_pc,relocations)
            if targets is not None:return targets
            targets=recover_interleaved_switch(image,[seen[p] for p in pcs],executable_pc,relocations,
                lambda reg:address_at(pcs[0],reg),
                lambda reg:prove_zero_extended_before(pcs[0],reg,seen,predecessors,roots,relocations=relocations),
                alias_before=lambda reg,index:prove_low_word_alias_before(pcs[0],reg,index,seen,predecessors,roots,relocations))
            if targets is not None:return targets
        # Long scheduled or nonadjacent switch paths. Screen the local tail
        # before walking the exact unique-predecessor chain. The screen does
        # not certify a target; the full proof checks all relevant writes.
        dest=seen[pc]['operands']['rn']
        for add_pc in range(pc-4,pc-4*(SWITCH_SCHEDULE_LIMIT+2),-4):
            add_ins=seen.get(add_pc)
            if add_ins is None or add_ins['flow']!='next':return None
            if add_ins['op'] in ('ADD_REG','ADD_EXT') and add_ins['operands']['rd']==dest:
                if any((load_ins:=seen.get(at)) is not None and load_ins['op']=='LDR'
                       and 'rm' in load_ins['operands']
                       for at in range(add_pc-4,add_pc-4*(SWITCH_SCHEDULE_LIMIT+2),-4)):
                    break
                return None
            if not _switch_value_survives(add_ins,dest):return None
        else:return None
        trace=[pc];visited={pc};cur=pc
        if relocations.overlap(pc,4):return None
        while len(trace)<SWITCH_TRACE_LIMIT and cur not in roots:
            prev=predecessors.only(cur)
            if prev is None or prev in visited or relocations.overlap(prev,4):break
            ins=seen[prev];op=ins['op']
            matching=tuple(e for e in _outgoing(edges[prev]) if e[0]==cur)
            if op in ('B','B.cond') and matching==((cur,'branch'),):
                pass
            elif (ins['flow']=='next' or op=='B.cond') and prev+4==cur and matching==((cur,'fallthrough'),):
                pass
            else:break
            trace.append(prev);visited.add(prev);cur=prev
            if op=='SUBS':
                ordered=[seen[p] for p in reversed(trace)]
                targets=recover_interleaved_switch(image,ordered,executable_pc,relocations,
                    lambda reg:address_at(cur,reg),
                    lambda reg:prove_zero_extended_before(cur,reg,seen,predecessors,roots,relocations=relocations),
                    alias_before=lambda reg,index:prove_low_word_alias_before(cur,reg,index,seen,predecessors,roots,relocations))
                if targets is not None:return targets
        return None
    def indirect_target(pc, predecessors):
        if relocations.overlap(pc,4):return None
        trace=[pc];cur=pc
        while cur not in leaders and len(trace)<64:
            prev=predecessors.only(cur)
            if prev is None:break
            if prev+4!=cur or seen[prev]['flow']!='next':break
            trace.append(prev);cur=prev
        dst=recover(image,[seen[p] for p in reversed(trace)],executable_pc,relocations)
        if dst is not None:return dst
        # Address materialization can precede a join or an unrelated store.
        # Require every known predecessor path to prove the same address.
        dst=prove_address_before(pc,seen[pc]['operands']['rn'],seen,predecessors,roots,
                                 relocations=relocations,image=image)
        return dst if dst is not None and executable_pc(dst) else None
    def indirect_set(pc, predecessors):
        if relocations.overlap(pc,4):return None
        targets=prove_address_set_before(pc,seen[pc]['operands']['rn'],seen,predecessors,roots,
                                         relocations=relocations,image=image)
        return targets if targets is not None and all(executable_pc(t) for t in targets) else None
    while True:
        while queue:
            pc=queue.popleft();queued.remove(pc)
            if pc in seen:continue
            require(len(seen)<max_instructions,'CFG instruction budget exhausted')
            # Only the validated roots and add() can enqueue a PC. Read
            # directly from the same file-backed span without a bytes slice.
            word=fetch_word(pc)
            ins=decode_word(word,pc)
            if compact_records:
                seen[pc]=_CompactInstruction(pc,word,ins)
                if instruction_promotion==len(seen):
                    seen=_DenseInstructions(*dense_span,seen)
                    if dense_predecessors:edges=_DenseEdges(*dense_span,edges)
                    instruction_promotion=None
            else:
                seen[pc]=dict(pc=pc,word=word,op=ins.op,operands=ins.operands,
                              flow=ins.flow,target=ins.target)
            edges[pc]=None
            if ins.flow in ('indirect','indirect_call'):indirect_pcs.append(pc)
            if ins.op=='UNSUPPORTED':
                unsupported_count+=1
                if diagnostics and 'encoding_class' not in ins.operands:unknown_pcs.append(pc)
            after=(pc+4)&MASK
            inline=None
            if ins.op=='BL' and ins.target==pc+8:
                inline=prove_inline_link_literal(image,pc,ins.target,executable_pc,relocations)
                if inline is not None:inline_link.append(inline)
            nonreturn=False
            # Check the call site separately from the cached callee proof.
            if (ins.op=='BL' and inline is None and executable_pc(ins.target)
                    and not relocations.overlap(pc,4)):
                if ins.target not in nonreturn_cache:
                    nonreturn_cache[ins.target]=closed_branch_region(image,ins.target,executable_pc,relocations)
                nonreturn=nonreturn_cache[ins.target]
                if nonreturn:nonreturn_calls.append(dict(pc=pc,target=ins.target))
            if ins.flow in ('branch','conditional','call'):
                add(pc,ins.target,'call' if ins.flow=='call' and inline is None else 'branch')
            if ins.flow in ('next','conditional','call','indirect_call','trap') and inline is None and not nonreturn:
                add(pc,after,'fallthrough')
                if ins.flow!='next' and executable_pc(after):leaders.add(after)
            if ins.flow in ('indirect','indirect_call','return','unsupported','trap'):
                unresolved.append(dict(pc=pc,target=None,kind=ins.flow))
            elif ins.op=='UNSUPPORTED':
                unresolved.append(dict(pc=pc,target=None,kind='unlowered'))
        # Build maximal single-predecessor traces ending at indirect branches.
        predecessors=None
        predecessors=index_predecessors(edges)
        added=False
        for pc in sorted(indirect_pcs):
            if pc in recovered or pc in recovered_tables or pc in recovered_sets:continue
            ins=seen[pc]
            dst=indirect_target(pc,predecessors)
            if dst is not None:
                recovered[pc]=dst
                add(pc,dst,'call' if ins['flow']=='indirect_call' else 'branch')
                added=True
            else:
                targets=indirect_set(pc,predecessors)
                if targets is not None:
                    recovered_sets[pc]=targets
                    for target in targets:add(pc,target,'call' if ins['flow']=='indirect_call' else 'branch')
                    added=True
                    continue
            if dst is None and ins['flow']=='indirect':
                targets=switch_targets(pc,predecessors)
                if targets is not None:
                    recovered_tables[pc]=targets
                    for target in targets:add(pc,target,'branch')
                    added=True
        if not added and abi_switch_roots and abi_rounds<4:
            # Separate speculative discovery from certified edges. Candidates
            # become independent entry roots (not incoming register facts).
            # Every transfer still executes the original computed target;
            # ordinary proof/revalidation never enables the ABI hypothesis.
            pending_roots=set()
            for pc in sorted(indirect_pcs):
                if (pc in recovered or pc in recovered_tables or pc in recovered_sets or
                        pc in abi_candidates or seen[pc]['flow']!='indirect'):continue
                targets=switch_targets(pc,predecessors,abi_candidate=True)
                if targets is not None:
                    abi_candidates[pc]=targets
                    pending_roots.update(targets)
            pending_roots.difference_update(roots)
            if pending_roots:
                abi_rounds+=1
                require(len(roots)+len(pending_roots)<=max_instructions,'CFG root budget exhausted')
                roots.update(pending_roots); leaders.update(pending_roots)
                abi_added_roots.update(pending_roots)
                for target in sorted(pending_roots):
                    if target not in seen and target not in queued:
                        queue.append(target);queued.add(target)
                added=True
        if not added and full_text_candidates and not text_scanned:
            # Finite native entry envelope for every aligned file-backed
            # word the current decoder can lower. This is intentionally a
            # superset of reachable code; do not infer code/data identity or
            # add a certified indirect edge from an encoding alone.
            slots=sum(max(0,(last-((start+3)&~3))//4+1)
                      for start,last,_ in executable)
            require(slots<=max_instructions,'full text candidate scan budget exhausted')
            text_scanned=True
            for start,last,_ in executable:
                for target in range((start+3)&~3,last+1,4):
                    if target in seen:continue
                    word=fetch_word(target);ins=decode_word(word,target)
                    if ins.op=='UNSUPPORTED':
                        category=(ins.operands.get('encoding_class') or
                                  exception_encoding(word,guest_cpu) or 'unknown-or-data')
                        text_rejected[target]=category
                    else:text_roots.append(target)
            # File-backed executable spans cannot overlap. The queue has
            # drained and no recovery added edges this round, so all earlier
            # roots are seen; the newly scanned PCs are unique and disjoint.
            require(not queue and not queued,'full text scan requires a drained queue')
            require(len(roots)+len(text_roots)<=max_instructions,'CFG root budget exhausted')
            text_roots.sort()
            queued=set(text_roots)
            roots.update(queued);leaders.update(queued)
            queue.extend(text_roots)
            added=bool(text_roots)
        if not added:break
    # Preserve code discovered through a withdrawn edge, but treat its
    # destination as an independent possible entry. Other proofs must not
    # inherit register facts through that discarded path. Use the original
    # predecessor superset in each round; removals cannot turn a failure into
    # a new proof here. Rebuild the index once for the final graph below.
    families=((recovered,indirect_target,True),(recovered_tables,switch_targets,False),
              (recovered_sets,indirect_set,False))
    retracted=False
    max_rechecks=4
    for attempt in range(max_rechecks+1):
        withdrawn=set()
        for candidates,prove,single in families:
            for pc,old in list(candidates.items()):
                # Bound adversarial cascades: if root growth keeps invalidating
                # proofs, drop remaining indirect edges rather than assume them.
                if attempt<max_rechecks and prove(pc,predecessors)==old:continue
                targets={old} if single else set(old)
                edges[pc]=[e for e in _outgoing(edges[pc]) if e[1]=='fallthrough' or e[0] not in targets]
                del candidates[pc]
                withdrawn.update(targets)
        if not withdrawn:break
        retracted=True
        if withdrawn.issubset(roots):break
        roots.update(withdrawn)
    resolved_pcs=recovered.keys()|recovered_tables.keys()|recovered_sets.keys()
    unresolved=[u for u in unresolved if not (u['pc'] in resolved_pcs and u['kind'] in ('indirect','indirect_call'))]
    # The final discovery round added no edges. Reuse its index unless
    # revalidation removed an edge that could affect PLT or block analysis.
    if retracted:
        predecessors=None
        predecessors=index_predecessors(edges)
    # Label unresolved PLT branches separately. The GOT is mutable; this is
    # a relocation-backed dispatch site, not a resolved control-flow edge.
    plt=[]
    for u in unresolved:
        if u['kind']!='indirect':continue
        pc=u['pc']; start=pc-12
        if start<0 or not all(p in seen for p in range(start,pc+1,4)):continue
        if any(cur in roots or predecessors.only(cur)!=cur-4
               or tuple(_outgoing(edges[cur-4]))!=((cur,'fallthrough'),)
               for cur in range(start+4,pc+1,4)):continue
        candidate=recognize_plt(image,start,relocations)
        if candidate is not None:plt.append(candidate)
    from collections import Counter
    plt_pcs={p['pc'] for p in plt}
    origins=Counter();indirect_sites=[]
    double_read_storage=Counter() if diagnostics else None
    double_read_base_origins=Counter() if diagnostics else None
    double_read_relocated_bases=Counter() if diagnostics else None
    for u in unresolved:
        if u['kind'] not in ('indirect','indirect_call'):continue
        pc=u['pc']
        label='plt' if pc in plt_pcs else indirect_origin(image,pc,seen,predecessors,roots,relocations,
                                                          double_read_storage=double_read_storage,
                                                          double_read_base_origins=double_read_base_origins,
                                                          double_read_relocated_bases=double_read_relocated_bases)
        origins[label]+=1
        if diagnostics:indirect_sites.append(dict(pc=pc,kind=u['kind'],origin=label,register=seen[pc]['operands']['rn']))
    unknown_evidence=[]
    if diagnostics:
        for pc in unknown_pcs:
            i=seen[pc]
            parents=predecessors.get(pc,())
            inbound=[dict(pc=p,kind=kind) for p in parents for dst,kind in _outgoing(edges[p]) if dst==pc]
            prefix=inline_link_prefix(image,pc-4,pc+4,executable_pc,relocations) if pc>=4 else None
            # UDF is an architectural exception encoding, not proof that a
            # word is executed as an instruction. Preserve every conflict.
            category='udf-or-data' if i['word']&0xffff0000==0 else 'unknown-or-data'
            if prefix is not None:category='inline-literal-with-unproven-exclusion'
            item=dict(pc=pc,word=i['word'],category=category,
                      root=pc in roots,incoming=inbound,inline_literal=prefix)
            if prefix is not None:
                obstruction={}
                prove_inline_link_literal(image,pc-4,pc+4,executable_pc,relocations,
                                          obstruction=obstruction)
                if obstruction:item['inline_link_obstruction']=obstruction
            unknown_evidence.append(item)
    # A direct B to a distinct known entry is a tail-call candidate only.
    # Do not assume FDE bounds, function ownership or LR conventions here.
    entry_branches=sum(i['op']=='B' and i['target']!=i['pc'] and i['target'] in functions
                       for i in seen.values())
    blocks=[]
    if build_blocks:
        dense=isinstance(seen,_DenseInstructions)
        if dense:
            # The dense index already bounds aligned PCs. Use one byte
            # per slot: 0 unassigned, 1 leader, 2 assigned. Reuse the byte
            # scan for sorted starts and release the leader hash table
            # before allocating the emitted blocks.
            base=seen._base
            marks=bytearray(len(seen._rows))
            for pc in leaders:marks[(pc-base)>>2]=1
            leaders.clear()
            for pc in seen:
                if predecessors.only(pc) is None:marks[(pc-base)>>2]=1
            starts=(base+4*slot for slot, mark in enumerate(marks) if mark==1)
        else:
            leaders.update(pc for pc in seen if predecessors.only(pc) is None)
            starts=sorted(leaders)
            assigned=set()
        assigned_count=0
        for start in starts:
            pcs=[];pc=start
            while (row:=seen.get(pc)) is not None:
                pc=row['pc']
                if dense:
                    slot=(pc-base)>>2
                    if marks[slot]==2:break
                    marks[slot]=2
                else:
                    if pc in assigned:break
                    assigned.add(pc)
                pcs.append(pc)
                if row['flow']!='next':break
                nxt=(pc+4)&MASK
                if dense:
                    if slot+1<len(marks) and marks[slot+1]:break
                elif nxt in leaders:break
                pc=nxt
            if not pcs:continue
            assigned_count+=len(pcs)
            # Each exit is emitted once; release its internal representation
            # rather than retaining both forms until discovery returns.
            successors=[dict(target=dst,kind=kind) for dst,kind in _outgoing(edges.pop(pcs[-1]))]
            blocks.append(dict(start=start,pcs=pcs,successors=successors))
        require(assigned_count==len(seen),'unassigned reachable instruction')
    graph=dict(entry=image.entry,function_entries=sorted(functions),blocks=blocks,
                instructions=(list(seen.values()) if isinstance(seen,_DenseInstructions)
                              else [seen[pc] for pc in sorted(seen)]),
                blocks_omitted=not build_blocks,
                entry_seeded=seed_entry,
                unresolved=sorted(unresolved,key=lambda x:(x['pc'],x['kind'])),
                recovered_indirect=[dict(pc=p,target=t) for p,t in sorted(recovered.items())],
                recovered_switches=[dict(pc=p,targets=t) for p,t in sorted(recovered_tables.items())],
                recovered_target_sets=[dict(pc=p,targets=t) for p,t in sorted(recovered_sets.items())],
                relocation_backed_plt=sorted(plt,key=lambda x:x['pc']),
                inline_link_literals=sorted(inline_link,key=lambda x:x['pc']),
                proven_nonreturn_calls=sorted(nonreturn_calls,key=lambda x:x['pc']),
                branch_to_entry_candidates=entry_branches,
                indirect_origin_counts=dict(sorted(origins.items())),
                complete=False, # Indirect targets and code/data classification not yet recovered.
                unsupported=unsupported_count)
    if full_text_candidates:
        from collections import Counter
        require(text_scanned and all(pc in seen for pc in text_roots),
                'full text candidate entries missing')
        remaining=Counter(kind for pc,kind in text_rejected.items() if pc not in seen)
        slots=sum(max(0,(last-((start+3)&~3))//4+1) for start,last,_ in executable)
        require(sum(remaining.values())==slots-len(seen),'full text envelope accounting mismatch')
        graph['full_text_candidates']=dict(aligned_slots=slots,added_roots=text_roots,
            remaining_nonlowerable=dict(sorted(remaining.items())),
            missing_lowerable_slots=0,provenance='decoder-supported-address-envelope-not-runtime-reachability')
    if abi_switch_roots:
        graph['abi_switch_candidates']=dict(sites=[dict(pc=pc,targets=targets)
                    for pc,targets in sorted(abi_candidates.items())],
                    added_roots=sorted(abi_added_roots),rounds=abi_rounds,
                    provenance='AAPCS64-call-preservation-hypothesis-not-edge-proof')
    if diagnostics:
        require(sum(double_read_base_origins.values())==double_read_storage['unproven-base'],
                'double-read base provenance accounting mismatch')
        require(sum(double_read_relocated_bases.values())==double_read_base_origins['relocated-slot'],
                'double-read base relocation accounting mismatch')
        graph['double_read_first_storage']=dict(sorted(double_read_storage.items()))
        graph['double_read_relocated_base_storage']=dict(sorted(double_read_relocated_bases.items()))
        graph['double_read_unproven_base_origins']=dict(sorted(double_read_base_origins.items()))
        graph['indirect_sites']=sorted(indirect_sites,key=lambda v:v['pc'])
        graph['unknown_evidence']=sorted(unknown_evidence,key=lambda v:v['pc'])
    return graph

def coverage_summary(image, graph):
    """Account for decoded instruction slots without equating data with code."""
    from collections import Counter
    slots=sum(max(0,(s.va+len(s.data))//4-(s.va+3)//4)
              for s in image.segments if 'x' in s.flags)
    instructions=graph['instructions']
    getter=attrgetter if instructions and isinstance(instructions[0],_CompactInstruction) else itemgetter
    ops=Counter(map(getter('op'),instructions))
    unresolved=Counter(e['kind'] for e in graph['unresolved'])
    unsupported=[];unlowered=Counter();unlowered_slots=0
    # Skip the detail pass entirely for fully supported modules and collect
    # both the locations and encoding-class breakdown in one pass otherwise.
    remaining=ops['UNSUPPORTED']
    if remaining:
        for i in instructions:
            if i['op']!='UNSUPPORTED':continue
            unsupported.append(dict(pc=i['pc'],word=i['word']))
            if 'encoding_class' in i['operands']:
                unlowered[i['operands']['encoding_class']]+=1
                unlowered_slots+=1
            remaining-=1
            if not remaining:break
    require(len(instructions)<=slots,'decoded instruction count exceeds executable slots')
    return dict(executable_aligned_slots=slots,decoded_slots=len(instructions),
                supported_decoded_slots=len(instructions)-len(unsupported),
                unsupported_decoded_slots=len(unsupported),
                recognized_unlowered_slots=unlowered_slots,
                unknown_encoding_slots=len(unsupported)-unlowered_slots,
                unlowered_encoding_counts=dict(sorted(unlowered.items())),
                unclassified_slots=slots-len(instructions),
                opcode_counts=dict(sorted(ops.items())),
                unresolved_counts=dict(sorted(unresolved.items())),
                unsupported_locations=unsupported,coverage_complete=False)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image',type=Path);p.add_argument('--max-instructions',type=int,default=DEFAULT_MAX_INSTRUCTIONS);p.add_argument('--summary',action='store_true',help='report decoded/unsupported/unclassified slots');a=p.parse_args()
    try:
        require(a.image.stat().st_size<=LIMIT,'input too large')
        im=parse(a.image.read_bytes());graph=discover(im,a.max_instructions,build_blocks=not a.summary)
        print(json.dumps(coverage_summary(im,graph) if a.summary else graph,indent=2,sort_keys=True))
    except (OSError,ImageError) as exc:p.exit(2,f'cfg: {exc}\n')

if __name__=='__main__':main()
