#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Export original synthetic NSOs, compile their C, and execute the ABI6 native images.
No game keys, firmware, game data, interpreter, or modified generated C is used.
Engine preflight is not a guest boot; native execution is in a separate host harness.
"""
import argparse
import ctypes as C
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import struct
import subprocess
import tempfile

U64 = C.c_uint64
U32 = C.c_uint32
P = C.c_void_p
MASK = (1 << 64) - 1

class Context(C.Structure):
    _fields_ = [('x', U64 * 32), ('pc', U64), ('n', C.c_uint8), ('z', C.c_uint8),
                ('c', C.c_uint8), ('v', C.c_uint8), ('mem', P), ('mem_size', U64),
                ('mem_base_vaddr', U64), ('halted', C.c_int), ('pending_svc', U64),
                ('vreg', (U64 * 2) * 32), ('tpidr_el0', U64), ('host_mem', P),
                ('tpidrro_el0', U64), ('fpcr', U64), ('fpsr', U64),
                ('chain_budget', C.c_int), ('fm_reserved', U32), ('fm_table', P), ('fm_limit', U64)]

assert C.sizeof(Context) == 888 and Context.pc.offset == 256 and Context.chain_budget.offset == 864


def nso(name, words):
    # NSO0: three uncompressed segments, deterministic build ID and hashes.
    # The word at text+4 is the MOD0 pointer, not an instruction. It is
    # deliberately jumped over; the current exporter also emits a rejecting
    # side entry there, which we test explicitly below.
    text = struct.pack('<' + 'I' * len(words), *words)
    ro, data = bytearray(0x100), bytearray(0x100)
    struct.pack_into('<7I', ro, 0, 0x30444f4d, 0x1000, 0, 0, 0, 0, 0)
    struct.pack_into('<8Q', data, 0, 5, 0x1058, 6, 0x1040, 10, 1, 11, 24)
    h = bytearray(0x100)
    h[:4] = b'NSO0'
    h[0x40:0x60] = hashlib.sha256(name.encode()).digest()
    struct.pack_into('<4I', h, 0x90, 0x58, 1, 0x40, 24)
    offset = len(h)
    for i, (va, seg) in enumerate(zip((0, 0x1000, 0x2000), (text, ro, data))):
        struct.pack_into('<4I', h, 0x10 + i * 16, offset, va, len(seg), 0)
        struct.pack_into('<I', h, 0x60 + i * 4, len(seg))
        h[0xa0+i*32:0xc0+i*32] = hashlib.sha256(seg).digest()
        offset += len(seg)
    return bytes(h) + text + ro + data, text


def run(args, **kw):
    subprocess.run([str(a) for a in args], check=True, timeout=120, **kw)


def bind(lib, name, result, args=()):
    f = getattr(lib, 'recomp_image_' + name)
    f.restype, f.argtypes = result, list(args)
    return f


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--engine', required=True, type=Path)
    p.add_argument('--exporter', required=True, type=Path)
    p.add_argument('--version', required=True)
    args = p.parse_args()
    engine, exporter = args.engine.resolve(), args.exporter.resolve()
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryDirectory(prefix='kart-generated-') as tmp:
        root = Path(tmp)
        exefs, out, bundle = root/'exefs', root/'out', root/'modules'
        exefs.mkdir(); bundle.mkdir()
        fixtures = {'rtld': (0x14000002, 0x1000, 0xd61f0020, 0xd65f03c0),
                    'main': (0x14000002, 0x1000, 0xd2800540, 0xd65f03c0)}
        texts = {}
        for name, words in fixtures.items():
            image, texts[name] = nso(name, words)
            (exefs/name).write_bytes(image)
        env = dict(os.environ)
        for key in list(env):
            if key.startswith('KARTRECOMP_') or key.startswith('RECOMP_'):
                env.pop(key)
        env.update(HOME=str(root/'home'), XDG_DATA_HOME=str(root/'data'),
                   XDG_CONFIG_HOME=str(root/'config'), XDG_CACHE_HOME=str(root/'cache'))
        run([exporter, '--exefs', exefs, '--out', out], env=env, cwd=root)
        report = json.loads((out/'export.json').read_text())
        assert report['modules'] == 2 and report['image_abi'] == 6 and report['blocks'] > 0
        libs, bases = {}, {'rtld': 0x10000, 'main': 0x13000}
        memory = C.create_string_buffer(0x6000)
        for name, text in texts.items():
            target = 'recompiled_image' if name == 'main' else 'recompiled_' + name
            src = out/name; build = src/'build'
            coverage = json.loads((src/'recomp_coverage.json').read_text())
            assert coverage['text_words'] == len(text)//4
            assert coverage['instructions_unhandled'] == 1  # unreachable MOD0 word
            run(['cmake', '-S', src, '-B', build, '-DRECOMP_BUILD_STATIC_LIB=OFF', '-DCMAKE_BUILD_TYPE=Release'], env=env)
            run(['cmake', '--build', build, '--target', target, '-j2'], env=env)
            libpath = bundle/(target+'.so')
            libpath.write_bytes((build/('lib'+target+'.so')).read_bytes())
            C.memmove(C.addressof(memory)+bases[name]-bases['rtld'], text, len(text))
            libs[name] = C.CDLL(str(libpath))
        (bundle/'module.json').write_text(json.dumps({'engineVersion':args.version,'update':'4.0.1','modules':['rtld','image']}))
        run([engine, '--module-dir', bundle, '--help'], env=env, cwd=root, stdout=subprocess.DEVNULL)
        print('PASS actual exporter, 2 NSOs -> C -> 2 native libraries -> actual engine ABI6 preflight', flush=True)
        slices, lookup = {}, {}
        for name, lib in libs.items():
            assert bind(lib,'abi',C.c_uint)() == 6
            assert bind(lib,'entry',U64)() == 0
            assert bind(lib,'guard_v2',C.c_uint,[C.c_uint])(2) == 2
            lo, end, base_ptr = U64(), U64(), C.POINTER(U64)()
            word = bind(lib,'guard_gen_v1',C.POINTER(U32),[U32,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.POINTER(U64))])(2,C.byref(lo),C.byref(end),C.byref(base_ptr))
            assert word and lo.value==0 and end.value==len(texts[name])
            assert bind(lib,'fastmem_v1',C.c_uint,[U32,U32,U64,U32,U32])(12,5,MASK^3,872,880)==1
            assert bind(lib,'fpx_v1',C.c_uint,[U32,U32,U64])(848,856,1<<32)!=0
            bind(lib,'set_base',None,[U64])(bases[name]); assert base_ptr[0]==bases[name]
            verify=bind(lib,'verify_code_v1',C.c_uint,[P])
            textptr=C.addressof(memory)+bases[name]-bases['rtld']
            assert verify(textptr)==1
            old=memory[bases[name]-bases['rtld']]; memory[bases[name]-bases['rtld']]=b'\x00'
            assert verify(textptr)==0
            memory[bases[name]-bases['rtld']]=old
            assert verify(textptr)==1
            lookup[name]=bind(lib,'lookup',P,[U64]); slices[name]=bind(lib,'run_slice',None,[P])
            assert lookup[name](bases[name]) and not lookup[name](bases[name]+1) and not lookup[name](bases[name]+len(texts[name]))
        def context(pc):
            c=Context(); c.pc=pc; c.pending_svc=MASK; c.chain_budget=8
            c.mem=C.addressof(memory); c.mem_size=C.sizeof(memory); c.mem_base_vaddr=bases['rtld']
            c.x[1]=bases['main']; c.x[30]=0x20000
            return c
        c=context(bases['rtld']); c.chain_budget=1
        slices['rtld'](C.byref(c)); assert c.pc==bases['rtld']+8 and c.chain_budget==0 and not c.halted
        c.chain_budget=8; slices['rtld'](C.byref(c)); assert c.pc==bases['main'] and not c.halted
        slices['main'](C.byref(c)); assert c.x[0]==42 and c.pc==0x20000 and not c.halted
        c=context(bases['main']+4); slices['main'](C.byref(c)); assert c.halted==2 and c.pc==bases['main']+4
        child=os.fork()
        if child==0:
            memory[bases['main']-bases['rtld']]=b'\x00'
            c=context(bases['main']); slices['main'](C.byref(c)); os._exit(0)
        _, status=os.waitpid(child,0)
        assert os.WIFSIGNALED(status) and os.WTERMSIG(status)==signal.SIGABRT
        print('PASS generated native instructions: chain budget, cross-module PC, X0=42, RET, invalid instruction halt, code mutation abort', flush=True)

if __name__=='__main__':
    main()
