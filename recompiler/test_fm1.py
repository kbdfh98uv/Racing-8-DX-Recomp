# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

class FM1Tests(unittest.TestCase):
    def test_layout_and_read_eligibility(self):
        source=r'''
#include "aot_context.h"
#include <assert.h>
#include <stdio.h>
typedef struct { uint64_t raw,block,addr,watch; } Page;
_Static_assert(sizeof(Page)==32,"FM1 fixture stride");
typedef struct {unsigned loads,stores,exclusive;uint64_t address;unsigned size;} State;
static uint64_t load(void* p,uint64_t a,uint32_t n){
    State*s=p;s->loads++;s->address=a;s->size=n;return UINT64_C(0x1234);
}
static void store(void* p,uint64_t a,uint32_t n,uint64_t v){
    State*s=p;s->stores++;s->address=a;s->size=n;assert(v==42);
}
static uint64_t excl(void* p,uint64_t a,uint32_t n){
    State*s=p;s->exclusive++;s->address=a;s->size=n;return 99;
}
int main(void){
    assert(aot_fm_layout(12,5,UINT64_MAX-3,872,880));
    assert(!aot_fm_layout(13,5,UINT64_MAX-3,872,880));
    assert(!aot_fm_layout(12,4,UINT64_MAX-3,872,880));
    assert(!aot_fm_layout(12,5,UINT64_MAX-7,872,880));
    assert(!aot_fm_layout(12,5,UINT64_MAX-3,864,880));
    assert(!aot_fm_layout(12,5,UINT64_MAX-3,872,888));
    _Alignas(4096) uint8_t bytes[8192];
    for(unsigned i=0;i<sizeof(bytes);++i)bytes[i]=(uint8_t)(i*13+7);
    Page table[4]={0};
    table[1].raw=((uintptr_t)bytes-0x1000)|1;
    table[2].raw=((uintptr_t)(bytes+4096)-0x2000)|1;
    State state={0};
    HostMemoryPrefix bridge={.user=&state,.load=load,.store=store,.excl_load=excl};
    GuestContext c={0};c.host_mem=&bridge;c.fm_table=(const uint8_t*)table;c.fm_limit=0x4000;
    for(uint64_t a=0x1000;a<0x3000;++a)for(unsigned n=1;n<=8;n*=2){
        unsigned before=state.loads;
        uint64_t actual=aot_load(&c,a,n);
        if((a&4095)<=4096-n){
            uint64_t expected=0;memcpy(&expected,bytes+a-0x1000,n);
            assert(actual==expected&&state.loads==before);
        }else{
            assert(actual==0x1234&&state.loads==before+1&&state.address==a&&state.size==n);
        }
    }
    for(unsigned tag=0;tag<4;++tag)if(tag!=1){
        table[1].raw=((uintptr_t)bytes-0x1000)|tag;
        assert(aot_load(&c,0x1000,8)==0x1234);
    }
    table[1].raw=1;assert(aot_load(&c,0x1000,8)==0x1234);
    table[1].raw=((uintptr_t)bytes-0x1000)|1;
    assert(aot_load(&c,0x4000,8)==0x1234);
    assert(aot_load(&c,UINT64_MAX,8)==0x1234);
    assert(aot_load(&c,0x3000,8)==0x1234);
    for(unsigned i=0;i<4;++i){
        c.fm_limit=i==0?0:i==1?0x4001:i==2?(UINT64_C(1)<<39)+4096:0x4000;
        c.fm_table=i==3?NULL:(const uint8_t*)table;
        assert(aot_load(&c,0x1000,8)==0x1234);
    }
    c.fm_table=(const uint8_t*)table+1;c.fm_limit=0x4000;
    assert(aot_load(&c,0x1000,8)==0x1234);
    c.fm_table=(const uint8_t*)table;
    uint8_t before=bytes[0];aot_store(&c,0x1000,1,42);
    assert(state.stores==1&&bytes[0]==before);
    assert(aot_excl_load(&c,0x1000,8)==99&&state.exclusive==1);
    c.host_mem=NULL;c.mem=bytes;c.mem_base_vaddr=0x1000;c.mem_size=sizeof(bytes);
    assert(aot_load(&c,0x1000,1)==bytes[0]);
    // Pair reads, every byte alignment, both legal sizes and page crossings.
    c.host_mem=&bridge;
    for(uint64_t a=0x1000;a<0x3000-16;++a)for(unsigned n=4;n<=8;n*=2){
        uint64_t lo=99,hi=99,wantlo=0,wanthi=0;
        unsigned before=state.loads;
        assert(aot_load_pair(&c,a,n,&lo,&hi));
        if((a&4095)<=4096-n)memcpy(&wantlo,bytes+a-0x1000,n);
        else wantlo=0x1234;
        if(((a+n)&4095)<=4096-n)memcpy(&wanthi,bytes+a+n-0x1000,n);
        else wanthi=0x1234;
        assert(lo==wantlo&&hi==wanthi);
        assert(state.loads-before==(unsigned)((a&4095)>4096-n)+(unsigned)(((a+n)&4095)>4096-n));
    }
    puts("FM1 static read eligibility: PASS");
}
'''
        for cc,scalar in ((cc,scalar) for cc in ('gcc','clang') for scalar in (False,True)):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc,scalar=scalar),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'test.c').write_text(source)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                *(['-DKART_AOT_SCALAR_PAIR'] if scalar else []),str(p/'test.c'),'-o',str(p/'test')],check=True)
                subprocess.run([str(p/'test')],check=True)

if __name__=='__main__':unittest.main()
