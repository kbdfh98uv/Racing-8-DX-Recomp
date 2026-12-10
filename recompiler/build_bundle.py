#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a first-party experimental native ExeFS bundle, without Suyu.
Optional candidate mode emits production ABI6 interfaces and a schema preview.
Neither mode publishes an engine acceptance manifest.
"""
import argparse
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import shutil
import subprocess
from inspect_image import parse, ImageError, require, LIMIT
from emit_c import CANDIDATE_BASE_FEATURES, generate
from flow_decode import GUEST_CTR_EL0
from cfg import DEFAULT_MAX_INSTRUCTIONS, coverage_summary
from relocate import plan
from relocation_roots import roots_from_plan
from root_index import read_root_index
from unwind_roots import embedded_root_inventory
from native_entry_map import entry_map
from negligence import selected_plan
from compile_units import compile_split, MIN_UNIT, MAX_UNIT

NAMES=('rtld','main',*(f'subsdk{i}' for i in range(10)),'sdk')

def digest(path):
    # Ubuntu 22.04 CI uses Python 3.10, before hashlib.file_digest.
    h=hashlib.sha256()
    buffer=memoryview(bytearray(256*1024))
    with path.open('rb') as f:
        while (count:=f.readinto(buffer)):
            h.update(buffer[:count])
    return h.hexdigest()

def write_report(path, metadata):
    """Preserve the pretty JSON format without staging the full report."""
    chunks=json.JSONEncoder(sort_keys=True,indent=2).iterencode(metadata)
    with path.open('w',encoding='utf-8') as stream:
        # Batch short tokens to avoid a write call for every key and value.
        while batch:=list(islice(chunks,4096)):
            stream.write(''.join(batch))
        stream.write('\n')

def read_module(path):
    require(path.is_file() and not path.is_symlink(),'invalid module file')
    with path.open('rb') as stream:
        raw=stream.read(LIMIT+1)
    require(len(raw)<=LIMIT,'module too large')
    return raw

def build(exefs, output, cc='cc', roots=None, validate_relocations=False, *,
          candidate=None, profile='portable', root_index=None,
          max_instructions=DEFAULT_MAX_INSTRUCTIONS, relocation_roots=None, guest_cpu=None,
          embedded_roots=False, abi_switch_roots=False, full_text_candidates=False, hosted_system=False, unit_source_bytes=0, compile_jobs=1, certification_build=False, relative_entries=False, split_linker=None, negligence_catalog=None, negligence_profile=None, candidate_system_events=False):
    require(type(max_instructions) is int and max_instructions>0,'invalid instruction budget')
    require(guest_cpu is None or guest_cpu in GUEST_CTR_EL0,'unknown guest CPU profile')
    require(not hosted_system or guest_cpu=='cortex-a57','hosted system requires Cortex-A57 profile')
    require(not hosted_system or candidate is None,'hosted system is experimental only')
    require(not candidate_system_events or (candidate is not None and guest_cpu=='cortex-a57'),
            'candidate system events require ABI6 candidate and Cortex-A57 profile')
    require(type(unit_source_bytes) is int and (unit_source_bytes==0 or MIN_UNIT<=unit_source_bytes<=MAX_UNIT),'invalid compile unit byte bound')
    require(type(compile_jobs) is int and 1<=compile_jobs<=8,'invalid split compiler job count')
    require(not unit_source_bytes or (full_text_candidates and (candidate is None or candidate_system_events)),
            'split compilation requires full-text candidates and explicit candidate system events for ABI6')
    require(not certification_build or (unit_source_bytes and ((hosted_system and candidate is None) or candidate_system_events)),
            'certification build requires hosted or explicit SE1 candidate split compilation')
    require(not relative_entries or unit_source_bytes,'relative entries require split compilation')
    require(split_linker in (None,'lld') and (split_linker is None or unit_source_bytes),'invalid split linker')
    require(relocation_roots in (None,'plt','all'),'invalid relocation root policy')
    require(not abi_switch_roots or embedded_roots,'ABI switch candidates require embedded roots')
    require(not full_text_candidates or embedded_roots,'full text candidates require embedded roots')
    require(not embedded_roots or root_index is None,'embedded roots cannot be combined with an external index')
    if relocation_roots is not None:validate_relocations=True
    exefs=Path(exefs).resolve(strict=True); output=Path(output)
    require(not output.is_symlink(),'output is a symlink')
    output=output.resolve()
    require(exefs.is_dir(),'expected ExeFS directory')
    require(not output.exists() and not output.is_symlink(),'output already exists')
    require(not output.is_relative_to(exefs),'output must be outside input directory')
    require((exefs/'main').is_file(),'missing main NSO')
    roots=roots or {}
    require(all(k in NAMES for k in roots),'unknown module root name')
    sources=[]
    for name in NAMES:
        src=exefs/name
        if src.exists() or src.is_symlink():
            require(src.is_file() and not src.is_symlink(),f'invalid module {name}')
            require(src.stat().st_size<=LIMIT,f'module too large: {name}')
            sources.append((name,src))
    require(set(roots).issubset({n for n,_ in sources}),'root supplied for absent module')
    negligence=selected_plan(negligence_catalog,negligence_profile,exefs)
    require(negligence is None or (candidate is None and root_index is None),'NEGLIGENCE requires experimental embedded analysis, not production or external roots')
    if negligence is not None:validate_relocations=True
    candidate_payload=None
    candidate_features=CANDIDATE_BASE_FEATURES
    if candidate is not None:
        # Local import avoids a dependency cycle with the manifest inventory.
        from production_manifest import render_manifest
        engine_version,update,expected=candidate
        expected=tuple(expected)
        candidate_payload=render_manifest(engine_version,update,expected,
                                          (n for n,_ in sources))
        validate_relocations=True
    # Validate optional root sources and relocation inputs before selecting a
    # compiler or creating output. Pin the original bytes across both passes.
    relocation_report=None; validated_hashes={}; indexed_roots={}; index_reports={}; embedded_reports={}
    initial_roots={}; initial_root_report=None
    if root_index is not None:
        root_index=Path(root_index).resolve(strict=True)
        require(root_index.is_dir(),'expected root index directory')
        require(not output.is_relative_to(root_index),'output must be outside root index directory')
    if validate_relocations or root_index is not None or embedded_roots:
        images=[];mapped=0
        for name,src in sources:
            raw=read_module(src)
            validated_hashes[name]=hashlib.sha256(raw).hexdigest()
            im=parse(raw)
            require(im.kind=='NSO0',f'expected NSO0 for {name}')
            if negligence is not None:negligence.apply(name,raw,im)
            if root_index is not None:
                indexed_roots[name],index_reports[name]=read_root_index(root_index,name,raw,im,'fde')
            if embedded_roots:
                embedded=embedded_root_inventory(im)
                fde,plt,pads=embedded['fde_roots'],embedded['plt_roots'],embedded['landing_pads']
                indexed_roots[name]=fde.union(plt,pads)
                embedded_reports[name]=dict(fde=len(fde),plt=len(plt),landing_pads=len(pads),
                    unique_roots=len(indexed_roots[name]),
                    provenance='embedded-entry-candidates-not-runtime-reachability')
                del embedded,fde,plt,pads
            if validate_relocations:
                mapped+=sum(seg.memsz for seg in im.segments)
                require(mapped<=LIMIT,'combined mapped images exceed limit')
                images.append((name,im))
            del raw,im
        if validate_relocations:
            mappings,size,regions,writes=plan(images)
            relocation_report=dict(mapped_bytes=size,writes=len(writes))
            if relocation_roots is not None:
                initial_roots,counts=roots_from_plan(mappings,writes,relocation_roots)
                initial_root_report=dict(policy=relocation_roots,counts=counts,
                                         provenance='initial-pointers-not-proven-dynamic-edges')
            del images,mappings,regions,writes
    # Keep the portable ISA baseline even for the N100 tuning profile.
    require(profile in ('portable','n100'),'unknown compilation profile')
    # This tool targets the portable x86-64 baseline with GCC or Clang.
    compiler=shutil.which(cc)
    require(compiler is not None,'C compiler not found')
    triple=subprocess.check_output([compiler,'-dumpmachine'],text=True,timeout=15).strip()
    require(triple.startswith('x86_64') and ('linux' in triple or 'mingw' in triple),
            f'unsupported compiler target: {triple}')
    require(not unit_source_bytes or 'linux' in triple,'split compilation is Linux x86-64 only')
    suffix='.dll' if 'mingw' in triple else '.so'
    flags=['-std=c11','-O0' if certification_build else '-O2','-march=x86-64','-fno-fast-math','-ffp-contract=off','-shared']
    if profile=='n100':flags+=['-mtune=alderlake','-DKART_AOT_PACKED_FP32']
    if suffix=='.so':flags+=['-fPIC','-fvisibility=hidden']
    output.mkdir(parents=True,exist_ok=False)
    try:
        entries=[]
        for name,src in sources:
            raw=read_module(src)
            input_hash=hashlib.sha256(raw).hexdigest()
            if validated_hashes:
                preflight=('relocation' if validate_relocations else
                           'embedded roots' if embedded_roots else 'root index')
                require(input_hash==validated_hashes[name],f'input changed after {preflight} preflight: {name}')
            im=parse(raw)
            require(im.kind=='NSO0',f'expected NSO0 for {name}')
            if negligence is not None:negligence.apply(name,raw,im)
            seeds=roots.get(name,())
            if root_index is not None or embedded_roots or relocation_roots is not None:
                seeds=sorted(set(seeds).union(indexed_roots.get(name,()),initial_roots.get(name,())))
            del raw
            dest=output/name;dest.mkdir()
            c=dest/'image.c'
            with c.open('w',encoding='utf-8',newline='\n') as stream:
                _,graph=generate(im,seeds,production_candidate=candidate is not None,
                                 local_chains=profile=='n100',max_instructions=max_instructions,
                                 guest_cpu=guest_cpu,compact_graph=True,source_stream=stream,abi_switch_roots=abi_switch_roots,full_text_candidates=full_text_candidates,hosted_system=hosted_system,candidate_system_events=candidate_system_events)
            if candidate is not None:candidate_features|=graph['candidate_required_features']
            translated,blocks=len(graph['instructions']),len(graph['blocks'])
            entry=im.entry
            metadata=im.report()
            metadata.update(dict(translated=translated,blocks=blocks,
                                 unresolved=graph['unresolved'],complete=False,
                                 coverage=coverage_summary(im,graph)))
            if abi_switch_roots:metadata['abi_switch_candidates']=graph['abi_switch_candidates']
            if full_text_candidates:
                metadata['full_text_candidates']=graph['full_text_candidates']
                metadata['native_entry_map']=entry_map(im,graph)
                require(metadata['native_entry_map']['supported']==translated,'entry map count mismatch')
            del im,graph
            if root_index is not None:metadata['root_index']=index_reports[name]
            if embedded_roots:metadata['embedded_roots']=embedded_reports[name]
            if relocation_roots is not None:metadata['relocation_root_count']=len(initial_roots[name])
            header=dest/'aot_context.h'
            shutil.copyfile(Path(__file__).with_name('aot_context.h'),header)
            report=dest/'image.json'
            write_report(report,metadata)
            # Do not retain the graph, generated C, or metadata JSON while
            # the system compiler is allocating its own working set.
            del metadata
            native=output/('recompiled_'+('image' if name=='main' else name)+suffix)
            if unit_source_bytes:
                compile_split(c,native,compiler,flags,unit_source_bytes,compile_jobs,relative_entries=relative_entries,linker=split_linker)
            else:
                subprocess.run([compiler,*flags,str(c),'-o',str(native)],check=True,timeout=600)
            entries.append(dict(name=name,filename=native.name,entry=entry,
                input_sha256=input_hash,source_sha256=digest(c),
                context_sha256=digest(header),native_sha256=digest(native),metadata_sha256=digest(report),
                translated=translated,blocks=blocks))
        manifest=dict(format='kart-experimental-aot-1',guest_context_abi=6,
                      engine_compatible=False,coverage_complete=False,
                      compiler_target=triple,compiler_flags=flags,compiler_profile=profile,modules=entries)
        if negligence is not None:manifest['negligence']=negligence.manifest
        if guest_cpu is not None:manifest['guest_cpu']=guest_cpu
        if embedded_roots:manifest['embedded_roots']=True
        if abi_switch_roots:manifest['abi_switch_roots']=True
        if full_text_candidates:manifest['full_text_candidates']=True
        if hosted_system:manifest['hosted_system']=True
        if candidate_system_events:manifest['candidate_system_events']=True
        if unit_source_bytes:manifest['compile_units']=dict(source_bytes=unit_source_bytes,jobs=compile_jobs,relative_entries=relative_entries,linker=split_linker or 'default')
        if certification_build:manifest['certification_build']=True
        if relocation_report is not None:manifest['relocation_preflight']=relocation_report
        if initial_root_report is not None:manifest['relocation_roots']=initial_root_report
        report_name='bundle.experimental.json'
        if candidate is not None:
            from production_manifest import preview
            candidate_path=preview(output,engine_version,update,expected,suffix)
            require(candidate_path.read_bytes()==candidate_payload,'candidate schema changed during build')
            manifest['format']='kart-production-candidate-aot-1'
            manifest['candidate_manifest_sha256']=digest(candidate_path)
            manifest['required_features']=candidate_features # union across candidate modules
            report_name='bundle.candidate.json'
        (output/report_name).write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n',encoding='utf-8')
        return manifest
    except BaseException:
        # Only clean the directory this invocation created.
        shutil.rmtree(output)
        raise

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--exefs',type=Path,required=True);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--cc',default=os.environ.get('CC','cc'))
    p.add_argument('--profile',choices=('portable','n100'),default='portable',help='N100 uses Alder Lake scheduling tune without raising the x86-64 ISA baseline')
    p.add_argument('--root',action='append',default=[],help='module=address, e.g. main=0x100')
    p.add_argument('--max-instructions',type=int,default=DEFAULT_MAX_INSTRUCTIONS,
                   help='fail if any module exceeds this reachable instruction budget')
    root_sources=p.add_mutually_exclusive_group()
    root_sources.add_argument('--root-index',type=Path,help='private SHA-256-matched FDE/PLT hint directory for every supplied module')
    root_sources.add_argument('--embedded-roots',action='store_true',
                              help='seed validated embedded FDE, LSDA and standard PLT entries')
    p.add_argument('--validate-relocations',action='store_true',help='require experimental relocation preflight before compiling')
    p.add_argument('--relocation-roots',choices=('plt','all'),
                   help='seed candidate entries from initial pointers in a validated relocation plan')
    p.add_argument('--candidate',action='store_true',help='build ABI6 candidates, not launchable production modules')
    p.add_argument('--engine-version')
    p.add_argument('--update')
    p.add_argument('--expected-module',action='append',default=[],help='ordered authoritative NSO inventory (repeat)')
    p.add_argument('--guest-cpu',choices=GUEST_CTR_EL0,help='explicit guest cache type')
    p.add_argument('--abi-switch-roots',action='store_true',help='include independent ABI-hypothesis switch entries in the native dispatcher; no edge proof')
    p.add_argument('--full-text-candidates',action='store_true',help='compile all decoder-supported aligned text entries, without claiming runtime reachability')
    p.add_argument('--hosted-system',action='store_true',help='experimental coherent RAM and terminal undefined-instruction model; not production')
    p.add_argument('--candidate-system-events',action='store_true',help='opt-in SE1 ABI6 event candidates; unsupported by legacy engine')
    p.add_argument('--unit-source-bytes',type=int,default=0,help='opt-in bounded Linux experimental C units (0 = monolithic)')
    p.add_argument('--compile-jobs',type=int,default=1,help='maximum simultaneous bounded unit compilations (1-8)')
    p.add_argument('--certification-build',action='store_true',help='hosted or SE1 candidate split verification with -O0, not a performance build')
    p.add_argument('--relative-entries',action='store_true',help='split ELF signed PC-relative table entries; link fails if out of range')
    p.add_argument('--split-linker',choices=('lld',),help='explicit linker for experimental split builds')
    p.add_argument('--negligence-catalog',type=Path,help='private NEGLIGENCE catalog JSON or integration ZIP')
    p.add_argument('--negligence-profile',help='one explicit profile name or alias (visual-fix, clay, ultimate-rc1, microlod-rc2, ultra-low)')
    a=p.parse_args()
    try:
        roots={}
        for item in a.root:
            name,sep,addr=item.partition('=')
            require(sep and name in NAMES,'invalid --root; expected module=address')
            roots.setdefault(name,[]).append(int(addr,0))
        candidate=None
        if a.candidate:
            require(a.engine_version is not None and a.update is not None and a.expected_module,
                    'candidate requires engine version, update and expected inventory')
            candidate=(a.engine_version,a.update,a.expected_module)
        else:
            require(a.engine_version is None and a.update is None and not a.expected_module,
                    'candidate options require --candidate')
        manifest=build(a.exefs,a.out,a.cc,roots,a.validate_relocations,candidate=candidate,profile=a.profile,
                       root_index=a.root_index,max_instructions=a.max_instructions,
                       relocation_roots=a.relocation_roots,guest_cpu=a.guest_cpu,embedded_roots=a.embedded_roots,abi_switch_roots=a.abi_switch_roots,full_text_candidates=a.full_text_candidates,hosted_system=a.hosted_system,unit_source_bytes=a.unit_source_bytes,compile_jobs=a.compile_jobs,certification_build=a.certification_build,relative_entries=a.relative_entries,split_linker=a.split_linker,negligence_catalog=a.negligence_catalog,negligence_profile=a.negligence_profile,candidate_system_events=a.candidate_system_events)
        print(json.dumps(manifest,sort_keys=True,indent=2))
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        p.exit(2,f'build bundle: {exc}\n')

if __name__=='__main__':main()
