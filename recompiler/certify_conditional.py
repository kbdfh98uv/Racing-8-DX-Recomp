#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent taken/not-taken check of conditional sites in linked private NSOs."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import subprocess
import tempfile
from certify_candidate import NativeSession, open_candidate, state, Context
from inspect_image import U64, require

def signed(v,bits):
    return v-(1<<bits) if v&(1<<(bits-1)) else v

def condition(cond,flags):
    n,z,c,v=flags
    return (z,not z,c,not c,n,not n,v,not v,c and not z,not c or z,
            n==v,n!=v,not z and n==v,z or n!=v,True,True)[cond]

def form(w):
    if w&0xff000010==0x54000000:return 'B.cond',signed((w>>5)&0x7ffff,19)*4,w&15,0
    if w&0x7e000000==0x34000000:return ('CBNZ' if w&(1<<24) else 'CBZ'),signed((w>>5)&0x7ffff,19)*4,w&31,64 if w>>31 else 32
    if w&0x7e000000==0x36000000:return ('TBNZ' if w&(1<<24) else 'TBZ'),signed((w>>5)&0x3fff,14)*4,w&31,((w>>31)<<5)|((w>>19)&31)
    return None

def verify(session,mappings):
    flags=tuple(((k>>3)&1,(k>>2)&1,(k>>1)&1,k&1) for k in range(16))
    choices={i:tuple(next((f for f in flags if condition(i,f)==b),None) for b in (False,True)) for i in range(16)}
    seen=set();sites=Counter();cases=Counter()
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            f=form(w)
            if not f:continue
            op,off,r,arg=f;pc=m.bias+seg.va+4*i;sites[op]+=1
            if op=='B.cond':
                # Exhaust all flag combinations for the first site of each
                # condition, then cover both outcomes at every other site.
                scenarios=[(v,0,condition(r,v)) for v in (flags if r not in seen else choices[r]) if v is not None]
                seen.add(r)
            else:
                if op.startswith('CB'):
                    values=(0,1,1<<31,1<<32,1<<63,U64)
                    pred=lambda x:bool(x&((1<<arg)-1))
                else:
                    values=(0,1<<arg,U64,U64^(1<<arg))
                    pred=lambda x:bool(x&(1<<arg))
                scenarios=[(flags[j],v,pred(v if r!=31 else 0)==op.endswith('NZ')) for j,v in enumerate(values)]
            for nzcv,value,taken in scenarios:
                c=state(pc);c.n,c.z,c.c,c.v=nzcv
                if op!='B.cond' and r!=31:c.x[r]=value
                want=Context.from_buffer_copy(c);want.pc=(pc+(off if taken else 4))&U64;want.chain_budget=0
                status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'conditional '+op+' mismatch')
                cases[op]+=1
    return dict(sites=dict(sites),cases=dict(cases),total_cases=sum(cases.values()),conditions=len(seen),production_ready=False,scope='actual linked conditional control flow; no reachability or game boot claim')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
