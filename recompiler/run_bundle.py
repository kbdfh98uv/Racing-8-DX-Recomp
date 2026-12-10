#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Load a locally built experimental bundle, relocate it, run native slices.
Only load trusted local native libraries; hashes are identity, not authentication.
Python handles setup only. All dispatch and memory accesses execute in C/C++.
"""
import argparse
import ctypes as C
import hashlib
import json
from pathlib import Path
import subprocess
from build_bundle import NAMES, digest, read_module
from inspect_image import parse, require, LIMIT, ImageError, U64
from relocate import prepare
from native_entry_map import validated_parts, verify_validated_lookup
from negligence import selected_plan

U64T=C.c_uint64
P=C.c_void_p

class Context(C.Structure):
    _fields_=[('x',U64T*32),('pc',U64T),('n',C.c_uint8),('z',C.c_uint8),('c',C.c_uint8),('v',C.c_uint8),
              ('mem',P),('mem_size',U64T),('mem_base_vaddr',U64T),('halted',C.c_int),
              ('pending_svc',U64T),('vreg',(U64T*2)*32),('tpidr_el0',U64T),('host_mem',P),
              ('tpidrro_el0',U64T),('fpcr',U64T),('fpsr',U64T),('chain_budget',C.c_int),
              ('fm_reserved',C.c_uint32),('fm_table',P),('fm_limit',U64T)]

class HostMemoryPrefix(C.Structure):
    _fields_=[(name,P) for name in ('user','load','store','excl_load','excl_store','clear_excl')]

def validate_layout(lib):
    expected=[getattr(Context,name).offset for name,_ in Context._fields_]+[C.sizeof(Context)]
    expected.extend(getattr(HostMemoryPrefix,name).offset for name,_ in HostMemoryPrefix._fields_)
    expected.append(C.sizeof(HostMemoryPrefix))
    pointer=C.POINTER(C.c_size_t)()
    n=bind(lib,'kart_aot_experimental_layout_v1',C.c_size_t,[C.POINTER(C.POINTER(C.c_size_t))])(C.byref(pointer))
    require(n==len(expected) and bool(pointer) and list(pointer[:n])==expected,'experimental context/callback layout mismatch')

class Module(C.Structure):
    _fields_=[('slot',C.c_uint),('begin',U64T),('size',U64T),('lookup',P),('slice',P)]

class Region(C.Structure):
    _fields_=[('begin',U64T),('size',U64T),('permissions',C.c_uint)]

assert C.sizeof(Context)==888 and Context.host_mem.offset==832

def compile_runner(path,cxx='c++'):
    source=Path(__file__).resolve().parents[1]/'runtime/kart_runtime/experimental_runner.cpp'
    path=Path(path)
    subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-shared','-fPIC',
                    str(source),'-o',str(path)],check=True,timeout=120)

def bind(lib,name,restype,args):
    f=getattr(lib,name);f.restype=restype;f.argtypes=args;return f

def native_span_checker(runner):
    name='kart_experimental_verify_entry_span_v1'
    if not hasattr(runner,name):return None  # Older standalone runners use the scalar reference.
    verify=bind(runner,name,C.c_int,[P,U64T,U64T,C.c_char_p,C.c_size_t,C.POINTER(U64T)])
    def check(lookup,start,slots,bits):
        mismatch=U64T()
        status=verify(C.cast(lookup,P),start,slots,bits,len(bits),C.byref(mismatch))
        require(status in (-1,1),'invalid native entry bitmap span')
        return mismatch.value if status==-1 else None
    return check

class Bundle:
    def __init__(self,exefs,bundle,runner,base=0x10000,heap_capacity=0,stack_size=0x10000,romfs=None,negligence_catalog=None):
        exefs=Path(exefs).resolve(strict=True);bundle=Path(bundle).resolve(strict=True)
        manifest_path=bundle/'bundle.experimental.json'
        require(manifest_path.is_file() and not manifest_path.is_symlink() and
                manifest_path.stat().st_size<=1024*1024,'invalid experimental manifest file')
        manifest=json.loads(manifest_path.read_text())
        require(manifest['format']=='kart-experimental-aot-1' and manifest['guest_context_abi']==6
                and manifest['engine_compatible'] is False and manifest['coverage_complete'] is False,
                'wrong experimental manifest')
        mod=manifest.get('negligence')
        require(('negligence' in manifest)==(negligence_catalog is not None),'NEGLIGENCE bundle requires matching private catalog (unmodified bundles reject it)')
        require(mod is None or isinstance(mod,dict),'invalid NEGLIGENCE manifest')
        negligence=selected_plan(negligence_catalog,mod.get('profile') if mod else None,exefs)
        if negligence is not None:require(negligence.manifest==mod,'NEGLIGENCE bundle profile/catalog mismatch')
        records=manifest['modules']; names=[m['name'] for m in records]
        require(names==[n for n in NAMES if (exefs/n).exists() or (exefs/n).is_symlink()] and 'main' in names,'module set/order mismatch')
        images=[];paths=[];mapped=0;entry_maps=[]
        full_text=manifest.get('full_text_candidates',False)
        require(type(full_text) is bool,'invalid full text manifest flag')
        for record in records:
            name=record['name'];src=exefs/name
            raw=read_module(src)
            require(hashlib.sha256(raw).hexdigest()==record['input_sha256'],f'input changed: {name}')
            im=parse(raw);require(im.kind=='NSO0' and record['entry']==im.entry,'entry/format mismatch')
            if negligence is not None:negligence.apply(name,raw,im)
            mapped+=sum(s.memsz for s in im.segments)
            require(mapped<=LIMIT,'combined mapped images exceed limit')
            filename='recompiled_'+('image' if name=='main' else name)+'.so'
            require(record['filename']==filename,'unexpected library filename')
            path=bundle/filename
            require(path.is_file() and not path.is_symlink() and digest(path)==record['native_sha256'],f'library mismatch: {name}')
            folder=bundle/name
            require(folder.is_dir() and not folder.is_symlink(),f'invalid module metadata directory: {name}')
            for filename,key in (('image.c','source_sha256'),('aot_context.h','context_sha256'),('image.json','metadata_sha256')):
                artifact=folder/filename
                require(artifact.is_file() and not artifact.is_symlink() and
                        digest(artifact)==record[key],f'artifact mismatch: {name}/{filename}')
            verified_parts=None
            if full_text:
                report=folder/'image.json'
                require(report.stat().st_size<=LIMIT,'oversized native entry metadata')
                # Retain the compact, already validated bitmap, not the hex
                # report. All modules are checked before opening libraries.
                verified_parts=validated_parts(im,json.loads(report.read_text()).get('native_entry_map'),
                                               record['translated'])
            entry_maps.append(verified_parts)
            images.append((name,im));paths.append(path)
            del raw
        self.maps,self.memory,regions,self.relocations=prepare(images,base)
        self.base=base
        self.romfs=None if romfs is None else str(Path(romfs).resolve(strict=True)).encode()
        require(0x1000<=stack_size<=0x800000 and stack_size%0x1000==0,'invalid stack size')
        require(0<=heap_capacity<=LIMIT and heap_capacity%0x200000==0,'invalid heap capacity')
        # Keep unmapped guard page below stack. The TLS arena is 16 * 0x200.
        stack_base=base+len(self.memory)+0x1000
        self.stack_top=stack_base+stack_size
        self.tls_base=self.stack_top
        end=self.tls_base+0x2000
        self.heap_base=(end+0x1fffff)&~0x1fffff if heap_capacity else 0
        self.heap_capacity=heap_capacity
        total=(self.heap_base+heap_capacity if heap_capacity else end)-base
        require(total<=LIMIT and base+total<=U64,'process address space exceeds limit')
        self.memory.extend(bytes(total-len(self.memory)))
        regions.extend([(stack_base,stack_size,3),(self.tls_base,0x2000,3)])
        self.mem=(C.c_uint8*len(self.memory)).from_buffer(self.memory)
        self.regions=(Region*len(regions))(*(Region(*row) for row in regions))
        self.runner=C.CDLL(str(Path(runner).resolve(strict=True)))
        self.libs=[];modules=[];self.expected=0
        self.entry_map_checks={}
        check_span=native_span_checker(self.runner) if full_text else None
        for m,path,record,verified_parts in zip(self.maps,paths,records,entry_maps):
            lib=C.CDLL(str(path));self.libs.append(lib)
            require(bind(lib,'kart_aot_experimental_abi',C.c_uint,[])()==6,'wrong experimental ABI')
            validate_layout(lib)
            if hasattr(lib,'kart_aot_experimental_pair_v1'):
                args=[C.c_uint32]*3
                require(hasattr(self.runner,'kart_experimental_pair_v1') and
                        bind(self.runner,'kart_experimental_pair_v1',C.c_uint,args)(56,64,72)==1,
                        'runner lacks ABI6 exclusive pair support')
                require(bind(lib,'kart_aot_experimental_pair_v1',C.c_uint,args)(56,64,72)==1,
                        'exclusive pair layout mismatch')
            if hasattr(lib,'kart_aot_experimental_lse_v1'):
                require(hasattr(self.runner,'kart_experimental_lse_v1'),'runner lacks LSE v1 support')
                # Bundle retains the runner library for the module callback lifetime.
                callback=C.cast(self.runner.kart_experimental_lse_v1,P)
                require(bind(lib,'kart_aot_experimental_lse_v1',C.c_uint,[C.c_uint,P])(1,callback)==1,
                        'LSE callback negotiation failed')
            if hasattr(lib,'kart_aot_experimental_cntpct_v1'):
                require(hasattr(self.runner,'kart_experimental_cntpct_v1'),'runner lacks CNTPCT v1 support')
                callback=C.cast(self.runner.kart_experimental_cntpct_v1,P)
                require(bind(lib,'kart_aot_experimental_cntpct_v1',C.c_uint,[C.c_uint,P])(1,callback)==1,
                        'CNTPCT callback negotiation failed')
            if hasattr(lib,'kart_aot_experimental_system_v1'):
                require(manifest.get('hosted_system') is True and hasattr(self.runner,'kart_experimental_system_v1'),
                        'runner lacks negotiated hosted system support')
                callback=C.cast(self.runner.kart_experimental_system_v1,P)
                require(bind(lib,'kart_aot_experimental_system_v1',C.c_uint,[C.c_uint,P])(1,callback)==1,
                        'hosted system callback negotiation failed')
            bind(lib,'recomp_image_set_base',None,[U64T])(m.bias)
            require(bind(lib,'recomp_image_entry',U64T,[])()==m.image.entry,'native entry mismatch')
            code=[s for s in m.image.segments if 'x' in s.flags]
            require(len(code)==1,'expected one executable segment')
            seg=code[0]
            verify=bind(lib,'kart_aot_experimental_verify_v1',C.c_uint,[P,U64T,U64T])
            require(verify(C.addressof(self.mem)+(m.bias+seg.va-base),seg.va,len(seg.data))==1,'translated code mismatch: '+m.name)
            if full_text:
                lookup=bind(lib,'recomp_image_lookup',P,[U64T])
                self.entry_map_checks[m.name]=verify_validated_lookup(verified_parts,record['translated'],m.bias,lookup,
                                                                          check_span=check_span)
            slot=NAMES.index(m.name);self.expected|=1<<slot
            modules.append(Module(slot,m.bias+seg.va,len(seg.data),
                                  C.cast(lib.recomp_image_lookup,P),C.cast(lib.recomp_image_run_slice,P)))
        self.modules=(Module*len(modules))(*modules)
        self.run_native=bind(self.runner,'kart_experimental_run',C.c_int,
            [C.POINTER(Module),C.c_size_t,C.c_uint,C.POINTER(Region),C.c_size_t,
             C.POINTER(Context),P,U64T,U64T,U64T])
        self.process_native=bind(self.runner,'kart_experimental_process',C.c_int,
            [C.POINTER(Module),C.c_size_t,C.c_uint,C.POINTER(Region),C.c_size_t,
             C.POINTER(Context),P,U64T,U64T,U64T,C.c_int,U64T,U64T,U64T,U64T,C.c_char_p])
    def process(self,c,quantum=256,timeout_ms=5000,return_pc=0x7ffffffffc):
        """Run a fresh cooperative guest process with bounded instruction/time budgets."""
        require(0<quantum<=0x7fffffff and 0<timeout_ms<=600000,'invalid scheduler limits')
        return self.process_native(self.modules,len(self.modules),self.expected,self.regions,len(self.regions),
                                   C.byref(c),C.addressof(self.mem),self.base,len(self.memory),
                                   return_pc,quantum,timeout_ms,self.tls_base,self.heap_base,self.heap_capacity,self.romfs)
    def context(self,entry=None,budget=100000,return_pc=0x7ffffffffc):
        require(0<=budget<=0x7fffffff,'invalid budget')
        c=Context();m=self.maps[0]
        c.pc=m.bias+m.image.entry if entry is None else entry
        c.pending_svc=U64;c.chain_budget=budget;c.x[30]=return_pc;c.x[31]=self.stack_top
        return c
    def run(self,c,return_pc=0x7ffffffffc):
        return self.run_native(self.modules,len(self.modules),self.expected,self.regions,len(self.regions),
                               C.byref(c),C.addressof(self.mem),self.base,len(self.memory),return_pc)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',type=Path,required=True);p.add_argument('--bundle',type=Path,required=True)
    p.add_argument('--runner',type=Path,required=True);p.add_argument('--budget',type=int,default=100000)
    p.add_argument('--negligence-catalog',type=Path,help='same private catalog used to build the selected profile')
    a=p.parse_args()
    try:
        b=Bundle(a.exefs,a.bundle,a.runner,negligence_catalog=a.negligence_catalog);c=b.context(budget=a.budget);status=b.run(c)
        print(json.dumps(dict(status=status,pc=c.pc,x0=c.x[0],remaining_budget=c.chain_budget,
                              relocations=b.relocations,halted=c.halted,pending_svc=c.pending_svc),sort_keys=True))
        return 0 if status in (0,1,2) else 1
    except (OSError,ValueError,KeyError,AttributeError,TypeError) as exc:p.exit(2,f'run: {exc}\n')

if __name__=='__main__':raise SystemExit(main())
