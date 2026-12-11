# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded Linux/x86-64 compilation of trusted experimental generated C.

Keep each native region with all of its entry wrappers. Share one hidden
module state and preserve the generated dispatcher. Put the large pointer
and instruction-word arrays in assembler, not in a C compiler's AST.
"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from itertools import islice
from pathlib import Path
import os
import re
import subprocess
import tempfile
from inspect_image import require

MIN_UNIT=64<<10
MAX_UNIT=16<<20
MAX_UNITS=16_384
MAX_ENTRIES=16_000_000
BODY=re.compile(r'^static void body_[0-9a-f]{16}\(GuestContext\*c,unsigned entry\) \{\n$')
WRAPPER=re.compile(r'^static void (blk_[0-9a-f]{16})\(void\* raw\)\{body_[0-9a-f]{16}\(\(GuestContext\*\)raw,\d+\);\}\n$')
GLOBAL=re.compile(r'^static (?:uint64_t|uint32_t|unsigned|AotSystemCallback|AotSystemEventCallback|AotCntpctCallback|AotLseCallback) [^;]+;\n$')
POINTER=re.compile(r'^    (blk_[0-9a-f]{16}),\n$')
WORD=re.compile(r'^    UINT32_C\(([0-9]+)\),\n$')


def split(source, directory, unit_bytes, *, relative_entries=False):
    """Stream the deterministic emitter format; reject unexpected layouts."""
    require(MIN_UNIT<=unit_bytes<=MAX_UNIT,'invalid compile unit byte bound')
    source=Path(source);directory=Path(directory)
    parts=[];wrappers=0;group=[];group_bytes=0;unit=None;used=0
    with source.open(encoding='utf-8',newline='') as inp, (directory/'state.h').open('w') as header, (directory/'dispatch.c').open('w') as dispatch:
        for line in inp:
            if line.startswith('static void body_') and BODY.fullmatch(line):break
            if line.startswith('static '):
                require(GLOBAL.fullmatch(line) is not None,'unexpected generated global')
                decl=line.removeprefix('static ')
                dispatch.write(decl)
                header.write('extern '+decl.split('=',1)[0].rstrip(';\n')+';\n')
            else:
                header.write(line);dispatch.write(line)
        else:require(False,'generated body missing')
        header.flush()
        def flush():
            nonlocal unit,used,group_bytes
            if not group:return
            require(group_bytes<=unit_bytes,'single generated region exceeds compile unit byte bound')
            if unit is None or used+group_bytes>unit_bytes:
                if unit is not None:unit.close()
                require(len(parts)<MAX_UNITS,'compile unit count exhausted')
                part=directory/f'body_{len(parts):05}.c';parts.append(part)
                unit=part.open('w');unit.write('#include "state.h"\n');used=0
            unit.writelines(group);used+=group_bytes;group.clear();group_bytes=0
        try:
            while True:
                if line.startswith('typedef struct '):flush();break
                if line.startswith('static void body_') and BODY.fullmatch(line):flush()
                elif line.startswith('static void blk_'):
                    if WRAPPER.fullmatch(line) is None:require(False,'invalid generated entry wrapper')
                    wrappers+=1
                    if wrappers>MAX_ENTRIES:require(False,'entry count exhausted')
                    line=line.removeprefix('static ')
                group.append(line);group_bytes+=len(line)
                if group_bytes>unit_bytes:require(False,'single generated region exceeds compile unit byte bound')
                line=inp.readline()
                if not line:require(False,'generated dispatch tables missing')
        finally:
            if unit is not None:unit.close()
        require(wrappers>0 and parts,'empty generated body')
        # The full-text envelope chooses compact runs. Refuse other layouts
        # instead of silently replacing the lookup implementation.
        while line!='static const Block entry_functions[]={\n':
            require(bool(line) and not line.startswith('static const Entry entries[]'),
                    'split compilation requires compact run tables')
            dispatch.write(line);line=inp.readline()
        if relative_entries:
            dispatch.write(f'extern const int32_t entry_offsets[{wrappers}];\n')
            dispatch.write('static inline Block entry_at(size_t i){return (Block)((uintptr_t)&entry_offsets[i]+(uintptr_t)(intptr_t)entry_offsets[i]);}\n')
        else:
            dispatch.write(f'extern const Block entry_functions[{wrappers}];\n')
        assembly=directory/'entries.S'
        with assembly.open('w') as out:
            symbol='entry_offsets' if relative_entries else 'entry_functions'
            section='.rodata,"a",@progbits' if relative_entries else '.data.rel.ro.local,"aw",@progbits'
            out.write(f'.section {section}\n.p2align {2 if relative_entries else 3}\n.globl {symbol}\n.hidden {symbol}\n.type {symbol},@object\n{symbol}:\n')
            count=0
            # R_X86_64_PC32 resolves at static link; overflow must fail.
            directive=('.long %s - .\n' if relative_entries else '.quad %s\n')
            for line in inp:
                if line=='};\n':break
                match=POINTER.fullmatch(line)
                if match is None:require(False,'invalid pointer table row')
                out.write(directive % match[1]);count+=1
                if count>wrappers:require(False,'pointer table count mismatch')
            require(count==wrappers,'pointer table count mismatch')
            out.write(f'.size {symbol},.-{symbol}\n')
            require(inp.readline()=='static const uint32_t entry_words[]={\n','generated word table missing')
            dispatch.write(f'extern const uint32_t entry_words[{wrappers}];\n')
            out.write('.section .rodata,"a",@progbits\n.p2align 2\n.globl entry_words\n.hidden entry_words\n.type entry_words,@object\nentry_words:\n')
            count=0
            for line in inp:
                if line=='};\n':break
                match=WORD.fullmatch(line)
                if match is None or int(match[1])>0xffffffff:require(False,'invalid word table row')
                out.write('.long '+match[1]+'\n');count+=1
                if count>wrappers:require(False,'word table count mismatch')
            require(count==wrappers,'word table count mismatch')
            out.write('.size entry_words,.-entry_words\n.section .note.GNU-stack,"",@progbits\n')
        lookup_rewrites=0
        for line in inp:
            if relative_entries and 'entry_functions[' in line:
                old='return slot<r->count?entry_functions[r->first+slot]:NULL;'
                require(old in line,'unexpected relative entry lookup')
                line=line.replace(old,'return slot<r->count?entry_at(r->first+slot):NULL;')
                lookup_rewrites+=1
            dispatch.write(line)
        require(not relative_entries or lookup_rewrites==1,'relative entry lookup missing')
    return [*parts,directory/'dispatch.c',assembly]


def _compile_pending(compile_one, pairs, jobs):
    if jobs == 1:
        for pair in pairs:
            compile_one(pair)
        return
    pairs=iter(pairs)
    # Executor.map eagerly submits every unit on older Python versions.
    # Keep at most one outstanding Future per worker, without serializing
    # independent units behind the slowest compile in the initial batch.
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        pending={pool.submit(compile_one,pair) for pair in islice(pairs,jobs)}
        try:
            while pending:
                done,pending=wait(pending,return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
                pending.update(pool.submit(compile_one,pair)
                               for pair in islice(pairs,len(done)))
        finally:
            for future in pending:
                future.cancel()


def compile_split(source, output, compiler, flags, unit_bytes, jobs=1, *, relative_entries=False, linker=None):
    """One bounded compile per body unit, then one shared-library link."""
    require(type(jobs) is int and 1<=jobs<=8,'invalid split compiler job count')
    require(linker in (None,'lld'),'unsupported split linker')
    source=Path(source).resolve();output=Path(output).resolve()
    # The generated state and entry wrappers are intentionally local to this DSO.
    require('-fPIC' in flags and '-fvisibility=hidden' in flags,'split compilation requires hidden PIC code')
    compile_flags=[f for f in flags if f!='-shared']
    with tempfile.TemporaryDirectory(prefix='native-units-',dir=source.parent) as d:
        directory=Path(d);parts=split(source,directory,unit_bytes,relative_entries=relative_entries)
        objects=[p.with_suffix('.o') for p in parts]
        def compile_one(pair):
            p,obj=pair
            args=compile_flags if p.suffix=='.c' else ['-fPIC']
            subprocess.run([compiler,*args,'-I'+str(source.parent),'-c',p.name,'-o',obj.name],cwd=directory,check=True,timeout=600)
            # The private split source is no longer needed once its object
            # exists. Don't retain a second copy of image.c through linking.
            p.unlink()
        _compile_pending(compile_one,zip(parts,objects),min(jobs,len(parts)))
        # A response file avoids platform argv limits on thousands of units.
        (directory/'objects.rsp').write_text('\n'.join(p.name for p in objects)+'\n')
        subprocess.run([compiler,'-shared',*(['-fuse-ld=lld'] if linker=='lld' else []),'-Wl,-z,defs','@objects.rsp','-o',str(output)],cwd=directory,check=True,timeout=600)
        return len(parts)-2
