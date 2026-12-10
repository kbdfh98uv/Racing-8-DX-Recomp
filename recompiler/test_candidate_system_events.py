# SPDX-License-Identifier: GPL-3.0-or-later
"""SE1 native event transport; not Horizon delivery or engine certification."""
import ctypes as C
import shutil
import tempfile
import unittest
from pathlib import Path
from emit_c import generate,CANDIDATE_SYSTEM_EVENTS1
from inspect_image import ImageError
from test_emit_c import Context,image,U64
from test_native_performance import compile_source

OPS=(0xd5033f9f,0xd5033b9f,0xd5033fdf,0xd50b7e21,0xd50b7b21,0xd50b7521)
WORDS=(*OPS,0,0xd65f03c0)
PROFILE=dict(production_candidate=True,guest_cpu='cortex-a57',
             candidate_system_events=True,full_text_candidates=True)
CALLBACK=C.CFUNCTYPE(C.c_uint,C.c_void_p,C.c_uint,U64,C.c_uint32,U64)
LOAD=C.CFUNCTYPE(U64,C.c_void_p,U64,C.c_uint32)

class CandidateSystemEventsTests(unittest.TestCase):
    def test_explicit_opt_in_and_precise_events(self):
        with self.assertRaises(ImageError):generate(image(WORDS),production_candidate=True)
        with self.assertRaises(ImageError):generate(image(WORDS),candidate_system_events=True)
        with self.assertRaises(ImageError):generate(image(WORDS),production_candidate=True,candidate_system_events=True)
        code,g=generate(image(WORDS),**PROFILE,local_chains=True)
        self.assertEqual(g['candidate_required_features'],3|CANDIDATE_SYSTEM_EVENTS1)
        self.assertEqual(code,generate(image(WORDS),**PROFILE,local_chains=True)[0])
        self.assertNotIn('kart_aot_experimental_system_v1',code)
        for cc in ('gcc','clang'):
            if not shutil.which(cc):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'events.so')
                base=0x10000;lib.recomp_image_set_base(base)
                guard=lib.recomp_image_guard_gen_v1
                guard.argtypes=[C.c_uint32,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.POINTER(U64))]
                guard.restype=C.POINTER(C.c_uint32)
                lo,end=U64(),U64();reported=C.POINTER(U64)()
                generation=guard(2,C.byref(lo),C.byref(end),C.byref(reported))
                self.assertTrue(generation)
                fm=lib.recomp_image_fastmem_v1
                fm.argtypes=[C.c_uint32,C.c_uint32,U64,C.c_uint32,C.c_uint32]
                self.assertTrue(fm(12,5,(1<<64)-4,872,880))
                self.assertEqual(lib.recomp_image_guard_v2(2),2)
                self.assertFalse(lib.recomp_image_lookup(base))
                setup=lib.recomp_image_system_events_v1
                setup.argtypes=[C.c_uint,C.c_void_p];setup.restype=C.c_uint
                events=[];reads=[];result=[1]
                @CALLBACK
                def event(user,op,pc,word,addr):
                    events.append((user,op,pc,word,addr))
                    return result[0] if op!=7 else (2 if result[0]==1 else result[0])
                @LOAD
                def load(user,va,size):
                    reads.append((va,size))
                    if size or not base<=va<base+4*len(WORDS) or va&3:return 0
                    return (1<<32)|WORDS[(va-base)//4]
                class Host(C.Structure):
                    _fields_=[('user',C.c_void_p),('load',LOAD)]
                host=Host(0x1234,load)
                def ctx(pc=base,budget=7):
                    c=Context();c.pc=pc;c.chain_budget=budget;c.pending_svc=(1<<64)-1
                    c.host_mem=C.addressof(host);c.x[1]=0x3456;c.x[31]=0x9876
                    c.n=1;c.c=1;c.fpsr=33;return c
                c=ctx();lib.recomp_image_run_slice(C.byref(c))
                self.assertEqual((c.halted,c.pc,c.chain_budget),(2,base,7))
                self.assertFalse(events)
                self.assertTrue(setup(1,C.cast(event,C.c_void_p)))
                retained=lib.recomp_image_lookup(base);self.assertTrue(retained)
                c=ctx();lib.recomp_image_run_slice(C.byref(c))
                expected=ctx(base+24,0);expected.halted=5
                self.assertEqual(bytes(c),bytes(expected))
                self.assertEqual(events,[(0x1234,i,base+4*(i-1),WORDS[i-1],0x3456 if 4<=i<=6 else 0)
                                         for i in range(1,8)])
                self.assertEqual(reads,[(base+4*i,0) for i in range(7)])
                # A refused or exceptional cache operation parks the original PC.
                for response,halt in ((0,2),(2,5),(3,2)):
                    result[0]=response;c=ctx(base+12,1);lib.recomp_image_run_slice(C.byref(c))
                    expected=ctx(base+12,0);expected.halted=halt
                    self.assertEqual(bytes(c),bytes(expected))
                self.assertFalse(setup(2,C.cast(event,C.c_void_p)))
                self.assertFalse(lib.recomp_image_lookup(base))
                c=ctx();C.CFUNCTYPE(None,C.POINTER(Context))(retained)(C.byref(c))
                self.assertEqual((c.halted,c.pc,c.chain_budget),(2,base,7))

    def test_undefined_cannot_retire_even_with_erroneous_host_success(self):
        code,_=generate(image([0]),**PROFILE)
        # The native helper explicitly rejects success on operation 7.
        self.assertIn('aot_candidate_event(c,candidate_event_host,7,UINT32_C(0),0)',code)
        self.assertNotIn('c->halted=3;return;',code)

if __name__=='__main__':unittest.main()
