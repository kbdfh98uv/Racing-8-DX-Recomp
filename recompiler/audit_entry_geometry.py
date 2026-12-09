#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify generated compact lookup geometry using a private full-text audit.

Use synthetic integer ordinals in place of function pointers, never run title
code. This certifies the lookup algorithm and actual address geometry, not
native module generation, semantic lowering, or dynamic reachability.
"""
import argparse
import ctypes as C
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from build_bundle import NAMES, read_module
from emit_c import dispatch_tables
from inspect_image import ImageError, LIMIT, parse, require
from native_entry_map import map_summary, spans


class Rows:
    """Sorted PC sequence without materializing millions of dictionaries."""
    def __init__(self,start,n,absent):self.start=start;self.n=n;self.absent=absent
    def __len__(self):return self.n-len(self.absent)
    def __iter__(self):
        for i in range(self.n):
            pc=self.start+4*i
            if pc not in self.absent:yield {'pc':pc,'word':0}
    def __getitem__(self,i):
        if i==0:return next(iter(self))
        if i==-1:
            for j in range(self.n-1,-1,-1):
                pc=self.start+4*j
                if pc not in self.absent:return {'pc':pc,'word':0}
        raise IndexError(i)


def check_module(image, module, cc='cc'):
    ranges=spans(image)
    require(len(ranges)==1,'geometry audit requires a single text span')
    start,n=ranges[0]
    evidence=module['structural_text_evidence']
    findings=evidence['findings']
    require(len(findings)<=n,'oversized geometry findings')
    absent=set()
    for row in findings:
        pc=row['pc'];state=row['state']
        require(type(pc) is int and start<=pc<start+4*n and pc%4==0 and
                state in ('supported','not-decoded','unknown','unlowered'),
                'invalid geometry finding')
        if state!='supported':
            require(pc not in absent,'duplicate absent geometry slot')
            absent.add(pc)
    require(len(absent)==evidence['uncovered']+evidence['unsupported'] and
            len(absent)<n,'geometry exception count mismatch')
    bits=bytearray(b'\xff'*((n+7)//8))
    if n%8:bits[-1]&=(1<<(n%8))-1
    for pc in absent:
        i=(pc-start)//4;bits[i//8]&=~(1<<(i%8))
    rows=Rows(start,n,absent)
    record=dict(format='kart-native-entry-map-1',supported=len(rows),
                spans=[dict(start=start,slots=n,bits=bits.hex())])
    require(map_summary(record)==module['native_entry_map'],'geometry bitmap identity mismatch')
    footer=['    size_t lo=0,hi=sizeof(entries)/sizeof(entries[0]);',
            '    while(lo<hi){size_t m=lo+(hi-lo)/2;if(entries[m].pc<off)lo=m+1;else hi=m;}',
            '    return lo<sizeof(entries)/sizeof(entries[0])&&entries[lo].pc==off?entries[lo].fn:NULL;']
    tables,lookup=dispatch_tables(footer,rows,True)
    lines=[]
    for line in tables:
        if line.startswith('static const Block entry_functions'):break
        # The current retail geometry selects compact runs. Don't silently
        # replace the actual emitted sparse lookup with a different algorithm.
        require(not line.startswith('static const Entry entries[]'),
                'geometry verifier requires compact run layout')
        lines.append(line)
    require(any('PcRun' in l for l in lines),'missing compact run table')
    source='\n'.join(['#include <stdint.h>','#include <stdlib.h>','#include <stddef.h>',
        '#undef NULL','#define NULL 0','typedef uintptr_t Block;','static Block* entry_functions;',
        *lines,'static Block lookup(uint64_t pc,uint64_t bias){if(pc<bias||(pc&3))return 0;const uint64_t off=pc-bias;',
        *lookup,'}',f'''uint64_t verify(const uint8_t* bits,uint64_t bias){{
entry_functions=malloc({len(rows)}u*sizeof(Block));if(!entry_functions)return UINT64_MAX;
for(uint64_t i=0;i<{len(rows)}u;++i)entry_functions[i]=i+1;
uint64_t expected=0,checked=0;
for(uint64_t i=0;i<{n}u;++i){{
uint64_t pc=bias+{start}u+4*i;
uint64_t want=(bits[i/8]>>(i%8))&1?++expected:0;
if(lookup(pc,bias)!=want)goto fail;
for(int j=1;j<4;++j)if(lookup(pc+j,bias))goto fail;
checked+=4;}}
if(lookup(bias+{start}u-4,bias)||lookup(bias+{start+4*n}u,bias))goto fail;
free(entry_functions);return checked+2;
fail:free(entry_functions);return UINT64_MAX;}}'''])
    # Only generated ordinal test code is compiled, never original title code.
    with tempfile.TemporaryDirectory() as d:
        p=Path(d);(p/'test.c').write_text(source)
        subprocess.run([cc,'-std=c11','-O2','-shared','-fPIC','-Wall','-Wextra','-Werror',
                        str(p/'test.c'),'-o',str(p/'test.so')],check=True,timeout=120)
        lib=C.CDLL(str(p/'test.so'));lib.verify.argtypes=[C.c_void_p,C.c_uint64];lib.verify.restype=C.c_uint64
        buf=C.create_string_buffer(bytes(bits));total=0
        for bias in (0x10000,0x100000000):
            require(start+4*n+bias<1<<64,'geometry address overflow')
            result=lib.verify(buf,bias)
            require(result==4*n+2,'compiled geometry lookup mismatch')
            total+=result
    return dict(aligned_slots=n,supported=len(rows),absent=len(absent),lookup_checks=total,
                provenance='compiled-ordinal-geometry-not-title-native-bodies')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',required=True,type=Path);p.add_argument('--audit',required=True,type=Path)
    p.add_argument('--cc',default='cc');a=p.parse_args()
    try:
        require(a.audit.is_file() and a.audit.stat().st_size<=LIMIT,'invalid audit file')
        report=json.loads(a.audit.read_text())
        require(report.get('format')=='kart-exefs-audit-1' and report.get('full_text_candidates') is True and
                not report['modules_error'],'expected successful full-text analysis (not necessarily strict acceptance)')
        modules=report['modules'];names=[m['name'] for m in modules]
        require(names==[n for n in NAMES if (a.exefs/n).exists()] and 'main' in names,'module set mismatch')
        results=[]
        for m in modules:
            raw=read_module(a.exefs/m['name'])
            require(hashlib.sha256(raw).hexdigest()==m['input_sha256'],'geometry original identity mismatch')
            image=parse(raw);require(image.kind=='NSO0','expected NSO0')
            results.append(dict(module=m['name'],**check_module(image,m,a.cc)))
        print(json.dumps(dict(modules=results,lookup_checks=sum(x['lookup_checks'] for x in results),
                              production_ready=False),sort_keys=True))
    except (OSError,ImageError,KeyError,ValueError,subprocess.SubprocessError) as exc:p.exit(2,f'geometry: {exc}\n')

if __name__=='__main__':main()
