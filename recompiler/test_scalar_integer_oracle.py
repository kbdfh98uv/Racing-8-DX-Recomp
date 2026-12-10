# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent integer reference for division, shifts, extraction and selection."""
import argparse
from collections import Counter
import ctypes as C
import itertools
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

DIV = {0x1ac00800:'UDIV', 0x1ac00c00:'SDIV'}
SHIFT = {0x1ac02000:'LSL', 0x1ac02400:'LSR', 0x1ac02800:'ASR', 0x1ac02c00:'ROR'}
UNARY = {0x5ac00000:'RBIT', 0x5ac00400:'REV16', 0x5ac00800:'REV32',
         0x5ac00c00:'REV64', 0x5ac01000:'CLZ', 0x5ac01400:'CLS'}


def form(w):
    width = 64 if w >> 31 else 32
    rd, rn, rm = w & 31, (w >> 5) & 31, (w >> 16) & 31
    key = w & 0x7fe0fc00
    if key in DIV:
        return 'div', DIV[key], width, rd, rn, rm, 0
    if key in SHIFT:
        return 'shift', SHIFT[key], width, rd, rn, rm, 0
    if w & 0x7fa00000 == 0x13800000 and (w >> 22) & 1 == w >> 31:
        amount = (w >> 10) & 63
        if amount < width:
            return 'extr', 'EXTR', width, rd, rn, rm, amount
    key = w & 0x7ffffc00
    if key in UNARY and not (width == 32 and UNARY[key] == 'REV64'):
        return 'unary', UNARY[key], width, rd, rn, 31, 0
    if w & 0x3fe00800 == 0x1a800000:
        op = ('CSEL','CSINC','CSINV','CSNEG')[2*((w >> 30)&1)+((w >> 10)&1)]
        return 'select', op, width, rd, rn, rm, (w >> 12)&15
    return None


def expected(op, width, a, b, imm, nzcv):
    mod, sign = 1 << width, 1 << (width-1)
    mask = mod-1
    sa, sb = a-(mod if a>=sign else 0), b-(mod if b>=sign else 0)
    if op == 'UDIV': result = a//b if b else 0
    elif op == 'SDIV': result = (abs(sa)//abs(sb))*(-1 if (sa<0)!=(sb<0) else 1) if sb else 0
    elif op == 'LSL': result = a << (b%width)
    elif op == 'LSR': result = a >> (b%width)
    elif op == 'ASR': result = sa >> (b%width)
    elif op == 'ROR':
        shift = b%width
        result = (a | (a<<width)) >> shift
    elif op == 'EXTR': result = ((a<<width)|b) >> imm
    elif op == 'RBIT': result = int(f'{a:0{width}b}'[::-1],2)
    elif op.startswith('REV'):
        size = int(op[3:])//8
        raw = a.to_bytes(width//8,'little')
        result = int.from_bytes(b''.join(raw[i:i+size][::-1] for i in range(0,len(raw),size)),'little')
    elif op == 'CLZ': result = width-a.bit_length()
    elif op == 'CLS': result = width-1-(a if sa>=0 else mask^a).bit_length()
    else:
        n,z,c,v = nzcv
        cond = (z,not z,c,not c,n,not n,v,not v,c and not z,not c or z,
                n==v,n!=v,not z and n==v,z or n!=v,True,True)[imm]
        result = a if cond else {'CSEL':b,'CSINC':b+1,'CSINV':~b,'CSNEG':-b}[op]
    return result & mask


def inventory(directory):
    forms, counts = set(), Counter()
    for name in ('rtld','main','subsdk0','sdk'):
        im = parse(read_module(directory/name))
        require(im.kind == 'NSO0','expected four original NSOs')
        for seg in im.segments:
            if 'x' not in seg.flags: continue
            for w, in struct.iter_unpack('<I',seg.data):
                f = form(w)
                if f: forms.add(w); counts[f[0]] += 1
    return forms, counts


def exercise(words, compilers=('gcc','clang')):
    words = sorted(set(words)); require(bool(words),'no forms')
    counts = {}
    for cc in compilers:
        require(bool(shutil.which(cc)), 'native compiler required')
        count = 0
        # Bounded units prevent an entire private encoding inventory from
        # turning into a huge compiler AST. No title word is printed.
        for start in range(0,len(words),256):
            batch=words[start:start+256]
            code,_=generate(image([v for w in batch for v in (w,0xd65f03c0)]),
                            roots=list(range(0,8*len(batch),8)))
            with tempfile.TemporaryDirectory() as tmp:
                lib=compile_source(Path(tmp),cc,code,'scalar.so')
                lib.recomp_image_set_base(0x10000)
                for i,w in enumerate(batch):
                    _,op,width,rd,rn,rm,imm=form(w)
                    mod,sign=1<<width,1<<(width-1);mask=mod-1
                    edge=(0,1,2,sign-1,sign,sign+1,mask-1,mask,width-1,width,width+1)
                    rng=random.Random(0xa6411+w)
                    for k in range(32):
                        c=Context();c.pc=0x10000+8*i;c.chain_budget=1;c.pending_svc=(1<<64)-1
                        c.n,c.z,c.c,c.v=((k>>3)&1,(k>>2)&1,(k>>1)&1,k&1)
                        c.fpcr=0x400000;c.fpsr=0x8000010
                        for r in range(32): c.x[r]=rng.getrandbits(64)
                        if rn!=31: c.x[rn]=edge[k%len(edge)] if k<22 else rng.getrandbits(64)
                        if rm!=31: c.x[rm]=edge[(k*3+1)%len(edge)] if k<22 else rng.getrandbits(64)
                        if k==0 and op=='SDIV' and rn!=31 and rm!=31 and rn!=rm:
                            c.x[rn]=sign;c.x[rm]=mask
                        if width==32:
                            for r in {rn,rm}-{31}: c.x[r]|=0xabcdef0000000000
                        a=0 if rn==31 else c.x[rn]&mask;b=0 if rm==31 else c.x[rm]&mask
                        want=Context.from_buffer_copy(bytes(c));want.pc+=4;want.chain_budget=0
                        if rd!=31: want.x[rd]=expected(op,width,a,b,imm,(c.n,c.z,c.c,c.v))
                        lib.recomp_image_run_slice(C.byref(c))
                        assert bytes(c)==bytes(want),(cc,op,width,rd,rn,rm,imm,k)
                        count+=1
        counts[cc]=count
    return counts


class ScalarIntegerOracleTests(unittest.TestCase):
    def test_synthetic_forms(self):
        words=[]
        for sf,(rd,rn,rm) in itertools.product((0,1),((0,1,2),(1,1,2),(2,1,2),(31,1,2),(0,31,31))):
            reg=(sf<<31)|(rn<<5)|rd
            words.extend(reg|(rm<<16)|op for op in (*DIV,*SHIFT))
            words.extend(reg|op for op in UNARY if sf or op!=0x5ac00c00)
            words.extend(reg|(sf<<22)|(rm<<16)|0x13800000|(amt<<10) for amt in (0,1,31+32*sf))
            words.extend(reg|(rm<<16)|0x1a800000|(cond<<12)|(sub<<30)|(inc<<10)
                         for cond,sub,inc in itertools.product(range(16),(0,1),(0,1)))
        self.assertTrue(exercise(words))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exefs',type=Path,required=True)
    parser.add_argument('--family',action='append',choices=('div','shift','extr','unary','select'))
    parser.add_argument('--cc',action='append',choices=('gcc','clang'))
    args=parser.parse_args();words,counts=inventory(args.exefs)
    selected=[w for w in words if not args.family or form(w)[0] in args.family]
    print(json.dumps({'occurrences':dict(counts),'forms':dict(Counter(form(w)[0] for w in selected)),
                      'cases':exercise(selected,args.cc or ('gcc','clang')),
                      'scope':'selected scalar integer families, not complete instruction certification'},sort_keys=True))
