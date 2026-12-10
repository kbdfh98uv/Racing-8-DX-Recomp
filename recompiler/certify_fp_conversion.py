#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exact conversion, reciprocal and vector-comparison references on linked title code."""
import argparse,json,random,struct,subprocess,tempfile
from pathlib import Path
from collections import Counter
from fractions import Fraction
from aarch64 import decode
from certify_candidate import NativeSession,open_candidate,state,Context
from inspect_image import require
from test_fp_arith_modes import layout,rational,round_value
from test_fp_recip_est import reference as estimate
from test_fp_recip_step import reference as step
from certify_fp_data import relation
from certify_conditional import signed

OPS={'INT_TO_FP','SIMD_INT_TO_FP','VINT_TO_FP','FP_TO_INT','FP_TO_INT_ROUND','FP_TO_FIXED','VFP_TO_INT_Z','FP_CVT_SD','FP_ROUND','VFP_COMPARE','VFP_RECIP_EST','VFP_RECIP_STEP'}

def iround(v,mode):
    if mode==0:return round(v)
    if mode==1:return int(abs(v)+Fraction(1,2))*(-1 if v<0 else 1)
    if mode==2:return -((-v.numerator)//v.denominator)
    if mode==3:return v.numerator//v.denominator
    return int(v)

def fp_to_int(raw,iw,fw,is_signed,mode,fbits,fpcr):
    f,_,s,inf=layout(fw);mag=raw&~s;lo=-(1<<(iw-1)) if is_signed else 0;hi=(1<<(iw-1 if is_signed else iw))-1;mask=(1<<iw)-1
    if mag>inf:return 0,1
    if mag==inf:return (lo if raw&s else hi)&mask,1
    if fpcr&(1<<24) and 0<mag<1<<f:return 0,128
    v=rational(raw,fw)*2**fbits;r=iround(v,mode)
    if not lo<=r<=hi:return max(lo,min(hi,r))&mask,1
    return r&mask,16 if r!=v else 0

def fp_to_fp(raw,sw,dw,fpcr):
    sf,_,ss,si=layout(sw);df,_,ds,di=layout(dw);mag=raw&~ss;neg=ds if raw&ss else 0
    if mag==si:return neg|di,0
    if mag>si:
        payload=mag-si;dest=payload<<(df-sf) if df>sf else payload>>(sf-df);q=1<<(df-1)
        return (di|q if fpcr&(1<<25) else di|q|neg|dest),int(not payload&(1<<(sf-1)))
    if fpcr&(1<<24) and 0<mag<1<<sf:return neg,128
    return round_value(rational(raw,sw),dw,(fpcr>>22)&3,bool(fpcr&(1<<24)),neg)

def frint(raw,width,mode,fpcr):
    f,_,s,inf=layout(width);mag=raw&~s;q=1<<(f-1)
    if mag==inf:return raw,0
    if mag>inf:return (inf|q if fpcr&(1<<25) else raw|q),int(not raw&q)
    if fpcr&(1<<24) and 0<mag<1<<f:return raw&s,128
    v=rational(raw,width);r=iround(v,mode if mode<5 else (0,2,3,4)[(fpcr>>22)&3])
    result,_=round_value(Fraction(r),width,0,False,raw&s)
    return result,16 if mode==6 and v!=r else 0

def expected(op,o,c):
    rd,rn,rm=o['rd'],o['rn'],o.get('rm',0);width=o.get('width',32);fw=o.get('fp_width',width);total=o.get('bytes',fw//8);fpcr=c.fpcr;mode=(fpcr>>22)&3
    def lanes(r,w):
        raw=struct.pack('<QQ',*c.vreg[r]);return [int.from_bytes(raw[i:i+w//8],'little') for i in range(0,16,w//8)]
    flags=0;out=[];gpr=False
    if op in ('INT_TO_FP','SIMD_INT_TO_FP','VINT_TO_FP'):
        raw=([0 if rn==31 else c.x[rn]&((1<<width)-1)] if op=='INT_TO_FP' else lanes(rn,width))
        for x in raw[:total*8//fw]:
            n=signed(x,width) if o.get('signed',True) else x
            v,e=round_value(Fraction(n),fw,mode,False);out.append(v);flags|=e
    elif op in ('FP_TO_INT','FP_TO_INT_ROUND','FP_TO_FIXED','VFP_TO_INT_Z'):
        gpr=op!='VFP_TO_INT_Z'
        for x in lanes(rn,fw)[:1 if gpr else total*8//fw]:
            v,e=fp_to_int(x,width,fw,o['signed'],o.get('rounding',4),o.get('fbits',0),fpcr);out.append(v);flags|=e
        fw=width
    elif op=='FP_CVT_SD':
        sw,fw=(32,64) if o['widen'] else (64,32);v,flags=fp_to_fp(lanes(rn,sw)[0],sw,fw,fpcr);out=[v]
    elif op=='FP_ROUND':v,flags=frint(lanes(rn,width)[0],width,o['rounding'],fpcr);out=[v]
    else:
        fw=32;a,b=lanes(rn,32),lanes(rm,32)
        for i in range(o.get('bytes',16)//4):
            if op=='VFP_COMPARE':
                cmp=o['cmp'];(n,z,cc,v),e=relation(a[i],0 if o['zero'] else b[i],32,fpcr,cmp!=0)
                value=0xffffffff if not v and (z,not n and not z,not n,n)[cmp] else 0
            elif op=='VFP_RECIP_EST':value,e=estimate(a[i],o['sqrt'],fpcr)
            else:value,e=step(a[i],b[i],o['sqrt'],fpcr)
            out.append(value);flags|=e
    if gpr:
        if rd!=31:c.x[rd]=out[0]
    else:c.vreg[rd][:]=struct.unpack('<QQ',b''.join(v.to_bytes(fw//8,'little') for v in out).ljust(16,b'\0'))
    c.fpsr|=flags;c.pc+=4;c.chain_budget=0

def verify(session,mappings):
    sites=Counter();forms=Counter();cases=Counter();seen=set();rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            if w&0x0e000000!=0x0e000000:continue
            d=decode(w,0);op,o=d.op,d.operands
            if op not in OPS:continue
            sites[op]+=1
            if w in seen:continue
            seen.add(w);forms[op]+=1;pc=m.bias+seg.va+4*i
            width=(32 if o['widen'] else 64) if op=='FP_CVT_SD' else o.get('fp_width',o.get('width',32))
            f,b,s,inf=layout(width);one=b<<f;normal=1<<f
            edge=(0,s,1,s|1,normal-1,normal,one-(1<<f),one-1,one,one+1,one|s,inf-1,inf,inf|s,inf|1,inf|(1<<(f-1)))
            regs=tuple(dict.fromkeys((o['rd'],o['rn'],o.get('rm',0))))
            for k in range(16):
                c=state(pc);c.fpcr=k<<22;c.fpsr=0x08000002
                for j,r in enumerate(regs):
                    c.x[r]=rng.getrandbits(64)
                    raw=b''.join(edge[(k+3*j+5*l)%16].to_bytes(width//8,'little') for l in range(128//width))
                    c.vreg[r][:]=struct.unpack('<QQ',raw)
                want=Context.from_buffer_copy(c);expected(op,o,want);status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'FP conversion/reciprocal '+op+' mismatch')
                cases[op]+=1
    return dict(sites=dict(sites),forms=dict(forms),cases=dict(cases),total_cases=sum(cases.values()),production_ready=False,scope='actual linked FP conversions, reciprocal and comparison; operand selection uses translator decoder')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
