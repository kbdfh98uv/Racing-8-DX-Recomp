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
        with self.assertRaisesRegex(ImageError,'CNTPCT .* no production binding'):
            generate(im,production_candidate=True)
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
