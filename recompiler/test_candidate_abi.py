# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image

class CandidateAbiTests(unittest.TestCase):
    def test_candidate_negotiation_static_fixture(self):
        im=image([0xd2800540,0xd65f03c0])
        ordinary,_=generate(im)
        self.assertNotIn('API unsigned recomp_image_abi(',ordinary)
        code,_=generate(im,production_candidate=True)
        self.assertEqual(code,generate(im,production_candidate=True)[0])
        host=r'''
#include "aot_context.h"
#include <assert.h>
extern unsigned recomp_image_abi(void);
extern unsigned recomp_image_features(void);
extern unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
extern unsigned recomp_image_guard_v2(unsigned);
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern void recomp_image_set_base(uint64_t);
extern Block recomp_image_lookup(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t read_code(void* user,uint64_t va,uint32_t size){
    (void)user;assert(size==0);
    if(va==0x10000)return UINT64_C(0x1d2800540);
    if(va==0x10004)return UINT64_C(0x1d65f03c0);
    return 0;
}
int main(void){
    assert(recomp_image_abi()==6&&recomp_image_features()==3);
    assert(!recomp_image_lookup(0));
    assert(!recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    uint64_t lo,end;const uint64_t* base;
    assert(!recomp_image_guard_gen_v1(1,&lo,&end,&base));
    assert(recomp_image_guard_gen_v1(2,&lo,&end,&base));
    assert(lo==0&&end==8&&base);
    assert(!recomp_image_fastmem_v1(12,4,UINT64_MAX-3,872,880));
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    recomp_image_set_base(0x10000);
    assert(!recomp_image_lookup(0x10000));
    assert(recomp_image_guard_v2(2)==2);
    assert(recomp_image_lookup(0x10000)&&recomp_image_lookup(0x10004));
    assert(!recomp_image_lookup(0x10001)&&!recomp_image_lookup(0x10008));
    HostMemoryPrefix host={.load=read_code};
    GuestContext c={0};c.host_mem=&host;c.pc=0x10000;c.x[30]=0x20000;
    c.pending_svc=UINT64_MAX;c.chain_budget=2;
    recomp_image_run_slice(&c);
    assert(!c.halted&&c.x[0]==42&&c.pc==0x20000&&c.chain_budget==0);
    recomp_image_set_base((UINT64_C(1)<<39)-1);
    assert(!recomp_image_lookup((UINT64_C(1)<<39)-1));
    recomp_image_set_base(0x10000);
    assert(recomp_image_lookup(0x10000));
    Block retained=recomp_image_lookup(0x10000);assert(retained);
    assert(!recomp_image_fastmem_v1(12,5,UINT64_MAX-7,872,880));
    assert(!recomp_image_lookup(0x10000));
    c.pc=0x10000;c.halted=0;c.chain_budget=2;
    recomp_image_run_slice(&c);assert(c.halted==2&&c.chain_budget==2);
    c.halted=0;retained(&c);assert(c.halted==2&&c.chain_budget==2);
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_guard_gen_v1(2,&lo,&end,&base));
    assert(!recomp_image_lookup(0x10000));
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_lookup(0x10000));
    assert(!recomp_image_guard_gen_v1(1,&lo,&end,&base));
    assert(!recomp_image_lookup(0x10000));
}
'''
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.c').write_text(host)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                str(p/'image.c'),str(p/'host.c'),'-o',str(p/'fixture')],check=True)
                subprocess.run([str(p/'fixture')],check=True)
if __name__=='__main__':unittest.main()
