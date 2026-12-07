#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native-only synthetic A/B benchmark. Not a game or N100 FPS estimate."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import struct
import subprocess
import tempfile
import time
from emit_c import generate
from inspect_image import Image,Segment

def make_image():
    words=[]
    for _ in range(256):words.extend((0x91000400,0x14000001))
    words[-1]=0x14000000|(-(len(words)-1)&0x3ffffff)
    vec=len(words)*4
    # Dependent vector chain with integer operations on 8/16/32-bit lanes.
    ops=(0x4e218400,0x4e219c00,0x4e219400,0x6e218400,
         0x4e618400,0x4ea19c00,0x4ea19400,0x6ea18400)
    words.extend(ops*8)
    words.append(0x14000000|(-64&0x3ffffff))
    raw=struct.pack('<'+'I'*len(words),*words)
    return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx')]),vec

HARNESS=r'''
#define _POSIX_C_SOURCE 200809L
#include "aot_context.h"
#include <stdio.h>
#include <inttypes.h>
#include <time.h>
#include <assert.h>
extern void recomp_image_set_base(uint64_t);
extern Block recomp_image_lookup(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t now(void){
    struct timespec t;assert(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;
}
int main(void){
    const uint64_t base=0x10000;recomp_image_set_base(base);
    for(unsigned rep=0;rep<7;++rep){
        uint64_t hits=0,t=now();uint32_t seed=12345;
        for(unsigned i=0;i<2000000;++i){
            seed=seed*1664525u+1013904223u;
            hits+=recomp_image_lookup(base+4*((seed>>16)&511))!=NULL;
        }
        uint64_t lookup=now()-t;assert(hits==2000000);
        GuestContext c={0};c.pending_svc=UINT64_MAX;c.pc=base;c.chain_budget=512*4000;
        t=now();recomp_image_run_slice(&c);uint64_t dispatch=now()-t;
        assert(!c.halted&&c.chain_budget==0&&c.pc==base&&c.x[0]==1024000);
        uint64_t scalar_hash=c.x[0];
        memset(&c,0,sizeof c);c.pending_svc=UINT64_MAX;c.pc=base+VECTOR_PC;
        c.vreg[0][0]=UINT64_C(0x123456789abcdef0);c.vreg[0][1]=UINT64_C(0xfedcba9876543210);
        c.vreg[1][0]=UINT64_C(0x031425364758697a);c.vreg[1][1]=UINT64_C(0x83a5c7e901234567);
        c.chain_budget=65*32000;
        t=now();recomp_image_run_slice(&c);uint64_t vector=now()-t;
        assert(!c.halted&&c.chain_budget==0&&c.pc==base+VECTOR_PC);
        printf("%" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
               lookup,dispatch,vector,scalar_hash,c.vreg[0][0],c.vreg[0][1]);
    }
}
'''
def run(cc):
    im,vec=make_image()
    variants=(('baseline',False,True,False),('compact',True,True,False),('compact_sse2',True,False,False),('compact_sse2_chains',True,False,True))
    results={};reference=None
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        # Build before timed runs. Same compiler/optimization flags, no PGO,
        # guest clock changes, or performance acceptance threshold in CI.
        for name,compact,scalar,chains in variants:
            p=root/name;p.mkdir()
            code,graph=generate(im,roots=[vec],compact_dispatch=compact,local_chains=chains)
            assert len(graph['instructions'])==577
            (p/'image.c').write_text(code);(p/'bench.c').write_text(HARNESS)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
            flags=['-std=c11','-O2','-march=x86-64','-fno-fast-math','-ffp-contract=off',
                   '-Wall','-Wextra','-Werror','-DVECTOR_PC='+str(vec)]
            if scalar:flags.append('-DKART_AOT_SCALAR_VECTOR')
            start=time.perf_counter()
            subprocess.run([cc,*flags,str(p/'image.c'),str(p/'bench.c'),'-o',str(p/'bench')],check=True,timeout=180)
            results[name]={'compile_seconds':round(time.perf_counter()-start,3),
                           'native_file_bytes':(p/'bench').stat().st_size,
                           'dispatch_metadata_bytes':(12*577+16 if compact else 24*577)}
        for name,_,_,_ in variants:
            rows=[list(map(int,x.split())) for x in subprocess.check_output([str(root/name/'bench')],text=True,timeout=120).splitlines()]
            assert len(rows)==7 and all(len(x)==6 and x[3:]==rows[0][3:] for x in rows)
            if reference is None:reference=rows[0][3:]
            assert rows[0][3:]==reference,'benchmark semantics differ'
            # Discard the first warm-up, retain every sample in the report.
            med=[statistics.median(r[i] for r in rows[1:]) for i in range(3)]
            results[name].update(lookup_ns=round(med[0]/2000000,3),
                                 dispatch_mips=round(2048000*1000/med[1],3),
                                 vector_mips=round(2080000*1000/med[2],3),
                                 samples_ns=[r[:3] for r in rows],checksum=reference)
    return dict(compiler=subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
                workload='synthetic native AOT; not game FPS',variants=results)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cc',default='gcc');a=p.parse_args()
    print('NATIVE_AB '+json.dumps(run(a.cc),sort_keys=True))
