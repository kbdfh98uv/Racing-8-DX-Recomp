#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Rational FP oracle on linked title code; raw masks select tested instructions."""
import argparse
from collections import Counter
import json
from pathlib import Path
import random
import struct
import subprocess
import tempfile
from certify_candidate import NativeSession, open_candidate, state, Context
from inspect_image import require
from test_fp_arith_modes import layout, reference
from test_fp_fma_portable import fused_reference
from certify_conditional import condition

SCALAR={0x1e202800:0,0x1e203800:1,0x1e200800:2,0x1e201800:3,0x1e208800:5}
VECTOR={0x0e20d400:0,0x0ea0d400:1,0x2e20dc00:2,0x2e20fc00:3}

def form(w):
    width=64 if w&(1<<22) else 32;size=width//8;n=16 if w&(1<<30) else 8
    k=w&0xffa0fc00
    if k in SCALAR:return 'scalar',width,size,SCALAR[k],-1
    if k in (0x1e204800,0x1e205800,0x1e206800,0x1e207800):return 'minmax',width,size,(w>>12)&3,-1
    k=w&0xffbffc00
    if k==0x1e21c000:return 'scalar',width,size,4,-1
    if k in (0x1e20c000,0x1e214000):return 'sign',width,size,int(k==0x1e214000),-1
    if w&0xff800000==0x1f000000:return 'fused',width,size,((w>>20)&2)|((w>>15)&1),-1
    if w&0xffa0fc07==0x1e202000 and (not w&8 or (w>>16)&31==0):return 'compare',width,size,int(bool(w&16)),int(bool(w&8))
    if w&0xffa00c00==0x1e200400:return 'ccmp',width,size,int(bool(w&16)),(w>>12)&15
    if w&0xffa00c00==0x1e200c00:return 'select',width,size,0,(w>>12)&15
    k=w&0xbfa0fc00
    if width==32 or n==16:
        if k in VECTOR:return 'vector',width,n,VECTOR[k],-1
        if w&0xbfbffc00==0x2ea1f800:return 'vector',width,n,4,-1
        if k in (0x0e20cc00,0x0ea0cc00):return 'vfused',width,n,int(bool(w&(1<<23))),-1
        if w&0xbfbffc00 in (0x0ea0f800,0x2ea0f800):return 'sign',width,n,int(bool(w&(1<<29))),-1
    k=w&0xbf80f400;sk=w&0xff80f400;scalar=bool(w&(1<<28));total=size if scalar else n
    if (width==32 or total==16 or scalar) and (width==32 or not w&(1<<21)):
        idx=((w>>11)&1)*(2 if width==32 else 1)+((w>>21)&1)
        if k==0x0f809000 or sk==0x5f809000:return 'element',width,total,2,idx
        if k in (0x0f801000,0x0f805000) or sk in (0x5f801000,0x5f805000):return 'vfused',width,total,int(bool(w&(1<<14))),idx
    if w&0xbfa0fc00==0x2e20d400 and (width==32 or n==16):return 'pair',width,n,0,-1
    if w&0xffbffc00==0x7e30d800:return 'pair',width,size,0,-1
    return None

def flush(a,b,width,fpcr):
    frac,_,sign,_=layout(width);flags=0;out=[]
    for x in (a,b):
        if fpcr&(1<<24) and 0<(x&~sign)<1<<frac:x&=sign;flags|=128
        out.append(x)
    return *out,flags

def relation(a,b,width,fpcr,signal):
    frac,_,sign,inf=layout(width);quiet=1<<(frac-1)
    a,b,flags=flush(a,b,width,fpcr);an,bn=(a&~sign)>inf,(b&~sign)>inf
    if an or bn:return (0,0,1,1),flags|int(signal or an and not a&quiet or bn and not b&quiet)
    x=-(a&~sign) if a&sign else a;y=-(b&~sign) if b&sign else b
    return (int(x<y),int(x==y),int(x>=y),0),flags

def minmax(a,b,width,fpcr,op):
    frac,_,sign,inf=layout(width);quiet=1<<(frac-1);a,b,flags=flush(a,b,width,fpcr)
    an,bn=(a&~sign)>inf,(b&~sign)>inf;minimum=bool(op&1);number=bool(op&2)
    if an and not a&quiet:result=a|quiet;flags|=1
    elif bn and not b&quiet:result=b|quiet;flags|=1
    elif number and an!=bn:result=b if an else a
    elif an or bn:result=a if an else b
    elif not (a&~sign or b&~sign):result=a|b if minimum else a&b
    else:
        n,z,c,v=relation(a,b,width,0,False)[0];result=a if (n if minimum else c) else b
    if fpcr&(1<<25) and (result&~sign)>inf:result=inf|quiet
    return result,flags

def expected(w,f,c):
    family,width,n,op,idx=f;rd,rn,rm,ra=w&31,(w>>5)&31,(w>>16)&31,(w>>10)&31
    size=width//8;sign=1<<(width-1)
    def lanes(r):
        raw=struct.pack('<QQ',*c.vreg[r]);return [int.from_bytes(raw[i:i+size],'little') for i in range(0,16,size)]
    a,b,z=lanes(rn),lanes(rm),lanes(ra if family=='fused' else rd)
    vals=[];flags=0
    if family in ('compare','ccmp'):
        if family=='ccmp' and not condition(idx,(c.n,c.z,c.c,c.v)):
            c.n,c.z,c.c,c.v=((w>>3)&1,(w>>2)&1,(w>>1)&1,w&1)
        else:
            (c.n,c.z,c.c,c.v),flags=relation(a[0],0 if family=='compare' and idx else b[0],width,c.fpcr,bool(op))
    else:
        for i in range(n//size):
            x,y=a[i],b[idx if family in ('element','vfused') and idx>=0 else i]
            if family=='sign':r=x^sign if op else x&~sign;extra=0
            elif family=='select':r=a[0] if condition(idx,(c.n,c.z,c.c,c.v)) else b[0];extra=0
            elif family=='minmax':r,extra=minmax(x,y,width,c.fpcr,op)
            elif family=='fused':r,extra=fused_reference(x^sign if bool(op&1)!=bool(op&2) else x,y,z[i]^sign if op&2 else z[i],width,c.fpcr)
            elif family=='vfused':r,extra=fused_reference(x^sign if op else x,y,z[i],width,c.fpcr)
            elif family=='pair':
                pair=a[:n//size]+b[:n//size] if n>size else a;r,extra=reference(pair[2*i],pair[2*i+1],width,0,c.fpcr)
            else:
                r,extra=reference(x,y,width,2 if op==5 else op,c.fpcr)
                if op==5:r^=sign
            vals.append(r);flags|=extra
        c.vreg[rd][:]=struct.unpack('<QQ',b''.join(v.to_bytes(size,'little') for v in vals).ljust(16,b'\0'))
    c.fpsr|=flags;c.pc+=4;c.chain_budget=0

def verify(session,mappings):
    sites=Counter();forms=Counter();cases=Counter();seen=set();rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            f=form(w)
            if not f:continue
            family,width,n,op,idx=f;sites[family]+=1
            if w in seen:continue
            seen.add(w);forms[family]+=1;pc=m.bias+seg.va+4*i
            frac,bias,sign,inf=layout(width);one=bias<<frac;normal=1<<frac
            edges=(0,sign,1,sign|1,normal-1,normal,one-1,one,one+1,one|sign,inf-1,inf,inf|sign,inf|3,inf|(1<<(frac-1))|7,one+(1<<frac))
            regs=tuple(dict.fromkeys((w&31,(w>>5)&31,(w>>16)&31,(w>>10)&31)))
            for k in range(16):
                c=state(pc);c.fpcr=k<<22;c.fpsr=0x08000002;c.n,c.z,c.c,c.v=((k>>3)&1,(k>>2)&1,(k>>1)&1,k&1)
                for j,r in enumerate(regs):
                    raw=b''.join((edges[(k+3*j+5*l)%len(edges)] if k<14 else rng.getrandbits(width)).to_bytes(width//8,'little') for l in range(128//width))
                    c.vreg[r][:]=struct.unpack('<QQ',raw)
                want=Context.from_buffer_copy(c);expected(w,f,want);status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'native FP '+family+' mismatch')
                cases[family]+=1
    return dict(sites=dict(sites),forms=dict(forms),cases=dict(cases),total_cases=sum(cases.values()),production_ready=False,scope='actual linked FP arithmetic, fused, compare and sign data; not complete dynamic FP states')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
