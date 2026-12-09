# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import subprocess
import tempfile
import unittest

from aarch64 import decode
from build_bundle import build
from emit_c import generate
from inspect_image import ImageError
from run_bundle import Bundle,compile_runner
from test_emit_c import Context,U64,image
from test_narrow_prefetch import BASE,CCS,MASK,compiled
from test_process import fixture


@unittest.skipUnless(CCS,'requires a C compiler')
class CntpctNativeTests(unittest.TestCase):
    def test_explicit_callback_preserves_guest_state(self):
        for rt in range(32):
            d=decode(0xd53be020|rt,0)
            self.assertEqual((d.op,d.operands),('MRS_CNTPCT',{'rt':rt}))
        for word in (0xd53be000,0xd53be040,0xd51be020,0xd53b0020):
            self.assertEqual(decode(word,0).op,'UNSUPPORTED')
        im=image([0xd53be021,0xd53be03f,0xd65f03c0])
        code,_=generate(im)
        self.assertNotIn('kart_aot_experimental_cntpct_v1',generate(image([0xd65f03c0]))[0])
        for cc in CCS:
            with tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                setup=lib.kart_aot_experimental_cntpct_v1
                setup.argtypes=[C.c_uint,C.c_void_p]
                setup.restype=C.c_uint
                seen=[]
                value=0xfedcba9876543210
                token=U64(19_200_000)
                # The hosted lowering only needs the published user field,
                # not the trailing read_cntpct member of the full bridge.
                host=C.c_void_p(C.addressof(token))

                @C.CFUNCTYPE(U64,C.c_void_p)
                def provider(user):
                    seen.append(user)
                    if user!=C.addressof(token):c.halted=2
                    return value

                def state(offset=0,hosted=True):
                    ctx=Context();ctx.pc=BASE+offset;ctx.chain_budget=1;ctx.pending_svc=MASK
                    ctx.x[1]=12;ctx.x[31]=0x8060;ctx.n=1;ctx.c=1;ctx.fpsr=0x8000001
                    if hosted:ctx.host_mem=C.addressof(host)
                    return ctx

                for version,callback,hosted,result in ((0,None,True,0),(2,provider,True,0),
                                                       (1,provider,False,1),(1,None,True,0)):
                    self.assertEqual(setup(version,C.cast(callback,C.c_void_p)),result)
                    c=state(hosted=hosted)
                    lib.recomp_image_run_slice(C.byref(c))
                    self.assertEqual((c.pc,c.halted,c.x[1],c.x[31]),(BASE,2,12,0x8060))
                self.assertEqual(seen,[])
                self.assertEqual(setup(1,C.cast(provider,C.c_void_p)),1)
                c=state()
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.pc,c.halted,c.x[1],c.x[31],c.n,c.z,c.c,c.v,c.fpsr),
                                 (BASE+4,0,value,0x8060,1,0,1,0,0x8000001))
                c=state(4)
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.pc,c.halted,c.x[31]),(BASE+8,0,0x8060))
                self.assertEqual(seen,[C.addressof(token)]*2)
                c=state()
                host.value=C.addressof(host)  # force provider to reject this context
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.pc,c.halted,c.x[1]),(BASE,2,12))

    def test_production_candidate_refuses_use_until_exact_layout_handshake(self):
        code,_=generate(image([0xd53be021,0xd53be03f,0xd65f03c0]),production_candidate=True)
        self.assertNotIn('kart_aot_experimental_cntpct_v1',code)
        host=r'''
#include "aot_context.h"
#include <assert.h>
extern unsigned recomp_image_features(void);
extern unsigned recomp_image_cntpct_v1(uint32_t,uint32_t,uint32_t);
extern unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
extern unsigned recomp_image_guard_v2(unsigned);
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern void recomp_image_set_base(uint64_t);
extern Block recomp_image_lookup(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t read_code(void* user,uint64_t va,uint32_t size){
    (void)user;assert(size==0);
    if(va==0x10000)return UINT64_C(0x1d53be021);
    if(va==0x10004)return UINT64_C(0x1d53be03f);
    if(va==0x10008)return UINT64_C(0x1d65f03c0);
    return 0;
}
static uint64_t read_ticks(void* user){uint64_t* t=user;return ++*t;}
int main(void){
    assert(recomp_image_features()==35);
    uint64_t lo,end;const uint64_t* base;
    assert(recomp_image_guard_gen_v1(2,&lo,&end,&base));
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_guard_v2(2)==2);
    recomp_image_set_base(0x10000);
    uint64_t ticks=UINT64_C(1)<<50;
    HostMemoryPrefix short_host={.user=&ticks,.load=read_code};
    HostMemoryPairPrefix full_host={.prefix=short_host,.read_cntpct=read_ticks};
    GuestContext c={.pc=0x10000,.chain_budget=2,.host_mem=&short_host,.pending_svc=UINT64_MAX};
    c.x[31]=77;c.x[1]=13;c.n=1;c.fpsr=17;
    assert(!recomp_image_cntpct_v1(2,48,56));
    assert(!recomp_image_cntpct_v1(1,40,56));
    assert(!recomp_image_cntpct_v1(1,48,48));
    assert(!recomp_image_lookup(c.pc));
    recomp_image_run_slice(&c);
    assert(c.halted==2&&c.pc==0x10000&&c.x[1]==13&&c.chain_budget==2);
    assert(recomp_image_cntpct_v1(1,48,56));
    Block entry=recomp_image_lookup(c.pc);assert(entry);
    c.host_mem=&full_host;c.halted=0;
    recomp_image_run_slice(&c);
    assert(!c.halted&&c.pc==0x10008&&c.chain_budget==0&&c.x[31]==77&&
           c.x[1]==(UINT64_C(1)<<50)+1&&ticks==(UINT64_C(1)<<50)+2&&c.n==1&&c.fpsr==17);
    full_host.read_cntpct=0;c.pc=0x10000;c.chain_budget=1;c.x[1]=13;
    recomp_image_run_slice(&c);assert(c.halted==2&&c.pc==0x10000&&c.x[1]==13);
    c.halted=0;c.chain_budget=2;c.host_mem=&short_host;
    assert(!recomp_image_cntpct_v1(0,48,56));
    entry(&c);assert(c.halted==2&&c.chain_budget==2&&c.x[1]==13);
}
'''
        for cc in CCS:
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                (p/'image.c').write_text(code)
                (p/'host.c').write_text(host)
                (p/'aot_context.h').write_bytes(Path(__file__).with_name('aot_context.h').read_bytes())
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                str(p/'image.c'),str(p/'host.c'),'-o',str(p/'fixture')],check=True)
                subprocess.run([str(p/'fixture')],check=True)

    def test_bundle_binds_counter_and_shares_epoch_with_guest_tick_svc(self):
        # MRS X1; SVC GetSystemTick; MRS X2; SVC ExitProcess.
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            words=(0x14000002,0x1000,0xd53be021,0xd40003c1,0xd53be022,0xd40000e1,0xd65f03c0)
            (exefs/'main').write_bytes(fixture(words))
            build(exefs,root/'bundle')
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            c=b.context(budget=20)
            self.assertEqual(b.process(c,quantum=1),1)
            self.assertLessEqual(c.x[1],c.x[0])
            self.assertLessEqual(c.x[0],c.x[2])
            self.assertLess(c.x[2],19_200_000*10)
            self.assertFalse(c.host_mem)
            (root/'old.c').write_text('int unused(void){return 0;}')
            subprocess.run([CCS[0],'-shared','-fPIC',str(root/'old.c'),'-o',str(root/'old.so')],check=True)
            with self.assertRaisesRegex(ImageError,'runner lacks CNTPCT v1 support'):
                Bundle(exefs,root/'bundle',root/'old.so')
