# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image

class CodeGuardTests(unittest.TestCase):
    def test_static_guard_contract(self):
        # MOVZ x0,#42; ADD x0,x0,#1; RET. All entries are independently callable.
        code,_=generate(image([0xd2800540,0x91000400,0xd65f03c0]))
        fixture=r'''
#include "aot_context.h"
#include <assert.h>
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern unsigned recomp_image_guard_v2(unsigned);
extern unsigned recomp_image_verify_code_v1(const uint8_t*);
extern unsigned kart_aot_experimental_verify_v1(const uint8_t*,uint64_t,uint64_t);
extern void recomp_image_set_base(uint64_t);
extern void recomp_image_run_slice(void*);
static uint32_t words[]={0xd2800540,0x91000400,0xd65f03c0};
static unsigned reads,valid=1,bump_during_read;
static uint32_t* generation;
static uint64_t host_base=0x10000;
static uint64_t read_code(void* user,uint64_t va,uint32_t size){
    (void)user;assert(size==0);++reads;
    if(bump_during_read)__atomic_add_fetch(generation,1,__ATOMIC_RELEASE);
    assert(va>=host_base&&va-host_base<sizeof(words));
    return ((uint64_t)valid<<32)|words[(va-host_base)/4];
}
static GuestContext context(HostMemoryPrefix* host,uint64_t off){
    GuestContext c={0};c.host_mem=host;c.pc=host_base+off;c.x[30]=0x20000;
    c.pending_svc=UINT64_MAX;c.chain_budget=3;return c;
}
int main(void){
    uint64_t lo=99,end=99;const uint64_t* base=NULL;
    assert(!recomp_image_guard_gen_v1(1,&lo,&end,&base)&&lo==99&&end==99&&!base);
    assert(!recomp_image_guard_gen_v1(2,NULL,&end,&base));
    generation=recomp_image_guard_gen_v1(2,&lo,&end,&base);
    assert(generation&&*generation==UINT32_MAX&&lo==0&&end==12&&base);
    recomp_image_set_base(host_base);assert(*base==host_base);
    assert(recomp_image_verify_code_v1((const uint8_t*)words));
    assert(!recomp_image_verify_code_v1(NULL));
    assert(!kart_aot_experimental_verify_v1((const uint8_t*)words,0,8));
    words[1]^=1;assert(!recomp_image_verify_code_v1((const uint8_t*)words));words[1]^=1;
    HostMemoryPrefix host={.load=read_code};
    GuestContext c=context(&host,0);recomp_image_run_slice(&c);
    assert(c.halted==2&&c.chain_budget==3&&reads==0);
    assert(recomp_image_guard_v2(2)==2);
    c=context(&host,0);recomp_image_run_slice(&c);
    assert(c.x[0]==43&&c.pc==0x20000&&!c.halted&&reads==3);
    c=context(&host,0);recomp_image_run_slice(&c);assert(reads==6);
    __atomic_store_n(generation,1,__ATOMIC_RELEASE);
    c=context(&host,0);recomp_image_run_slice(&c);assert(reads==9&&c.x[0]==43);
    c=context(&host,0);recomp_image_run_slice(&c);assert(reads==9&&c.x[0]==43);
    // Host invalidation forces fresh verification, including suffix entry.
    words[1]^=1;__atomic_store_n(generation,2,__ATOMIC_RELEASE);
    c=context(&host,4);c.x[0]=8;recomp_image_run_slice(&c);
    assert(c.halted==2&&c.pc==host_base+4&&c.x[0]==8&&c.chain_budget==3&&reads==10);
    words[1]^=1;valid=0;
    c=context(&host,4);recomp_image_run_slice(&c);assert(c.halted==2&&reads==11);
    valid=1;bump_during_read=1;
    c=context(&host,4);recomp_image_run_slice(&c);assert(c.halted==2&&reads==12);
    bump_during_read=0;
    // A rebase clears cached generations even when the host later reuses a number.
    host_base=0x30000;recomp_image_set_base(host_base);
    assert(*base==host_base&&*generation==UINT32_MAX);
    __atomic_store_n(generation,1,__ATOMIC_RELEASE);
    c=context(&host,0);recomp_image_run_slice(&c);assert(reads==15&&c.x[0]==43);
    // Standalone contexts do not share cached validation results.
    c=context(NULL,0);c.mem=(uint8_t*)words;c.mem_base_vaddr=host_base;c.mem_size=sizeof(words);
    recomp_image_run_slice(&c);assert(c.x[0]==43&&!c.halted);
    words[0]^=1;
    c=context(NULL,0);c.mem=(uint8_t*)words;c.mem_base_vaddr=host_base;c.mem_size=sizeof(words);
    recomp_image_run_slice(&c);assert(c.halted==2&&c.chain_budget==3);
    words[0]^=1;
}
'''
        for cc,inline in ((cc,inline) for cc in ('gcc','clang') for inline in (False,True)):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc,inline=inline),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'fixture.c').write_text(fixture)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                *(['-DKART_AOT_INLINE_GUARD'] if inline else []),
                                str(p/'image.c'),str(p/'fixture.c'),'-o',str(p/'fixture')],check=True)
                subprocess.run([str(p/'fixture')],check=True)

if __name__=='__main__':unittest.main()
