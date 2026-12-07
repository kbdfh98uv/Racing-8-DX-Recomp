#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Native generated vector permutation A/B; identical state, not game FPS."""
import argparse
import json
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path
from emit_c import generate
from test_emit_c import image

HARNESS=r'''
#define _POSIX_C_SOURCE 200809L
#include "aot_context.h"
#include <assert.h>
#include <stdio.h>
#include <inttypes.h>
#include <time.h>
extern void recomp_image_set_base(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t now(void){
    struct timespec t;assert(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;
}
int main(void){
    recomp_image_set_base(0x10000);
    for(unsigned rep=0;rep<7;++rep){
        GuestContext c={0};c.pc=0x10000;c.pending_svc=UINT64_MAX;
        c.chain_budget=LOOP*30000;
        c.vreg[0][0]=UINT64_C(0x123456789abcdef0);c.vreg[0][1]=UINT64_C(0x876543210fedcba9);
        c.vreg[1][0]=UINT64_C(0x1122334455667788);c.vreg[1][1]=UINT64_C(0x99aabbccddeeff00);
        c.vreg[2][0]=UINT64_C(0x0123456789abcdef);c.vreg[2][1]=UINT64_C(0xfedcba9876543210);
        uint64_t t=now();recomp_image_run_slice(&c);uint64_t elapsed=now()-t;
        assert(!c.halted&&!c.chain_budget&&c.pc==0x10000);
        assert(!c.fpsr&&!c.fpcr);
        printf("%" PRIu64 " %" PRIu64 " %" PRIu64 "\n",elapsed,c.vreg[0][0],c.vreg[0][1]);
    }
}
'''
def run(cc):
    words=[]
    for q in (0,1):
        for sz in range(4):
            if not q and sz==3:continue
            for op,base in enumerate((0x0e003800,0x0e007800,0x0e001800,0x0e005800,0x0e002800,0x0e006800)):
                words.append(base|(q<<30)|(sz<<22)|((1+op%2)<<16))
        for off in (1,3,7):
            words.append(0x2e000000|(q<<30)|(off<<11)|(1<<16))
    words.append(0x14000000|(-len(words)&0x3ffffff))
    code,g=generate(image(words))
    assert len(g['instructions'])==len(words)
    variants=('scalar','sse2');results={};reference=None
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);(p/'image.c').write_text(code);(p/'bench.c').write_text(HARNESS)
        shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
        for name in variants:
            subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                            '-DLOOP='+str(len(words)),
                            *(['-DKART_AOT_SCALAR_PERMUTE'] if name=='scalar' else []),
                            str(p/'image.c'),str(p/'bench.c'),'-o',str(p/name)],check=True,timeout=180)
        samples={name:[] for name in variants}
        for rep in range(5):
            for name in variants if rep%2==0 else variants[::-1]:
                rows=[list(map(int,r.split())) for r in subprocess.check_output([str(p/name)],text=True,timeout=120).splitlines()]
                assert len(rows)==7 and all(len(r)==3 and r[1:]==rows[0][1:] for r in rows)
                if reference is None:reference=rows[0][1:]
                assert rows[0][1:]==reference
                samples[name].append(statistics.median(r[0] for r in rows[1:]))
        for name,rows in samples.items():
            results[name]={'guest_mips':round(len(words)*30000*1000/statistics.median(rows[1:]),3),
                           'native_file_bytes':(p/name).stat().st_size,'samples_ns':rows,
                           'checksum':reference}
    return {'compiler':subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
            'scope':'synthetic native vector permutations, not game FPS','variants':results}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cc',default='gcc');a=p.parse_args()
    print('NATIVE_PERMUTE_AB '+json.dumps(run(a.cc),sort_keys=True))
