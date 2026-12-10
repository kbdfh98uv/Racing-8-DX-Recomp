#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent crypto and immediate-move reference on linked private code."""
import argparse,json,random,struct,subprocess,tempfile
from pathlib import Path
from collections import Counter
from aarch64 import decode
from certify_candidate import NativeSession,open_candidate,state,Context
from inspect_image import require
from test_aes_native import multiply,substitution_tables
from test_sha1_native import reference as sha1
from test_sha256_native import compress4,rotate,schedule
from test_pmull_crc import crc_reference

OPS={'VAES','VSHA1','VSHA256','VPMULL','CRC32','VMOV_IMM','FMOV_IMM','FMOV_BITS'}
MASK32=(1<<32)-1
BOXES=substitution_tables()

def aes(op,d,a):
    if op<2:
        box=BOXES[op];return bytes(box[d[((col+(row if not op else -row))%4)*4+row]^a[((col+(row if not op else -row))%4)*4+row]] for col in range(4) for row in range(4))
    matrix=((2,3,1,1),(1,2,3,1),(1,1,2,3),(3,1,1,2)) if op==2 else ((14,11,13,9),(9,14,11,13),(13,9,14,11),(11,13,9,14))
    def mix(row,src):
        result=0
        for x,y in zip(row,src):result^=multiply(x,y)
        return result
    return bytes(mix(row,a[i:i+4]) for i in range(0,16,4) for row in matrix)

def fpimm(x,w):
    f,e=(23,8) if w==32 else (52,11);sign=x>>7;v=(x>>6)&1
    exp=int(str(1-v)+str(v)*(e-3)+f'{(x>>4)&3:02b}',2)
    return (sign<<(w-1))|(exp<<f)|((x&15)<<(f-4))

def expected(w,op,o,c):
    rd=o['rd'];rn=o.get('rn',0);rm=o.get('rm',0);kind=o.get('kind',0)
    def raw(r):return struct.pack('<QQ',*c.vreg[r])
    d,a,b=raw(rd),raw(rn),raw(rm);out=None
    if op=='VAES':out=aes(kind,d,a)
    elif op=='VSHA1':out=struct.pack('<4I',*sha1(kind,list(struct.unpack('<4I',d)),list(struct.unpack('<4I',a)),list(struct.unpack('<4I',b))))
    elif op=='VSHA256':
        dst,src,third=[list(struct.unpack('<4I',x)) for x in (d,a,b)]
        if kind==0:v=compress4(dst+src,third)[:4]
        elif kind==1:v=compress4(src+dst,third)[4:]
        elif kind==2:v=[(d+(rotate(x,7)^rotate(x,18)^(x>>3)))&MASK32 for d,x in zip(dst,dst[1:]+src[:1])]
        else:
            raw=[0]*16;raw[9:13]=[(x+y)&MASK32 for x,y in zip(dst,src[1:]+third[:1])];raw[14:16]=third[2:];v=schedule(raw)
        out=struct.pack('<4I',*v)
    elif op=='VPMULL':
        i=o['lane']*8;x=int.from_bytes(a[i:i+8],'little');y=int.from_bytes(b[i:i+8],'little');v=0
        for k in range(64):
            if y&(1<<k):v^=x<<k
        out=v.to_bytes(16,'little')
    elif op=='CRC32':
        if rd!=31:c.x[rd]=crc_reference(0 if rn==31 else c.x[rn],0 if rm==31 else c.x[rm],o['bytes'],o['castagnoli'])
    elif op=='FMOV_IMM':out=fpimm((w>>13)&255,o['width']).to_bytes(o['width']//8,'little')
    elif op=='FMOV_BITS':
        n=o['width']//8
        if o['direction']=='to_gpr':
            if rd!=31:c.x[rd]=int.from_bytes(a[:n],'little')
        elif o['direction']=='from_gpr':out=((0 if rn==31 else c.x[rn])&((1<<(8*n))-1)).to_bytes(n,'little')
        else:out=a[:n]
    else:
        imm=((w>>11)&224)|((w>>5)&31);mode=(w>>12)&15;invert=bool(w&(1<<29));total=16 if w&(1<<30) else 8
        if mode<12:
            size=4 if mode<8 else 2;v=imm<<((mode&6)*4);out=v.to_bytes(size,'little')*(total//size)
        elif mode in (12,13):
            k=8*(mode-11);out=((imm<<k)|((1<<k)-1)).to_bytes(4,'little')*(total//4)
        elif mode==14:out=(bytes(255 if imm&(1<<i) else 0 for i in range(8))*(total//8) if invert else bytes([imm])*total)
        else:out=fpimm(imm,32).to_bytes(4,'little')*(total//4)
        if invert and mode<14:out=bytes(x^255 for x in out)
    if out is not None:c.vreg[rd][:]=struct.unpack('<QQ',out.ljust(16,b'\0'))
    c.pc+=4;c.chain_budget=0

def verify(session,mappings):
    sites=Counter();forms=Counter();cases=Counter();seen=set();rng=random.Random(0xA6411)
    for m in mappings:
        seg=next(s for s in m.image.segments if 'x' in s.flags)
        for i,(w,) in enumerate(struct.iter_unpack('<I',seg.data)):
            if (w&0x0e000000) not in (0x0e000000,0x0a000000):continue
            d=decode(w,0);op,o=d.op,d.operands
            if op not in OPS:continue
            sites[op]+=1
            if w in seen:continue
            seen.add(w);forms[op]+=1;pc=m.bias+seg.va+4*i
            regs=tuple(dict.fromkeys((o['rd'],o.get('rn',0),o.get('rm',0))))
            for k in range(8):
                c=state(pc);c.fpcr=0x04000000;c.fpsr=0x08000012
                for j,r in enumerate(regs):
                    c.x[r]=rng.getrandbits(64)
                    raw=(bytes(16),bytes([255])*16,bytes(range(16)),bytes([128])*16)[(k+j)%4] if k<4 else rng.randbytes(16)
                    c.vreg[r][:]=struct.unpack('<QQ',raw)
                want=Context.from_buffer_copy(c);expected(w,op,o,want);status,_=session.execute(c)
                require(status==0 and bytes(c)==bytes(want),'native SIMD misc '+op+' mismatch')
                cases[op]+=1
    return dict(sites=dict(sites),forms=dict(forms),cases=dict(cases),total_cases=sum(cases.values()),production_ready=False,scope='linked crypto and immediate/bit moves; decoder selects operands')

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True);p.add_argument('--cxx',default='c++');a=p.parse_args()
    manifest,mappings,paths,_=open_candidate(a.exefs,a.bundle,('rtld','main','subsdk0','sdk'))
    with tempfile.TemporaryDirectory() as tmp:
        host=Path(tmp)/'host.so';source=Path(__file__).with_name('candidate_cert_host.cpp')
        subprocess.run([a.cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC','-fvisibility=hidden',str(source),'-o',str(host)],check=True,timeout=120)
        with NativeSession(mappings,paths,manifest['required_features'],host) as session:result=verify(session,mappings)
    print(json.dumps(result,sort_keys=True))
if __name__=='__main__':main()
