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
    elif op in ('SMADDL','SMSUBL','UMADDL','UMSUBL'):
        a=f'aot_extend({reg(o["rn"],32)},32,{int(op.startswith("S"))})'
        b=f'aot_extend({reg(o["rm"],32)},32,{int(op.startswith("S"))})'
        operator='-' if 'SUB' in op else '+'
        out.append(wr(o['rd'],f'({reg(o["ra"])}{operator}({a}*{b}))'))
    elif op in ('SMULH','UMULH'):
        out.append(wr(o['rd'],f'aot_mulhi({reg(o["rn"])},{reg(o["rm"])},{int(op=="SMULH")})'))
    elif op in ('AND_IMM','ORR_IMM','EOR_IMM','ANDS_IMM'):
        w=o['width']; operator={'AND_IMM':'&','ORR_IMM':'|','EOR_IMM':'^','ANDS_IMM':'&'}[op]
        # AND/ORR/EOR immediate permit SP as destination, but not as source.
        out.append(wr(o['rd'],f'aot_logical(c,({reg(o["rn"],w)}{operator}{u(o["imm"])}),{w},{int(o["set_flags"])})',w,not o['set_flags']))
    elif op in ('SBFM','BFM','UBFM'):
        w=o['width']; src=reg(o['rn'],w); dst=reg(o['rd'],w)
        bottom=f'(aot_shift({src},{w},3,{o["r"]})&{u(o["wmask"])})'
        if op=='BFM':bottom=f'(({dst}&~{u(o["wmask"])})|{bottom})'
        top=(f'(({src}&{u(1<<o["s"])})?UINT64_MAX:UINT64_C(0))' if op=='SBFM' else dst if op=='BFM' else 'UINT64_C(0)')
        out.append(wr(o['rd'],f'(({top}&~{u(o["tmask"])})|({bottom}&{u(o["tmask"])}))',w))
    elif op in ('CCMP','CCMN'):
        w=o['width'];b=u(o['imm']) if 'imm' in o else reg(o['rm'],w)
        flags=o['nzcv']
        out.append(f'if(aot_cond(c,{o["cond"]})){{(void)aot_arithmetic(c,{reg(o["rn"],w)},{b},{w},{int(op=="CCMP")},1);}}'
                   f'else{{c->n={(flags>>3)&1};c->z={(flags>>2)&1};c->c={(flags>>1)&1};c->v={flags&1};}}')
    elif op in ('CSEL','CSINC','CSINV','CSNEG'):
        w=o['width']; other=reg(o['rm'],w)
        other={'CSEL':other,'CSINC':f'({other}+1)','CSINV':f'(~{other})','CSNEG':f'(-{other})'}[op]
        out.append(wr(o['rd'],f'(aot_cond(c,{o["cond"]})?{reg(o["rn"],w)}:{other})',w))
    elif op in ('SDIV','UDIV'):
        w=o['width']
        out.append(wr(o['rd'],f'aot_div({reg(o["rn"],w)},{reg(o["rm"],w)},{w},{int(op=="SDIV")})',w))
    elif op=='SHIFT_VAR':
        w=o['width']
        out.append(wr(o['rd'],f'aot_shift({reg(o["rn"],w)},{w},{o["kind"]},(unsigned)({reg(o["rm"],w)}&{w-1}))',w))
    elif op in ('VFP_BINARY','VFP_SQRT'):
        kind=4 if op=='VFP_SQRT' else ('FADD','FSUB','FMUL','FDIV').index(o['kind'])
        out.append(f'if(!aot_vec_fp(c,{o["rd"]},{o["rn"]},{o.get("rm",0)},{o["width"]},{o["bytes"]},{kind})){{return;}}')
    elif op=='FP_BINARY':
        kind=('FADD','FSUB','FMUL','FDIV').index(o['kind'])
        out.append(f'if(!aot_fp_binary(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["width"]},{kind})){{return;}}')
    elif op=='FP_UNARY':
        w=o['width'];rd=o['rd'];rn=o['rn'];kind=o['kind']
        if kind=='FSQRT':out.append(f'if(!aot_fp_binary(c,{rd},{rn},0,{w},4)){{return;}}')
        else:
            sign=u(1<<(w-1));value=f'c->vreg[{rn}][0]'
            value=f'({value}&~{sign})' if kind=='FABS' else f'({value}^{sign})'
            out.append(f'aot_fp_write(c,{rd},{w},{value});')
    elif op=='FP_COMPARE':
        out.append(f'if(!aot_fp_compare(c,{o["rn"]},{o["rm"]},{o["width"]},{int(o["zero"])},{int(o["signal"])})){{return;}}')
    elif op=='FP_SELECT':
        out.append(f'aot_fp_write(c,{o["rd"]},{o["width"]},aot_cond(c,{o["cond"]})?c->vreg[{o["rn"]}][0]:c->vreg[{o["rm"]}][0]);')
    elif op=='INT_TO_FP':
        out.append(f'if(!aot_int_to_fp(c,{o["rd"]},{reg(o["rn"],o["width"])},{o["width"]},{o["fp_width"]},{int(o["signed"])})){{return;}}')
    elif op=='FP_ROUND':
        out.append(f'if(!aot_fp_round(c,{o["rd"]},{o["rn"]},{o["width"]},{o["rounding"]}))return;')
    elif op=='FP_TO_INT_ROUND':
        w=o['width']
        out.append(f'uint64_t value;if(!aot_fp_to_int_round(c,c->vreg[{o["rn"]}][0],{w},{o["fp_width"]},{int(o["signed"])},{o["rounding"]},&value)){{return;}}')
        out.append(wr(o['rd'],'value',w))
    elif op=='FP_TO_INT':
        w=o['width']
        out.append(f'uint64_t value;if(!aot_fp_to_int(c,c->vreg[{o["rn"]}][0],{w},{o["fp_width"]},{int(o["signed"])},&value)){{return;}}')
        out.append(wr(o['rd'],'value',w))
    elif op=='FMOV_BITS':
        w=o['width'];rd=o['rd'];rn=o['rn']
        if o['direction']=='to_gpr':out.append(wr(rd,f'c->vreg[{rn}][0]',w))
        else:
            value=reg(rn,w) if o['direction']=='from_gpr' else f'c->vreg[{rn}][0]'
            out.append(f'c->vreg[{rd}][0]=({value})&{u((1<<w)-1)};c->vreg[{rd}][1]=0;')
    elif op in ('VLOGIC','VINT'):
        if op=='VLOGIC':
            kind=('AND','ORR','EOR','BIC').index(o['kind'])
            out.append(f'aot_vec_logical(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{kind});')
        else:
            kind=('ADD','SUB','MUL').index(o['kind'])
            out.append(f'aot_vec_int(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VSHIFT_IMM':
        kind=('SHL','SSHR','USHR','SRSHR','URSHR','SSRA','USRA','SRSRA','URSRA','SLI','SRI').index(o['kind'])
        out.append(f'aot_vec_shift_imm(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{o["amount"]},{kind});')
    elif op=='VMAC':
        kind=('MLA','MLS','SMLAL','UMLAL','SMLSL','UMLSL').index(o['kind'])
        out.append(f'aot_vec_mac(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["lane"]},{int(o["upper"])},{kind});')
    elif op=='VPAIR':
        kind=('ADDP','SMAXP','SMINP','UMAXP','UMINP').index(o['kind'])
        out.append(f'aot_vec_pair(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VACROSS':
        kind=('ADDV','SMAXV','SMINV','UMAXV','UMINV','SADDLV','UADDLV').index(o['kind'])
        out.append(f'aot_vec_across(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VWIDEN':
        kind=('SADDL','UADDL','SSUBL','USUBL','SMULL','UMULL').index(o['kind'])
        out.append(f'aot_vec_widen(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["lane"]},{int(o["upper"])},{kind});')
    elif op=='VNARROW':
        kind=('XTN','SQXTN','UQXTN','SQXTUN').index(o['kind'])
        out.append(f'aot_vec_narrow(c,{o["rd"]},{o["rn"]},{o["lane"]},{int(o["upper"])},{kind});')
    elif op=='VSAT':
        kind=('SQADD','UQADD','SQSUB','UQSUB').index(o['kind'])
        out.append(f'aot_vec_sat(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VSHIFT':
        out.append(f'aot_vec_shift(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{int(o["kind"]=="SSHL")});')
    elif op=='VMINMAX':
        kind=('SMAX','SMIN','UMAX','UMIN').index(o['kind'])
        out.append(f'aot_vec_minmax(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VUNARY':
        kind=('ABS','NEG','CNT','NOT','CLZ','CLS').index(o['kind'])
        out.append(f'aot_vec_unary(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VCMP':
        kind=('CMEQ','CMGT','CMGE','CMHI','CMHS','CMTST').index(o['kind'])
        out.append(f'aot_vec_compare(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VEXT':
        out.append(f'aot_vec_extract(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["offset"]});')
    elif op=='VPERM':
        kind=('ZIP1','ZIP2','UZP1','UZP2','TRN1','TRN2').index(o['kind'])
        out.append(f'aot_vec_permute(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VDUP':
        rd=o['rd'];size=o['lane']
        out.append(f'uint64_t lane={reg(o["rn"],64 if size==8 else 32)}; c->vreg[{rd}][0]=0;c->vreg[{rd}][1]=0;')
        out.extend(f'aot_set_lane(c->vreg[{rd}],{size},{i},lane);' for i in range(o['bytes']//size))
    elif op=='VUMOV':
        size=o['lane'];out.append(wr(o['rd'],f'aot_lane(c->vreg[{o["rn"]}],{size},{o["index"]})',64 if size==8 else 32))
    elif op=='VINS':
        size=o['lane'];out.append(f'aot_set_lane(c->vreg[{o["rd"]}],{size},{o["index"]},{reg(o["rn"],64 if size==8 else 32)});')
    elif op in ('VLDR','VSTR'):
        size=o['bytes'];rt=o['rt']
        out.append(f'uint64_t address={reg(o["rn"],64,True)}+{u(o["offset"])};')
        if op=='VLDR':
            out.append(f'uint64_t lo=aot_load(c,address,{min(size,8)});if(c->halted)return;')
            if size==16:out.append('uint64_t hi=aot_load(c,address+8,8);if(c->halted)return;')
            else:out.append('uint64_t hi=0;')
            out.append(f'c->vreg[{rt}][0]=lo&{u((1<<(min(size,8)*8))-1)};c->vreg[{rt}][1]=hi;')
        else:
            out.append(f'aot_store(c,address,{min(size,8)},c->vreg[{rt}][0]);if(c->halted)return;')
            if size==16:out.append(f'aot_store(c,address+8,8,c->vreg[{rt}][1]);if(c->halted)return;')
    elif op in ('LSE_RMW','LSE_CAS'):
        size=o['bytes'];width=64 if size==8 else 32
        flags=int(o['acquire'])|2*int(o['release'])
        source=reg(o['rt'] if op=='LSE_CAS' else o['rs'],width)
        compare=reg(o['rs'],width) if op=='LSE_CAS' else '0'
        dest=o['rs'] if op=='LSE_CAS' else o['rt']
        out.append(f'uint64_t value=0,address={reg(o["rn"],64,True)};')
        out.append(f'if(!aot_lse(c,lse_host,address,{size},{o["kind"]},{flags},{source},{compare},&value))return;')
        out.append(wr(dest,'value',width))
    elif op in ('LDXP','LDAXP','STXP','STLXP'):
        size=o['bytes'];width=size*8
        out.append(f'uint64_t address={reg(o["rn"],64,True)};')
        if op in ('LDXP','LDAXP'):
            out.append(f'uint64_t lo=0,hi=0;if(!aot_excl_load_pair(c,pair_host_ready,address,{size},&lo,&hi))return;')
            if op=='LDAXP':out.append('atomic_thread_fence(memory_order_acquire);')
            out.extend((wr(o['rt'],'lo',width),wr(o['rt2'],'hi',width)))
        else:
            if op=='STLXP':out.append('atomic_thread_fence(memory_order_release);')
            out.append(f'uint32_t status=0;if(!aot_excl_store_pair(c,pair_host_ready,address,{size},{reg(o["rt"],width)},{reg(o["rt2"],width)},&status))return;')
            out.append(wr(o['rs'],'status',32))
    elif op in ('LDXR','LDAXR','STXR','STLXR','LDAR','STLR'):
        size=o['bytes'];width=64 if size==8 else 32
        out.append(f'uint64_t address={reg(o["rn"],64,True)}; if(address&{size-1}){{c->halted=2;return;}}')
        if op in ('LDXR','LDAXR','LDAR'):
            load='aot_load' if op=='LDAR' else 'aot_excl_load'
            out.append(f'uint64_t value={load}(c,address,{size});if(c->halted)return;')
            if op in ('LDAXR','LDAR'):out.append('atomic_thread_fence(memory_order_acquire);')
            out.append(wr(o['rt'],f'aot_extend(value,{size*8},0)',width))
        else:
            if op in ('STLXR','STLR'):out.append('atomic_thread_fence(memory_order_release);')
            if op=='STLR':
                out.append(f'aot_store(c,address,{size},{reg(o["rt"],width)});if(c->halted)return;')
            else:
                out.append(f'uint32_t status=aot_excl_store(c,address,{size},{reg(o["rt"],width)});if(c->halted)return;')
                out.append(wr(o['rs'],'status',32))
    elif op=='CLREX':out.append('aot_clear_excl(c);if(c->halted)return;')
    elif op=='DMB':out.append('atomic_thread_fence(memory_order_seq_cst);')
    elif op in ('MRS','MSR'):
        name=o['register']
        if op=='MRS':
            value='((uint64_t)c->n<<31)|((uint64_t)c->z<<30)|((uint64_t)c->c<<29)|((uint64_t)c->v<<28)' if name=='nzcv' else 'c->'+name
            out.append(wr(o['rt'],'('+value+')'))
        elif name=='nzcv':
            out.append(f'uint64_t bits={reg(o["rt"])};c->n=(bits>>31)&1;c->z=(bits>>30)&1;c->c=(bits>>29)&1;c->v=(bits>>28)&1;')
        else:
            out.append(f'c->{name}={reg(o["rt"])};')
    elif op in ('ADD_EXT','SUB_EXT'):
        w=o['width']; flags=o['set_flags']
        value=f'aot_extreg({reg(o["rm"])},{o["option"]},{o["amount"]})'
        out.append(wr(o['rd'],f'aot_arithmetic(c,{reg(o["rn"],w,True)},{value},{w},{int(op=="SUB_EXT")},{int(flags)})',w,not flags))
    elif op in ('ADC','SBC'):
        w=o['width']
        out.append(wr(o['rd'],f'aot_carry(c,{reg(o["rn"],w)},{reg(o["rm"],w)},{w},{int(op=="SBC")},{int(o["set_flags"])})',w))
    elif op=='EXTR':
        w=o['width']; n=o['amount']; lo=reg(o['rm'],w)
        value=f'(({lo}>>{n})|({reg(o["rn"],w)}<<{w-n}))' if n else lo
        out.append(wr(o['rd'],value,w))
    elif op in ('RBIT','REV16','REV32','REV64','CLZ','CLS'):
        w=o['width']; kind=('RBIT','REV16','REV32','REV64','CLZ','CLS').index(op)
        out.append(wr(o['rd'],f'aot_unary({reg(o["rn"],w)},{w},{kind})',w))
    elif op=='LDR_LITERAL':
        size=o['bytes']; out.append(f'uint64_t value=aot_load(c,{pc_expr(o["address"])},{size});if(c->halted)return;')
        out.append(wr(o['rt'],f'aot_extend(value,{size*8},{int(o["signed"])})',o['width']))
    elif op in ('ADR','ADRP'):
        out.append(wr(o['rd'],pc_expr(o['address'])))
    elif op in ('LDR','STR','LDP','STP'):
        size=o['bytes']; mode=o.get('mode',2)
        # Capture address before changing any register. Only commit writeback
        # after successful accesses; pair loads commit both registers together.
        offset=f'aot_extreg({reg(o["rm"])},{o["option"]},{o["amount"]})' if 'rm' in o else u(o['offset'])
        out.append(f'uint64_t updated={reg(o["rn"],64,True)}+{offset};')
        out.append(f'uint64_t address={reg(o["rn"],64,True) if mode==1 else "updated"};')
        width=o.get('width',64 if size==8 else 32)
        if op in ('LDR','LDP'):
            out.append(f'uint64_t value=aot_load(c,address,{size}); if(c->halted)return;')
            if op=='LDP':out.append(f'uint64_t value2=aot_load(c,address+{size},{size}); if(c->halted)return;')
            out.append(wr(o['rt'],f'aot_extend(value,{size*8},{int(o.get("signed",False))})',width))
            if op=='LDP':out.append(wr(o['rt2'],'value2',width))
        else:
            out.append(f'aot_store(c,address,{size},{reg(o["rt"],width)}); if(c->halted)return;')
            if op=='STP':out.append(f'aot_store(c,address+{size},{size},{reg(o["rt2"],width)}); if(c->halted)return;')
        if mode in (1,3):out.append(wr(o['rn'],'updated',64,True))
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

def generate(image, roots=(), production_candidate=False):
    graph=discover(image,extra_roots=roots)
    require(not graph['unsupported'],'unsupported reachable instructions: '+', '.join(f'{i["pc"]:#x}:{i["word"]:#010x}' for i in graph['instructions'] if i['op']=='UNSUPPORTED'))
    for e in graph['unresolved']:
        require(e['target'] is None or e['kind'] in ('call','branch'),f'fallthrough outside executable range at {e["pc"]:#x}')
    code=['/* Generated deterministically. Do not edit. */','#include "aot_context.h"',
          '#if defined(_WIN32)','#define API __declspec(dllexport)','#else','#define API __attribute__((visibility("default")))','#endif',
          'static uint64_t load_bias;',
          'static uint32_t guard_generation=UINT32_MAX;',
          'static unsigned guard_enabled, guard_host_v2;',
          f'static uint32_t guard_seen[{max(1,len(graph["instructions"]))}];']
    has_lse=any(i['op'] in ('LSE_RMW','LSE_CAS') for i in graph['instructions'])
    require(not (production_candidate and has_lse),'LSE requires experimental atomic extension; no production ABI contract')
    if has_lse:code.append('static AotLseCallback lse_host;')
    has_pair=any(i['op'] in ('LDXP','LDAXP','STXP','STLXP') for i in graph['instructions'])
    if has_pair:
        code.append('static unsigned pair_host_ready='+str(int(production_candidate))+';')
    if production_candidate:
        code.append('static unsigned candidate_gg, candidate_fm, candidate_base;')
    # Emit a compiled native function per basic block. An entry selector
    # admits every discovered PC without duplicating suffixes or decoding guest
    # instructions at runtime. The direct labels are ordinary native branches.
    instructions={i['pc']:i for i in graph['instructions']}
    guard_indices={i['pc']:n for n,i in enumerate(graph['instructions'])}
    for block in graph['blocks']:
        pcs=block['pcs']; name=f'body_{block["start"]:016x}'
        code.append(f'static void {name}(GuestContext*c,unsigned entry) {{')
        if len(pcs)>1:
            code.append('    switch(entry){')
            for j,pc in enumerate(pcs):code.append(f'    case {j}:goto L_{pc:x};')
            code.append('    default:abort();}')
        else:code.append('    (void)entry;')
        for pc in pcs:
            if len(pcs)>1:code.append(f'L_{pc:x}:')
            code.append('    { if(c->chain_budget<=0||c->halted||c->pending_svc!=UINT64_MAX)return;')
            code.append(f'      if(guard_enabled&&!aot_guard_word(c,load_bias,{u(pc)},UINT32_C({instructions[pc]["word"]}),&guard_generation,&guard_seen[{guard_indices[pc]}],guard_host_v2))return;')
            code.append('      --c->chain_budget;')
            code.append('      '+lower(instructions[pc])+' }')
        code.append('}')
        for j,pc in enumerate(pcs):
            code.append(f'static void {function(pc)}(void* raw){{{name}((GuestContext*)raw,{j});}}')
    code+=['typedef struct {uint64_t pc;Block fn;uint32_t word;} Entry;',
           'static const Entry entries[]={']
    for i in graph['instructions']:code.append(f'    {{{u(i["pc"])},{function(i["pc"])},UINT32_C({i["word"]})}},')
    code+=['};','API unsigned kart_aot_experimental_abi(void){return 6;}',
           'API size_t kart_aot_experimental_layout_v1(const size_t** out){',
           '    static const size_t layout[]={offsetof(GuestContext,x),offsetof(GuestContext,pc),offsetof(GuestContext,n),offsetof(GuestContext,z),offsetof(GuestContext,c),offsetof(GuestContext,v),offsetof(GuestContext,mem),offsetof(GuestContext,mem_size),offsetof(GuestContext,mem_base_vaddr),offsetof(GuestContext,halted),offsetof(GuestContext,pending_svc),offsetof(GuestContext,vreg),offsetof(GuestContext,tpidr_el0),offsetof(GuestContext,host_mem),offsetof(GuestContext,tpidrro_el0),offsetof(GuestContext,fpcr),offsetof(GuestContext,fpsr),offsetof(GuestContext,chain_budget),offsetof(GuestContext,fm_reserved),offsetof(GuestContext,fm_table),offsetof(GuestContext,fm_limit),sizeof(GuestContext),offsetof(HostMemoryPrefix,user),offsetof(HostMemoryPrefix,load),offsetof(HostMemoryPrefix,store),offsetof(HostMemoryPrefix,excl_load),offsetof(HostMemoryPrefix,excl_store),offsetof(HostMemoryPrefix,clear_excl),sizeof(HostMemoryPrefix)};',
           '    if(out){*out=layout;}return sizeof(layout)/sizeof(layout[0]);',
           '}',
           'API unsigned kart_aot_experimental_verify_v1(const uint8_t* bytes,uint64_t start,uint64_t size){',
           '    if(!bytes)return 0;',
           '    for(size_t i=0;i<sizeof(entries)/sizeof(entries[0]);++i){',
           '        uint64_t pc=entries[i].pc;uint32_t word;',
           '        if(pc<start||size<4||pc-start>size-4)return 0;',
           '        memcpy(&word,bytes+(pc-start),4);if(word!=entries[i].word)return 0;',
           '    }return 1;',
           '}',
           'API unsigned recomp_image_verify_code_v1(const uint8_t* code){',
           '    if(!code)return 0;',
           '    for(size_t i=0;i<sizeof(entries)/sizeof(entries[0]);++i){',
           '        uint32_t word;memcpy(&word,code+entries[i].pc,4);if(word!=entries[i].word)return 0;',
           '    }return 1;',
           '}',
           'API unsigned recomp_image_guard_v2(unsigned version){guard_host_v2=(version==2);return 2;}',
           'API uint32_t* recomp_image_guard_gen_v1(uint32_t version,uint64_t* lo,uint64_t* end,const uint64_t** base){',
           '    if(version!=2||!lo||!end||!base)return NULL;',
           '    memset(guard_seen,0,sizeof(guard_seen));',
           '    __atomic_store_n(&guard_generation,UINT32_MAX,__ATOMIC_RELEASE);',
           '    *lo=entries[0].pc;*end=entries[sizeof(entries)/sizeof(entries[0])-1].pc+4;*base=&load_bias;',
           '    guard_enabled=1;return &guard_generation;',
           '}',
           'API unsigned recomp_image_fastmem_v1(uint32_t bits,uint32_t stride,uint64_t mask,uint32_t table,uint32_t limit){',
           '    return aot_fm_layout(bits,stride,mask,table,limit);',
           '}',
           f'API uint64_t recomp_image_entry(void){{return {u(image.entry)};}}',
           'API void recomp_image_set_base(uint64_t bias){if(bias!=load_bias){memset(guard_seen,0,sizeof(guard_seen));__atomic_store_n(&guard_generation,UINT32_MAX,__ATOMIC_RELEASE);}load_bias=bias;}',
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
           '        b(raw);',
           '    }','}']
    if has_lse:
        code.append('API unsigned kart_aot_experimental_lse_v1(unsigned version,AotLseCallback callback){lse_host=version==1?callback:NULL;return lse_host!=NULL;}')
    if has_pair:
        code.append('API unsigned kart_aot_experimental_pair_v1(uint32_t load,uint32_t store,uint32_t bytes){pair_host_ready=aot_pair_layout(load,store,bytes);return pair_host_ready;}')
    if production_candidate:
        # No claim of complete FPX1/DM1 or GW1 no-per-block-check mode.
        # Candidate modules keep GG1 checks active, even with whole-image verification.
        code.extend(('API unsigned recomp_image_abi(void){return 6;}',
                     'API unsigned recomp_image_features(void){return 3u;}'))
        replacements={
            '    guard_enabled=1;return &guard_generation;':
                '    guard_enabled=1;candidate_gg=1;candidate_fm=0;return &guard_generation;',
            '    return aot_fm_layout(bits,stride,mask,table,limit);':
                '    candidate_fm=candidate_gg&&aot_fm_layout(bits,stride,mask,table,limit);return candidate_fm;',
            'API void recomp_image_set_base(uint64_t bias){if(bias!=load_bias){memset(guard_seen,0,sizeof(guard_seen));__atomic_store_n(&guard_generation,UINT32_MAX,__ATOMIC_RELEASE);}load_bias=bias;}':
                'API void recomp_image_set_base(uint64_t bias){if(bias!=load_bias){memset(guard_seen,0,sizeof(guard_seen));__atomic_store_n(&guard_generation,UINT32_MAX,__ATOMIC_RELEASE);}load_bias=bias;candidate_base=bias&&!(bias&4095)&&bias<(UINT64_C(1)<<39)&&entries[sizeof(entries)/sizeof(entries[0])-1].pc<=(UINT64_C(1)<<39)-bias-4;}',
            '    if(pc<load_bias||(pc&3))return NULL;':
                '    if(!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2||pc<load_bias||(pc&3))return NULL;',
            '        Block b=recomp_image_lookup(c->pc);if(!b)return;':
                '        if(!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2){c->halted=2;return;} Block b=recomp_image_lookup(c->pc);if(!b)return;',
            '    if(version!=2||!lo||!end||!base)return NULL;':
                '    if(version!=2||!lo||!end||!base){candidate_gg=0;candidate_fm=0;return NULL;}',
        }
        require(all(line in code for line in replacements),'internal candidate ABI emission mismatch')
        code=[replacements.get(line,line) for line in code]
        # Previously obtained entry pointers also refuse execution if a later
        # quiescent negotiation revokes readiness.
        code=[line.replace('    { if(c->chain_budget<=0||c->halted||c->pending_svc!=UINT64_MAX)return;',
                          '    { if(!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2){c->halted=2;return;} if(c->chain_budget<=0||c->halted||c->pending_svc!=UINT64_MAX)return;') for line in code]
        # Prevent ELF symbol interposition when several candidates are linked
        # into the same process. The internal dispatcher never calls a public
        # name that could be resolved to another module.
        code=[line.replace('API Block recomp_image_lookup(uint64_t pc){','static Block candidate_lookup(uint64_t pc){')
              .replace('Block b=recomp_image_lookup(c->pc);','Block b=candidate_lookup(c->pc);') for line in code]
        code.append('API Block recomp_image_lookup(uint64_t pc){return candidate_lookup(pc);}')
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
