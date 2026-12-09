#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Certify actual experimental AOT lookup and single-step indirect semantics.

Only use trusted locally compiled libraries. This is not authentication,
proof of semantic equivalence for arbitrary functions, production Horizon
exception handling, or a full title execution. No original words/addresses
are printed in a successful aggregate report.
"""
import argparse
from collections import Counter
import ctypes as C
import hashlib
import json
from pathlib import Path
import struct
from build_bundle import NAMES, read_module
from inspect_image import ImageError, LIMIT, U64, parse, require
from native_entry_map import spans, map_summary, verify_lookup
from run_bundle import Bundle, Context, Module, Region, U64T, P, bind, validate_layout

INDIRECT = {0xd61f0000:'BR', 0xd63f0000:'BLR', 0xd65f0000:'RET'}


def full_entry_record(image):
    ranges=spans(image)
    parts=[]
    for start,n in ranges:
        bits=bytearray(b'\xff'*((n+7)//8))
        if n%8:bits[-1]&=(1<<(n%8))-1
        parts.append(dict(start=start,slots=n,bits=bits.hex()))
    return dict(format='kart-native-entry-map-1',supported=sum(n for _,n in ranges),spans=parts)


def raw_transfers(image):
    for seg in image.segments:
        if 'x' not in seg.flags:continue
        start=(seg.va+3)&~3;n=max(0,(seg.va+len(seg.data)-start)//4)
        for i,(word,) in enumerate(struct.iter_unpack('<I',memoryview(seg.data)[start-seg.va:start-seg.va+4*n])):
            op=INDIRECT.get(word&0xfffffc1f)
            if op:yield start+4*i,op,(word>>5)&31


def verify_module(image, lib, module, bias, targets):
    """Check all real lookup entries and raw BR/BLR/RET with bounded one-step tests."""
    require(type(bias) is int and bias%4==0 and 0<=bias<=U64,'invalid verification bias')
    targets=tuple(dict.fromkeys(targets));require(1<=len(targets)<=32 and all(type(t) is int and 0<=t<=U64 for t in targets),'invalid indirect verification targets')
    record=full_entry_record(image)
    require(module['native_entry_map']==map_summary(record),'audit does not prove full entry membership')
    validate_layout(lib)
    require(bind(lib,'kart_aot_experimental_abi',C.c_uint,[])()==6,'wrong experimental ABI')
    require(bind(lib,'recomp_image_entry',U64T,[])()==image.entry,'wrong native entry')
    bind(lib,'recomp_image_set_base',None,[U64T])(bias)
    lookup=bind(lib,'recomp_image_lookup',P,[U64T])
    run=bind(lib,'recomp_image_run_slice',None,[P])
    verify=bind(lib,'kart_aot_experimental_verify_v1',C.c_uint,[P,U64T,U64T])
    text=[s for s in image.segments if 'x' in s.flags];require(len(text)==1,'expected one executable segment')
    seg=text[0];data=C.create_string_buffer(seg.data)
    require(verify(data,seg.va,len(seg.data))==1,'native original words mismatch')
    checks=verify_lookup(image,record,record['supported'],bias,lookup)
    unresolved={r['pc']:(r['kind'],r['register']) for r in module.get('indirect_sites',())}
    require(len(unresolved)==len(module.get('indirect_sites',())),'duplicate unresolved transfer site')
    matched=set();counts=Counter();cases=0
    for pc,op,rn in raw_transfers(image):
        if pc in unresolved:
            require(op in ('BR','BLR') and unresolved[pc]==('indirect_call' if op=='BLR' else 'indirect',rn),
                    'unresolved transfer audit mismatch')
            matched.add(pc)
        counts[op]+=1
        for target in targets:
            ctx=Context();ctx.pc=bias+pc;ctx.chain_budget=1;ctx.pending_svc=U64
            # Seed every GPR distinctly, including LR and SP, and keep flags.
            for r in range(32):ctx.x[r]=0x1234000000000000+r
            ctx.n=1;ctx.z=0;ctx.c=1;ctx.v=0;ctx.fpsr=0x10
            if rn!=31:ctx.x[rn]=target
            expected=Context.from_buffer_copy(ctx)
            expected.pc=target if rn!=31 else 0
            expected.chain_budget=0
            if op=='BLR':expected.x[30]=bias+pc+4
            run(C.byref(ctx))
            require(bytes(ctx)==bytes(expected),f'indirect native single-step mismatch at {pc:#x}')
            cases+=1
    require(matched==set(unresolved),'unaccounted unresolved indirect site')
    return dict(**checks,indirect_sites=dict(sorted(counts.items())),
                unresolved_sites_checked=len(matched),single_step_cases=cases,
                provenance='native-lookup-and-single-step-not-dynamic-reachability')


def verify_registry(bundle):
    check=bind(bundle.runner,'kart_experimental_verify_dispatch_v1',C.c_uint,
               [C.POINTER(Module),C.c_size_t,C.c_uint,C.POINTER(Region),C.c_size_t,
                P,U64T,U64T,U64T,C.POINTER(U64T)])
    count=U64T();return_pc=0x7ffffffffc
    require(check(bundle.modules,len(bundle.modules),bundle.expected,bundle.regions,len(bundle.regions),
                  C.addressof(bundle.mem),bundle.base,len(bundle.memory),return_pc,C.byref(count))==1,
            'native registry verification failed')
    return count.value


def verify_cross_module(bundle):
    """Exercise real two-instruction native transfers and invalid misses.

    Choose one actual BR and BLR and RET X30 from each module where present.
    No selected instruction reads memory or invokes a device/service.
    """
    choices=[]
    for m in bundle.maps:
        br=blr=ret=None
        for pc,op,rn in raw_transfers(m.image):
            if op=='BR' and rn not in (30,31) and br is None:br=(m.bias+pc,rn)
            if op=='BLR' and rn!=31 and blr is None:blr=(m.bias+pc,rn)
            if op=='RET' and rn==30 and ret is None:ret=m.bias+pc
            if br and blr and ret is not None:break
        choices.append((br,blr,ret))
    valid=invalid=0;return_pc=0x7ffffffffc
    for br,blr,_ in choices:
        for src,call in ((br,False),(blr,True)):
            if src is None:continue
            pc,rn=src
            for _,_,target in choices:
                if target is None:continue
                c=bundle.context(entry=pc,budget=2,return_pc=return_pc);c.x[rn]=target
                status=bundle.run(c,return_pc=return_pc)
                expected_pc=pc+4 if call else return_pc
                require((status,c.pc,c.chain_budget,c.halted)==(0 if call else 1,expected_pc,0,0),
                        'cross-module indirect execution mismatch')
                valid+=1
            for target in (0,1,U64):
                c=bundle.context(entry=pc,budget=2,return_pc=return_pc);c.x[rn]=target
                require(bundle.run(c,return_pc=return_pc)==4 and c.pc==target and c.chain_budget==1 and not c.halted,
                        'invalid computed target was not rejected')
                invalid+=1
    return dict(valid_transfers=valid,invalid_transfers=invalid)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',required=True,type=Path);p.add_argument('--audit',required=True,type=Path)
    p.add_argument('--bundle',required=True,type=Path);p.add_argument('--runner',required=True,type=Path)
    a=p.parse_args()
    try:
        require(a.audit.is_file() and a.audit.stat().st_size<=LIMIT,'invalid audit file')
        report=json.loads(a.audit.read_text());require(report.get('format')=='kart-exefs-audit-1' and report.get('hosted_system') is True and report.get('full_text_candidates') is True and not report['modules_error'],'expected full hosted-system analysis')
        mpath=a.bundle/'bundle.experimental.json'
        require(mpath.is_file() and not mpath.is_symlink() and mpath.stat().st_size<=1<<20,'invalid experimental manifest')
        manifest=json.loads(mpath.read_text())
        require(manifest.get('format')=='kart-experimental-aot-1' and manifest.get('hosted_system') is True and manifest.get('full_text_candidates') is True and manifest.get('engine_compatible') is False and manifest.get('coverage_complete') is False,'expected experimental hosted full-text bundle')
        modules=report['modules'];records=manifest['modules'];names=[m['name'] for m in modules]
        require(names==[m['name'] for m in records]==[n for n in NAMES if (a.exefs/n).exists()] and 'main' in names,'module set mismatch')
        for m,r in zip(modules,records):
            name=m['name'];raw=read_module(a.exefs/name)
            require(hashlib.sha256(raw).hexdigest()==m['input_sha256']==r['input_sha256'],'native original identity mismatch')
            im=parse(raw);require(im.kind=='NSO0','expected NSO0')
        bundle=Bundle(a.exefs,a.bundle,a.runner)
        targets=[0,1,U64]
        for m in bundle.maps:
            for start,n in spans(m.image):targets.extend((m.bias+start,m.bias+start+4*(n-1),m.bias+start+1))
        registry_checks=verify_registry(bundle)
        cross_module=verify_cross_module(bundle)
        results=[]
        for m,mapping,lib in zip(modules,bundle.maps,bundle.libs):
            result=verify_module(mapping.image,lib,m,mapping.bias,targets)
            results.append(dict(module=m['name'],**result))
        print(json.dumps(dict(modules=results,unresolved_sites_checked=sum(r['unresolved_sites_checked'] for r in results),single_step_cases=sum(r['single_step_cases'] for r in results),lookup_checks=sum(r['lookup_checks'] for r in results),registry_checks=registry_checks,cross_module=cross_module,production_ready=False),sort_keys=True))
    except (OSError,ValueError,KeyError,TypeError,AttributeError) as exc:p.exit(2,f'indirect certification: {exc}\n')

if __name__=='__main__':main()
