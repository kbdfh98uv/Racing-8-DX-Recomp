# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import subprocess
import tempfile
import unittest

from audit_exefs import audit
from build_bundle import build
from cfg import coverage_summary, discover
from emit_c import generate
from flow_decode import decode_for_cfg
from inspect_image import ImageError
from run_bundle import Bundle, compile_runner
from test_emit_c import Context, image
from test_narrow_prefetch import BASE, CCS, MASK, compiled
from test_process import fixture

PROFILE = 'cortex-a57'
EXPECTED = 0x8444c004


class GuestCtrTests(unittest.TestCase):
    def test_default_and_candidate_remain_fail_closed(self):
        for rt in range(32):
            word = 0xd53b0020 | rt
            default = decode_for_cfg(word,0)
            scoped = decode_for_cfg(word,0,guest_cpu=PROFILE)
            self.assertEqual((default.op,default.operands['encoding_class']),
                             ('UNSUPPORTED','MRS_CTR_EL0'))
            self.assertEqual((scoped.op,scoped.operands,scoped.flow),('MRS_CTR_EL0',{'rt':rt},'next'))
        im=image([0xd53b0025,0xd65f03c0])
        self.assertEqual(coverage_summary(im,discover(im))['recognized_unlowered_slots'],1)
        self.assertEqual(coverage_summary(im,discover(im,guest_cpu=PROFILE))['recognized_unlowered_slots'],0)
        with self.assertRaisesRegex(ImageError,'unsupported reachable'):generate(im)
        with self.assertRaisesRegex(ImageError,'unsupported reachable'):
            generate(im,production_candidate=True)
        ordinary,graph=generate(image([0xd65f03c0]),production_candidate=True,guest_cpu=PROFILE)
        self.assertNotIn('recomp_image_guest_ctr_v1',ordinary)
        self.assertEqual(graph['candidate_required_features'],3)
        _,graph=generate(image([0xd53b0025,0xd53be020,0xd65f03c0]),
                         production_candidate=True,guest_cpu=PROFILE)
        self.assertEqual(graph['candidate_required_features'],99)
        with self.assertRaisesRegex(ImageError,'unknown guest CPU'):generate(im,guest_cpu='host')
        for word in (0xd51b0020,0xd53b0040,0xd5033f9f,0xd5033b9f,0xd5033fdf,
                     0xd50b7e20,0xd50b7b20,0xd50b7520):
            self.assertEqual(decode_for_cfg(word,0,guest_cpu=PROFILE).op,'UNSUPPORTED')

    @unittest.skipUnless(CCS,'requires a C compiler')
    def test_generated_cache_type_is_guest_value_and_xzr_is_ignored(self):
        code,_=generate(image([0xd53b0025,0xd53b003f,0xd65f03c0]),guest_cpu=PROFILE)
        for cc in CCS:
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                c=Context();c.pc=BASE;c.chain_budget=2;c.pending_svc=MASK
                c.x[5]=MASK;c.x[31]=0x8000;c.n=c.c=1;c.fpsr=0x81
                lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.pc,c.halted,c.chain_budget,c.x[5],c.x[31]),
                                 (BASE+8,0,0,EXPECTED,0x8000))
                self.assertEqual((c.n,c.z,c.c,c.v,c.fpsr),(1,0,1,0,0x81))
                self.assertFalse(c.host_mem)

    @unittest.skipUnless(CCS,'requires a C compiler')
    def test_candidate_requires_exact_cache_type_and_revokes_existing_entries(self):
        code,graph=generate(image([0xd53b0025,0xd53b003f,0xd65f03c0]),
                            production_candidate=True,guest_cpu=PROFILE)
        self.assertEqual(graph['candidate_required_features'],67)
        host=r'''
#include "aot_context.h"
#include <assert.h>
extern unsigned recomp_image_features(void);
extern unsigned recomp_image_guest_ctr_v1(uint32_t,uint64_t);
extern unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
extern unsigned recomp_image_guard_v2(unsigned);
extern uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
extern void recomp_image_set_base(uint64_t);
extern Block recomp_image_lookup(uint64_t);
extern void recomp_image_run_slice(void*);
static uint64_t read_code(void* user,uint64_t va,uint32_t size) {
    (void)user;assert(size==0);
    if(va==0x10000)return UINT64_C(0x1d53b0025);
    if(va==0x10004)return UINT64_C(0x1d53b003f);
    if(va==0x10008)return UINT64_C(0x1d65f03c0);
    return 0;
}
int main(void) {
    assert(recomp_image_features()==67);
    uint64_t lo,end;const uint64_t* base;
    assert(recomp_image_guard_gen_v1(2,&lo,&end,&base));
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_guard_v2(2)==2);
    recomp_image_set_base(0x10000);
    HostMemoryPrefix h={.load=read_code};
    GuestContext c={.pc=0x10000,.chain_budget=2,.host_mem=&h,.pending_svc=UINT64_MAX};
    c.x[31]=77;c.x[5]=13;c.n=1;c.fpsr=17;
    assert(!recomp_image_lookup(c.pc));
    assert(!recomp_image_guest_ctr_v1(2,UINT64_C(0x8444c004)));
    assert(!recomp_image_guest_ctr_v1(1,UINT64_C(0x18444c004)));
    recomp_image_run_slice(&c);
    assert(c.halted==2&&c.pc==0x10000&&c.x[5]==13&&c.chain_budget==2);
    assert(recomp_image_guest_ctr_v1(1,UINT64_C(0x8444c004)));
    Block entry=recomp_image_lookup(c.pc);assert(entry);
    c.halted=0;recomp_image_run_slice(&c);
    assert(!c.halted&&c.pc==0x10008&&c.chain_budget==0&&c.x[31]==77&&
           c.x[5]==UINT64_C(0x8444c004)&&c.n==1&&c.fpsr==17);
    assert(!recomp_image_guest_ctr_v1(1,0));
    c.pc=0x10000;c.chain_budget=2;
    assert(!recomp_image_lookup(c.pc));
    entry(&c);
    assert(c.halted==2&&c.pc==0x10000&&c.chain_budget==2);
}
'''
        for cc in CCS:
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp);(p/'image.c').write_text(code);(p/'host.c').write_text(host)
                subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                                '-I',str(Path(__file__).resolve().parent),
                                str(p/'image.c'),str(p/'host.c'),'-o',str(p/'fixture')],check=True)
                subprocess.run([str(p/'fixture')],check=True)

    @unittest.skipUnless(CCS,'requires a C compiler')
    def test_audited_profile_can_run_an_experimental_nso(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture((0x14000002,0x1000,0xd53b0020,0xd65f03c0)))
            self.assertEqual(audit(exefs)['modules_blocked'],1)
            report=audit(exefs,guest_cpu=PROFILE)
            self.assertEqual((report['guest_cpu'],report['modules_blocked'],report['coverage_complete']),
                             (PROFILE,0,False))
            manifests=build(exefs,root/'bundle',guest_cpu=PROFILE)
            self.assertEqual(manifests['guest_cpu'],PROFILE)
            self.assertFalse(manifests['engine_compatible'])
            compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            c=b.context(budget=10)
            self.assertEqual((b.run(c),c.x[0]),(1,EXPECTED))
            candidate=build(exefs,root/'candidate',guest_cpu=PROFILE,
                            candidate=('dev-abi6','4.0.1',('main',)))
            self.assertEqual(candidate['required_features'],67)
            self.assertFalse(candidate['engine_compatible'])
