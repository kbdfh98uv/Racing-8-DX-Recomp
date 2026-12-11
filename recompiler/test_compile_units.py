# SPDX-License-Identifier: GPL-3.0-or-later
import ctypes as C
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Event, Lock
import unittest
from unittest.mock import patch
from compile_units import _compile_pending,compile_split,split,MIN_UNIT
from emit_c import generate
from inspect_image import ImageError
from native_entry_map import entry_map,verify_lookup
from run_bundle import bind,validate_layout
from test_emit_c import Context,image

FLAGS=['-std=c11','-O2','-march=x86-64','-fno-fast-math','-ffp-contract=off','-shared','-fPIC','-fvisibility=hidden']

class CompileUnitsTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'),'requires C compiler')
    def test_multiple_units_share_base_and_preserve_actual_dispatch(self):
        # Each B creates an independent native region. The chain repeatedly
        # crosses C translation units; no caller-facing ABI changes.
        words=[0x91000421,0x14000001]*160;words[-1]=0xd65f03c0
        im=image(words);source,g=generate(im,full_text_candidates=True)
        record=entry_map(im,g);seg=im.segments[0]
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=root/'image.c';c.write_text(source)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),root/'aot_context.h')
            for cc in ('gcc','clang'):
                if not shutil.which(cc):continue
                so=root/(cc+'.so')
                count=compile_split(c,so,cc,FLAGS,MIN_UNIT,2)
                self.assertGreater(count,1)
                lib=C.CDLL(str(so));validate_layout(lib)
                for bias in (0x10000,0x100000000):
                    bind(lib,'recomp_image_set_base',None,[C.c_uint64])(bias)
                    lookup=bind(lib,'recomp_image_lookup',C.c_void_p,[C.c_uint64])
                    self.assertEqual(verify_lookup(im,record,len(words),bias,lookup)['supported'],len(words))
                    buf=C.create_string_buffer(seg.data)
                    self.assertTrue(bind(lib,'kart_aot_experimental_verify_v1',C.c_uint,[C.c_void_p,C.c_uint64,C.c_uint64])(buf,0,len(seg.data)))
                    ctx=Context();ctx.pc=bias;ctx.x[30]=bias+4*len(words);ctx.chain_budget=len(words);ctx.pending_svc=(1<<64)-1
                    bind(lib,'recomp_image_run_slice',None,[C.c_void_p])(C.byref(ctx))
                    self.assertEqual((ctx.pc,ctx.x[1],ctx.chain_budget,ctx.halted),(bias+4*len(words),160,0,0))
                if shutil.which('nm'):
                    syms=subprocess.check_output(['nm','-D','--defined-only',str(so)],text=True)
                    self.assertNotIn(' blk_',syms);self.assertNotIn(' load_bias',syms);self.assertNotIn(' entry_functions',syms)

    @unittest.skipUnless(shutil.which('cc'),'requires C compiler')
    def test_relative_entries_preserve_lookup_and_remove_table_dynamic_relocations(self):
        words=[0x91000421,0x14000001]*160;words[-1]=0xd65f03c0
        im=image(words);source,g=generate(im,full_text_candidates=True);record=entry_map(im,g)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=root/'image.c';c.write_text(source)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),root/'aot_context.h')
            for cc in ('gcc','clang'):
                if not shutil.which(cc):continue
                paths=[root/f'{cc}-{relative}.so' for relative in (False,True)]
                for relative,so in zip((False,True),paths):
                    count=compile_split(c,so,cc,FLAGS,MIN_UNIT,2,relative_entries=relative)
                    self.assertGreater(count,1)
                    lib=C.CDLL(str(so));validate_layout(lib)
                    for bias in (0x10000,0x100000000):
                        bind(lib,'recomp_image_set_base',None,[C.c_uint64])(bias)
                        lookup=bind(lib,'recomp_image_lookup',C.c_void_p,[C.c_uint64])
                        verify_lookup(im,record,len(words),bias,lookup)
                        ctx=Context();ctx.pc=bias;ctx.x[30]=bias+4*len(words);ctx.chain_budget=len(words);ctx.pending_svc=(1<<64)-1
                        bind(lib,'recomp_image_run_slice',None,[C.c_void_p])(C.byref(ctx))
                        self.assertEqual((ctx.pc,ctx.x[1],ctx.chain_budget,ctx.halted),(bias+4*len(words),160,0,0))
                    if shutil.which('nm'):
                        syms=subprocess.check_output(['nm','-D','--defined-only',str(so)],text=True)
                        self.assertNotIn(' entry_offsets',syms)
                if shutil.which('readelf'):
                    def relative_count(path):
                        return subprocess.check_output(['readelf','-rW',str(path)],text=True).count('R_X86_64_RELATIVE')
                    self.assertEqual(relative_count(paths[0])-relative_count(paths[1]),len(words))

    @unittest.skipUnless(shutil.which('cc'),'requires C compiler')
    def test_native_split_is_reproducible_across_paths_and_workers(self):
        words=[0x91000421,0x14000001]*160;words[-1]=0xd65f03c0
        code,_=generate(image(words),full_text_candidates=True)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for cc in ('gcc','clang'):
                if not shutil.which(cc):continue
                with self.subTest(cc=cc):
                    results=[]
                    for jobs in (1,2):
                        dest=root/f'{cc}-{jobs}';dest.mkdir()
                        source=dest/'image.c';source.write_text(code)
                        shutil.copyfile(Path(__file__).with_name('aot_context.h'),dest/'aot_context.h')
                        output=dest/'image.so'
                        count=compile_split(source,output,cc,FLAGS,MIN_UNIT,jobs,relative_entries=True)
                        self.assertGreater(count,1)
                        import hashlib
                        results.append((count,hashlib.sha256(output.read_bytes()).hexdigest()))
                    self.assertEqual(results[0],results[1])

    @unittest.skipUnless(shutil.which('gcc'),'requires GCC')
    def test_link_retains_objects_but_not_consumed_temporary_sources(self):
        words=[0x91000421,0x14000001]*160;words[-1]=0xd65f03c0
        code,_=generate(image(words),full_text_candidates=True)
        real_run=subprocess.run
        checked=[]
        def observe(args, *, cwd, **kwargs):
            if '@objects.rsp' in args:
                names=(cwd/'objects.rsp').read_text().splitlines()
                self.assertGreater(len(names),3)
                self.assertTrue(all((cwd/f).is_file() for f in names))
                self.assertFalse(list(cwd.glob('*.c')))
                self.assertFalse(list(cwd.glob('*.S')))
                checked.append(True)
            return real_run(args,cwd=cwd,**kwargs)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'image.c';source.write_text(code)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),root/'aot_context.h')
            native=root/'image.so'
            with patch('compile_units.subprocess.run',side_effect=observe):
                compile_split(source,native,'gcc',FLAGS,MIN_UNIT,2,relative_entries=True)
            self.assertEqual(checked,[True])
            validate_layout(C.CDLL(str(native)))
            self.assertEqual(source.read_text(),code)

    def test_scheduler_is_bounded_and_does_not_wait_for_slow_first_unit(self):
        started_third=Event()
        lock=Lock()
        submitted=0
        completed=[]
        def items():
            nonlocal submitted
            for unit in range(30):
                with lock:
                    self.assertLess(submitted-len(completed),2)
                    submitted+=1
                yield unit
        def work(unit):
            if unit==0:
                self.assertTrue(started_third.wait(5))
            elif unit==2:
                started_third.set()
            with lock:
                completed.append(unit)
        _compile_pending(work,items(),2)
        self.assertEqual(sorted(completed),list(range(30)))

    def test_scheduler_stops_submitting_when_a_compile_fails(self):
        for jobs in (1,3):
            with self.subTest(jobs=jobs):
                attempted=[]
                def items():
                    for unit in range(100):
                        attempted.append(unit)
                        yield unit
                def fail(unit):
                    raise subprocess.CalledProcessError(1,['cc',str(unit)])
                with self.assertRaises(subprocess.CalledProcessError):
                    _compile_pending(fail,items(),jobs)
                self.assertEqual(attempted,list(range(jobs)))

    def test_sparse_and_malformed_tables_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);c=root/'image.c';c.write_text(generate(image([0xd65f03c0]))[0])
            with self.assertRaisesRegex(ImageError,'requires compact run tables'):split(c,root,MIN_UNIT)
            code,_=generate(image([0xd503201f]*15+[0xd65f03c0]))
            code=code.replace('    blk_0000000000000000,\n','',1);c.write_text(code)
            with self.assertRaisesRegex(ImageError,'pointer table count mismatch'):split(c,root,MIN_UNIT)

    def test_streaming_table_checks_reject_excess_and_wide_words(self):
        code,_=generate(image([0xd503201f]*15+[0xd65f03c0]))
        ptr='    blk_0000000000000000,\n'
        word='    UINT32_C(3573751839),\n'
        cases=((ptr, ptr*2, 'pointer table count mismatch'),
               (word, word*2, 'word table count mismatch'),
               (word, '    UINT32_C(4294967296),\n', 'invalid word table row'))
        for old,new,error in cases:
            for relative in (False,True):
                with self.subTest(error=error,relative=relative), tempfile.TemporaryDirectory() as td:
                    root=Path(td)
                    src=root/'image.c'
                    self.assertIn(old,code)
                    src.write_text(code.replace(old,new,1))
                    with self.assertRaisesRegex(ImageError,error):
                        split(src,root,MIN_UNIT,relative_entries=relative)

if __name__=='__main__':unittest.main()
