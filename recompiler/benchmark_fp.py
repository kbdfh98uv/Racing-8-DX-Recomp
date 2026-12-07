#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare packed vs scalar FP in generated native modules, not game FPS."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import struct
import subprocess
import tempfile
from emit_c import generate
from inspect_image import Image,Segment

def image():
    words=[];roots=[]
    for q,d in ((0,0),(1,0),(1,1)):
        roots.append(len(words)*4)
        # Exactly representable repeated operations: x+=2, x-=2, x*=2,
        # x/=2, x=sqrt(x), x*=x. No NaNs/underflow or changing guest work.
        ops=(0x0e20d400,0x0ea0d400,0x2e20dc00,0x2e20fc00,0x2ea1f800,0x2e20dc00)
        for _ in range(8):
            for i,op in enumerate(ops):
                w=op|(q<<30)|(d<<22)
                if i<4:w|=1<<16
                words.append(w)
        words.append(0x14000000|(-48&0x3ffffff))
    raw=struct.pack('<'+'I'*len(words),*words)
    return Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx')]),roots

HARNESS=r'''
#define _POSIX_C_SOURCE 200809L
#include "aot_context.h"
#include <stdio.h>
#include <inttypes.h>
#include <time.h>
#include <assert.h>
extern void recomp_image_set_base(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t now(void){
    struct timespec t;assert(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;
}
int main(void){
    const uint64_t base=0x10000;recomp_image_set_base(base);
    const uint64_t starts[]={PC0,PC1,PC2};
    for(unsigned k=0;k<3;++k){
        GuestContext c={0};c.pending_svc=UINT64_MAX;c.pc=base+starts[k];c.chain_budget=49*20000;
        if(k<2){
            c.vreg[0][0]=UINT64_C(0x4180000040800000); // 4,16
            c.vreg[0][1]=k?UINT64_C(0x4380000042800000):0; // 64,256
            c.vreg[1][0]=c.vreg[1][1]=UINT64_C(0x4000000040000000);
        }else{
            c.vreg[0][0]=UINT64_C(0x4010000000000000);
            c.vreg[0][1]=UINT64_C(0x4030000000000000);
            c.vreg[1][0]=c.vreg[1][1]=UINT64_C(0x4000000000000000);
        }
        const uint64_t a=c.vreg[0][0],b=c.vreg[0][1];
        const unsigned host_mxcsr=_mm_getcsr();
        const uint64_t t=now();recomp_image_run_slice(&c);const uint64_t elapsed=now()-t;
        assert(!c.halted&&!c.fpsr&&c.pc==base+starts[k]&&!c.chain_budget);
        assert(c.vreg[0][0]==a&&c.vreg[0][1]==b&&_mm_getcsr()==host_mxcsr);
        printf("%" PRIu64 " %" PRIu64 " %" PRIu64 "\n",elapsed,a,b);
    }
}
'''
def run(cc):
    im,roots=image()
    code,g=generate(im,roots=roots)
    assert len(g['instructions'])==147
    variants=('scalar','packed','default')
    samples={v:[] for v in variants};reference=None
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);(p/'image.c').write_text(code);(p/'bench.c').write_text(HARNESS)
        shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
        flags=['-std=c11','-O2','-march=x86-64','-fno-fast-math','-ffp-contract=off',
               '-Wall','-Wextra','-Werror',*(f'-DPC{i}={off}' for i,off in enumerate(roots))]
        for variant in variants:
            subprocess.run([cc,*flags,*(['-DKART_AOT_SCALAR_FP'] if variant=='scalar' else ['-DKART_AOT_PACKED_FP32'] if variant=='packed' else []),
                            str(p/'image.c'),str(p/'bench.c'),'-o',str(p/variant)],check=True,timeout=180)
        # Alternate ordering to limit warm-up and frequency bias.
        for rep in range(7):
            for variant in variants if rep%2==0 else variants[::-1]:
                rows=[list(map(int,x.split())) for x in subprocess.check_output([str(p/variant)],text=True,timeout=120).splitlines()]
                assert len(rows)==3 and all(len(x)==3 for x in rows)
                checks=[r[1:] for r in rows]
                if reference is None:reference=checks
                assert checks==reference
                samples[variant].append([r[0] for r in rows])
        results={}
        for variant,rows in samples.items():
            med=[statistics.median(r[i] for r in rows[1:]) for i in range(3)]
            results[variant]={'native_file_bytes':(p/variant).stat().st_size,
                'guest_mips':[round(980000*1000/t,3) for t in med],
                'samples_ns':rows,'checksums':reference}
    cpu=next((s.split(':',1)[1].strip() for s in Path('/proc/cpuinfo').read_text().splitlines()
              if s.startswith('model name')),'unknown')
    return {'compiler':subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
            'cpu':cpu,'workloads':['FP32x2','FP32x4','FP64x2'],'variants':results,
            'scope':'generated native synthetic FP, not game FPS'}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cc',default='gcc');a=p.parse_args()
    print('NATIVE_FP_AB '+json.dumps(run(a.cc),sort_keys=True))
