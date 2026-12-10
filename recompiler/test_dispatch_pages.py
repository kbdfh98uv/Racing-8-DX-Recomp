# SPDX-License-Identifier: GPL-3.0-or-later
import bisect
import ctypes as C
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

from dispatch_pages import page_windows
from test_emit_c import Context, image
from emit_c import generate


class DispatchPageTests(unittest.TestCase):
    def test_windows_preserve_every_boundary_and_gap(self):
        # Include runs crossing page boundaries and entirely empty pages.
        runs = [(i * 4352 + 4080, i * 30, 30) for i in range(96)]
        first, windows = page_windows(runs, 16)
        starts = [r[0] for r in runs]
        rng = random.Random(73)
        pcs = [rng.randrange(0, starts[-1] + 8192) for _ in range(10000)]
        pcs += [x + d for start, _, n in runs
                for x in (start, start + n * 4) for d in (-4, -1, 0, 1, 4)]
        def lookup(pc, lo, hi):
            at = bisect.bisect_right(starts, pc, lo, hi) - 1
            if at < 0:
                return None
            start, index, n = runs[at]
            off = pc - start
            return index + off // 4 if 0 <= off < 4 * n and off % 4 == 0 else None
        for pc in pcs:
            page = (pc >> 12) - first
            got = lookup(pc, *windows[page]) if 0 <= page < len(windows) else None
            self.assertEqual(got, lookup(pc, 0, len(runs)))

    def test_sparse_and_small_layouts_keep_existing_search(self):
        self.assertIsNone(page_windows([(0, 0, 64)], 12))
        self.assertIsNone(page_windows([(i << 32, i * 8, 8) for i in range(32)], 16))
        self.assertIsNone(page_windows([(i << 20, i * 8, 8) for i in range(32)], 16))

    def test_rolling_windows_match_independent_search_above_4gib(self):
        rng = random.Random(401)
        base = 0x100000000
        for aligned in (False, True):
            starts = [base + 4096*i + (0 if aligned else rng.randrange(0, 4096, 4))
                      for i in range(0, 1024, 3)]
            # The last run spans additional pages, with no further starts.
            runs = [(start, 8*i, 8) for i, start in enumerate(starts)]
            runs[-1] = (*runs[-1][:2], 3000)
            first, windows = page_windows(runs, 16)
            last = (starts[-1] + 4*(runs[-1][2]-1)) >> 12
            self.assertEqual((first, len(windows)), (base >> 12, last-(base >> 12)+1))
            expected = [(max(0, bisect.bisect_right(starts, p << 12)-1),
                         bisect.bisect_left(starts, (p+1) << 12))
                        for p in range(first, last+1)]
            self.assertEqual(windows, expected)

    def test_sparse_rejection_reads_only_endpoints(self):
        class SparseRuns:
            def __len__(self):
                return 350000

            def __getitem__(self, i):
                return {0: (0, 0, 1), -1: (1 << 49, 349999, 1)}[i]

        self.assertIsNone(page_windows(SparseRuns(), 16))

    def test_native_chain_skips_inline_words_and_preserves_budget(self):
        # B +16; three unclassified words; ADD X0,X0,#1; RET.
        words = [0x14000004, 0xffffffff, 0xffffffff, 0xffffffff, 0x91000400, 0xd65f03c0]
        code, graph = generate(image(words), local_chains=True)
        self.assertEqual({i['pc'] for i in graph['instructions']}, {0, 16, 20})
        self.assertEqual(code.count('static void body_'), 1)
        self.assertIn('goto L_10;', code)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            (p / 'image.c').write_text(code)
            shutil.copyfile(Path(__file__).with_name('aot_context.h'), p / 'aot_context.h')
            subprocess.run(['cc', '-std=c11', '-O2', '-shared', '-fPIC',
                            str(p / 'image.c'), '-o', str(p / 'image.so')], check=True)
            lib = C.CDLL(str(p / 'image.so'))
            lib.recomp_image_set_base.argtypes = [C.c_uint64]
            lib.recomp_image_lookup.argtypes = [C.c_uint64]
            lib.recomp_image_lookup.restype = C.c_void_p
            base = 0x10000
            lib.recomp_image_set_base(base)
            block = C.CFUNCTYPE(None, C.POINTER(Context))(lib.recomp_image_lookup(base))
            ctx = Context()
            ctx.pc = base
            ctx.pending_svc = 2**64 - 1
            ctx.x[30] = base + 0x100
            ctx.chain_budget = 1
            block(C.byref(ctx))
            self.assertEqual((ctx.pc, ctx.x[0], ctx.chain_budget), (base + 16, 0, 0))
            self.assertFalse(lib.recomp_image_lookup(base + 4))
            ctx.pc = base
            ctx.chain_budget = 3
            block(C.byref(ctx))
            self.assertEqual((ctx.pc, ctx.x[0], ctx.chain_budget, ctx.halted),
                             (base + 0x100, 1, 0, 0))

    def test_compiled_native_lookup_all_slots_and_holes(self):
        # 128 runs, each 16 reached instructions and one unreachable word.
        # This crosses page boundaries and chooses the run representation.
        words = ([0xd503201f] * 15 + [0xd65f03c0, 0xffffffff]) * 128
        roots = list(range(0, len(words) * 4, 68))
        code, graph = generate(image(words), roots=roots)
        self.assertIn('static const PcPage pc_pages[]', code)
        expected = {i['pc'] for i in graph['instructions']}
        self.assertEqual(len(expected), 128 * 16)
        compiler = shutil.which('cc')
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            target = p / 'image.c'
            with target.open('w', encoding='utf-8', newline='\n') as stream:
                retained, streamed_graph = generate(image(words), roots=roots, source_stream=stream)
            self.assertIsNone(retained)
            self.assertEqual(streamed_graph, graph)
            self.assertEqual(target.read_bytes(), code.encode('utf-8'))
            shutil.copyfile(Path(__file__).with_name('aot_context.h'), p / 'aot_context.h')
            subprocess.run([compiler, '-std=c11', '-O2', '-shared', '-fPIC',
                            str(p / 'image.c'), '-o', str(p / 'image.so')], check=True)
            lib = C.CDLL(str(p / 'image.so'))
            lib.recomp_image_set_base.argtypes = [C.c_uint64]
            lib.recomp_image_lookup.argtypes = [C.c_uint64]
            lib.recomp_image_lookup.restype = C.c_void_p
            base = 0x100000000
            lib.recomp_image_set_base(base)
            for pc in range(-4, len(words) * 4 + 8):
                self.assertEqual(bool(lib.recomp_image_lookup(base + pc)), pc in expected, hex(pc))


if __name__ == '__main__':
    unittest.main()
