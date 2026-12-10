#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte/lane oracle against actual compiled private modules."""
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

LOGIC={0x0e201c00:'AND',0x0ea01c00:'ORR',0x2e201c00:'EOR',0x0e601c00:'BIC',0x2e601c00:'BSL',0x2ea01c00:'BIT',0x2ee01c00:'BIF'}
PERM={0x0e003800:'ZIP1',0x0e007800:'ZIP2',0x0e001800:'UZP1',0x0e005800:'UZP2',0x0e002800:'TRN1',0x0e006800:'TRN2'}
INTEGER={0x0e208400:'ADD',0x2e208400:'SUB',0x0e209c00:'MUL'}
REV={0x0e201800:2,0x2e200800:4,0x0e200800:8}
UNARY={0x0e20b800:'ABS',0x2e20b800:'NEG',0x0e205800:'CNT',0x2e205800:'NOT',0x2e204800:'CLZ',0x0e204800:'CLS'}

def form(w):
    q=(w>>30)&1;n=8<<q;s=1<<((w>>22)&3)
    k=w&0xbfe0fc00
    if k in LOGIC:return 'logic',LOGIC[k],n,1,0
    k=w&0xbf20fc00
    if k in PERM and n>s:return 'perm',PERM[k],n,s,0
    if k in INTEGER and not (s==8 and (n==8 or INTEGER[k]=='MUL')):return 'integer',INTEGER[k],n,s,0
    k=w&0xbf3ffc00
    if k in REV and s<REV[k]:return 'reverse','REV',n,s,REV[k]
    if k in UNARY:
        op=UNARY[k]
        if ((op in ('ABS','NEG') and (s<8 or q)) or (op in ('CNT','NOT') and s==1) or (op in ('CLZ','CLS') and s<=4)):
            return 'unary',op,n,s,0
    if w&0xbfe08c00==0x0e000000:return 'table','TBX' if w&(1<<12) else 'TBL',n,1,1+((w>>13)&3)
    if w&0xbfe08400==0x2e000000 and ((w>>11)&15)<n:return 'extract','EXT',n,1,(w>>11)&15
    return None

def reference(f,regs,rd,rn,rm):
    family,op,n,s,extra=f;a,b,d=regs[rn],regs[rm],regs[rd]
    if family=='logic':
        result=bytes({'AND':x&y,'ORR':x|y,'EOR':x^y,'BIC':x&~y,'BSL':(x&z)|(y&~z),'BIT':(x&y)|(z&~y),'BIF':(x&~y)|(z&y)}[op] for x,y,z in zip(a[:n],b[:n],d[:n]))
    elif family=='table':
        table=b''.join(regs[(rn+j)%32] for j in range(extra))
        result=bytes(table[x] if x<len(table) else d[i] if op=='TBX' else 0 for i,x in enumerate(b[:n]))
    elif family=='extract':result=(a[:n]+b[:n])[extra:extra+n]
    else:
        aa=[a[i:i+s] for i in range(0,n,s)];bb=[b[i:i+s] for i in range(0,n,s)]
        if family=='perm':
            half=len(aa)//2;parity=int(op.endswith('2'))
            if op.startswith('ZIP'):result=b''.join(x+y for x,y in zip(aa[parity*half:(parity+1)*half],bb[parity*half:(parity+1)*half]))
            elif op.startswith('UZP'):result=b''.join(aa[parity::2]+bb[parity::2])
            else:result=b''.join(x+y for x,y in zip(aa[parity::2],bb[parity::2]))
        elif family=='reverse':
            step=extra//s;result=b''.join(b''.join(aa[i:i+step][::-1]) for i in range(0,len(aa),step))
        else:
            bits=s*8;mod=1<<bits;sign=mod//2;values=[]
            for xraw,yraw in zip(aa,bb):
                x=int.from_bytes(xraw,'little');y=int.from_bytes(yraw,'little');sx=x-mod if x>=sign else x
                v={'ADD':x+y,'SUB':x-y,'MUL':x*y,'ABS':abs(sx),'NEG':-sx,'CNT':x.bit_count(),'NOT':~x,'CLZ':bits-x.bit_length(),'CLS':bits-1-(x if sx>=0 else mod-1-x).bit_length()}[op]
                values.append((v%mod).to_bytes(s,'little'))
            result=b''.join(values)
    return result.ljust(16,b'\0')

def verify(session,mappings):
    counts=Counter();forms=set();cases=0;rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(word,) in enumerate(struct.iter_unpack('<I',seg.data)):
            f=form(word)
            if not f:continue
            counts[f[0]]+=1;forms.add(word)
            pc=m.bias+seg.va+4*i;rd,rn,rm=word&31,(word>>5)&31,(word>>16)&31
            for k in range(8):
                regs=[rng.randbytes(16) for _ in range(32)]
                if k==0:regs[rm]=bytes((0,15,16,31,32,47,48,63,64,127,128,255,1,17,33,49))
                if k==1:regs[rn]=b'\xff'*16
                if k==2:regs[rn]=b'\x80'*16
                c=state(pc);c.fpcr=0x400000;c.fpsr=0x8000010
                for r,raw in enumerate(regs):c.vreg[r][:]=struct.unpack('<QQ',raw)
                want=Context.from_buffer_copy(c);want.pc+=4;want.chain_budget=0
                want.vreg[rd][:]=struct.unpack('<QQ',reference(f,regs,rd,rn,rm))
                status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'native NEON '+f[0]+' '+f[1]+' mismatch')
                cases+=1
    return dict(occurrences=dict(counts),unique_forms=len(forms),cases=cases,production_ready=False,scope='actual compiled title NEON byte/lane data operations; not complete SIMD or device certification')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
