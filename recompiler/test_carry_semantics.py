# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent signed/unsigned integer oracle for generated A64 carry arithmetic."""
import ctypes as C
import itertools
import random
import shutil
import tempfile
import unittest
from pathlib import Path

from emit_c import generate
from test_emit_c import Context, image
from test_native_performance import compile_source


class CarrySemanticsTests(unittest.TestCase):
    def test_adc_sbc_nzcv_and_register_aliases(self):
        forms, words = [], []
        # XZR/WZR is not SP in this encoding, including flag-only destinations.
        aliases = ((0, 1, 2), (1, 1, 2), (2, 1, 2), (0, 1, 1),
                   (31, 1, 2), (0, 31, 2), (0, 1, 31), (31, 31, 31))
        for width, sub, flags, regs in itertools.product(
                (32, 64), (False, True), (False, True), aliases):
            rd, rn, rm = regs
            word = (0x1a000000 | ((width == 64) << 31) | (sub << 30)
                    | (flags << 29) | (rm << 16) | (rn << 5) | rd)
            forms.append((len(words) * 4, width, sub, flags, rd, rn, rm))
            words.extend((word, 0xd65f03c0))
        code, _ = generate(image(words), roots=[f[0] for f in forms])
        compilers = [cc for cc in ('gcc', 'clang') if shutil.which(cc)]
        self.assertTrue(compilers, 'native compiler required')
        for cc in compilers:
            with self.subTest(cc=cc), tempfile.TemporaryDirectory() as tmp:
                lib = compile_source(Path(tmp), cc, code, 'carry.so')
                lib.recomp_image_set_base(0x10000)
                for off, width, sub, flags, rd, rn, rm in forms:
                    mod = 1 << width
                    sign = mod >> 1
                    mask = mod - 1
                    edge = (0, 1, 2, sign - 1, sign, sign + 1, mask - 1, mask)
                    rng = random.Random(0xA6411 + off)
                    pairs = list(itertools.product(edge, repeat=2))
                    pairs += [(rng.getrandbits(width), rng.getrandbits(width))
                              for _ in range(32)]
                    for (a, b), cin in itertools.product(pairs, (0, 1)):
                        c = Context()
                        c.pc = 0x10000 + off
                        c.chain_budget = 1
                        c.pending_svc = (1 << 64) - 1
                        c.n, c.z, c.c, c.v = 1, 0, cin, 1
                        c.fpcr, c.fpsr = 0x400000, 0x8000010
                        for k in range(32):
                            c.x[k] = 0xFEDCBA9800000000 | k
                        if rn != 31:
                            c.x[rn] = a | (0xABCDEF0000000000 if width == 32 else 0)
                        if rm != 31:
                            c.x[rm] = b | (0x1234567800000000 if width == 32 else 0)
                        lhs = 0 if rn == 31 else c.x[rn] & mask
                        rhs = 0 if rm == 31 else c.x[rm] & mask
                        sl = lhs - mod if lhs >= sign else lhs
                        sr = rhs - mod if rhs >= sign else rhs
                        if sub:
                            unsigned = lhs - rhs - (1 - cin)
                            signed = sl - sr - (1 - cin)
                            carry = int(unsigned >= 0)
                        else:
                            unsigned = lhs + rhs + cin
                            signed = sl + sr + cin
                            carry = int(unsigned >= mod)
                        value = unsigned % mod
                        want = Context.from_buffer_copy(bytes(c))
                        want.pc += 4
                        want.chain_budget = 0
                        if rd != 31:
                            want.x[rd] = value
                        if flags:
                            want.n, want.z, want.c, want.v = (
                                int(value >= sign), int(value == 0), carry,
                                int(not -sign <= signed < sign))
                        lib.recomp_image_run_slice(C.byref(c))
                        self.assertEqual(bytes(c), bytes(want),
                                         (cc, width, sub, flags, rd, rn, rm,
                                          hex(lhs), hex(rhs), cin))


if __name__ == '__main__':
    unittest.main()
