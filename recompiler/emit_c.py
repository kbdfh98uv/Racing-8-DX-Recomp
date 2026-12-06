#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic ahead-of-time C emitter for the supported AArch64 subset.
Experimental ABI6 context layout only; not a strict-engine module yet.
No runtime opcode decoding, interpreter or JIT.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from inspect_image import parse, require, ImageError, LIMIT
from cfg import discover
from aarch64 import MASK

def u(n): return f'UINT64_C(0x{n&MASK:x})'
def reg(r,width=64,sp=False): return f'aot_read(c,{r},{width},{int(sp)})'
def wr(r,value,width=64,sp=False): return f'aot_write(c,{r},{width},{int(sp)},{value});'
def pc_expr(pc): return f'(load_bias+{u(pc)})'
def function(pc): return f'blk_{pc:016x}'

def lower(ins):
    op,o,pc=ins['op'],ins['operands'],ins['pc']
    nextpc=pc_expr(pc+4)
    out=[]
    if op in ('MOVZ','MOVN','MOVK'):
        w=o['width']; value=o['imm']<<o['shift']
        if op=='MOVN':value=~value
        v=u(value)
        if op=='MOVK':v=f'(({reg(o["rd"],w)}&~{u(65535<<o["shift"])})|{v})'
        out.append(wr(o['rd'],v,w))
    elif op in ('ADD','SUB','ADDS','SUBS'):
        w=o['width']; flags=o['set_flags']
        out.append(wr(o['rd'],f'aot_arithmetic(c,{reg(o["rn"],w,True)},{u(o["imm"])},{w},{int(op.startswith("SUB"))},{int(flags)})',w,not flags))
    elif op in ('ADD_REG','SUB_REG','ADDS_REG','SUBS_REG'):
        w=o['width']
        b=f'aot_shift({reg(o["rm"],w)},{w},{o["shift"]},{o["amount"]})'
        out.append(wr(o['rd'],f'aot_arithmetic(c,{reg(o["rn"],w)},{b},{w},{int(op.startswith("SUB"))},{int(o["set_flags"])})',w))
    elif op in ('AND_REG','ORR_REG','EOR_REG','ANDS_REG'):
        w=o['width']
        b=f'aot_shift({reg(o["rm"],w)},{w},{o["shift"]},{o["amount"]})'
        if o['invert']:b=f'(~{b})'
        operator={'AND_REG':'&','ORR_REG':'|','EOR_REG':'^','ANDS_REG':'&'}[op]
        out.append(wr(o['rd'],f'aot_logical(c,({reg(o["rn"],w)}{operator}{b}),{w},{int(o["set_flags"])})',w))
    elif op in ('MADD','MSUB'):
        w=o['width']; operator='-' if op=='MSUB' else '+'
        out.append(wr(o['rd'],f'({reg(o["ra"],w)}{operator}({reg(o["rn"],w)}*{reg(o["rm"],w)}))',w))
    elif op in ('ADR','ADRP'):
        out.append(wr(o['rd'],pc_expr(o['address'])))
    elif op in ('LDR','STR'):
        size=o['bytes'];addr=f'({reg(o["rn"],64,True)}+{u(o["offset"])})'
        if op=='LDR':
            out.append(f'uint64_t value=aot_load(c,{addr},{size}); if(c->halted)return;')
            out.append(wr(o['rt'],f'(value&{u((1<<(size*8))-1)})',64 if size==8 else 32))
        else:out.append(f'aot_store(c,{addr},{size},{reg(o["rt"],64 if size==8 else 32)}); if(c->halted)return;')
    elif op in ('B','BL'):
        if op=='BL':out.append(f'c->x[30]={nextpc};')
        nextpc=pc_expr(ins['target'])
    elif op=='B.cond':
        nextpc=f'(aot_cond(c,{o["cond"]})?{pc_expr(ins["target"])}:{nextpc})'
    elif op in ('CBZ','CBNZ','TBZ','TBNZ'):
        value=reg(o['rt'],o.get('width',64))
        if 'bit' in o:value=f'({value}&{u(1<<o["bit"])})'
        test='!=' if op in ('CBNZ','TBNZ') else '=='
        nextpc=f'(({value}{test}0)?{pc_expr(ins["target"])}:{nextpc})'
    elif op in ('BR','BLR','RET'):
        out.append(f'uint64_t target={reg(o["rn"])};')
        if op=='BLR':out.append(f'c->x[30]={nextpc};')
        nextpc='target'
    elif op=='SVC':out.append(f'c->pending_svc={u(o["imm"])};')
    elif op!='NOP':raise ImageError(f'unsupported instruction {ins["word"]:#010x} at {pc:#x}')
    out.append(f'c->pc={nextpc};')
    return ' '.join(out)

def generate(image, roots=()):
    graph=discover(image,extra_roots=roots)
    require(not graph['unsupported'],'unsupported reachable instructions: '+', '.join(f'{i["pc"]:#x}:{i["word"]:#010x}' for i in graph['instructions'] if i['op']=='UNSUPPORTED'))
    for e in graph['unresolved']:
        require(e['target'] is None or e['kind'] in ('call','branch'),f'fallthrough outside executable range at {e["pc"]:#x}')
    code=['/* Generated deterministically. Do not edit. */','#include "aot_context.h"',
          '#if defined(_WIN32)','#define API __declspec(dllexport)','#else','#define API __attribute__((visibility("default")))','#endif',
          'static uint64_t load_bias;']
    # Every discovered instruction has a compiled entry so legal indirect
    # destinations inside known blocks never need runtime decoding.
    for i in graph['instructions']:
        code.append(f'static void {function(i["pc"])}(void* raw) {{ GuestContext*c=(GuestContext*)raw; {lower(i)} }}')
    code+=['typedef struct {uint64_t pc;Block fn;} Entry;',
           'static const Entry entries[]={']
    for i in graph['instructions']:code.append(f'    {{{u(i["pc"])},{function(i["pc"])}}},')
    code+=['};','API unsigned kart_aot_experimental_abi(void){return 6;}',
           f'API uint64_t recomp_image_entry(void){{return {u(image.entry)};}}',
           'API void recomp_image_set_base(uint64_t bias){load_bias=bias;}',
           'API Block recomp_image_lookup(uint64_t pc){',
           '    if(pc<load_bias||(pc&3))return NULL;',
           '    const uint64_t off=pc-load_bias;',
           '    size_t lo=0,hi=sizeof(entries)/sizeof(entries[0]);',
           '    while(lo<hi){size_t m=lo+(hi-lo)/2;if(entries[m].pc<off)lo=m+1;else hi=m;}',
           '    return lo<sizeof(entries)/sizeof(entries[0])&&entries[lo].pc==off?entries[lo].fn:NULL;',
           '}',
           'API void recomp_image_run_slice(void* raw){',
           '    GuestContext*c=(GuestContext*)raw;',
           '    while(c->chain_budget>0&&!c->halted&&c->pending_svc==UINT64_MAX){',
           '        Block b=recomp_image_lookup(c->pc);if(!b)return;',
           '        --c->chain_budget;b(raw);',
           '    }','}']
    return '\n'.join(code)+'\n',graph

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('image',type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--root',type=lambda s:int(s,0),action='append',default=[]);a=p.parse_args()
    try:
        require(a.image.stat().st_size<=LIMIT,'input too large')
        raw=a.image.read_bytes()
        source,graph=generate(parse(raw),a.root)
        require(not a.out.exists(),'output already exists; choose new directory')
        a.out.mkdir(parents=True)
        (a.out/'image.c').write_text(source)
        shutil.copyfile(Path(__file__).with_name('aot_context.h'),a.out/'aot_context.h')
        (a.out/'translation.json').write_text(json.dumps(dict(input_sha256=hashlib.sha256(raw).hexdigest(),source_sha256=hashlib.sha256(source.encode()).hexdigest(),translated=len(graph['instructions']),unresolved=graph['unresolved'],complete=False,engine_compatible=False),sort_keys=True,indent=2)+'\n')
    except (OSError,ImageError) as exc:p.exit(2,f'emit: {exc}\n')

if __name__=='__main__':main()
