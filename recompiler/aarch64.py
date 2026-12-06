# SPDX-License-Identifier: GPL-3.0-or-later
"""First-party AArch64 instruction decoder; never executes instructions."""
from dataclasses import dataclass, field

MASK=(1<<64)-1

def signed(n,bits):
    return (n ^ (1<<(bits-1))) - (1<<(bits-1))

@dataclass(frozen=True)
class Instruction:
    op: str
    operands: dict = field(default_factory=dict)
    flow: str = 'next'
    target: int | None = None

def decode(w, pc):
    if not 0<=w<=0xffffffff or pc%4 or not 0<=pc<=MASK:
        raise ValueError('invalid instruction address or word')
    rd=w&31; rn=(w>>5)&31; sf=(w>>31)&1; width=32<<sf
    def target(imm): return (pc+imm)&MASK
    if w&0x7c000000==0x14000000:
        link=bool(w>>31)
        return Instruction('BL' if link else 'B',{},'call' if link else 'branch',target(signed(w&0x3ffffff,26)*4))
    if w&0xff000010==0x54000000:
        return Instruction('B.cond',{'cond':w&15},'conditional',target(signed((w>>5)&0x7ffff,19)*4))
    if w&0x7e000000==0x34000000:
        return Instruction('CBNZ' if w&(1<<24) else 'CBZ',{'rt':rd,'width':width},'conditional',target(signed((w>>5)&0x7ffff,19)*4))
    if w&0x7e000000==0x36000000:
        bit=((w>>31)&1)*32+((w>>19)&31)
        return Instruction('TBNZ' if w&(1<<24) else 'TBZ',{'rt':rd,'bit':bit},'conditional',target(signed((w>>5)&0x3fff,14)*4))
    for enc,op,flow in ((0xd61f0000,'BR','indirect'),(0xd63f0000,'BLR','indirect_call'),(0xd65f0000,'RET','return')):
        if w&0xfffffc1f==enc:return Instruction(op,{'rn':rn},flow)
    if w&0x1f800000==0x12800000:
        opc=(w>>29)&3; shift=((w>>21)&3)*16
        if opc!=1 and shift<width:
            return Instruction({0:'MOVN',2:'MOVZ',3:'MOVK'}[opc],{'rd':rd,'imm':(w>>5)&0xffff,'shift':shift,'width':width})
    if w&0x1f800000==0x11000000:
        op='SUB' if w&(1<<30) else 'ADD'
        flags=bool(w&(1<<29))
        return Instruction(op+('S' if flags else ''),{'rd':rd,'rn':rn,'imm':((w>>10)&0xfff)<<(12 if w&(1<<22) else 0),'width':width,'set_flags':flags})
    # Add/subtract shifted register: no SP, R31 denotes ZR.
    if w&0x1f200000==0x0b000000:
        shift=(w>>22)&3; amount=(w>>10)&63
        if shift!=3 and amount<width:
            op='SUB' if w&(1<<30) else 'ADD'
            flags=bool(w&(1<<29))
            return Instruction(op+('S' if flags else '')+'_REG',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'shift':shift,'amount':amount,'width':width,'set_flags':flags})
    if w&0x1f000000==0x0a000000:
        opc=(w>>29)&3; amount=(w>>10)&63
        if amount<width:
            op=('AND','ORR','EOR','ANDS')[opc]
            return Instruction(op+'_REG',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'shift':(w>>22)&3,'amount':amount,'width':width,'invert':bool(w&(1<<21)),'set_flags':opc==3})
    # Multiply-add/subtract, including the MUL and MNEG aliases.
    if w&0x7fe00000==0x1b000000:
        return Instruction('MSUB' if w&(1<<15) else 'MADD',{'rd':rd,'rn':rn,'rm':(w>>16)&31,'ra':(w>>10)&31,'width':width})
    if w&0x1f000000==0x10000000:
        imm=signed(((w>>5)&0x7ffff)*4+((w>>29)&3),21)
        page=bool(w>>31)
        return Instruction('ADRP' if page else 'ADR',{'rd':rd,'address':(((pc&~4095)+(imm<<12)) if page else pc+imm)&MASK})
    if w&0x3f000000==0x39000000:
        opc=(w>>22)&3; size=1<<((w>>30)&3)
        if opc in (0,1):
            return Instruction('LDR' if opc else 'STR',{'rt':rd,'rn':rn,'bytes':size,'offset':((w>>10)&0xfff)*size})
    if w==0xd503201f:return Instruction('NOP')
    if w&0xffe0001f==0xd4000001:return Instruction('SVC',{'imm':(w>>5)&0xffff},'trap')
    return Instruction('UNSUPPORTED',{'word':w},'unsupported')
