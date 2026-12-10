#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent lane arithmetic on private linked code (decoder selects operands)."""
from collections import Counter
import argparse,json,random,struct,subprocess,tempfile
from pathlib import Path
from aarch64 import decode
from certify_candidate import NativeSession,open_candidate,state,Context
from inspect_image import require
from test_neon_integer_oracle import expected_lane
from certify_conditional import signed

OPS={'VDUP','VDUP_LANE','VDUP_SCALAR','VINS','VINS_LANE','VUMOV','VSMOV','VSAT','VSHIFT','VMINMAX','VCMP','VCMP_ZERO','VNARROW','VSHLL','VSHRN','VSQRSHRN','VWIDEN','VSHIFT_IMM','VMAC','VMUL_ELEMENT_S','VPAIR','VACROSS'}

def pack(v,n):return (v% (1<<(8*n))).to_bytes(n,'little')
def lanes(raw,n):return [int.from_bytes(raw[i:i+n],'little') for i in range(0,len(raw),n)]
def reduce(kind,values,n):
    if kind.startswith('S'):values=[signed(v,8*n) for v in values]
    if 'MAX' in kind:return max(values)
    if 'MIN' in kind:return min(values)
    return sum(values)

def expected(op,o,c):
    rd,rn,rm=o['rd'],o['rn'],o.get('rm',0);n=o.get('lane',4);bits=8*n;mask=(1<<bits)-1
    def raw(r):return struct.pack('<QQ',*c.vreg[r])
    a,b,d=raw(rn),raw(rm),raw(rd);kind=o.get('kind','');total=o.get('bytes',16);upper=int(o.get('upper',False));qc=False
    if op in ('VDUP','VDUP_LANE','VDUP_SCALAR','VINS','VINS_LANE','VUMOV','VSMOV'):
        idx=o.get('index',0);value=0 if rn==31 else c.x[rn]
        src=pack(value,n) if op in ('VDUP','VINS') else a[idx*n:(idx+1)*n]
        if op in ('VUMOV','VSMOV'):
            if rd!=31:c.x[rd]=int.from_bytes(src,'little',signed=op=='VSMOV')&((1<<o.get('width',64 if n==8 else 32))-1)
            out=None
        elif op in ('VINS','VINS_LANE'):
            if op=='VINS_LANE':j=o['source_index'];src=a[j*n:(j+1)*n]
            out=d[:idx*n]+src+d[(idx+1)*n:]
        else:out=src if op=='VDUP_SCALAR' else src*(total//n)
    elif op in ('VSAT','VSHIFT','VMINMAX','VCMP'):
        vals=[]
        for x,y in zip(lanes(a[:total],n),lanes(b[:total],n)):
            v,sat=expected_lane(kind,x,y,bits);vals.append(pack(v,n));qc|=sat
        out=b''.join(vals)
    elif op=='VCMP_ZERO':
        out=b''.join(pack(mask if {'CMEQ':x==0,'CMGT':x>0,'CMGE':x>=0,'CMLT':x<0,'CMLE':x<=0}[kind] else 0,n) for x in (signed(v,bits) for v in lanes(a[:total],n)))
    elif op in ('VNARROW','VSHRN','VSQRSHRN'):
        vals=[]
        for v in lanes(a,2*n):
            if op=='VSHRN':v>>=o['shift']
            elif op=='VSQRSHRN':v=(signed(v,2*bits)+(1<<(o['shift']-1)))>>o['shift']
            elif kind in ('SQXTN','SQXTUN'):v=signed(v,2*bits)
            if op=='VSQRSHRN' or kind in ('SQXTN','SQXTUN','UQXTN'):
                lo,hi=(-(1<<(bits-1)),(1<<(bits-1))-1) if op=='VSQRSHRN' or kind=='SQXTN' else (0,mask)
                qc|=not lo<=v<=hi;v=max(lo,min(hi,v))
            vals.append(pack(v,n))
        out=(d[:8] if upper else b'')+b''.join(vals)
    elif op in ('VSHLL','VWIDEN','VMAC'):
        wide=op!='VMAC' or kind not in ('MLA','MLS');dst=2*n if wide else n
        x=lanes(a[8*upper:8*upper+8] if wide else a[:8<<upper],n)
        y=lanes(b[8*upper:8*upper+8] if wide else b[:8<<upper],n)
        if kind.startswith('S') or o.get('signed',False):x,y=[signed(v,bits) for v in x],[signed(v,bits) for v in y]
        acc=lanes(d,dst)
        if op=='VSHLL':v=[u<<o['shift'] for u in x]
        elif op=='VMAC':v=[z+(-1 if kind in ('MLS','SMLSL','UMLSL') else 1)*u*t for z,u,t in zip(acc,x,y)]
        else:v=[u+t if 'ADD' in kind else u-t if 'SUB' in kind else u*t for u,t in zip(x,y)]
        out=b''.join(pack(vv,dst) for vv in v)
    elif op=='VMUL_ELEMENT_S':
        q=int(o['q']);y=lanes(b,4)[o['index']]
        if o['accumulate']:
            x=lanes(a[8*q:8*q+8],4);z=lanes(d,8)
            out=b''.join(pack(z[i]+signed(v,32)*signed(y,32),8) for i,v in enumerate(x))
        else:out=b''.join(pack(v*y,4) for v in lanes(a[:8<<q],4))
    elif op=='VPAIR':
        x=lanes(a[:total],n)+lanes(b[:total],n);out=b''.join(pack(reduce(kind,x[i:i+2],n),n) for i in range(0,len(x),2))
    elif op=='VACROSS':out=pack(reduce(kind,lanes(a[:total],n),n),2*n if kind.endswith('DLV') else n)
    elif op=='VSHIFT_IMM':
        shift=o['amount'];vals=[]
        for x,z in zip(lanes(a[:total],n),lanes(d[:total],n)):
            if kind=='SHL':v=x<<shift
            elif kind=='SLI':v=(x<<shift)|(z&((1<<shift)-1))
            elif kind=='SRI':v=(x>>shift)|(z&(mask^(mask>>shift)))
            else:
                if kind.startswith('S'):x=signed(x,bits)
                v=(x+((1<<(shift-1)) if 'RSHR' in kind or 'RSRA' in kind else 0))>>shift
                if kind.endswith('RA'):v+=z
            vals.append(pack(v,n))
        out=b''.join(vals)
    else:raise AssertionError(op)
    if out is not None:c.vreg[rd][:]=struct.unpack('<QQ',out.ljust(16,b'\0'))
    if qc:c.fpsr|=1<<27
    c.pc+=4;c.chain_budget=0

def verify(session,mappings):
    sites=Counter();forms=Counter();cases=Counter();seen=set();rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            # SIMD data processing top-level group; skip other opcode families.
            if w&0x0e000000!=0x0e000000:continue
            ins=decode(w,0);op,o=ins.op,ins.operands
            if op not in OPS:continue
            sites[op]+=1
            if w in seen:continue
            seen.add(w);forms[op]+=1;pc=m.bias+seg.va+4*i;n=o.get('lane',4);bits=8*n
            regs=tuple(dict.fromkeys((o['rd'],o['rn'],o.get('rm',0))))
            for k in range(16):
                c=state(pc);c.fpcr=0x400000;c.fpsr=0x12|((k&1)<<27)
                for j,r in enumerate(regs):
                    c.x[r]=rng.getrandbits(64)
                    size=2*n if op in ('VNARROW','VSHRN','VSQRSHRN') else n;sgn=1<<(8*size-1)
                    edge=(0,1,sgn-1,sgn,sgn+1,2*sgn-1,(1<<bits)-1,127,128,255)
                    raw=b''.join(pack(edge[(k+3*j+2*l)%len(edge)] if k<10 else rng.getrandbits(8*size),size) for l in range(16//size))
                    c.vreg[r][:]=struct.unpack('<QQ',raw)
                want=Context.from_buffer_copy(c);expected(op,o,want);status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'NEON lane '+op+' mismatch')
                cases[op]+=1
    return dict(sites=dict(sites),forms=dict(forms),cases=dict(cases),total_cases=sum(cases.values()),production_ready=False,scope='linked NEON lane operations, QC and aliases; operand selection uses translator decoder')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
