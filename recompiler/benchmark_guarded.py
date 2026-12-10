#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure native direct chains with production ABI6 GG1/FM1 gates enabled."""
import argparse
import json
from pathlib import Path
import shutil
import statistics
import struct
import subprocess
import tempfile
from benchmark_native import make_image
from emit_c import generate

HARNESS=r'''
#define _POSIX_C_SOURCE 200809L
#include "aot_context.h"
#include <stdio.h>
#include <inttypes.h>
#include <time.h>
#include <assert.h>
#include "words.h"
extern unsigned recomp_image_abi(void);
extern unsigned recomp_image_features(void);
extern unsigned recomp_image_guard_v2(unsigned);
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
extern void recomp_image_set_base(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t now(void){
    struct timespec t;assert(clock_gettime(CLOCK_MONOTONIC,&t)==0);
    return (uint64_t)t.tv_sec*1000000000u+(uint64_t)t.tv_nsec;
}
static const uint64_t base=0x10000;
static uint64_t reads;
static uint64_t code_read(void* user,uint64_t va,uint32_t size){
    (void)user;
    if(size||va<base||(va-base)&3||va-base>=sizeof words)return 0;
    ++reads;
    return (UINT64_C(1)<<32)|words[(va-base)/4];
}
int main(void){
    assert(recomp_image_abi()==6&&recomp_image_features()==3);
    uint64_t lo,end;const uint64_t* bias;
    uint32_t* generation=recomp_image_guard_gen_v1(2,&lo,&end,&bias);
    assert(generation&&lo==0&&end==sizeof words&&bias);
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    recomp_image_guard_v2(2);recomp_image_set_base(base);
    __atomic_store_n(generation,1,__ATOMIC_RELEASE);
    HostMemoryPrefix host={.load=code_read};
    for(unsigned rep=0;rep<7;++rep){
        GuestContext c={0};c.pending_svc=UINT64_MAX;c.pc=base;c.chain_budget=512*4000;
        c.host_mem=&host;
        uint64_t start=now();recomp_image_run_slice(&c);uint64_t scalar=now()-start;
        assert(!c.halted&&!c.chain_budget&&c.pc==base&&c.x[0]==1024000);
        uint64_t hash=c.x[0];
        memset(&c,0,sizeof c);c.host_mem=&host;c.pending_svc=UINT64_MAX;
        c.pc=base+VECTOR_PC;c.chain_budget=65*32000;
        c.vreg[0][0]=UINT64_C(0x123456789abcdef0);c.vreg[0][1]=UINT64_C(0xfedcba9876543210);
        c.vreg[1][0]=UINT64_C(0x031425364758697a);c.vreg[1][1]=UINT64_C(0x83a5c7e901234567);
        start=now();recomp_image_run_slice(&c);uint64_t vector=now()-start;
        assert(!c.halted&&!c.chain_budget&&c.pc==base+VECTOR_PC);
        assert(reads==sizeof words/4); // Every instruction checked on cold generation, none bypassed.
        printf("%" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 " %" PRIu64 "\n",
               scalar,vector,hash,c.vreg[0][0],c.vreg[0][1],reads);
    }
}
'''
def run(cc):
    im,vec=make_image()
    variants=(('guarded_compact_inline',False,True,True),('guarded_chains_inline',True,True,True),
              ('guarded_compact',False,False,True),('guarded_chains',True,False,True),
              ('guarded_compact_per_instruction_gate',False,False,False),
              ('guarded_chains_per_instruction_gate',True,False,False))
    results={};reference=None
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        words=[w[0] for w in struct.iter_unpack('<I',im.segments[0].data)]
        for name,chained,inline,entry_gate in variants:
            p=root/name;p.mkdir()
            code,g=generate(im,roots=[vec],production_candidate=True,local_chains=chained,candidate_entry_gate=entry_gate)
            assert len(g['instructions'])==577
            (p/'image.c').write_text(code);(p/'bench.c').write_text(HARNESS)
            (p/'words.h').write_text('static const uint32_t words[]={'+','.join(hex(w)+'u' for w in words)+'};\n')
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
            subprocess.run([cc,'-std=c11','-O2','-march=x86-64','-fno-fast-math','-ffp-contract=off',
                            '-Wall','-Wextra','-Werror','-DVECTOR_PC='+str(vec),
                            *(['-DKART_AOT_INLINE_GUARD'] if inline else []),
                            str(p/'image.c'),str(p/'bench.c'),'-o',str(p/'bench')],check=True,timeout=180)
            results[name]={'native_file_bytes':(p/'bench').stat().st_size}
        for name,_,_,_ in variants:
            rows=[list(map(int,x.split())) for x in subprocess.check_output([str(root/name/'bench')],text=True,timeout=120).splitlines()]
            assert len(rows)==7 and all(len(r)==6 and r[2:]==rows[0][2:] for r in rows)
            if reference is None:reference=rows[0][2:]
            assert rows[0][2:]==reference
            med=[statistics.median(r[i] for r in rows[1:]) for i in range(2)]
            results[name].update(dispatch_mips=round(2048000*1000/med[0],3),
                                 vector_mips=round(2080000*1000/med[1],3),
                                 samples_ns=[r[:2] for r in rows],checksum=reference)
    return {'compiler':subprocess.check_output([cc,'--version'],text=True).splitlines()[0],
            'scope':'synthetic ABI6 production-candidate GG1 hot-generation; not game FPS',
            'variants':results}
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--cc',default='gcc');a=p.parse_args()
    print('NATIVE_GUARDED_AB '+json.dumps(run(a.cc),sort_keys=True))
