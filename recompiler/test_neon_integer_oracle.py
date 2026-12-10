# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent reference for exact title SIMD saturation, shifts, min/max and compares."""
import argparse
from collections import Counter
import ctypes as C
import json
from pathlib import Path
import random
import shutil
import struct
import tempfile
import unittest
from build_bundle import read_module
from inspect_image import parse, require
from emit_c import generate
from test_emit_c import Context, image
from test_native_performance import compile_source

OPS = {0x0e200c00:'SQADD', 0x2e200c00:'UQADD', 0x0e202c00:'SQSUB', 0x2e202c00:'UQSUB',
       0x0e204400:'SSHL', 0x2e204400:'USHL', 0x0e206400:'SMAX', 0x0e206c00:'SMIN',
       0x2e206400:'UMAX', 0x2e206c00:'UMIN', 0x2e208c00:'CMEQ', 0x0e203400:'CMGT',
       0x0e203c00:'CMGE', 0x2e203400:'CMHI', 0x2e203c00:'CMHS', 0x0e208c00:'CMTST'}


def form(word):
    op = OPS.get(word & 0xbf20fc00)
    if not op:
        return None
    lane, total = 1 << ((word >> 22) & 3), 8 << ((word >> 30) & 1)
    if lane == 8 and (total == 8 or op in ('SMAX','SMIN','UMAX','UMIN')):
        return None
    return op, lane, total, word & 31, (word >> 5) & 31, (word >> 16) & 31


def inventory(directory):
    words, counts = set(), Counter()
    for name in ('rtld','main','subsdk0','sdk'):
        im = parse(read_module(directory/name))
        require(im.kind == 'NSO0', 'expected four original NSOs')
        for seg in im.segments:
            if 'x' not in seg.flags:
                continue
            for w, in struct.iter_unpack('<I', seg.data):
                f = form(w)
                if f:
                    words.add(w)
                    counts[f[0]] += 1
    return words, counts


def expected_lane(op, a, b, bits):
    mod, sign = 1 << bits, 1 << (bits-1)
    sa, sb = a-(mod if a >= sign else 0), b-(mod if b >= sign else 0)
    saturated = False
    if op in ('SQADD','UQADD','SQSUB','UQSUB'):
        signed = op.startswith('S')
        x, y = (sa,sb) if signed else (a,b)
        v = x+y if op.endswith('ADD') else x-y
        lo, hi = (-sign, sign-1) if signed else (0, mod-1)
        saturated = not lo <= v <= hi
        v = max(lo,min(hi,v))
    elif op in ('SSHL','USHL'):
        shift = (b&127)-(b&128)
        v = a << shift if shift >= 0 else (sa if op == 'SSHL' else a) >> -shift
    elif op in ('SMAX','SMIN','UMAX','UMIN'):
        x,y = (sa,sb) if op.startswith('S') else (a,b)
        v = max(x,y) if op.endswith('MAX') else min(x,y)
    else:
        pred = {'CMEQ':a==b,'CMGT':sa>sb,'CMGE':sa>=sb,
                'CMHI':a>b,'CMHS':a>=b,'CMTST':bool(a&b)}[op]
        v = mod-1 if pred else 0
    return v % mod, saturated


def exercise(words):
    words = sorted(set(words))
    require(bool(words), 'no matching integer SIMD forms')
    code,_ = generate(image([v for w in words for v in (w,0xd65f03c0)]),
                      roots=list(range(0,8*len(words),8)))
    compilers = [cc for cc in ('gcc','clang') if shutil.which(cc)]
    require(bool(compilers), 'native compiler required')
    counts = {}
    for cc in compilers:
        for scalar in (False,True):
            count = 0
            with tempfile.TemporaryDirectory() as tmp:
                lib = compile_source(Path(tmp),cc,code,'simd.so',
                                     flags=('-DKART_AOT_SCALAR_VECTOR',) if scalar else ())
                lib.recomp_image_set_base(0x10000)
                for i,w in enumerate(words):
                    op,n,total,rd,rn,rm = form(w)
                    bits = 8*n; mask = (1<<bits)-1; sign = 1<<(bits-1)
                    edge = (0,1,sign-1,sign,sign+1,mask, bits-1,bits,127,128,255)
                    rng = random.Random(0xA6411+i)
                    for k in range(64):
                        c = Context();c.pc=0x10000+8*i;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.n,c.z,c.c,c.v=1,0,1,0;c.fpcr=0x400000;c.fpsr=0x12|((k&1)<<27)
                        for r in range(32):
                            c.x[r]=rng.getrandbits(64)
                            c.vreg[r][:]=(rng.getrandbits(64),rng.getrandbits(64))
                        # Edge values mixed across lanes, including inactive upper lanes.
                        if k<40:
                            for j,r in enumerate((rn,rm)):
                                raw=b''.join((edge[(k+(2*j+1)*l+j)%len(edge)]&mask).to_bytes(n,'little')
                                             for l in range(16//n))
                                c.vreg[r][:]=struct.unpack('<QQ',raw)
                        a=struct.pack('<QQ',*c.vreg[rn]);b=struct.pack('<QQ',*c.vreg[rm])
                        out=bytearray();want=Context.from_buffer_copy(bytes(c))
                        for p in range(0,total,n):
                            v,q=expected_lane(op,int.from_bytes(a[p:p+n],'little'),
                                              int.from_bytes(b[p:p+n],'little'),bits)
                            out.extend(v.to_bytes(n,'little'))
                            if q:want.fpsr|=1<<27
                        want.vreg[rd][:]=struct.unpack('<QQ',out.ljust(16,b'\0'))
                        want.pc+=4;want.chain_budget=0
                        lib.recomp_image_run_slice(C.byref(c))
                        assert bytes(c)==bytes(want),(op,bits,total,rd,rn,rm,k,cc,scalar)
                        count+=1
            counts[f'{cc}-'+('scalar' if scalar else 'sse2')]=count
    return counts


class NeonIntegerOracleTests(unittest.TestCase):
    def test_synthetic_forms(self):
        words = [op | (q<<30) | (sz<<22) | (rm<<16) | (rn<<5) | rd
                 for op in OPS for q in (0,1) for sz in (0,3)
                 for rd,rn,rm in ((0,1,2),(1,1,2),(2,1,2),(3,3,3))]
        self.assertTrue(exercise(w for w in words if form(w)))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exefs',type=Path,required=True)
    args=parser.parse_args();words,counts=inventory(args.exefs)
    print(json.dumps({'forms':len(words),'occurrences':dict(counts),'cases':exercise(words),
                      'scope':'generated integer SIMD state, not complete NEON or production certification'},sort_keys=True))
