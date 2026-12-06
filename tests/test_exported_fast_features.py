#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise actual emitted C under the four Setup DM1/GW1 flag combinations."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import tempfile
from test_exported_nso_pipeline import Context, U32, U64, P, MASK, bind, nso, run


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--engine', required=True, type=Path)
    p.add_argument('--exporter', required=True, type=Path)
    p.add_argument('--version', required=True)
    args = p.parse_args()
    engine, exporter = args.engine.resolve(), args.exporter.resolve()
    libc = C.CDLL(None, use_errno=True)
    libc.mmap.argtypes = [P, C.c_size_t, C.c_int, C.c_int, C.c_int, C.c_long]
    libc.mmap.restype = P
    libc.munmap.argtypes = [P, C.c_size_t]
    libc.munmap.restype = C.c_int
    # Reserve 39-bit guest VA, not 512 GiB physical RAM; only touch code/data pages.
    size = 1 << 39
    arena = libc.mmap(None, size, 3, 0x4022, -1, 0)  # Linux MAP_PRIVATE|ANON|NORESERVE
    if arena == P(-1).value or arena is None:
        raise OSError(C.get_errno(), 'guest virtual arena reservation failed')
    try:
        with tempfile.TemporaryDirectory(prefix='kart-fast-features-') as tmp:
            root = Path(tmp); exefs = root/'exefs'; out = root/'out'; exefs.mkdir()
            # LDR X0,[X2]; ADD X0,X0,#1; STR X0,[X2]; RET (after MOD0 metadata).
            image, text = nso('main', (0x14000002, 0x1000, 0xf9400040, 0x91000400, 0xf9000040, 0xd65f03c0))
            (exefs/'main').write_bytes(image)
            env = {k:v for k,v in os.environ.items() if not k.startswith(('KARTRECOMP_', 'RECOMP_'))}
            env.update(HOME=str(root/'home'), XDG_DATA_HOME=str(root/'data'),
                       XDG_CONFIG_HOME=str(root/'config'), XDG_CACHE_HOME=str(root/'cache'))
            run([exporter, '--exefs', exefs, '--out', out], env=env, cwd=root)
            for dm, gw in ((False,False), (True,False), (False,True), (True,True)):
                label = f'dm{int(dm)}-gw{int(gw)}'; bundle = root/label; bundle.mkdir()
                build = bundle/'build'
                flags = ' '.join(x for on,x in ((dm,'-DRECOMP_DIRECT_MEM=1'), (gw,'-DRECOMP_GUARD_WHOLE=1')) if on)
                run(['cmake','-S',out/'main','-B',build,'-DRECOMP_BUILD_STATIC_LIB=OFF','-DCMAKE_BUILD_TYPE=Release','-DCMAKE_C_FLAGS='+flags], env=env, stdout=subprocess.DEVNULL)
                run(['cmake','--build',build,'--target','recompiled_image','-j2'], env=env, stdout=subprocess.DEVNULL)
                path = bundle/'recompiled_image.so'; path.write_bytes((build/'librecompiled_image.so').read_bytes())
                (bundle/'module.json').write_text(json.dumps({'engineVersion':args.version,'update':'4.0.1','modules':['image']}))
                run([engine,'--module-dir',bundle,'--help'], env=env, cwd=root, stdout=subprocess.DEVNULL)
                lib = C.CDLL(str(path))
                assert bind(lib,'abi',C.c_uint)()==6
                assert bind(lib,'features',C.c_uint)()==7+(8 if dm else 0)+(16 if gw else 0)
                lo,end,base_ptr=U64(),U64(),C.POINTER(U64)()
                word=bind(lib,'guard_gen_v1',C.POINTER(U32),[U32,C.POINTER(U64),C.POINTER(U64),C.POINTER(C.POINTER(U64))])(2,C.byref(lo),C.byref(end),C.byref(base_ptr))
                assert word and lo.value==0 and end.value==len(text)
                assert bind(lib,'fastmem_v1',C.c_uint,[U32,U32,U64,U32,U32])(12,5,MASK^3,872,880)==1
                assert bind(lib,'fpx_v1',C.c_uint,[U32,U32,U64])(848,856,1<<32)!=0
                base, data = 0x10000, 0x12000
                bind(lib,'set_base',None,[U64])(base); assert base_ptr[0]==base
                C.memmove(arena+base,text,len(text))
                verify=bind(lib,'verify_code_v1',C.c_uint,[P])
                assert verify(arena+base)==1
                C.c_uint8.from_address(arena+base).value ^= 1
                assert verify(arena+base)==0
                C.memmove(arena+base,text,len(text)); assert verify(arena+base)==1
                if dm:
                    direct=bind(lib,'direct_v1',C.c_uint,[P,U64])
                    assert direct(None,size)==0 and direct(arena,size-1)==0 and direct(arena,size)==1
                else:
                    assert not hasattr(lib,'recomp_image_direct_v1')
                # Unaligned and aligned 64-bit accesses, including unsigned wraparound.
                for offset, initial in ((0,41),(1,255),(8,MASK)):
                    cell=U64.from_address(arena+data+offset); cell.value=initial
                    c=Context(); c.pc=base; c.x[2]=data+offset; c.x[30]=0x20000
                    c.pending_svc=MASK; c.chain_budget=32
                    c.mem=arena+base; c.mem_size=0x3000; c.mem_base_vaddr=base
                    bind(lib,'run_slice',None,[P])(C.byref(c))
                    expected=(initial+1)&MASK
                    assert c.x[0]==expected and cell.value==expected and c.pc==0x20000 and not c.halted, (label,offset,c.x[0],cell.value,c.pc,c.halted)
                print(f'PASS {label}: engine preflight, feature handshakes, code integrity, 3 native memory cases', flush=True)
    finally:
        assert libc.munmap(arena,size)==0


if __name__=='__main__':
    main()
