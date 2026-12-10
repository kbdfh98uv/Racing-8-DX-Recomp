#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic ahead-of-time C emitter for the supported AArch64 subset.
Experimental ABI6 context layout only; not a strict-engine module yet.
No runtime opcode decoding, interpreter or JIT.
"""
import argparse
from array import array
from contextlib import suppress
import hashlib
import json
from itertools import chain, islice
from dispatch_pages import page_windows
from pathlib import Path
import shutil
from inspect_image import parse, require, ImageError, LIMIT
from cfg import DEFAULT_MAX_INSTRUCTIONS, discover
from aarch64 import MASK
from flow_decode import GUEST_CTR_EL0, HOSTED_SYSTEM_OPS

CANDIDATE_BASE_FEATURES=3  # FM1 | GG1
CANDIDATE_COUNTER1=1<<5
CANDIDATE_CACHE_GEOMETRY1=1<<6
CANDIDATE_SYSTEM_EVENTS1=1<<7

def u(n): return f'UINT64_C(0x{n&MASK:x})'
def reg(r,width=64,sp=False):
    # Register indices and W/X/SP interpretation are already decoded.
    # Keep W reads unsigned 64-bit after truncation: lower() relies on
    # that promotion for shifts, complements and modular arithmetic.
    if r==31 and not sp:return 'UINT64_C(0)'
    return f'((uint64_t)(uint32_t)c->x[{r}])' if width==32 else f'c->x[{r}]'

def wr(r,value,width=64,sp=False):
    # Discarding XZR/WZR must still evaluate the RHS (e.g. NZCV updates
    # in ADDS/SUBS). W writes zero-extend, including WSP writes.
    if r==31 and not sp:return f'(void)({value});'
    cast='(uint32_t)' if width==32 else '(uint64_t)'
    return f'c->x[{r}]={cast}({value});'
def pc_expr(pc): return f'(load_bias+{u(pc)})'
def function(pc): return f'blk_{pc:016x}'

def lower(ins, production_candidate=False, *, guest_cpu=None, candidate_system_events=False):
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
    elif op=='VPMULL':
        out.append(f"aot_vec_pmull(c,{o['rd']},{o['rn']},{o['rm']},{o['lane']});")
    elif op=='CRC32':
        seed=reg(o['rn'],32)
        value=reg(o['rm'],64 if o['bytes']==8 else 32)
        out.append(wr(o['rd'],f"aot_crc32({seed},{value},{o['bytes']},{int(o['castagnoli'])})",32))
    elif op=='VAES':
        out.append(f'aot_vec_aes(c,{o["rd"]},{o["rn"]},{o["kind"]});')
    elif op=='VSHA1':
        out.append(f'aot_vec_sha1(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["kind"]});')
    elif op=='VSHA256':
        out.append(f'aot_vec_sha256(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["kind"]});')
    elif op in ('VFP_BINARY','VFP_SQRT'):
        kind=4 if op=='VFP_SQRT' else ('FADD','FSUB','FMUL','FDIV').index(o['kind'])
        out.append(f'if(!aot_vec_fp(c,{o["rd"]},{o["rn"]},{o.get("rm",0)},{o["width"]},{o["bytes"]},{kind})){{return;}}')
    elif op=='VFP_RECIP_EST':
        out.append(f'if(!aot_vec_fp32_recip_est(c,{o["rd"]},{o["rn"]},{int(o["sqrt"])})){{return;}}')
    elif op=='VFP_RECIP_STEP':
        out.append(f'if(!aot_vec_fp32_recip_step(c,{o["rd"]},{o["rn"]},{o["rm"]},{int(o["sqrt"])})){{return;}}')
    elif op=='VFP_TO_INT_Z':
        out.append(f'if(!aot_vec_fp_to_int_z(c,{o["rd"]},{o["rn"]},{o["width"]},'
                   f'{o["bytes"]},{int(o["signed"])})){{return;}}')
    elif op=='VINT_TO_FP':
        out.append(f'if(!aot_vec_scvtf(c,{o["rd"]},{o["rn"]},{o["width"]},{o["bytes"]})){{return;}}')
    elif op=='VFP_COMPARE':
        out.append(f'if(!aot_vec_fp32_compare(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},'
                   f'{o["cmp"]},{int(o["zero"])})){{return;}}')
    elif op=='VFP_PAIR_ADD':
        out.append(f'if(!aot_vec_fp_pair_add(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["width"]},'
                   f'{o["bytes"]},{int(o["scalar"])})){{return;}}')
    elif op=='VFP_SIGN':
        out.append(f'if(!aot_vec_fp_sign(c,{o["rd"]},{o["rn"]},{o["width"]},'
                   f'{o["bytes"]},{int(o["negate"])})){{return;}}')
    elif op=='VFMUL_ELEMENT':
        out.append(f'if(!aot_vec_fp_lanes(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["width"]},'
                   f'{o["bytes"]},2,{o["index"]})){{return;}}')
    elif op=='VFP_FUSED':
        out.append(f'if(!aot_vec_fused(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["width"]},{o["bytes"]},{o["index"]},{int(o["subtract"])})){{return;}}')
    elif op=='FP_FUSED':
        out.append(f'if(!aot_fp_fused(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["ra"]},{o["width"]},{o["kind"]})){{return;}}')
    elif op=='FP_BINARY':
        kind={'FADD':0,'FSUB':1,'FMUL':2,'FDIV':3,'FNMUL':5}[o['kind']]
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
    elif op=='FP_CCMP':
        flags=o['nzcv']
        out.append(f'if(aot_cond(c,{o["cond"]})){{'
                   f'if(!aot_fp_compare(c,{o["rn"]},{o["rm"]},{o["width"]},0,{int(o["signal"])})){{return;}}}}'
                   f'else{{c->n={(flags>>3)&1};c->z={(flags>>2)&1};c->c={(flags>>1)&1};c->v={flags&1};}}')
    elif op=='FP_SELECT':
        out.append(f'aot_fp_write(c,{o["rd"]},{o["width"]},aot_cond(c,{o["cond"]})?c->vreg[{o["rn"]}][0]:c->vreg[{o["rm"]}][0]);')
    elif op=='FP_MINMAX':
        out.append(f'if(!aot_fp_minmax(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["width"]},{int(o["minimum"])},{int(o["number"])})){{return;}}')
    elif op=='INT_TO_FP':
        out.append(f'if(!aot_int_to_fp(c,{o["rd"]},{reg(o["rn"],o["width"])},{o["width"]},{o["fp_width"]},{int(o["signed"])})){{return;}}')
    elif op=='SIMD_INT_TO_FP':
        w=o['width']
        out.append(f'if(!aot_int_to_fp(c,{o["rd"]},c->vreg[{o["rn"]}][0],{w},{w},{int(o["signed"])})){{return;}}')
    elif op=='FP_CVT_SD':
        out.append(f'if(!aot_fp_cvt_sd(c,{o["rd"]},{o["rn"]},{int(o["widen"])})){{return;}}')
    elif op=='FP_ROUND':
        out.append(f'if(!aot_fp_round(c,{o["rd"]},{o["rn"]},{o["width"]},{o["rounding"]})){{return;}}')
    elif op=='FP_TO_INT_ROUND':
        w=o['width']
        out.append(f'uint64_t value;if(!aot_fp_to_int_round(c,c->vreg[{o["rn"]}][0],{w},{o["fp_width"]},{int(o["signed"])},{o["rounding"]},&value)){{return;}}')
        out.append(wr(o['rd'],'value',w))
    elif op=='FP_TO_INT':
        w=o['width']
        out.append(f'uint64_t value;if(!aot_fp_to_int(c,c->vreg[{o["rn"]}][0],{w},{o["fp_width"]},{int(o["signed"])},&value)){{return;}}')
        out.append(wr(o['rd'],'value',w))
    elif op=='FP_TO_FIXED':
        w=o['width']
        out.append(f'uint64_t value;if(!aot_fp_to_int_scaled(c,c->vreg[{o["rn"]}][0],{w},{o["fp_width"]},'
                   f'{int(o["signed"])},4,{o["fbits"]},&value)){{return;}}')
        out.append(wr(o['rd'],'value',w))
    elif op=='FMOV_IMM':
        out.append(f'aot_fp_write(c,{o["rd"]},{o["width"]},{u(o["bits"])});')
    elif op=='FMOV_BITS':
        w=o['width'];rd=o['rd'];rn=o['rn']
        if o['direction']=='to_gpr':out.append(wr(rd,f'c->vreg[{rn}][0]',w))
        else:
            value=reg(rn,w) if o['direction']=='from_gpr' else f'c->vreg[{rn}][0]'
            out.append(f'c->vreg[{rd}][0]=({value})&{u((1<<w)-1)};c->vreg[{rd}][1]=0;')
    elif op in ('VLOGIC','VINT'):
        if op=='VLOGIC':
            kind=('AND','ORR','EOR','BIC','BSL','BIT','BIF').index(o['kind'])
            out.append(f'aot_vec_logical(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{kind});')
        else:
            kind=('ADD','SUB','MUL').index(o['kind'])
            out.append(f'aot_vec_int(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VSHIFT_IMM':
        kind=('SHL','SSHR','USHR','SRSHR','URSHR','SSRA','USRA','SRSRA','URSRA','SLI','SRI').index(o['kind'])
        out.append(f'aot_vec_shift_imm(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{o["amount"]},{kind});')
    elif op=='VMUL_ELEMENT_S':
        out.append(f'aot_vec_mul_element_s(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["index"]},'
                   f'{int(o["q"])},{int(o["accumulate"])});')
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
    elif op=='VSHLL':
        out.append(f'aot_vec_widen_shift(c,{o["rd"]},{o["rn"]},{o["lane"]},'
                   f'{o["shift"]},{int(o["upper"])},{int(o["signed"])});')
    elif op=='VSHRN':
        out.append(f'aot_vec_narrow_shift(c,{o["rd"]},{o["rn"]},{o["lane"]},'
                   f'{o["shift"]},{int(o["upper"])});')
    elif op=='VSQRSHRN':
        out.append(f'aot_vec_sat_round_narrow(c,{o["rd"]},{o["rn"]},{o["lane"]},'
                   f'{o["shift"]},{int(o["upper"])});')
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
    elif op=='VREV':
        out.append(f'aot_vec_reverse(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["group"]},{o["lane"]});')
    elif op=='VUNARY':
        kind=('ABS','NEG','CNT','NOT','CLZ','CLS').index(o['kind'])
        out.append(f'aot_vec_unary(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VCMP_ZERO':
        kind={'CMEQ':0,'CMGT':1,'CMGE':2,'CMLT':1,'CMLE':2}[o['kind']]
        reverse=int(o['kind'] in ('CMLT','CMLE'))
        out.append(f'aot_vec_compare_zero(c,{o["rd"]},{o["rn"]},{o["bytes"]},{o["lane"]},{kind},{reverse});')
    elif op=='VCMP':
        kind=('CMEQ','CMGT','CMGE','CMHI','CMHS','CMTST').index(o['kind'])
        out.append(f'aot_vec_compare(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VTABLE':
        out.append(f'aot_vec_table(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["count"]},{int(o["extend"])});')
    elif op=='VEXT':
        out.append(f'aot_vec_extract(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["offset"]});')
    elif op=='VPERM':
        kind=('ZIP1','ZIP2','UZP1','UZP2','TRN1','TRN2').index(o['kind'])
        out.append(f'aot_vec_permute(c,{o["rd"]},{o["rn"]},{o["rm"]},{o["bytes"]},{o["lane"]},{kind});')
    elif op=='VMOV_IMM':
        rd=o['rd'];lo=u(o['low']);hi=u(o['high'])
        out.append(f'c->vreg[{rd}][0]={lo}; c->vreg[{rd}][1]={hi};')
    elif op=='VDUP':
        rd=o['rd'];size=o['lane']
        out.append(f'uint64_t lane={reg(o["rn"],64 if size==8 else 32)}; c->vreg[{rd}][0]=0;c->vreg[{rd}][1]=0;')
        out.extend(f'aot_set_lane(c->vreg[{rd}],{size},{i},lane);' for i in range(o['bytes']//size))
    elif op=='VDUP_LANE':
        rd=o['rd'];size=o['lane']
        # Capture the source before clearing the destination, including Rd == Rn.
        out.append(f'uint64_t lane=aot_lane(c->vreg[{o["rn"]}],{size},{o["index"]}); c->vreg[{rd}][0]=0;c->vreg[{rd}][1]=0;')
        out.extend(f'aot_set_lane(c->vreg[{rd}],{size},{i},lane);' for i in range(o['bytes']//size))
    elif op=='VDUP_SCALAR':
        rd=o['rd'];rn=o['rn'];size=o['lane'];index=o['index']
        out.append(f'c->vreg[{rd}][0]=aot_lane(c->vreg[{rn}],{size},{index}); c->vreg[{rd}][1]=0;')
    elif op=='VINS_LANE':
        rd=o['rd'];rn=o['rn'];size=o['lane']
        out.append(f'aot_set_lane(c->vreg[{rd}],{size},{o["index"]},'
                   f'aot_lane(c->vreg[{rn}],{size},{o["source_index"]}));')
    elif op=='VSMOV':
        size=o['lane']
        out.append(wr(o['rd'],f'aot_extend(aot_lane(c->vreg[{o["rn"]}],{size},{o["index"]}),{size*8},1)',o['width']))
    elif op=='VUMOV':
        size=o['lane'];out.append(wr(o['rd'],f'aot_lane(c->vreg[{o["rn"]}],{size},{o["index"]})',64 if size==8 else 32))
    elif op=='VINS':
        size=o['lane'];out.append(f'aot_set_lane(c->vreg[{o["rd"]}],{size},{o["index"]},{reg(o["rn"],64 if size==8 else 32)});')
    elif op in ('VLDP','VSTP'):
        size=o['bytes'];rt=o['rt'];rt2=o['rt2'];mode=o['mode']
        out.append(f'uint64_t updated={reg(o["rn"],64,True)}+{u(o["offset"])};')
        out.append(f'uint64_t address={reg(o["rn"],64,True) if mode==1 else "updated"};')
        if op=='VLDP':
            if size==16:
                out.append('uint64_t a=0,b=0,d=0,e=0;if(!aot_load_pair(c,address,8,&a,&b)){return;} if(!aot_load_pair(c,address+16,8,&d,&e)){return;}')
                out.append(f'c->vreg[{rt}][0]=a;c->vreg[{rt}][1]=b;c->vreg[{rt2}][0]=d;c->vreg[{rt2}][1]=e;')
            else:
                out.append(f'uint64_t a=0,b=0;if(!aot_load_pair(c,address,{size},&a,&b)){{return;}}')
                mask=u((1<<(size*8))-1)
                out.append(f'c->vreg[{rt}][0]=a&{mask};c->vreg[{rt}][1]=0;c->vreg[{rt2}][0]=b&{mask};c->vreg[{rt2}][1]=0;')
        else:
            for r,offset in ((rt,0),(rt2,size)):
                out.append(f'aot_store(c,address+{offset},{min(size,8)},c->vreg[{r}][0]);if(c->halted){{return;}}')
                if size==16:out.append(f'aot_store(c,address+{offset+8},8,c->vreg[{r}][1]);if(c->halted){{return;}}')
        if mode in (1,3):out.append(wr(o['rn'],'updated',64,True))
    elif op=='VSTRUCT':
        size=o['bytes'];rt=o['rt'];kind=o['kind']
        count=o.get('count',1)
        out.append(f'uint64_t address={reg(o["rn"],64,True)};')
        if o['post']:
            increment=u(size*count) if o['rm']==31 else reg(o['rm'])
            out.append(f'uint64_t updated=address+{increment};')
        if kind=='list':
            # Capture all load results before committing vector destinations.
            for i in range(count):
                addr=f'(address+{i*size})'
                r=(rt+i)&31
                if o['load']:
                    if size==16:out.append(f'uint64_t lo{i}=0,hi{i}=0;if(!aot_load_pair(c,{addr},8,&lo{i},&hi{i})){{return;}}')
                    else:out.append(f'uint64_t lo{i}=aot_load(c,{addr},8);if(c->halted)return;uint64_t hi{i}=0;')
                else:
                    out.append(f'aot_store(c,{addr},8,c->vreg[{r}][0]);if(c->halted)return;')
                    if size==16:out.append(f'aot_store(c,{addr}+8,8,c->vreg[{r}][1]);if(c->halted)return;')
            if o['load']:
                for i in range(count):
                    r=(rt+i)&31
                    out.append(f'c->vreg[{r}][0]=lo{i};c->vreg[{r}][1]=hi{i};')
        elif kind=='ld2':
            out.append(f'if(!aot_load_interleaved_pair(c,address,{rt},{size},{o["lane"]})){{return;}}')
        elif kind in ('st2','st4'):
            out.append(f'if(!aot_store_interleaved(c,address,{rt},{size},{o["lane"]},{count})){{return;}}')
        elif o['load']:
            out.append(f'uint64_t lane=aot_load(c,address,{size});if(c->halted)return;')
            if kind=='lane':out.append(f'aot_set_lane(c->vreg[{rt}],{size},{o["index"]},lane);')
            else:
                out.append(f'c->vreg[{rt}][0]=0;c->vreg[{rt}][1]=0;')
                out.extend(f'aot_set_lane(c->vreg[{rt}],{size},{i},lane);' for i in range(o['total']//size))
        else:
            out.append(f'aot_store(c,address,{size},aot_lane(c->vreg[{rt}],{size},{o["index"]}));if(c->halted)return;')
        if o['post']:out.append(wr(o['rn'],'updated',64,True))
    elif op in ('VLDR','VSTR'):
        size=o['bytes'];rt=o['rt'];mode=o.get('mode',2)
        offset=f'aot_extreg({reg(o["rm"])},{o["option"]},{o["amount"]})' if 'rm' in o else u(o['offset'])
        out.append(f'uint64_t updated={reg(o["rn"],64,True)}+{offset};')
        out.append(f'uint64_t address={reg(o["rn"],64,True) if mode==1 else "updated"};')
        if op=='VLDR':
            if size==16:out.append('uint64_t lo=0,hi=0;if(!aot_load_pair(c,address,8,&lo,&hi)){return;}')
            else:out.append(f'uint64_t lo=aot_load(c,address,{size});if(c->halted)return;uint64_t hi=0;')
            out.append(f'c->vreg[{rt}][0]=lo&{u((1<<(min(size,8)*8))-1)};c->vreg[{rt}][1]=hi;')
        else:
            out.append(f'aot_store(c,address,{min(size,8)},c->vreg[{rt}][0]);if(c->halted)return;')
            if size==16:out.append(f'aot_store(c,address+8,8,c->vreg[{rt}][1]);if(c->halted)return;')
        if mode in (1,3):out.append(wr(o['rn'],'updated',64,True))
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
        if candidate_system_events:
            event=8 if op in ('LDXP','LDAXP') else 9
            out.append(f'if(address&{2*size-1}){{aot_alignment_event(c,candidate_event_host,{event},UINT32_C({ins["word"]}),address);return;}}')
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
        out.append(f'uint64_t address={reg(o["rn"],64,True)};')
        if candidate_system_events and size>1:
            event=10 if op=='LDAR' else 11 if op=='STLR' else 8 if op in ('LDXR','LDAXR') else 9
            out.append(f'if(address&{size-1}){{aot_alignment_event(c,candidate_event_host,{event},UINT32_C({ins["word"]}),address);return;}}')
        else:
            out.append(f'if(address&{size-1}){{c->halted=2;return;}}')
        if op in ('LDXR','LDAXR','LDAR'):
            load='aot_ordered_load' if op=='LDAR' else 'aot_excl_load'
            out.append(f'uint64_t value={load}(c,address,{size});if(c->halted)return;')
            if op=='LDAXR':out.append('atomic_thread_fence(memory_order_acquire);')
            out.append(wr(o['rt'],f'aot_extend(value,{size*8},0)',width))
        else:
            if op=='STLXR':out.append('atomic_thread_fence(memory_order_release);')
            if op=='STLR':
                out.append(f'aot_ordered_store(c,address,{size},{reg(o["rt"],width)});if(c->halted)return;')
            else:
                out.append(f'uint32_t status=aot_excl_store(c,address,{size},{reg(o["rt"],width)});if(c->halted)return;')
                out.append(wr(o['rs'],'status',32))
    elif op=='CLREX':out.append('aot_clear_excl(c);if(c->halted)return;')
    elif op=='DMB':out.append('atomic_thread_fence(memory_order_seq_cst);')
    elif op in HOSTED_SYSTEM_OPS:
        address=reg(o['rt']) if 'rt' in o else '0'
        if production_candidate:
            out.append(f'if(!aot_candidate_event(c,candidate_event_host,{HOSTED_SYSTEM_OPS[op]},UINT32_C({ins["word"]}),{address})){{return;}}')
        else:
            out.append(f'if(!aot_hosted_system(c,system_host,{HOSTED_SYSTEM_OPS[op]},{address})){{return;}};')
    elif op=='HOSTED_UNDEFINED':
        if production_candidate:
            return f'(void)aot_candidate_event(c,candidate_event_host,7,UINT32_C({ins["word"]}),0);return;'
        return 'c->halted=3;return;'
    elif op=='MRS_CTR_EL0':
        require(guest_cpu in GUEST_CTR_EL0,'CTR_EL0 requires an explicit guest CPU profile')
        out.append(wr(o['rt'],u(GUEST_CTR_EL0[guest_cpu])))
    elif op=='MRS_CNTPCT':
        read=('aot_read_bound_cntpct(c,candidate_cntpct,&count)' if production_candidate
              else 'aot_read_cntpct(c,cntpct_host,&count)')
        out.append(f'uint64_t count;if(!{read})return;')
        out.append(wr(o['rt'],'count'))
    elif op in ('MRS','MSR'):
        name=o['register']
        # A57 exposes only implemented register fields. In particular, its FP
        # exception enable bits are RES0, not a reason to stop execution.
        mask={'fpcr':'UINT64_C(0x07c00000)','fpsr':'UINT64_C(0xf800009f)'}.get(name) if guest_cpu=='cortex-a57' else None
        if op=='MRS':
            value='((uint64_t)c->n<<31)|((uint64_t)c->z<<30)|((uint64_t)c->c<<29)|((uint64_t)c->v<<28)' if name=='nzcv' else 'c->'+name
            if mask:value=f'({value}&{mask})'
            out.append(wr(o['rt'],'('+value+')'))
        elif name=='nzcv':
            out.append(f'uint64_t bits={reg(o["rt"])};c->n=(bits>>31)&1;c->z=(bits>>30)&1;c->c=(bits>>29)&1;c->v=(bits>>28)&1;')
        else:
            value=reg(o['rt'])
            if mask:value=f'({value}&{mask})'
            out.append(f'c->{name}={value};')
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
            if op=='LDP':out.append(f'uint64_t value=0,value2=0;if(!aot_load_pair(c,address,{size},&value,&value2)){{return;}}')
            else:out.append(f'uint64_t value=aot_load(c,address,{size}); if(c->halted)return;')
            out.append(wr(o['rt'],f'aot_extend(value,{size*8},{int(o.get("signed",False))})',width))
            if op=='LDP':out.append(wr(o['rt2'],f'aot_extend(value2,{size*8},{int(o.get("signed",False))})',width))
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
    # Non-SP PRFM is a discardable Arm memory-system hint. Do not probe
    # the guest address or invoke memory/MMIO callbacks to implement it.
    # YIELD is an optional PE hint, not the guest's scheduler syscall.
    elif op not in ('NOP','PRFM','YIELD'):raise ImageError(f'unsupported instruction {ins["word"]:#010x} at {pc:#x}')
    out.append(f'c->pc={nextpc};')
    return ' '.join(out)

def sparse_table_lines(instructions,narrow):
    if narrow:yield 'typedef struct {uint32_t pc,word;Block fn;} Entry;'
    else:yield 'typedef struct {uint64_t pc;Block fn;uint32_t word;} Entry;'
    yield 'static const Entry entries[]={'
    for ins in instructions:
        pc=ins['pc']; word=ins['word']
        if narrow:yield f'    {{{u(pc)},UINT32_C({word}),{function(pc)}}},'
        else:yield f'    {{{u(pc)},{function(pc)},UINT32_C({word})}},'
    yield '};'


def run_table_lines(instructions,runs,narrow,pages):
    if pages is not None:
        _,windows=pages
        index_type='uint16_t' if len(runs)<=0xffff else 'uint32_t'
        yield f'typedef struct {{{index_type} lo,hi;}} PcPage;'
        yield 'static const PcPage pc_pages[]={'
        for lo,hi in windows:yield f'    {{{lo}u,{hi}u}},'
        yield '};'
    pc_type='uint32_t' if narrow else 'uint64_t'
    yield f'typedef struct {{{pc_type} pc;uint32_t first,count;}} PcRun;'
    yield 'static const PcRun pc_runs[]={'
    for pc,first,n in runs:yield f'    {{{u(pc)},{first}u,{n}u}},'
    yield '};'
    yield 'static const Block entry_functions[]={'
    for ins in instructions:yield f'    {function(ins["pc"])},'
    yield '};'
    yield 'static const uint32_t entry_words[]={'
    for ins in instructions:yield f'    UINT32_C({ins["word"]}),'
    yield '};'


def dispatch_tables(code,instructions,compact):
    """Choose the smallest sparse or run table on the x86-64 host ABI.

    Guest and rebased addresses stay 64-bit. Only stored image-relative PCs
    can be narrow, and only if every entry fits. Never allocate across holes.
    Return lazy C table lines and the rewritten ABI footer separately.
    """
    if not compact:return sparse_table_lines(instructions,False),code
    count=len(instructions)
    narrow=bool(count and instructions[-1]['pc']<=0xffffffff)
    # Sparse: 16/PC with a u32 PC, otherwise 24. Split data: 12/PC
    # plus 12 or 16 per run. Choose sparse on ties (one search, one table).
    run_bytes=12 if narrow else 16
    available_bytes=((16 if narrow else 24)-12)*count
    runs=[]
    if 8<=count<=0xffffffff:
        for i,ins in enumerate(instructions):
            pc=ins['pc']
            if runs and pc==runs[-1][0]+4*runs[-1][2]:
                runs[-1][2]+=1
            else:
                if (len(runs)+1)*run_bytes>=available_bytes:
                    runs.clear()
                    break # Further runs cannot make this layout smaller.
                runs.append([pc,i,1])
    if not runs:
        if narrow:
            last='entries[sizeof(entries)/sizeof(entries[0])-1].pc'
            code=[line.replace(last+'+4','(uint64_t)'+last+'+4') for line in code]
        return sparse_table_lines(instructions,narrow),code
    old_lookup=['    size_t lo=0,hi=sizeof(entries)/sizeof(entries[0]);',
                '    while(lo<hi){size_t m=lo+(hi-lo)/2;if(entries[m].pc<off)lo=m+1;else hi=m;}',
                '    return lo<sizeof(entries)/sizeof(entries[0])&&entries[lo].pc==off?entries[lo].fn:NULL;']
    pos=code.index(old_lookup[0])
    require(code[pos:pos+3]==old_lookup,'compact lookup emission mismatch')
    pages=page_windows(runs,run_bytes)
    if len(runs)==1:
        lookup=['    const PcRun*r=&pc_runs[0];']
    else:
        lookup=['    size_t lo=0,hi=sizeof(pc_runs)/sizeof(pc_runs[0]);']
        if pages is not None:
            first,_=pages
            # The window includes a predecessor, but exact run membership
            # below still rejects every missing PC.
            lookup=[f'    const uint64_t page=(off>>12)-{u(first)};',
                    '    if(page>=sizeof(pc_pages)/sizeof(pc_pages[0]))return NULL;',
                    '    const PcPage*w=&pc_pages[page];',
                    '    size_t lo=w->lo,hi=w->hi;']
        lookup.extend(('    while(lo<hi){size_t m=lo+(hi-lo)/2;if(pc_runs[m].pc<=off)lo=m+1;else hi=m;}',
                       '    if(!lo){return NULL;}',
                       '    const PcRun*r=&pc_runs[lo-1];'))
    lookup.extend(('    if(off<r->pc||(off&3)){return NULL;}',
                   '    const uint64_t slot=(off-r->pc)>>2;',
                   '    return slot<r->count?entry_functions[r->first+slot]:NULL;'))
    code[pos:pos+3]=lookup
    # Whole-image verification walks runs in sorted order. Preserve the
    # byte-range checks and exact original instruction words.
    verify_loop=False
    for i,line in enumerate(code):
        if line=='    for(size_t i=0;i<sizeof(entries)/sizeof(entries[0]);++i){':
            code[i]='    for(size_t k=0;k<sizeof(pc_runs)/sizeof(pc_runs[0]);++k){\n      for(uint32_t j=0;j<pc_runs[k].count;++j){'
            verify_loop=True
        elif verify_loop and line=='    }return 1;':
            code[i]='      }\n    }\n    return 1;'
            verify_loop=False
        elif 'uint64_t pc=entries[i].pc;uint32_t word;' in line:
            code[i]='        uint64_t pc=pc_runs[k].pc+4*(uint64_t)j;uint32_t word;'
        elif 'memcpy(&word,bytes+(pc-start),4);if(word!=entries[i].word)' in line:
            code[i]=line.replace('entries[i].word','entry_words[pc_runs[k].first+j]')
        elif 'memcpy(&word,code+entries[i].pc,4);if(word!=entries[i].word)' in line:
            code[i]=line.replace('entries[i].pc','(pc_runs[k].pc+4*(uint64_t)j)').replace('entries[i].word','entry_words[pc_runs[k].first+j]')
        elif 'entries[0].pc' in line or 'entries[sizeof(entries)/sizeof(entries[0])-1].pc' in line:
            code[i]=line.replace('entries[0].pc',u(instructions[0]['pc'])).replace(
                'entries[sizeof(entries)/sizeof(entries[0])-1].pc',u(instructions[-1]['pc']))
    require(not any('entries[' in line or 'sizeof(entries)' in line for line in code),'compact table emission mismatch')
    return run_table_lines(instructions,runs,narrow,pages),code


def native_regions(blocks, instruction_at, enabled):
    """Yield bounded direct-edge regions without staging a second graph."""
    if not enabled:
        for block in blocks:yield [block]
        return

    def targets(block):
        if instruction_at(block['pcs'][-1])['flow'] not in ('branch','conditional','next'):return set()
        return {e['target'] for e in block['successors'] if e['kind'] in ('branch','fallthrough')}
    region=[];count=0;starts=set();outgoing=set()
    for block in blocks:
        pcs=block['pcs']
        edges=targets(block)
        # An already proven direct edge can cross unclassified inline words.
        # Never emit the skipped words or add roots. Keep the region and
        # layout span bounded so a far jump cannot inflate a C function.
        if (region and count+len(pcs)<=64
            and 0<=pcs[0]-region[-1]['pcs'][-1]-4<=4096
            and pcs[-1]-region[0]['pcs'][0]<=8192
            and (pcs[0] in outgoing or starts&edges)):
            region.append(block);count+=len(pcs);starts.add(pcs[0])
            outgoing.update(edges)
        else:
            if region:yield region
            region=[block];count=len(pcs);starts={pcs[0]};outgoing=set(edges)
    if region:yield region

def _guard_index(instructions):
    """Resolve a discovered PC to its ordinal without changing guard layout."""
    n=len(instructions)
    if n:
        # Discovery returns sorted, unique, four-byte-aligned PCs.
        base=instructions[0]['pc']
        slots=((instructions[-1]['pc']-base)>>2)+1
        if slots==n:
            def index(pc):
                delta=pc-base
                slot=delta>>2
                if delta&3 or not 0<=slot<n:raise KeyError(pc)
                return slot
            return index
        if n<0xffffffff and slots<=4*n and array('I').itemsize==4:
            missing=0xffffffff
            ids=array('I',[missing])*slots
            for i,row in enumerate(instructions):ids[(row['pc']-base)>>2]=i
            def index(pc):
                delta=pc-base
                slot=delta>>2
                if delta&3 or not 0<=slot<slots:raise KeyError(pc)
                i=ids[slot]
                if i==missing:raise KeyError(pc)
                return i
            return index
    # A large gap between executable segments must not inflate the array.
    return {ins['pc']:i for i,ins in enumerate(instructions)}.__getitem__


def generate(image, roots=(), production_candidate=False, *, compact_dispatch=True,
             local_chains=False, max_instructions=DEFAULT_MAX_INSTRUCTIONS, guest_cpu=None,
             compact_graph=False, source_stream=None, abi_switch_roots=False, full_text_candidates=False, hosted_system=False,
             candidate_entry_gate=None, candidate_system_events=False):
    """Return native source and graph, or write source to a supplied text stream.

    The caller owns and closes the stream. Bundle builds can discard partial
    output on error; guards and dispatch tables are identical in both modes.
    """
    if candidate_entry_gate is None:candidate_entry_gate=local_chains
    require(not (production_candidate and hosted_system),'hosted system is experimental only')
    require(not candidate_system_events or (production_candidate and guest_cpu=='cortex-a57'),
            'candidate system events require ABI6 candidate and Cortex-A57 profile')
    graph=discover(image,max_instructions=max_instructions,extra_roots=roots,
                   guest_cpu=guest_cpu,compact_records=compact_graph,abi_switch_roots=abi_switch_roots,full_text_candidates=full_text_candidates,hosted_system=hosted_system or candidate_system_events)
    instructions=graph['instructions']
    if graph['unsupported']:
        bad=(i for i in instructions if i['op']=='UNSUPPORTED')
        examples=', '.join(f'{i["pc"]:#x}:{i["word"]:#010x}' for i in islice(bad,8))
        require(False,f'unsupported reachable instructions ({graph["unsupported"]}); first at most 8: '+examples)
    for e in graph['unresolved']:
        require(e['target'] is None or e['kind'] in ('call','branch'),f'fallthrough outside executable range at {e["pc"]:#x}')
    code=['/* Generated deterministically. Do not edit. */','#include "aot_context.h"',
          '#if defined(_WIN32)','#define API __declspec(dllexport)','#else','#define API __attribute__((visibility("default")))','#endif',
          'static uint64_t load_bias;',
          'static uint32_t guard_generation=UINT32_MAX;',
          'static unsigned guard_enabled, guard_host_v2;',
          f'static uint32_t guard_seen[{max(1,len(graph["instructions"]))}];']
    ops={ins['op'] for ins in instructions}
    has_system=bool(ops&HOSTED_SYSTEM_OPS.keys())
    has_events=production_candidate and (has_system or 'HOSTED_UNDEFINED' in ops or
        (candidate_system_events and any(i['op'] in ('LDXR','LDAXR','STXR','STLXR','LDAR','STLR','LDXP','LDAXP','STXP','STLXP') and i['operands']['bytes']>1 for i in instructions)))
    if has_events:code.append('static AotSystemEventCallback candidate_event_host;')
    elif has_system:code.append('static AotSystemCallback system_host;')
    has_lse=bool(ops&{'LSE_RMW','LSE_CAS'})
    require(not (production_candidate and has_lse),'LSE requires experimental atomic extension; no production ABI contract')
    if has_lse:code.append('static AotLseCallback lse_host;')
    has_cntpct='MRS_CNTPCT' in ops
    has_ctr=guest_cpu is not None and 'MRS_CTR_EL0' in ops
    if production_candidate and has_ctr:code.append('static unsigned candidate_ctr;')
    if has_cntpct:
        code.append('static unsigned candidate_cntpct;' if production_candidate
                    else 'static AotCntpctCallback cntpct_host;')
    has_pair=bool(ops&{'LDXP','LDAXP','STXP','STLXP'})
    if has_pair:
        code.append('static unsigned pair_host_ready='+str(int(production_candidate))+';')
    if production_candidate:
        code.append('static unsigned candidate_gg, candidate_fm, candidate_base;')
    profile_gates=('!candidate_cntpct||' if has_cntpct else '')+('!candidate_ctr||' if has_ctr else '')
    if has_events:profile_gates+='!candidate_event_host||'
    body_guard='    { if(c->chain_budget<=0||c->halted||c->pending_svc!=UINT64_MAX)return;'
    candidate_gate='if('+profile_gates+'!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2){c->halted=2;return;}'
    # ABI negotiation and rebasing are quiescent host operations. Check the
    # capability gate once on every native entry, not on each internal label.
    # GG1 generation and the architectural PC/word are still checked for
    # every instruction, including intra-region backward edges.
    if production_candidate and not candidate_entry_gate:
        body_guard='    { '+candidate_gate+' '+body_guard.removeprefix('    { ')
    guard_prefix='if(!aot_guard_word' if production_candidate and candidate_entry_gate else 'if(guard_enabled&&!aot_guard_word'
    guard_version='1' if production_candidate and candidate_entry_gate else 'guard_host_v2'
    if source_stream is None:
        body=code
        body_line=body.append
    else:
        source_stream.write('\n'.join(code)+'\n')
        code.clear()
        body=[]
        def flush_body():
            if body:
                source_stream.write('\n'.join(body)+'\n')
                body.clear()
        def body_line(line):
            body.append(line)
            if len(body)>=256:flush_body()
    # Emit a compiled native function per basic block. An entry selector
    # admits every discovered PC without duplicating suffixes or decoding guest
    # instructions at runtime. The direct labels are ordinary native branches.
    guard_index=_guard_index(instructions)
    def instruction_at(pc):return instructions[guard_index(pc)]
    for region in native_regions(graph['blocks'],instruction_at,local_chains):
        pcs=[pc for block in region for pc in block['pcs']]
        starts={block['start'] for block in region}
        name=f'body_{region[0]["start"]:016x}'
        body_line(f'static void {name}(GuestContext*c,unsigned entry) {{')
        if production_candidate and candidate_entry_gate:body_line('    '+candidate_gate)
        if len(pcs)>1:
            body_line('    switch(entry){')
            for j,pc in enumerate(pcs):body_line(f'    case {j}:goto L_{pc:x};')
            body_line('    default:abort();}')
        else:body_line('    (void)entry;')
        for block in region:
            for pc in block['pcs']:
                if len(pcs)>1:body_line(f'L_{pc:x}:')
                body_line(body_guard)
                index=guard_index(pc)
                ins=instructions[index]
                body_line(f'      {guard_prefix}(c,load_bias,{u(pc)},UINT32_C({ins["word"]}),&guard_generation,&guard_seen[{index}],{guard_version}))return;')
                body_line('      --c->chain_budget;')
                body_line('      '+lower(ins,production_candidate,guest_cpu=guest_cpu,candidate_system_events=candidate_system_events)+' }')
            if local_chains and len(pcs)>1:
                ins=instruction_at(block['pcs'][-1])
                if ins['flow'] in ('branch','conditional','next'):
                    targets=sorted({ed['target'] for ed in block['successors']
                                    if ed['kind'] in ('branch','fallthrough') and ed['target'] in starts})
                    if targets:
                        # Candidate lookup and every entry label require a
                        # page-aligned base and a complete image below 2^39.
                        # Base changes are quiescent. For an exact static edge
                        # lower() has already committed the architectural PC;
                        # the destination still checks budget, PC and its
                        # original word; readiness is checked on native entry. Never infer an indirect edge.
                        if production_candidate:
                            flow=ins['flow']
                            direct=ins['target'] if flow=='branch' else ins['pc']+4
                            if flow in ('branch','next') and targets==[direct]:
                                body_line(f'    goto L_{direct:x};')
                                continue
                            if flow=='conditional':
                                taken,fall=ins['target'],ins['pc']+4
                                if set(targets)=={taken,fall}:
                                    if taken!=fall:
                                        body_line(f'    if(c->pc=={pc_expr(taken)})goto L_{taken:x};')
                                    body_line(f'    goto L_{fall:x};')
                                    continue
                        # A retained entry can be called after an experimental
                        # rebase. Enforce the same alignment/range as lookup.
                        body_line('    if(c->pc>=load_bias&&!(c->pc&3)){')
                        for target in targets:
                            body_line(f'      if(c->pc=={pc_expr(target)})goto L_{target:x};')
                        body_line('    }')
            if len(region)>1:body_line('    return;')
        body_line('}')
        for j,pc in enumerate(pcs):
            body_line(f'static void {function(pc)}(void* raw){{{name}((GuestContext*)raw,{j});}}')
    del guard_index
    # Only the dispatch/ABI footer is rewritten. Body guards were emitted
    # with their final gates before any source left the process.
    code=['API unsigned kart_aot_experimental_abi(void){return 6;}',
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
    if has_events:
        code.append('API unsigned recomp_image_system_events_v1(unsigned version,AotSystemEventCallback callback){candidate_event_host=version==1?callback:NULL;return candidate_event_host!=NULL;}')
    elif has_system:
        code.append('API unsigned kart_aot_experimental_system_v1(unsigned version,AotSystemCallback callback){system_host=version==1?callback:NULL;return system_host!=NULL;}')
    if has_lse:
        code.append('API unsigned kart_aot_experimental_lse_v1(unsigned version,AotLseCallback callback){lse_host=version==1?callback:NULL;return lse_host!=NULL;}')
    if has_cntpct:
        # Like base/guard configuration, bind only while execution is quiescent.
        if production_candidate:
            code.append('API unsigned recomp_image_cntpct_v1(uint32_t version,uint32_t offset,uint32_t bytes){candidate_cntpct=aot_cntpct_layout(version,offset,bytes);return candidate_cntpct;}')
        else:
            code.append('API unsigned kart_aot_experimental_cntpct_v1(unsigned version,AotCntpctCallback read){cntpct_host=version==1?read:NULL;return cntpct_host!=NULL;}')
    if has_pair:
        code.append('API unsigned kart_aot_experimental_pair_v1(uint32_t load,uint32_t store,uint32_t bytes){pair_host_ready=aot_pair_layout(load,store,bytes);return pair_host_ready;}')
    if production_candidate:
        # No claim of complete FPX1/DM1 or GW1 no-per-block-check mode.
        # Candidate modules keep GG1 checks active, even with whole-image verification.
        required=CANDIDATE_BASE_FEATURES
        if has_events:required|=CANDIDATE_SYSTEM_EVENTS1
        if has_cntpct:required|=CANDIDATE_COUNTER1
        if has_ctr:
            required|=CANDIDATE_CACHE_GEOMETRY1
            code.append('API unsigned recomp_image_guest_ctr_v1(uint32_t version,uint64_t ctr){'
                        f'candidate_ctr=version==1&&ctr=={u(GUEST_CTR_EL0[guest_cpu])};return candidate_ctr;}}')
        graph['candidate_required_features']=required
        code.extend(('API unsigned recomp_image_abi(void){return 6;}',
                     f'API unsigned recomp_image_features(void){{return {required}u;}}'))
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
        # Prevent ELF symbol interposition when several candidates are linked
        # into the same process. The internal dispatcher never calls a public
        # name that could be resolved to another module.
        code=[line.replace('API Block recomp_image_lookup(uint64_t pc){','static Block candidate_lookup(uint64_t pc){')
              .replace('Block b=recomp_image_lookup(c->pc);','Block b=candidate_lookup(c->pc);') for line in code]
        if profile_gates:
            # Gate lookup, slice and all entry labels, including pointers
            # retained by the host before quiescent revocation.
            ready='!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2'
            code=[line.replace(ready,profile_gates+ready) for line in code]
        code.append('API Block recomp_image_lookup(uint64_t pc){return candidate_lookup(pc);}')
    # Internal dispatch must not be ELF-interposed by another module.
    if not production_candidate:
        code=[line.replace('API Block recomp_image_lookup(uint64_t pc){','static Block image_lookup(uint64_t pc){')
              .replace('Block b=recomp_image_lookup(c->pc);','Block b=image_lookup(c->pc);') for line in code]
        code.append('API Block recomp_image_lookup(uint64_t pc){return image_lookup(pc);}')
    tables,code=dispatch_tables(code,instructions,compact_dispatch)
    if source_stream is None:
        body.extend(tables)
        body.extend(code)
        return '\n'.join(body)+'\n',graph
    for line in chain(tables,code):body_line(line)
    flush_body()
    return None,graph

def emit_directory(image_path,output,roots=(),*,max_instructions=DEFAULT_MAX_INSTRUCTIONS,guest_cpu=None):
    """Stream standalone C without retaining a second copy of the output."""
    require(image_path.stat().st_size<=LIMIT,'input too large')
    with image_path.open('rb') as stream:raw=stream.read(LIMIT+1)
    require(len(raw)<=LIMIT,'input too large')
    input_hash=hashlib.sha256(raw).hexdigest()
    image=parse(raw)
    del raw
    require(not output.exists() and not output.is_symlink(),'output already exists; choose new directory')
    output.mkdir(parents=True)
    try:
        source_hash=hashlib.sha256()
        with (output/'image.c').open('xb') as stream:
            class Source:
                def write(self,line):
                    data=line.encode('utf-8')
                    stream.write(data)
                    source_hash.update(data)
            _,graph=generate(image,roots,max_instructions=max_instructions,guest_cpu=guest_cpu,
                             compact_graph=True,source_stream=Source())
        shutil.copyfile(Path(__file__).with_name('aot_context.h'),output/'aot_context.h')
        metadata=dict(input_sha256=input_hash,source_sha256=source_hash.hexdigest(),
                      translated=len(graph['instructions']),unresolved=graph['unresolved'],
                      complete=False,engine_compatible=False)
        if guest_cpu is not None:metadata['guest_cpu']=guest_cpu
        del image,graph
        (output/'translation.json').write_text(json.dumps(metadata,sort_keys=True,indent=2)+'\n',
                                              encoding='utf-8')
    except BaseException:
        # Clean our outputs without recursively removing unrelated entries.
        for name in ('image.c','aot_context.h','translation.json'):
            with suppress(OSError):(output/name).unlink()
        with suppress(OSError):output.rmdir()
        raise


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('image',type=Path);p.add_argument('--out',required=True,type=Path);p.add_argument('--root',type=lambda s:int(s,0),action='append',default=[])
    p.add_argument('--max-instructions',type=int,default=DEFAULT_MAX_INSTRUCTIONS,
                   help='fail if the reachable instruction budget is exceeded')
    p.add_argument('--guest-cpu',choices=GUEST_CTR_EL0,help='explicit guest cache type')
    a=p.parse_args()
    try:
        emit_directory(a.image,a.out,a.root,max_instructions=a.max_instructions,guest_cpu=a.guest_cpu)
    except (OSError,ImageError) as exc:p.exit(2,f'emit: {exc}\n')

if __name__=='__main__':main()
