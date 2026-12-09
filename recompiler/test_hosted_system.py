# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import tempfile
import unittest
from emit_c import generate
from flow_decode import decode_for_cfg, HOSTED_SYSTEM_OPS
from inspect_image import ImageError
from run_bundle import Bundle, compile_runner
from build_bundle import build
from test_emit_c import Context,image
from test_narrow_prefetch import BASE,CCS,MASK,compiled
from test_process import fixture

PROFILE=dict(guest_cpu='cortex-a57',hosted_system=True)
OPS=(0xd5033f9f,0xd5033b9f,0xd5033fdf,0xd50b7e21,0xd50b7b21,0xd50b7521)

class HostedSystemTests(unittest.TestCase):
    def test_explicit_model_and_terminal_fault(self):
        for word,op in zip(OPS,HOSTED_SYSTEM_OPS):
            self.assertEqual(decode_for_cfg(word,0).op,'UNSUPPORTED')
            self.assertEqual(decode_for_cfg(word,0,**PROFILE).op,op)
        for word in (0,0xffff,0x01000000,0x06000000,0xffffffff):
            d=decode_for_cfg(word,0,**PROFILE)
            self.assertEqual((d.op,d.flow),('HOSTED_UNDEFINED','fault'))
        with self.assertRaises(ImageError):generate(image([OPS[0]]),hosted_system=True)
        with self.assertRaises(ImageError):generate(image([OPS[0]]),production_candidate=True,**PROFILE)
        _,g=generate(image([0,0xd65f03c0]),**PROFILE)
        self.assertEqual([i['pc'] for i in g['instructions']],[0])
        self.assertFalse(g['complete'])

    @unittest.skipUnless(CCS,'requires C compiler')
    def test_negotiated_callback_and_fault_preserve_state(self):
        code,_=generate(image([*OPS,0,0xd65f03c0]),**PROFILE,full_text_candidates=True)
        for cc in CCS:
            with self.subTest(compiler=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compiled(tmp,cc,code)
                setup=lib.kart_aot_experimental_system_v1
                setup.argtypes=[C.c_uint,C.c_void_p];setup.restype=C.c_uint
                token=C.c_uint64(12);host=C.c_void_p(C.addressof(token));events=[]
                @C.CFUNCTYPE(C.c_uint,C.c_void_p,C.c_uint,C.c_uint64)
                def callback(user,op,addr):
                    events.append((user,op,addr));return int(addr!=123)
                def state(pc=BASE,addr=456,budget=7):
                    c=Context();c.pc=pc;c.chain_budget=budget;c.pending_svc=MASK
                    c.host_mem=C.addressof(host);c.x[1]=addr;c.x[31]=17;c.n=1;c.c=1;c.fpsr=33
                    return c
                c=state();lib.recomp_image_run_slice(C.byref(c));self.assertEqual((c.halted,c.pc),(2,BASE))
                self.assertFalse(setup(2,C.cast(callback,C.c_void_p)))
                self.assertTrue(setup(1,C.cast(callback,C.c_void_p)))
                c=state();lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.halted,c.pc,c.chain_budget,c.x[1],c.x[31],c.n,c.c,c.fpsr),(3,BASE+24,0,456,17,1,1,33))
                self.assertEqual(events,[(C.addressof(token),op,0 if op<4 else 456) for op in range(1,7)])
                c=state(BASE+12,123);lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.halted,c.pc,c.x[1]),(2,BASE+12,123))

    def test_experimental_runner_ordinary_memory_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            # branch past NSO metadata to system sequence; the metadata is
            # a separately rooted terminal only if explicitly entered.
            words=[0x14000002,0,*OPS,0,0xd65f03c0]
            (exefs/'main').write_bytes(fixture(words))
            out=root/'bundle';m=build(exefs,out,**PROFILE)
            self.assertTrue(m['hosted_system']);self.assertFalse(m['engine_compatible'])
            runner=root/'runner.so';compile_runner(runner);b=Bundle(exefs,out,runner)
            start=b.maps[0].bias
            for run in (b.run,b.process):
                c=b.context();c.x[1]=start+8
                self.assertEqual(run(c),10)
                self.assertEqual((c.halted,c.pc),(3,start+32))
                c=b.context();c.x[1]=0
                self.assertEqual(run(c),3)
                self.assertEqual((c.halted,c.pc),(2,start+20))
            # The runtime must reject writable native text at setup.
            b.regions[0].permissions=3
            c=b.context();c.x[1]=start+8
            self.assertEqual(b.run(c),5)

if __name__=='__main__':unittest.main()
