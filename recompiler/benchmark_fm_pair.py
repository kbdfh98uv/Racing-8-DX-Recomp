#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A/B emitted LDP and vector loads, with actual FM1 synthetic normal mapping."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import subprocess
import tempfile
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
typedef struct {uint64_t raw,block,addr,watch;} Page;
_Static_assert(sizeof(Page)==32,"FM1 stride");
static uint64_t fail(void* u,uint64_t va,uint32_t size){
    (void)u;(void)va;(void)size;abort();
}
int main(void){
    const uint64_t base=0x10000;recomp_image_set_base(base);
    _Alignas(4096) uint8_t bytes[4096];
    for(unsigned i=0;i<sizeof bytes;++i)bytes[i]=(uint8_t)(i*13+7);
    Page table[2]={0};table[1].raw=((uintptr_t)bytes-0x1000)|1;
    HostMemoryPrefix host={.load=fail};
    uint64_t a=0,b=0;memcpy(&a,bytes+16,8);memcpy(&b,bytes+24,8);
    for(unsigned rep=0;rep<7;++rep){
        GuestContext c={0};c.pc=base;c.pending_svc=UINT64_MAX;
        c.chain_budget=65*40000;c.x[2]=0x1010;
        c.host_mem=&host;c.fm_table=(const uint8_t*)table;c.fm_limit=0x2000;
        uint64_t start=now();recomp_image_run_slice(&c);uint64_t elapsed=now()-start;
        assert(!c.halted&&!c.chain_budget&&c.pc==base);
        assert(c.x[0]==a&&c.x[1]==b&&c.vreg[0][0]==a&&c.vreg[0][1]==b);
        printf("%" PRIu64 " %" PRIu64 " %" PRIu64 "\n",elapsed,a,b);
    }
}
'''
def run(cc):
    # LDP X0,X1,[X2]; LDR Q0,[X2]; repeat; B start.
    words=[0xa9400440,0x3dc00040]*32+[0x14000000|(-64&0x3ffffff)]
    code,g=generate(image(words))
    assert len(g['instructions'])==65
    variants=('scalar','paired');results={};reference=None
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);(p/'image.c').write_text(code);(p/'bench.c').write_text(HARNESS)
        shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
        for name in variants:
            subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-Wall','-Wextra','-Werror',
                            *(['-DKART_AOT_SCALAR_PAIR'] if name=='scalar' else []),
                            str(p/'image.c'),str(p/'bench.c'),'-o',str(p/name)],check=True,timeout=180)
        samples={name:[] for name in variants}
        for rep in range(7):
            for name in variants if rep%2==0 else variants[::-1]:
                rows=[list(map(int,r.split())) for r in subprocess.check_output([str(p/name)],text=True,timeout=120).splitlines()]
                assert len(rows)==7 and all(len(r)==3 and r[1:]==rows[0][1:] for r in rows)
                if reference is None:reference=rows[0][1:]
                assert rows[0][1:]==reference
                samples[name].append(statistics.median(r[0] for r in rows[1:]))
        for name,rows in samples.items():
            results[name]={'guest_mips':round(2600000*1000/statistics.median(rows[1:]),3),
                           'native_file_bytes':(p/name).stat().st_size,
                           'samples_ns':rows,'checksum':reference}
    return {'compiler':subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
            'scope':'synthetic native same-page FM1 paired loads, not game FPS','variants':results}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cc',default='gcc');a=p.parse_args()
    print('NATIVE_FM_PAIR_AB '+json.dumps(run(a.cc),sort_keys=True))
