# SPDX-License-Identifier: GPL-3.0-or-later
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from audit_exefs import audit
from test_inspect_image import nso

def nso_with_exception_landing_pad(landing=8):
    # Original synthetic image: normal entry returns without entering the
    # second basic block, which is referenced only by its embedded LSDA.
    raw=bytearray(nso())
    text=struct.pack('<6I',0x14000002,0x1000,0xd2800540,0xd65f03c0,0xd2800580,0xd65f03c0)
    raw[0x100:0x110]=text
    for off,val in ((0x18,len(text)),(0x60,len(text)),(0x20,0x118),(0x30,0x218)):
        struct.pack_into('<I',raw,off,val)
    raw[0xa0:0xc0]=hashlib.sha256(text).digest()
    ro=bytearray(raw[0x118:0x218])
    struct.pack_into('<ii',ro,16,0x90,0xa4)
    struct.pack_into('<4sIIii',ro,0x90,b'\x01\x1b\x03\x3b',0xa8-0x94,1,8-0x1090,0xc8-0x90)
    struct.pack_into('<II',ro,0xa8,28,0)
    ro[0xb0:0xbb]=b'\x01zPLR\0\x01\x7c\x1e\x0b\x9c'
    ro[0xc3:0xc5]=b'\x1c\x1b'
    struct.pack_into('<IIiiBq',ro,0xc8,21,0xcc-0xa8,8-0x10d0,16,8,0xe8-0xd9)
    ro[0xe8:0xed]=b'\xff\x9c\x0f\x03\x0d'
    struct.pack_into('<IIIB',ro,0xed,0,4,landing,0)
    raw[0x118:0x218]=ro
    raw[0xc0:0xe0]=hashlib.sha256(ro).digest()
    return bytes(raw)


class AuditTests(unittest.TestCase):
    def test_embedded_roots_without_sidecar_preserve_mutable_plt_dispatch(self):
        raw=nso_with_exception_landing_pad()
        hdr,ro,rw=bytearray(raw[:0x100]),raw[0x118:0x218],bytearray(raw[0x218:])
        # No incoming edge reaches this stub; it is recoverable only from
        # the instruction pattern plus an actual matching JUMP_SLOT.
        text=raw[0x100:0x118]+struct.pack('<4I',0xd0000010,0xf9406211,0x91030210,0xd61f0220)
        for off,value in ((0x18,len(text)),(0x60,len(text)),(0x20,0x100+len(text)),
                          (0x30,0x200+len(text))):
            struct.pack_into('<I',hdr,off,value)
        struct.pack_into('<Q',rw,0x88,(1<<32)|1026)
        hdr[0xa0:0xc0]=hashlib.sha256(text).digest()
        hdr[0xe0:0x100]=hashlib.sha256(rw).digest()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'main').write_bytes(hdr+text+ro+rw)
            control=audit(root,strict_cfg=True,check_relocations=True)
            self.assertEqual(control['totals']['decoded_slots'],3)
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),
                 '--exefs',tmp,'--strict-cfg','--relocations','--embedded-roots']
            proc=subprocess.run(cmd,capture_output=True,text=True,timeout=15)
            self.assertEqual(proc.returncode,1,proc.stderr)
            report=json.loads(proc.stdout);m=report['modules'][0]
            self.assertTrue(report['embedded_roots'])
            self.assertIsNone(m['root_index'])
            self.assertEqual(m['embedded_roots']['fde']['supported'],1)
            self.assertEqual(m['embedded_roots']['plt']['supported'],1)
            self.assertEqual(m['embedded_landing_pads']['added_roots'],1)
            self.assertEqual(m['fde_range_coverage']['provenance'],
                             'embedded-fde-ranges-not-code-classification')
            self.assertEqual(m['coverage']['decoded_slots'],9)
            self.assertEqual(m['missing_target_counts'],{'indirect':1})
            self.assertEqual(report['initial_plt_target_counts'],{'initial-decoded':1})
            self.assertFalse(report['production_ready'])

    def test_embedded_plt_scan_ignores_bytes_without_matching_relocation(self):
        from inspect_image import Image, Segment
        from recover_targets import discover_plt_roots
        code=struct.pack('<4I',0x90000010,0xf9408211,0x91040210,0xd61f0220)
        for textflags,relocs,want in (
                ('rx',[dict(target=256,type=1026,symbol_index=1,addend=0)],{0}),
                ('r',[dict(target=256,type=1026,symbol_index=1,addend=0)],set()),
                ('rx',[dict(target=256,type=1025,symbol_index=1,addend=0)],set()),
                ('rx',[dict(target=264,type=1026,symbol_index=1,addend=0)],set()),
                ('rx',[dict(target=256,type=1026,symbol_index=1,addend=0),
                       dict(target=8,type=1027,symbol_index=0,addend=0)],set())):
            with self.subTest(flags=textflags,relocations=relocs):
                im=Image('NSO0',64,[Segment('text',0,code,len(code),textflags),
                                    Segment('entry',64,struct.pack('<I',0xd65f03c0),4,'rx'),
                                    Segment('got',256,bytes(16),16,'rw')])
                im.symbols=[dict(defined=False,name=''),dict(defined=False,name='imported')]
                im.relocations=relocs
                self.assertEqual(discover_plt_roots(im),want)

    def test_embedded_root_source_rejects_external_or_invalid_inputs(self):
        from inspect_image import ImageError
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'main').write_bytes(nso())
            with self.assertRaisesRegex(ImageError,'cannot be combined'):
                audit(root,root_index=root,embedded_roots=True)
            with self.assertRaisesRegex(ImageError,'cannot be combined'):
                audit(root,root_policy='all',embedded_roots=True)
            r=audit(root,embedded_roots=True)
            self.assertEqual(r['modules_error'],1)
            self.assertIn('eh_frame_hdr',r['modules'][0]['error'])
            self.assertEqual(audit(root)['modules_error'],0)

    def test_opt_in_embedded_landing_pads_add_independent_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            raw=nso_with_exception_landing_pad()
            (root/'main').write_bytes(raw)
            idx=root/'index'/'main';idx.mkdir(parents=True)
            (idx/'metadata.json').write_text(json.dumps(dict(module='main',
                                                sha256_original=hashlib.sha256(raw).hexdigest())))
            (idx/'functions.tsv').write_text('address\tend_inferred\tend_fde_verified\n8\t18\t18\n')
            old=audit(root,root_index=idx.parent,strict_cfg=True)['modules'][0]
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),
                 '--exefs',tmp,'--strict-cfg','--root-index',str(idx.parent),'--embedded-landing-pads']
            proc=subprocess.run(cmd,check=True,capture_output=True,text=True,timeout=15)
            report=json.loads(proc.stdout);new=report['modules'][0]
            self.assertNotIn('embedded_landing_pads',old)
            self.assertTrue(report['embedded_landing_pads'])
            self.assertFalse(report['production_ready'])
            self.assertEqual((old['coverage']['decoded_slots'],new['coverage']['decoded_slots']),(3,5))
            self.assertEqual((old['fde_range_coverage']['unclassified_inside'],
                              new['fde_range_coverage']['unclassified_inside']),(2,0))
            self.assertEqual(old['candidate_coverage'],new['candidate_coverage'])
            self.assertEqual(new['embedded_landing_pads'],dict(fde_ranges=1,added_roots=1,
                provenance='embedded-lsda-metadata-not-runtime-exception-coverage',
                coverage=dict(candidates=1,supported=1,unlowered=0,unknown=0,not_decoded=0)))

    def test_landing_pad_option_rejects_invalid_or_mismatched_metadata(self):
        from inspect_image import ImageError
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); idx=root/'index'/'main';idx.mkdir(parents=True)
            with self.assertRaisesRegex(ImageError,'require an external FDE index'):
                audit(root,embedded_landing_pads=True)
            for landing,end,message in ((8,'14','embedded FDE ranges differ'),
                                        (16,'18','invalid LSDA landing pad')):
                with self.subTest(landing=landing,end=end):
                    raw=nso_with_exception_landing_pad(landing)
                    (root/'main').write_bytes(raw)
                    (idx/'metadata.json').write_text(json.dumps(dict(module='main',
                                                       sha256_original=hashlib.sha256(raw).hexdigest())))
                    (idx/'functions.tsv').write_text('address\tend_inferred\tend_fde_verified\n'+
                                                    f'8\t{end}\t{end}\n')
                    r=audit(root,root_index=idx.parent,embedded_landing_pads=True)
                    self.assertEqual(r['modules_error'],1)
                    self.assertIn(message,r['modules'][0]['error'])
                    self.assertEqual(r['totals'],{})
                    self.assertEqual(audit(root,root_index=idx.parent)['modules_error'],0)

    def test_report_stream_preserves_exact_json_and_bounds_writes(self):
        from audit_exefs import write_report
        class Collector:
            def __init__(self):
                self.chunks=[]
            def write(self, data):
                self.chunks.append(data)
        report=dict(status='provisión',samples=[dict(pc=i,kind='indirect',target=None)
                                                 for i in range(3000)],done=False)
        stream=Collector()
        write_report(report,stream)
        expected=json.dumps(report,sort_keys=True,indent=2)+'\n'
        self.assertEqual(''.join(stream.chunks),expected)
        self.assertGreater(len(stream.chunks),2)
        self.assertLess(max(map(len,stream.chunks)),len(expected)//3)
        self.assertEqual(stream.chunks[-1],'\n')

    def test_complete_inventory_even_when_one_module_is_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'rtld').write_bytes(nso(True))
            (root/'main').write_bytes(nso())
            (root/'subsdk0').write_bytes(b'bad')
            (root/'sdk').write_bytes(nso())
            report=audit(root)
            self.assertEqual([m['name'] for m in report['modules']],['rtld','main','subsdk0','sdk'])
            self.assertEqual((report['modules_analyzed'],report['modules_blocked'],report['modules_error']),(3,0,1))
            self.assertEqual(report['totals']['decoded_slots'],9)
            self.assertEqual(report['totals']['unclassified_slots'],3)
            self.assertEqual(report['opcode_counts'],{'B':3,'MOVZ':3,'RET':3})
            self.assertFalse(report['production_ready'])
            self.assertFalse(report['coverage_complete'])

    def test_audit_carries_double_read_storage_counts_without_resolving(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);raw=bytearray(nso())
            text=struct.pack('<6I',0x14000002,0x1000,0xf9400001,0xf9400823,0xd61f0060,0xd65f03c0)
            raw[0x100:0x110]=text
            for offset in (0x18,0x60):struct.pack_into('<I',raw,offset,len(text))
            for offset in (0x20,0x30):
                struct.pack_into('<I',raw,offset,struct.unpack_from('<I',raw,offset)[0]+len(text)-16)
            raw[0xa0:0xc0]=hashlib.sha256(text).digest()
            (root/'main').write_bytes(raw)
            report=audit(root,strict_cfg=True);module=report['modules'][0]
            self.assertEqual(module['double_read_first_storage'],{'unproven-base':1})
            self.assertEqual(module['double_read_unproven_base_origins'],{'incoming-register':1})
            self.assertEqual(module['indirect_origin_counts'],{'double-memory-loaded':1})
            self.assertEqual((module['status'],module['missing_static_targets']),('blocked',1))

    def test_unsupported_words_are_ranked_without_emitting_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            raw=bytearray(nso())
            struct.pack_into('<I',raw,0x108,0xffffffff)
            raw[0xa0:0xc0]=hashlib.sha256(raw[0x100:0x110]).digest()
            (root/'main').write_bytes(raw)
            (root/'sdk').write_bytes(raw)
            result=audit(root)
            self.assertEqual(result['modules_blocked'],2)
            self.assertEqual(result['unsupported_word_counts'],{'0xffffffff':2})
            self.assertEqual(result['totals']['unsupported_decoded_slots'],2)
            self.assertEqual(list(sorted(p.name for p in root.iterdir())),['main','sdk'])
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),'--exefs',tmp]
            run=subprocess.run(cmd,capture_output=True,text=True,check=False)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout),result)

    def test_budget_and_symlink_are_explicit_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'main').write_bytes(nso())
            (root/'sdk').symlink_to(root/'main')
            result=audit(root,max_instructions=1)
            self.assertEqual(result['modules_error'],2)
            self.assertEqual(result['modules_analyzed'],0)
            self.assertTrue(all(m['status']=='error' for m in result['modules']))

    def test_private_root_index_and_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); raw=nso()
            (root/'main').write_bytes(raw)
            index=root/'inputs'/'main'; index.mkdir(parents=True)
            meta=index/'metadata.json'; table=index/'functions.tsv'
            meta.write_text(json.dumps(dict(module='main',sha256_original=hashlib.sha256(raw).hexdigest())))
            header='address\tend_inferred\tend_fde_verified\n'
            table.write_text(header+'0\t4\t4\n4\t8\t\n8\t10\t10\n')
            report=audit(root,root_index=index.parent,strict_cfg=True)
            self.assertEqual(report['modules_error'],0)
            self.assertEqual(report['modules'][0]['root_index']['selected'],2)
            self.assertEqual(report['totals']['decoded_slots'],3)
            all_roots=audit(root,root_index=index.parent,root_policy='all',strict_cfg=True)
            self.assertEqual(all_roots['modules'][0]['root_index']['selected'],3)
            self.assertEqual(all_roots['totals']['unsupported_decoded_slots'],1)
            self.assertEqual(all_roots['modules_blocked'],1)
            for bad in ('0\t4\t4\n0\t4\t4\n','1\t4\t4\n',
                        '0\t2000\t4\n','0\t4\t2000\n','0\t4\n'):
                table.write_text(header+bad)
                self.assertEqual(audit(root,root_index=index.parent)['modules_error'],1)
            table.write_text(header+'0\t4\t4\n')
            meta.write_text(json.dumps(dict(module='main',sha256_original='0'*64)))
            self.assertEqual(audit(root,root_index=index.parent)['modules_error'],1)

    def test_strict_cfg_unresolved_branch_and_return(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'main').write_bytes(nso())
            complete=audit(root,strict_cfg=True)
            self.assertEqual(complete['missing_static_targets'],0)
            self.assertEqual(complete['modules_blocked'],0)
            raw=bytearray(nso())
            struct.pack_into('<I',raw,0x108,0xd61f0060) # BR X3, no known target
            raw[0xa0:0xc0]=hashlib.sha256(raw[0x100:0x110]).digest()
            (root/'main').write_bytes(raw)
            loose=audit(root)
            strict=audit(root,strict_cfg=True)
            self.assertEqual(loose['modules_blocked'],0)
            self.assertEqual(strict['modules_blocked'],1)
            self.assertEqual(strict['missing_static_targets'],1)
            self.assertEqual(strict['modules'][0]['missing_target_counts'],{'indirect':1})
            run=subprocess.run([sys.executable,str(Path(__file__).with_name('audit_exefs.py')),
                                '--exefs',tmp,'--strict-cfg'],capture_output=True,text=True)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout),strict)

    def test_private_plt_index_byte_validation(self):
        from root_index import read_root_index
        from inspect_image import Image, Segment, ImageError
        code=struct.pack('<5I',0xd65f03c0,0x90000010,0xf9408211,0x91040210,0xd61f0220)
        im=Image('NSO0',0,[Segment('text',0,code,len(code),'rx'),
                           Segment('got',256,bytes(8),8,'rw')])
        im.symbols=[dict(defined=False,name=''),dict(defined=False,name='imported')]
        im.relocations=[dict(target=256,type=1026,symbol_index=1,addend=0)]
        raw=b'synthetic identity'
        with tempfile.TemporaryDirectory() as tmp:
            index=Path(tmp)/'main';index.mkdir()
            (index/'metadata.json').write_text(json.dumps(dict(module='main',sha256_original=hashlib.sha256(raw).hexdigest())))
            (index/'functions.tsv').write_text('address\tend_inferred\tend_fde_verified\n0\t4\t4\n')
            table=index/'plt.tsv'
            table.write_text('address\tgot\tsymbol\n4\t100\timported\n')
            roots,info=read_root_index(index.parent,'main',raw,im)
            self.assertEqual(roots,[0,4])
            self.assertEqual(info['plt_entries'],1)
            for bad in ('4\t108\timported\n','4\t100\twrong\n',
                        '8\t100\timported\n','4\t100\timported\n4\t100\timported\n'):
                table.write_text('address\tgot\tsymbol\n'+bad)
                with self.assertRaises(ImageError):
                    read_root_index(index.parent,'main',raw,im)

    def test_fde_range_union_coverage(self):
        from audit_exefs import fde_range_coverage
        graph={'instructions':[dict(pc=0,op='NOP'),dict(pc=4,op='UNSUPPORTED'),
                               dict(pc=12,op='RET'),dict(pc=20,op='RET')]}
        result=fde_range_coverage(graph,[(4,12),(0,8),(12,16)])
        self.assertEqual(result,dict(hinted_slots=4,decoded_inside=3,unsupported_inside=1,
                                    unclassified_inside=1,decoded_outside=1,
                                    provenance='external-fde-ranges-not-code-classification'))
        self.assertEqual(fde_range_coverage(graph,[])['decoded_outside'],4)

    def test_single_fde_sweep_accounts_for_sparse_ranges(self):
        from audit_exefs import fde_range_analysis
        graph={'instructions':[dict(pc=0,op='NOP',flow='next'),
                               dict(pc=8,op='UNSUPPORTED',flow='unsupported'),
                               dict(pc=16,op='NOP',flow='next'),
                               dict(pc=36,op='RET',flow='return')]}
        coverage,gaps=fde_range_analysis(graph,[(32,44),(4,12),(8,16),(24,28)])
        self.assertEqual((coverage['hinted_slots'],coverage['decoded_inside'],
                          coverage['unsupported_inside'],coverage['decoded_outside']),(7,2,1,2))
        self.assertEqual(gaps['unclassified_slots'],coverage['unclassified_inside'])
        self.assertEqual(gaps['slots_by_previous_flow'],{'range-start':3,'return':1,'unsupported':1})

    def test_fde_gap_inventory_exact_union(self):
        from audit_exefs import fde_gap_inventory
        graph={'instructions':[dict(pc=4,flow='return'),dict(pc=12,flow='branch'),
                               dict(pc=32,flow='next')]}
        result=fde_gap_inventory(graph,[(0,12),(4,20),(28,40)])
        self.assertEqual(result['unclassified_slots'],5)
        self.assertEqual(result['slots_by_previous_flow'],{'range-start':2,'return':1,'branch':1,'next':1})
        self.assertEqual([(g['start'],g['end']) for g in result['ranges']],
                         [(0,4),(8,12),(16,20),(28,32),(36,40)])

    def test_fde_gap_inventory_exposes_boundary_evidence_only(self):
        from audit_exefs import fde_gap_inventory
        graph={'instructions':[dict(pc=0,op='BL',flow='call',target=12),
                               dict(pc=12,op='B',flow='branch',target=12),
                               dict(pc=24,op='BL',flow='call',target=32),
                               dict(pc=32,op='B',flow='branch',target=44),
                               dict(pc=44,op='RET',flow='return')],
               'proven_nonreturn_calls':[dict(pc=0,target=12)],
               'inline_link_literals':[dict(pc=24,literal=28)],
               'function_entries':[0,12,44]}
        inv=fde_gap_inventory(graph,[(0,48)])
        self.assertEqual(inv['slots_by_previous_flow'],{'branch':4,'call':3})
        self.assertEqual(inv['slots_by_boundary_evidence'],{'branch-to-entry-candidate':2,
            'inline-link-literal':1,'proven-nonreturn-call':2,'self-branch':2})
        self.assertEqual(inv['unclassified_slots'],7)
        self.assertEqual([g['boundary_evidence'] for g in inv['ranges']],
            ['proven-nonreturn-call','self-branch','inline-link-literal','branch-to-entry-candidate'])
        # An independently rooted literal never gets a gap label.
        graph['instructions'].insert(3,dict(pc=28,op='UNSUPPORTED',flow='unsupported'))
        inv=fde_gap_inventory(graph,[(0,48)])
        self.assertNotIn('inline-link-literal',inv['slots_by_boundary_evidence'])
        self.assertEqual(inv['unclassified_slots'],6)

    def test_fde_branch_endpoints_keep_touching_and_overlapping_ranges_distinct(self):
        from audit_exefs import _AMBIGUOUS_FDE, _fde_owners
        ranges=[(0,16),(8,12),(16,24),(20,24),(28,32),(28,32)]
        q={-4,0,4,8,12,16,20,24,28,32}
        owners=_fde_owners(ranges,q)
        a=_AMBIGUOUS_FDE
        self.assertEqual(owners,{-4:None,0:(0,16),4:(0,16),8:a,
                                12:(0,16),16:(16,24),20:a,24:None,28:a,32:None})
        # Cross-check against explicit membership over many interval shapes.
        from random import Random
        rng=Random(0x9fde)
        for _ in range(100):
            ranges=sorted((lo,lo+rng.randrange(1,13)) for lo in
                          (rng.randrange(36) for _ in range(rng.randrange(36))))
            expected={}
            for pc in range(-1,50):
                matches=[r for r in ranges if r[0]<=pc<r[1]]
                expected[pc]=matches[0] if len(matches)==1 else a if matches else None
            self.assertEqual(_fde_owners(ranges,expected),expected)


    def test_fde_branch_evidence_does_not_reclassify_gap_slots(self):
        from audit_exefs import fde_range_analysis
        branches=[(0,8),(12,8),(20,32),(36,52),(48,88),(60,72),(68,4),(80,36),(88,104)]
        graph={'instructions':sorted([dict(pc=a,op='B',target=b,flow='branch') for a,b in branches]+
                [dict(pc=a,op='RET',flow='return') for a in (8,32,52,72)],key=lambda i:i['pc']),
               'function_entries':[32]}
        ranges=[(0,32),(32,44),(48,56),(48,60),(60,76),(80,96)]
        coverage,inv=fde_range_analysis(graph,ranges)
        evidence={g['start']:g.get('direct_branch_fde_evidence')
                  for g in inv['ranges']}
        self.assertEqual(evidence,{4:'same-fde-forward-skip',16:'same-fde-other',
            24:'distinct-fde-start',40:'overlapping-fde-endpoints',
            56:None,64:'same-fde-forward-skip',84:'distinct-fde-interior',92:'no-fde-at-target'})
        self.assertEqual(inv['slots_by_direct_branch_fde_evidence'],
            {'same-fde-forward-skip':2,'same-fde-other':1,'distinct-fde-start':2,
             'overlapping-fde-endpoints':1,'distinct-fde-interior':1,'no-fde-at-target':1})
        self.assertEqual(inv['slots_by_boundary_evidence']['branch-to-entry-candidate'],2)
        self.assertEqual(inv['unclassified_slots'],coverage['unclassified_inside'])

    def test_strict_audit_keeps_fde_nonreturn_gaps_unclassified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); raw=bytearray(nso())
            struct.pack_into('<4I',raw,0x100,0x94000002,0x1000,0x14000000,0xffffffff)
            raw[0xa0:0xc0]=hashlib.sha256(raw[0x100:0x110]).digest()
            (root/'main').write_bytes(raw)
            index=root/'inputs'/'main'; index.mkdir(parents=True)
            (index/'metadata.json').write_text(json.dumps(dict(module='main',
                sha256_original=hashlib.sha256(raw).hexdigest())))
            (index/'functions.tsv').write_text('address\tend_inferred\tend_fde_verified\n0\t10\t10\n')
            report=audit(root,root_index=index.parent,strict_cfg=True)
            mod=report['modules'][0]
            self.assertEqual(mod['fde_range_coverage']['unclassified_inside'],2)
            self.assertEqual(mod['fde_gap_inventory']['slots_by_boundary_evidence'],
                {'proven-nonreturn-call':1,'self-branch':1})
            self.assertFalse(report['coverage_complete'])
            self.assertFalse(report['production_ready'])

    def test_candidate_entry_coverage(self):
        from audit_exefs import candidate_coverage
        graph={'instructions':[dict(pc=0,op='RET',operands={}),
                               dict(pc=4,op='UNSUPPORTED',operands={'encoding_class':'SHA1M'}),
                               dict(pc=8,op='UNSUPPORTED',operands={'word':0xffffffff}),
                               dict(pc=16,op='NOP',operands={})]}
        self.assertEqual(candidate_coverage(graph,[0,0,4,8,12]),
                         dict(candidates=4,supported=1,unlowered=1,unknown=1,not_decoded=1))
        self.assertEqual(candidate_coverage(graph,[]),
                         dict(candidates=0,supported=0,unlowered=0,unknown=0,not_decoded=0))

    def test_sparse_candidate_coverage_uses_existing_pc_order(self):
        from audit_exefs import candidate_coverage
        class NoScan(list):
            def __iter__(self):
                raise AssertionError('sparse case scanned every instruction')
        seq=[dict(pc=4*i,op='NOP',operands={}) for i in range(4096)]
        seq[2048]=dict(pc=8192,op='UNSUPPORTED',operands={'encoding_class':'SHA1M'})
        seq[-1]=dict(pc=16380,op='UNSUPPORTED',operands={})
        graph={'instructions':NoScan(seq)}
        self.assertEqual(candidate_coverage(graph,()),
            dict(candidates=0,supported=0,unlowered=0,unknown=0,not_decoded=0))
        self.assertEqual(candidate_coverage(graph,[0,8192,8192,16380,16384]),
            dict(candidates=4,supported=1,unlowered=1,unknown=1,not_decoded=1))

    def test_initial_plt_targets_are_diagnostic_only(self):
        from array import array
        from audit_exefs import initial_plt_targets
        from inspect_image import Image, Segment
        from relocate import Mapping
        source=Image('NSO0',0,[Segment('text',0,bytes(32),32,'rx')])
        target=Image('NSO0',0,[Segment('text',0,bytes(20),20,'rx')])
        mappings=[Mapping('main',source,0x10000),Mapping('sdk',target,0x20000)]
        sites=[dict(pc=i*4,got=0x100+i*8) for i in range(8)]
        graphs={'main':(array('Q',[0,4]),sites,{}),
                'sdk':(array('Q',[0,8,12]),[],{8:'unknown',12:'unlowered'})}
        writes={0x100:0x20000,0x108:0x20004,0x110:0x20014,0x118:0,
                0x120:0x20009,0x128:0x20008,0x130:0x2000c}
        result=initial_plt_targets(mappings,writes,graphs)
        self.assertEqual([x['status'] for x in result],
                         ['initial-decoded','initial-not-decoded','not-executable',
                          'null-initial-pointer','not-executable','initial-decoded',
                          'initial-decoded','missing-relocation'])
        self.assertEqual([x.get('target_lowering') for x in result],
                         ['supported','not-decoded',None,None,None,'unknown','unlowered',None])
        self.assertEqual((result[5]['target_module'],result[5]['target_pc']),('sdk',8))
        self.assertNotIn('target_module',result[2])

    def test_initial_relocation_entry_coverage(self):
        from array import array
        from audit_exefs import initial_relocation_entry_coverage
        from inspect_image import Image, Segment
        from relocate import Mapping
        src=Image('NSO0',0,[Segment('text',0,bytes(32),32,'rx')])
        dst=Image('NSO0',0,[Segment('text',0,bytes(32),32,'rx')])
        src.relocations=[dict(type=t,target=0x100+i*8) for i,t in
                         enumerate((1026,1026,1027,1027,1027,257,1025,1027,1027))]
        mappings=[Mapping('main',src,0x10000),Mapping('sdk',dst,0x20000)]
        writes={0x100:0x20004,0x108:0x20004,0x110:0x20008,0x118:0x2000c,
                0x120:0x20010,0x128:0,0x130:0x20003,0x138:0x20020,0x140:0x10000}
        graphs={'main':(array('Q',[0]),[],{}),
                'sdk':(array('Q',[4,8,12]),[],{8:'unknown',12:'unlowered'})}
        result=initial_relocation_entry_coverage(mappings,writes,graphs)
        self.assertEqual(result['counts'],{'supported':3,'unknown':1,'unlowered':1,
                                          'not-decoded':1,'null':1,'non-executable':2})
        self.assertEqual(result['unique_entries'],{'supported':2,'unknown':1,'unlowered':1,'not-decoded':1})
        self.assertEqual(result['by_type']['1026'],{'supported':2})
        self.assertEqual([r['status'] for r in result['exceptional_candidates']],
                         ['unknown','unlowered','not-decoded'])

    def test_relocation_unknown_words_preserve_conflicts_and_strict_gates(self):
        base=nso()
        fixtures=(
            ((0,0x1000,0xd65f03c0,0xd65f03c0),0,
             'relative-reference-to-nso-prefix',0),
            ((0,0x1000,0x17fffffe,0xd65f03c0),0,
             'control-flow-or-function-evidence',1),
            ((0x14000002,0x1000,0xd65f03c0,1),12,
             'relative-reference-to-udf-or-data',0),
            # Same UDF-shaped word but section-defined function symbol at +8.
            ((0x14000002,0x1000,1,0xd65f03c0),8,
             'control-flow-or-function-evidence',1))
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for words,target,category,incoming in fixtures:
                with self.subTest(category=category,target=target):
                    raw=bytearray(base)
                    struct.pack_into('<4I',raw,256,*words)
                    struct.pack_into('<QQq',raw,528+0x80,0x20c0,1027,target)
                    raw[0xa0:0xc0]=hashlib.sha256(raw[256:272]).digest()
                    raw[0xe0:0x100]=hashlib.sha256(raw[528:]).digest()
                    (root/'main').write_bytes(raw)
                    report=audit(root,check_relocations=True,relocation_roots='all',strict_cfg=True,
                                 skip_metadata_entry=True)
                    self.assertEqual(report['relocation_preflight']['status'],'validated')
                    self.assertEqual(report['modules_blocked'],1)
                    self.assertFalse(report['coverage_complete'])
                    module=report['modules'][0]
                    self.assertEqual(module['coverage']['unknown_encoding_slots'],1)
                    self.assertTrue(module['unknown_evidence'][0]['root'])
                    if target==0:self.assertFalse(module['implicit_entry_seeded'])
                    evidence=report['initial_unknown_relocation_evidence']
                    self.assertEqual(evidence['counts'],{category:1})
                    expected=dict(module='main',pc=target,category=category,
                        relocation_types={'1027':1},same_module_references=1,incoming_edges=incoming,
                        function_hint=target==8,relocation_seeded=True)
                    if target==0:
                        self.assertEqual(module['unknown_evidence'][0]['category'],'nso-prefix-root-conflict')
                        self.assertEqual(module['unknown_evidence'][0]['nso_prefix']['mod0_pc'],0x1000)
                        self.assertEqual(module['unknown_evidence'][0]['nso_prefix']['dynamic_pc'],0x2000)
                        self.assertIsNone(module['unknown_evidence'][0]['nso_prefix']['overlaps_fde_hint'])
                        expected.update(nso_prefix=dict(mod0_pc=0x1000,dynamic_pc=0x2000,
                            overlaps_fde_hint=None,provenance='parsed-nso-entry-link-not-runtime-reachability'),
                            reference_modules={'main':1})
                    self.assertEqual(evidence['entries'],[expected])

    def test_unknown_context_keeps_conflicting_literal_and_control_flow_evidence(self):
        from audit_exefs import annotate_unknown_context
        from cfg import discover
        from inspect_image import Image,Segment
        # An 8-byte LDR reads both the ordinary word and the unknown word
        # that is also the target of an ordinary B. Neither fact erases it.
        words=[0x58000040,0x14000002,0xd65f03c0,0xffffffff,0xd65f03c0]
        raw=struct.pack('<5I',*words)
        im=Image('ELF64',0,[Segment('text',0,raw,len(raw),'rx')])
        graph=discover(im,build_blocks=False,diagnostics=True,compact_records=True)
        annotate_unknown_context(graph,[(4,12),(8,16),(12,20)],[])
        row,=graph['unknown_evidence']
        self.assertEqual(row['pc'],12)
        ctx=row['context']
        self.assertEqual(ctx['fde'],dict(starting=1,interior=1,ending=1))
        self.assertEqual(ctx['incoming_opcodes'],{'B':1})
        self.assertEqual(ctx['literal_reads'],1)
        self.assertEqual(ctx['literal_witnesses'],[dict(pc=0,read_width=8,byte_offset=4)])
        self.assertEqual(graph['unsupported'],1)
        records=[dict(target=0,type=1027,symbol_index=0,addend=0)]
        annotate_unknown_context(graph,None,records)
        self.assertIsNone(row['context']['fde'])
        self.assertEqual(row['context']['literal_reads'],0)
        self.assertEqual(row['context']['incoming_opcodes'],{'relocated-instruction':1})
        self.assertEqual(graph['unsupported'],1)

    def test_linked_nso_prefix_with_independent_fde_overlap_keeps_conflict(self):
        raw=bytearray(nso())
        struct.pack_into('<4I',raw,256,0,0x1000,0xd65f03c0,0xd65f03c0)
        struct.pack_into('<QQq',raw,528+0x80,0x20c0,1027,0)
        raw[0xa0:0xc0]=hashlib.sha256(raw[256:272]).digest()
        raw[0xe0:0x100]=hashlib.sha256(raw[528:]).digest()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'input';exefs.mkdir()
            (exefs/'main').write_bytes(raw)
            index=root/'index';(index/'main').mkdir(parents=True)
            (index/'main'/'metadata.json').write_text(json.dumps(
                dict(module='main',sha256_original=hashlib.sha256(raw).hexdigest())))
            (index/'main'/'functions.tsv').write_text(
                'address\tend_inferred\tend_fde_verified\n4\t8\t8\n')
            report=audit(exefs,check_relocations=True,root_index=index,relocation_roots='all',
                         strict_cfg=True,skip_metadata_entry=True)
            self.assertEqual(report['modules_blocked'],1)
            rows=report['initial_unknown_relocation_evidence']['entries']
            prefix=next(row for row in rows if row['pc']==0)
            self.assertTrue(prefix['nso_prefix']['overlaps_fde_hint'])
            self.assertFalse(prefix['function_hint'])
            self.assertEqual(prefix['category'],'control-flow-or-function-evidence')
            module=report['modules'][0]
            self.assertTrue(next(u for u in module['unknown_evidence'] if u['pc']==0)['root'])
            self.assertEqual(module['status'],'blocked')

    def test_strict_plt_audit_reports_lowering_without_resolving_mutable_edge(self):
        # Extend the synthetic NSO text by an actual ADRP/LDR/ADD/BR PLT
        # stub; its JUMP_SLOT initially points to the existing symbol at +8.
        data=nso(); ro=data[272:528]
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for word,kind in ((0xd2800540,'supported'),(0xffffffff,'unknown'),
                              (0xd5033f9f,'unlowered')):
                with self.subTest(kind=kind):
                    hdr=bytearray(data[:256]); rw=bytearray(data[528:])
                    text=struct.pack('<8I',0x14000004,0x1000,word,0xd65f03c0,
                                     0xd0000010,0xf9406211,0x91030210,0xd61f0220)
                    for offset in (0x18,0x60):
                        struct.pack_into('<I',hdr,offset,len(text))
                    struct.pack_into('<I',hdr,0x20,256+len(text))
                    struct.pack_into('<I',hdr,0x30,256+len(text)+len(ro))
                    struct.pack_into('<Q',rw,0x88,(1<<32)|1026)
                    hdr[0xa0:0xc0]=hashlib.sha256(text).digest()
                    hdr[0xe0:0x100]=hashlib.sha256(rw).digest()
                    (root/'main').write_bytes(hdr+text+ro+rw)
                    report=audit(root,check_relocations=True,strict_cfg=True)
                    self.assertEqual(report['initial_plt_target_lowering_counts'],{kind:1})
                    self.assertEqual(report['initial_plt_target_counts'],{'initial-decoded':1})
                    self.assertEqual(report['missing_static_targets'],1)
                    self.assertEqual(report['modules'][0]['missing_target_counts'],{'indirect':1})
                    self.assertEqual(report['modules_blocked'],1)
                    self.assertFalse(report['production_ready'])

    def test_relocation_preflight_across_modules(self):
        from test_run_bundle import fixture
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'rtld').write_bytes(fixture((0x14000002,0x1000,0xf9400041,0xd61f0020),True))
            (root/'main').write_bytes(nso())
            report=audit(root,check_relocations=True)
            self.assertEqual(report['relocation_preflight'],
                             dict(status='validated',mapped_bytes=0x6000,writes=2))
            self.assertFalse(report['production_ready'])
            (root/'main').unlink()
            (root/'main').write_bytes(fixture((0x14000002,0x1000,0xd2800540,0xd65f03c0),True))
            report=audit(root,check_relocations=True)
            self.assertEqual(report['relocation_preflight']['status'],'blocked')
            self.assertIn('unresolved strong',report['relocation_preflight']['error'])
            cmd=[sys.executable,str(Path(__file__).with_name('audit_exefs.py')),'--exefs',tmp,'--relocations']
            run=subprocess.run(cmd,capture_output=True,text=True,check=False)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stdout),report)

if __name__=='__main__':unittest.main()
