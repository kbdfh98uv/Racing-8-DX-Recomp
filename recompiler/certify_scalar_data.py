#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent scalar arithmetic/bitfield oracle on actual linked title code."""
import argparse
from collections import Counter
import json
from pathlib import Path
import random
import struct
import subprocess
import tempfile
from certify_candidate import NativeSession,open_candidate,state,Context
from certify_conditional import condition,signed
from inspect_image import U64,require


def logical_mask(w,width):
    n=(w>>22)&1;r=(w>>16)&63;s=(w>>10)&63
    if n and width==32:return None
    # N=1 selects 64 bits. Otherwise the first zero in imms, scanned
    # from its top, encodes the element width. Fill the rotated run of ones.
    length=6 if n else next((i for i in range(5,-1,-1) if not s&(1<<i)),-1)
    if length<1 or 1<<length>width:return None
    size=1<<length;ones=(s%size)+1
    if ones==size:return None
    elem=sum(1<<((i-r)%size) for i in range(ones))
    return sum(elem<<i for i in range(0,width,size))


def form(w):
    width=64 if w>>31 else 32;amount=(w>>10)&63;opc=(w>>29)&3
    if w&0x1f800000==0x11000000:return 'add_imm',((w>>10)&4095)<<(12 if w&(1<<22) else 0)
    if w&0x1f200000==0x0b000000 and (w>>22)&3!=3 and amount<width:return 'add_shift',amount
    if w&0x1fa00000==0x0b200000 and ((w>>10)&7)<=4:return 'add_extend',(w>>10)&7
    if w&0x1f000000==0x0a000000 and amount<width:return 'logic_reg',amount
    if w&0x1f800000==0x12000000:
        mask=logical_mask(w,width)
        if mask is not None:return 'logic_imm',mask
    if w&0x1f800000==0x13000000 and (w>>22)&1==w>>31 and ((w>>16)&63)<width and amount<width and opc!=3:return 'bitfield',amount
    if w&0x1f800000==0x12800000 and opc!=1 and 16*((w>>21)&3)<width:return 'move',16*((w>>21)&3)
    if w&0x7fe00000==0x1b000000:return 'multiply',0
    if w&0xffe00000 in (0x9b200000,0x9ba00000):return 'multiply_long',0
    if w&0xffe0fc00 in (0x9b407c00,0x9bc07c00):return 'multiply_high',0
    if w&0x3fe00410==0x3a400000:return 'compare',0
    if w&0x1fe0fc00==0x1a000000:return 'carry',0
    if w&0x1f000000==0x10000000:return 'address',signed((((w>>5)&0x7ffff)<<2)|((w>>29)&3),21)
    return None


def shifted(x,width,kind,n):
    if kind==0:return (x<<n)&((1<<width)-1)
    if kind==1:return x>>n
    if kind==2:return (signed(x,width)>>n)&((1<<width)-1)
    return ((x|(x<<width))>>n)&((1<<width)-1)


def reference(w,f,c):
    family,arg=f;rd,rn,rm,ra=w&31,(w>>5)&31,(w>>16)&31,(w>>10)&31
    width=64 if w>>31 else 32;mod=1<<width;mask=mod-1;opc=(w>>29)&3
    def reg(r,bits=width,sp=False):return (c.x[r] if r!=31 or sp else 0)&((1<<bits)-1)
    def put(result,sp=False):
        if rd!=31 or sp:c.x[rd]=result&mask
    def arithmetic(a,b,sub,flags,carry=None):
        a&=mask;b&=mask
        extra=(carry-1 if sub else carry) if carry is not None else 0
        raw=a-b+extra if sub else a+b+extra
        ss=signed(a,width)-signed(b,width)+extra if sub else signed(a,width)+signed(b,width)+extra
        result=raw&mask
        if flags:
            c.n=int(bool(result&(mod//2)));c.z=int(result==0);c.c=int(raw>=0 if sub else raw>=mod)
            c.v=int(not -mod//2<=ss<mod//2)
        return result
    if family in ('add_imm','add_shift','add_extend','carry'):
        sub=bool(w&(1<<30));flags=bool(w&(1<<29));sp=family in ('add_imm','add_extend')
        a=reg(rn,sp=sp)
        if family=='add_imm':b=arg
        elif family=='add_shift':b=shifted(reg(rm),width,(w>>22)&3,arg)
        elif family=='add_extend':
            option=(w>>13)&7;bits=8<<(option&3);b=reg(rm,bits)
            if option&4:b=signed(b,bits)
            b<<=arg
        else:b=reg(rm)
        put(arithmetic(a,b,sub,flags,c.c if family=='carry' else None),sp and not flags)
    elif family in ('logic_reg','logic_imm'):
        a=reg(rn);b=arg if family=='logic_imm' else shifted(reg(rm),width,(w>>22)&3,arg)
        if family=='logic_reg' and w&(1<<21):b=~b
        result=(a&b,a|b,a^b,a&b)[opc]&mask
        if opc==3:c.n=int(bool(result&(mod//2)));c.z=int(result==0);c.c=c.v=0
        put(result,family=='logic_imm' and opc!=3)
    elif family=='bitfield':
        r=(w>>16)&63;s=arg;a=reg(rn);d=reg(rd)
        if r<=s:lsb=0;length=s-r+1;value=(a>>r)&((1<<length)-1)
        else:lsb=width-r;length=s+1;value=a&((1<<length)-1)
        field=((1<<length)-1)<<lsb;result=value<<lsb
        if opc==0 and value&(1<<(length-1)):result|=mask^((1<<(lsb+length))-1)
        if opc==1:result|=d&~field
        put(result)
    elif family=='move':
        value=((w>>5)&65535)<<arg
        if opc==0:value=~value
        elif opc==3:value|=reg(rd)&~(65535<<arg)
        put(value)
    elif family in ('multiply','multiply_long','multiply_high'):
        if family=='multiply':a,b=reg(rn),reg(rm)
        elif family=='multiply_long':
            a,b=reg(rn,32),reg(rm,32)
            if not w&(1<<23):a,b=signed(a,32),signed(b,32)
        else:
            a,b=reg(rn,64),reg(rm,64)
            if not w&(1<<23):a,b=signed(a,64),signed(b,64)
        result=(a*b)>>64 if family=='multiply_high' else reg(ra)+(-a*b if w&(1<<15) else a*b)
        put(result)
    elif family=='compare':
        if condition((w>>12)&15,(c.n,c.z,c.c,c.v)):
            arithmetic(reg(rn),rm if w&(1<<11) else reg(rm),bool(w&(1<<30)),True)
        else:c.n,c.z,c.c,c.v=(w>>3)&1,(w>>2)&1,(w>>1)&1,w&1
    elif family=='address':
        # ADRP's sf bit is the page selector, not the destination width.
        if rd!=31:c.x[rd]=((c.pc&~4095)+(arg<<12) if w>>31 else c.pc+arg)&U64
    c.pc+=4;c.chain_budget=0


def verify(session,mappings):
    sites=Counter();forms=Counter();cases=Counter();seen=set();rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            f=form(w)
            if not f:continue
            family=f[0];sites[family]+=1
            if w in seen:continue
            seen.add(w);forms[family]+=1;pc=m.bias+seg.va+4*i
            width=64 if w>>31 else 32;sign=1<<(width-1);mask=(1<<width)-1
            regs=tuple(dict.fromkeys((w&31,(w>>5)&31,(w>>16)&31,(w>>10)&31)))
            edge=(0,1,mask,sign,sign-1,sign+1)
            for k in range(8):
                c=state(pc);c.n,c.z,c.c,c.v=(k>>2)&1,(k>>1)&1,k&1,(k>>1)&1
                for j,r in enumerate(regs):c.x[r]=edge[(k+j*2)%len(edge)] if k<6 else rng.getrandbits(64)
                want=Context.from_buffer_copy(c);reference(w,f,want)
                status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'scalar '+family+' mismatch')
                cases[family]+=1
    return dict(sites=dict(sites),forms=dict(forms),cases=dict(cases),total_cases=sum(cases.values()),production_ready=False,scope='independent scalar data operations on linked private modules; not every dynamic state or game boot')


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
