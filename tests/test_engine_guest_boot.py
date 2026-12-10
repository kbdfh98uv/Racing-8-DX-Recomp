#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Boot an original synthetic ExeFS through the actual strict engine, not a host harness."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
from test_exported_nso_pipeline import nso
from validate_aot_coverage import validate


def metadata():
    # Unsigned, original synthetic application NPDM; no commercial program ID.
    h = bytearray(0x400)
    h[:4] = b'META'
    h[0xc], h[0xe], h[0xf] = 7, 0x2c, 0  # A64, 39-bit, priority 44, core 0
    struct.pack_into('<I', h, 0x1c, 0x100000)
    h[0x20:0x2e] = b'Original AOT\0\0'
    aci, acid = 0x80, 0x100
    struct.pack_into('<4I', h, 0x70, aci, 0x80, acid, 0x280)
    h[aci:aci+4] = b'ACI0'
    h[acid+0x200:acid+0x204] = b'ACID'
    tid = 0x010000000000abcd
    struct.pack_into('<Q', h, aci+0x10, tid)
    struct.pack_into('<QQ', h, acid+0x210, tid, tid)
    struct.pack_into('<6I', h, aci+0x20, 0x380, 0x1c, 0, 0, 0x60, 4)
    struct.pack_into('<6I', h, acid+0x220, 0x3a0, 0x2c, 0, 0, 0, 0)
    struct.pack_into('<I', h, aci+0x60, 0x030043f7)  # default thread capability
    return bytes(h)



# The generated fixture's writable segment starts at 0x2000. Leave MOD0,
# the dynamic table and text intact when selecting the second target.
POINTER_SEED = 0x60


def adr(rd, pc, address):
    offset = address - pc
    assert 0 <= rd < 31 and -(1 << 20) <= offset < (1 << 20)
    imm = offset & 0x1fffff
    return 0x10000000 | ((imm & 3) << 29) | ((imm >> 2) << 5) | rd


def dispatch_fixture():
    # rtld nominal layout: main is three pages above rtld. Materialize
    # that address, add a writable selector, and store the three linked
    # pointers in guest RW memory before loading and branching through them.
    return (
        0x14000002, 0x1000,
        adr(1, 8, 0x3000), adr(2, 12, 0x2000 + POINTER_SEED),
        0xf9400043,  # LDR X3,[X2] (selector)
        0x8b030021,  # ADD X1,X1,X3
        0x91002044,  # ADD X4,X2,#8
        0x91004045,  # ADD X5,X2,#16
        0xf9000085,  # STR X5,[X4]
        0x91006046,  # ADD X6,X2,#24
        0xf90000a6,  # STR X6,[X5]
        0xf90000c1,  # STR X1,[X6]
        0xf9400081,  # LDR X1,[X4]
        0xf9400021,  # LDR X1,[X1]
        0xf9400021,  # LDR X1,[X1]
        0xd61f0020,  # BR X1
    )


def cache_type_fixture(expected_low):
    # Choose a different native entry if CTR_EL0 differs from the Cortex-A57
    # value. Both destinations are valid: the dispatch trace proves which
    # branch the generated guest actually took, not merely that it booted.
    return (
        0x14000002, 0x1000,
        0xd53b0020,  # MRS X0,CTR_EL0
        0xd2800001 | (expected_low << 5),  # MOVZ X1,#expected_low
        0xf2b08881,  # MOVK X1,#0x8444,LSL #16
        0xeb01001f,  # CMP X0,X1
        adr(2, 24, 0x3008),
        adr(3, 28, 0x3000),
        0x9a830041,  # CSEL X1,X2,X3,EQ
        0xd61f0020,  # BR X1
    )


def retarget_fixture(raw, target_offset):
    changed = bytearray(raw)
    file_offset, va, size = struct.unpack_from('<3I', changed, 0x30)
    assert va == 0x2000 and POINTER_SEED + 32 <= size
    assert file_offset + size == len(changed)
    struct.pack_into('<Q', changed, file_offset + POINTER_SEED, target_offset)
    changed[0xe0:0x100] = hashlib.sha256(changed[file_offset:file_offset + size]).digest()
    return changed

def run(argv, env):
    subprocess.run([str(x) for x in argv], env=env, check=True, timeout=120,
                   stdout=subprocess.DEVNULL)



def run_until_native_abort(argv, env, cwd, stdout, coverage, engine_log,
                           terminal_pattern=r'native kernel: thread \d+ stopped at pc 0x[0-9a-f]+ \(abort\)'):
    # Strict mode aborts the guest thread, not necessarily the frontend.
    # Wait for the engine's terminal evidence before cleaning up the process
    # we own; timeout's SIGKILL/124 exit behavior is not an engine result.
    process = subprocess.Popen(argv, env=env, cwd=cwd, stdout=stdout,
                               stderr=subprocess.STDOUT, start_new_session=True)
    deadline = time.monotonic() + 15
    try:
        while time.monotonic() < deadline:
            status = process.poll()
            if status not in (None, 0):
                raise RuntimeError(f'engine exited before test cleanup: {status}')
            if coverage.is_file() and engine_log.is_file():
                report = coverage.read_text(errors='replace')
                trace = engine_log.read_text(errors='replace')
                if ('=== END RECOMP EXECUTION COVERAGE ===' in report and
                        re.search(terminal_pattern, trace)):
                    return
            if status is not None:
                raise RuntimeError('engine exited without native abort evidence')
            time.sleep(0.05)
        raise TimeoutError('engine did not report a native thread abort')
    finally:
        if process.poll() is None:
            for sig, wait in ((signal.SIGTERM, 2), (signal.SIGKILL, 3)):
                try:
                    os.killpg(process.pid, sig)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=wait)
                    break
                except subprocess.TimeoutExpired:
                    if sig == signal.SIGKILL:
                        raise

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--engine', required=True, type=Path)
    p.add_argument('--exporter', required=True, type=Path)
    p.add_argument('--version', required=True)
    p.add_argument('--evidence-dir', type=Path, help='optional new directory for synthetic reports and logs')
    args = p.parse_args()
    engine, exporter = args.engine.resolve(), args.exporter.resolve()
    if args.evidence_dir:
        args.evidence_dir = args.evidence_dir.resolve()
        args.evidence_dir.mkdir(parents=True, exist_ok=False)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryDirectory(prefix='kart-real-engine-') as tmp:
        root = Path(tmp)
        exefs, romfs, out = root/'exefs', root/'romfs', root/'out'
        exefs.mkdir(); romfs.mkdir()
        (romfs/'test.txt').write_text('Original synthetic fixture\n')
        # main: branch over MOD0 pointer; ADD X0,X0,#1; B back to ADD.
        # Both its entry and the loop at +8 are exported native entries.
        for name, words in {'rtld': dispatch_fixture(),
                            'main': (0x14000002,0x1000,0x91000400,0x17ffffff)}.items():
            (exefs/name).write_bytes(nso(name, words)[0])
        (exefs/'main.npdm').write_bytes(metadata())
        env = {k:v for k,v in os.environ.items() if not k.startswith(('KARTRECOMP_', 'RECOMP_', 'SUYU_', 'YUZU_'))}
        env.update(HOME=str(root/'export-home'), XDG_DATA_HOME=str(root/'export-data'),
                   XDG_CONFIG_HOME=str(root/'export-config'), XDG_CACHE_HOME=str(root/'export-cache'))
        run([exporter,'--exefs',exefs,'--out',out], env)
        manifest = {'engineVersion':args.version,'update':'4.0.1','modules':['rtld','image']}
        bundles = {}
        for fast in (False, True):
            label = 'fast' if fast else 'baseline'
            bundle = root/(label+'-modules'); bundle.mkdir(); bundles[fast] = bundle
            (bundle/'module.json').write_text(json.dumps(manifest))
            flags = '-DRECOMP_DIRECT_MEM=1 -DRECOMP_GUARD_WHOLE=1' if fast else ''
            for name in ('rtld','main'):
                target = 'recompiled_'+('image' if name=='main' else name)
                build = out/name/label
                run(['cmake','-S',out/name,'-B',build,'-DRECOMP_BUILD_STATIC_LIB=OFF',
                     '-DCMAKE_BUILD_TYPE=Release','-DCMAKE_C_FLAGS='+flags],env)
                run(['cmake','--build',build,'--target',target,'-j2'],env)
                shutil.copyfile(build/('lib'+target+'.so'),bundle/(target+'.so'))
        corrupt = root/'corrupt-exefs'; shutil.copytree(exefs, corrupt)
        changed = bytearray((corrupt/'main').read_bytes())
        struct.pack_into('<I',changed,0x100,0x14000003)
        changed[0xa0:0xc0] = hashlib.sha256(changed[0x100:0x110]).digest()
        (corrupt/'main').write_bytes(changed)

        def data_variant(label, target_offset):
            variant = root/(label+'-exefs')
            shutil.copytree(exefs, variant)
            rtld_file = variant/'rtld'
            rtld_file.write_bytes(retarget_fixture(rtld_file.read_bytes(), target_offset))
            return variant/'main'

        def boot(label, fast, image, bad=False, target_offset=0, missing_target=False,
                 module_dir=None, system_fault=None):
            case = root/label; case.mkdir()
            for name in ('home','data','config','cache'):
                (case/name).mkdir()
            coverage = case/'coverage.txt'; log = case/'boot.log'
            boot_env = dict(env, HOME=str(case/'home'), XDG_DATA_HOME=str(case/'data'),
                            XDG_CONFIG_HOME=str(case/'config'), XDG_CACHE_HOME=str(case/'cache'),
                            KARTRECOMP_APP_NAME='kartrecomp', KARTRECOMP_DECRYPTED='1',
                            KARTRECOMP_ROMFS_DIR=str(romfs), KARTRECOMP_VERIFY_BOOT='1',
                            KARTRECOMP_NATIVE_GPU='off', KARTRECOMP_NO_MODS='1',
                            SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy',
                            SUYU_RECOMP_COVERAGE_PATH=str(coverage))
            engine_log = case/'data/kartrecomp/log/suyu_log.txt'
            argv = [str(engine),'--module-dir',str(module_dir if module_dir is not None else bundles[fast]),str(image)]
            process_error = None
            with log.open('wb') as f:
                if missing_target or system_fault is not None:
                    try:
                        if system_fault is not None:
                            run_until_native_abort(argv,boot_env,case,f,coverage,engine_log,
                                terminal_pattern=r"SE1 guest process exception:")
                        else:
                            run_until_native_abort(argv,boot_env,case,f,coverage,engine_log)
                    except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:
                        process_error = exc
                else:
                    result = subprocess.run(['timeout','-k','2' if bad else '30','5' if bad else '10',*argv],
                                            env=boot_env,cwd=case,stdout=f,stderr=subprocess.STDOUT,timeout=50)
            text = log.read_text(errors='replace')
            if engine_log.is_file():
                text += '\n'+engine_log.read_text(errors='replace')
            if args.evidence_dir:
                shutil.copyfile(log,args.evidence_dir/(label+'.log'))
                if engine_log.is_file():
                    shutil.copyfile(engine_log,args.evidence_dir/(label+'-engine.log'))
                if coverage.is_file():
                    shutil.copyfile(coverage,args.evidence_dir/(label+'-coverage.txt'))
            if process_error is not None:
                raise RuntimeError(f'{label}: {process_error}\n{text[-4000:]}') from process_error
            if bad:
                assert result.returncode == 86, (label,result.returncode,text[-4000:])
                assert "recompiled module 'main' does not match the game's code" in text or "not the code the recompiled module 'main'" in text
                assert 'Early static dispatch #0:' not in text
                print('PASS GW1 rejected modified NSO before native dispatch',flush=True)
                return
            if not missing_target and system_fault is None:
                assert result.returncode==124, (label,result.returncode,text[-4000:])
                assert 'system.Load returned: 0' in text
            report = coverage.read_text()
            modules=re.findall(r'^\s*(0x[0-9a-fA-F]+)\s+(rtld|main)\s*$',report,re.M)
            assert [name for _,name in modules]==['rtld','main']
            rtld,main_base=(int(addr,16) for addr,_ in modules)
            assert main_base-rtld==0x3000
            assert f'Early static dispatch #0: pc={rtld:#x}' in text
            if system_fault is not None:
                offset, word, kind, op, address = system_fault
                fault_pc = main_base + offset
                if isinstance(address, tuple):
                    address = main_base + address[0]
                event = rf"SE1 guest process exception: thread=\d+ pc={fault_pc:#x} word={word:#x} kind={kind} op={op} address={address:#x}"
                trace = engine_log.read_text(errors="replace")
                assert len(re.findall(event, trace)) == 1, (label, trace[-4000:])
                assert trace.count("SE1 guest process exception:") == 1
                assert "no JIT fallback available" not in trace
                blocks = validate(report)
                print(f"PASS real engine {label}: {blocks} native blocks; precise terminal SE1 event; zero transitions",flush=True)
                return
            target = main_base + target_offset
            assert f'Early static return #0: pc={target:#x},' in text
            assert re.search(rf'Early static dispatch #1: pc={target:#x}(?=[^0-9a-fA-F]|$)', text)
            if fast:
                guard=text.index('whole-image code guard: 2 module(s) verified')
                direct=text.index('direct memory: 2 module(s) read')
                dispatch=text.index('Early static dispatch #0:')
                assert guard<direct<dispatch
            if missing_target:
                # The legacy static -> JIT counter records a lookup miss
                # even when strict mode refuses the fallback. Require the
                # terminal diagnostic and never use this report as success
                # evidence for the normal zero-miss coverage validator.
                assert f'no JIT fallback available at PC {target:#x}; thread cannot continue' in text
                assert 'strict mode - refusing to fall back to the JIT' in text
                assert re.search(rf'native kernel: thread \d+ stopped at pc {target:#x} \(abort\)', text)
                assert 'Early static dispatch #2:' not in text
                assert re.findall(r'^ *static -> JIT *: *(.*)$',report,re.M)==[
                    '1 (1 lookup miss, 0 unimplemented opcode)']
                assert re.findall(r'^ *JIT -> static *: *(.*)$',report,re.M)==['0']
                assert re.findall(r'^ *threads killed with no JIT fallback *: *(.*)$',report,re.M)==['1']
                assert re.findall(r'^ *unresolved import traps *: *(.*)$',report,re.M)==['0']
                print(f'PASS real engine {label}: refused main+{target_offset} without JIT fallback',flush=True)
                return
            blocks=validate(report)
            print(f'PASS real engine {label}: {blocks} observed native blocks; rtld -> main+{target_offset}; zero transitions',flush=True)

        boot('baseline',False,exefs/'main')
        boot('fast',True,exefs/'main')
        boot('retargeted',True,data_variant('retargeted',8),target_offset=8)
        for label,offset in (('unaligned',9),('no-native-entry',16)):
            boot(label,True,data_variant(label,offset),target_offset=offset,missing_target=True)
        boot('corrupt',True,corrupt/'main',True)

        # No acceptance stamp is published by build_bundle. Only this test's
        # own synthetic modules get a manifest in its temporary boot directory.
        builder = Path(__file__).resolve().parents[1]/'recompiler/build_bundle.py'
        for label, expected_low, target_offset in (
                ('candidate-cg1-match', 0xc004, 8),
                ('candidate-cg1-mismatch', 0xc005, 0)):
            fixture = root/(label+'-exefs')
            shutil.copytree(exefs,fixture)
            (fixture/'rtld').write_bytes(nso('rtld',cache_type_fixture(expected_low))[0])
            candidate = root/(label+'-modules')
            run([sys.executable,builder,'--exefs',fixture,'--out',candidate,
                 '--candidate','--engine-version',args.version,'--update','4.0.1',
                 '--expected-module','rtld','--expected-module','main',
                 '--guest-cpu','cortex-a57','--profile','n100'],env)
            report = json.loads((candidate/'bundle.candidate.json').read_text())
            assert report['required_features'] == 67 and not report['engine_compatible']
            shutil.copyfile(candidate/'module.candidate.json',candidate/'module.json')
            boot(label,False,fixture/'main',target_offset=target_offset,module_dir=candidate)

        # SE1 exercises real loader negotiation, authoritative cache callbacks,
        # guard invalidation and retail terminal process delivery. Both
        # fixtures are compiled by the first-party translator, not the fork.
        # clang --target=aarch64-linux-gnu assembled these original guest
        # instructions. Every failed assertion branches to a distinct UDF PC.
        # The terminal success event therefore proves observed guest memory
        # values and status registers, not merely compilation or boot.
        exclusive_words = (
            0x14000002, 0x1000, adr(1,8,0x2060),
            0xd2800122, 0xf9000022, 0xc85ffc23, 0xf100247f, 0x54000481,
            0x91000463, 0xc804fc23, 0x35000424, 0xc8dffc25, 0xf10028bf,
            0x540003c1, 0xc85f7c23, 0xd5033f5f, 0xc8047c22, 0x34000344,
            0xf9400025, 0xf10028bf, 0x540002e1, 0xc85f7c23, 0x91002026,
            0xc8047cc2, 0x34000264, 0xc8047c22, 0x34000224, 0xf9400025,
            0xf10028bf, 0x540001c1, 0xc85f7c23, 0xd2800227, 0xf9000027,
            0xc8047c22, 0x34000124, 0xf9400025, 0xf10044bf, 0x540000c1,
            0xc89ffc22, 0xc8dffc25, 0xf10024bf, 0x54000041, 0, 1)
        cases = (
            ('candidate-exclusive-status', exclusive_words, (168,0,0,7,0)),
            ('candidate-exclusive-unmapped', (
                0x14000002,0x1000,0xd2800001,0xc85f7c23,0),
                (12,0xc85f7c23,1,8,0)),
            ('candidate-ldar-unmapped', (
                0x14000002,0x1000,0xd2800001,0xc8dffc23,0),
                (12,0xc8dffc23,1,10,0)),
            ('candidate-stlr-unmapped', (
                0x14000002,0x1000,0xd2800001,0xc89ffc22,0),
                (12,0xc89ffc22,1,11,0)),
            ('candidate-stlr-readonly', (
                0x14000002,0x1000,adr(1,8,8),0xc89ffc22,0),
                (12,0xc89ffc22,2,11,(8,))),
            ('candidate-se1-all', (
                0x14000002, 0x1000, adr(1,8,0x2061),
                0xd5033f9f, 0xd50b7e21, 0xd50b7b21,
                0xd5033b9f, 0xd50b7521, 0xd5033fdf,
                0, 0x14000000), (36,0,0,7,0)),
            ('candidate-se1-unmapped', (
                0x14000002, 0x1000, 0xd2800001,
                0xd50b7b21, 0x14000000), (12,0xd50b7b21,1,5,0)),
        )
        # Misalignment on a mapped data address must queue the original
        # instruction, not reach a memory callback or the following UDF.
        cases += tuple(
            (label, (0x14000002,0x1000,adr(1,8,0x2061),word,0),
             (12,word,3,op,(0x2061,)))
            for label, word, op in (
                ('candidate-ldxr-misaligned',0xc85f7c23,8),
                ('candidate-stxr-misaligned',0xc8047c22,9),
                ('candidate-ldar-misaligned',0xc8dffc23,10),
                ('candidate-stlr-misaligned',0xc89ffc22,11),
                ('candidate-ldxp-misaligned',0xc87f1023,8),
                ('candidate-stxp-misaligned',0xc8251023,9)))
        for label, words, fault in cases:
            fixture = root/(label+'-exefs')
            shutil.copytree(exefs,fixture)
            (fixture/'rtld').write_bytes(nso('rtld',(
                0x14000002,0x1000,adr(1,8,0x3000),0xd61f0020))[0])
            (fixture/'main').write_bytes(nso('main',words)[0])
            candidate = root/(label+'-modules')
            run([sys.executable,builder,'--exefs',fixture,'--out',candidate,
                 '--candidate','--engine-version',args.version,'--update','4.0.1',
                 '--expected-module','rtld','--expected-module','main',
                 '--guest-cpu','cortex-a57','--profile','n100',
                 '--candidate-system-events'],env)
            report = json.loads((candidate/'bundle.candidate.json').read_text())
            assert report['required_features'] == 131 and not report['engine_compatible']
            shutil.copyfile(candidate/'module.candidate.json',candidate/'module.json')
            boot(label,False,fixture/'main',module_dir=candidate,system_fault=fault)


if __name__=='__main__':
    main()
