# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import Context,U64,image
from test_native_performance import compile_source

class LocalChainTests(unittest.TestCase):
    def test_direct_and_conditional_budgets(self):
        # ADD X0,X0,#1; B next; SUBS X1,X1,#1; B.NE start; RET.
        words=[0x91000400,0x14000001,0xf1000421,0x54ffffa1,0xd65f03c0]
        im=image(words)
        old,_=generate(im,local_chains=False)
        new,_=generate(im,local_chains=True)
        self.assertLess(new.count('static void body_'),old.count('static void body_'))
        self.assertEqual(new,generate(im,local_chains=True)[0])
        self.assertIn('goto L_0;',new)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'base',cc,old,'base.so'),compile_source(p/'chain',cc,new,'chain.so')]
                for lib in libs:lib.recomp_image_set_base(0x10000)
                for off in range(0,20,4):
                    for count in (1,2,5,20):
                        for budget in range(1,24):
                            c=Context();c.pc=0x10000+off;c.x[0]=3;c.x[1]=count;c.x[30]=0x20000
                            c.pending_svc=(1<<64)-1;c.chain_budget=budget
                            a=Context.from_buffer_copy(bytes(c));b=Context.from_buffer_copy(bytes(c))
                            libs[0].recomp_image_run_slice(C.byref(a));libs[1].recomp_image_run_slice(C.byref(b))
                            self.assertEqual(bytes(a),bytes(b),(off,count,budget))
    def test_candidate_exact_edges_match_unfused_dispatch(self):
        # ADD; B next; SUBS; B.NE start; RET. Both conditional exits
        # are local and every aligned PC remains independently callable.
        words=[0x91000400,0x14000001,0xf1000421,0x54ffffa1,0xd65f03c0]
        im=image(words)
        old,_=generate(im,production_candidate=True,local_chains=False,candidate_entry_gate=False)
        new,_=generate(im,production_candidate=True,local_chains=True)
        self.assertIn('    goto L_8;',new)
        self.assertIn('if(c->pc==(load_bias+UINT64_C(0x0)))goto L_0;',new)
        self.assertIn('    goto L_10;',new)
        self.assertNotIn('if(c->pc>=load_bias&&!(c->pc&3)){',new)
        gate='!candidate_gg||!candidate_fm||!candidate_base||!guard_host_v2'
        self.assertEqual(new.count(gate),new.count('static void body_')+2)
        self.assertNotIn('guard_enabled&&!aot_guard_word',new)
        self.assertIn('guard_enabled&&!aot_guard_word',old)
        self.assertEqual(new,generate(im,production_candidate=True,local_chains=True)[0])
        # Experimental rebasing retains the previous alignment/range checks.
        self.assertIn('if(c->pc>=load_bias&&!(c->pc&3)){',
                      generate(im,local_chains=True)[0])
        memory=(C.c_uint32*len(words))(*words)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                libs=[compile_source(p/'base',cc,old,'base.so'),
                      compile_source(p/'chain',cc,new,'chain.so')]
                for lib in libs:
                    guard=lib.recomp_image_guard_gen_v1
                    guard.argtypes=[C.c_uint32,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.POINTER(U64))]
                    guard.restype=C.POINTER(C.c_uint32)
                    lo,end=U64(),U64();base=C.POINTER(U64)()
                    self.assertTrue(guard(2,C.byref(lo),C.byref(end),C.byref(base)))
                    self.assertEqual((lo.value,end.value),(0,20))
                    fm=lib.recomp_image_fastmem_v1
                    fm.argtypes=[C.c_uint32,C.c_uint32,U64,C.c_uint32,C.c_uint32]
                    fm.restype=C.c_uint
                    self.assertTrue(fm(12,5,(1<<64)-4,872,880))
                    self.assertEqual(lib.recomp_image_guard_v2(2),2)
                for bias in (0x10000,(1<<39)-4096):
                    for lib in libs:lib.recomp_image_set_base(bias)
                    for corrupt in (False,True):
                        memory[2]=words[2]^int(corrupt)
                        for off in range(0,20,4):
                            for count in (1,2,5,20):
                                for budget in range(1,24):
                                    c=Context();c.pc=bias+off;c.x[0]=3;c.x[1]=count;c.x[30]=bias+20
                                    c.pending_svc=(1<<64)-1;c.chain_budget=budget
                                    c.mem=C.addressof(memory);c.mem_size=C.sizeof(memory);c.mem_base_vaddr=bias
                                    a=Context.from_buffer_copy(bytes(c));b=Context.from_buffer_copy(bytes(c))
                                    libs[0].recomp_image_run_slice(C.byref(a))
                                    libs[1].recomp_image_run_slice(C.byref(b))
                                    self.assertEqual(bytes(a),bytes(b),(bias,corrupt,off,count,budget))
                    memory[2]=words[2]
    def test_guard_checks_every_linked_target(self):
        # The second block's first word is mutated. A direct native link must
        # stop at the target before budget decrement or register mutation.
        words=[0x91000400,0x14000001,0x91000800,0x14000001,0xd65f03c0]
        code,_=generate(image(words),production_candidate=True,local_chains=True)
        host=r'''
#include "aot_context.h"
#include <assert.h>
extern unsigned recomp_image_guard_v2(unsigned);
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
extern void recomp_image_set_base(uint64_t);
extern void recomp_image_run_slice(void*);
static uint32_t words[]={0x91000400,0x14000001,0x91000800,0x14000001,0xd65f03c0};
static unsigned reads;
static uint64_t read_code(void* user,uint64_t va,uint32_t size){
    (void)user;assert(!size&&va>=0x10000&&va-0x10000<sizeof words);
    ++reads;return (UINT64_C(1)<<32)|words[(va-0x10000)/4];
}
int main(void){
    uint64_t lo,end;const uint64_t* base;
    uint32_t* generation=recomp_image_guard_gen_v1(2,&lo,&end,&base);
    assert(generation&&lo==0&&end==20);
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    recomp_image_guard_v2(2);recomp_image_set_base(0x10000);
    HostMemoryPrefix host={.load=read_code};
    GuestContext c={0};c.pc=0x10000;c.pending_svc=UINT64_MAX;c.chain_budget=5;c.host_mem=&host;c.x[30]=0x20000;
    __atomic_store_n(generation,1,__ATOMIC_RELEASE);
    recomp_image_run_slice(&c);assert(!c.halted&&c.x[0]==3&&reads==5&&!c.chain_budget);
    c.pc=0x10000;c.chain_budget=5;c.x[0]=0;
    words[2]^=1;__atomic_store_n(generation,2,__ATOMIC_RELEASE);
    recomp_image_run_slice(&c);
    assert(c.halted==2&&c.pc==0x10008&&c.x[0]==1&&c.chain_budget==3&&reads==8);
}
'''
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.c').write_text(host)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',str(p/'image.c'),
                                str(p/'host.c'),'-o',str(p/'test')],check=True)
                subprocess.run([str(p/'test')],check=True)
if __name__=='__main__':unittest.main()
